import hashlib
import json
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, models, transaction
from django.utils import timezone

from .signals import audited

MONEY = dict(max_digits=20, decimal_places=4, default=Decimal("0"))
QTY = dict(max_digits=18, decimal_places=4, default=Decimal("0"))
RATE = dict(max_digits=20, decimal_places=10)


class TimeStamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )

    class Meta:
        abstract = True


class Currency(models.Model):
    code = models.CharField(max_length=3, primary_key=True)  # ISO 4217
    name = models.CharField(max_length=64)
    symbol = models.CharField(max_length=8, blank=True)
    decimals = models.PositiveSmallIntegerField(default=2)
    active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "currencies"
        ordering = ["code"]

    def __str__(self):
        return self.code

    def round(self, value) -> Decimal:
        from .money import round_to
        return round_to(value, self.decimals)


class CompanyType(models.TextChoices):
    MANUFACTURING = "manufacturing", "Manufacturing"
    TRADING = "trading", "Trading"
    SERVICES = "services", "Services"
    AGRICULTURE = "agriculture", "Agriculture"
    OTHER = "other", "Other"


class CompanyState(models.TextChoices):
    DRAFT = "draft", "Draft"
    PENDING_APPROVAL = "pending_approval", "Waiting CEO approval"
    ACTIVE = "active", "Active"
    REJECTED = "rejected", "Rejected"


class ConsolidationMethod(models.TextChoices):
    FULL = "full", "Full consolidation"
    EQUITY = "equity", "Equity method"
    NONE = "none", "Not consolidated"


class B2CEreceiptStatus(models.TextChoices):
    # B2C e-receipts (منظومة الإيصال الإلكتروني) are a separate ETA system from e-invoicing --
    # a named-taxpayer mandate (see Decision 361/2025), not a blanket rule for every company that
    # sells to consumers, and not built in this ERP yet (see ACCOUNTING_DESIGN.md §13.7). Left
    # UNKNOWN by default so the question is never silently skipped: approve_company() refuses to
    # activate a company while it's unanswered (see apps.core.services.approve_company).
    UNKNOWN = "unknown", "Not yet checked"
    NOT_APPLICABLE = "not_applicable", "Tax registration number is not on an ETA e-receipt taxpayer list"
    APPLICABLE = "applicable", "On an ETA e-receipt taxpayer list -- see note for how B2C receipts are issued"


