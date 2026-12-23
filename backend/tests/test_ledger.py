from datetime import timedelta

import pytest
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.core.exceptions import BusinessError
from apps.core.models import AuditLog
from apps.ledger import reports
from apps.ledger import services as gl
from apps.ledger.models import Account, FiscalPeriod, JournalEntry, JournalLine, PeriodState

from .conftest import D


def entry(env, debit_acc, credit_acc, amount, on=None, user=None, journal="GEN", **kw):
    return gl.create_entry(env.c, env.J[journal], on or env.d(3, 15), [
        gl.LineSpec(account=env.A[debit_acc], debit=D(amount), **kw),
        gl.LineSpec(account=env.A[credit_acc], credit=D(amount)),
    ], user=user or env.accountant)


def test_balanced_entry_posts_with_gapless_numbers(env):
    e1 = gl.post_entry(entry(env, "520201", "110110", 100), env.accountant)
    e2 = gl.post_entry(entry(env, "520202", "110110", 50), env.accountant)
    assert e1.number.endswith("/00001") and e2.number.endswith("/00002")
    assert e1.state == "posted" and e1.total_debit == D(100)


def test_unbalanced_entry_rejected(env):
    e = gl.create_entry(env.c, env.J["GEN"], env.d(3, 1), [
        gl.LineSpec(account=env.A["520201"], debit=D(100)),
        gl.LineSpec(account=env.A["110110"], credit=D(90)),
    ], user=env.accountant)
    with pytest.raises(BusinessError) as ex:
        gl.post_entry(e, env.accountant)
    assert "not balanced" in str(ex.value.details)


def test_group_account_and_control_account_rejected(env):
    e = entry(env, "5202", "110110", 10)  # 5202 is a group
    with pytest.raises(BusinessError) as ex:
        gl.post_entry(e, env.accountant)
    assert "group account" in str(ex.value.details)
    e = entry(env, "110201", "410101", 10)  # AR control account in a manual entry
    with pytest.raises(BusinessError) as ex:
        gl.post_entry(e, env.accountant)
    assert "control account" in str(ex.value.details)


def test_control_account_entry_rejected_before_it_can_ever_reach_approval(env):
    # FC's 2026-12-16 transaction-test report, item #2: previously, a manual entry on a control
    # account could be approved -- post_entry()'s validation only ran once something actually
    # tried to post it, after approval -- and then get permanently stuck "approved" with nothing
    # able to post it (this is exactly what happened to draft #659 in the trial environment).
    # post_entry() now validates (including this control-account check) *before* the entry is ever
    # sent for approval, so it's rejected immediately and never reaches "to_approve" at all.
    e = entry(env, "110201", "410101", 200000)  # AR control account, above the approval threshold
    with pytest.raises(BusinessError) as ex:
        gl.post_entry(e, env.accountant)
    assert "control account" in str(ex.value.details)
    e.refresh_from_db()
    assert e.state == "draft"
    from apps.approvals.models import ApprovalRequest
    assert not ApprovalRequest.objects.filter(document_type="journal_entry", document_id=e.pk).exists()


def test_closed_period_entry_rejected_before_it_can_ever_reach_approval(env):
    # Same item #2, for the other half of the fix: an entry dated into a closed period with no
    # approved override must also be rejected before it is ever sent for approval.
    p = FiscalPeriod.objects.get(company=env.c, start_date=env.d(2, 1))
    gl.set_period_state(p, PeriodState.CLOSED, env.controller)
    e = entry(env, "520201", "110110", 200000, on=env.d(2, 10))  # above the approval threshold
    with pytest.raises(BusinessError, match="Submit a posting-override request"):
        gl.post_entry(e, env.controller)
    e.refresh_from_db()
    assert e.state == "draft"
    from apps.approvals.models import ApprovalRequest
    assert not ApprovalRequest.objects.filter(document_type="journal_entry", document_id=e.pk).exists()


