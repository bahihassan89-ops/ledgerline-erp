"""Financial reports. All figures in company base currency, from POSTED lines only."""
from collections import defaultdict
from decimal import Decimal

from django.db.models import Q, Sum

from apps.core.money import ZERO

from .models import DEBIT_NORMAL, PL_CLASSES, Account, AccountClass, JournalLine


def _sums(company, *, date_from=None, date_to=None, before=None, exclude_closing=False, extra=None, branch=None,
          cost_center=None, sector=None, project=None):
    qs = JournalLine.objects.filter(company=company, posted=True)
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    if before:
        qs = qs.filter(date__lt=before)
    if exclude_closing:
        qs = qs.filter(entry__is_closing=False)
    if branch:
        # Filters the denormalized JournalLine.branch (no join to ledger_journalentry), the
        # same reasoning as account_type in models.py -- see the composite index on this field.
        qs = qs.filter(branch=branch)
    # FC's 2026-12-27 go-live requirements, section 3: the Income Statement/Trial Balance/GL need
    # to filter/split by cost center, sector and project, the same way they already do by branch --
    # these are real FKs on JournalLine (unlike branch, no denormalization/index story here yet,
    # since none of these dimensions are mandatory on every line the way branch is).
    if cost_center:
        qs = qs.filter(cost_center=cost_center)
    if sector:
        qs = qs.filter(sector=sector)
    if project:
        qs = qs.filter(project=project)
    if extra:
        qs = qs.filter(extra)
    return {r["account"]: (r["d"] or ZERO, r["c"] or ZERO)
            for r in qs.values("account").annotate(d=Sum("debit"), c=Sum("credit"))}


def _tree(company):
    accounts = list(Account.objects.filter(company=company).order_by("code"))
    children = defaultdict(list)
    for a in accounts:
        children[a.parent_id].append(a)
    return accounts, children


def _rollup(accounts, children, leaf_values, keys):
    """Sum leaf values up the tree. leaf_values: {account_id: {key: Decimal}}"""
    totals = {}

    def visit(acc):
        vals = {k: leaf_values.get(acc.pk, {}).get(k, ZERO) for k in keys}
        for ch in children.get(acc.pk, []):
            cv = visit(ch)
            for k in keys:
                vals[k] += cv[k]
        totals[acc.pk] = vals
        return vals

    for root in children.get(None, []):
        visit(root)
    return totals


def trial_balance(company, date_from, date_to, *, max_level=None, hide_zero=True, branch=None,
                   cost_center=None, sector=None, project=None):
    """Opening balance (before date_from), period debit/credit, closing balance — per account,
    rolled up the account tree. Once prior years are closed, P&L opening balances are zero
    because the closing entry moved them to retained earnings. Pass `branch`, `cost_center`,
    `sector` and/or `project` to scope the report to that dimension; omit them for the
    company-wide (unfiltered) view."""
    opening = _sums(company, before=date_from, branch=branch, cost_center=cost_center, sector=sector, project=project)
    movement = _sums(company, date_from=date_from, date_to=date_to, branch=branch, cost_center=cost_center,
                     sector=sector, project=project)
    accounts, children = _tree(company)
    leaf = {}
    for a in accounts:
        od, oc = opening.get(a.pk, (ZERO, ZERO))
        md, mc = movement.get(a.pk, (ZERO, ZERO))
        leaf[a.pk] = {"opening": od - oc, "debit": md, "credit": mc, "closing": od - oc + md - mc}
    keys = ["opening", "debit", "credit", "closing"]
    totals = _rollup(accounts, children, leaf, keys)
    rows = []
    for a in accounts:
        t = totals.get(a.pk)
        if t is None:
            continue
        if max_level and a.level > max_level:
            continue
        if hide_zero and not any(t[k] for k in keys):
            continue
        rows.append({"account_id": a.pk, "code": a.code, "name": a.name, "level": a.level,
                     "is_group": a.is_group, "account_class": a.account_class,
                     **{k: str(t[k]) for k in keys}})
    roots = children.get(None, [])
    grand = {k: sum((totals[r.pk][k] for r in roots), ZERO) for k in keys}
    return {"date_from": date_from, "date_to": date_to, "rows": rows,
            "totals": {k: str(v) for k, v in grand.items()},
            "balanced": grand["debit"] == grand["credit"] and grand["opening"] == 0 and grand["closing"] == 0}


# Hard cap on rows returned per call. Busy accounts (the main bank/cash account, a
# control account) can accumulate hundreds of thousands of lines; building full ORM
# objects (with joined entry/account/partner/journal) and formatting every Decimal for
# all of them in one response is CPU-bound in Python, not DB-bound -- at scale this is
# slow enough to blow past typical request timeouts rather than just "being slow". See
# `limit`/`offset` below: callers that need a busy account's full history must page
# through it instead of asking for everything in one request.
GL_MAX_LIMIT = 1000


