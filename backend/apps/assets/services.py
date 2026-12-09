"""Fixed assets (EAS 10): register, monthly depreciation, disposal; tax depreciation per
Egyptian Income Tax Law 91/2005 art. 25 for the tax-return reconciliation."""
import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum

from apps.core import audit
from apps.core.exceptions import BusinessError
from apps.core.money import ZERO, D, round_to
from apps.ledger import services as gl
from apps.ledger.models import JournalLine

from .models import Asset, AssetCategory, AssetState, AssetUnderConstruction, AucState, DepreciationLine, Lease, \
    LeaseCategory, LeaseScheduleLine, LeaseState, Method, TaxMethod


def month_end(d):
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def add_months(d, n):
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, calendar.monthrange(y, m)[1])


def months_between(a, b):
    """Whole months from month of a to month of b."""
    return (b.year - a.year) * 12 + (b.month - a.month)


# (name, name_ar, asset, accumulated, expense, method, life months, declining %, tax method, tax rate)
DEFAULT_CATEGORIES = [
    ("Land", "أراضي", "120101", None, None, Method.STRAIGHT_LINE, 1, 0, TaxMethod.NONE, 0),
    ("Buildings", "مباني وإنشاءات", "120102", "120202", "520501", Method.STRAIGHT_LINE, 600, 0,
     TaxMethod.STRAIGHT_ON_COST, 5),
    ("Machinery & Equipment", "آلات ومعدات", "120103", "120203", "520501", Method.STRAIGHT_LINE, 120, 0,
     TaxMethod.POOL_DECLINING, 25),
    ("Motor Vehicles", "وسائل نقل وانتقال", "120104", "120204", "520501", Method.STRAIGHT_LINE, 60, 0,
     TaxMethod.POOL_DECLINING, 25),
    ("Furniture & Fixtures", "أثاث وتجهيزات", "120105", "120205", "520501", Method.STRAIGHT_LINE, 120, 0,
     TaxMethod.POOL_DECLINING, 25),
    ("Computers & IT", "حاسبات آلية ونظم معلومات", "120106", "120206", "520501", Method.STRAIGHT_LINE, 36, 0,
     TaxMethod.POOL_DECLINING, 50),
    ("Software & Licences", "برامج وتراخيص", "120301", "120302", "520502", Method.STRAIGHT_LINE, 36, 0,
     TaxMethod.POOL_DECLINING, 50),
]


def ensure_default_categories(company, acc):
    for name, ar, a, ac, ex, method, life, dr, tm, tr in DEFAULT_CATEGORIES:
        if a not in acc:
            continue
        AssetCategory.objects.get_or_create(company=company, name=name, defaults=dict(
            name_ar=ar, asset_account=acc[a], accumulated_account=acc.get(ac) if ac else None,
            expense_account=acc.get(ex) if ex else None, method=method, useful_life_months=life,
            declining_rate=dr, tax_method=tm, tax_rate_pct=tr))


def ensure_default_lease_category(company, acc):
    codes = ("120501", "120502", "220104", "530107", "520503")
    if not all(c in acc for c in codes):
        return
    LeaseCategory.objects.get_or_create(company=company, name="Leases", defaults=dict(
        name_ar="عقود الإيجار", rou_asset_account=acc["120501"],
        accumulated_amortization_account=acc["120502"], lease_liability_account=acc["220104"],
        interest_expense_account=acc["530107"], amortization_expense_account=acc["520503"]))


@transaction.atomic
def compute_schedule(asset):
    """(Re)build the unposted part of the schedule. Posted lines are never touched."""
    asset.lines.filter(posted=False).delete()
    if not asset.category.accumulated_account_id:  # land: not depreciated
        return []
    decimals = asset.company.base_currency.decimals
    posted = list(asset.lines.filter(posted=True).order_by("date"))
    start = month_end(asset.depreciation_start or asset.in_service_date)
    if posted:
        start = add_months(posted[-1].date, 1)
    elapsed = months_between(asset.in_service_date, start)
    remaining = asset.useful_life_months - elapsed
    nbv = asset.cost - asset.opening_accumulated - sum((l.amount for l in posted), ZERO)
    depreciable = nbv - asset.salvage_value
    out = []
    if depreciable <= 0 or remaining <= 0:
        return out
    if asset.method == Method.STRAIGHT_LINE:
        # Round the *cumulative* target each month and post the increment over what's already in `out`,
        # rather than a constant monthly amount plus a final plug. A constant rounded monthly amount
        # drifts: whenever rounding pushes it even slightly high, that excess compounds every month, and
        # by the last period the plug (depreciable - monthly * (remaining - 1)) goes negative and gets
        # silently dropped by the `amt > 0` check below -- losing a period of depreciation and
        # over-stating every month before it. That's most visible on small remaining balances spread over
        # many months (e.g. an asset nearing the end of its life), and since every default category's
        # useful life is a whole number of years starting in January, the dropped period is reliably the
        # last one -- November or December. The cumulative method telescopes exactly to `depreciable` and
        # each increment is guaranteed >= 0, since the running target never decreases.
        cumulative = ZERO
        for i in range(remaining):
            target = round_to(depreciable * (i + 1) / remaining, decimals)
            amt = target - cumulative
            if amt > 0:
                out.append(DepreciationLine(asset=asset, date=add_months(start, i), amount=amt))
                cumulative += amt
    else:
        rate = D(asset.declining_rate) / Decimal(1200)
        left = depreciable
        for i in range(remaining):
            amt = left if i == remaining - 1 else min(left, round_to((nbv - (depreciable - left)) * rate, decimals))
            if amt <= 0:
                break
            out.append(DepreciationLine(asset=asset, date=add_months(start, i), amount=amt))
            left -= amt
    DepreciationLine.objects.bulk_create(out)
    return out


