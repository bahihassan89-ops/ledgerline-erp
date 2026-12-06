"""Egyptian Tax Authority (ETA) e-invoicing."""
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.core.crypto import EncryptedTextField
from apps.core.models import CompanyScoped
from apps.core.signals import audited

HOSTS = {
    "preprod": {"id": "https://id.preprod.eta.gov.eg", "api": "https://api.preprod.invoicing.eta.gov.eg",
                "portal": "https://preprod.invoicing.eta.gov.eg"},
    "prod": {"id": "https://id.eta.gov.eg", "api": "https://api.invoicing.eta.gov.eg",
             "portal": "https://invoicing.eta.gov.eg"},
}


@audited
class EtaSettings(models.Model):
    company = models.OneToOneField("core.Company", on_delete=models.CASCADE, related_name="eta")
    enabled = models.BooleanField(default=False)
    environment = models.CharField(max_length=8, default="preprod", choices=[("preprod", "Pre-production (testing)"),
                                                                             ("prod", "Production")])
    client_id = models.CharField(max_length=100, blank=True)
    client_secret = EncryptedTextField(blank=True, default="")
    taxpayer_activity_code = models.CharField(max_length=10, blank=True, help_text="ETA activity code (ISIC based)")
    branch_id = models.CharField(max_length=20, default="0")
    governate = models.CharField(max_length=60, blank=True)
    region_city = models.CharField(max_length=60, blank=True)
    street = models.CharField(max_length=200, blank=True)
    building_number = models.CharField(max_length=30, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    floor = models.CharField(max_length=20, blank=True)
    room = models.CharField(max_length=20, blank=True)
    landmark = models.CharField(max_length=120, blank=True)
    additional_information = models.CharField(max_length=200, blank=True)
    # Signing: the USB token (eSeal) is driven by a signing agent on a trusted machine; we call it over HTTPS.
    signer_mode = models.CharField(max_length=20, default="service", choices=[
        ("service", "Signing agent (USB token / HSM)"), ("unsigned_preprod", "Unsigned v0.9 (pre-production only)")])
    signer_url = models.URLField(blank=True)
    signer_token = EncryptedTextField(blank=True, default="")
    # Defaults to OFF: a company should test building/signing a handful of invoices manually
    # (via the submit-pending / resubmit actions) during preprod setup before flipping this on
    # for real-time auto-submission at go-live. The eta_sync background worker also respects
    # this flag (see apps.einvoice.management.commands.eta_sync) -- enabling ETA integration
    # alone does not cause automatic submission.
    auto_submit = models.BooleanField(default=False, help_text="Submit automatically when an invoice is posted")
    # Thresholds that change by decree: verify with your tax advisor.
    # FC review (Oct 2026): the only officially confirmed figure we found is for e-receipts
    # (ETA receipt spec v1.2): EGP 150,000 (EGP 50,000 under earlier spec versions). For invoices --
    # the only document type this system issues today -- the ETA invoice spec acknowledges a
    # threshold exists but does not publish the amount. Applying the receipt figure to invoices
    # would be a guess in the direction of collecting *fewer* national IDs, which is the riskier
    # direction for compliance, so the default here is deliberately left conservative (lower) until
    # the invoice-specific figure is confirmed with the tax advisor. Revisit if/when a dedicated
    # e-receipt document type is added (see the B2C e-receipts backlog item) -- at that point this
    # should split into a separate, receipt-specific threshold rather than sharing one field.
    person_id_threshold = models.DecimalField(
        max_digits=20, decimal_places=2, default=Decimal("25000"),
        help_text="⚖ Verify with tax advisor: individuals' national ID required at/above this invoice total "
                   "(EGP). EGP 150,000 is officially confirmed for e-receipts only (v1.2) -- the invoice "
                   "threshold itself is unpublished, so this default is kept conservative, not raised to match.")
    # FC review (Oct 2026): ETA cut the submission grace period step by step and has required
    # real-time (same-day) submission since 1 January 2023; late submission carries a penalty of
    # EGP 20,000-100,000 (Article 71, Law 206/2020). The field name/semantics (days late before a
    # warning fires) are kept for backward compatibility, but the default is now same-day (0),
    # not the outdated 7-day grace period this previously assumed.
    max_submission_days = models.PositiveSmallIntegerField(
        default=0,
        help_text="⚖ Verify with tax advisor: warn when a document isn't yet submitted this many days "
                   "after creation. ETA requires real-time (same-day) submission since 1 Jan 2023 -- "
                   "late submission risks a penalty of EGP 20,000-100,000 (Article 71, Law 206/2020). "
                   "Only raise this above 0 if your tax advisor confirms a longer grace period still "
                   "applies to your sector.")
    # Cancellation/rejection windows are ETA-set, per-document-type time limits, not something this
    # system controls: within the window the issuer may cancel (or the receiver may reject) a
    # document; after it expires ETA returns OperationPeriodOver and a credit/debit note must be
    # used instead (see Invoice.origin_invoice / refunds). Kept as settings rather than hardcoded
    # because ETA can change these windows by decision -- confirm current values with your tax
    # advisor before relying on them.
    cancellation_window_hours = models.PositiveSmallIntegerField(
        default=72, help_text="⚖ Verify with tax advisor: hours after an invoice is validated within "
                               "which the issuer may request cancellation, and the receiver may reject "
                               "it, on ETA (currently 72h for invoices under ETA's published rules). "
                               "After this window ETA refuses the request -- issue a credit or debit "
                               "note instead.")
    note_cancellation_window_hours = models.PositiveSmallIntegerField(
        default=24, help_text="⚖ Verify with tax advisor: hours after a credit or debit note is "
                               "validated within which it may be cancelled or rejected on ETA -- "
                               "shorter than the invoice window above under ETA's published rules.")

    def hosts(self):
        return HOSTS[self.environment]


# Fields deliberately excluded from the maker-checker gate below -- client_secret/signer_token are
# rotatable credentials, not compliance "settings"; they stay directly PATCH-able via
# EtaSettingsView.patch() (apps.einvoice.api), the same path used before item #3.
ETA_SECRET_FIELDS = {"client_secret", "signer_token"}


@audited
class EtaSettingsChangeRequest(CompanyScoped):
    """The maker-checker 'document' the generic approval engine (apps.approvals) acts on for a
    proposed change to EtaSettings' non-secret fields (environment, signer_mode, thresholds,
    branch address, auto_submit, ...). Per FC's review (Section 17, item 5): Level 4 (Financial
    Controller) still owns the ETA connection day-to-day (einvoice.settings.manage), but changing
    these compliance-sensitive settings now requires a separate, CFO-level (Level 5) approval.
    client_secret/signer_token are NOT gated here -- see ETA_SECRET_FIELDS above."""
    payload = models.JSONField(default=dict, help_text="Proposed {field: new_value} for non-secret EtaSettings fields")
    previous = models.JSONField(default=dict, help_text="Snapshot of the prior values for the same keys")
    reason = models.TextField(blank=True)
    state = models.CharField(max_length=10, default="draft")

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"ETA settings change for {self.company_id}: {sorted(self.payload)}"


class EtaDocState(models.TextChoices):
    PENDING = "pending", "Waiting to submit"
    SUBMITTED = "submitted", "Submitted (validating)"
    VALID = "valid", "Valid"
    INVALID = "invalid", "Invalid"
    REJECTED = "rejected", "Rejected"
    CANCEL_REQUESTED = "cancel_requested", "Cancellation requested"
    CANCELLED = "cancelled", "Cancelled"
    FAILED = "failed", "Failed (technical)"


class EtaDocument(models.Model):
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    invoice = models.OneToOneField("billing.Invoice", on_delete=models.PROTECT, related_name="eta_document")
    document_type = models.CharField(max_length=1)  # I / C / D
    internal_id = models.CharField(max_length=60)
    state = models.CharField(max_length=20, choices=EtaDocState.choices, default=EtaDocState.PENDING, db_index=True)
    payload = models.JSONField(default=dict)
    submission_uuid = models.CharField(max_length=60, blank=True)
    uuid = models.CharField(max_length=80, blank=True, db_index=True)
    long_id = models.CharField(max_length=200, blank=True)
    hash_key = models.CharField(max_length=200, blank=True)
    errors = models.JSONField(default=list, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    def public_url(self):
        if not (self.uuid and self.long_id):
            return ""
        portal = EtaSettings.objects.get(company=self.company).hosts()["portal"]
        return f"{portal}/print/documents/{self.uuid}/share/{self.long_id}"


class EtaReceivedDocument(models.Model):
    """Documents vendors issued to us on the ETA portal; matched against vendor bills."""
    company = models.ForeignKey("core.Company", on_delete=models.PROTECT, related_name="+")
    uuid = models.CharField(max_length=80)
    internal_id = models.CharField(max_length=60, blank=True)
    document_type = models.CharField(max_length=2, blank=True)
    issuer_id = models.CharField(max_length=30, blank=True)
    issuer_name = models.CharField(max_length=200, blank=True)
    date_issued = models.DateTimeField(null=True, blank=True)
    total = models.DecimalField(max_digits=20, decimal_places=5, default=Decimal("0"))
    status = models.CharField(max_length=20, blank=True)
    bill = models.ForeignKey("billing.Invoice", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    fetched_at = models.DateTimeField(auto_now=True)
    # Item #11 -- fetch_received() above only establishes an unaudited candidate link (tax number
    # + reference match). A Controller must review it and sign off before the matched bill's input
    # VAT, withheld at posting time (see billing.services.post_invoice), is actually released --
    # see einvoice.services.signoff_match.
    signed_off_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+")
    signed_off_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("company", "uuid")]
        ordering = ["-date_issued"]