def general_ledger(company, account, date_from, date_to, partner=None, limit=None, offset=0,
                    cost_center=None, sector=None, project=None):
    ids = account.descendant_ids()
    flt = Q(account_id__in=ids)
    if partner:
        flt &= Q(partner=partner)
    if cost_center:
        flt &= Q(cost_center=cost_center)
    if sector:
        flt &= Q(sector=sector)
    if project:
        flt &= Q(project=project)
    o = _sums(company, before=date_from, extra=flt)
    opening = sum((d - c for d, c in o.values()), ZERO)

    base_qs = (JournalLine.objects.filter(company=company, posted=True, date__gte=date_from, date__lte=date_to)
              .filter(flt))
    offset = max(0, int(offset or 0))
    limit = min(int(limit), GL_MAX_LIMIT) if limit else GL_MAX_LIMIT
    total_count = base_qs.count()  # cheap: single indexed aggregate, no joins (see loadtest benchmarks)

    ordered = base_qs.order_by("date", "entry__number", "sequence")
    # Running balance must account for every matching line before this page, not just
    # those before date_from. Sum only the two numeric columns for the skipped rows
    # (no select_related/joins) -- far cheaper than materializing them as full objects.
    if offset:
        skipped = ordered.values("debit", "credit")[:offset].aggregate(d=Sum("debit"), c=Sum("credit"))
        opening += (skipped["d"] or ZERO) - (skipped["c"] or ZERO)

    qs = (ordered.select_related("entry", "account", "partner", "entry__journal")[offset:offset + limit])
    running, rows = opening, []
    for ln in qs:
        running += ln.debit - ln.credit
        rows.append({"date": ln.date, "entry_id": ln.entry_id, "number": ln.entry.number,
                     "journal": ln.entry.journal.code, "account": ln.account.code,
                     "partner": ln.partner.name if ln.partner else "", "description": ln.description or ln.entry.narration,
                     "reference": ln.entry.reference, "debit": str(ln.debit), "credit": str(ln.credit),
                     "currency": ln.currency_id, "amount_currency": str(ln.amount_currency), "balance": str(running)})
    return {"account": {"id": account.pk, "code": account.code, "name": account.name},
            # Balance carried into this page (the account's true opening balance when offset=0,
            # or the running balance after all skipped rows otherwise).
            "opening_balance": str(opening), "closing_balance": str(running),
            "rows": rows, "total_count": total_count, "limit": limit, "offset": offset,
            "has_more": offset + len(rows) < total_count}


def _statement(company, classes, *, date_from=None, date_to=None, max_level=None, exclude_closing=False,
                branch=None, cost_center=None, sector=None, project=None):
    sums = _sums(company, date_from=date_from, date_to=date_to, exclude_closing=exclude_closing, branch=branch,
                cost_center=cost_center, sector=sector, project=project)
    accounts, children = _tree(company)
    leaf = {a.pk: {"bal": sums.get(a.pk, (ZERO, ZERO))[0] - sums.get(a.pk, (ZERO, ZERO))[1]} for a in accounts}
    totals = _rollup(accounts, children, leaf, ["bal"])
    sections = []
    for cls in classes:
        sign = Decimal(1) if cls in DEBIT_NORMAL else Decimal(-1)
        rows, section_total = [], ZERO
        for a in accounts:
            if a.account_class != cls or (max_level and a.level > max_level):
                continue
            v = totals[a.pk]["bal"] * sign
            if a.level == 1:
                section_total += v
            if v:
                rows.append({"account_id": a.pk, "code": a.code, "name": a.name, "level": a.level,
                             "is_group": a.is_group, "amount": str(v)})
        sections.append({"class": cls, "label": AccountClass(cls).label, "rows": rows, "total": section_total})
    return sections


def balance_sheet(company, as_of, max_level=None, branch=None, cost_center=None, sector=None, project=None):
    sections = _statement(company, [AccountClass.ASSET, AccountClass.LIABILITY, AccountClass.EQUITY],
                          date_to=as_of, max_level=max_level, branch=branch, cost_center=cost_center,
                          sector=sector, project=project)
    # Unclosed profit/loss to date belongs in equity until year-end closing moves it.
    pl = _sums(company, date_to=as_of, extra=Q(account__account_class__in=PL_CLASSES), branch=branch,
              cost_center=cost_center, sector=sector, project=project)
    current_result = -sum((d - c for d, c in pl.values()), ZERO)  # positive = profit
    assets, liab, equity = (s["total"] for s in sections)
    equity_total = equity + current_result
    out = []
    for s in sections:
        s["total"] = str(s["total"])
        out.append(s)
    return {"as_of": as_of, "sections": out, "current_year_result": str(current_result),
            "total_assets": str(assets), "total_liabilities": str(liab), "total_equity": str(equity_total),
            "total_liabilities_and_equity": str(liab + equity_total),
            "balanced": assets == liab + equity_total}


