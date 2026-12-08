"""Time-spent-on-page/task for the Team Activity screen (raised 2026-12-08: "you can track who
is logged in and did what but not ... how long"). Two additions, both computed at read time from
the existing PresenceEvent/UserPresence data -- no new write-path or migration:

- TeamActivityViewSet.history (apps/iam/views.py) now returns duration_minutes per event: the
  gap to the *next* chronological event, which is how long they stayed on that row's
  module/section. A logout row has no duration (nothing follows it to measure); the most recent
  non-logout row gets an ongoing duration up to now if the user is still online.
- UserPresenceSerializer.time_on_page_minutes (apps/iam/serializers.py): how long since the most
  recent login/switch event, i.e. time on their *current* page, shown in the main table."""
from datetime import timedelta

from django.utils import timezone

from apps.iam.models import PresenceEvent, User, UserPresence

PWD = "Str0ng!Password#1"


def make_admin(username="teamactivity_admin"):
    return User.objects.create_user(username=username, email=f"{username}@t.local", password=PWD,
                                     is_superuser=True)


def ev(user, company, at, event, module_code="sales", section="Sales orders"):
    return PresenceEvent.objects.create(user=user, company=company, module_code=module_code, section=section,
                                        event=event, at=at)


def test_history_duration_is_gap_to_next_event(api, env):
    admin = make_admin()
    t0 = timezone.now() - timedelta(hours=2)
    e1 = ev(env.clerk, env.c, t0, "login")
    e2 = ev(env.clerk, env.c, t0 + timedelta(minutes=15), "switch", section="Vendor bills")
    ev(env.clerk, env.c, t0 + timedelta(minutes=40), "logout")
    UserPresence.objects.create(user=env.clerk, company=env.c, module_code="billing", section="Vendor bills",
                                last_heartbeat=t0 + timedelta(minutes=40), ended_at=t0 + timedelta(minutes=40))

    cl = api(admin)
    r = cl.get(f"/api/team-activity/{env.clerk.pk}/history/")
    assert r.status_code == 200, r.content[:300]
    by_id = {row["id"]: row for row in r.data}

    assert by_id[e1.pk]["duration_minutes"] == 15.0
    assert by_id[e2.pk]["duration_minutes"] == 25.0


def test_history_logout_row_has_no_duration(api, env):
    admin = make_admin("ta_admin2")
    t0 = timezone.now() - timedelta(hours=1)
    ev(env.clerk, env.c, t0, "login")
    e_logout = ev(env.clerk, env.c, t0 + timedelta(minutes=10), "logout")
    UserPresence.objects.create(user=env.clerk, company=env.c, module_code="sales", section="Sales orders",
                                last_heartbeat=t0 + timedelta(minutes=10), ended_at=t0 + timedelta(minutes=10))

    r = api(admin).get(f"/api/team-activity/{env.clerk.pk}/history/")
    by_id = {row["id"]: row for row in r.data}
    assert by_id[e_logout.pk]["duration_minutes"] is None


def test_history_most_recent_event_duration_is_ongoing_if_still_online(api, env):
    admin = make_admin("ta_admin3")
    t0 = timezone.now() - timedelta(minutes=10)
    e_login = ev(env.accountant, env.c, t0, "login")
    UserPresence.objects.create(user=env.accountant, company=env.c, module_code="sales", section="Sales orders",
                                last_heartbeat=timezone.now())

    r = api(admin).get(f"/api/team-activity/{env.accountant.pk}/history/")
    by_id = {row["id"]: row for row in r.data}
    assert by_id[e_login.pk]["duration_minutes"] is not None
    assert by_id[e_login.pk]["duration_minutes"] >= 9.0  # ~10 minutes, allow for test run time


def test_history_most_recent_event_duration_is_none_once_offline(api, env):
    admin = make_admin("ta_admin4")
    t0 = timezone.now() - timedelta(minutes=10)
    e_login = ev(env.accountant, env.c, t0, "login")
    UserPresence.objects.create(user=env.accountant, company=env.c, module_code="sales", section="Sales orders",
                                last_heartbeat=t0, ended_at=timezone.now())

    r = api(admin).get(f"/api/team-activity/{env.accountant.pk}/history/")
    by_id = {row["id"]: row for row in r.data}
    assert by_id[e_login.pk]["duration_minutes"] is None


def test_time_on_page_minutes_in_team_activity_list(api, env):
    admin = make_admin("ta_admin5")
    t0 = timezone.now() - timedelta(minutes=20)
    ev(env.senior, env.c, t0, "login")
    UserPresence.objects.create(user=env.senior, company=env.c, module_code="sales", section="Sales orders",
                                last_heartbeat=timezone.now())

    r = api(admin).get("/api/team-activity/")
    row = next(x for x in r.data if x["user"] == env.senior.pk)
    assert row["time_on_page_minutes"] >= 19.0


def test_time_on_page_minutes_none_when_offline(api, env):
    admin = make_admin("ta_admin6")
    t0 = timezone.now() - timedelta(hours=3)
    ev(env.senior, env.c, t0, "login")
    UserPresence.objects.create(user=env.senior, company=env.c, module_code="sales", section="Sales orders",
                                last_heartbeat=t0, ended_at=t0 + timedelta(minutes=5))

    r = api(admin).get("/api/team-activity/")
    row = next(x for x in r.data if x["user"] == env.senior.pk)
    assert row["time_on_page_minutes"] is None
