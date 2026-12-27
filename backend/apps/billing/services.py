"""Accounts receivable / payable: invoices, bills, credit notes, payments, allocations."""
from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.approvals.models import DocumentType
from apps.approvals.services import ensure_approved
from apps.core import audit
from apps.core.exceptions import BusinessError
from apps.core.models import Sequence
from apps.core.money import ZERO, D, round_to
from apps.integrations.events import emit
from apps.ledger import services as gl
from apps.ledger.models import EntryState

from .calc import apply_totals
from .models import (CUSTOMER_TYPES, REFUND_TYPES, Allocation, ChequeInstalmentPlan, DocState, GuaranteeCheque,
                     Invoice, InvoiceLine, InvoiceType, Payment, PaymentState, ReturnReason)

PREFIX = {InvoiceType.OUT_INVOICE: "INV", InvoiceType.OUT_REFUND: "CN",
          InvoiceType.IN_INVOICE: "BILL", InvoiceType.IN_REFUND: "DN"}


def doc_decimals(currency):
    return currency.decimals


def receivable_account(company, partner):
    return partner.receivable_account or gl.require_account(gl.settings_for(company).receivable_account,
                                                            "accounts receivable")


def payable_account(company, partner):
    return partner.payable_account or gl.require_account(gl.settings_for(company).payable_account,
                                                         "accounts payable")


def control_account(inv):
    return receivable_account(inv.company, inv.partner) if inv.is_customer else payable_account(inv.company,
                                                                                                inv.partner)


def _quarter_bounds(d):
    """Calendar quarter containing date d -- the window Form 41 reports against, and the window
    used to cumulate the withholding-tax minimum-base threshold per payee (see _wht_base_before)."""
    import calendar
    q_start_month = (d.month - 1) // 3 * 3 + 1
    start = d.replace(month=q_start_month, day=1)
    end_month = q_start_month + 2
    end = d.replace(month=end_month, day=calendar.monthrange(d.year, end_month)[1])
    return start, end


def _wht_base_before(inv, lines):
    """Cumulative untaxed base (document's base currency) already recognised for this partner under
    each withholding-tax code used on `lines`, from the partner's *other* posted documents in the
    current calendar quarter. The EGP 300 (or per-code) minimum base applies to the amount paid to a
    payee, not to each document in isolation (FC review, Section 11/20), so a payee who is below the
    threshold on every individual bill but crosses it cumulatively within the quarter must still have
    tax withheld once the cumulative total reaches the threshold."""
    wht_ids = {ln.withholding_tax_id for ln in lines if ln.withholding_tax_id}
    if not wht_ids or not inv.pk:
        return {}
    types = CUSTOMER_TYPES if inv.is_customer else {InvoiceType.IN_INVOICE, InvoiceType.IN_REFUND}
    start, end = _quarter_bounds(inv.date)
    other_lines = (InvoiceLine.objects.filter(invoice__company=inv.company, invoice__partner_id=inv.partner_id,
                                              invoice__state=DocState.POSTED, invoice__move_type__in=types,
                                              invoice__date__gte=start, invoice__date__lte=end,
                                              withholding_tax_id__in=wht_ids)
                   .exclude(invoice_id=inv.pk).select_related("invoice"))
    totals = defaultdict(lambda: ZERO)
    for ln in other_lines:
        sign = -1 if ln.invoice.is_refund else 1
        totals[ln.withholding_tax_id] += sign * gl.to_base(inv.company, ln.subtotal, ln.invoice.rate)
    return totals


def recompute(inv):
    lines = list(inv.lines.select_related("tax", "withholding_tax", "other_tax"))
    wht_base_before = _wht_base_before(inv, lines)
    apply_totals(inv, lines, doc_decimals(inv.currency), wht_base_before)
    if inv.state in (DocState.DRAFT, DocState.TO_APPROVE, DocState.APPROVED):
        inv.amount_residual = inv.amount_total
    inv.save()
    return inv


def _fiscal_year_of(company, on_date):
    return gl.find_period(company, on_date).fiscal_year.start_date.year


def _add_months(d, months):
    """Calendar-month addition with no new dependency: clamps to the last day of the target month
    (e.g. 31 Jan + 1 month = 28/29 Feb), the usual convention for post-dated instalment cheques."""
    import calendar
    total = d.month - 1 + months
    year = d.year + total // 12
    month = total % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return d.replace(year=year, month=month, day=day)


# --------------------------------------------------------------------------- invoices & bills