def test_cancel_entry_clears_a_stuck_approved_entry(env):
    # FC's report, item #2/#3: the escape hatch for an entry that slipped through approval while
    # unpostable (as draft #659 did, before this fix existed) -- nothing else can move an entry
    # out of "approved", so this is the only way to clear one.
    e = entry(env, "520201", "110110", 10)
    e.state = "approved"  # simulate a pre-existing stuck entry
    e.save(update_fields=["state"])
    with pytest.raises(BusinessError, match="reason"):
        gl.cancel_entry(e, env.controller, reason="")
    cancelled = gl.cancel_entry(e, env.controller, reason="stuck on a control account, cannot post")
    assert cancelled.state == "cancelled"
    with pytest.raises(BusinessError, match="cannot be cancelled"):
        gl.cancel_entry(cancelled, env.controller, reason="again")


def test_cancel_entry_from_to_approve_also_cancels_the_pending_approval_request(env):
    e = gl.post_entry(entry(env, "520201", "110110", 200000), env.accountant)  # triggers approval
    assert e.state == "to_approve"
    from apps.approvals.models import ApprovalRequest
    req = ApprovalRequest.objects.get(document_type="journal_entry", document_id=e.pk)
    assert req.state == "pending"
    gl.cancel_entry(e, env.accountant, reason="entered by mistake")
    e.refresh_from_db()
    assert e.state == "cancelled"
    req.refresh_from_db()
    assert req.state == "cancelled"


def test_withdraw_entry_returns_it_to_draft_for_its_own_preparer(env):
    # FC's 2026-12-16 transaction-test report, open item #8: the preparer should be able to pull
    # their own entry back out of approval to fix a mistake, without needing a level-3+ user.
    e = gl.post_entry(entry(env, "520201", "110110", 200000, user=env.accountant), env.accountant)
    assert e.state == "to_approve"
    from apps.approvals.models import ApprovalRequest
    req = ApprovalRequest.objects.get(document_type="journal_entry", document_id=e.pk)
    assert req.state == "pending"

    with pytest.raises(BusinessError, match="Only the person who submitted"):
        gl.withdraw_entry(e, env.controller)  # not the preparer

    withdrawn = gl.withdraw_entry(e, env.accountant)
    assert withdrawn.state == "draft"
    req.refresh_from_db()
    assert req.state == "cancelled"

    with pytest.raises(BusinessError, match="cannot be withdrawn"):
        gl.withdraw_entry(withdrawn, env.accountant)  # no longer to_approve


def test_approved_by_is_exposed_on_the_entry(env, api):
    e = gl.post_entry(entry(env, "520201", "110110", 200000, user=env.accountant), env.accountant)
    assert e.state == "to_approve"
    from apps.approvals.models import ApprovalRequest
    from apps.approvals.services import decide
    req = ApprovalRequest.objects.get(document_type="journal_entry", document_id=e.pk)
    decide(req, env.controller, True)
    cl = api(env.accountant)
    r = cl.get(f"/api/journal-entries/{e.pk}/")
    assert r.status_code == 200
    assert r.data["approved_by_name"] == "controller"
    assert r.data["approved_at"]


def test_draft_warnings_flag_a_control_account_without_blocking_the_save(env):
    # FC's 2026-12-20 transaction-test report, round 4, "Checks at entry": the control-account/
    # closed-period checks post_entry() enforces at submission should warn the preparer right at
    # draft-save time too, without ever blocking the save itself.
    e = entry(env, "110201", "410101", 10)  # AR control account, same as the post_entry() rejection test
    assert e.state == "draft"  # draft_warnings() must never raise or change state
    warnings = gl.draft_warnings(e)
    assert len(warnings) == 1 and "control account" in warnings[0]


def test_draft_warnings_flag_a_closed_period_without_blocking_the_save(env):
    p = FiscalPeriod.objects.get(company=env.c, start_date=env.d(2, 1))
    gl.set_period_state(p, PeriodState.CLOSED, env.controller)
    e = entry(env, "520201", "110110", 10, on=env.d(2, 10), user=env.accountant)  # no post_closed permission
    warnings = gl.draft_warnings(e)
    assert len(warnings) == 1 and "is closed" in warnings[0]


def test_draft_warnings_empty_for_an_ordinary_entry(env):
    e = entry(env, "520201", "110110", 10)
    assert gl.draft_warnings(e) == []