def income_statement(company, date_from, date_to, max_level=None, branch=None, cost_center=None, sector=None,
                      project=None):
    """Pass `branch` to scope to a single Branch (see branch_income_statement() for every branch
    plus the consolidated company-wide total in one call); `cost_center`/`sector`/`project` scope
    to that analytic dimension instead (see agency_profitability() for the cost-center equivalent
    of branch_income_statement()). Omit all of them for the company-wide, unfiltered view."""
    sections = _statement(company, [AccountClass.INCOME, AccountClass.EXPENSE], date_from=date_from,
                          date_to=date_to, max_level=max_level, exclude_closing=True, branch=branch,
                          cost_center=cost_center, sector=sector, project=project)
    income, expense = sections[0]["total"], sections[1]["total"]
    # Filter on the denormalized JournalLine.account_type (indexed alongside company/posted/date,
    # see migration 0005) rather than account__account_type -- the latter joins to ledger_account
    # and, under load testing at ~900k lines, fell back to a sequential scan + hash join instead of
    # the composite index's bitmap scan (EXPLAIN ANALYZE: ~546ms -> ~346ms per call at that volume).
    cogs_sum = _sums(company, date_from=date_from, date_to=date_to, exclude_closing=True,
                     extra=Q(account_type="cost_of_sales"), branch=branch, cost_center=cost_center,
                     sector=sector, project=project)
    cogs = sum((d - c for d, c in cogs_sum.values()), ZERO)
    rev_sum = _sums(company, date_from=date_from, date_to=date_to, exclude_closing=True,
                    extra=Q(account_type="revenue"), branch=branch, cost_center=cost_center,
                    sector=sector, project=project)
    revenue = -sum((d - c for d, c in rev_sum.values()), ZERO)
    for s in sections:
        s["total"] = str(s["total"])
    return {"date_from": date_from, "date_to": date_to, "branch_id": branch.pk if branch else None,
            "cost_center_id": cost_center.pk if cost_center else None, "sector_id": sector.pk if sector else None,
            "project_id": project.pk if project else None, "sections": sections,
            "revenue": str(revenue), "cost_of_sales": str(cogs), "gross_profit": str(revenue - cogs),
            "total_income": str(income), "total_expense": str(expense), "net_profit": str(income - expense)}


def branch_income_statement(company, date_from, date_to, max_level=None):
    """Each of the company's active branches' income statement, plus the consolidated (all-branch)
    company-wide income statement -- the roll-up the user sees as "the company's income statement".
    Consolidation here is a straight sum of posted lines across branches (no inter-branch eliminations:
    this codebase has no concept of inter-branch transfers/trading yet, so there is nothing to eliminate)."""
    from apps.core.models import Branch
    branches = list(Branch.objects.filter(company=company, active=True).order_by("code"))
    by_branch = [{"branch_id": b.pk, "code": b.code, "name": b.name,
                  "statement": income_statement(company, date_from, date_to, max_level, branch=b)}
                 for b in branches]
    consolidated = income_statement(company, date_from, date_to, max_level)
    return {"date_from": date_from, "date_to": date_to, "branches": by_branch, "consolidated": consolidated}


def agency_profitability(company, date_from, date_to, budget=None, max_level=None):
    """FC's 2026-12-27 go-live requirements, section 3: a ready-made "agency profitability"
    report -- income, cost of sales and expenses per agency (cost center), with margin and
    budget. Same consolidated-plus-per-dimension shape as branch_income_statement(), keyed by
    cost center instead of branch. Pass an approved `budget` (apps.planning.models.Budget) to
    add each agency's budgeted income/expense for the same period, from that budget's
    BudgetLine.cost_center rows; omit it to skip the budget columns."""
    from apps.core.models import CostCenter
    centers = list(CostCenter.objects.filter(company=company, active=True).order_by("code"))
    rows = []
    for cc in centers:
        stmt = income_statement(company, date_from, date_to, max_level, cost_center=cc)
        revenue, net_profit = Decimal(stmt["revenue"]), Decimal(stmt["net_profit"])
        row = {"cost_center_id": cc.pk, "code": cc.code, "name": cc.name,
               "revenue": stmt["revenue"], "cost_of_sales": stmt["cost_of_sales"],
               "gross_profit": stmt["gross_profit"], "total_expense": stmt["total_expense"],
               "net_profit": stmt["net_profit"],
               "margin_pct": str(round(net_profit / revenue * 100, 1)) if revenue else None}
        if budget is not None:
            lines = budget.lines.select_related("account").filter(
                cost_center=cc, period__start_date__gte=date_from, period__end_date__lte=date_to)
            bud_income = sum((l.amount for l in lines if l.account.account_class == AccountClass.INCOME), ZERO)
            bud_expense = sum((l.amount for l in lines if l.account.account_class == AccountClass.EXPENSE), ZERO)
            row["budget_income"], row["budget_expense"] = str(bud_income), str(bud_expense)
            row["budget_net_profit"] = str(bud_income - bud_expense)
        rows.append(row)
    consolidated = income_statement(company, date_from, date_to, max_level)
    return {"date_from": date_from, "date_to": date_to, "rows": rows, "consolidated": consolidated}