class Company(TimeStamped):
    name = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200, blank=True)
    legal_name = models.CharField(max_length=255, blank=True)
    code = models.SlugField(max_length=20, unique=True)
    tax_number = models.CharField(max_length=50, blank=True, help_text="VAT / TRN / tax registration number")
    registration_number = models.CharField(max_length=50, blank=True, help_text="Commercial registry (السجل التجاري)")
    tax_office = models.CharField(max_length=120, blank=True, help_text="مأمورية الضرائب")
    base_currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+")
    country = models.CharField(max_length=2, blank=True)
    address = models.TextField(blank=True)
    fiscal_year_start_month = models.PositiveSmallIntegerField(default=1)
    # No posting on or before this date by anyone (hard lock).
    lock_date = models.DateField(null=True, blank=True)
    # Price tolerance for 3-way match (percent above PO price allowed on a bill).
    bill_price_tolerance_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0"))
    # FC's 2026-12-23 round-5 addendum, item #9: a blanket switch for "every expense-class account
    # needs a cost center", so a company doesn't have to flip Account.requires_cost_center on one
    # by one. Opt-in (defaults off) -- see ledger.services.post_entry's validation.
    require_cost_center_on_expenses = models.BooleanField(default=False)
    # `active` gates every access path (resolve_company, User.membership) -- a draft or
    # pending-approval company is already unusable the moment it's created, with no change
    # needed to access resolution: only state=ACTIVE ever flips it True (see services.py).
    active = models.BooleanField(default=True)
    company_type = models.CharField(max_length=20, choices=CompanyType.choices, default=CompanyType.OTHER)
    state = models.CharField(max_length=20, choices=CompanyState.choices, default=CompanyState.ACTIVE,
                             help_text="Companies created before this workflow existed default to active.")
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    rejected_reason = models.CharField(max_length=255, blank=True)
    # B2C e-receipt (منظومة الإيصال الإلكتروني) applicability -- a separate, named-taxpayer ETA
    # mandate (see Decision 361/2025) that is not built in this system yet (ACCOUNTING_DESIGN.md
    # §13.7). Defaults to UNKNOWN on every company, including ones created before this field
    # existed, so the question is explicit rather than silently assumed -- approve_company()
    # blocks go-live while it is UNKNOWN (see apps.core.services).
    b2c_ereceipt_status = models.CharField(
        max_length=20, choices=B2CEreceiptStatus.choices, default=B2CEreceiptStatus.UNKNOWN,
        help_text="⚖ Check this company's tax registration number against ETA's published e-receipt "
                   "taxpayer lists before go-live.")
    b2c_ereceipt_note = models.TextField(
        blank=True, help_text="Required when APPLICABLE: how B2C e-receipts are issued (a separate POS/ETA "
                              "integration outside this system, or an accepted manual/paper-receipt gap) "
                              "and who confirmed it.")
    b2c_ereceipt_checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    b2c_ereceipt_checked_at = models.DateTimeField(null=True, blank=True)
    # Group-structure fields for consolidation. `parent` is the immediate holding company;
    # `ownership_pct` is the parent's economic interest in this company (drives the NCI
    # split); `consolidation_method` tells the group-reports engine how to treat this entity
    # when rolling it into a parent's consolidated statements.
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="subsidiaries",
        help_text="Immediate holding company, if this company is a subsidiary in a group.",
    )
    ownership_pct = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="Parent's ownership percentage in this company (0-100). Drives NCI calculation.",
    )
    consolidation_method = models.CharField(
        max_length=10, choices=ConsolidationMethod.choices, default=ConsolidationMethod.FULL,
        help_text="How this company is rolled up into its parent's consolidated statements.",
    )
    # System-generated, one per group (see apps.ledger.consolidation.elimination_company_for).
    # Not a real legal entity: never shown in the company switcher, never gets a Membership, and
    # exists purely so consolidation elimination entries are real, posted, auditable journal
    # entries instead of a number computed on the fly in a report.
    is_elimination_ledger = models.BooleanField(
        default=False, editable=False,
        help_text="System-generated group elimination ledger. Not a real operating company.")

    class Meta:
        verbose_name_plural = "companies"
        ordering = ["name"]
        constraints = [
            # One system-generated elimination ledger per group (see
            # apps.ledger.consolidation.elimination_company_for) -- prevents a concurrent
            # get-or-create race from ever provisioning two for the same root.
            models.UniqueConstraint(fields=["parent"], condition=models.Q(is_elimination_ledger=True),
                                    name="one_elimination_ledger_per_parent"),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.parent_id and self.parent_id == self.pk:
            raise ValidationError("A company cannot be its own parent.")
        if self.ownership_pct is not None and not (Decimal("0") < self.ownership_pct <= Decimal("100")):
            raise ValidationError("ownership_pct must be between 0 and 100.")
        if self.parent_id:
            # Walk the parent chain to reject cycles (A -> B -> A).
            seen = {self.pk}
            node = self.parent
            while node is not None:
                if node.pk in seen:
                    raise ValidationError("Circular parent/subsidiary relationship detected.")
                seen.add(node.pk)
                node = node.parent


class CompanyScoped(TimeStamped):
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="+")

    class Meta:
        abstract = True


class CompanyModule(CompanyScoped):
    """Which optional modules (manufacturing, assets, einvoice, ...) are enabled for a company.
    Checked by ErpPermission when a ViewSet declares `module_code` -- lets a trading company
    provisioned without Manufacturing simply not see those endpoints."""
    module_code = models.CharField(max_length=40)
    enabled = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "module_code")]

    def __str__(self):
        return f"{self.company} / {self.module_code}"