@transaction.atomic
def post_invoice(inv, user):
    inv = Invoice.objects.select_for_update().select_related("company", "partner", "currency").get(pk=inv.pk)
    company = inv.company
    if inv.state not in (DocState.DRAFT, DocState.APPROVED):
        raise BusinessError(f"Document cannot be posted from state '{inv.state}'.", "invalid_state")
    p = inv.partner
    if p.company_id != company.pk:
        raise BusinessError("Partner belongs to another company.", "cross_company")
    if inv.is_customer and not p.is_customer:
        raise BusinessError(f"{p.name} is not flagged as a customer.", "not_customer")
    if not inv.is_customer and not p.is_vendor:
        raise BusinessError(f"{p.name} is not flagged as a vendor.", "not_vendor")
    recompute(inv)
    lines = list(inv.lines.select_related("account", "tax", "withholding_tax", "other_tax", "product",
                                          "product__category", "purchase_line", "sales_line"))
    if not lines:
        raise BusinessError("Add at least one line before posting.", "no_lines")
    if inv.amount_total <= 0:
        raise BusinessError("Document total must be positive.", "zero_total")

    inv.rate = gl.resolve_rate(company, inv.currency_id, inv.date,
                               inv.rate if inv.currency_id != company.base_currency_id and inv.rate != 1 else None)
    amount_base = gl.to_base(company, inv.amount_total, inv.rate)
    # Returns get their own document type (and typically lower threshold) rather than sharing
    # ordinary invoices'/bills' approval rule -- see approvals.models.DocumentType and the FC
    # review note on return rates (5.8% of sales, 21% in a single month at one company).
    if inv.is_refund:
        doc_type = DocumentType.CUSTOMER_RETURN if inv.is_customer else DocumentType.VENDOR_RETURN
    else:
        doc_type = DocumentType.CUSTOMER_INVOICE if inv.is_customer else DocumentType.VENDOR_BILL
    if not inv.is_opening and not ensure_approved(company, doc_type, inv, amount_base, user):
        return inv  # now waiting for approval

    _check_taxes(inv, lines)
    if inv.move_type == InvoiceType.IN_INVOICE:
        _check_stock_lines(inv, lines)
        if not inv.is_opening:
            _three_way_match(inv, lines, user)
    if inv.is_customer and not inv.is_opening:
        from apps.einvoice.services import validate_for_eta
        validate_for_eta(inv, lines)

    # Credit/debit notes reverse the direction of the original document.
    sign = Decimal(1) if inv.move_type in (InvoiceType.OUT_INVOICE, InvoiceType.IN_REFUND) else Decimal(-1)
    # sign=+1: control account is DEBITED (customer invoice, vendor refund)

    def dc(amount):
        """+amount on the control side -> (debit, credit) in document currency"""
        a = sign * amount
        return (a, ZERO) if a > 0 else (ZERO, -a)

    if not inv.due_date:
        days = inv.payment_term.days if inv.payment_term else (p.payment_term.days if p.payment_term else 0)
        inv.due_date = inv.date + timedelta(days=days)

    specs, stock_specs = [], []
    ctrl = control_account(inv)
    d, c = dc(inv.amount_total)
    specs.append(gl.LineSpec(account=ctrl, debit=d, credit=c, partner=p, due_date=inv.due_date,
                             description=inv.reference or PREFIX[inv.move_type]))
    taxes = defaultdict(lambda: [ZERO, ZERO])  # tax -> [tax amount, base]
    whts = defaultdict(lambda: [ZERO, ZERO])
    others = defaultdict(lambda: [ZERO, ZERO])  # item #28 -- table/entertainment/other ETA taxes
    for ln in lines:
        d, c = dc(ln.subtotal)
        spec = gl.LineSpec(account=ln.account, debit=c, credit=d, product=ln.product, quantity=ln.quantity,
                           description=ln.description, cost_center=ln.cost_center, project=ln.project,
                           sector=ln.sector, tax=ln.tax,
                           partner=p if ln.account.reconcilable else None)
        specs.append(spec)
        if ln.tax:
            taxes[ln.tax][0] += ln.tax_amount
            taxes[ln.tax][1] += ln.subtotal
        if ln.withholding_tax and ln.wht_amount:
            whts[ln.withholding_tax][0] += ln.wht_amount
            whts[ln.withholding_tax][1] += ln.subtotal
        if ln.other_tax and ln.other_tax_amount:
            others[ln.other_tax][0] += ln.other_tax_amount
            others[ln.other_tax][1] += ln.subtotal
        if inv.move_type == InvoiceType.IN_INVOICE and ln.purchase_line_id and ln.product and ln.product.is_stock:
            stock_specs.append((spec, ln))
    # Item #11 -- Egypt only allows an input-VAT credit once the vendor's e-invoice is confirmed
    # matched on the ETA portal (einvoice.services.fetch_received/signoff_match); at posting time
    # that match essentially never exists yet (fetch_received only matches against bills already
    # POSTED, so this very transaction can't have a match until after it commits). So every
    # vendor document's input-VAT lines are parked in the unmatched-VAT suspense account instead
    # of the real one, and released later once a Controller signs off. Exempt: customer
    # documents, opening balances (predate the ETA requirement, like _three_way_match/
    # validate_for_eta above), and vendors with no Egyptian tax number (ETA matching keys on
    # partner__tax_number -- a foreign/import vendor can structurally never be matched, so
    # withholding would trap their input VAT forever).
    withhold_vat = not inv.is_customer and not inv.is_opening and bool(p.tax_number)
    for tax, (amount, base) in taxes.items():
        if amount:
            d, c = dc(amount)
            account = tax.account
            if withhold_vat and tax.account.account_type == "tax_input":
                account = gl.require_account(gl.settings_for(company).vat_input_unmatched_account,
                                             "unmatched input VAT")
                inv.vat_input_withheld = True
            specs.append(gl.LineSpec(account=account, debit=c, credit=d, tax=tax,
                                     tax_base=-base if inv.is_refund else base,
                                     description=f"{tax.name}"))
    # Item #28 -- other ETA taxes (table/entertainment/stamp) are, like VAT, added to the price, so
    # they post on the same side as VAT above (output: credit a liability; input: debit an asset).
    # No ETA-input-VAT-matching suspense logic applies here -- that's specific to T1/tax_input.
    for tax, (amount, base) in others.items():
        if amount:
            d, c = dc(amount)
            specs.append(gl.LineSpec(account=tax.account, debit=c, credit=d, tax=tax,
                                     tax_base=-base if inv.is_refund else base, description=f"{tax.name}"))
    # Withholding sits on the same side as the control account: a vendor bill credits WHT payable
    # (we owe it to the Tax Authority); a customer invoice debits WHT receivable (credit against our tax).
    for tax, (amount, base) in whts.items():
        d, c = dc(amount)
        specs.append(gl.LineSpec(account=tax.account, debit=d, credit=c, tax=tax, partner=p if tax.account.reconcilable else None,
                                 tax_base=-base if inv.is_refund else base, description=f"{tax.name}"))
    specs = gl.lines_from_document_amounts(company, inv.rate, specs)
    specs.extend(_grni_clearing(company, stock_specs))

    journal = gl.journal_for(company, "sales_journal" if inv.is_customer else "purchase_journal",
                             "sales" if inv.is_customer else "purchase")
    year = _fiscal_year_of(company, inv.date)
    inv.number = Sequence.next_number(company, f"doc:{PREFIX[inv.move_type]}", year, PREFIX[inv.move_type])
    entry = gl.create_entry(company, journal, inv.date, specs, user=user, reference=f"{inv.number} {inv.reference}".strip(),
                            narration=f"{inv.get_move_type_display()} {inv.number} — {p.name}",
                            currency=inv.currency_id, rate=inv.rate, source=("invoice", inv.pk))
    gl.post_entry(entry, user, allow_control=True)

    inv.journal_entry = entry
    inv.amount_total_base = amount_base
    inv.amount_residual = inv.amount_total
    inv.payment_state = PaymentState.NOT_PAID
    inv.state = DocState.POSTED
    inv.posted_by = user
    inv.posted_at = timezone.now()
    inv.save()

    for ln in lines:
        if ln.sales_line_id:
            sl = ln.sales_line
            sl.qty_invoiced += ln.quantity if inv.move_type == InvoiceType.OUT_INVOICE else -ln.quantity
            sl.save(update_fields=["qty_invoiced"])
        if ln.purchase_line_id and inv.move_type == InvoiceType.IN_INVOICE:
            pl = ln.purchase_line
            pl.qty_billed += ln.quantity
            pl.save(update_fields=["qty_billed", "grni_cleared"])
    if inv.sales_order_id:
        from apps.sales.services import _maybe_done
        _maybe_done(inv.sales_order)
    if inv.origin_invoice_id and inv.is_refund:
        origin = inv.origin_invoice
        amt = min(origin.amount_residual, inv.amount_residual)
        if origin.state == DocState.POSTED and amt > 0 and origin.currency_id == inv.currency_id:
            allocate(inv.company, origin, amt, user, credit_note=inv, on_date=inv.date)
    audit.record("post", inv, {"number": inv.number, "total": inv.amount_total, "currency": inv.currency_id})
    if inv.return_to_stock:
        _process_return(inv, lines, user)
    from apps.einvoice import services as eta
    eta_doc = eta.queue(inv)
    if eta_doc is not None and eta.enabled_for(company).auto_submit:
        def _submit(doc_id=eta_doc.pk):
            try:
                eta.submit_pending(company, docs=list(eta.EtaDocument.objects.filter(pk=doc_id)))
            except Exception:  # network problems: the eta_sync worker retries
                import logging
                logging.getLogger("erp.eta").exception("ETA auto-submit failed")
        transaction.on_commit(_submit)
    emit(company, "invoice.posted" if inv.is_customer else "bill.posted",
         {"id": inv.pk, "number": inv.number, "type": inv.move_type, "partner": p.code, "date": inv.date,
          "due_date": inv.due_date, "currency": inv.currency_id, "total": inv.amount_total})
    return inv


def _check_taxes(inv, lines):
    """Every line needs an explicit tax code -- FC review (Section 5): "every invoice line must
    carry an explicit tax code (taxable 14% or 5%, zero-rated export, exempt, or out of scope);
    there should be no 'non-tax invoice' type that bypasses tax." All four InvoiceType values
    (customer invoice/credit note, vendor bill/debit note) share this one check, so there is no
    separate "non-tax" document path left to close. Opening-balance documents imported at go-live
    (inv.is_opening) predate this rule and are exempt, same as _three_way_match/validate_for_eta.
    Use the pre-seeded zero/exempt codes (VAT0-EXP, VAT-EX-S, VAT-EX-P) when no VAT actually
    applies -- there is deliberately no way to leave a line untaxed by leaving the field blank."""
    scope = "sale" if inv.is_customer else "purchase"
    if inv.is_opening:
        return
    for ln in lines:
        if not ln.tax_id:
            raise BusinessError(f"Line '{ln.description}': choose a VAT code -- use the zero-rated/exempt "
                                "code if no VAT applies.", "invalid_tax")
        if ln.tax.kind != "vat" or ln.tax.scope != scope:
            raise BusinessError(f"Line '{ln.description}': '{ln.tax}' is not a {scope} VAT code.", "invalid_tax")
        if ln.withholding_tax and (ln.withholding_tax.kind != "withholding" or ln.withholding_tax.scope != scope):
            raise BusinessError(f"Line '{ln.description}': '{ln.withholding_tax}' is not a {scope} withholding code.",
                                "invalid_tax")
        if ln.other_tax and (ln.other_tax.kind != "other" or ln.other_tax.scope != scope):
            raise BusinessError(f"Line '{ln.description}': '{ln.other_tax}' is not a {scope} other-tax code.",
                                "invalid_tax")


def _check_stock_lines(inv, lines):
    """A vendor-bill line for a stock product only ever moves physical stock -- and only ever clears
    through the GRNI control account at the receipt cost (see _grni_clearing) -- when it is linked to
    the purchase-order line whose goods receipt (apps.inventory.services.receive()) already raised
    StockQuant/ProductValuation. There is no other path in the codebase that can create that stock
    move: InvoiceLine carries no warehouse, so post_invoice() has nothing to receive against. A bill
    entered directly for a stock product with no purchase_line would therefore post to whatever GL
    account was chosen (inventory, GRNI, or anything else) while on-hand quantity never moves -- a
    silent GL/stock mismatch. Block it and point the user at the correct workflow instead of guessing.
    (Opening-balance bills are not exempt: opening stock quantities are seeded separately via a
    MoveType.OPENING receive(), never through a vendor bill.)"""
    for ln in lines:
        if ln.product and ln.product.is_stock and not ln.purchase_line_id:
            raise BusinessError(
                f"Line '{ln.description}': '{ln.product}' is a stock product. Receive it on a Purchase "
                "Order first, then bill against that PO line -- a bill entered directly for a stock "
                "product cannot move stock quantity.", "stock_line_without_po")


def _three_way_match(inv, lines, user):
    """Vendor bill vs. purchase order vs. goods receipt."""
    company = inv.company
    tol = D(company.bill_price_tolerance_pct)
    problems, seen = [], set()
    for ln in lines:
        pl = ln.purchase_line
        if not pl:
            continue
        if pl.pk in seen:
            problems.append(f"Line '{ln.description}': the same PO line appears twice on this bill.")
            continue
        seen.add(pl.pk)
        if pl.order.company_id != company.pk or pl.order.partner_id != inv.partner_id:
            problems.append(f"Line '{ln.description}': PO line belongs to another vendor/company.")
            continue
        already = pl.qty_billed
        if ln.product and ln.product.is_stock and already + ln.quantity > pl.qty_received:
            problems.append(f"Line '{ln.description}': billing {ln.quantity} but only "
                            f"{pl.qty_received - already} received and not yet billed.")
        elif already + ln.quantity > pl.quantity:
            problems.append(f"Line '{ln.description}': billed quantity exceeds ordered quantity.")
        po_net = pl.subtotal / pl.quantity
        bill_net = ln.subtotal / ln.quantity
        if bill_net > po_net * (1 + tol / 100) and user.level_for(company.pk) < 4:
            problems.append(f"Line '{ln.description}': unit price {bill_net:.4f} exceeds PO price {po_net:.4f} "
                            f"beyond the {tol}% tolerance. A Financial Controller (level 4+) must post this bill.")
    if problems:
        raise BusinessError("Three-way match failed.", "three_way_match", {"errors": problems})


