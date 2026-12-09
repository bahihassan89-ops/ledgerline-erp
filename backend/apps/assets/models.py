from decimal import Decimal

from django.db import models
from django.db.models import Q, Sum

from apps.core.models import MONEY, CompanyScoped, CostCenter
from apps.core.signals import audited


class Method(models.TextChoices):
    STRAIGHT_LINE = "straight_line", "Straight line (القسط الثابت)"
    DECLINING = "declining_balance", "Declining balance (القسط المتناقص)"


class TaxMethod(models.TextChoices):
    STRAIGHT_ON_COST = "straight_on_cost", "Fixed % of cost each year (buildings 5%, intangibles 10%)"
    POOL_DECLINING = "pool_declining", "% of the depreciation basis each year (computers 50%, other assets 25%)"
    NONE = "none", "Not depreciable for tax (land)"


@audited
class AssetCategory(CompanyScoped):
    name = models.CharField(max_length=120)
    name_ar = models.CharField(max_length=120, blank=True)
    asset_account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")
    accumulated_account = models.ForeignKey("ledger.Account", null=True, blank=True, on_delete=models.PROTECT,
                                            related_name="+")
    expense_account = models.ForeignKey("ledger.Account", null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="+")
    method = models.CharField(max_length=20, choices=Method.choices, default=Method.STRAIGHT_LINE)
    useful_life_months = models.PositiveIntegerField(default=60)
    declining_rate = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0"),
                                         help_text="Annual % for declining balance")
    # Egyptian Income Tax Law 91/2005, article 25
    tax_method = models.CharField(max_length=20, choices=TaxMethod.choices, default=TaxMethod.POOL_DECLINING)
    tax_rate_pct = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("25"))

    class Meta:
        unique_together = [("company", "name")]
        verbose_name_plural = "asset categories"
        ordering = ["name"]

    def __str__(self):
        return self.name


class AssetState(models.TextChoices):
    DRAFT = "draft", "Draft"
    RUNNING = "running", "In service"
    FULLY_DEPRECIATED = "fully_depreciated", "Fully depreciated"
    DISPOSED = "disposed", "Disposed"


@audited
class Asset(CompanyScoped):
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200, blank=True)
    category = models.ForeignKey(AssetCategory, on_delete=models.PROTECT, related_name="assets")
    serial_number = models.CharField(max_length=100, blank=True)
    location = models.CharField(max_length=120, blank=True)
    custodian = models.CharField(max_length=120, blank=True, help_text="Employee responsible (العهدة)")
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    acquisition_date = models.DateField()
    in_service_date = models.DateField()
    # First month this system depreciates (go-live assets: the go-live month)
    depreciation_start = models.DateField(null=True, blank=True)
    cost = models.DecimalField(**MONEY)
    salvage_value = models.DecimalField(**MONEY)
    opening_accumulated = models.DecimalField(**MONEY, help_text="Depreciation booked before go-live")
    useful_life_months = models.PositiveIntegerField()
    method = models.CharField(max_length=20, choices=Method.choices)
    declining_rate = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0"))
    state = models.CharField(max_length=20, choices=AssetState.choices, default=AssetState.DRAFT, db_index=True)
    bill_line = models.OneToOneField("billing.InvoiceLine", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="asset")
    # Item #15 -- the posted customer invoice (output VAT, ETA e-invoicing, normal approval chain)
    # that sells this asset to a buyer, if disposal is a sale rather than a scrapping. Drafted by
    # services.create_disposal_invoice and consumed by services.dispose() once posted.
    sale_invoice = models.ForeignKey("billing.Invoice", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+")
    disposal_date = models.DateField(null=True, blank=True)
    disposal_proceeds = models.DecimalField(**MONEY)
    # Item #18 -- Law 149/2026: input VAT on qualifying production machinery/equipment/medical
    # devices can be suspended (not paid/claimed) for one year, extendable to three; if the asset
    # is disposed of within five years of acquisition, the suspended VAT is clawed back. 0 =
    # ordinary VAT treatment (not suspended) -- see services.check_vat_suspension_clawback, called
    # from dispose().
    vat_suspended_amount = models.DecimalField(**MONEY)
    vat_suspension_date = models.DateField(null=True, blank=True)
    vat_suspension_expiry = models.DateField(null=True, blank=True,
                                              help_text="One year from suspension, extendable up to three")
    disposal_entry = models.ForeignKey("ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+")
    notes = models.TextField(blank=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]
        constraints = [
            models.CheckConstraint(condition=Q(cost__gt=0), name="asset_cost_positive"),
            models.CheckConstraint(condition=Q(salvage_value__gte=0) & Q(salvage_value__lt=models.F("cost")),
                                   name="asset_salvage_range"),
        ]

    def __str__(self):
        return f"{self.code} {self.name}"

    @property
    def posted_depreciation(self):
        return self.lines.filter(posted=True).aggregate(s=Sum("amount"))["s"] or Decimal("0")

    @property
    def accumulated(self):
        return self.opening_accumulated + self.posted_depreciation

    @property
    def net_book_value(self):
        return self.cost - self.accumulated


class DepreciationLine(models.Model):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="lines")
    date = models.DateField()  # month end
    amount = models.DecimalField(**MONEY)
    posted = models.BooleanField(default=False)
    entry = models.ForeignKey("ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="+")

    class Meta:
        ordering = ["date"]
        unique_together = [("asset", "date")]


@audited
class LeaseCategory(CompanyScoped):
    """Lessee-side right-of-use accounting. Unlike AssetCategory there's no method/useful-life
    choice here -- ROU amortization is always straight line over the lease term and the liability
    always unwinds on an effective-interest basis (see services.compute_lease_schedule); only the
    GL accounts vary by category."""
    name = models.CharField(max_length=120)
    name_ar = models.CharField(max_length=120, blank=True)
    rou_asset_account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")
    accumulated_amortization_account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT,
                                                          related_name="+")
    lease_liability_account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")
    interest_expense_account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")
    amortization_expense_account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")

    class Meta:
        unique_together = [("company", "name")]
        verbose_name_plural = "lease categories"
        ordering = ["name"]

    def __str__(self):
        return self.name