CF_DEFAULT = {
    "cash": "cash", "bank": "cash",
    "fixed_asset": "investing", "non_current_asset": "investing",
    "capital_wip": "investing", "biological_asset": "investing",
    "non_current_liability": "financing", "equity": "financing",
    "retained_earnings": "financing", "accumulated_depreciation": "operating",
}
CF_LABELS = {
    "receivable": "(Increase) / decrease in trade receivables",
    "notes_receivable": "(Increase) / decrease in notes receivable",
    "inventory": "(Increase) / decrease in inventories", "wip": "(Increase) / decrease in work in progress",
    "prepayment": "(Increase) / decrease in prepayments", "current_asset": "(Increase) / decrease in other receivables",
    "tax_input": "(Increase) / decrease in input VAT", "wht_receivable": "(Increase) / decrease in taxes withheld by customers",
    "payable": "Increase / (decrease) in trade payables", "notes_payable": "Increase / (decrease) in notes payable",
    "grni": "Increase / (decrease) in goods received not invoiced",
    "current_liability": "Increase / (decrease) in accruals and other payables",
    "tax_output": "Increase / (decrease) in output VAT", "wht_payable": "Increase / (decrease) in withholding tax payable",
    "accumulated_depreciation": "Depreciation and amortisation",
    "fixed_asset": "Purchase / disposal of property, plant and equipment",
    "non_current_asset": "Purchase / disposal of intangible and other non-current assets",
    "capital_wip": "Additions to assets under construction",
    "biological_asset": "Purchase / disposal of biological assets",
    "non_current_liability": "Proceeds / (repayment) of long-term borrowings",
    "equity": "Capital contributed / (withdrawn)",
    "retained_earnings": "Dividends and other movements in retained earnings",
    "deferred_income": "Increase / (decrease) in deferred income",
    "deferred_tax_asset": "(Increase) / decrease in deferred tax asset",
}
# CF_LABELS is keyed by account_type, which is too coarse once a specific account's section is
# overridden via Account.cash_flow_category (e.g. coa.py's CF() flag) rather than taken from its
# type's CF_DEFAULT: "Short-Term Borrowings" is account_type current_liability, so without this it
# would be moved into financing but keep the generic "...accruals and other payables" label. Override
# by account code for the handful of accounts where that happens.
CF_LABEL_BY_CODE = {
    "210402": "Proceeds / (repayment) of short-term borrowings",
}


def cash_flow(company, date_from, date_to):
    """Indirect method (EAS 4 / IAS 7). Built from balance movements of every non-cash account, so it
    always reconciles to the actual change in cash. Closing entries are ignored (net profit is shown
    instead of its transfer to retained earnings), and go-live opening-balance entries are part of
    opening cash, not flows of the period.

    Fixed-asset disposals (JournalEntry.source_type == "asset", set exclusively by
    apps.assets.services.dispose()) are special-cased. Left to the generic per-account classification
    below, a disposal's gross-cost credit would land the *entire* original cost in investing (not the
    actual sale proceeds), while its accumulated-depreciation debit and any gain/loss would land in
    operating as if they were routine recurring movements -- the grand total still happens to
    reconcile (double-entry guarantees that), but the section attribution is wrong. Instead: exclude
    the cost and accumulated-depreciation legs from their normal buckets, back the non-cash gain/(loss)
    out of operating, and inject a single computed "Proceeds from disposal of fixed assets" investing
    line (= cost - accumulated_depreciation + gain/(loss), the same identity dispose() itself uses via
    nbv/result). This leaves the total unchanged -- so `reconciled` still holds -- it only fixes which
    section the movement is attributed to. Actual proceeds received as cash or on account still flow
    through the normal cash/receivable handling below, so partial/deferred proceeds reconcile too."""
    from collections import defaultdict
    from .services import settings_for
    opening_journal = settings_for(company).opening_journal_id
    qs = (JournalLine.objects.filter(company=company, posted=True, date__gte=date_from, date__lte=date_to,
                                     entry__is_closing=False).exclude(entry__journal_id=opening_journal)
          .values("account__account_type", "account__account_class", "account__cash_flow_category", "account__code",
                  "account__name", "entry__source_type").annotate(d=Sum("debit"), c=Sum("credit")))
    net_profit = ZERO
    sections = defaultdict(lambda: defaultdict(lambda: ZERO))
    cash_change = ZERO
    disposal_cost = disposal_accum = disposal_result = ZERO
    for r in qs:
        move = (r["d"] or ZERO) - (r["c"] or ZERO)  # + = debit movement
        is_disposal = r["entry__source_type"] == "asset"
        if r["account__account_class"] in PL_CLASSES:
            net_profit -= move
            if is_disposal:
                # Non-cash: back it out of operating again, and fold it into the proceeds identity.
                disposal_result += move
                sections["operating"]["(Gain) / loss on disposal of fixed assets"] += move
            continue
        if is_disposal and r["account__account_type"] in ("fixed_asset", "non_current_asset", "biological_asset"):
            disposal_cost += move
            continue
        if is_disposal and r["account__account_type"] == "accumulated_depreciation":
            disposal_accum += move
            continue
        cat = r["account__cash_flow_category"] or CF_DEFAULT.get(r["account__account_type"], "operating")
        if cat == "cash":
            cash_change += move
            continue
        if cat == "none":
            continue
        label = CF_LABEL_BY_CODE.get(r["account__code"]) or CF_LABELS.get(r["account__account_type"], r["account__name"])
        sections[cat][label] += -move  # a debit movement in a non-cash account is a use of cash
    proceeds = -(disposal_cost + disposal_accum + disposal_result)
    if proceeds:
        sections["investing"]["Proceeds from disposal of fixed assets"] += proceeds
    def sec(name):
        rows = [{"label": k, "amount": str(v)} for k, v in sections[name].items() if v]
        return rows, sum(sections[name].values(), ZERO)
    op_rows, op_total = sec("operating")
    inv_rows, inv_total = sec("investing")
    fin_rows, fin_total = sec("financing")
    operating = net_profit + op_total
    computed = operating + inv_total + fin_total
    # account_type__in filters the denormalized JournalLine column (no join to ledger_account,
    # see migration 0005). .order_by() strips JournalLine's default ordering before this scalar
    # aggregate -- see the comment on dashboard._bal() for why that matters at scale (an
    # otherwise-pointless full sort of every matching row before the sum).
    opening_cash = JournalLine.objects.filter(
        Q(date__lt=date_from) | Q(date__lte=date_to, entry__journal_id=opening_journal),
        company=company, posted=True, account_type__in=["cash", "bank"]).order_by().aggregate(
        d=Sum("debit"), c=Sum("credit"))
    oc = (opening_cash["d"] or ZERO) - (opening_cash["c"] or ZERO)
    return {"date_from": date_from, "date_to": date_to, "net_profit": str(net_profit),
            "operating": {"rows": op_rows, "total": str(operating)},
            "investing": {"rows": inv_rows, "total": str(inv_total)},
            "financing": {"rows": fin_rows, "total": str(fin_total)},
            "net_change": str(computed), "opening_cash": str(oc), "closing_cash": str(oc + cash_change),
            "actual_cash_change": str(cash_change), "reconciled": computed == cash_change}


