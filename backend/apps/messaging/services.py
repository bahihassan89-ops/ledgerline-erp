from apps.core import audit

from .models import EmailKind, OutboundEmail


def queue_invoice_email(invoice, to, cc, subject, message, user):
    """Creates the OutboundEmail row only -- actual sending happens in the send_pending_emails
    worker, mirroring apps.planning.services.run_due's split between a manually/scheduler-
    triggered call and a background worker."""
    oe = OutboundEmail.objects.create(
        company=invoice.company, kind=EmailKind.INVOICE, invoice=invoice, partner=invoice.partner,
        to=to, cc=cc or [], subject=subject, message=message, created_by=user)
    audit.record("invoice_emailed", invoice, {"to": to, "cc": cc or [], "outbound_email_id": oe.pk})
    return oe


def queue_statement_email(partner, date_from, date_to, to, cc, subject, message, user):
    oe = OutboundEmail.objects.create(
        company=partner.company, kind=EmailKind.STATEMENT, partner=partner,
        statement_date_from=date_from, statement_date_to=date_to,
        to=to, cc=cc or [], subject=subject, message=message, created_by=user)
    audit.record("statement_emailed", partner, {"to": to, "cc": cc or [], "outbound_email_id": oe.pk},
                 company_id=partner.company_id)
    return oe