class LeaseState(models.TextChoices):
    DRAFT = "draft", "Draft"
    RUNNING = "running", "Running"
    FULLY_AMORTIZED = "fully_amortized", "Fully amortized"
    TERMINATED = "terminated", "Terminated"


@audited
class Lease(CompanyScoped):
    """Lessee-side right-of-use asset + lease liability (no accounting standard was cited by the
    FC's own review comment that this traces back to -- grounded here in IFRS 16 / EAS 8 style
    mechanics). Scope for this pass, deliberately narrower than the full standard: lessee-only,
    ordinary annuity in arrears, a single flat discount rate per lease (periodic_rate =
    annual_rate * payment_frequency_months / 12, not compounded). Early termination is handled
    (services.terminate_lease: derecognize ROU asset and liability, plug the gain/loss, optional
    cash penalty). A rate/term/payment change on a lease that keeps running is also handled
    (services.modify_lease: remeasure the liability at the new terms, adjust the ROU asset by the
    same delta, capped at zero with any excess to P&L as a gain) -- but only a plain remeasurement,
    never a change in the *scope* of the underlying right of use (e.g. giving back part of a leased
    floor), which needs a different, proportionate-derecognition treatment this pass doesn't build;
    treat that case as a termination + a new lease instead. A lease of 12 months or less is out of
    scope entirely -- see services.confirm_lease's short_term_lease guard -- and should keep being
    expensed as ordinary rent through a normal vendor bill."""
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200, blank=True)
    lessor = models.ForeignKey("partners.Partner", on_delete=models.PROTECT, related_name="leases")
    category = models.ForeignKey(LeaseCategory, on_delete=models.PROTECT, related_name="leases")
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    commencement_date = models.DateField()
    lease_term_months = models.PositiveIntegerField()
    payment_amount = models.DecimalField(**MONEY)
    payment_frequency_months = models.PositiveIntegerField(default=1)
    discount_rate_annual_pct = models.DecimalField(max_digits=6, decimal_places=2,
                                                    help_text="Incremental borrowing rate, annual %")
    initial_direct_costs = models.DecimalField(**MONEY)
    payment_journal = models.ForeignKey("ledger.Journal", on_delete=models.PROTECT, related_name="+")
    # Computed once at confirm() time by services.compute_lease_schedule, then adjusted by the net
    # delta of every subsequent services.modify_lease remeasurement (never reset to a fresh total --
    # see that function's docstring for why the two stay internally consistent with the cumulative
    # posted-to-date sums in rou_net_book_value/liability_outstanding below).
    rou_asset_cost = models.DecimalField(**MONEY)
    liability_opening = models.DecimalField(**MONEY)
    state = models.CharField(max_length=20, choices=LeaseState.choices, default=LeaseState.DRAFT, db_index=True)
    termination_date = models.DateField(null=True, blank=True)
    termination_penalty = models.DecimalField(**MONEY)
    termination_entry = models.ForeignKey("ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                          related_name="+")
    notes = models.TextField(blank=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]
        constraints = [
            models.CheckConstraint(condition=Q(payment_amount__gt=0), name="lease_payment_positive"),
            models.CheckConstraint(condition=Q(lease_term_months__gt=0), name="lease_term_positive"),
            models.CheckConstraint(condition=Q(discount_rate_annual_pct__gte=0), name="lease_rate_non_negative"),
        ]

    def __str__(self):
        return f"{self.code} {self.name}"

    @property
    def posted_rou_amortization(self):
        return self.schedule_lines.filter(posted_rou=True).aggregate(s=Sum("rou_amortization_amount"))["s"] \
            or Decimal("0")

    @property
    def posted_principal(self):
        return self.schedule_lines.filter(posted_liability=True).aggregate(s=Sum("principal_amount"))["s"] \
            or Decimal("0")

    @property
    def rou_net_book_value(self):
        # A terminated lease is fully derecognized by its one-off termination entry regardless of
        # how much of the schedule was actually posted beforehand (see services.terminate_lease) --
        # the posted-lines sum below would otherwise keep reporting the pre-termination NBV forever.
        if self.state == LeaseState.TERMINATED:
            return Decimal("0")
        return self.rou_asset_cost - self.posted_rou_amortization

    @property
    def liability_outstanding(self):
        if self.state == LeaseState.TERMINATED:
            return Decimal("0")
        return self.liability_opening - self.posted_principal


class LeaseScheduleLine(models.Model):
    """One row per payment period, holding both legs computed together as a unit (see
    services.compute_lease_schedule) but posted via two separate journal entries (see
    services.run_lease_amortization) -- a row half-posted on one leg is never regenerated or
    deleted by a schedule recompute, same invariant as DepreciationLine for posted lines."""
    lease = models.ForeignKey(Lease, on_delete=models.CASCADE, related_name="schedule_lines")
    date = models.DateField()  # period end
    payment_amount = models.DecimalField(**MONEY)
    interest_amount = models.DecimalField(**MONEY)
    principal_amount = models.DecimalField(**MONEY)
    liability_balance_after = models.DecimalField(**MONEY)
    rou_amortization_amount = models.DecimalField(**MONEY)
    posted_liability = models.BooleanField(default=False)
    liability_entry = models.ForeignKey("ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="+")
    posted_rou = models.BooleanField(default=False)
    rou_entry = models.ForeignKey("ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+")

    class Meta:
        ordering = ["date"]
        unique_together = [("lease", "date")]


class AucState(models.TextChoices):
    IN_PROGRESS = "in_progress", "In progress"
    CAPITALIZED = "capitalized", "Capitalized"


@audited
class AssetUnderConstruction(CompanyScoped):
    """Capital work in progress / pre-operating costs (مشروعات تحت التنفيذ) -- item #22. Costs
    accumulate in `wip_account` (account_type capital_wip) as ordinary vendor bills are posted to
    it; no depreciation runs during this phase. services.capitalize_auc() reclasses the
    accumulated total into a regular Asset in `target_category` once the in-service date is
    known, and depreciation starts only from there -- never for the construction period."""
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200, blank=True)
    wip_account = models.ForeignKey("ledger.Account", on_delete=models.PROTECT, related_name="+")
    target_category = models.ForeignKey(AssetCategory, on_delete=models.PROTECT, related_name="+")
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    start_date = models.DateField()
    state = models.CharField(max_length=20, choices=AucState.choices, default=AucState.IN_PROGRESS, db_index=True)
    capitalized_date = models.DateField(null=True, blank=True)
    capitalized_asset = models.OneToOneField(Asset, null=True, blank=True, on_delete=models.PROTECT,
                                             related_name="from_auc")
    notes = models.TextField(blank=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} {self.name}"