def _grni_clearing(company, stock_specs):
    """For stocked PO lines: the bill debits GRNI at the *receipt* value; any difference between
    bill price and receipt cost goes to Purchase Price Variance."""
    extra = []
    st = gl.settings_for(company)
    for spec, ln in stock_specs:
        pl = ln.purchase_line
        grni = gl.require_account(st.grni_account, "GRNI (goods received not invoiced)")
        if pl.qty_billed + ln.quantity >= pl.qty_received:
            clear = pl.received_value - pl.grni_cleared  # last bill clears the remainder exactly
        else:
            clear = round_to(pl.received_value * ln.quantity / pl.qty_received, gl.base_decimals(company))
        pl.grni_cleared += clear
        bill_base = spec.debit - spec.credit
        spec.account = grni
        spec.debit, spec.credit = (clear, ZERO) if clear >= 0 else (ZERO, -clear)
        variance = bill_base - clear
        if variance:
            pv = gl.require_account(st.price_variance_account, "purchase price variance")
            extra.append(gl.LineSpec(account=pv, debit=variance if variance > 0 else ZERO,
                                     credit=-variance if variance < 0 else ZERO, amount_currency=ZERO,
                                     product=ln.product, description=f"Price variance {ln.description}"))
    return extra


@transaction.atomic
def cancel_invoice(inv, user, reason=""):
    inv = Invoice.objects.select_for_update().get(pk=inv.pk)
    if inv.state == DocState.CANCELLED:
        raise BusinessError("Already cancelled.", "invalid_state")
    if inv.state == DocState.POSTED:
        if inv.allocations.exists() or inv.credit_allocations.exists():
            raise BusinessError("This document has payments or credit notes allocated. Remove the allocations "
                                "or issue a credit note instead.", "has_allocations")
        if inv.move_type == InvoiceType.IN_INVOICE and inv.lines.filter(purchase_line__isnull=False).exists():
            raise BusinessError("Bills matched to purchase orders cannot be cancelled; issue a vendor debit note.",
                                "matched_bill")
        gl.reverse_entry(inv.journal_entry, user, reason=reason or f"Cancel {inv.number}", allow_source=True)
        for ln in inv.lines.select_related("sales_line"):
            if ln.sales_line_id:
                ln.sales_line.qty_invoiced -= ln.quantity if inv.move_type == InvoiceType.OUT_INVOICE else -ln.quantity
                ln.sales_line.save(update_fields=["qty_invoiced"])
    inv.state = DocState.CANCELLED
    inv.amount_residual = ZERO
    inv.save()
    audit.record("cancel", inv, {"reason": reason})
    return inv


def _process_return(inv, lines, user):
    """Goods physically returned on a credit/debit note.
    Customer return: stock comes back at its original delivery cost   Dr Inventory / Cr COGS.
    Vendor return: stock leaves at current cost against GRNI; the gap between the debit-note price and
    that cost is moved from GRNI to purchase price variance."""
    from apps.inventory import services as stock
    from apps.inventory.models import MoveType, StockMove
    company = inv.company
    st = gl.settings_for(company)
    for ln in lines:
        if not (ln.product and ln.product.is_stock):
            continue
        if inv.move_type == InvoiceType.OUT_REFUND:
            sl = ln.sales_line
            if not sl:
                raise BusinessError(f"Line '{ln.description}': returns to stock need the original sales order line.",
                                    "return_without_order")
            if ln.quantity > sl.qty_delivered:
                raise BusinessError(f"Line '{ln.description}': returning {ln.quantity} but only {sl.qty_delivered} "
                                    f"were delivered.", "over_return")
            agg = StockMove.objects.filter(sales_line=sl, move_type=MoveType.DELIVERY).aggregate(
                v=Sum("value"), q=Sum("quantity"))
            unit = (agg["v"] or ZERO) / agg["q"] if agg["q"] else ln.product.purchase_price
            cogs = gl.require_account(ln.product.category.cogs_account, "COGS")
            stock.receive(company, ln.product, sl.order.warehouse, ln.quantity, unit, inv.date, user,
                          counter_account=cogs, move_type=MoveType.CUSTOMER_RETURN, partner=inv.partner,
                          reference=inv.number, sales_line=sl)
            sl.qty_delivered -= ln.quantity
            sl.save(update_fields=["qty_delivered"])
        elif inv.move_type == InvoiceType.IN_REFUND:
            pl = ln.purchase_line
            grni = gl.require_account(st.grni_account, "GRNI")
            if not pl or ln.account_id != grni.pk:
                raise BusinessError(f"Line '{ln.description}': vendor returns to stock must reference the PO line "
                                    f"and use the GRNI account.", "return_without_order")
            if ln.quantity > pl.qty_received:
                raise BusinessError(f"Line '{ln.description}': returning more than was received.", "over_return")
            move = stock.issue(company, ln.product, pl.order.warehouse, ln.quantity, inv.date, user,
                               counter_account=grni, move_type=MoveType.VENDOR_RETURN, partner=inv.partner,
                               reference=inv.number, purchase_line=pl)
            diff = gl.to_base(company, ln.subtotal, inv.rate) - move.value
            if diff:
                pv = gl.require_account(st.price_variance_account, "purchase price variance")
                e = gl.create_entry(company, gl.journal_for(company, "inventory_journal", "inventory"), inv.date, [
                    gl.LineSpec(account=grni, debit=diff if diff > 0 else ZERO, credit=-diff if diff < 0 else ZERO,
                                description=f"Return price difference {ln.product.sku}"),
                    gl.LineSpec(account=pv, debit=-diff if diff < 0 else ZERO, credit=diff if diff > 0 else ZERO,
                                description=f"Return price difference {ln.product.sku}"),
                ], user=user, reference=inv.number, source=("invoice", inv.pk))
                gl.post_entry(e, user, allow_control=True)
            pl.qty_received -= ln.quantity
            pl.qty_billed = max(ZERO, pl.qty_billed - ln.quantity)
            pl.received_value -= move.value
            pl.grni_cleared -= move.value
            pl.save(update_fields=["qty_received", "qty_billed", "received_value", "grni_cleared"])


@transaction.atomic
def create_refund(inv, user, lines=None, reason_code="", reason="", return_to_stock=False):
    """Draft credit note (customer) or debit note (vendor) from a posted document.
    `reason_code`: mandatory structured reason (see ReturnReason) -- FC review flagged returns
    reaching 5.8% of sales in one company (21% in a single month), so the reason has to be
    reportable, not just a free-text note. `reason`: free text, required when reason_code is OTHER.
    `return_to_stock`: the goods come back physically (stock moves are created when it is posted)."""
    if inv.state != DocState.POSTED or inv.is_refund:
        raise BusinessError("Credit/debit notes can only be issued against a posted invoice or bill.", "invalid_state")
    if reason_code not in ReturnReason.values:
        raise BusinessError("Choose a reason for this credit/debit note.", "reason_code_required")
    if reason_code == ReturnReason.OTHER and not reason.strip():
        raise BusinessError("Explain the reason when 'Other' is selected.", "reason_required")
    refund = Invoice.objects.create(
        company=inv.company, move_type=InvoiceType.OUT_REFUND if inv.is_customer else InvoiceType.IN_REFUND,
        partner=inv.partner, date=timezone.localdate(), currency=inv.currency, rate=inv.rate,
        reference=f"Refund of {inv.number}", origin_invoice=inv, reason_code=reason_code, notes=reason,
        created_by=user, sales_order=inv.sales_order, purchase_order=inv.purchase_order,
        return_to_stock=return_to_stock)
    for i, ln in enumerate(inv.lines.all()):
        InvoiceLine.objects.create(invoice=refund, sequence=i, product=ln.product, description=ln.description,
                                   account=ln.account, quantity=ln.quantity, unit_price=ln.unit_price,
                                   discount_pct=ln.discount_pct, tax=ln.tax, withholding_tax=ln.withholding_tax,
                                   other_tax=ln.other_tax, cost_center=ln.cost_center, project=ln.project,
                                   sector=ln.sector, sales_line=ln.sales_line,
                                   purchase_line=ln.purchase_line)
    recompute(refund)
    audit.record("create_refund", refund, {"origin": inv.number})
    return refund


# --------------------------------------------------------------------------- payments