class ExchangeRate(CompanyScoped):
    """Rate expressed as: 1 unit of `currency` = `rate` units of company base currency."""
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+")
    date = models.DateField()
    rate = models.DecimalField(**RATE)

    class Meta:
        unique_together = [("company", "currency", "date")]
        ordering = ["-date"]

    def clean(self):
        if self.rate is not None and self.rate <= 0:
            raise ValidationError({"rate": "Rate must be positive."})

    @classmethod
    def rate_for(cls, company, currency_code, on_date) -> Decimal:
        if currency_code == company.base_currency_id:
            return Decimal("1")
        row = (cls.objects.filter(company=company, currency_id=currency_code, date__lte=on_date)
               .order_by("-date").first())
        if not row:
            raise ValidationError(f"No exchange rate for {currency_code} on or before {on_date}.")
        return row.rate


class CostCenter(CompanyScoped):
    """Analytic dimension: department / branch / project."""
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children")
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} {self.name}"


class Project(CompanyScoped):
    """Analytic dimension: project / contract, independent of CostCenter (department/branch)."""
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} {self.name}"


class Sector(CompanyScoped):
    """Analytic dimension: industry/business segment, independent of CostCenter (department/branch)
    and Project (contract) -- lets a diversified company tag postings by segment for segment
    reporting (e.g. retail vs. manufacturing), per the FC's original chart-of-accounts comment
    listing "company, sector, branch, project, product, intercompany partner" as the full set of
    analytic dimensions. Exact shape of Project -- same optionality and the same lack of a
    hierarchy (segments don't nest the way cost centers can)."""
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} {self.name}"


class Branch(CompanyScoped):
    """A physical/legal branch of a company. Every posted journal entry belongs to exactly one
    branch (see JournalEntry.branch); branch-level reports (trial balance, income statement,
    balance sheet) filter by it, and the company-wide reports consolidate across all of a
    company's branches. Each company always has exactly one `is_main` branch, created
    automatically by setup_company -- entries created without an explicit branch default to it,
    so existing single-branch companies need no behaviour change."""
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    address = models.TextField(blank=True)
    is_main = models.BooleanField(default=False)
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["company"], condition=models.Q(is_main=True),
                                    name="one_main_branch_per_company"),
        ]

    def __str__(self):
        return f"{self.code} {self.name}"


class Sequence(models.Model):
    """Gapless document numbering. Always call `next_number` inside the transaction that
    creates the document, so a rollback also rolls back the counter."""
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="+")
    key = models.CharField(max_length=40)        # e.g. "journal:SAL", "doc:SO"
    year = models.PositiveIntegerField()
    next_value = models.PositiveIntegerField(default=1)

    class Meta:
        unique_together = [("company", "key", "year")]

    @classmethod
    def next_number(cls, company, key, year, prefix, padding=5) -> str:
        if not transaction.get_connection().in_atomic_block:
            raise RuntimeError("Sequence.next_number must run inside a transaction")
        seq, _ = cls.objects.get_or_create(company=company, key=key, year=year)
        seq = cls.objects.select_for_update().get(pk=seq.pk)
        value = seq.next_value
        seq.next_value = value + 1
        seq.save(update_fields=["next_value"])
        return f"{prefix}/{year}/{value:0{padding}d}"