def liquidity_view(company, as_of, horizon_days=30):
    """Cash-forecast snapshot: today's cash+bank GL balance, plus near-term (next `horizon_days`)
    expected inflows from open AR invoices and outstanding inbound cheques, and expected outflows
    from open AP bills and outstanding outbound cheques. AR/AP figures are base-currency (aging()
    already converts each document at its own rate); cheque amounts are shown per their own
    document currency and are NOT converted to base currency (Payment keeps no base-currency
    amount), so treat the cheque subtotals as an indicative per-currency guide rather than a
    number to add straight onto the base-currency cash position."""
    from datetime import timedelta

    from apps.billing.services import aging
    horizon = as_of + timedelta(days=horizon_days)

    cash_sum = _sums(company, date_to=as_of, extra=Q(account_type__in=["cash", "bank"]))
    cash_and_bank = sum((d - c for d, c in cash_sum.values()), ZERO)

    ar, ap = aging(company, "receivable", as_of), aging(company, "payable", as_of)

    def due_soon(ag):
        soon = overdue = ZERO
        for row in ag["rows"]:
            for doc in row["documents"]:
                if doc["due_date"] and doc["due_date"] <= horizon:
                    if doc["due_date"] < as_of:
                        overdue += Decimal(doc["open_base"])
                    else:
                        soon += Decimal(doc["open_base"])
        return soon, overdue

    ar_soon, ar_overdue = due_soon(ar)
    ap_soon, ap_overdue = due_soon(ap)

    from apps.billing.models import Payment
    cheque_qs = Payment.objects.filter(company=company, method="cheque", cheque_due_date__lte=horizon)
    inbound = cheque_qs.filter(direction="inbound", cheque_state__in=["in_hand", "deposited"])
    outbound = cheque_qs.filter(direction="outbound", cheque_state="issued")

    def by_currency(qs):
        return {r["currency"]: str(r["t"]) for r in qs.values("currency").annotate(t=Sum("amount"))}

    projected = cash_and_bank + ar_soon + ar_overdue - ap_soon - ap_overdue
    return {
        "as_of": as_of, "horizon_days": horizon_days, "horizon_date": horizon,
        "cash_and_bank": str(cash_and_bank),
        "receivables_total": ar["totals"]["total"], "receivables_due_soon": str(ar_soon),
        "receivables_overdue": str(ar_overdue),
        "payables_total": ap["totals"]["total"], "payables_due_soon": str(ap_soon),
        "payables_overdue": str(ap_overdue),
        "cheques_receivable_by_currency": by_currency(inbound),
        "cheques_payable_by_currency": by_currency(outbound),
        "projected_cash_base_currency": str(projected),
    }