@transaction.atomic
def confirm(asset, user):
    asset = Asset.objects.select_for_update().select_related("category").get(pk=asset.pk)
    if asset.state != AssetState.DRAFT:
        raise BusinessError("Only draft assets can be confirmed.", "invalid_state")
    cat = asset.category
    if cat.accumulated_account_id and not cat.expense_account_id:
        raise BusinessError(f"Category {cat} needs a depreciation expense account.", "missing_account")
    if asset.in_service_date < asset.acquisition_date:
        raise BusinessError("In-service date cannot be before acquisition date.", "invalid_date")
    if asset.opening_accumulated >= asset.cost - asset.salvage_value and asset.opening_accumulated:
        asset.state = AssetState.FULLY_DEPRECIATED
    else:
        asset.state = AssetState.RUNNING
    asset.save(update_fields=["state", "updated_at"])
    schedule = compute_schedule(asset)
    audit.record("confirm", asset, {"cost": asset.cost, "life": asset.useful_life_months,
                                     "schedule_lines": len(schedule),
                                     "schedule_total": sum((l.amount for l in schedule), ZERO)})
    return asset


@transaction.atomic
def run_depreciation(company, up_to, user, assets=None):
    """Post every unposted depreciation line dated on or before `up_to`: one journal entry per month."""
    qs = (DepreciationLine.objects.select_for_update()
          .filter(asset__company=company, posted=False, date__lte=up_to, asset__state=AssetState.RUNNING)
          .select_related("asset", "asset__category").order_by("date", "asset__code"))
    if assets is not None:
        qs = qs.filter(asset__in=assets)
    by_month = defaultdict(list)
    for ln in qs:
        by_month[ln.date].append(ln)
    journal = gl.journal_for(company, "depreciation_journal", "depreciation")
    entries = []
    for d in sorted(by_month):
        lines = by_month[d]
        specs = []
        for ln in lines:
            a, cat = ln.asset, ln.asset.category
            specs.append(gl.LineSpec(account=cat.expense_account, debit=ln.amount, cost_center=a.cost_center,
                                     description=f"Depreciation {a.code} {a.name}"[:255]))
            specs.append(gl.LineSpec(account=cat.accumulated_account, credit=ln.amount,
                                     description=f"Depreciation {a.code}"))
        entry = gl.create_entry(company, journal, d, specs, user=user, reference=f"DEP {d:%Y-%m}",
                                narration=f"Depreciation for {d:%B %Y} ({len(lines)} assets)",
                                source=("depreciation", int(d.strftime("%Y%m"))))
        gl.post_entry(entry, user, allow_control=True)
        for ln in lines:
            ln.posted, ln.entry = True, entry
            ln.save(update_fields=["posted", "entry"])
        entries.append(entry)
    for a in Asset.objects.filter(company=company, state=AssetState.RUNNING):
        if not a.lines.filter(posted=False).exists() and a.category.accumulated_account_id:
            a.state = AssetState.FULLY_DEPRECIATED
            a.save(update_fields=["state", "updated_at"])
    if entries:
        audit.record("run_depreciation", entries[-1], {"up_to": up_to, "entries": [e.number for e in entries]})
    return entries


@transaction.atomic
def create_disposal_invoice(asset, on_date, partner, product, tax, proceeds, user):
    """Item #15 -- draft a normal customer invoice to sell this asset, instead of the old
    workaround of invoicing the buyer separately with no link back to the asset. Posting it
    (through the ordinary customer-invoice flow: VAT, ETA e-invoicing, approval) is a separate,
    deliberate step -- dispose() below only accepts it once posted. The line is booked against
    the asset's own cost account (not a revenue account) so dispose() can net the two postings
    together without double-counting the proceeds; see dispose()'s docstring."""
    asset = Asset.objects.select_for_update().select_related("category", "company").get(pk=asset.pk)
    if asset.state not in (AssetState.RUNNING, AssetState.FULLY_DEPRECIATED):
        raise BusinessError("Only assets in service can be disposed.", "invalid_state")
    if asset.sale_invoice_id:
        raise BusinessError("This asset already has a disposal invoice.", "already_invoiced")
    proceeds = D(proceeds)
    if proceeds <= 0:
        raise BusinessError("Proceeds must be positive to invoice a buyer.", "invalid_amount")
    from apps.billing.models import Invoice, InvoiceLine, InvoiceType
    inv = Invoice.objects.create(company=asset.company, move_type=InvoiceType.OUT_INVOICE, partner=partner,
                                 date=on_date, currency_id=asset.company.base_currency_id,
                                 reference=f"Sale of fixed asset {asset.code}", created_by=user)
    InvoiceLine.objects.create(invoice=inv, description=f"Sale of fixed asset {asset.code} — {asset.name}",
                               product=product, account=asset.category.asset_account, quantity=1,
                               unit_price=proceeds, tax=tax)
    asset.sale_invoice = inv
    asset.save(update_fields=["sale_invoice", "updated_at"])
    audit.record("create_disposal_invoice", asset, {"invoice": inv.pk, "proceeds": str(proceeds)})
    return inv


def check_vat_suspension_clawback(asset, on_date, user):
    """Item #18 -- Law 149/2026: VAT suspended on qualifying production machinery/equipment/
    medical devices is clawed back if the asset is disposed of within five years of acquisition.
    A Financial Controller (level 4+) -- same convention as billing.services._three_way_match's
    price-tolerance check and ledger.services.check_overdraft's "block" tier -- can still confirm
    the disposal; everyone else is blocked so the clawback filing with the tax authority isn't
    missed."""
    if not asset.vat_suspended_amount:
        return
    a = asset.acquisition_date
    y = a.year + 5
    five_years = a.replace(year=y, day=min(a.day, calendar.monthrange(y, a.month)[1]))
    if on_date < five_years and user.level_for(asset.company_id) < 4:
        raise BusinessError(
            f"{asset.code} had {asset.vat_suspended_amount:,.2f} of VAT suspended under Law 149/2026 on "
            f"{asset.vat_suspension_date}; disposing of it before {five_years} claws that VAT back. A "
            "Financial Controller (level 4+) must confirm this disposal.", "vat_suspension_clawback")