class AuditLog(models.Model):
    """Append-only, hash-chained audit trail. A DB trigger blocks UPDATE and DELETE."""
    id = models.BigAutoField(primary_key=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)
    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                             related_name="+")
    actor_label = models.CharField(max_length=200, blank=True)  # username or api key name
    action = models.CharField(max_length=60, db_index=True)    # create / update / delete / post / login ...
    object_type = models.CharField(max_length=80, blank=True, db_index=True)
    object_id = models.CharField(max_length=64, blank=True, db_index=True)
    object_repr = models.CharField(max_length=255, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    request_id = models.CharField(max_length=64, blank=True)
    prev_hash = models.CharField(max_length=64, blank=True)
    hash = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["object_type", "object_id"])]

    def payload(self) -> str:
        return json.dumps({
            "at": self.at.isoformat(), "company": self.company_id, "user": self.user_id,
            "actor": self.actor_label, "action": self.action, "type": self.object_type,
            "oid": self.object_id, "repr": self.object_repr, "changes": self.changes, "ip": self.ip,
            "ua": self.user_agent, "request_id": self.request_id,
        }, sort_keys=True, default=str)

    def compute_hash(self) -> str:
        return hashlib.sha256((self.prev_hash + self.payload()).encode()).hexdigest()

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Audit log entries are immutable.")
        with transaction.atomic():
            # Each company has its own independent hash chain (company_id=None actions --
            # system/superadmin events with no tenant -- share one chain keyed on 0). Serialize
            # writers *within that chain only*: a single global lock key here would serialize
            # every audited write across every tenant in the system, which becomes the write
            # throughput ceiling for the whole deployment as the number of companies/users
            # grows. Scoping the lock (and the "last hash" lookup below) to company_id lets
            # unrelated companies write their audit trails fully in parallel while still giving
            # each tenant a tamper-evident, fork-free chain.
            lock_key = self.company_id or 0
            with connection.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", [727001, lock_key])
            last = (AuditLog.objects.filter(company_id=self.company_id)
                   .order_by("-id").values_list("hash", flat=True).first())
            self.prev_hash = last or ""
            self.hash = self.compute_hash()
            super().save(*args, **kwargs)

    @classmethod
    def verify_chain(cls, company_id=..., limit=None):
        """Returns (ok, first_broken_id). Chains are per-company (see save()); pass
        `company_id` to verify one tenant's chain (None = the system/non-tenant chain), or
        omit it to verify every chain in the table independently."""
        if company_id is ...:
            for cid in cls.objects.order_by().values_list("company_id", flat=True).distinct():
                ok, broken = cls.verify_chain(company_id=cid, limit=limit)
                if not ok:
                    return False, broken
            return True, None
        prev = ""
        qs = cls.objects.filter(company_id=company_id).order_by("id")
        if limit:
            qs = qs[:limit]
        for row in qs.iterator():
            if row.prev_hash != prev or row.compute_hash() != row.hash:
                return False, row.id
            prev = row.hash
        return True, None


def _attachment_path(instance, filename):
    import uuid
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "bin"
    return f"attachments/{instance.company_id}/{uuid.uuid4().hex}.{ext}"


class Notification(models.Model):
    """An in-app activity item for one user (approvals, company workflow, system events).
    Delivery beyond the in-app feed (web push) is attempted from notify.send() but never
    blocks creation -- see apps/core/notify.py."""
    class Category(models.TextChoices):
        APPROVAL = "approval", "Approval"
        COMPANY = "company", "Company"
        SYSTEM = "system", "System"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    company = models.ForeignKey(Company, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.SYSTEM)
    title = models.CharField(max_length=200)
    body = models.CharField(max_length=500, blank=True)
    url = models.CharField(max_length=255, blank=True, help_text="Frontend route to open, e.g. /approvals/42")
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "read_at"])]

    def __str__(self):
        return f"{self.user} — {self.title}"


@audited
class CompanySettingsChangeRequest(CompanyScoped):
    """The maker-checker 'document' for editing Company settings (item #8, FC's Section 3 and
    Section 17 item 4 review -- "moving the lock date backwards" is just one field within this
    broader, now-mandatory flow). `changes` stores the raw JSON-safe PATCH payload exactly as
    submitted to CompanyViewSetCurrent.current -- not Python-native validated_data, since Decimal
    and date values aren't directly JSON-serializable -- and is re-validated/applied through
    CompanySerializer(company, data=req.changes, partial=True) at apply time, reusing the
    serializer's own type coercion rather than hand-rolling per-field (de)serialisation. See
    apps.core.services.request_company_settings_change / apply_company_settings_change."""
    changes = models.JSONField(default=dict)
    diff_summary = models.TextField(blank=True)
    reason = models.TextField(blank=True)
    state = models.CharField(max_length=10, default="draft")

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Settings change for {self.company.name}"