def petty_cash_register(company, as_of):
    """Status of every imprest / petty-cash journal (Journal.is_imprest): the current GL balance
    of its default cash account versus the fixed float it should be replenished back up to, and
    its custodian. A fund sitting below its float is due for a top-up -- booked as an ordinary
    Payment (a disbursement) or a manual entry (a replenishment); apps.ledger.services.
    check_imprest enforces the ceiling/cap/document controls, nothing here posts automatically.

    `due_for_replenish` surfaces the FC's proposed trigger (Section 17 item 6) -- replenish
    weekly, or sooner if half the float is already spent -- as an informational flag only, not a
    hard block: a custodian may legitimately need to top up earlier or later than either signal."""
    from .models import Journal
    rows = []
    for j in Journal.objects.filter(company=company, is_imprest=True).select_related("default_account", "custodian"):
        if not j.default_account_id:
            continue
        sums = _sums(company, date_to=as_of, extra=Q(account=j.default_account_id))
        d, c = sums.get(j.default_account_id, (ZERO, ZERO))
        balance = d - c
        last_topup = JournalLine.objects.filter(company=company, account=j.default_account_id, posted=True,
                                                 debit__gt=0, date__lte=as_of).order_by("-date") \
            .values_list("date", flat=True).first()
        days_since_topup = (as_of - last_topup).days if last_topup else None
        half_spent = j.imprest_amount > 0 and balance <= j.imprest_amount / 2
        rows.append({"journal_id": j.pk, "code": j.code, "name": j.name, "account": j.default_account.code,
                     "custodian": j.custodian.username if j.custodian_id else None,
                     "float_amount": str(j.imprest_amount), "balance": str(balance),
                     "due_for_topup": balance < j.imprest_amount,
                     "topup_amount": str(max(j.imprest_amount - balance, ZERO)),
                     "days_since_topup": days_since_topup,
                     "due_for_replenish": half_spent or (days_since_topup is not None and days_since_topup >= 7)})
    return {"as_of": as_of, "rows": rows}


def related_party_balances(company, as_of):
    """FC screen-review item #3/#6 (2026-12-13): per-related-company breakdown of the dedicated
    related-party accounts (110207 Due from / 210106 Due to Related Companies -- any
    Account.is_intercompany account of type current_asset/current_liability), for this single
    company's own Reports tab. Deliberately distinct from intercompany_reconciliation() below,
    which is a GLOBAL, cross-company report restricted to central/group roles and covers a
    different balance entirely (mechanism 2: ordinary AR/AP tagged with an intercompany Partner,
    never these dedicated accounts -- see apps.ledger.consolidation's module docstring).

    This is only as complete as services.post_entry's partner requirement on these accounts is
    followed going forward -- a line posted before that check existed, or without is_intercompany
    set, has no partner to group by and lands in the "(no partner tagged)" row rather than being
    silently dropped."""
    agg = (JournalLine.objects.filter(company=company, posted=True, date__lte=as_of,
                                      account__is_intercompany=True,
                                      account__account_type__in=("current_asset", "current_liability"))
          .values("account__code", "account__name", "partner_id", "partner__name")
          .annotate(d=Sum("debit"), c=Sum("credit")))
    rows = []
    for r in agg:
        balance = (r["d"] or ZERO) - (r["c"] or ZERO)
        if balance == 0:
            continue
        rows.append({"account": r["account__code"], "account_name": r["account__name"],
                     "partner_id": r["partner_id"], "partner": r["partner__name"] or "(no partner tagged)",
                     "balance": str(balance)})
    rows.sort(key=lambda r: (r["account"], r["partner"]))
    return {"as_of": as_of, "rows": rows}


def related_party_disclosure(company, as_of):
    """FC's 2026-12-27 go-live requirements, item 3: a wider related-party report than
    related_party_balances() above -- that one is restricted to the two dedicated intercompany
    control accounts (110207/210106). Disclosure also needs shareholders and other
    individuals/companies flagged Partner.is_related_party, across WHATEVER accounts they
    actually have balances on (e.g. an ordinary AR/AP account), not just the dedicated ones.

    Covers every partner who is either is_intercompany=True (group company) or
    is_related_party=True (shareholder/other), unioned and de-duplicated by partner -- a partner
    could in principle be both. Like related_party_balances(), zero-balance rows are dropped."""
    from apps.partners.models import Partner
    partner_ids = set(Partner.objects.filter(company=company).filter(
        Q(is_intercompany=True) | Q(is_related_party=True)
    ).values_list("pk", flat=True))
    if not partner_ids:
        return {"as_of": as_of, "rows": []}
    agg = (JournalLine.objects.filter(company=company, posted=True, date__lte=as_of, partner_id__in=partner_ids)
          .values("account__code", "account__name", "partner_id", "partner__name",
                   "partner__is_intercompany", "partner__is_related_party", "partner__related_party_note")
          .annotate(d=Sum("debit"), c=Sum("credit")))
    rows = []
    for r in agg:
        balance = (r["d"] or ZERO) - (r["c"] or ZERO)
        if balance == 0:
            continue
        relationship = "Group company" if r["partner__is_intercompany"] else (r["partner__related_party_note"] or "Related party")
        rows.append({"account": r["account__code"], "account_name": r["account__name"],
                     "partner_id": r["partner_id"], "partner": r["partner__name"],
                     "relationship": relationship, "balance": str(balance)})
    rows.sort(key=lambda r: (r["partner"], r["account"]))
    return {"as_of": as_of, "rows": rows}