@transaction.atomic
def dispose(asset, on_date, proceeds, proceeds_account, user, reason=""):
    """Sale or scrapping. Depreciation is posted up to the disposal date first.
    Dr Accumulated depreciation, Dr Proceeds account, Cr Asset cost, ± gain/loss on disposal.

    Item #15 -- if create_disposal_invoice() drafted (and the normal invoice-posting flow has
    since posted) a customer invoice for this asset, pass proceeds_account=None; `proceeds` must
    match that invoice's line amount. Output VAT, ETA e-invoicing, approval and the buyer's
    receivable balance were already booked by posting the invoice, which credited the asset's own
    cost account for `proceeds` -- so the disposal entry below only needs to clear the *remaining*
    cost (asset.cost - proceeds) instead of the full cost, and skips the separate cash/bank line
    entirely. The gain/loss plug formula is unchanged either way."""
    # `sale_invoice` is nullable -- select_related would turn this into a LEFT OUTER JOIN, and
    # Postgres refuses "SELECT ... FOR UPDATE" across the nullable side of an outer join (see the
    # same restriction on ChequeInstalmentPlan.invoice in billing.services.generate_instalment_
    # cheques). It stays out of this select_related; Django just issues one extra SELECT for it
    # the first time asset.sale_invoice is accessed below, which is harmless here.
    asset = Asset.objects.select_for_update().select_related("category", "company").get(pk=asset.pk)
    company = asset.company
    if asset.state not in (AssetState.RUNNING, AssetState.FULLY_DEPRECIATED):
        raise BusinessError("Only assets in service can be disposed.", "invalid_state")
    proceeds = D(proceeds)
    if proceeds < 0:
        raise BusinessError("Proceeds cannot be negative.", "invalid_amount")
    invoiced = asset.sale_invoice_id is not None
    if invoiced:
        if proceeds_account is not None:
            raise BusinessError("A disposal invoice already covers the proceeds; leave the account blank.",
                                "invalid_account")
        inv = asset.sale_invoice
        if inv.state != "posted":
            raise BusinessError("The disposal invoice must be posted before the asset can be disposed.",
                                "invoice_not_posted")
        line = inv.lines.get()
        if line.account_id != asset.category.asset_account_id or line.subtotal != proceeds:
            raise BusinessError("Proceeds must match the posted disposal invoice's line amount.",
                                "proceeds_mismatch")
    elif proceeds and (proceeds_account is None or proceeds_account.reconcilable or proceeds_account.is_group):
        raise BusinessError("Choose a bank, cash or other-receivable account for the proceeds "
                            "(invoice the buyer separately if needed).", "invalid_account")
    check_vat_suspension_clawback(asset, on_date, user)
    run_depreciation(company, on_date, user, assets=[asset])
    asset.lines.filter(posted=False).delete()
    cat = asset.category
    accumulated = asset.accumulated
    nbv = asset.cost - accumulated
    result = proceeds - nbv  # + gain, - loss
    st = gl.settings_for(company)
    asset_remaining = asset.cost - (proceeds if invoiced else ZERO)
    specs = [gl.LineSpec(account=cat.asset_account, debit=-asset_remaining if asset_remaining < 0 else ZERO,
                         credit=asset_remaining if asset_remaining >= 0 else ZERO,
                         description=f"Disposal {asset.code}")]
    if accumulated:
        specs.append(gl.LineSpec(account=cat.accumulated_account, debit=accumulated,
                                 description=f"Disposal {asset.code} — accumulated depreciation"))
    if not invoiced and proceeds:
        specs.append(gl.LineSpec(account=proceeds_account, debit=proceeds, description=f"Proceeds {asset.code}"))
    if result > 0:
        specs.append(gl.LineSpec(account=gl.require_account(st.asset_disposal_gain_account, "gain on disposal"),
                                 credit=result, description=f"Gain on disposal {asset.code}"))
    elif result < 0:
        specs.append(gl.LineSpec(account=gl.require_account(st.asset_disposal_loss_account, "loss on disposal"),
                                 debit=-result, description=f"Loss on disposal {asset.code}"))
    entry = gl.create_entry(company, gl.journal_for(company, "general_journal", "general"), on_date, specs,
                            user=user, reference=f"Disposal {asset.code}",
                            narration=reason or f"Disposal of fixed asset {asset}", source=("asset", asset.pk))
    gl.post_entry(entry, user, allow_control=True)
    asset.state = AssetState.DISPOSED
    asset.disposal_date, asset.disposal_proceeds, asset.disposal_entry = on_date, proceeds, entry
    asset.save()
    audit.record("dispose", asset, {"proceeds": proceeds, "nbv": nbv, "result": result, "entry": entry.number})
    return asset


@transaction.atomic
def create_from_bill_line(line, user, category=None, code=None):
    """Register a fixed asset from a posted vendor-bill line that was booked to a fixed-asset account."""
    inv = line.invoice
    if inv.state != "posted" or inv.move_type != "in_invoice":
        raise BusinessError("The bill must be posted.", "invalid_state")
    if line.account.account_type not in ("fixed_asset", "non_current_asset", "biological_asset"):
        raise BusinessError("This bill line was not booked to a fixed-asset account.", "not_capex")
    if Asset.objects.filter(bill_line=line).exists():
        raise BusinessError("An asset already exists for this bill line.", "duplicate")
    category = category or AssetCategory.objects.filter(company=inv.company, asset_account=line.account).first()
    if not category:
        raise BusinessError("No asset category uses this account. Choose a category.", "no_category")
    cost = gl.to_base(inv.company, line.subtotal, inv.rate)
    n = Asset.objects.filter(company=inv.company).count() + 1
    asset = Asset.objects.create(
        company=inv.company, code=code or f"FA-{n:05d}", name=line.description[:200], category=category,
        acquisition_date=inv.date, in_service_date=inv.date, cost=cost, useful_life_months=category.useful_life_months,
        method=category.method, declining_rate=category.declining_rate, cost_center=line.cost_center,
        bill_line=line, created_by=user)
    audit.record("create_from_bill", asset, {"bill": inv.number, "cost": cost})
    return asset


def unregistered_capex(company):
    """Posted bill lines on fixed-asset accounts with no asset record — a month-end control."""
    from apps.billing.models import InvoiceLine
    return (InvoiceLine.objects.filter(invoice__company=company, invoice__state="posted", invoice__move_type="in_invoice",
                                       account__account_type__in=["fixed_asset", "non_current_asset", "biological_asset"],
                                       asset__isnull=True).select_related("invoice", "account"))