def test_reversal_above_a_configured_limit_requires_approval(env):
    # FC's 2026-12-20 transaction-test report, round 4, "Approval rules": none of the company's
    # approval rules covered reversals at all, so they posted immediately however large.
    from apps.approvals.models import ApprovalRequest, ApprovalRule
    ApprovalRule.objects.create(company=env.c, name="Reversal limit", document_type="reversal",
                               min_amount=50000, approver_levels=[4])

    small = gl.post_entry(entry(env, "520201", "110110", 10000, user=env.accountant), env.accountant)
    assert small.state == "posted"
    rev_small = gl.reverse_entry(small, env.accountant)
    assert rev_small.state == "posted"  # below the reversal-specific threshold -- unaffected

    big = gl.post_entry(entry(env, "520201", "110110", 60000, user=env.controller), env.controller)
    assert big.state == "posted"
    rev_big = gl.reverse_entry(big, env.controller)
    assert rev_big.state == "to_approve"
    assert not rev_big.number
    assert ApprovalRequest.objects.filter(document_type="reversal", document_id=rev_big.pk).exists()
    assert JournalEntry.objects.filter(reversal_of=big).exists()  # already linked -- can't be reversed twice


def test_cancelling_a_waiting_reversal_lets_the_original_be_reversed_again(env):
    # FC's 2026-12-23 round-5 addendum, new finding #2: a cancelled reversal used to leave the
    # original permanently stuck showing "Reversed", with no way to reverse it again -- even though
    # the reversal never actually went through. Both the "already reversed" guard and the
    # (serialized) reversed_by relation must treat a cancelled reversal as if it never happened.
    from apps.approvals.models import ApprovalRule
    ApprovalRule.objects.create(company=env.c, name="Reversal limit", document_type="reversal",
                               min_amount=50000, approver_levels=[4])
    e = gl.post_entry(entry(env, "520201", "110110", 60000, user=env.controller), env.controller)
    rev = gl.reverse_entry(e, env.controller)
    assert rev.state == "to_approve"
    gl.cancel_entry(rev, env.controller, reason="entered by mistake")
    rev.refresh_from_db()
    assert rev.state == "cancelled"
    # The guard no longer sees this entry as reversed -- a fresh, correct reversal succeeds.
    rev2 = gl.reverse_entry(e, env.controller, reason="correct reversal")
    assert rev2.pk != rev.pk


def test_cancelled_reversal_no_longer_shows_on_the_original_entry(api, env):
    from apps.approvals.models import ApprovalRule
    ApprovalRule.objects.create(company=env.c, name="Reversal limit", document_type="reversal",
                               min_amount=50000, approver_levels=[4])
    e = gl.post_entry(entry(env, "520201", "110110", 60000, user=env.controller), env.controller)
    rev = gl.reverse_entry(e, env.controller)
    r = api(env.controller).get(f"/api/journal-entries/{e.pk}/")
    assert r.data["reversed_by"]["id"] == rev.pk
    gl.cancel_entry(rev, env.controller, reason="entered by mistake")
    r = api(env.controller).get(f"/api/journal-entries/{e.pk}/")
    assert r.data["reversed_by"] is None


def test_reverse_action_reports_sent_for_approval_not_posted(api, env):
    # FC's 2026-12-23 round-5 addendum, new finding #1: the reverse endpoint always returned 201
    # (posted), even when the reversal actually only went to "to_approve" -- same 202-vs-200
    # distinction the `post` action already makes.
    from apps.approvals.models import ApprovalRule
    ApprovalRule.objects.create(company=env.c, name="Reversal limit", document_type="reversal",
                               min_amount=50000, approver_levels=[4])
    small = gl.post_entry(entry(env, "520201", "110110", 10000, user=env.controller), env.controller)
    r = api(env.controller).post(f"/api/journal-entries/{small.pk}/reverse/", {"reason": "duplicate"})
    assert r.status_code == 201 and r.data["state"] == "posted"

    big = gl.post_entry(entry(env, "520201", "110110", 60000, user=env.controller), env.controller)
    r = api(env.controller).post(f"/api/journal-entries/{big.pk}/reverse/", {"reason": "duplicate"})
    assert r.status_code == 202 and r.data["state"] == "to_approve"


