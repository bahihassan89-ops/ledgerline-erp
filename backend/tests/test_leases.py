"""Lessee-side right-of-use asset + lease liability accounting (the "lease accounting (ROU)"
backlog item, tracing back to the FC's journal-entry-cookbook review comment). Scope is documented
on Lease's own docstring (apps/assets/models.py) -- lessee-only, ordinary annuity in arrears, a
single flat non-compounded periodic rate, leases of 12 months or less out of scope entirely."""
import pytest
from rest_framework.test import APIClient

from apps.assets import services as fa
from apps.assets.models import Lease, LeaseCategory, LeaseState
from apps.core.exceptions import BusinessError
from apps.core.models import AuditLog, CostCenter
from apps.ledger import checklist
from apps.ledger import services as gl
from apps.ledger.models import FiscalPeriod, FiscalYear, JournalEntry

from .conftest import D, make_user, tb


def client(env, user):
    c = APIClient()
    c.force_authenticate(user)
    c.credentials(HTTP_X_COMPANY=str(env.c.pk))
    return c


def make_lease(eg, *, code="L1", term=24, freq=1, rate="12", payment=1000, idc=0,
               commencement=(1, 1), lessor=None, journal=None):
    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")
    return Lease.objects.create(
        company=eg.c, code=code, name="Warehouse lease", lessor=lessor or eg.vendor, category=cat,
        commencement_date=eg.d(*commencement), lease_term_months=term, payment_amount=D(payment),
        payment_frequency_months=freq, discount_rate_annual_pct=D(rate), initial_direct_costs=D(idc),
        payment_journal=journal or eg.J["BNK"])


# ------------------------------------------------------------------ annuity PV math


def test_annuity_pv_matches_hand_computed_value(eg):
    # Two annual payments of 1100 at 10%/yr: PV = 1100/1.1 + 1100/1.21 = 1000 + 909.090909...
    lease = make_lease(eg, term=24, freq=12, rate="10", payment="1100", commencement=(1, 1))
    fa.compute_lease_schedule(lease)
    lease.refresh_from_db()
    assert lease.liability_opening == D("1909.09")
    assert lease.rou_asset_cost == lease.liability_opening  # initial_direct_costs defaults to 0


def test_annuity_pv_degenerate_zero_rate_is_plain_sum(eg):
    lease = make_lease(eg, term=24, freq=12, rate="0", payment="1000")
    fa.compute_lease_schedule(lease)
    lease.refresh_from_db()
    assert lease.liability_opening == D(2000)  # 2 payments of 1000, no interest at all


# ------------------------------------------------------------------ schedule invariants


def test_schedule_fully_amortizes_liability_and_rou_cost(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000, idc=500)
    fa.compute_lease_schedule(lease)
    lease.refresh_from_db()
    lines = list(lease.schedule_lines.all())
    assert len(lines) == 24
    assert sum((l.principal_amount for l in lines), D(0)) == lease.liability_opening
    assert sum((l.rou_amortization_amount for l in lines), D(0)) == lease.rou_asset_cost
    assert lines[-1].liability_balance_after == D(0)  # last-period plug zeroes it out exactly