def unattached_wip_costs(company):
    """Posted bill lines on a capital-WIP account not yet attached to any construction-in-progress
    project -- the item #22 analogue of unregistered_capex() above, for costs that haven't even
    reached the construction-project stage yet."""
    from apps.billing.models import InvoiceLine
    return (InvoiceLine.objects.filter(invoice__company=company, invoice__state="posted", invoice__move_type="in_invoice",
                                       account__account_type="capital_wip", auc__isnull=True)
            .select_related("invoice", "account"))


def auc_accumulated_cost(auc):
    """Base-currency total of every posted vendor-bill line attached to this construction-in-
    progress project -- this is already sitting as a real balance in `auc.wip_account` from
    ordinary bill posting; capitalize_auc() below reclasses exactly this total out to the
    finished asset, never a separately tracked number that could drift from the GL."""
    total = ZERO
    for line in auc.cost_lines.select_related("invoice"):
        total += gl.to_base(auc.company, line.subtotal, line.invoice.rate)
    return total


@transaction.atomic
def attach_bill_line_to_auc(auc, line, user):
    """Tag a posted vendor-bill line booked to this project's WIP account as one of its
    construction costs -- same convention as create_from_bill_line() above for a finished asset,
    except one construction project accumulates many lines over time instead of exactly one."""
    inv = line.invoice
    if inv.state != "posted" or inv.move_type != "in_invoice":
        raise BusinessError("The bill must be posted.", "invalid_state")
    if auc.state != AucState.IN_PROGRESS:
        raise BusinessError("This construction project has already been capitalized.", "invalid_state")
    if line.account_id != auc.wip_account_id:
        raise BusinessError("This bill line was not booked to the construction project's WIP account.", "not_wip")
    if line.auc_id:
        raise BusinessError("This bill line is already attached to a construction project.", "duplicate")
    line.auc = auc
    line.save(update_fields=["auc"])
    audit.record("attach_cost", auc, {"line": line.pk, "bill": inv.number, "amount": str(line.subtotal)})
    return auc


@transaction.atomic
def capitalize_auc(auc, in_service_date, user, code=None):
    """Reclass the accumulated construction cost (Dr the target fixed-asset account, Cr the WIP
    account) and create the resulting Asset -- depreciation is computed from `in_service_date`
    only (see compute_schedule), never from the construction period, which is the whole point of
    keeping the cost in a non-depreciating WIP account until now."""
    auc = AssetUnderConstruction.objects.select_for_update().select_related(
        "target_category", "company", "wip_account").get(pk=auc.pk)
    if auc.state != AucState.IN_PROGRESS:
        raise BusinessError("This construction project has already been capitalized.", "invalid_state")
    cost = auc_accumulated_cost(auc)
    if cost <= 0:
        raise BusinessError("No costs have been attached to this construction project yet.", "no_cost")
    if in_service_date < auc.start_date:
        raise BusinessError("In-service date cannot be before the construction project started.", "invalid_date")
    cat = auc.target_category
    n = Asset.objects.filter(company=auc.company).count() + 1
    asset = Asset.objects.create(
        company=auc.company, code=code or f"FA-{n:05d}", name=auc.name, name_ar=auc.name_ar, category=cat,
        acquisition_date=auc.start_date, in_service_date=in_service_date, cost=cost,
        useful_life_months=cat.useful_life_months, method=cat.method, declining_rate=cat.declining_rate,
        cost_center=auc.cost_center, created_by=user)
    specs = [gl.LineSpec(account=cat.asset_account, debit=cost, description=f"Capitalize {auc.code}"),
             gl.LineSpec(account=auc.wip_account, credit=cost, description=f"Capitalize {auc.code}")]
    entry = gl.create_entry(auc.company, gl.journal_for(auc.company, "general_journal", "general"), in_service_date,
                            specs, user=user, reference=f"Capitalize {auc.code}",
                            narration=f"Capitalize {auc} to {cat.name}", source=("auc", auc.pk))
    gl.post_entry(entry, user, allow_control=True)
    auc.state, auc.capitalized_date, auc.capitalized_asset = AucState.CAPITALIZED, in_service_date, asset
    auc.save(update_fields=["state", "capitalized_date", "capitalized_asset", "updated_at"])
    audit.record("capitalize", auc, {"asset": asset.pk, "cost": str(cost), "entry": entry.number})
    return asset


def register(company, as_of):
    rows = []
    totals = defaultdict(lambda: ZERO)
    for a in Asset.objects.filter(company=company, acquisition_date__lte=as_of).exclude(state=AssetState.DRAFT) \
            .select_related("category"):
        if a.state == AssetState.DISPOSED and a.disposal_date and a.disposal_date <= as_of:
            continue
        dep = a.lines.filter(posted=True, date__lte=as_of).aggregate(s=Sum("amount"))["s"] or ZERO
        acc = a.opening_accumulated + dep
        rows.append({"id": a.pk, "code": a.code, "name": a.name, "name_ar": a.name_ar, "category": a.category.name,
                     "in_service_date": a.in_service_date, "cost": str(a.cost), "accumulated": str(acc),
                     "net_book_value": str(a.cost - acc), "state": a.state, "method": a.method,
                     "useful_life_months": a.useful_life_months, "location": a.location, "custodian": a.custodian,
                     "vat_suspended_amount": str(a.vat_suspended_amount),
                     "vat_suspension_expiry": a.vat_suspension_expiry})
        totals["cost"] += a.cost
        totals["accumulated"] += acc
    # Reconcile with the GL
    def gl_bal(types):
        agg = JournalLine.objects.filter(company=company, posted=True, date__lte=as_of,
                                         account__account_type__in=types).aggregate(d=Sum("debit"), c=Sum("credit"))
        return (agg["d"] or ZERO) - (agg["c"] or ZERO)
    gl_cost = gl_bal(["fixed_asset", "non_current_asset", "biological_asset"])
    gl_acc = -gl_bal(["accumulated_depreciation"])
    return {"as_of": as_of, "rows": rows, "total_cost": str(totals["cost"]),
            "total_accumulated": str(totals["accumulated"]),
            "total_nbv": str(totals["cost"] - totals["accumulated"]),
            "gl_cost": str(gl_cost), "gl_accumulated": str(gl_acc),
            "reconciled": gl_cost == totals["cost"] and gl_acc == totals["accumulated"]}


