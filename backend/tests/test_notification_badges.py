"""Per-nav-item/group unread-notification badges (raised 2026-12-08, built 2026-12-09):
GET /api/notifications/unread-urls/ feeds Layout.tsx's sidebar badges. Scoped to the
currently-selected company (via X-Company) plus company-less/system notifications, excludes
already-read rows and rows with no url (they can't map to a nav item anyway)."""
from apps.core import notify
from apps.core.models import Company
from apps.iam.models import Membership


def test_unread_urls_returns_current_company_notifications(env, api):
    notify.send(env.accountant, "Bill posted", url="/bills/1", company_id=env.c.pk)
    notify.send(env.accountant, "Invoice posted", url="/invoices/2", company_id=env.c.pk)

    r = api(env.accountant).get("/api/notifications/unread-urls/")
    assert r.status_code == 200
    assert set(r.data["urls"]) == {"/bills/1", "/invoices/2"}


def test_unread_urls_includes_company_less_notifications(env, api):
    notify.send(env.accountant, "System notice", url="/audit", company_id=None)

    r = api(env.accountant).get("/api/notifications/unread-urls/")
    assert "/audit" in r.data["urls"]


def test_unread_urls_excludes_other_companys_notifications(env, api):
    other = Company.objects.create(name="Other", code="other-notif", base_currency_id="USD")
    Membership.objects.create(user=env.accountant, company=other, active=True)
    notify.send(env.accountant, "Other co bill", url="/bills/99", company_id=other.pk)
    notify.send(env.accountant, "This co bill", url="/bills/1", company_id=env.c.pk)

    cl = api(env.accountant)
    r = cl.get("/api/notifications/unread-urls/")  # defaults to X-Company=env.c
    assert r.data["urls"] == ["/bills/1"]

    cl.credentials(HTTP_X_COMPANY=str(other.pk))
    r2 = cl.get("/api/notifications/unread-urls/")
    assert r2.data["urls"] == ["/bills/99"]


def test_unread_urls_excludes_read_and_blank_url(env, api):
    read = notify.send(env.accountant, "Already read", url="/bills/1", company_id=env.c.pk)
    cl = api(env.accountant)
    cl.post(f"/api/notifications/{read.pk}/read/")
    notify.send(env.accountant, "No url", url="", company_id=env.c.pk)

    r = cl.get("/api/notifications/unread-urls/")
    assert r.data["urls"] == []


def test_unread_urls_only_returns_the_requesting_users_own(env, api):
    notify.send(env.accountant, "For accountant", url="/bills/1", company_id=env.c.pk)
    notify.send(env.cfo, "For cfo", url="/bills/2", company_id=env.c.pk)

    r = api(env.accountant).get("/api/notifications/unread-urls/")
    assert r.data["urls"] == ["/bills/1"]