def post_close_entries(company, date_from, date_to):
    """FC screen-review item #6 (2026-12-13): every posting actually made into a period that was
    CLOSED at the time it was posted (not periods that are merely closed *now* -- an entry posted
    while its period was still open, then closed afterward as normal, is not a post-close entry).
    Sourced from ClosedPeriodPostingRequest.entry, set by services.check_posting_date() the moment
    it consumes an approved override -- see request_closed_period_posting for the approval side."""
    from .models import ClosedPeriodPostingRequest
    reqs = (ClosedPeriodPostingRequest.objects.filter(company=company, state="done",
                                                      entry__date__gte=date_from, entry__date__lte=date_to)
           .select_related("entry", "period", "consumed_by", "created_by").order_by("entry__date"))
    rows = []
    for r in reqs:
        rows.append({
            "period": r.period.name, "entry_id": r.entry_id, "entry_number": r.entry.number,
            "entry_date": r.entry.date, "narration": r.entry.narration, "amount": str(r.entry.total_debit),
            "reason": r.reason,
            "requested_by": (r.created_by.get_full_name() or r.created_by.username) if r.created_by else "",
            "posted_by": (r.consumed_by.get_full_name() or r.consumed_by.username) if r.consumed_by else "",
            "posted_at": r.consumed_at,
        })
    return {"date_from": date_from, "date_to": date_to, "rows": rows}


def intercompany_reconciliation(as_of, company=None):
    """Every intercompany partner link (Partner.is_intercompany + linked_company), shown from
    both sides: the open AR/AP balance this company carries against the partner record that
    represents the other company, and its mirror's balance, so a controller can see at a glance
    whether the two sides agree. This is a reconciliation aid only: no elimination entry is
    posted anywhere (the same policy as branch_income_statement() for inter-branch balances --
    nothing here is eliminated automatically).

    The mirror is Partner.mirror_partner -- a real, explicit FK kept in sync by
    apps.partners.services.sync_intercompany_mirror() whenever an intercompany partner is saved,
    not guessed here by reverse-matching company/linked_company as earlier versions did. A row
    with mirror_partner_id == None means the counterparty-side record genuinely doesn't exist yet
    (sync failed, or the partner was created before this was enforced) -- that's a real gap to
    flag, not just report-time noise.

    Pass `company` to scope to one company's own intercompany partners (used by the close
    checklist / period-lock gate); omit it for the cross-group GlobalReportView.

    The balance is read straight from posted GL lines on the partner's receivable/payable accounts
    (same source as PartnerViewSet.statement()), not from apps.billing.aging(). aging() only knows
    about Invoice/Payment documents and their Allocations -- it silently drops any manual journal
    entry posted directly against the partner (opening balances, write-offs, FX revaluation,
    corrections), which is exactly the kind of entry that causes two intercompany books to quietly
    drift apart. debit - credit across both account types already carries the right sign (positive
    = partner owes us; negative = we owe the partner), so no separate receivable/payable split is
    needed here."""
    from apps.partners.models import Partner

    def partner_balance(partner):
        agg = JournalLine.objects.filter(company_id=partner.company_id, partner_id=partner.pk, posted=True,
                                         date__lte=as_of, account__account_type__in=["receivable", "payable"]
                                         ).aggregate(d=Sum("debit"), c=Sum("credit"))
        return (agg["d"] or ZERO) - (agg["c"] or ZERO)

    links = Partner.objects.filter(is_intercompany=True, linked_company__isnull=False).select_related(
        "company", "linked_company", "mirror_partner", "mirror_partner__company")
    if company is not None:
        links = links.filter(company=company)
    seen, rows = set(), []
    for p in links:
        if p.pk in seen:
            continue
        mirror = p.mirror_partner
        seen.add(p.pk)
        if mirror:
            seen.add(mirror.pk)
        our_balance = partner_balance(p)
        their_balance = partner_balance(mirror) if mirror else None
        rows.append({
            "company_id": p.company_id, "company": p.company.name, "currency": p.company.base_currency_id,
            "partner_id": p.pk, "partner": p.name,
            "linked_company_id": p.linked_company_id, "linked_company": p.linked_company.name,
            "our_balance": str(our_balance),
            "mirror_partner_id": mirror.pk if mirror else None,
            "their_currency": mirror.company.base_currency_id if mirror else None,
            "their_balance": str(their_balance) if their_balance is not None else None,
            "difference": str(our_balance + their_balance) if their_balance is not None else None,
            "reconciled": their_balance is not None and our_balance == -their_balance,
        })
    return {"as_of": as_of, "rows": rows}