def tax_depreciation(company, year):
    """Tax depreciation for `year` (calendar year of the tax period) per category, Law 91/2005 art. 25:
    * straight_on_cost: rate × cost of assets in use during the year;
    * pool_declining: rate × depreciation basis, where basis = opening basis + additions − disposal proceeds
      (art. 26). Computed from the first in-service year so the opening basis is consistent.
    Shown next to accounting depreciation; the difference feeds the tax-return adjustment."""
    out = []
    for cat in AssetCategory.objects.filter(company=company):
        assets = list(cat.assets.exclude(state=AssetState.DRAFT))
        if not assets:
            continue
        acct = DepreciationLine.objects.filter(asset__in=assets, posted=True, date__year=year).aggregate(
            s=Sum("amount"))["s"] or ZERO
        rate = D(cat.tax_rate_pct) / 100
        tax = ZERO
        basis_close = None
        if cat.tax_method == TaxMethod.STRAIGHT_ON_COST:
            for a in assets:
                if a.in_service_date.year <= year and not (a.disposal_date and a.disposal_date.year < year):
                    depreciated_before = rate * a.cost * max(0, year - a.in_service_date.year)
                    tax += min(rate * a.cost, max(ZERO, a.cost - depreciated_before))
        elif cat.tax_method == TaxMethod.POOL_DECLINING:
            first = min(a.in_service_date.year for a in assets)
            basis = ZERO
            for y in range(first, year + 1):
                additions = sum((a.cost for a in assets if a.in_service_date.year == y), ZERO)
                proceeds = sum((a.disposal_proceeds for a in assets if a.disposal_date and a.disposal_date.year == y),
                               ZERO)
                basis = max(ZERO, basis + additions - proceeds)
                dep = round_to(basis * rate, 2)
                if y == year:
                    tax = dep
                basis -= dep
            basis_close = basis
        out.append({"category": cat.name, "tax_method": cat.tax_method, "tax_rate_pct": str(cat.tax_rate_pct),
                    "accounting_depreciation": str(acct), "tax_depreciation": str(round_to(tax, 2)),
                    "difference": str(round_to(tax - acct, 2)),
                    "closing_tax_basis": str(round_to(basis_close, 2)) if basis_close is not None else None})
    return {"year": year, "rows": out,
            "note": "Reference computation under Income Tax Law 91/2005 arts. 25–27. Confirm with your tax advisor; "
                    "the optional 30% first-year deduction for production machinery (art. 27) is not applied."}


# --------------------------------------------------------------------------- leases

def _periodic_lease_rate(lease):
    """Simple nominal-rate proportioning, not compounded -- see Lease's docstring for why."""
    return D(lease.discount_rate_annual_pct) / Decimal(100) * Decimal(lease.payment_frequency_months) / Decimal(12)


def _annuity_pv(payment, rate, n):
    """Present value of an ordinary annuity of `n` payments of `payment`, in arrears, at periodic `rate`."""
    if rate == 0:
        return payment * n
    growth = (Decimal(1) + rate) ** n
    return payment * (Decimal(1) - Decimal(1) / growth) / rate


@transaction.atomic
def compute_lease_schedule(lease):
    """(Re)build the unposted tail of both schedule legs together. A line posted on either leg is
    never touched or regenerated -- same invariant as Asset.compute_schedule for DepreciationLine."""
    lease.schedule_lines.filter(posted_liability=False, posted_rou=False).delete()
    decimals = lease.company.base_currency.decimals
    n = lease.lease_term_months // lease.payment_frequency_months
    rate = _periodic_lease_rate(lease)
    remaining = list(lease.schedule_lines.order_by("date"))
    if not remaining:
        lease.liability_opening = round_to(_annuity_pv(lease.payment_amount, rate, n), decimals)
        lease.rou_asset_cost = lease.liability_opening + lease.initial_direct_costs
        lease.save(update_fields=["liability_opening", "rou_asset_cost", "updated_at"])
    start_index = len(remaining)
    balance = remaining[-1].liability_balance_after if remaining else lease.liability_opening
    rou_cumulative = sum((l.rou_amortization_amount for l in remaining), ZERO)
    out = []
    for i in range(start_index, n):
        d = add_months(lease.commencement_date, (i + 1) * lease.payment_frequency_months)
        interest = round_to(balance * rate, decimals)
        principal = lease.payment_amount - interest
        if i == n - 1:
            # Last period: force the liability to zero out exactly, same rationale as the final-
            # period handling in Asset.compute_schedule's straight-line branch.
            principal = balance
            interest = lease.payment_amount - principal
        balance -= principal
        # Cumulative-target rounding for ROU amortization -- exact algorithm reused from
        # Asset.compute_schedule's straight-line branch (apps/assets/services.py:83-100).
        target = round_to(lease.rou_asset_cost * (i + 1) / n, decimals)
        rou_amt = target - rou_cumulative
        rou_cumulative = target
        out.append(LeaseScheduleLine(lease=lease, date=d, payment_amount=lease.payment_amount,
                                     interest_amount=interest, principal_amount=principal,
                                     liability_balance_after=balance, rou_amortization_amount=rou_amt))
    LeaseScheduleLine.objects.bulk_create(out)
    return out


