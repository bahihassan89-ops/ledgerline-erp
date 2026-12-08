"""Email delivery for in-app notifications (raised 2026-12-08): notify.send() now also emails the
recipient (apps/core/notify_email.py), best-effort like push, respecting the per-user
notify_email_enabled opt-out (default on) and the MeView self-service PATCH that flips it."""
from django.core import mail

from apps.core import notify


def test_notification_email_sent_by_default(env):
    notif = notify.send(env.accountant, "Approval needed", body="Vendor bill #1", url="/approvals/1",
                        category="approval", company_id=env.c.pk)

    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert sent.to == [env.accountant.email]
    assert sent.subject == "Approval needed"
    assert "Vendor bill #1" in sent.body
    assert "/approvals/1" in sent.body
    assert notif.pk is not None  # the in-app Notification row still gets created either way


def test_notification_email_skipped_when_opted_out(env):
    env.accountant.notify_email_enabled = False
    env.accountant.save(update_fields=["notify_email_enabled"])

    notify.send(env.accountant, "Approval needed", url="/approvals/1", company_id=env.c.pk)

    assert len(mail.outbox) == 0


def test_notification_email_skipped_with_no_address(env):
    env.accountant.email = ""
    env.accountant.save(update_fields=["email"])

    notify.send(env.accountant, "Approval needed", company_id=env.c.pk)

    assert len(mail.outbox) == 0


def test_notification_creation_survives_email_failure(env, monkeypatch):
    import apps.core.notify_email as mod

    def boom(_notif):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(mod, "send_notification_email", boom)

    notif = notify.send(env.accountant, "Approval needed", company_id=env.c.pk)

    assert notif.pk is not None
    assert len(mail.outbox) == 0


def test_me_patch_toggles_email_preference(api, env):
    cl = api(env.accountant)
    r = cl.get("/api/auth/me/")
    assert r.status_code == 200
    assert r.data["notify_email_enabled"] is True

    r2 = cl.patch("/api/auth/me/", {"notify_email_enabled": False}, format="json")
    assert r2.status_code == 200
    assert r2.data["notify_email_enabled"] is False
    env.accountant.refresh_from_db()
    assert env.accountant.notify_email_enabled is False


def test_me_patch_requires_a_field(api, env):
    cl = api(env.accountant)
    r = cl.patch("/api/auth/me/", {}, format="json")
    assert r.status_code == 400