@transaction.atomic
def post_payment(pay, user, allocations=()):
    pay = Payment.objects.select_for_update().select_related("company", "partner", "journal").get(pk=pay.pk)
    company = pay.company
    if pay.state not in (DocState.DRAFT, DocState.APPROVED):
        raise BusinessError(f"Payment cannot be posted from state '{pay.state}'.", "invalid_state")
    j = pay.journal
    if j.company_id != company.pk or j.type not in ("bank", "cash") or not j.default_account_id:
        raise BusinessError("Choose a bank or cash journal with a default account.", "invalid_journal")
    if j.currency_id and j.currency_id != pay.currency_id:
        raise BusinessError(f"Journal {j.code} only accepts {j.currency_id}.", "currency_mismatch")
    p = pay.partner
    if pay.direction == Payment.Direction.INBOUND and not p.is_customer:
        raise BusinessError(f"{p.name} is not a customer.", "not_customer")
    if pay.direction == Payment.Direction.OUTBOUND and not p.is_vendor:
        # Item #14 -- a pure customer (no vendor flag) can still be paid outbound, but only as a
        # refund of their own posted credit note(s): COMPATIBLE already allows an outbound
        # payment to settle an OUT_REFUND (services.allocate), so this is the one place blocking
        # it. Require the allocations to be given up front and to be entirely that partner's own
        # credit notes -- an unallocated outbound payment to a non-vendor would otherwise be cash
        # leaving the company with no document to justify it.
        refunding_own_credit_notes = p.is_customer and allocations and all(
            inv.move_type == InvoiceType.OUT_REFUND and inv.partner_id == p.pk for inv, _ in allocations)
        if not refunding_own_credit_notes:
            raise BusinessError(f"{p.name} is not a vendor.", "not_vendor")
    pay.rate = gl.resolve_rate(company, pay.currency_id, pay.date,
                               pay.rate if pay.currency_id != company.base_currency_id and pay.rate != 1 else None)
    if not ensure_approved(company, DocumentType.PAYMENT, pay, gl.to_base(company, pay.amount, pay.rate), user):
        return pay
    inbound = pay.direction == Payment.Direction.INBOUND
    # Item #14 -- an outbound refund to a pure customer settles against the same receivable
    # control account their credit note credited, not the payable account an ordinary outbound
    # vendor payment uses (the guard above already restricts this combination to that refund case).
    ctrl = receivable_account(company, p) if inbound or not p.is_vendor else payable_account(company, p)
    bank = j.default_account
    if pay.method == "cheque":
        if not pay.cheque_number or not pay.cheque_due_date:
            raise BusinessError("Cheque number and due date are required.", "cheque_details")
        st = gl.settings_for(company)
        bank = gl.require_account(st.cheques_receivable_account if inbound else st.cheques_payable_account,
                                  "cheques receivable" if inbound else "cheques payable")
        pay.cheque_state = "in_hand" if inbound else "issued"
    specs = [
        gl.LineSpec(account=bank, debit=pay.amount if inbound else ZERO, credit=ZERO if inbound else pay.amount,
                    description=pay.reference or pay.memo),
        gl.LineSpec(account=ctrl, debit=ZERO if inbound else pay.amount, credit=pay.amount if inbound else ZERO,
                    partner=p, description=pay.memo or pay.reference),
    ]
    specs = gl.lines_from_document_amounts(company, pay.rate, specs)
    # Item #16 -- a no-op unless `bank` is actually a bank/cash account (a cheque payment above
    # reassigns `bank` to the cheques clearing account instead; the real bank balance only moves
    # once the cheque is cleared -- see the matching check in cheque_clear below).
    gl.check_overdraft(company, bank, pay.date, specs[0].debit - specs[0].credit, user)
    prefix = "RCPT" if inbound else "PAY"
    pay.number = Sequence.next_number(company, f"doc:{prefix}", _fiscal_year_of(company, pay.date), prefix)
    entry = gl.create_entry(company, j, pay.date, specs, user=user, reference=f"{pay.number} {pay.reference}".strip(),
                            narration=f"{pay.get_direction_display()} {pay.number} — {p.name}",
                            currency=pay.currency_id, rate=pay.rate, source=("payment", pay.pk))
    gl.post_entry(entry, user, allow_control=True)
    pay.journal_entry = entry
    pay.state = DocState.POSTED
    pay.amount_unallocated = pay.amount
    pay.posted_by = user
    pay.posted_at = timezone.now()
    pay.save()
    audit.record("post", pay, {"number": pay.number, "amount": pay.amount, "currency": pay.currency_id})
    emit(company, "payment.posted", {"id": pay.pk, "number": pay.number, "direction": pay.direction,
                                     "partner": p.code, "amount": pay.amount, "currency": pay.currency_id,
                                     "date": pay.date})
    for inv, amount in allocations:
        allocate(company, inv, amount, user, payment=pay, on_date=pay.date)
    return pay


@transaction.atomic
def cancel_payment(pay, user, reason=""):
    pay = Payment.objects.select_for_update().get(pk=pay.pk)
    if pay.state == DocState.POSTED:
        if pay.allocations.exists():
            raise BusinessError("Remove the payment's allocations first.", "has_allocations")
        gl.reverse_entry(pay.journal_entry, user, reason=reason or f"Cancel {pay.number}", allow_source=True)
    elif pay.state == DocState.CANCELLED:
        raise BusinessError("Already cancelled.", "invalid_state")
    pay.state = DocState.CANCELLED
    pay.amount_unallocated = ZERO
    pay.save()
    audit.record("cancel", pay, {"reason": reason})
    return pay


# --------------------------------------------------------------------------- cheques

@transaction.atomic
def cheque_deposit(pay, user, on_date=None):
    pay = Payment.objects.select_for_update().get(pk=pay.pk)
    if pay.method != "cheque" or pay.direction != "inbound" or pay.cheque_state != "in_hand":
        raise BusinessError("Only received cheques in hand can be deposited.", "invalid_state")
    pay.cheque_state = "deposited"
    pay.save(update_fields=["cheque_state", "updated_at"])
    audit.record("cheque_deposit", pay, {"date": on_date})
    return pay


@transaction.atomic
def cheque_clear(pay, user, on_date):
    """The bank collected / paid the cheque: move it from the cheques account to the bank account."""
    pay = Payment.objects.select_for_update().select_related("journal", "company").get(pk=pay.pk)
    company = pay.company
    if pay.method != "cheque" or pay.state != DocState.POSTED or pay.cheque_state not in ("in_hand", "deposited",
                                                                                           "issued"):
        raise BusinessError("This cheque cannot be cleared in its current state.", "invalid_state")
    st = gl.settings_for(company)
    bank = pay.journal.default_account
    inbound = pay.direction == "inbound"
    chq = st.cheques_receivable_account if inbound else st.cheques_payable_account
    desc = f"Cheque {pay.cheque_number} cleared — {pay.partner.name}"
    specs = [gl.LineSpec(account=bank, debit=pay.amount if inbound else ZERO, credit=ZERO if inbound else pay.amount,
                         description=desc),
             gl.LineSpec(account=chq, debit=ZERO if inbound else pay.amount, credit=pay.amount if inbound else ZERO,
                         description=desc)]
    rate = gl.resolve_rate(company, pay.currency_id, on_date)
    specs = gl.lines_from_document_amounts(company, rate, specs)
    # Item #16 -- this is the other place (besides a non-cheque payment in post_payment) where a
    # real bank/cash account's balance actually moves: a cheque payment posts to the cheques
    # clearing account first and only reaches the bank once it clears, here.
    gl.check_overdraft(company, bank, on_date, specs[0].debit - specs[0].credit, user)
    # the cheque account must clear at the rate it was booked at; any FX difference goes to realised FX
    booked = gl.to_base(company, pay.amount, pay.rate)
    chq_spec = specs[1]
    now_base = chq_spec.debit + chq_spec.credit
    if now_base != booked:
        diff = now_base - booked
        if inbound:
            chq_spec.credit = booked
        else:
            chq_spec.debit = booked
        gain = diff > 0 if inbound else diff < 0
        fx = gl.require_account(st.fx_gain_account if gain else st.fx_loss_account, "FX")
        specs.append(gl.LineSpec(account=fx, debit=ZERO if gain else abs(diff), credit=abs(diff) if gain else ZERO,
                                 amount_currency=ZERO, description="FX difference on cheque"))
    e = gl.create_entry(company, pay.journal, on_date, specs, user=user, reference=f"CHQ {pay.cheque_number}",
                        narration=desc, currency=pay.currency_id, rate=rate, source=("payment", pay.pk))
    gl.post_entry(e, user, allow_control=True)
    pay.cheque_state, pay.cheque_cleared_entry = "cleared", e
    pay.save(update_fields=["cheque_state", "cheque_cleared_entry", "updated_at"])
    audit.record("cheque_clear", pay, {"entry": e.number})
    return pay


@transaction.atomic
def cheque_endorse(pay, user, to_partner, on_date):
    """Endorse a received cheque (أوراق قبض) straight to one of our own vendors instead of
    depositing it: Dr their payable / Cr notes receivable, no cash ever touches our bank. FC
    review: "add endorsement to third parties"."""
    pay = Payment.objects.select_for_update().select_related("company", "partner", "journal").get(pk=pay.pk)
    company = pay.company
    if pay.method != "cheque" or pay.direction != "inbound" or pay.cheque_state not in ("in_hand", "deposited"):
        raise BusinessError("Only received cheques in hand or deposited can be endorsed.", "invalid_state")
    if to_partner.company_id != company.pk:
        raise BusinessError("That vendor belongs to another company.", "cross_company")
    if not to_partner.is_vendor:
        raise BusinessError(f"{to_partner.name} is not a vendor.", "not_vendor")
    st = gl.settings_for(company)
    chq = gl.require_account(st.cheques_receivable_account, "cheques receivable")
    payable = payable_account(company, to_partner)
    desc = f"Cheque {pay.cheque_number} endorsed to {to_partner.name}"
    specs = [gl.LineSpec(account=payable, debit=pay.amount, credit=ZERO, partner=to_partner, description=desc),
             gl.LineSpec(account=chq, debit=ZERO, credit=pay.amount, description=desc)]
    specs = gl.lines_from_document_amounts(company, pay.rate, specs)
    e = gl.create_entry(company, pay.journal, on_date, specs, user=user, reference=f"CHQ {pay.cheque_number}",
                        narration=desc, currency=pay.currency_id, rate=pay.rate, source=("payment", pay.pk))
    gl.post_entry(e, user, allow_control=True)
    pay.cheque_state = "endorsed"
    pay.cheque_endorsed_to = to_partner
    pay.cheque_endorsed_entry = e
    pay.save(update_fields=["cheque_state", "cheque_endorsed_to", "cheque_endorsed_entry", "updated_at"])
    audit.record("cheque_endorse", pay, {"to": to_partner.code, "entry": e.number})
    return pay