@transaction.atomic
def confirm_lease(lease, user):
    lease = Lease.objects.select_for_update().select_related("category", "lessor", "payment_journal",
                                                              "company").get(pk=lease.pk)
    if lease.state != LeaseState.DRAFT:
        raise BusinessError("Only draft leases can be confirmed.", "invalid_state")
    if lease.lease_term_months <= 12:
        raise BusinessError("Leases of 12 months or less are out of scope for right-of-use accounting -- "
                            "post this as an ordinary rent bill instead.", "short_term_lease")
    if not lease.lessor.is_vendor:
        raise BusinessError(f"{lease.lessor.name} is not a vendor.", "not_vendor")
    j = lease.payment_journal
    if j.company_id != lease.company_id or j.type not in ("bank", "cash") or not j.default_account_id:
        raise BusinessError("Choose a bank or cash journal with a default account.", "invalid_journal")
    compute_lease_schedule(lease)
    cat = lease.category
    # Initial recognition -- the defining entry of on-balance-sheet lease accounting, putting both
    # the ROU asset and the lease liability on the books at commencement. Unlike a purchased fixed
    # asset (recognized when its vendor bill posts, long before confirm() ever runs), a lease has
    # no such prior transaction: this is the only point in the system where the liability is ever
    # established, so it has to be posted here rather than assumed from the stored field alone.
    specs = [gl.LineSpec(account=cat.rou_asset_account, debit=lease.rou_asset_cost,
                         cost_center=lease.cost_center, description=f"Lease commencement {lease.code}"[:255]),
             gl.LineSpec(account=cat.lease_liability_account, credit=lease.liability_opening,
                        partner=lease.lessor, description=f"Lease commencement {lease.code}"[:255])]
    if lease.initial_direct_costs:
        specs.append(gl.LineSpec(account=j.default_account, credit=lease.initial_direct_costs,
                                 description=f"Initial direct costs {lease.code}"[:255]))
    entry = gl.create_entry(lease.company, gl.journal_for(lease.company, "general_journal", "general"),
                            lease.commencement_date, specs, user=user,
                            reference=f"LEASE-COMMENCE {lease.code}",
                            narration=f"Lease commencement {lease.code} — {lease.name}",
                            source=("lease_commencement", lease.pk))
    gl.post_entry(entry, user, allow_control=True)
    lease.state = LeaseState.RUNNING
    lease.save(update_fields=["state", "updated_at"])
    audit.record("confirm", lease, {"liability_opening": str(lease.liability_opening),
                                    "rou_asset_cost": str(lease.rou_asset_cost), "entry": entry.number})
    return lease


@transaction.atomic
def run_lease_amortization(company, up_to, user):
    """Post every unposted lease-schedule line dated on or before `up_to`. Two kinds of entries:
    one ROU-amortization entry per month (non-cash, grouped across leases exactly like
    run_depreciation groups across assets), and one liability/payment entry per lease per period
    (a real cash leg -- different leases may use different payment journals/dates, unlike
    depreciation, which is company-wide and date-uniform)."""
    rou_qs = (LeaseScheduleLine.objects.select_for_update()
             .filter(lease__company=company, posted_rou=False, date__lte=up_to, lease__state=LeaseState.RUNNING)
             .select_related("lease", "lease__category").order_by("date", "lease__code"))
    by_month = defaultdict(list)
    for ln in rou_qs:
        by_month[ln.date].append(ln)
    journal = gl.journal_for(company, "depreciation_journal", "depreciation")
    rou_entries = []
    for d in sorted(by_month):
        lines = by_month[d]
        specs = []
        for ln in lines:
            lease, cat = ln.lease, ln.lease.category
            specs.append(gl.LineSpec(account=cat.amortization_expense_account, debit=ln.rou_amortization_amount,
                                     cost_center=lease.cost_center,
                                     description=f"ROU amortization {lease.code} {lease.name}"[:255]))
            specs.append(gl.LineSpec(account=cat.accumulated_amortization_account, credit=ln.rou_amortization_amount,
                                     description=f"ROU amortization {lease.code}"))
        entry = gl.create_entry(company, journal, d, specs, user=user, reference=f"ROU-AMORT {d:%Y-%m}",
                                narration=f"Right-of-use amortization for {d:%B %Y} ({len(lines)} leases)",
                                source=("lease_rou_amortization", int(d.strftime("%Y%m"))))
        entry = gl.post_entry(entry, user, allow_control=True)
        for ln in lines:
            ln.posted_rou, ln.rou_entry = True, entry
            ln.save(update_fields=["posted_rou", "rou_entry"])
        rou_entries.append(entry)

    liability_qs = (LeaseScheduleLine.objects.select_for_update()
                    .filter(lease__company=company, posted_liability=False, date__lte=up_to,
                           lease__state=LeaseState.RUNNING)
                    .select_related("lease", "lease__category", "lease__payment_journal", "lease__lessor")
                    .order_by("date", "lease__code"))
    liability_entries = []
    for ln in liability_qs:
        lease, cat, j = ln.lease, ln.lease.category, ln.lease.payment_journal
        bank = j.default_account
        # Item #16 precedent -- same overdraft check post_payment runs before an outbound payment.
        gl.check_overdraft(company, bank, ln.date, -ln.payment_amount, user)
        specs = [
            gl.LineSpec(account=cat.interest_expense_account, debit=ln.interest_amount, partner=lease.lessor,
                       cost_center=lease.cost_center, description=f"Lease interest {lease.code}"[:255]),
            gl.LineSpec(account=cat.lease_liability_account, debit=ln.principal_amount, partner=lease.lessor,
                       description=f"Lease liability {lease.code}"[:255]),
            gl.LineSpec(account=bank, credit=ln.payment_amount, description=f"Lease payment {lease.code}"[:255]),
        ]
        entry = gl.create_entry(company, j, ln.date, specs, user=user,
                                reference=f"LEASE {lease.code} {ln.date:%Y-%m}",
                                narration=f"Lease payment {lease.code} — {lease.name}",
                                source=("lease_payment", ln.pk))
        entry = gl.post_entry(entry, user, allow_control=True)
        ln.posted_liability, ln.liability_entry = True, entry
        ln.save(update_fields=["posted_liability", "liability_entry"])
        liability_entries.append(entry)

    for lease in Lease.objects.filter(company=company, state=LeaseState.RUNNING):
        if not lease.schedule_lines.filter(Q(posted_rou=False) | Q(posted_liability=False)).exists():
            lease.state = LeaseState.FULLY_AMORTIZED
            lease.save(update_fields=["state", "updated_at"])
    if rou_entries or liability_entries:
        audit.record("run_lease_amortization", (rou_entries + liability_entries)[-1],
                     {"up_to": str(up_to), "rou_entries": [e.number for e in rou_entries],
                      "liability_entries": [e.number for e in liability_entries]}, company_id=company.pk)
    return {"rou_entries": rou_entries, "liability_entries": liability_entries}


