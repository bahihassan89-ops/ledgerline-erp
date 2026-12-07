from django.db import models
from django.utils import timezone

from apps.core.models import CompanyScoped


class EmailKind(models.TextChoices):
    INVOICE = "invoice", "Invoice / bill / credit-debit note"
    STATEMENT = "statement", "Partner statement"


class OutboundEmail(CompanyScoped):
    """Outbox: rows are written in the same request as the manual 'Send by email' action, then
    delivered by the `send_pending_emails` worker -- mirrors apps.integrations.WebhookDelivery."""
    kind = models.CharField(max_length=10, choices=EmailKind.choices)
    invoice = models.ForeignKey("billing.Invoice", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="emails")
    partner = models.ForeignKey("partners.Partner", on_delete=models.PROTECT, related_name="outbound_emails")
    # Only set when kind == STATEMENT; re-used at send time to regenerate the identical statement PDF.
    statement_date_from = models.DateField(null=True, blank=True)
    statement_date_to = models.DateField(null=True, blank=True)
    to = models.JSONField(default=list)
    cc = models.JSONField(default=list, blank=True)
    subject = models.CharField(max_length=255)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=10, default="pending", db_index=True)  # pending / sent / failed
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    last_error = models.CharField(max_length=500, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]