def consolidated_trial_balance(companies, date_from, date_to, max_level=None):
    """Each company's trial balance plus a naive consolidated total (straight sum by account code
    across every company -- the same non-elimination policy as branch_income_statement(): no
    intercompany balances are eliminated, because none of this is tracked as a single group
    ledger). Rows are grouped by account `code`, so this assumes the group's companies share one
    chart-of-accounts template; a coincidental code collision between unrelated accounts in two
    companies would merge incorrectly -- worth flagging to the FC before relying on this for
    statutory consolidation."""
    per_company, totals, names = [], defaultdict(lambda: {k: ZERO for k in ("opening", "debit", "credit", "closing")}), {}
    for c in companies:
        tb = trial_balance(c, date_from, date_to, max_level=max_level, hide_zero=True)
        per_company.append({"company_id": c.pk, "company": c.name, "trial_balance": tb})
        for r in tb["rows"]:
            names[r["code"]] = r["name"]
            for k in ("opening", "debit", "credit", "closing"):
                totals[r["code"]][k] += Decimal(r[k])
    consolidated_rows = [{"code": k, "name": names[k], **{kk: str(vv) for kk, vv in v.items()}}
                         for k, v in sorted(totals.items())]
    grand = {k: sum((Decimal(r[k]) for r in consolidated_rows), ZERO)
             for k in ("opening", "debit", "credit", "closing")}
    return {"date_from": date_from, "date_to": date_to, "companies": per_company,
            "consolidated": {"rows": consolidated_rows, "totals": {k: str(v) for k, v in grand.items()}}}


def consolidated_balance_sheet(companies, as_of, max_level=None):
    """Each company's own balance sheet plus a naive consolidated roll-up -- straight sum by
    account code within each class, across every company -- mirroring consolidated_trial_balance's
    shape and caveats (shared chart-of-accounts codes assumed). No intercompany eliminations are
    applied inside this function: the caller (GlobalReportView) includes the group's elimination-
    ledger company as just another entry in `companies` once one exists (its posted elimination
    entries then net out through this same straight sum), and reports
    "intercompany_eliminated": False when one hasn't been created yet -- see
    apps.ledger.consolidation."""
    per_company, names = [], {}
    class_rows, class_label, scalar = defaultdict(lambda: defaultdict(lambda: ZERO)), {}, defaultdict(lambda: ZERO)
    for c in companies:
        bs = balance_sheet(c, as_of, max_level=max_level)
        per_company.append({"company_id": c.pk, "company": c.name, "balance_sheet": bs})
        for s in bs["sections"]:
            class_label[s["class"]] = s["label"]
            for r in s["rows"]:
                names[r["code"]] = r["name"]
                class_rows[s["class"]][r["code"]] += Decimal(r["amount"])
        for k in ("current_year_result", "total_assets", "total_liabilities", "total_equity",
                  "total_liabilities_and_equity"):
            scalar[k] += Decimal(bs[k])
    sections = []
    for cls, rows_by_code in class_rows.items():
        rows = [{"code": code, "name": names[code], "amount": str(amt)}
               for code, amt in sorted(rows_by_code.items()) if amt]
        sections.append({"class": cls, "label": class_label[cls], "rows": rows,
                         "total": str(sum(rows_by_code.values(), ZERO))})
    return {"as_of": as_of, "companies": per_company,
            "consolidated": {"sections": sections, **{k: str(v) for k, v in scalar.items()},
                             "balanced": scalar["total_assets"] == scalar["total_liabilities_and_equity"]}}


def consolidated_income_statement(companies, date_from, date_to, max_level=None):
    """Each company's own income statement plus a naive consolidated roll-up, same shape/caveats
    as consolidated_balance_sheet() above."""
    per_company, names = [], {}
    class_rows, class_label, scalar = defaultdict(lambda: defaultdict(lambda: ZERO)), {}, defaultdict(lambda: ZERO)
    for c in companies:
        inc = income_statement(c, date_from, date_to, max_level=max_level)
        per_company.append({"company_id": c.pk, "company": c.name, "income_statement": inc})
        for s in inc["sections"]:
            class_label[s["class"]] = s["label"]
            for r in s["rows"]:
                names[r["code"]] = r["name"]
                class_rows[s["class"]][r["code"]] += Decimal(r["amount"])
        for k in ("revenue", "cost_of_sales", "gross_profit", "total_income", "total_expense", "net_profit"):
            scalar[k] += Decimal(inc[k])
    sections = []
    for cls, rows_by_code in class_rows.items():
        rows = [{"code": code, "name": names[code], "amount": str(amt)}
               for code, amt in sorted(rows_by_code.items()) if amt]
        sections.append({"class": cls, "label": class_label[cls], "rows": rows,
                         "total": str(sum(rows_by_code.values(), ZERO))})
    return {"date_from": date_from, "date_to": date_to, "companies": per_company,
            "consolidated": {"sections": sections, **{k: str(v) for k, v in scalar.items()}}}


def comparative(fn, company, current, previous, **kw):
    """Run a statement for two periods and attach `previous` amounts to every row (by account)."""
    cur, prev = fn(company, *current, **kw), fn(company, *previous, **kw)
    index = {}
    for s in prev.get("sections", []):
        for r in s["rows"]:
            index[r["account_id"]] = r["amount"]
    for s in cur.get("sections", []):
        for r in s["rows"]:
            r["previous"] = index.get(r["account_id"], "0")
    cur["previous"] = {k: v for k, v in prev.items() if k != "sections"}
    return cur