@transaction.atomic
def terminate_lease(lease, on_date, user, penalty=ZERO, penalty_account=None, reason=""):
    """Early termination: catch up amortization to `on_date` first (same precedent as dispose()
    catching up depreciation before computing NBV), then derecognize the ROU asset and lease
    liability at the resulting balances and plug the difference as a gain/loss -- the liability
    side plays the role `proceeds` does in dispose(): extinguishing more liability than the ROU
    asset you write off is a gain, the reverse a loss. An optional cash penalty paid to the lessor
    (or received, if negative) further reduces/increases that result.

    A rate/term/payment change on a lease that keeps running is modify_lease(), not this function --
    see its docstring. This function is specifically for ending the lease altogether."""
    lease = Lease.objects.select_for_update().select_related("category", "lessor", "company").get(pk=lease.pk)
    if lease.state != LeaseState.RUNNING:
        raise BusinessError("Only a running lease can be terminated.", "invalid_state")
    company = lease.company
    penalty = D(penalty)
    if penalty and (penalty_account is None or penalty_account.reconcilable or penalty_account.is_group):
        raise BusinessError("Choose a bank or cash account for the termination penalty.", "invalid_account")
    run_lease_amortization(company, on_date, user)
    lease.refresh_from_db()
    # Any period still due after `on_date` never happens -- same "delete the unposted tail"
    # invariant dispose() applies to an asset's remaining depreciation lines.
    lease.schedule_lines.filter(Q(posted_rou=False) | Q(posted_liability=False)).delete()
    cat = lease.category
    rou_nbv = lease.rou_net_book_value
    liability_outstanding = lease.liability_outstanding
    result = liability_outstanding - rou_nbv - penalty  # +gain, -loss
    st = gl.settings_for(company)
    specs = [gl.LineSpec(account=cat.rou_asset_account, credit=lease.rou_asset_cost,
                         description=f"Termination {lease.code}"[:255])]
    accumulated = lease.posted_rou_amortization
    if accumulated:
        specs.append(gl.LineSpec(account=cat.accumulated_amortization_account, debit=accumulated,
                                 description=f"Termination {lease.code} — accumulated amortization"[:255]))
    if liability_outstanding:
        specs.append(gl.LineSpec(account=cat.lease_liability_account, debit=liability_outstanding,
                                 partner=lease.lessor, description=f"Termination {lease.code}"[:255]))
    if penalty:
        specs.append(gl.LineSpec(account=penalty_account, credit=penalty,
                                 description=f"Termination penalty {lease.code}"[:255]))
    if result > 0:
        specs.append(gl.LineSpec(account=gl.require_account(st.asset_disposal_gain_account,
                                                             "gain on lease termination"),
                                 credit=result, description=f"Gain on termination {lease.code}"[:255]))
    elif result < 0:
        specs.append(gl.LineSpec(account=gl.require_account(st.asset_disposal_loss_account,
                                                             "loss on lease termination"),
                                 debit=-result, description=f"Loss on termination {lease.code}"[:255]))
    entry = gl.create_entry(company, gl.journal_for(company, "general_journal", "general"), on_date, specs,
                            user=user, reference=f"LEASE-TERM {lease.code}",
                            narration=reason or f"Early termination of lease {lease.code} — {lease.name}",
                            source=("lease_termination", lease.pk))
    entry = gl.post_entry(entry, user, allow_control=True)
    lease.state = LeaseState.TERMINATED
    lease.termination_date, lease.termination_penalty, lease.termination_entry = on_date, penalty, entry
    lease.save(update_fields=["state", "termination_date", "termination_penalty", "termination_entry",
                              "updated_at"])
    audit.record("terminate_lease", lease, {"rou_nbv": str(rou_nbv), "liability_outstanding":
                 str(liability_outstanding), "penalty": str(penalty), "result": str(result), "entry": entry.number})
    return lease