@transaction.atomic
def cheque_bounce(pay, user, reason, fee=None, on_date=None):
    """Returned unpaid (or a stopped issued cheque): reopen the invoices and reverse the payment.
    `fee` (optional, FC review: "bounced-cheque fees") books the bank's handling fee: charged back
    onto the customer's receivable for an inbound bounce, or debited as a bank-charges expense for
    an outbound one (the bank deducts its fee from our account immediately)."""
    pay = Payment.objects.select_for_update().select_related("company", "partner", "journal").get(pk=pay.pk)
    if pay.method != "cheque" or pay.cheque_state not in ("in_hand", "deposited", "issued"):
        raise BusinessError("Only uncleared cheques can bounce.", "invalid_state")
    if not reason:
        raise BusinessError("A reason is required.", "reason_required")
    for a in list(pay.allocations.all()):
        remove_allocation(a, user)
    cancel_payment(pay, user, reason=f"Cheque {pay.cheque_number} returned: {reason}")
    pay.refresh_from_db()
    pay.cheque_state = "bounced"
    pay.save(update_fields=["cheque_state", "updated_at"])
    audit.record("cheque_bounce", pay, {"reason": reason})
    if fee:
        _post_bounce_fee(pay, user, D(fee), on_date or timezone.localdate())
    return pay


def _post_bounce_fee(pay, user, fee, on_date):
    company = pay.company
    st = gl.settings_for(company)
    fee_acc = gl.require_account(st.cheque_bounce_fee_account, "cheque bounce fee")
    desc = f"Bounce fee — cheque {pay.cheque_number} ({pay.partner.name})"
    if pay.direction == "inbound":
        # Customer's cheque bounced: charge the bank's fee back onto their receivable balance.
        ctrl = receivable_account(company, pay.partner)
        specs = [gl.LineSpec(account=ctrl, debit=fee, credit=ZERO, partner=pay.partner, description=desc),
                 gl.LineSpec(account=fee_acc, debit=ZERO, credit=fee, description=desc)]
    else:
        # Our issued cheque bounced: the bank deducted its own handling fee from our account.
        specs = [gl.LineSpec(account=fee_acc, debit=fee, credit=ZERO, description=desc),
                 gl.LineSpec(account=pay.journal.default_account, debit=ZERO, credit=fee, description=desc)]
    rate = gl.resolve_rate(company, company.base_currency_id, on_date)
    specs = gl.lines_from_document_amounts(company, rate, specs)
    e = gl.create_entry(company, pay.journal, on_date, specs, user=user, reference=f"CHQ {pay.cheque_number} FEE",
                        narration=desc, currency=company.base_currency_id, rate=rate, source=("payment", pay.pk))
    gl.post_entry(e, user, allow_control=True)
    audit.record("cheque_bounce_fee", pay, {"fee": str(fee), "entry": e.number})
    return e


def cheque_register(company, direction=None, state=None):
    qs = Payment.objects.filter(company=company, method="cheque").select_related("partner", "journal",
                                                                                  "cheque_endorsed_to")
    if direction:
        qs = qs.filter(direction=direction)
    if state:
        qs = qs.filter(cheque_state=state)
    today = timezone.localdate()
    rows = [{"id": p.pk, "number": p.number, "direction": p.direction, "partner": p.partner.name,
             "cheque_number": p.cheque_number, "bank": p.cheque_bank, "due_date": p.cheque_due_date,
             "amount": str(p.amount), "currency": p.currency_id, "state": p.cheque_state, "journal": p.journal.code,
             "endorsed_to": p.cheque_endorsed_to.name if p.cheque_endorsed_to_id else None,
             "instalment_plan": p.instalment_plan_id,
             "overdue": bool(p.cheque_due_date and p.cheque_due_date < today and
                             p.cheque_state in ("in_hand", "deposited", "issued"))}
            for p in qs.order_by("cheque_due_date")]
    return {"rows": rows}


# --------------------------------------------------------------------------- post-dated / instalment cheques

@transaction.atomic
def generate_instalment_cheques(plan, user, cheque_numbers=None, cheque_bank=""):
    """Create and post one cheque Payment per instalment of `plan` -- the post-dated cheque
    schedules our real estate companies use for unit sales/purchases (FC review). All instalments
    are posted to notes receivable/payable immediately (as if the physical cheques were received
    at signing); each is then deposited/cleared/bounced/endorsed individually via the normal cheque
    workflow as its own due date arrives.

    `cheque_numbers`, if given, must have one entry per instalment (the real numbers off the
    physical post-dated cheques collected at signing); otherwise a placeholder "PDC-<plan>-<n>" is
    used and should be corrected once the actual cheques are in hand."""
    # `invoice` is a nullable FK -- select_related("invoice") turns this into a LEFT OUTER JOIN, and
    # Postgres refuses "SELECT ... FOR UPDATE" across the nullable side of an outer join
    # (FeatureNotSupported), so it must stay out of this particular select_related. plan.invoice is
    # still used below (line ~678) -- without the join Django just issues one extra SELECT for it
    # the first time it's accessed, which is harmless; only the locked row itself needs no join.
    plan = ChequeInstalmentPlan.objects.select_for_update().select_related("company", "partner", "journal",
                                                                           "currency").get(pk=plan.pk)
    if plan.state != "draft":
        raise BusinessError("This plan has already been generated.", "already_generated")
    if plan.number_of_instalments < 1:
        raise BusinessError("Number of instalments must be at least 1.", "invalid_count")
    if cheque_numbers and len(cheque_numbers) != plan.number_of_instalments:
        raise BusinessError("Provide one cheque number per instalment, or none at all.", "cheque_numbers_mismatch")
    company = plan.company
    n = plan.number_of_instalments
    decimals = doc_decimals(plan.currency)
    share = round_to(plan.total_amount / n, decimals)
    cheques = []
    for i in range(n):
        amount = share if i < n - 1 else plan.total_amount - share * (n - 1)  # last absorbs rounding
        due = _add_months(plan.first_due_date, plan.frequency_months * i)
        number = cheque_numbers[i] if cheque_numbers else f"PDC-{plan.pk}-{i + 1}"
        pay = Payment.objects.create(
            company=company, direction=plan.direction, partner=plan.partner, journal=plan.journal, date=due,
            amount=amount, currency=plan.currency, method="cheque", cheque_number=number, cheque_bank=cheque_bank,
            cheque_due_date=due, reference=f"{plan.description or 'Instalment plan'} {i + 1}/{n}",
            instalment_plan=plan, amount_unallocated=amount, created_by=user)
        pay = post_payment(pay, user, [(plan.invoice, amount)] if plan.invoice_id else ())
        cheques.append(pay)
    plan.state = "generated"
    plan.save(update_fields=["state", "updated_at"])
    audit.record("generate_instalment_cheques", plan, {"count": n, "total": str(plan.total_amount)})
    return cheques


# --------------------------------------------------------------------------- guarantee cheques (off balance sheet)

def guarantee_cheque_register(company, direction=None, state=None):
    qs = GuaranteeCheque.objects.filter(company=company).select_related("partner")
    if direction:
        qs = qs.filter(direction=direction)
    if state:
        qs = qs.filter(state=state)
    return {"rows": [{"id": g.pk, "direction": g.direction, "partner": g.partner.name,
                      "cheque_number": g.cheque_number, "bank": g.bank, "amount": str(g.amount),
                      "currency": g.currency_id, "due_date": g.due_date, "reason": g.reason,
                      "received_date": g.received_date, "state": g.state, "returned_date": g.returned_date}
                     for g in qs.order_by("-received_date")]}


@transaction.atomic
def guarantee_cheque_return(gc, user, on_date=None):
    gc = GuaranteeCheque.objects.select_for_update().get(pk=gc.pk)
    if gc.state != "held":
        raise BusinessError(f"Cannot return a guarantee cheque from state '{gc.state}'.", "invalid_state")
    gc.state = "returned"
    gc.returned_date = on_date or timezone.localdate()
    gc.save(update_fields=["state", "returned_date", "updated_at"])
    audit.record("guarantee_cheque_return", gc, {"returned_date": str(gc.returned_date)})
    return gc


