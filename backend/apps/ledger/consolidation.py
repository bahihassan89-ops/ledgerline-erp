"""Multi-company consolidation: group resolution and the intercompany (IC) elimination engine.

Scope for this pass (see backlog item #30): IC eliminations only -- net intercompany trading
balances (receivables/payables, sales/COGS) out of the group's consolidated figures. Investment-
in-subsidiary elimination and non-controlling-interest (NCI) calculation are explicitly deferred
to a later pass, as is currency translation (CTA) -- a group's companies must share one base
currency for this engine to run at all.

Two, independent mechanisms carry real intercompany balances today (see apps.core.management.coa
and apps.partners.services.sync_intercompany_mirror):
  1. Dedicated accounts flagged Account.is_intercompany=True (e.g. "110207 Due from Related
     Companies", "410105 Intercompany Sales") -- nothing in the invoice-posting flow routes
     transactions there automatically, but a manual entry or future automation might.
  2. Ordinary receivable/payable accounts, tagged on the AR/AP control line with a
     Partner.is_intercompany=True partner whose Partner.linked_company is another group member.
     This is where real IC invoice/bill balances actually live today.
Mechanism 2 only ever appears on the receivable/payable control line of an invoice/bill -- the
revenue/cost-of-sales line of an ordinary invoice never carries a partner (see
apps.billing.services, LineSpec calls for invoice lines vs. the control account) -- so it cannot
detect IC sales/COGS. That is a real, named limitation of this pass, not a bug: an IC revenue/COGS
balance is only eliminated if a company actually posted it to the dedicated 410105/510104/.../
account, which nothing enforces today.

Account.is_intercompany is ALSO set on 120401/120402 (Investment in Subsidiaries/Associates) and
3103/310301 (NCI equity) -- those belong to the deferred investment/NCI elimination, not this one.
Including them here would pull a parent's real investment balance into the "must net to zero"
check and break the engine on any group that has ever recorded an acquisition, so the sweep is
scoped to the tradeable types only (BS_IC_TYPES / PL_IC_TYPES below), explicitly excluding
non_current_asset and equity.
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core import audit
from apps.core.exceptions import BusinessError
from apps.core.models import Company, ConsolidationMethod
from apps.core.money import ZERO
from apps.ledger import services as gl
from apps.ledger.models import Account, JournalEntry
from apps.partners.models import Partner

from . import reports

SOURCE = "intercompany_elimination"

# Account types where a dedicated Account.is_intercompany=True balance is genuinely tradeable
# intercompany (balance-sheet leg: cumulative as-of a date; P&L leg: flow for a period). Deliberately
# excludes "non_current_asset" (Investment in Subsidiaries/Associates) and "equity" (NCI) -- those
# belong to the deferred investment/NCI elimination pass.
BS_IC_TYPES = ["current_asset", "current_liability"]
PL_IC_TYPES = ["revenue", "cost_of_sales", "other_income", "other_expense"]
# Ordinary trade AR/AP, where mechanism 2 (an intercompany Partner on the control line) applies.
ORDINARY_IC_TYPES = ["receivable", "payable"]


def _ic_filter(company_ids, ic_types, *, include_partner_mechanism):
    q = Q(account__is_intercompany=True, account__account_type__in=ic_types)
    if include_partner_mechanism:
        q |= Q(account__account_type__in=ORDINARY_IC_TYPES, partner__is_intercompany=True,
               partner__linked_company_id__in=company_ids)
    return q


def group_companies(root) -> list:
    """[root] plus every descendant reachable through consolidation_method=FULL subsidiaries
    (recursively), excluding the group's own elimination-ledger company. Raises BusinessError if
    any company in the resulting set has a different base currency than root -- currency
    translation (CTA) is explicitly deferred, so a mixed-currency group cannot be consolidated by
    this engine at all."""
    companies, frontier = [root], [root]
    while frontier:
        children = list(Company.objects.filter(parent__in=frontier, consolidation_method=ConsolidationMethod.FULL,
                                                is_elimination_ledger=False))
        companies.extend(children)
        frontier = children
    bad = [c for c in companies if c.base_currency_id != root.base_currency_id]
    if bad:
        names = ", ".join(f"{c.name} ({c.base_currency_id})" for c in bad)
        raise BusinessError(
            f"Currency translation is not supported yet: {names} do not share {root.name}'s base currency "
            f"({root.base_currency_id}). Set consolidation_method to 'equity' or 'none' on them to exclude them "
            "from this group, or exclude them from consolidation for now.", "cta_not_supported")
    return companies


def elimination_company_for(root, *, create=False):
    """The group's single system-generated elimination-ledger company (Company.is_elimination_ledger),
    looked up by (parent=root, is_elimination_ledger=True) -- enforced unique by a DB constraint.

    With create=False (the default -- used by report GETs), returns None if one hasn't been
    created yet: VIEWING a consolidated report must never have the side effect of provisioning a
    new company. Only create=True (used by run_intercompany_elimination, behind the stricter
    report.consolidated_eliminate permission) may provision one."""
    existing = Company.objects.filter(is_elimination_ledger=True, parent=root).first()
    if existing or not create:
        return existing
    from apps.core.management.commands.setup_company import setup
    try:
        with transaction.atomic():
            company = Company.objects.create(
                name=f"{root.name} — Group Elimination Ledger", code=f"{root.code}-elim"[:20],
                base_currency_id=root.base_currency_id, country=root.country,
                parent=root, consolidation_method=ConsolidationMethod.NONE, is_elimination_ledger=True)
            setup(company, Decimal("0"), timezone.localdate().year, egypt=False)
            Partner.objects.create(company=company, code="IC-ELIM", name="Intercompany Elimination",
                                   is_customer=True, is_vendor=True)
    except IntegrityError:
        # Lost a creation race to a concurrent call -- the unique constraint on
        # (parent, is_elimination_ledger=True) guarantees exactly one row now exists.
        return Company.objects.get(is_elimination_ledger=True, parent=root)
    return company


def _ensure_fiscal_year_covers(company, *on_dates):
    """Nothing else "opens next year" for a system-generated company -- make sure every date this
    run needs (including the reversal date, which may cross a calendar year boundary) has a
    FiscalPeriod before posting, or post_entry's check_posting_date raises "no_period"."""
    for d in on_dates:
        try:
            gl.find_period(company, d)
        except BusinessError:
            gl.create_fiscal_year(company, d.year)