@audited
class CompanyDeactivationRequest(TimeStamped):
    """Deactivating a company (Company.active -> False; see apps.core.services.deactivate_company)
    has no reactivation path -- by design, see that function's docstring -- so it needs unanimous,
    independently-checked sign-off from three DISTINCT people, one holding each of the three
    central GlobalRole seats (GLOBAL_DEFAULT_ROLES: "Central Financial Controller", "Central
    Accounting Manager", "CEO"). `created_by` (from TimeStamped) is the requester.

    Deliberately a separate, simpler model from apps.approvals.ApprovalRequest: that engine is
    company-scoped and level-based (ANY ONE holder of a numeric level, in sequence); this is
    platform-scoped and named-role-based (three SPECIFIC named roles, unordered, nothing left to
    re-check afterwards). See apps.core.services.decide_deactivation."""
    REQUIRED_ROLES = ("financial_controller", "accounting_manager", "ceo")
    ROLE_NAMES = {
        "financial_controller": "Central Financial Controller",
        "accounting_manager": "Central Accounting Manager",
        "ceo": "CEO",
    }

    class State(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        CANCELLED = "cancelled", "Cancelled"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="deactivation_requests")
    reason = models.TextField()
    state = models.CharField(max_length=10, choices=State.choices, default=State.PENDING, db_index=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Deactivate {self.company.name}"


class CompanyDeactivationDecision(models.Model):
    """One decision per required role-seat on a CompanyDeactivationRequest. unique_together
    enforces one decision per seat; decide_deactivation() separately enforces that the same user
    can't fill a second seat on the same request, which is what actually makes the three
    approvers distinct people (a user holding two of the three GlobalRoles could otherwise pass
    the unique_together check twice under two different `role` values)."""
    request = models.ForeignKey(CompanyDeactivationRequest, on_delete=models.CASCADE, related_name="decisions")
    role = models.CharField(max_length=20, choices=[(r, r) for r in CompanyDeactivationRequest.REQUIRED_ROLES])
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    approved = models.BooleanField()
    comment = models.TextField(blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["at"]
        unique_together = [("request", "role")]


class CeoDigestLog(models.Model):
    """One row per company per calendar month a CEO digest was sent (item #8: 'report to CEO
    monthly' of Level-5 actions -- period reopens, company-settings changes, year-end closes).
    Not @audited: this is itself a log of having reported, not a business document that needs
    its own change history. See apps.core.management.commands.send_ceo_digest."""
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="ceo_digest_logs")
    period = models.DateField(help_text="First day of the month this digest covers.")
    sent_at = models.DateTimeField(default=timezone.now)

    class Meta:
        unique_together = [("company", "period")]
        ordering = ["-period"]

    def __str__(self):
        return f"{self.company.name} CEO digest for {self.period:%Y-%m}"


class PushSubscription(models.Model):
    """A browser/phone endpoint registered for Web Push (one per installed PWA instance)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_subscriptions")
    endpoint = models.URLField(max_length=500, unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user} push @ {self.endpoint[:40]}..."


class Attachment(models.Model):
    """Supporting documents (supplier invoice scans, contracts, customs declarations, bank advices).
    Files are only served through the authenticated API; attachments of posted documents cannot be deleted."""
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="+")
    object_type = models.CharField(max_length=60, db_index=True)
    object_id = models.BigIntegerField(db_index=True)
    file = models.FileField(upload_to=_attachment_path)
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    description = models.CharField(max_length=255, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]