# FC screen-review item #4 (2026-12-13): coa.py's own module docstring already documents a
# 4-level chart of accounts -- Account.clean() now enforces it.
def test_account_depth_capped_at_four_levels(api, env):
    level3 = Account.objects.get(company=env.c, code="1103")  # Inventories sub-group, level 3
    assert level3.level == 3
    # A 5th-level account needs a level-4 GROUP parent to get past the pre-existing "parent must
    # be a group (non-postable)" check first -- none exist in the real seed (every level-4 account
    # is a postable leaf), so this test builds one to reach the depth check itself.
    deep_group = Account.objects.create(company=env.c, code="110399", name="Extra group",
                                        account_class=level3.account_class, account_type="group",
                                        parent=level3)
    assert deep_group.level == 4
    r = api(env.cfo).post("/api/accounts/",
                          {"code": "11039901", "name": "Too deep", "parent": deep_group.pk,
                           "account_class": deep_group.account_class, "account_type": "current_asset"},
                          format="json")
    assert r.status_code == 400
    assert "4 levels" in str(r.data)


# FC screen-review items #3/#6 (2026-12-13): dedicated related-party accounts now require a
# partner on every line, and the balance can be broken out per related company.
def test_intercompany_account_requires_a_partner(env):
    with pytest.raises(BusinessError) as ex:
        gl.post_entry(entry(env, "110207", "110110", 100), env.cfo)
    assert "related-company partner is required" in str(ex.value.details)


def test_intercompany_pl_accounts_do_not_require_a_partner(env):
    # 410105/510104 etc. are intercompany P&L accounts too (is_intercompany=True), but an ordinary
    # invoice's revenue/COGS line never carries a partner by design -- see consolidation.py's
    # docstring. Only current_asset/current_liability IC accounts require one.
    acc = Account.objects.get(company=env.c, code="410105")
    assert acc.is_intercompany and acc.account_type == "revenue"
    e = gl.post_entry(entry(env, "110110", "410105", 50), env.cfo)
    assert e.state == "posted"


# FC's 2026-12-23 round-5 addendum, item #9: a company-wide switch requiring a cost center on
# every expense-class account, instead of flipping Account.requires_cost_center on each one.
def test_cost_center_required_on_expense_lines_when_company_setting_is_on(env):
    env.c.require_cost_center_on_expenses = True
    env.c.save(update_fields=["require_cost_center_on_expenses"])
    with pytest.raises(BusinessError) as ex:
        gl.post_entry(entry(env, "520201", "110110", 10), env.accountant)  # 520201 is "expense"
    assert "cost center is required" in str(ex.value.details)

    from apps.core.models import CostCenter
    cc = CostCenter.objects.create(company=env.c, code="CC1", name="Ops")
    e = gl.post_entry(entry(env, "520201", "110110", 10, cost_center=cc), env.accountant)
    assert e.state == "posted"


def test_cost_center_setting_off_by_default_and_does_not_affect_non_expense_accounts(env):
    assert env.c.require_cost_center_on_expenses is False
    e = gl.post_entry(entry(env, "520201", "110110", 10), env.accountant)  # no cost center, no error
    assert e.state == "posted"

    env.c.require_cost_center_on_expenses = True
    env.c.save(update_fields=["require_cost_center_on_expenses"])
    # 110110 (bank, an asset) is unaffected by the expense-only setting either way.
    e2 = gl.post_entry(entry(env, "110110", "110111", 10), env.cfo)
    assert e2.state == "posted"


def test_account_level_cost_center_flag_still_enforced_regardless_of_company_setting(env):
    # Regression: an account's own requires_cost_center=True must still be enforced even when the
    # blanket company setting is off.
    acc = Account.objects.get(company=env.c, code="520201")
    acc.requires_cost_center = True
    acc.save(update_fields=["requires_cost_center"])
    assert env.c.require_cost_center_on_expenses is False
    with pytest.raises(BusinessError) as ex:
        gl.post_entry(entry(env, "520201", "110110", 10), env.accountant)
    assert "cost center is required" in str(ex.value.details)


def test_related_party_balances_report_groups_by_partner(env):
    gl.post_entry(entry(env, "110207", "110110", 100, partner=env.customer), env.cfo)
    e2 = gl.create_entry(env.c, env.J["GEN"], env.d(3, 15), [
        gl.LineSpec(account=env.A["110110"], debit=D(40)),
        gl.LineSpec(account=env.A["210106"], credit=D(40), partner=env.vendor),
    ], user=env.cfo)
    gl.post_entry(e2, env.cfo)

    data = reports.related_party_balances(env.c, env.d(3, 31))
    by_account = {r["account"]: r for r in data["rows"]}
    assert by_account["110207"]["partner"] == env.customer.name
    assert D(by_account["110207"]["balance"]) == D(100)
    assert by_account["210106"]["partner"] == env.vendor.name
    assert D(by_account["210106"]["balance"]) == D(-40)