@transaction.atomic
def guarantee_cheque_forfeit(gc, user, notes=""):
    """Marks the guarantee as forfeited. This record itself never touches the GL -- if the money
    is actually collected or paid as a result, book that separately as a normal cheque/payment or
    manual journal entry, then record its reference in `notes`."""
    gc = GuaranteeCheque.objects.select_for_update().get(pk=gc.pk)
    if gc.state != "held":
        raise BusinessError(f"Cannot forfeit a guarantee cheque from state '{gc.state}'.", "invalid_state")
    gc.state = "forfeited"
    gc.notes = (gc.notes + "\n" + notes).strip() if notes else gc.notes
    gc.save(update_fields=["state", "notes", "updated_at"])
    audit.record("guarantee_cheque_forfeit", gc, {"notes": notes})
    return gc


# --------------------------------------------------------------------------- allocation

COMPATIBLE = {
    ("inbound", InvoiceType.OUT_INVOICE), ("outbound", InvoiceType.IN_INVOICE),
    # refunds paid out / received back
    ("outbound", InvoiceType.OUT_REFUND), ("inbound", InvoiceType.IN_REFUND),
}
NOTE_FOR = {InvoiceType.OUT_INVOICE: InvoiceType.OUT_REFUND, InvoiceType.IN_INVOICE: InvoiceType.IN_REFUND}


def _set_payment_state(inv):
    if inv.amount_residual == 0:
        inv.payment_state = PaymentState.PAID
    elif inv.amount_residual < inv.amount_total:
        inv.payment_state = PaymentState.PARTIAL
    else:
        inv.payment_state = PaymentState.NOT_PAID


@transaction.atomic
def allocate(company, inv, amount, user, *, payment=None, credit_note=None, on_date=None):
    """Settle `amount` (invoice currency) of `inv` with a payment or a credit note.
    Posts realised FX gain/loss when rates differ."""
    amount = D(amount)
    inv = Invoice.objects.select_for_update().get(pk=inv.pk)
    if amount <= 0:
        raise BusinessError("Allocation amount must be positive.", "invalid_amount")
    if inv.company_id != company.pk or inv.state != DocState.POSTED:
        raise BusinessError("Invoice must be posted and belong to this company.", "invalid_invoice")
    if amount > inv.amount_residual:
        raise BusinessError(f"Amount {amount} exceeds the open balance {inv.amount_residual} of {inv.number}.",
                            "over_allocation")
    if payment is not None:
        src = Payment.objects.select_for_update().get(pk=payment.pk)
        if (src.direction, inv.move_type) not in COMPATIBLE:
            raise BusinessError("This payment direction cannot settle this document type.", "incompatible")
        available, src_rate = src.amount_unallocated, src.rate
    else:
        src = Invoice.objects.select_for_update().get(pk=credit_note.pk)
        if NOTE_FOR.get(inv.move_type) != src.move_type:
            raise BusinessError("This credit/debit note cannot settle this document type.", "incompatible")
        available, src_rate = src.amount_residual, src.rate
    if src.company_id != company.pk or src.state != DocState.POSTED:
        raise BusinessError("Payment / credit note must be posted.", "invalid_source")
    if src.partner_id != inv.partner_id:
        raise BusinessError("Payment and invoice must belong to the same partner.", "partner_mismatch")
    if src.currency_id != inv.currency_id:
        raise BusinessError("Payment and invoice must be in the same currency.", "currency_mismatch")
    if amount > available:
        raise BusinessError(f"Amount {amount} exceeds the available {available}.", "over_allocation")
    on_date = on_date or timezone.localdate()

    fx_entry = None
    if src_rate != inv.rate:
        fx_entry = _post_fx(company, inv, amount, src_rate, on_date, user)

    alloc = Allocation.objects.create(company=company, invoice=inv, payment=payment if payment else None,
                                      credit_note=src if credit_note else None, amount=amount, date=on_date,
                                      fx_entry=fx_entry, created_by=user)
    inv.amount_residual -= amount
    _set_payment_state(inv)
    inv.save(update_fields=["amount_residual", "payment_state", "updated_at"])
    if payment is not None:
        src.amount_unallocated -= amount
        src.save(update_fields=["amount_unallocated", "updated_at"])
    else:
        src.amount_residual -= amount
        _set_payment_state(src)
        src.save(update_fields=["amount_residual", "payment_state", "updated_at"])
    audit.record("allocate", inv, {"amount": amount, "source": str(src), "fx_entry": fx_entry.number if fx_entry else None})
    if inv.payment_state == PaymentState.PAID:
        emit(company, "invoice.paid" if inv.is_customer else "bill.paid",
             {"id": inv.pk, "number": inv.number, "partner": inv.partner.code})
    return alloc


def _post_fx(company, inv, amount, src_rate, on_date, user):
    """Realised exchange difference on the control account.
    Customer invoice: receiving at a higher rate than invoiced = gain. Vendor bill: paying at a higher rate = loss."""
    inv_base = gl.to_base(company, amount, inv.rate)
    src_base = gl.to_base(company, amount, src_rate)
    diff = src_base - inv_base
    if not diff:
        return None
    st = gl.settings_for(company)
    ctrl = control_account(inv)
    # Is the control account debit-side for this document? (customer invoice / vendor refund)
    debit_side = inv.move_type in (InvoiceType.OUT_INVOICE, InvoiceType.IN_REFUND)
    # The settlement cleared `src_base` from the control account while the document put `inv_base`
    # there. Residual on control = inv_base - src_base (debit_side) -> fix it.
    correction = diff if debit_side else -diff   # + = debit control
    # Debiting the control account means crediting the FX account, i.e. a gain.
    gain = correction > 0
    if correction > 0:
        ctrl_spec = gl.LineSpec(account=ctrl, debit=correction, partner=inv.partner, amount_currency=ZERO)
    else:
        ctrl_spec = gl.LineSpec(account=ctrl, credit=-correction, partner=inv.partner, amount_currency=ZERO)
    fx_acc = gl.require_account(st.fx_gain_account if gain else st.fx_loss_account,
                                "FX gain" if gain else "FX loss")
    other = gl.LineSpec(account=fx_acc, debit=ctrl_spec.credit, credit=ctrl_spec.debit, amount_currency=ZERO,
                        description=f"Realised FX {'gain' if gain else 'loss'} on {inv.number}")
    ctrl_spec.description = other.description
    journal = gl.journal_for(company, "general_journal", "general")
    entry = gl.create_entry(company, journal, on_date, [ctrl_spec, other], user=user,
                            reference=f"FX {inv.number}", narration=other.description,
                            currency=inv.currency_id, rate=src_rate, source=("fx_allocation", inv.pk))
    gl.post_entry(entry, user, allow_control=True)
    return entry


@transaction.atomic
def remove_allocation(alloc, user):
    alloc = Allocation.objects.select_for_update().get(pk=alloc.pk)
    inv = Invoice.objects.select_for_update().get(pk=alloc.invoice_id)
    if alloc.fx_entry_id and alloc.fx_entry.state == EntryState.POSTED:
        gl.reverse_entry(alloc.fx_entry, user, reason=f"Unallocate {inv.number}", allow_source=True)
    inv.amount_residual += alloc.amount
    _set_payment_state(inv)
    inv.save(update_fields=["amount_residual", "payment_state", "updated_at"])
    if alloc.payment_id:
        pay = Payment.objects.select_for_update().get(pk=alloc.payment_id)
        pay.amount_unallocated += alloc.amount
        pay.save(update_fields=["amount_unallocated", "updated_at"])
    else:
        cn = Invoice.objects.select_for_update().get(pk=alloc.credit_note_id)
        cn.amount_residual += alloc.amount
        _set_payment_state(cn)
        cn.save(update_fields=["amount_residual", "payment_state", "updated_at"])
    audit.record("unallocate", inv, {"amount": alloc.amount, "allocation": alloc.pk})
    alloc.delete()


@transaction.atomic
def write_off_invoice(company, inv, amount, user, reason=""):
    """Confirm `amount` (invoice currency) of a customer invoice's open balance as uncollectible:
    Dr Bad debt expense (AccountingSettings.bad_debt_expense_account) / Cr the invoice's own
    receivable control account, then settle the invoice by that amount exactly like a payment or
    credit-note allocation would (see Allocation.write_off_entry) -- so every other open-balance
    computation (aging(), the invoice's own amount_residual) reflects it automatically with no
    separate "written off" bookkeeping anywhere else.

    Posted at the invoice's own exchange rate -- there is no second financial instrument with its
    own rate here (unlike allocate()'s payment/credit-note case), so no realised-FX leg applies.

    Receivables-only: a vendor bill write-off (debt forgiven *by* a vendor) is a different, rarer
    transaction not covered by this function."""
    amount = D(amount)
    inv = Invoice.objects.select_for_update().get(pk=inv.pk)
    if inv.company_id != company.pk or inv.state != DocState.POSTED:
        raise BusinessError("Invoice must be posted and belong to this company.", "invalid_invoice")
    if not inv.is_customer:
        raise BusinessError("Only customer invoices/credit notes can be written off.", "not_receivable")
    if amount <= 0:
        raise BusinessError("Write-off amount must be positive.", "invalid_amount")
    if amount > inv.amount_residual:
        raise BusinessError(f"Amount {amount} exceeds the open balance {inv.amount_residual} of {inv.number}.",
                            "over_allocation")
    on_date = timezone.localdate()
    base_amount = gl.to_base(company, amount, inv.rate)
    st = gl.settings_for(company)
    expense = gl.require_account(st.bad_debt_expense_account, "bad debt expense")
    ctrl = control_account(inv)
    specs = [gl.LineSpec(account=expense, debit=base_amount, partner=inv.partner,
                         description=f"Write-off {inv.number}"),
             gl.LineSpec(account=ctrl, credit=base_amount, partner=inv.partner,
                        description=f"Write-off {inv.number}")]
    entry = gl.create_entry(company, gl.journal_for(company, "general_journal", "general"), on_date, specs,
                            user=user, reference=f"Write-off {inv.number}",
                            narration=reason or f"Bad debt write-off of {inv.number}", source=("write_off", inv.pk))
    entry = gl.post_entry(entry, user, allow_control=True)
    alloc = Allocation.objects.create(company=company, invoice=inv, write_off_entry=entry, amount=amount,
                                      date=on_date, created_by=user)
    inv.amount_residual -= amount
    _set_payment_state(inv)
    inv.save(update_fields=["amount_residual", "payment_state", "updated_at"])
    audit.record("write_off", inv, {"amount": amount, "reason": reason, "entry": entry.number})
    return alloc