@transaction.atomic
def modify_lease(lease, on_date, user, new_remaining_months, new_discount_rate_annual_pct=None,
                 new_payment_amount=None, reason=""):
    """Remeasure a running lease's liability and ROU asset at a new discount rate, remaining term
    and/or payment amount, without ending it -- a rate renegotiation or a term extension, not a
    change in the *scope* of the underlying right of use (see Lease's docstring for that
    distinction; a scope change needs a different, proportionate-derecognition treatment this pass
    doesn't build -- terminate and re-enter instead). Mirrors terminate_lease's shape: catch
    amortization up to `on_date` first, then work from the resulting balances.

    IFRS 16-style mechanics, simplified to match this codebase's existing lease math (simple
    nominal-rate proportioning, straight-line ROU amortization):
    1. The new liability is the PV of the remaining payments at the new rate/payment/term. The
       lease liability account moves by `delta` = new liability − liability outstanding now.
    2. The ROU asset moves by that same `delta`, except it is never allowed to go negative: if
       `delta` is negative and bigger in magnitude than the ROU asset's own carrying amount, the
       ROU asset is capped at zero and the uncovered excess is recognised as a gain (reusing
       AccountingSettings.asset_disposal_gain_account, the same account terminate_lease reuses --
       there is no symmetric loss case, since an *increase* in the liability always has an asset to
       absorb it, never an "overflow").
    3. The remaining schedule is rebuilt from scratch for the new remaining term/rate/payment --
       NOT via compute_lease_schedule, which always resumes from the last schedule line's own
       stored balance and so has no way to reflect a remeasurement; this is a fresh,
       self-contained loop using the same annuity/final-period-plug/cumulative-rounding math.

    `new_remaining_months` is floored to whole payment periods exactly like lease_term_months is
    at confirm time. payment_frequency_months itself is not modifiable here -- the schedule's date
    stepping assumes one constant frequency for the life of the lease; a frequency change needs a
    terminate + re-enter instead, same as a scope change."""
    lease = Lease.objects.select_for_update().select_related("category", "lessor", "payment_journal",
                                                              "company").get(pk=lease.pk)
    if lease.state != LeaseState.RUNNING:
        raise BusinessError("Only a running lease can be modified.", "invalid_state")
    company = lease.company
    freq = lease.payment_frequency_months
    new_remaining_periods = int(new_remaining_months) // freq
    if new_remaining_periods <= 0:
        raise BusinessError("The new remaining term must be at least one full payment period.", "invalid_term")
    new_rate = D(new_discount_rate_annual_pct) if new_discount_rate_annual_pct is not None \
        else lease.discount_rate_annual_pct
    new_payment = D(new_payment_amount) if new_payment_amount is not None else lease.payment_amount
    if new_rate < 0:
        raise BusinessError("Discount rate cannot be negative.", "invalid_rate")
    if new_payment <= 0:
        raise BusinessError("Payment amount must be positive.", "invalid_payment")

    run_lease_amortization(company, on_date, user)
    lease.refresh_from_db()
    if lease.state != LeaseState.RUNNING:
        raise BusinessError("Nothing left to modify -- this lease is already fully amortized up to this date.",
                            "nothing_to_modify")
    # Any period still due after `on_date` never happens under the old terms -- same "delete the
    # unposted tail" invariant terminate_lease/compute_lease_schedule apply.
    lease.schedule_lines.filter(Q(posted_rou=False) | Q(posted_liability=False)).delete()

    decimals = company.base_currency.decimals
    elapsed_periods = lease.schedule_lines.count()
    new_periodic_rate = new_rate / Decimal(100) * Decimal(freq) / Decimal(12)
    liability_before = lease.liability_outstanding
    rou_before = lease.rou_net_book_value
    liability_after = round_to(_annuity_pv(new_payment, new_periodic_rate, new_remaining_periods), decimals)
    delta = liability_after - liability_before
    overflow = rou_before + delta  # negative => the ROU asset would go below zero
    gain = max(ZERO, -overflow)
    rou_delta_applied = delta + gain  # == delta unless capped, in which case it exactly zeroes the ROU asset

    cat = lease.category
    specs = []
    if delta > 0:
        specs.append(gl.LineSpec(account=cat.lease_liability_account, credit=delta, partner=lease.lessor,
                                 description=f"Lease modification {lease.code}"[:255]))
    elif delta < 0:
        specs.append(gl.LineSpec(account=cat.lease_liability_account, debit=-delta, partner=lease.lessor,
                                 description=f"Lease modification {lease.code}"[:255]))
    if rou_delta_applied > 0:
        specs.append(gl.LineSpec(account=cat.rou_asset_account, debit=rou_delta_applied,
                                 description=f"Lease modification {lease.code}"[:255]))
    elif rou_delta_applied < 0:
        specs.append(gl.LineSpec(account=cat.rou_asset_account, credit=-rou_delta_applied,
                                 description=f"Lease modification {lease.code}"[:255]))
    entry = None
    if gain:
        st = gl.settings_for(company)
        specs.append(gl.LineSpec(account=gl.require_account(st.asset_disposal_gain_account,
                                                             "gain on lease modification"),
                                 credit=gain, description=f"Gain on lease modification {lease.code}"[:255]))
    if specs:
        entry = gl.create_entry(company, gl.journal_for(company, "general_journal", "general"), on_date, specs,
                                user=user, reference=f"LEASE-MOD {lease.code}",
                                narration=reason or f"Modification of lease {lease.code} — {lease.name}",
                                source=("lease_modification", lease.pk))
        entry = gl.post_entry(entry, user, allow_control=True)

    rou_after = rou_before + rou_delta_applied
    balance = liability_after
    rou_cumulative = ZERO
    out = []
    for i in range(new_remaining_periods):
        d = add_months(lease.commencement_date, (elapsed_periods + i + 1) * freq)
        interest = round_to(balance * new_periodic_rate, decimals)
        principal = new_payment - interest
        if i == new_remaining_periods - 1:
            principal = balance  # final-period plug, same rationale as compute_lease_schedule's
            interest = new_payment - principal
        balance -= principal
        target = round_to(rou_after * (i + 1) / new_remaining_periods, decimals)
        rou_amt = target - rou_cumulative
        rou_cumulative = target
        out.append(LeaseScheduleLine(lease=lease, date=d, payment_amount=new_payment, interest_amount=interest,
                                     principal_amount=principal, liability_balance_after=balance,
                                     rou_amortization_amount=rou_amt))
    LeaseScheduleLine.objects.bulk_create(out)

    lease.liability_opening += delta
    lease.rou_asset_cost += rou_delta_applied
    lease.discount_rate_annual_pct = new_rate
    lease.payment_amount = new_payment
    lease.lease_term_months = (elapsed_periods + new_remaining_periods) * freq
    lease.save(update_fields=["liability_opening", "rou_asset_cost", "discount_rate_annual_pct", "payment_amount",
                              "lease_term_months", "updated_at"])
    audit.record("modify_lease", lease, {"on_date": str(on_date), "delta": str(delta), "gain": str(gain),
                 "new_remaining_months": str(new_remaining_months), "new_discount_rate_annual_pct": str(new_rate),
                 "new_payment_amount": str(new_payment), "entry": entry.number if entry else None})
    return lease


def lease_register(company, as_of):
    """Reporting analogue of register(): ROU net book value, outstanding liability, and the
    liability's current portion (principal due within 12 months of `as_of`) -- this is where the
    current/non-current liability split lives, deliberately as a report rather than a GL
    reclassification (see Lease's docstring, scope decision #6)."""
    rows = []
    cutoff = add_months(as_of, 12)
    for lease in (Lease.objects.filter(company=company, state__in=[LeaseState.RUNNING, LeaseState.FULLY_AMORTIZED])
                  .select_related("lessor", "category")):
        current_portion = (lease.schedule_lines.filter(posted_liability=False, date__lte=cutoff)
                           .aggregate(s=Sum("principal_amount"))["s"] or ZERO)
        rows.append({"id": lease.pk, "code": lease.code, "name": lease.name, "lessor": lease.lessor.name,
                    "state": lease.state, "rou_net_book_value": str(lease.rou_net_book_value),
                    "liability_outstanding": str(lease.liability_outstanding),
                    "liability_current_portion": str(current_portion)})
    return {"as_of": as_of, "rows": rows}
