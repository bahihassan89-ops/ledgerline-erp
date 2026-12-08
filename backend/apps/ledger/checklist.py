"""Month-end close checklist: everything an accounting team verifies before closing a period."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import F, Q, Sum

from apps.core.money import ZERO

from .models import FiscalPeriod, JournalEntry, JournalLine


def _item(key, title, status, detail, count=None, link=None):
    return {"key": key, "title": title, "status": status, "detail": detail, "count": count, "link": link}


def run(company, period):
    from apps.assets.models import Asset, DepreciationLine, Lease, LeaseScheduleLine
    from apps.assets.services import unregistered_capex
    from apps.banking.models import BankStatement, BankStatementLine
    from apps.billing.models import Invoice, Payment
    from apps.billing.revaluation import preview
    from apps.billing.services import form41_deadlines_in, subledger_reconciliation
    from apps.einvoice.models import EtaDocument, EtaReceivedDocument
    from apps.einvoice.services import eta_settings, overdue_documents
    from apps.inventory.services import valuation_report
    from apps.ledger import reports
    from apps.ledger.models import Account, Journal
    from apps.manufacturing.services import wip_report
    from apps.planning.models import RecurringEntry
    from apps.purchasing.models import PurchaseOrderLine

    start, end = period.start_date, period.end_date
    out = []
    drafts = JournalEntry.objects.filter(company=company, date__gte=start, date__lte=end).exclude(
        state__in=["posted", "cancelled"]).count()
    out.append(_item("drafts", "Unposted journal entries in the period", "ok" if not drafts else "fail",
                     f"{drafts} draft / waiting-approval entries", drafts, "/journal-entries?state=draft"))
    docs = Invoice.objects.filter(company=company, date__gte=start, date__lte=end,
                                  state__in=["draft", "to_approve", "approved"]).count()
    out.append(_item("draft_docs", "Unposted invoices and bills dated in the period", "ok" if not docs else "warn",
                     f"{docs} documents", docs, "/invoices"))
    rec = RecurringEntry.objects.filter(company=company, active=True, next_date__lte=end).count()
    out.append(_item("recurring", "Recurring entries due", "ok" if not rec else "warn", f"{rec} templates due", rec,
                     "/recurring"))
    dep = DepreciationLine.objects.filter(asset__company=company, posted=False, date__lte=end,
                                          asset__state="running").count()
    out.append(_item("depreciation", "Depreciation run up to period end", "ok" if not dep else "fail",
                     f"{dep} unposted depreciation lines", dep, "/assets"))
    capex = unregistered_capex(company).filter(invoice__date__lte=end).count()
    out.append(_item("capex", "Fixed-asset purchases registered in the asset register",
                     "ok" if not capex else "warn", f"{capex} bill lines on fixed-asset accounts without an asset",
                     capex, "/assets"))
    lease_amort = (LeaseScheduleLine.objects.filter(lease__company=company, date__lte=end,
                                                    lease__state="running")
                  .filter(Q(posted_rou=False) | Q(posted_liability=False)).count())
    out.append(_item("lease_amortization", "Lease amortization run up to period end",
                     "ok" if not lease_amort else "fail", f"{lease_amort} unposted lease-schedule lines",
                     lease_amort, "/leases"))
    # Item #18 -- Law 149/2026: a VAT suspension on qualifying machinery runs one year, extendable
    # to three; this flags one that lapsed without an extension (or without disposal/clawback) so
    # it doesn't go unnoticed. Non-blocking -- it's a filing/renewal action, not a books error.
    vat_susp = Asset.objects.filter(company=company, state="running", vat_suspended_amount__gt=0,
                                    vat_suspension_expiry__lt=end).count()
    out.append(_item("vat_suspension", "VAT suspensions (Law 149/2026) still in date or renewed",
                     "ok" if not vat_susp else "warn",
                     f"{vat_susp} asset(s) with a VAT suspension that expired without an extension", vat_susp,
                     "/assets"))
    # FC review: Form 41 (quarterly withholding-tax return) is filed and paid by the end of the
    # month following the quarter (April/July/October/January) -- a fact the FC's own comment
    # states directly, unlike the non-resident WHT rate or the company-specific 2%/5% categories,
    # which still need the tax advisor. Non-blocking -- it's a filing action, not a books error --
    # and there's no filing-state model to check against, so this only reminds when a deadline
    # actually falls inside the period being closed, rather than tracking whether it was filed.
    form41_due = form41_deadlines_in(start, end)
    out.append(_item("form41", "Form 41 (quarterly withholding-tax return) filing deadline",
                     "ok" if not form41_due else "warn",
                     (f"Due {form41_due[0]}: file and pay the quarter's withholding tax to the Tax Authority"
                      if form41_due else "No Form 41 deadline falls within this period"),
                     len(form41_due), "/reports?r=withholding"))
    banks = Journal.objects.filter(company=company, type="bank", active=True)
    missing, unmatched = [], 0
    for j in banks:
        if not BankStatement.objects.filter(company=company, journal=j, date_to__gte=end).exists() and \
                JournalLine.objects.filter(company=company, account=j.default_account, posted=True,
                                           date__lte=end).exists():
            missing.append(j.code)
        unmatched += BankStatementLine.objects.filter(statement__journal=j, matched_line__isnull=True,
                                                      date__lte=end).count()
    status = "ok" if not missing and not unmatched else ("fail" if unmatched else "warn")
    out.append(_item("bank", "Bank accounts reconciled to statements", status,
                     (f"No statement up to period end for: {', '.join(missing)}. " if missing else "") +
                     f"{unmatched} unmatched statement lines", unmatched, "/banking"))
    chq = Payment.objects.filter(company=company, method="cheque", cheque_due_date__lte=end,
                                 cheque_state__in=["in_hand", "deposited", "issued"]).count()
    out.append(_item("cheques", "Cheques past due date not cleared", "ok" if not chq else "warn",
                     f"{chq} cheques to deposit / follow up", chq, "/cheques"))
    sl = subledger_reconciliation(company, end)
    ok = sl["receivable"]["reconciled"] and sl["payable"]["reconciled"]
    out.append(_item("subledger", "Receivables and payables agree with the GL", "ok" if ok else "fail",
                     f"AR difference {sl['receivable']['difference']}, AP difference {sl['payable']['difference']}",
                     None, "/reports?r=subledger-reconciliation"))
    val = valuation_report(company)
    agg = JournalLine.objects.filter(company=company, posted=True, account__account_type="inventory").aggregate(
        d=Sum("debit"), c=Sum("credit"))
    gl_inv = (agg["d"] or ZERO) - (agg["c"] or ZERO)
    out.append(_item("inventory", "Stock valuation agrees with the GL",
                     "ok" if gl_inv == Decimal(val["total_value"]) else "fail",
                     f"Stock {val['total_value']} vs GL {gl_inv}", None, "/reports?r=inventory-valuation"))
    wip = wip_report(company)
    out.append(_item("wip", "Work in progress agrees with open manufacturing orders",
                     "ok" if wip["reconciled"] else "fail", f"MOs {wip['total']} vs GL {wip['general_ledger']}",
                     len(wip["rows"]), "/manufacturing"))
    old = end - timedelta(days=60)
    grni = PurchaseOrderLine.objects.filter(order__company=company, order__state="confirmed",
                                            order__date__lte=old).exclude(qty_billed__gte=F("qty_received")).count()
    out.append(_item("grni", "Goods received over 60 days ago and not yet billed", "ok" if not grni else "warn",
                     f"{grni} purchase-order lines (accrue or chase the vendor)", grni, "/purchase-orders"))
    # Non-resident withholding (Income Tax Law 91/2005 art. 56: payments to a non-resident with no
    # permanent establishment in Egypt are subject to withholding, commonly cited at 20% but subject
    # to treaty reduction and to confirmation of the exact rate/ETA code by the tax advisor -- see the
    # EGYPT_TAXES comment in apps/core/management/commands/setup_company.py). We deliberately do not
    # auto-apply a rate or guess which vendors are "non-resident" (a foreign address does not by
    # itself mean no permanent establishment); this is a non-blocking reminder only, so the Controller
    # can check with the tax advisor and, once confirmed, add the tax code under Settings -> Taxes
    # (any WHT category can be added there: see ledger.tax.manage).
    foreign_bills = Invoice.objects.filter(company=company, move_type="in_invoice", state="posted",
                                           date__gte=start, date__lte=end).exclude(partner__country="") \
        .exclude(partner__country="EG").exclude(lines__withholding_tax__isnull=False).distinct().count()
    out.append(_item("nonresident_wht", "Foreign-vendor bills with no withholding tax applied",
                     "ok" if not foreign_bills else "warn",
                     f"{foreign_bills} bill(s) from a non-Egyptian vendor with no WHT line -- confirm with the "
                     "tax advisor whether non-resident withholding (art. 56) applies" if foreign_bills else
                     "No foreign-vendor bills without withholding this period", foreign_bills, "/invoices"))
    try:
        pending_fx = sum(len(v) for v in preview(company, end).values())
    except Exception:  # missing exchange rate
        pending_fx = -1
    revalued = JournalEntry.objects.filter(company=company, source_type="fx_revaluation", date=end,
                                           reversal_of__isnull=True, state="posted").exists()
    out.append(_item("fx", "Foreign-currency balances revalued at the closing rate",
                     "ok" if revalued or pending_fx == 0 else ("fail" if pending_fx == -1 else "warn"),
                     "Done" if revalued else ("Missing closing exchange rate" if pending_fx == -1 else
                                              f"{pending_fx} items to revalue"), None, "/revaluation"))
    # Distinct from an EGP-terms overdraft: this flags an account that is genuinely overdrawn in its
    # OWN foreign currency (e.g. actually spent more EUR than the till holds), not one that merely
    # looks negative in EGP after closing-rate revaluation. Non-blocking per EAS 13 / Decree 636 of
    # 2024 guidance -- "consider a warning", so status is "warn" and never fails the close.
    base = company.base_currency_id
    neg_fx = []
    for acc in Account.objects.filter(company=company, currency__isnull=False, account_type__in=["bank", "cash"]) \
            .exclude(currency_id=base):
        fc = JournalLine.objects.filter(company=company, account=acc, posted=True, date__lte=end).aggregate(
            fc=Sum("amount_currency"))["fc"] or ZERO
        if fc < 0:
            neg_fx.append(f"{acc.code} ({fc} {acc.currency_id})")
    out.append(_item("fx_balances", "Foreign-currency cash/bank accounts not overdrawn in their own currency",
                     "ok" if not neg_fx else "warn",
                     "; ".join(neg_fx) if neg_fx else "No negative foreign-currency balances",
                     len(neg_fx), "/reports?r=general-ledger"))
    st = eta_settings(company)
    if st and st.enabled:
        bad = EtaDocument.objects.filter(company=company, invoice__date__gte=start, invoice__date__lte=end).exclude(
            state__in=["valid", "cancelled"]).count()
        out.append(_item("eta", "All customer invoices accepted by ETA", "ok" if not bad else "fail",
                         f"{bad} documents not valid on the ETA portal", bad, "/eta"))
        # FC review: ETA requires real-time (same-day) submission since 1 Jan 2023 -- late
        # submission risks a penalty under Article 71, Law 206/2020. This surfaces the
        # already-existing max_submission_days setting as an actual warning instead of leaving
        # it unused (overdue_documents() previously had no caller anywhere in the system).
        overdue = overdue_documents(company).filter(invoice__date__lte=end).count()
        out.append(_item("eta_overdue", "Customer e-invoices submitted to ETA without delay",
                         "ok" if not overdue else "warn",
                         f"{overdue} documents not yet submitted within the {st.max_submission_days}-day "
                         "warning window", overdue, "/eta"))
        unmatched_in = EtaReceivedDocument.objects.filter(company=company, bill__isnull=True,
                                                          date_issued__date__lte=end).count()
        out.append(_item("eta_in", "Vendor e-invoices on ETA recorded as bills", "ok" if not unmatched_in else "warn",
                         f"{unmatched_in} ETA documents from vendors with no matching bill", unmatched_in, "/eta"))
    obe = JournalLine.objects.filter(company=company, posted=True, account__code="320102").aggregate(
        d=Sum("debit"), c=Sum("credit"))
    obe_bal = (obe["d"] or ZERO) - (obe["c"] or ZERO)
    out.append(_item("obe", "Opening Balance Equity cleared after go-live", "ok" if not obe_bal else "warn",
                     f"Balance {obe_bal}", None, "/reports?r=general-ledger"))
    tb = reports.trial_balance(company, start, end)
    out.append(_item("tb", "Trial balance balances", "ok" if tb["balanced"] else "fail",
                     f"Debits {tb['totals']['debit']} / credits {tb['totals']['credit']}", None, "/reports"))
    ic = reports.intercompany_reconciliation(end, company=company)
    ic_bad = [r for r in ic["rows"] if not r["reconciled"]]
    ic_no_mirror = sum(1 for r in ic_bad if r["mirror_partner_id"] is None)
    out.append(_item("intercompany", "Intercompany balances reconciled with the counterparty",
                     "ok" if not ic_bad else "fail",
                     (f"{ic_no_mirror} partner(s) have no mirror record in the linked company; " if ic_no_mirror else "") +
                     f"{len(ic_bad)} of {len(ic['rows'])} intercompany partner(s) out of balance with their mirror",
                     len(ic_bad), "/reports?r=intercompany-reconciliation"))
    # Distinct from the "intercompany" item above (Partner-mirror reconciliation only): this
    # checks whether apps.ledger.consolidation.run_intercompany_elimination has actually posted
    # (and not reversed) the group's elimination entry for this period-end. Only shown for a
    # group's own root company -- a subsidiary's own books aren't affected by the group-level
    # elimination entry (it posts into the separate elimination-ledger company), so there's
    # nothing period-specific to check from a subsidiary's own close checklist.
    if company.parent_id is None and company.subsidiaries.filter(consolidation_method="full").exists():
        from apps.ledger import consolidation
        elim = consolidation.elimination_company_for(company)
        eliminated = elim is not None and JournalEntry.objects.filter(
            company=elim, source_type=consolidation.SOURCE, date=end,
            reversal_of__isnull=True, state="posted").exists()
        out.append(_item("ic_eliminations", "Intercompany balances eliminated for this group",
                         "ok" if eliminated else "warn",
                         "Done" if eliminated else
                         "Run the intercompany elimination for this group before relying on consolidated reports",
                         None, "/group-reports"))
    summary = {s: sum(1 for i in out if i["status"] == s) for s in ("ok", "warn", "fail")}
    return {"period": {"id": period.pk, "name": period.name, "start": start, "end": end, "state": period.state},
            "items": out, "summary": summary, "ready_to_close": summary["fail"] == 0}