def _net_by_code(companies, ic_types, *, date_from=None, date_to, exclude_closing, include_partner_mechanism):
    """Sum (debit - credit) across every company in `companies`, for lines matching the IC filter,
    merged into {account_code: net}. Reuses reports._sums so this engine can never silently
    disagree with the single-company statements it feeds into about "as-of"/"period"/
    "closing-excluded" semantics."""
    company_ids = [c.pk for c in companies]
    extra = _ic_filter(company_ids, ic_types, include_partner_mechanism=include_partner_mechanism)
    net = defaultdict(lambda: ZERO)
    for c in companies:
        sums = reports._sums(c, date_from=date_from, date_to=date_to, exclude_closing=exclude_closing, extra=extra)
        if not sums:
            continue
        codes = dict(Account.objects.filter(company=c, pk__in=sums.keys()).values_list("pk", "code"))
        for acc_id, (d, cr) in sums.items():
            net[codes[acc_id]] += d - cr
    return dict(net)


@transaction.atomic
def run_intercompany_elimination(root, date_from, date_to, user):
    companies = group_companies(root)
    elim = elimination_company_for(root, create=True)
    if JournalEntry.objects.filter(company=elim, source_type=SOURCE, date=date_to, reversal_of__isnull=True,
                                   state="posted").exists():
        raise BusinessError(f"Intercompany balances were already eliminated for {date_to}.", "already_eliminated")
    _ensure_fiscal_year_covers(elim, date_to, date_to + timedelta(days=1))

    # Balance-sheet leg: cumulative as-of date_to (matches balance_sheet()'s own semantics -- no
    # exclude_closing, since a closing entry never touches a current_asset/current_liability account).
    bs_net = _net_by_code(companies, BS_IC_TYPES, date_to=date_to, exclude_closing=False,
                          include_partner_mechanism=True)
    # P&L leg: flow for the period (matches income_statement()'s own semantics exactly, including
    # exclude_closing=True -- without it, a run landing on a year-end close date would wrongly see
    # a zeroed-out balance and think there's nothing to eliminate). Mechanism 2 (the intercompany-
    # Partner tag) never applies here -- see module docstring: an ordinary invoice's revenue/COGS
    # line carries no partner, only its AR/AP control line does.
    pl_net = _net_by_code(companies, PL_IC_TYPES, date_from=date_from, date_to=date_to, exclude_closing=True,
                          include_partner_mechanism=False)

    bs_total = sum(bs_net.values(), ZERO)
    if bs_total:
        raise BusinessError(
            f"Intercompany receivable/payable balances do not net to zero across the group as of {date_to} "
            f"(difference {bs_total}). Run the Intercompany Reconciliation report to find the mismatched pair "
            "before eliminating.", "ic_unreconciled")
    pl_total = sum(pl_net.values(), ZERO)
    if pl_total:
        raise BusinessError(
            f"Intercompany sales/cost-of-sales balances do not net to zero for {date_from}..{date_to} "
            f"(difference {pl_total}). This usually means the two companies booked the same intercompany sale "
            "to different revenue/cost-of-sales accounts -- nothing today enforces that both sides use the "
            "dedicated Intercompany Sales/Cost of Sales accounts, so this cannot be found by the Intercompany "
            "Reconciliation report (which only covers receivable/payable balances).", "ic_pl_unreconciled")

    combined = {**bs_net, **pl_net}
    nonzero = {code: amt for code, amt in combined.items() if amt}
    if not nonzero:
        return None

    elim_accounts = {a.code: a for a in Account.objects.filter(company=elim, code__in=nonzero)}
    ic_partner = Partner.objects.get(company=elim, code="IC-ELIM")
    specs = []
    for code, amount in nonzero.items():
        acc = elim_accounts.get(code)
        if acc is None:
            continue
        specs.append(gl.LineSpec(
            account=acc, debit=-amount if amount < 0 else ZERO, credit=amount if amount > 0 else ZERO,
            partner=ic_partner if acc.reconcilable else None,
            description=f"Elimination of intercompany balance on {code}"))
    if not specs:
        return None

    journal = gl.journal_for(elim, "general_journal", "general")
    entry = gl.create_entry(elim, journal, date_to, specs, user=user,
                            reference=f"IC elimination {date_from}..{date_to}",
                            narration=f"Elimination of intercompany balances for the group rooted at {root.name}, "
                                      f"{date_from}..{date_to} (auto-reversed next day).",
                            source=(SOURCE, root.pk))
    entry = gl.post_entry(entry, user, allow_control=True)
    gl.reverse_entry(entry, user, date_to + timedelta(days=1), "Automatic reversal of intercompany elimination",
                     allow_source=True)
    audit.record("intercompany_elimination", entry,
                 {"date_from": date_from, "date_to": date_to, "companies": [c.pk for c in companies]},
                 company_id=elim.pk, object_type="ledger.journalentry")
    return entry
