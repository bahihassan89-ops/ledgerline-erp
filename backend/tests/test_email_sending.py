from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing import services as billing
from apps.billing.models import Invoice, InvoiceLine
from apps.messaging.management.commands.send_pending_emails import Command as SendPendingEmailsCommand
from apps.messaging.models import EmailKind, OutboundEmail
from apps.messaging.pdf import render_invoice_pdf, render_statement_pdf
from apps.messaging.services import queue_invoice_email, queue_statement_email

from .conftest import make_user


def client(env, user):
    c = APIClient()
    c.force_authenticate(user)
    c.credentials(HTTP_X_COMPANY=str(env.c.pk))
    return c


def post_bill(env, amount=20000):
    bill = Invoice.objects.create(company=env.c, move_type="in_invoice", partner=env.vendor, currency_id="USD",
                                  date=env.d(6, 1), created_by=env.clerk)
    InvoiceLine.objects.create(invoice=bill, description="x", account=env.A["520303"], quantity=1,
                               unit_price=amount, tax=env.exempt_p)
    return billing.post_invoice(bill, env.accountant)


# --------------------------------------------------------------------------- billing.invoice.email / .bill.email

def test_clerk_cannot_email_invoice(env):
    bill = post_bill(env)
    r = client(env, env.clerk).post(f"/api/bills/{bill.pk}/email/", {}, format="json")
    assert r.status_code == 403, r.content[:300]
    assert not OutboundEmail.objects.exists()


def test_accountant_can_email_posted_bill_and_outbound_email_is_queued(env):
    env.vendor.email = "vendor@example.com"
    env.vendor.save(update_fields=["email"])
    bill = post_bill(env)
    r = client(env, env.accountant).post(f"/api/bills/{bill.pk}/email/", {}, format="json")
    assert r.status_code == 202, r.content[:300]
    oe = OutboundEmail.objects.get(pk=r.data["id"])
    assert oe.kind == EmailKind.INVOICE
    assert oe.invoice_id == bill.pk
    assert oe.status == "pending"
    assert oe.to == ["vendor@example.com"]  # defaulted from partner.email


def test_draft_invoice_cannot_be_emailed(env):
    bill = Invoice.objects.create(company=env.c, move_type="in_invoice", partner=env.vendor, currency_id="USD",
                                  date=env.d(6, 1), created_by=env.clerk)
    InvoiceLine.objects.create(invoice=bill, description="x", account=env.A["520303"], quantity=1,
                               unit_price=1000, tax=env.exempt_p)
    r = client(env, env.accountant).post(f"/api/bills/{bill.pk}/email/", {}, format="json")
    assert r.status_code == 422, r.content[:300]
    assert not OutboundEmail.objects.exists()


def test_email_rejected_with_no_recipient_when_partner_has_no_email(env):
    assert not env.vendor.email
    bill = post_bill(env)
    r = client(env, env.accountant).post(f"/api/bills/{bill.pk}/email/", {}, format="json")
    assert r.status_code == 400, r.content[:300]


def test_explicit_to_overrides_partner_email_default(env):
    env.vendor.email = "vendor@example.com"
    env.vendor.save(update_fields=["email"])
    bill = post_bill(env)
    r = client(env, env.accountant).post(f"/api/bills/{bill.pk}/email/",
                                         {"to": ["ap@other.example.com"], "cc": ["cc@other.example.com"]},
                                         format="json")
    assert r.status_code == 202, r.content[:300]
    oe = OutboundEmail.objects.get(pk=r.data["id"])
    assert oe.to == ["ap@other.example.com"] and oe.cc == ["cc@other.example.com"]


# --------------------------------------------------------------------------- partners.statement.email

def test_clerk_cannot_email_statement(env):
    r = client(env, env.clerk).post(f"/api/partners/{env.customer.pk}/email-statement/", {}, format="json")
    assert r.status_code == 403, r.content[:300]


def test_accountant_can_email_statement_and_defaults_to_from_partner(env):
    env.customer.email = "ar@example.com"
    env.customer.save(update_fields=["email"])
    r = client(env, env.accountant).post(f"/api/partners/{env.customer.pk}/email-statement/", {}, format="json")
    assert r.status_code == 202, r.content[:300]
    oe = OutboundEmail.objects.get(pk=r.data["id"])
    assert oe.kind == EmailKind.STATEMENT
    assert oe.partner_id == env.customer.pk
    assert oe.to == ["ar@example.com"]