def test_compute_schedule_never_touches_posted_lines(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    fa.confirm_lease(lease, eg.cfo)
    first_date = lease.schedule_lines.order_by("date").first().date
    fa.run_lease_amortization(eg.c, first_date, eg.cfo)
    posted_line = lease.schedule_lines.get(date=first_date)
    assert posted_line.posted_rou and posted_line.posted_liability
    fa.compute_lease_schedule(lease)  # a recompute must leave the already-posted line untouched
    posted_line.refresh_from_db()
    assert posted_line.posted_rou and posted_line.posted_liability
    assert lease.schedule_lines.count() == 24


# ------------------------------------------------------------------ confirm_lease guards


def test_confirm_lease_rejects_short_term(eg):
    lease = make_lease(eg, term=12, freq=1, rate="12", payment=1000)
    with pytest.raises(BusinessError, match="12 months or less") as ei:
        fa.confirm_lease(lease, eg.cfo)
    assert ei.value.code == "short_term_lease"
    lease.refresh_from_db()
    assert lease.state == LeaseState.DRAFT


def test_confirm_lease_rejects_non_vendor_lessor(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000, lessor=eg.customer)
    with pytest.raises(BusinessError, match="not a vendor") as ei:
        fa.confirm_lease(lease, eg.cfo)
    assert ei.value.code == "not_vendor"


def test_confirm_lease_builds_schedule_and_sets_running(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    fa.confirm_lease(lease, eg.cfo)
    lease.refresh_from_db()
    assert lease.state == LeaseState.RUNNING
    assert lease.schedule_lines.count() == 24
    assert AuditLog.objects.filter(company=eg.c, action="confirm").exists()


def test_confirm_lease_posts_initial_recognition_entry(eg):
    """The defining entry of on-balance-sheet lease accounting: Dr ROU asset / Cr lease liability
    at commencement -- without it the ROU asset and liability GL accounts would never reflect the
    figures the register/UI report from the stored fields."""
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000, idc=5000)
    lease = fa.confirm_lease(lease, eg.cfo)
    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")
    t = tb(eg)
    assert t[cat.rou_asset_account.code] == lease.rou_asset_cost
    assert t[cat.lease_liability_account.code] == -lease.liability_opening  # credit-normal balance
    assert t["110110"] == -D(5000)  # initial direct costs paid from the payment journal's bank account
    entry = JournalEntry.objects.get(company=eg.c, source_type="lease_commencement", source_id=lease.pk)
    assert entry.state == "posted"
    lines = {l.account_id: l for l in entry.lines.all()}
    assert lines[cat.lease_liability_account_id].partner_id == eg.vendor.pk
    assert sum(l.debit for l in entry.lines.all()) == sum(l.credit for l in entry.lines.all())


def test_confirm_lease_initial_recognition_without_direct_costs_has_no_zero_line(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000, idc=0)
    lease = fa.confirm_lease(lease, eg.cfo)
    entry = JournalEntry.objects.get(company=eg.c, source_type="lease_commencement", source_id=lease.pk)
    assert entry.lines.count() == 2


def test_confirm_lease_only_once(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    fa.confirm_lease(lease, eg.cfo)
    with pytest.raises(BusinessError, match="draft leases"):
        fa.confirm_lease(lease, eg.cfo)


# ------------------------------------------------------------------ run_lease_amortization posting


def test_run_lease_amortization_posts_balanced_entries_with_tags(eg):
    cc = CostCenter.objects.create(company=eg.c, code="CC1", name="Head Office")
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease.cost_center = cc
    lease.save(update_fields=["cost_center"])
    fa.confirm_lease(lease, eg.cfo)
    first_date = lease.schedule_lines.order_by("date").first().date

    result = fa.run_lease_amortization(eg.c, first_date, eg.cfo)
    assert len(result["rou_entries"]) == 1 and len(result["liability_entries"]) == 1
    rou_entry, liab_entry = result["rou_entries"][0], result["liability_entries"][0]
    assert rou_entry.state == "posted" and liab_entry.state == "posted"

    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")
    rou_lines = {l.account_id: l for l in rou_entry.lines.all()}
    assert rou_lines[cat.amortization_expense_account_id].debit > 0
    assert rou_lines[cat.amortization_expense_account_id].cost_center_id == cc.pk
    assert rou_lines[cat.accumulated_amortization_account_id].credit > 0
    assert (sum(l.debit for l in rou_entry.lines.all()) == sum(l.credit for l in rou_entry.lines.all()))

    liab_lines = {l.account_id: l for l in liab_entry.lines.all()}
    assert liab_lines[cat.interest_expense_account_id].partner_id == eg.vendor.pk
    assert liab_lines[cat.lease_liability_account_id].partner_id == eg.vendor.pk
    bank = eg.A["110110"]
    assert liab_lines[bank.pk].credit == D(1000)
    assert sum(l.debit for l in liab_entry.lines.all()) == sum(l.credit for l in liab_entry.lines.all())

    line = lease.schedule_lines.get(date=first_date)
    assert line.posted_rou and line.posted_liability
    assert line.rou_entry_id == rou_entry.pk and line.liability_entry_id == liab_entry.pk


def test_run_lease_amortization_idempotent_on_second_call(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    fa.confirm_lease(lease, eg.cfo)
    first_date = lease.schedule_lines.order_by("date").first().date
    fa.run_lease_amortization(eg.c, first_date, eg.cfo)
    before = JournalEntry.objects.filter(company=eg.c).count()
    result = fa.run_lease_amortization(eg.c, first_date, eg.cfo)
    assert result["rou_entries"] == [] and result["liability_entries"] == []
    assert JournalEntry.objects.filter(company=eg.c).count() == before


def test_run_lease_amortization_groups_rou_leg_by_month_across_leases(eg):
    l1 = make_lease(eg, code="L1", term=24, freq=1, rate="12", payment=1000)
    l2 = make_lease(eg, code="L2", term=24, freq=1, rate="12", payment=2000)
    fa.confirm_lease(l1, eg.cfo)
    fa.confirm_lease(l2, eg.cfo)
    first_date = l1.schedule_lines.order_by("date").first().date  # same commencement/freq as l2
    result = fa.run_lease_amortization(eg.c, first_date, eg.cfo)
    assert len(result["rou_entries"]) == 1  # one ROU entry covering both leases that month
    assert len(result["liability_entries"]) == 2  # one liability/payment entry per lease


def test_lease_fully_amortized_after_last_period(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    fa.confirm_lease(lease, eg.cfo)
    dates = list(lease.schedule_lines.order_by("date").values_list("date", flat=True))
    # A 24-month monthly schedule starting Jan 1 runs into the next two calendar years (the
    # schedule's own period dates are a month ahead of the calendar month they accrue for -- see
    # compute_lease_schedule) -- the eg fixture only sets up one fiscal year.
    for y in range(dates[0].year, dates[-1].year + 1):
        if not FiscalYear.objects.filter(company=eg.c, start_date__year=y).exists():
            gl.create_fiscal_year(eg.c, y, eg.cfo)
    fa.run_lease_amortization(eg.c, dates[10], eg.cfo)  # some, but not all, periods
    lease.refresh_from_db()
    assert lease.state == LeaseState.RUNNING
    fa.run_lease_amortization(eg.c, dates[-1], eg.cfo)  # the remaining periods, through the last
    lease.refresh_from_db()
    assert lease.state == LeaseState.FULLY_AMORTIZED


# ------------------------------------------------------------------ overdraft (item #16 precedent)


def test_run_lease_amortization_respects_overdraft_block_policy(eg):
    eg.c.accounting.overdraft_policy = "block"
    eg.c.accounting.save()
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=5000)
    fa.confirm_lease(lease, eg.cfo)
    first_date = lease.schedule_lines.order_by("date").first().date
    with pytest.raises(BusinessError) as ei:
        fa.run_lease_amortization(eg.c, first_date, eg.accountant)
    assert ei.value.code == "overdraft"
    assert gl.account_balance(eg.c, eg.A["110110"], first_date) == D(0)  # atomic: nothing posted, either leg
    line = lease.schedule_lines.get(date=first_date)
    assert not line.posted_rou and not line.posted_liability
    # A Financial Controller (level 4+) -- here the CFO -- may still post it.
    fa.run_lease_amortization(eg.c, first_date, eg.cfo)
    assert gl.account_balance(eg.c, eg.A["110110"], first_date) == D(-5000)


# ------------------------------------------------------------------ lease_register


def test_lease_register_reports_current_portion(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)  # confirm_lease returns the locked, now-computed copy
    as_of = eg.d(1, 1)
    reg = fa.lease_register(eg.c, as_of)
    row = next(r for r in reg["rows"] if r["code"] == lease.code)
    # Roughly half of the 24 unposted periods fall within 12 months of `as_of` -- their principal
    # is the current portion at this point; nothing has been posted yet so liability_outstanding
    # is the full opening balance.
    assert D(row["liability_outstanding"]) == lease.liability_opening
    cutoff = fa.add_months(as_of, 12)
    expected_current = sum(
        (l.principal_amount for l in lease.schedule_lines.filter(date__lte=cutoff)), D(0))
    assert D(row["liability_current_portion"]) == expected_current
    assert D(0) < D(row["liability_current_portion"]) < lease.liability_opening

    mid_date = lease.schedule_lines.order_by("date").values_list("date", flat=True)[5]
    fa.run_lease_amortization(eg.c, mid_date, eg.cfo)  # post the first few periods
    reg2 = fa.lease_register(eg.c, mid_date)
    row2 = next(r for r in reg2["rows"] if r["code"] == lease.code)
    assert D(row2["liability_outstanding"]) < lease.liability_opening


# ------------------------------------------------------------------ close checklist


def test_close_checklist_flags_unposted_lease_lines_then_clears(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    fa.confirm_lease(lease, eg.cfo)
    # Monthly schedule lines land on month-ends after the commencement month (Jan) -- the first
    # due line falls in period 2 (February), not period 1.
    first_date = lease.schedule_lines.order_by("date").first().date
    period = FiscalPeriod.objects.get(company=eg.c, end_date=first_date)
    res = checklist.run(eg.c, period)
    items = {i["key"]: i for i in res["items"]}
    assert items["lease_amortization"]["status"] == "fail"
    assert items["lease_amortization"]["count"] >= 1

    fa.run_lease_amortization(eg.c, period.end_date, eg.cfo)
    res2 = checklist.run(eg.c, period)
    items2 = {i["key"]: i for i in res2["items"]}
    assert items2["lease_amortization"]["status"] == "ok" and items2["lease_amortization"]["count"] == 0


def test_close_checklist_ok_with_no_leases_at_all(eg):
    period = FiscalPeriod.objects.get(company=eg.c, number=1)
    res = checklist.run(eg.c, period)
    items = {i["key"]: i for i in res["items"]}
    assert items["lease_amortization"]["status"] == "ok"


# ------------------------------------------------------------------ API permissions


def test_lease_api_view_vs_manage_vs_run_permissions(eg):
    clerk = make_user(eg.c, "eg_lease_clerk", "Accounting Clerk")
    senior = make_user(eg.c, "eg_lease_senior", "Senior Accountant")
    controller = make_user(eg.c, "eg_lease_ctrl", "Financial Controller")
    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")

    cl, sc, cc = client(eg, clerk), client(eg, senior), client(eg, controller)

    # view: clerk inherits assets.lease.view via VIEW_ALL
    assert cl.get("/api/leases/").status_code == 200
    assert cl.get("/api/leases/register/").status_code == 200

    # manage: clerk cannot create, senior can
    payload = {"code": "PL1", "name": "Office lease", "lessor": eg.vendor.pk, "category": cat.pk,
              "commencement_date": str(eg.d(1, 1)), "lease_term_months": 24, "payment_amount": "1000",
              "payment_frequency_months": 1, "discount_rate_annual_pct": "12", "initial_direct_costs": "0",
              "payment_journal": eg.J["BNK"].pk}
    assert cl.post("/api/leases/", payload, format="json").status_code == 403
    r = sc.post("/api/leases/", payload, format="json")
    assert r.status_code == 201, r.content
    lease_id = r.data["id"]

    # manage: senior can confirm
    r2 = sc.post(f"/api/leases/{lease_id}/confirm/")
    assert r2.status_code == 200, r2.content

    # run: senior lacks assets.lease.run, controller has it
    assert sc.post("/api/leases/run-amortization/", {"up_to": str(eg.d(1, 31))},
                   format="json").status_code == 403
    r3 = cc.post("/api/leases/run-amortization/", {"up_to": str(eg.d(1, 31))}, format="json")
    assert r3.status_code == 200, r3.content

    # a lease that is no longer draft cannot be deleted
    lease = Lease.objects.get(pk=lease_id)
    assert lease.state == LeaseState.RUNNING
    r4 = sc.delete(f"/api/leases/{lease_id}/")
    assert r4.status_code == 422  # BusinessError("not_draft")


# ------------------------------------------------------------------ terminate_lease


def test_terminate_lease_rejects_non_running_state(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    with pytest.raises(BusinessError, match="running lease") as ei:
        fa.terminate_lease(lease, eg.d(2, 28), eg.cfo)
    assert ei.value.code == "invalid_state"


def test_terminate_lease_derecognizes_and_posts_gain_or_loss(eg):
    """Early termination clears the ROU asset and the lease liability at their resulting balances
    and plugs the difference -- posted on the general journal like confirm_lease's own
    commencement entry, not the depreciation/payment journals run_lease_amortization uses."""
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)
    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")
    first_date = lease.schedule_lines.order_by("date").first().date
    fa.run_lease_amortization(eg.c, first_date, eg.cfo)  # one period posted before terminating

    term_date = lease.schedule_lines.order_by("date").values_list("date", flat=True)[2]  # a later, still-unposted period
    # terminate_lease catches up amortization through term_date before derecognizing, so the
    # pre-derecognition balances reflect every period up to and including term_date, not just the
    # one period already posted above -- compute them straight from the (already-fixed) schedule
    # amounts rather than from the posted-only properties, which would still read as of right now.
    up_to_term = lease.schedule_lines.filter(date__lte=term_date)
    pre_rou_nbv = lease.rou_asset_cost - sum((l.rou_amortization_amount for l in up_to_term), D(0))
    pre_liability = lease.liability_opening - sum((l.principal_amount for l in up_to_term), D(0))
    unposted_before = lease.schedule_lines.filter(date__gt=term_date).count()
    assert unposted_before > 0  # there's a tail left to delete

    terminated = fa.terminate_lease(lease, term_date, eg.cfo)
    assert terminated.state == LeaseState.TERMINATED
    assert terminated.termination_date == term_date
    assert terminated.rou_net_book_value == D(0)  # fully derecognized by the entry below
    assert terminated.liability_outstanding == D(0)
    assert terminated.schedule_lines.filter(date__gt=term_date).count() == 0  # unposted tail deleted

    entry = JournalEntry.objects.get(company=eg.c, source_type="lease_termination", source_id=lease.pk)
    assert entry.state == "posted"
    lines = {l.account_id: l for l in entry.lines.all()}
    assert lines[cat.rou_asset_account_id].credit == lease.rou_asset_cost
    assert lines[cat.lease_liability_account_id].partner_id == eg.vendor.pk
    assert sum(l.debit for l in entry.lines.all()) == sum(l.credit for l in entry.lines.all())

    result = pre_liability - pre_rou_nbv  # +gain, -loss; no penalty in this test
    st = gl.settings_for(eg.c)
    if result > 0:
        assert lines[st.asset_disposal_gain_account_id].credit == result
    elif result < 0:
        assert lines[st.asset_disposal_loss_account_id].debit == -result
    assert AuditLog.objects.filter(company=eg.c, action="terminate_lease").exists()


def test_terminate_lease_penalty_posts_bank_leg_and_shifts_result(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)
    term_date = lease.schedule_lines.order_by("date").values_list("date", flat=True)[2]
    bank = eg.A["110110"]

    terminated = fa.terminate_lease(lease, term_date, eg.cfo, penalty=D(500), penalty_account=bank,
                                    reason="Early exit")
    entry = JournalEntry.objects.get(company=eg.c, source_type="lease_termination", source_id=terminated.pk)
    lines = {l.account_id: l for l in entry.lines.all()}
    assert lines[bank.pk].credit == D(500)
    assert sum(l.debit for l in entry.lines.all()) == sum(l.credit for l in entry.lines.all())
    assert terminated.termination_penalty == D(500)


def test_terminate_lease_penalty_requires_bank_or_cash_account(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)
    term_date = lease.schedule_lines.order_by("date").values_list("date", flat=True)[2]
    with pytest.raises(BusinessError, match="bank or cash") as ei:
        fa.terminate_lease(lease, term_date, eg.cfo, penalty=D(500), penalty_account=None)
    assert ei.value.code == "invalid_account"


def test_terminate_lease_api_permission(eg):
    senior = make_user(eg.c, "eg_lease_term_senior", "Senior Accountant")
    controller = make_user(eg.c, "eg_lease_term_ctrl", "Financial Controller")
    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")
    sc, cc = client(eg, senior), client(eg, controller)

    payload = {"code": "TL1", "name": "Terminable lease", "lessor": eg.vendor.pk, "category": cat.pk,
              "commencement_date": str(eg.d(1, 1)), "lease_term_months": 24, "payment_amount": "1000",
              "payment_frequency_months": 1, "discount_rate_annual_pct": "12", "initial_direct_costs": "0",
              "payment_journal": eg.J["BNK"].pk}
    r = sc.post("/api/leases/", payload, format="json")
    assert r.status_code == 201, r.content
    lease_id = r.data["id"]
    assert sc.post(f"/api/leases/{lease_id}/confirm/").status_code == 200

    term_date = str(Lease.objects.get(pk=lease_id).schedule_lines.order_by("date")
                    .values_list("date", flat=True)[2])
    # manage (senior) lacks assets.lease.terminate; controller has it
    assert sc.post(f"/api/leases/{lease_id}/terminate/", {"date": term_date}, format="json").status_code == 403
    r2 = cc.post(f"/api/leases/{lease_id}/terminate/", {"date": term_date}, format="json")
    assert r2.status_code == 200, r2.content
    assert r2.data["state"] == "terminated"


# ------------------------------------------------------------------ modify_lease


def test_modify_lease_rejects_non_running_state(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    with pytest.raises(BusinessError, match="running lease") as ei:
        fa.modify_lease(lease, eg.d(2, 28), eg.cfo, new_remaining_months=12)
    assert ei.value.code == "invalid_state"


def test_modify_lease_rejects_once_fully_caught_up(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)
    dates = list(lease.schedule_lines.order_by("date").values_list("date", flat=True))
    for y in range(dates[0].year, dates[-1].year + 1):
        if not FiscalYear.objects.filter(company=eg.c, start_date__year=y).exists():
            gl.create_fiscal_year(eg.c, y, eg.cfo)
    with pytest.raises(BusinessError, match="fully amortized") as ei:
        fa.modify_lease(lease, dates[-1], eg.cfo, new_remaining_months=12)
    assert ei.value.code == "nothing_to_modify"


def test_modify_lease_rejects_non_positive_remaining_term(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)
    mod_date = lease.schedule_lines.order_by("date").values_list("date", flat=True)[5]
    with pytest.raises(BusinessError, match="at least one full payment period") as ei:
        fa.modify_lease(lease, mod_date, eg.cfo, new_remaining_months=0)
    assert ei.value.code == "invalid_term"


def test_modify_lease_catches_up_amortization_to_effective_date_first(eg):
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)
    mod_date = lease.schedule_lines.order_by("date").values_list("date", flat=True)[5]
    fa.modify_lease(lease, mod_date, eg.cfo, new_remaining_months=12)
    caught_up = lease.schedule_lines.filter(date__lte=mod_date)
    assert caught_up.count() == 6
    assert all(l.posted_rou and l.posted_liability for l in caught_up)


def test_modify_lease_remeasures_liability_and_rou_and_rebuilds_schedule(eg):
    """A rate + payment renegotiation partway through the lease: the liability is remeasured as
    the PV of the new remaining payments, the ROU asset absorbs the same delta, and the remaining
    schedule is rebuilt from scratch at the new terms -- all of it self-consistent with the
    lease's own liability_opening/rou_asset_cost deltas, not hand-computed independently here."""
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)
    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")
    mod_date = lease.schedule_lines.order_by("date").values_list("date", flat=True)[5]
    fa.run_lease_amortization(eg.c, mod_date, eg.cfo)  # catch up the first 6 periods on its own

    opening_before, cost_before = lease.liability_opening, lease.rou_asset_cost

    modified = fa.modify_lease(lease, mod_date, eg.cfo, new_remaining_months=12,
                               new_discount_rate_annual_pct="18", new_payment_amount="900",
                               reason="Renegotiated rate and payment")
    delta = modified.liability_opening - opening_before
    rou_delta_applied = modified.rou_asset_cost - cost_before
    assert delta != D(0)  # the rate+payment change really did move the liability

    remaining = list(modified.schedule_lines.filter(date__gt=mod_date).order_by("date"))
    assert len(remaining) == 12
    assert all(l.payment_amount == D(900) for l in remaining)
    assert remaining[-1].liability_balance_after == D(0)  # final-period plug still zeroes it out
    assert sum((l.principal_amount for l in remaining), D(0)) == modified.liability_outstanding
    assert sum((l.rou_amortization_amount for l in remaining), D(0)) == modified.rou_net_book_value
    assert modified.discount_rate_annual_pct == D("18") and modified.payment_amount == D(900)
    assert modified.lease_term_months == 18  # 6 elapsed + 12 new remaining

    entry = JournalEntry.objects.get(company=eg.c, source_type="lease_modification", source_id=lease.pk)
    assert entry.state == "posted"
    lines = {l.account_id: l for l in entry.lines.all()}
    if delta > 0:
        assert lines[cat.lease_liability_account_id].credit == delta
    else:
        assert lines[cat.lease_liability_account_id].debit == -delta
    if rou_delta_applied > 0:
        assert lines[cat.rou_asset_account_id].debit == rou_delta_applied
    else:
        assert lines[cat.rou_asset_account_id].credit == -rou_delta_applied
    assert lines[cat.lease_liability_account_id].partner_id == eg.vendor.pk
    assert sum(l.debit for l in entry.lines.all()) == sum(l.credit for l in entry.lines.all())
    assert AuditLog.objects.filter(company=eg.c, action="modify_lease").exists()


def test_modify_lease_caps_rou_at_zero_and_posts_gain_when_liability_drop_exceeds_it(eg):
    """A drastic rent cut right near the end of the lease: the liability all but disappears while
    the ROU asset still carries one period's worth of NBV -- the ROU side is capped at zero rather
    than going negative, and the uncovered excess of the liability decrease lands in P&L as a
    gain (reusing the same account terminate_lease's gain/loss plug reuses)."""
    lease = make_lease(eg, term=24, freq=1, rate="12", payment=1000)
    lease = fa.confirm_lease(lease, eg.cfo)
    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")
    dates = list(lease.schedule_lines.order_by("date").values_list("date", flat=True))
    for y in range(dates[0].year, dates[-1].year + 1):
        if not FiscalYear.objects.filter(company=eg.c, start_date__year=y).exists():
            gl.create_fiscal_year(eg.c, y, eg.cfo)
    fa.run_lease_amortization(eg.c, dates[22], eg.cfo)  # post all but the last period
    lease.refresh_from_db()
    rou_before = lease.rou_net_book_value
    assert rou_before > D(0)

    modified = fa.modify_lease(lease, dates[22], eg.cfo, new_remaining_months=1,
                               new_payment_amount="0.01", reason="Drastic rent cut")
    assert modified.rou_net_book_value == D(0)  # written down to exactly zero, never below

    entry = JournalEntry.objects.get(company=eg.c, source_type="lease_modification", source_id=lease.pk)
    lines = {l.account_id: l for l in entry.lines.all()}
    st = gl.settings_for(eg.c)
    assert lines[st.asset_disposal_gain_account_id].credit > D(0)
    assert lines[cat.rou_asset_account_id].credit == rou_before
    assert sum(l.debit for l in entry.lines.all()) == sum(l.credit for l in entry.lines.all())


def test_modify_lease_api_permission(eg):
    senior = make_user(eg.c, "eg_lease_mod_senior", "Senior Accountant")
    controller = make_user(eg.c, "eg_lease_mod_ctrl", "Financial Controller")
    cat = LeaseCategory.objects.get(company=eg.c, name="Leases")
    sc, cc = client(eg, senior), client(eg, controller)

    payload = {"code": "ML1", "name": "Modifiable lease", "lessor": eg.vendor.pk, "category": cat.pk,
              "commencement_date": str(eg.d(1, 1)), "lease_term_months": 24, "payment_amount": "1000",
              "payment_frequency_months": 1, "discount_rate_annual_pct": "12", "initial_direct_costs": "0",
              "payment_journal": eg.J["BNK"].pk}
    r = sc.post("/api/leases/", payload, format="json")
    assert r.status_code == 201, r.content
    lease_id = r.data["id"]
    assert sc.post(f"/api/leases/{lease_id}/confirm/").status_code == 200

    mod_date = str(Lease.objects.get(pk=lease_id).schedule_lines.order_by("date")
                   .values_list("date", flat=True)[5])
    body = {"date": mod_date, "new_remaining_months": 12}
    # manage (senior) lacks assets.lease.modify; controller has it
    assert sc.post(f"/api/leases/{lease_id}/modify/", body, format="json").status_code == 403
    r2 = cc.post(f"/api/leases/{lease_id}/modify/", body, format="json")
    assert r2.status_code == 200, r2.content
    assert r2.data["state"] == "running"
