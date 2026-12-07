"""Outbound email worker. Run continuously: python manage.py send_pending_emails --loop

Mirrors apps.integrations.management.commands.deliver_webhooks: a DB-backed outbox, polled with
select_for_update(skip_locked=True), retried with exponential backoff."""
import time
from datetime import timedelta

from django.core.mail import EmailMultiAlternatives
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.messaging.models import EmailKind, OutboundEmail
from apps.messaging.pdf import render_invoice_pdf, render_statement_pdf
from apps.partners.services import build_statement

MAX_ATTEMPTS = 5


def build_attachment(oe):
    if oe.kind == EmailKind.INVOICE:
        pdf = render_invoice_pdf(oe.invoice)
        filename = f"{oe.invoice.number or oe.invoice.pk}.pdf"
    else:
        data = build_statement(oe.partner, oe.statement_date_from, oe.statement_date_to)
        pdf = render_statement_pdf(oe.partner, oe.statement_date_from, oe.statement_date_to, **data)
        filename = f"statement-{oe.partner.code}.pdf"
    return filename, pdf


def send(oe):
    filename, pdf = build_attachment(oe)
    msg = EmailMultiAlternatives(subject=oe.subject, body=oe.message, to=oe.to, cc=oe.cc or None)
    msg.attach(filename, pdf, "application/pdf")
    msg.send()


class Command(BaseCommand):
    help = "Send pending invoice/statement emails"

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true")

    def handle(self, *args, **opts):
        while True:
            n = self.run_once()
            if not opts["loop"]:
                self.stdout.write(f"processed {n}")
                return
            time.sleep(2 if n else 5)

    def run_once(self):
        with transaction.atomic():
            # of=("self",): invoice is a nullable FK, so select_related("invoice") is a LEFT OUTER
            # JOIN -- Postgres refuses FOR UPDATE on the nullable side of an outer join unless the
            # lock is scoped to just this table.
            batch = list(OutboundEmail.objects.select_for_update(skip_locked=True, of=("self",))
                         .select_related("invoice", "partner")
                         .filter(status="pending", next_attempt_at__lte=timezone.now())[:20])
            for oe in batch:
                oe.attempts += 1
                try:
                    send(oe)
                    oe.status, oe.sent_at, oe.last_error = "sent", timezone.now(), ""
                except Exception as e:
                    oe.last_error = str(e)[:500]
                    oe.status = "failed" if oe.attempts >= MAX_ATTEMPTS else "pending"
                    if oe.status == "pending":
                        oe.next_attempt_at = timezone.now() + timedelta(seconds=30 * 2 ** oe.attempts)
                oe.save()
        return len(batch)