def test_email_statement_rejected_with_no_recipient(env):
    assert not env.customer.email
    r = client(env, env.accountant).post(f"/api/partners/{env.customer.pk}/email-statement/", {}, format="json")
    assert r.status_code == 400, r.content[:300]


# --------------------------------------------------------------------------- send_pending_emails worker

def test_worker_sends_invoice_with_pdf_attachment_and_marks_sent(env):
    bill = post_bill(env)
    oe = queue_invoice_email(bill, ["vendor@example.com"], [], "Your bill", "See attached.", env.accountant)

    cmd = SendPendingEmailsCommand()
    n = cmd.run_once()

    assert n == 1
    oe.refresh_from_db()
    assert oe.status == "sent"
    assert oe.sent_at is not None
    assert len(mail.outbox) == 1
    sent = mail.outbox[0]
    assert sent.to == ["vendor@example.com"]
    assert len(sent.attachments) == 1
    filename, content, mimetype = sent.attachments[0]
    assert filename.endswith(".pdf")
    assert mimetype == "application/pdf"
    assert content.startswith(b"%PDF")


def test_worker_sends_statement_with_pdf_attachment(env):
    today = timezone.localdate()
    oe = queue_statement_email(env.customer, today.replace(month=1, day=1), today, ["ar@example.com"], [],
                               "Statement", "", env.accountant)

    n = SendPendingEmailsCommand().run_once()

    assert n == 1
    oe.refresh_from_db()
    assert oe.status == "sent"
    assert len(mail.outbox) == 1
    _filename, content, _mimetype = mail.outbox[0].attachments[0]
    assert content.startswith(b"%PDF")


def test_worker_retries_with_backoff_then_fails_after_max_attempts(env, monkeypatch):
    bill = post_bill(env)
    oe = queue_invoice_email(bill, ["vendor@example.com"], [], "Your bill", "", env.accountant)

    import apps.messaging.management.commands.send_pending_emails as mod

    def boom(_oe):
        raise RuntimeError("smtp unreachable")

    monkeypatch.setattr(mod, "send", boom)

    before = timezone.now()
    SendPendingEmailsCommand().run_once()
    oe.refresh_from_db()
    assert oe.attempts == 1
    assert oe.status == "pending"  # still under MAX_ATTEMPTS, will retry
    assert oe.last_error == "smtp unreachable"
    assert oe.next_attempt_at > before + timedelta(seconds=29)  # 30 * 2**1 backoff

    # Fast-forward attempts to the cutoff.
    oe.attempts = mod.MAX_ATTEMPTS - 1
    oe.next_attempt_at = timezone.now()
    oe.save(update_fields=["attempts", "next_attempt_at"])
    SendPendingEmailsCommand().run_once()
    oe.refresh_from_db()
    assert oe.attempts == mod.MAX_ATTEMPTS
    assert oe.status == "failed"


def test_worker_only_picks_up_due_rows(env):
    bill = post_bill(env)
    oe = queue_invoice_email(bill, ["vendor@example.com"], [], "Your bill", "", env.accountant)
    oe.next_attempt_at = timezone.now() + timedelta(hours=1)
    oe.save(update_fields=["next_attempt_at"])

    n = SendPendingEmailsCommand().run_once()

    assert n == 0
    oe.refresh_from_db()
    assert oe.status == "pending"
    assert len(mail.outbox) == 0


# --------------------------------------------------------------------------- PDF rendering smoke tests

def test_render_invoice_pdf_produces_a_pdf(env):
    bill = post_bill(env)
    pdf = render_invoice_pdf(bill)
    assert pdf.startswith(b"%PDF")


def test_render_statement_pdf_produces_a_pdf(env):
    today = timezone.localdate()
    from apps.partners.services import build_statement
    data = build_statement(env.customer, today.replace(month=1, day=1), today)
    pdf = render_statement_pdf(env.customer, today.replace(month=1, day=1), today, **data)
    assert pdf.startswith(b"%PDF")


# --------------------------------------------------------------------------- deploy-step regression

def test_sync_chart_update_roles_grants_new_email_permissions_to_existing_accountant_role(env):
    from apps.iam.models import Role

    role = Role.objects.get(company=env.c, name="Accountant")
    role.permissions = [p for p in role.permissions
                        if p not in ("billing.invoice.email", "billing.bill.email", "partners.statement.email")]
    role.save(update_fields=["permissions"])

    from django.core.management import call_command
    call_command("sync_chart", code=env.c.code, update_roles=True)

    role.refresh_from_db()
    assert "billing.invoice.email" in role.permissions
    assert "billing.bill.email" in role.permissions
    assert "partners.statement.email" in role.permissions