# --------------------------------------------------------------------------- reports

BUCKETS = [("current", None, 0), ("1_30", 1, 30), ("31_60", 31, 60), ("61_90", 61, 90), ("over_90", 91, None)]


def aging(company, kind, as_of, sales_rep=None):
    """Open items at `as_of` (only allocations dated on/before as_of count), by days overdue.
    kind: 'receivable' | 'payable'. Amounts in base currency at document rate. Pass `sales_rep`
    to scope to one rep's customers (FC's 2026-12-27 go-live requirements, item 1: "today the
    aging report is by customer only")."""
    types = [InvoiceType.OUT_INVOICE, InvoiceType.OUT_REFUND] if kind == "receivable" else \
        [InvoiceType.IN_INVOICE, InvoiceType.IN_REFUND]
    invs = (Invoice.objects.filter(company=company, state=DocState.POSTED, move_type__in=types, date__lte=as_of)
            .select_related("partner"))
    if sales_rep:
        invs = invs.filter(sales_rep=sales_rep)
    alloc_inv = dict(Allocation.objects.filter(company=company, date__lte=as_of, invoice__in=invs)
                     .values_list("invoice").annotate(s=Sum("amount")))
    alloc_cn = dict(Allocation.objects.filter(company=company, date__lte=as_of, credit_note__in=invs)
                    .values_list("credit_note").annotate(s=Sum("amount")))
    partners = {}
    decimals = company.base_currency.decimals
    for inv in invs:
        open_amt = inv.amount_total - (alloc_inv.get(inv.pk) or ZERO) - (alloc_cn.get(inv.pk) or ZERO)
        if open_amt <= 0:
            continue
        base = round_to(open_amt * inv.rate, decimals)
        days = (as_of - (inv.due_date or inv.date)).days
        row = partners.setdefault(inv.partner_id, {"partner_id": inv.partner_id, "partner": inv.partner.name,
                                                   "code": inv.partner.code, "sales_rep_id": inv.sales_rep_id,
                                                   **{b: ZERO for b, *_ in BUCKETS},
                                                   "total": ZERO, "documents": []})
        if inv.is_refund:
            # Unapplied credit note balance: a credit sitting on the customer's account, not an
            # overdue debt. Report it under "unallocated" (the same key unapplied payments use
            # below) instead of burying a negative amount in whatever aging bucket the credit
            # note's own date happens to land in. Like the unapplied-payment branch further down,
            # the bucket itself holds the positive magnitude of the credit (the frontend renders
            # it in parens to show it's a reduction) while the total is net down by that amount.
            bucket = "unallocated"
            row.setdefault("unallocated", ZERO)
            row["unallocated"] += base
            row["total"] -= base
            signed_base = -base
        else:
            bucket = next(b for b, lo, hi in BUCKETS if (lo is None and days <= 0) or
                          (lo is not None and days >= lo and (hi is None or days <= hi)))
            row[bucket] += base
            row["total"] += base
            signed_base = base
        row["documents"].append({"id": inv.pk, "number": inv.number, "date": inv.date, "due_date": inv.due_date,
                                 "days_overdue": max(days, 0), "currency": inv.currency_id,
                                 "open_amount": str(open_amt), "open_base": str(signed_base), "bucket": bucket})
    # unallocated payments reduce the balance
    pays = Payment.objects.filter(company=company, state=DocState.POSTED, date__lte=as_of,
                                  direction="inbound" if kind == "receivable" else "outbound")
    if sales_rep:
        pays = pays.filter(sales_rep=sales_rep)
    pay_alloc = dict(Allocation.objects.filter(company=company, date__lte=as_of, payment__in=pays)
                     .values_list("payment").annotate(s=Sum("amount")))
    for pay in pays.select_related("partner"):
        unalloc = pay.amount - (pay_alloc.get(pay.pk) or ZERO)
        if unalloc <= 0:
            continue
        base = round_to(unalloc * pay.rate, decimals)
        row = partners.setdefault(pay.partner_id, {"partner_id": pay.partner_id, "partner": pay.partner.name,
                                                   "code": pay.partner.code, "sales_rep_id": pay.sales_rep_id,
                                                   **{b: ZERO for b, *_ in BUCKETS},
                                                   "total": ZERO, "documents": []})
        row.setdefault("unallocated", ZERO)
        row["unallocated"] = row.get("unallocated", ZERO) + base
        row["total"] -= base
    rows = sorted(partners.values(), key=lambda r: -r["total"])
    totals = {b: sum((r[b] for r in rows), ZERO) for b, *_ in BUCKETS}
    totals["unallocated"] = sum((r.get("unallocated", ZERO) for r in rows), ZERO)
    totals["total"] = sum((r["total"] for r in rows), ZERO)

    def s(r):
        return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in r.items()}
    return {"as_of": as_of, "kind": kind, "buckets": [b for b, *_ in BUCKETS], "rows": [s(r) for r in rows],
            "totals": s(totals)}


def sales_by_rep(company, date_from, date_to):
    """FC's 2026-12-27 go-live requirements, item 1: "the sales team and management review these
    monthly" -- sales (posted customer invoices, net of credit notes) and collections (posted
    inbound payments) for the period, by sales representative. Amounts in base currency.
    Documents with no rep set land in a dedicated "(unassigned)" row rather than being dropped,
    so the total always reconciles to the ordinary (not-by-rep) totals."""
    from django.db.models import F

    from apps.partners.models import SalesRep
    reps = {r.pk: r for r in SalesRep.objects.filter(company=company)}
    sales = defaultdict(lambda: ZERO)
    invs = Invoice.objects.filter(company=company, state=DocState.POSTED, date__gte=date_from, date__lte=date_to,
                                  move_type__in=CUSTOMER_TYPES)
    for r in invs.values("sales_rep_id", "move_type").annotate(s=Sum(F("amount_total_base"))):
        sign = Decimal(-1) if r["move_type"] in REFUND_TYPES else Decimal(1)
        sales[r["sales_rep_id"]] += sign * (r["s"] or ZERO)
    collections = defaultdict(lambda: ZERO)
    pays = Payment.objects.filter(company=company, state=DocState.POSTED, direction="inbound",
                                  date__gte=date_from, date__lte=date_to)
    for r in pays.values("sales_rep_id").annotate(s=Sum(F("amount") * F("rate"))):
        collections[r["sales_rep_id"]] = r["s"] or ZERO
    rep_ids = set(sales) | set(collections)
    rows = []
    for rep_id in rep_ids:
        rep = reps.get(rep_id)
        rows.append({"sales_rep_id": rep_id, "code": rep.code if rep else "", "name": rep.name if rep else "(unassigned)",
                     "sales": str(sales.get(rep_id, ZERO)), "collections": str(collections.get(rep_id, ZERO))})
    rows.sort(key=lambda r: (r["sales_rep_id"] is None, r["name"]))
    return {"date_from": date_from, "date_to": date_to, "rows": rows,
            "totals": {"sales": str(sum(sales.values(), ZERO)), "collections": str(sum(collections.values(), ZERO))}}


def ecl_aged_receivables(company, as_of):
    """Expected Credit Loss (ECL) provision: each AR aging bucket x the matching
    AccountingSettings.ecl_rate_* percentage (AccountingSettingsView/Settings page). Rates default
    to a standard conservative simplified-approach matrix (0% / 5% / 10% / 25% / 50%) -- each
    company's FC/controller should review and override these per their own loss history."""
    ag = aging(company, "receivable", as_of)
    st = gl.settings_for(company)
    rates = {"current": st.ecl_rate_current, "1_30": st.ecl_rate_1_30, "31_60": st.ecl_rate_31_60,
             "61_90": st.ecl_rate_61_90, "over_90": st.ecl_rate_over_90}
    decimals = company.base_currency.decimals
    rows, total_balance, total_provision = [], ZERO, ZERO
    for r in ag["rows"]:
        buckets, provision = {}, ZERO
        for b, *_ in BUCKETS:
            bal = D(r[b])
            prov = round_to(bal * rates[b] / 100, decimals)
            buckets[b] = {"balance": str(bal), "rate": str(rates[b]), "provision": str(prov)}
            provision += prov
        rows.append({"partner_id": r["partner_id"], "partner": r["partner"], "code": r["code"],
                     "buckets": buckets, "total_balance": r["total"], "total_provision": str(provision)})
        total_balance += D(r["total"])
        total_provision += provision
    return {"as_of": as_of, "rates": {k: str(v) for k, v in rates.items()}, "rows": rows,
            "total_balance": str(total_balance), "total_provision": str(total_provision)}