def test_closed_and_locked_periods(env):
    p = FiscalPeriod.objects.get(company=env.c, start_date=env.d(2, 1))
    gl.set_period_state(FiscalPeriod.objects.get(company=env.c, start_date=env.d(1, 1)), PeriodState.CLOSED,
                        env.controller)
    gl.set_period_state(p, PeriodState.CLOSED, env.controller)
    with pytest.raises(BusinessError, match="Only authorised users"):
        gl.post_entry(entry(env, "520201", "110110", 10, on=env.d(2, 10)), env.accountant)
    JournalEntry.objects.filter(state="draft").delete()  # the refused draft
    # Item #9 (FC's Section 17 item 4 review continued): the controller holds
    # ledger.period.post_closed, but that alone is no longer enough -- a second, CFO/CEO-level
    # approval with a recorded reason is required before anything can post into a closed period.
    with pytest.raises(BusinessError, match="Submit a posting-override request"):
        gl.post_entry(entry(env, "520201", "110110", 10, on=env.d(2, 10)), env.controller)
    JournalEntry.objects.filter(state="draft").delete()
    from apps.approvals.models import ApprovalRequest
    from apps.approvals.services import decide

    req = gl.request_closed_period_posting(p, env.controller, reason="late vendor bill")
    assert req.state == "to_approve"
    approval = ApprovalRequest.objects.get(document_id=req.pk, document_type="closed_period_posting")
    decide(approval, env.cfo, True)
    req.refresh_from_db()
    assert req.state == "approved"
    e = gl.post_entry(entry(env, "520201", "110110", 10, on=env.d(2, 10)), env.controller)
    assert e.state == "posted"
    req.refresh_from_db()
    assert req.state == "done"  # consumed -- posting again needs a fresh approved request
    with pytest.raises(BusinessError, match="Submit a posting-override request"):
        gl.post_entry(entry(env, "520201", "110110", 10, on=env.d(2, 10)), env.controller)
    JournalEntry.objects.filter(state="draft").delete()
    with pytest.raises(BusinessError):  # controller cannot lock
        gl.set_period_state(p, PeriodState.LOCKED, env.controller)
    gl.set_period_state(p, PeriodState.LOCKED, env.cfo)
    with pytest.raises(BusinessError, match="locked"):
        gl.post_entry(entry(env, "520201", "110110", 10, on=env.d(2, 11)), env.cfo)
    with pytest.raises(BusinessError, match="cannot be reopened"):
        gl.set_period_state(p, PeriodState.OPEN, env.cfo)


def test_closed_period_cannot_be_reopened_directly(env):
    # FC's 2026-12-16 transaction-test report, item #1: reopening a CLOSED period used to need
    # only ledger.period.close -- the same permission that closed it -- so the same Controller
    # could reopen and post into it alone, with no second approval or recorded reason. Now it goes
    # through the same maker-checker flow a LOCKED period already used.
    p = FiscalPeriod.objects.get(company=env.c, start_date=env.d(2, 1))
    gl.set_period_state(p, PeriodState.CLOSED, env.controller)
    with pytest.raises(BusinessError, match="cannot be reopened"):
        gl.set_period_state(p, PeriodState.OPEN, env.controller)
    p.refresh_from_db()
    assert p.state == PeriodState.CLOSED

    req = gl.request_period_reopen(p, env.controller, reason="correcting a misposted entry")
    assert req.state == "to_approve"
    p.refresh_from_db()
    assert p.state == PeriodState.CLOSED  # untouched until applied

    from apps.approvals.models import ApprovalRequest
    from apps.approvals.services import decide

    approval = ApprovalRequest.objects.get(document_id=req.pk, document_type="period_reopen")
    with pytest.raises(BusinessError, match="Segregation"):
        decide(approval, env.controller, True)  # the maker cannot approve their own request
    decide(approval, env.cfo, True)
    req.refresh_from_db()
    assert req.state == "approved"

    p2 = gl.apply_period_reopen(req, env.cfo)
    assert p2.state == PeriodState.OPEN