def subledger_reconciliation(company, as_of):
    """Proves AR/AP sub-ledger (open documents) equals the GL control accounts."""
    from apps.ledger.models import JournalLine
    st = gl.settings_for(company)
    out = {}
    for kind, acc_type in (("receivable", "receivable"), ("payable", "payable")):
        ag = aging(company, kind, as_of)
        sub = D(ag["totals"]["total"])
        gl_bal = JournalLine.objects.filter(company=company, posted=True, date__lte=as_of,
                                            account__account_type=acc_type).exclude(
            entry__source_type="fx_revaluation").aggregate(
            d=Sum("debit"), c=Sum("credit"))
        bal = (gl_bal["d"] or ZERO) - (gl_bal["c"] or ZERO)
        if kind == "payable":
            bal = -bal
        out[kind] = {"subledger": str(sub), "general_ledger": str(bal), "difference": str(bal - sub),
                     "reconciled": bal == sub}
    return {"as_of": as_of, **out}


def form41_deadlines_in(start, end):
    """Every Form 41 filing/payment deadline falling within [start, end] -- the FC's own review
    comment states the rule directly (quarterly, filed and paid by the end of April, July, October
    and January), so unlike the non-resident WHT rate or the company-specific 2%/5% categories,
    this one needs no tax-advisor confirmation before being surfaced as a reminder."""
    deadlines = []
    for year in range(start.year, end.year + 1):
        for month in (1, 4, 7, 10):
            d = date(year, month, monthrange(year, month)[1])
            if start <= d <= end:
                deadlines.append(d)
    return deadlines


def withholding_report(company, date_from, date_to, scope="purchase"):
    """scope=purchase: tax we withheld from vendors — Form 41 (quarterly, with the payment to the ETA).
    scope=sale: tax customers withheld from us — collect their certificates; credit against income tax."""
    from apps.ledger.models import JournalLine
    types = ["in_invoice", "in_refund"] if scope == "purchase" else ["out_invoice", "out_refund"]
    lines = (InvoiceLine.objects.filter(invoice__company=company, invoice__state=DocState.POSTED,
                                        invoice__move_type__in=types, invoice__date__gte=date_from,
                                        invoice__date__lte=date_to, wht_amount__gt=0)
             .select_related("invoice", "invoice__partner", "withholding_tax"))
    rows = {}
    for ln in lines:
        inv = ln.invoice
        sign = -1 if inv.is_refund else 1
        key = (inv.partner_id, ln.withholding_tax_id)
        r = rows.setdefault(key, {"partner": inv.partner.name, "partner_code": inv.partner.code,
                                  "tax_number": inv.partner.tax_number, "national_id": inv.partner.national_id,
                                  "tax": ln.withholding_tax.name, "eta_subtype": ln.withholding_tax.eta_subtype,
                                  "rate": str(ln.withholding_tax.rate), "base": ZERO, "withheld": ZERO,
                                  "documents": []})
        r["base"] += sign * gl.to_base(company, ln.subtotal, inv.rate)
        r["withheld"] += sign * gl.to_base(company, ln.wht_amount, inv.rate)
        if inv.number not in r["documents"]:
            r["documents"].append(inv.number)
    out = sorted(rows.values(), key=lambda r: r["partner"])
    total = sum((r["withheld"] for r in out), ZERO)
    acc_type = "wht_payable" if scope == "purchase" else "wht_receivable"
    agg = JournalLine.objects.filter(company=company, posted=True, date__gte=date_from, date__lte=date_to,
                                     account__account_type=acc_type).aggregate(d=Sum("debit"), c=Sum("credit"))
    gl_move = (agg["c"] or ZERO) - (agg["d"] or ZERO)
    if scope == "sale":
        gl_move = -gl_move
    for r in out:
        r["base"], r["withheld"] = str(r["base"]), str(r["withheld"])
    return {"scope": scope, "date_from": date_from, "date_to": date_to, "rows": out, "total_withheld": str(total),
            "gl_movement": str(gl_move),
            "note": ("Form 41: submit quarterly with payment to the Tax Authority by the end of the month following "
                     "the quarter. Only payments to a vendor above EGP 300 are subject (verify current rules).")
            if scope == "purchase" else "Request withholding certificates from customers; credit them against "
                                        "corporate income tax."}


def _vat_net(company, date_from, date_to):
    """Net VAT (output - input, Dr/Cr sign: positive = payable) for a date range -- the same
    per-tax-code aggregate vat_return builds rows from, but totals only. Used to look back at
    prior months for the refund-eligibility check below without re-building row detail nobody
    asked for."""
    from apps.ledger.models import Tax
    net = ZERO
    for scope, types in (("sale", ("out_invoice", "out_refund")), ("purchase", ("in_invoice", "in_refund"))):
        sign = 1 if scope == "sale" else -1
        for tax in Tax.objects.filter(company=company, scope=scope, kind="vat"):
            for ln in InvoiceLine.objects.filter(invoice__company=company, invoice__state=DocState.POSTED,
                                                 invoice__move_type__in=types, invoice__date__gte=date_from,
                                                 invoice__date__lte=date_to, tax=tax).select_related("invoice"):
                s = -1 if ln.invoice.is_refund else 1
                net += sign * s * gl.to_base(company, ln.tax_amount, ln.invoice.rate)
    return net


def vat_credit_refund_status(company, date_from, date_to, lookback_months=6):
    """Item #19 (Law 149/2026, FC review Section 10): a VAT credit balance outstanding for more
    than four *consecutive* (monthly) periods becomes refundable rather than merely carried
    forward. Only meaningful when [date_from, date_to] is exactly one calendar month -- the
    cadence the return is actually filed at (see vat_return's own note) -- so a custom multi-month
    range returns None rather than a misleading answer. Walks back from that month counting the
    unbroken credit streak (capped at `lookback_months` so a company that's been in credit for
    years doesn't trigger unbounded queries); eligible once that streak reaches 4. The executive
    regulations for the refund claim process itself hadn't been issued as of this law's
    drafting -- so this flags eligibility for the accountant to act on, it doesn't file anything."""
    if date_from.day != 1 or date_to != date_from.replace(day=monthrange(date_from.year, date_from.month)[1]):
        return None
    streak, history, d = 0, [], date_from
    for _ in range(lookback_months):
        m_end = d.replace(day=monthrange(d.year, d.month)[1])
        net = _vat_net(company, d, m_end)
        history.append({"month": d.strftime("%Y-%m"), "net_vat": str(net),
                        "position": "payable" if net >= 0 else "credit"})
        if net >= 0:
            break
        streak += 1
        d = (d.replace(day=1) - timedelta(days=1)).replace(day=1)
    history.reverse()
    return {"consecutive_credit_months": streak, "refund_eligible": streak >= 4, "history": history,
            "note": ("Four or more consecutive months in VAT credit: this balance is refundable, not just "
                     "carried forward. The executive regulations for the claim process hadn't been issued "
                     "as of this law's drafting -- confirm the current filing procedure with your tax advisor.")
            if streak >= 4 else
            f"{streak} consecutive month(s) in VAT credit so far; refundable once this reaches 4."}


def vat_return(company, date_from, date_to):
    """Egyptian VAT return (Law 67/2016) working paper: sales and purchases by tax rate/type."""
    from apps.ledger.models import Tax
    rows = []
    totals = {"output": ZERO, "input": ZERO}
    for scope in ("sale", "purchase"):
        types = ["out_invoice", "out_refund"] if scope == "sale" else ["in_invoice", "in_refund"]
        for tax in Tax.objects.filter(company=company, scope=scope, kind="vat"):
            agg = defaultdict(lambda: ZERO)
            for ln in InvoiceLine.objects.filter(invoice__company=company, invoice__state=DocState.POSTED,
                                                 invoice__move_type__in=types, invoice__date__gte=date_from,
                                                 invoice__date__lte=date_to, tax=tax).select_related("invoice"):
                s = -1 if ln.invoice.is_refund else 1
                agg["base"] += s * gl.to_base(company, ln.subtotal, ln.invoice.rate)
                agg["tax"] += s * gl.to_base(company, ln.tax_amount, ln.invoice.rate)
            if agg["base"] or agg["tax"]:
                rows.append({"scope": scope, "code": tax.code, "name": tax.name, "rate": str(tax.rate),
                             "eta": f"{tax.eta_type}/{tax.eta_subtype}".strip("/"), "base": str(agg["base"]),
                             "tax": str(agg["tax"])})
                totals["output" if scope == "sale" else "input"] += agg["tax"]
    net = totals["output"] - totals["input"]
    return {"date_from": date_from, "date_to": date_to, "rows": rows, "output_vat": str(totals["output"]),
            "input_vat": str(totals["input"]), "net_vat": str(net),
            "position": "payable" if net >= 0 else "credit carried forward",
            "refund_status": vat_credit_refund_status(company, date_from, date_to),
            "note": "Monthly return. Input VAT is deductible only with a valid tax invoice (e-invoice on ETA). "
                    "Verify the filing deadline and form with your tax advisor."}