# FC screen-review item #6 (2026-12-13): the ClosedPeriodPostingRequest this override consumed
# now links to the entry it actually authorised, so a controller can see real post-close postings.
def test_post_close_entries_report_links_the_consumed_override_to_its_entry(env):
    p = FiscalPeriod.objects.get(company=env.c, start_date=env.d(2, 1))
    gl.set_period_state(FiscalPeriod.objects.get(company=env.c, start_date=env.d(1, 1)), PeriodState.CLOSED,
                        env.controller)
    gl.set_period_state(p, PeriodState.CLOSED, env.controller)
    from apps.approvals.models import ApprovalRequest
    from apps.approvals.services import decide

    req = gl.request_closed_period_posting(p, env.controller, reason="late vendor bill")
    approval = ApprovalRequest.objects.get(document_id=req.pk, document_type="closed_period_posting")
    decide(approval, env.cfo, True)
    e = gl.post_entry(entry(env, "520201", "110110", 10, on=env.d(2, 10)), env.controller)

    req.refresh_from_db()
    assert req.entry_id == e.pk

    data = reports.post_close_entries(env.c, env.d(2, 1), env.d(2, 28))
    row = next(r for r in data["rows"] if r["entry_id"] == e.pk)
    assert row["period"] == p.name
    assert row["reason"] == "late vendor bill"
    assert row["posted_by"] == (env.controller.get_full_name() or env.controller.username)
    assert D(row["amount"]) == D(10)


def test_company_lock_date(env):
    env.c.lock_date = env.d(3, 31)
    env.c.save()
    with pytest.raises(BusinessError, match="locked up to"):
        gl.post_entry(entry(env, "520201", "110110", 10, on=env.d(3, 31)), env.cfo)


def test_future_date_policy_allow_by_default(env):
    # Default "allow" policy: posting a future-dated document succeeds with no warning, and
    # existing company fixtures are unaffected unless they opt in.
    assert env.c.accounting.future_date_policy == "allow"
    future = timezone.localdate() + timedelta(days=1)
    e = gl.post_entry(entry(env, "520201", "110110", 10, on=future), env.accountant)
    assert e.state == "posted"
    assert not AuditLog.objects.filter(company=env.c, action="future_dated_posting_warning").exists()


def test_future_date_policy_warn_posts_and_logs(env):
    env.c.accounting.future_date_policy = "warn"
    env.c.accounting.save()
    future = timezone.localdate() + timedelta(days=1)
    e = gl.post_entry(entry(env, "520201", "110110", 10, on=future), env.accountant)
    assert e.state == "posted"
    log = AuditLog.objects.get(company=env.c, action="future_dated_posting_warning")
    assert log.changes["date"] == str(future)


def test_future_date_policy_block_rejects_posting(env):
    env.c.accounting.future_date_policy = "block"
    env.c.accounting.save()
    future = timezone.localdate() + timedelta(days=1)
    with pytest.raises(BusinessError, match="is in the future"):
        gl.post_entry(entry(env, "520201", "110110", 10, on=future), env.accountant)
    # A same-day (not future) posting is unaffected by the policy.
    e = gl.post_entry(entry(env, "520201", "110110", 10, on=timezone.localdate()), env.accountant)
    assert e.state == "posted"


def test_reversal(env):
    e = gl.post_entry(entry(env, "520201", "110110", 100), env.accountant)
    rev = gl.reverse_entry(e, env.senior, reason="duplicate")
    assert rev.reversal_of_id == e.pk and rev.state == "posted"
    tb = reports.trial_balance(env.c, env.d(1, 1), env.d(12, 31))
    assert all(D(r["closing"]) == 0 for r in tb["rows"] if r["code"] == "520201")
    with pytest.raises(BusinessError, match="already reversed"):
        gl.reverse_entry(e, env.senior)


def test_db_blocks_editing_posted_entries(env):
    e = gl.post_entry(entry(env, "520201", "110110", 100), env.accountant)
    with pytest.raises(DatabaseError, match="immutable"):
        with transaction.atomic():
            JournalEntry.objects.filter(pk=e.pk).update(narration="tampered")
    with pytest.raises(DatabaseError, match="immutable"):
        with transaction.atomic():
            JournalLine.objects.filter(entry=e).update(debit=D(1))
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            JournalEntry.objects.filter(pk=e.pk).delete()


def test_db_rejects_unbalanced_posted_entry_at_commit(env):
    e = entry(env, "520201", "110110", 100)
    with pytest.raises(DatabaseError, match="not balanced"):
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            JournalLine.objects.filter(entry=e, credit__gt=0).update(credit=D(90))
            JournalLine.objects.filter(entry=e).update(posted=True)
            JournalEntry.objects.filter(pk=e.pk).update(state="posted", number="HACK/1", total_debit=100,
                                                        total_credit=90)


def test_audit_log_append_only_and_chain(env):
    gl.post_entry(entry(env, "520201", "110110", 100), env.accountant)
    ok, _ = AuditLog.verify_chain()
    assert ok
    with pytest.raises(DatabaseError, match="append-only"):
        with transaction.atomic():
            AuditLog.objects.all().update(action="x")


def test_reports_balance_and_year_close(env):
    gl.post_entry(entry(env, "110110", "310101", 1000), env.accountant)
    inv_rev = gl.create_entry(env.c, env.J["GEN"], env.d(4, 1), [
        gl.LineSpec(account=env.A["110101"], debit=D(500)),
        gl.LineSpec(account=env.A["410102"], credit=D(500)),
    ], user=env.accountant)
    gl.post_entry(inv_rev, env.accountant)
    gl.post_entry(entry(env, "520201", "110110", 200, on=env.d(4, 2)), env.accountant)
    bs = reports.balance_sheet(env.c, env.d(12, 31))
    assert bs["balanced"] and D(bs["current_year_result"]) == D(300)
    pl = reports.income_statement(env.c, env.d(1, 1), env.d(12, 31))
    assert D(pl["net_profit"]) == D(300)
    for p in FiscalPeriod.objects.filter(company=env.c):
        gl.set_period_state(p, PeriodState.CLOSED, env.cfo)
    fy = FiscalPeriod.objects.filter(company=env.c).first().fiscal_year
    closing = gl.close_fiscal_year(fy, env.cfo)
    assert closing.is_closing
    bs = reports.balance_sheet(env.c, env.d(12, 31))
    assert bs["balanced"] and D(bs["current_year_result"]) == 0
    re = next(r for s in bs["sections"] for r in s["rows"] if r["code"] == "320101")
    assert D(re["amount"]) == D(300)
    # P&L report still shows the year's real result (closing entry excluded)
    assert D(reports.income_statement(env.c, env.d(1, 1), env.d(12, 31))["net_profit"]) == D(300)


def test_foreign_currency_entry_balances_in_base(env):
    from apps.core.models import ExchangeRate
    ExchangeRate.objects.create(company=env.c, currency_id="EUR", date=env.d(1, 1), rate=D("1.0833333333"))
    specs = [gl.LineSpec(account=env.A["520201"], debit=D("33.33")),
             gl.LineSpec(account=env.A["520202"], debit=D("33.33")),
             gl.LineSpec(account=env.A["520203"], debit=D("33.34")),
             gl.LineSpec(account=env.A["110111"], credit=D("100"))]
    specs = gl.lines_from_document_amounts(env.c, D("1.0833333333"), specs)
    e = gl.create_entry(env.c, env.J["GEN"], env.d(3, 3), specs, user=env.accountant, currency="EUR",
                        rate=D("1.0833333333"))
    e = gl.post_entry(e, env.accountant)
    assert e.total_debit == e.total_credit == D("108.33")


def test_account_tree_rules(env):
    from django.core.exceptions import ValidationError
    from apps.ledger.models import Account
    bad = Account(company=env.c, code="9999", name="x", parent=env.A["5202"], account_class="expense",
                  account_type="expense")
    with pytest.raises(ValidationError, match="start with the parent code"):
        bad.clean()
    bad = Account(company=env.c, code="520299", name="x", parent=env.A["5202"], account_class="expense",
                  account_type="revenue")
    with pytest.raises(ValidationError):
        bad.clean()
    leaf_parent = Account(company=env.c, code="52020101", name="x", parent=env.A["520201"],
                          account_class="expense", account_type="expense")
    with pytest.raises(ValidationError, match="group"):
        leaf_parent.clean()
