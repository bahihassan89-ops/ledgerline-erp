from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.core.models import MONEY, QTY, RATE, Branch, Company, CompanyScoped, CostCenter, Currency, Project, Sector
from apps.core.signals import audited


class AccountClass(models.TextChoices):
    ASSET = "asset", "Asset"
    LIABILITY = "liability", "Liability"
    EQUITY = "equity", "Equity"
    INCOME = "income", "Revenue / Income"
    EXPENSE = "expense", "Expense"


DEBIT_NORMAL = {AccountClass.ASSET, AccountClass.EXPENSE}

# account_type -> class it must belong to
ACCOUNT_TYPES = {
    "group": None,  # non-postable parent; any class
    "cash": AccountClass.ASSET,
    "bank": AccountClass.ASSET,
    "receivable": AccountClass.ASSET,
    "current_asset": AccountClass.ASSET,
    "inventory": AccountClass.ASSET,
    "prepayment": AccountClass.ASSET,
    "tax_input": AccountClass.ASSET,
    "other_tax_input": AccountClass.ASSET,     # item #28 -- recoverable table/entertainment/other ETA
                                                # tax paid to a vendor, when the specific tax allows a credit
    "wht_receivable": AccountClass.ASSET,      # taxes withheld by customers (credit against income tax)
    "notes_receivable": AccountClass.ASSET,    # cheques received, not yet cleared (أوراق القبض)
    "wip": AccountClass.ASSET,                 # work in progress (إنتاج تحت التشغيل)
    "fixed_asset": AccountClass.ASSET,
    "accumulated_depreciation": AccountClass.ASSET,  # contra-asset (credit balance)
    "non_current_asset": AccountClass.ASSET,
    "capital_wip": AccountClass.ASSET,         # assets under construction / pre-operating costs, not depreciated
    "biological_asset": AccountClass.ASSET,    # orchards, livestock etc. for agricultural companies
    "deferred_tax_asset": AccountClass.ASSET,  # future tax benefit from a deductible temporary difference

    "payable": AccountClass.LIABILITY,
    "current_liability": AccountClass.LIABILITY,
    "tax_output": AccountClass.LIABILITY,
    "other_tax_output": AccountClass.LIABILITY,  # item #28 -- table/entertainment/other ETA tax
                                                  # (T2/T3/...) charged to a customer, due to the Tax Authority
    "grni": AccountClass.LIABILITY,
    "wht_payable": AccountClass.LIABILITY,     # tax withheld from vendors, due to the Tax Authority
    "notes_payable": AccountClass.LIABILITY,   # cheques issued, not yet cleared (أوراق الدفع)
    "non_current_liability": AccountClass.LIABILITY,
    "deferred_income": AccountClass.LIABILITY,  # revenue/grants received but not yet earned, long-term
    "equity": AccountClass.EQUITY,
    "retained_earnings": AccountClass.EQUITY,
    "revenue": AccountClass.INCOME,
    "other_income": AccountClass.INCOME,
    "cost_of_sales": AccountClass.EXPENSE,
    "expense": AccountClass.EXPENSE,
    "depreciation": AccountClass.EXPENSE,
    "other_expense": AccountClass.EXPENSE,
}
# NOTE: deliberately a plain (value, label) list, not models.TextChoices(name, [...]) -- the
# functional Enum API reads 2-tuples as (member_name, member_value), so TextChoices("AccountType",
# [(k, label) for k in ACCOUNT_TYPES]) silently produced Title-Case *values* (e.g. "Group") instead
# of the lowercase keys ("group") that every query/serializer/frontend actually sends and filters
# on -- account_type=group requests were rejected by django-filter's ChoiceFilter with a 400, which
# is why the parent-account dropdown in Accounts.tsx came back empty. Nothing else treats this as a
# real Enum (only .choices is read, at the two account_type CharFields below), so a plain list is
# both correct and sufficient.
ACCOUNT_TYPE_CHOICES = [(k, k.replace("_", " ").title()) for k in ACCOUNT_TYPES]
PL_CLASSES = {AccountClass.INCOME, AccountClass.EXPENSE}
# FC screen-review item #4 (2026-12-13): apps.core.management.coa's own module docstring already
# documents "Standard 4-level chart of accounts (1=class, 2=group, 3=sub-group, 4=postable ledger
# account)" -- every seeded code already fits this (codes are 1, 2, 4 or 6 digits), but nothing
# enforced it, so a 5th or 6th level could silently be created, undermining max_level-based report
# grouping (apps.ledger.reports) that assumes this depth. See Account.clean() below.
MAX_ACCOUNT_LEVEL = 4


@audited
class Account(CompanyScoped):
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200, blank=True)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="children")
    # Cash-flow statement classification; empty = derived from the account type.
    cash_flow_category = models.CharField(max_length=10, blank=True, choices=[
        ("operating", "Operating"), ("investing", "Investing"), ("financing", "Financing"), ("cash", "Cash"),
        ("none", "Excluded")])
    account_class = models.CharField(max_length=12, choices=AccountClass.choices)
    account_type = models.CharField(max_length=30, choices=ACCOUNT_TYPE_CHOICES)
    level = models.PositiveSmallIntegerField(default=1, editable=False)
    # Reconcilable accounts track open items per partner (AR / AP).
    reconcilable = models.BooleanField(default=False)
    # Control accounts can only be posted by sub-ledgers (invoices, payments, stock), not manual entries.
    is_control = models.BooleanField(default=False)
    currency = models.ForeignKey(Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                 help_text="If set, lines on this account must be in this currency")
    requires_cost_center = models.BooleanField(default=False)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    # Item #16 -- how far below zero (base currency) this bank/cash account may legitimately run,
    # e.g. an agreed bank overdraft facility, before AccountingSettings.overdraft_policy applies.
    # Default 0 = no facility: any negative balance is flagged. Meaningless (and never checked)
    # on anything other than account_type "bank"/"cash" -- see ledger.services.check_overdraft.
    overdraft_limit = models.DecimalField(**MONEY)
    # Intercompany tracking at the GL-account level, mirroring Partner.is_intercompany /
    # linked_company. Lets the consolidation engine find due-to/due-from, investment-in-
    # subsidiary and IC revenue/cost accounts without guessing from the account code.
    is_intercompany = models.BooleanField(
        default=False, help_text="Balances on this account are intercompany and must be eliminated on consolidation.")
    ic_counterparty = models.ForeignKey(
        Company, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The related group company on the other side of this intercompany account.")

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]
        constraints = [models.CheckConstraint(condition=~Q(parent=models.F("id")), name="account_not_own_parent")]

    def __str__(self):
        return f"{self.code} {self.name}"

    @property
    def is_group(self):
        return self.account_type == "group"

    @property
    def debit_normal(self):
        return self.account_class in DEBIT_NORMAL

    def clean(self):
        errors = {}
        required_class = ACCOUNT_TYPES.get(self.account_type, "x")
        if required_class == "x":
            errors["account_type"] = "Unknown account type."
        elif required_class and required_class != self.account_class:
            errors["account_type"] = f"Type '{self.account_type}' belongs to class '{required_class}'."
        if self.parent_id:
            p = self.parent
            if p.company_id != self.company_id:
                errors["parent"] = "Parent belongs to another company."
            elif not p.is_group:
                errors["parent"] = "Parent must be a group (non-postable) account."
            elif p.account_class != self.account_class:
                errors["account_class"] = "Account class must match its parent's class."
            elif not self.code.startswith(p.code) or self.code == p.code:
                errors["code"] = f"Code must start with the parent code '{p.code}' and be longer."
            elif p.level + 1 > MAX_ACCOUNT_LEVEL:
                errors["parent"] = (f"Chart of accounts is limited to {MAX_ACCOUNT_LEVEL} levels "
                                    "(1=class, 2=group, 3=sub-group, 4=postable account).")
            # cycle check
            node, seen = p, set()
            while node is not None:
                if node.pk == self.pk and self.pk:
                    errors["parent"] = "Circular hierarchy."
                    break
                if node.pk in seen:
                    break
                seen.add(node.pk)
                node = node.parent
        if self.pk:
            old = Account.objects.get(pk=self.pk)
            if JournalLine.objects.filter(account_id=self.pk).exists():
                if old.account_class != self.account_class:
                    errors["account_class"] = "Account has postings; its class cannot change."
                # account_type is copied onto JournalLine.account_type at posting time (for
                # index-backed dashboard/report filtering); changing it here would leave every
                # existing line with a stale type, so treat it the same as account_class above.
                if old.account_type != self.account_type:
                    errors["account_type"] = "Account has postings; its type cannot change."
                if self.is_group:
                    errors["account_type"] = "Account has postings and cannot become a group."
            if not self.is_group and self.children.exists():
                errors["account_type"] = "Account has child accounts; it must stay a group."
        if self.account_type in ("receivable", "payable"):
            self.reconcilable = True
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.level = (self.parent.level + 1) if self.parent_id else 1
        super().save(*args, **kwargs)

    def descendant_ids(self):
        ids, frontier = [self.pk], [self.pk]
        while frontier:
            frontier = list(Account.objects.filter(parent_id__in=frontier).values_list("id", flat=True))
            ids.extend(frontier)
        return ids


class JournalType(models.TextChoices):
    SALE = "sale", "Sales"
    PURCHASE = "purchase", "Purchases"
    BANK = "bank", "Bank"
    CASH = "cash", "Cash"
    INVENTORY = "inventory", "Inventory valuation"
    GENERAL = "general", "General / Miscellaneous"


@audited
class Journal(CompanyScoped):
    code = models.CharField(max_length=10)
    name = models.CharField(max_length=120)
    type = models.CharField(max_length=12, choices=JournalType.choices)
    default_account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                        help_text="Bank/cash account for bank & cash journals")
    currency = models.ForeignKey(Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    # If False, users cannot create manual entries in this journal (sub-ledger journals).
    allow_manual = models.BooleanField(default=True)
    # Imprest / petty-cash funds (FC review, Section 17 item 6): a cash journal topped back up to
    # a fixed float, one per custodian, with the float itself and any single payment out of it
    # enforced by apps.ledger.services.check_imprest -- see JournalSerializer.validate for the
    # one-account-per-custodian and company-wide aggregate-ceiling checks, both always enforced
    # (not behind imprest_policy, which only gates day-to-day posting).
    is_imprest = models.BooleanField(default=False, help_text="Petty-cash / imprest fund kept at a fixed float.")
    imprest_amount = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal("0"),
                                         help_text="The fixed float this fund is replenished back up to; also "
                                                    "the ceiling the system enforces on this custodian's account.")
    custodian = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="imprest_journals",
                                  help_text="Employee who holds this float (imprest funds only; one account each).")
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "code")]
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} — {self.name}"


class FiscalYear(CompanyScoped):
    name = models.CharField(max_length=40)
    start_date = models.DateField()
    end_date = models.DateField()
    closed = models.BooleanField(default=False)
    closing_entry = models.ForeignKey("JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+")

    class Meta:
        unique_together = [("company", "name")]
        ordering = ["-start_date"]
        constraints = [models.CheckConstraint(condition=Q(end_date__gt=models.F("start_date")), name="fy_dates")]

    def __str__(self):
        return self.name


class PeriodState(models.TextChoices):
    OPEN = "open", "Open"
    CLOSED = "closed", "Closed (privileged posting only)"
    LOCKED = "locked", "Locked (no posting)"


@audited
class FiscalPeriod(CompanyScoped):
    fiscal_year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="periods")
    number = models.PositiveSmallIntegerField()  # 1..12, 13 = adjustment period
    name = models.CharField(max_length=40)
    start_date = models.DateField()
    end_date = models.DateField()
    state = models.CharField(max_length=8, choices=PeriodState.choices, default=PeriodState.OPEN)

    class Meta:
        unique_together = [("fiscal_year", "number")]
        ordering = ["start_date"]

    def __str__(self):
        return self.name


@audited
class Tax(CompanyScoped):
    class Scope(models.TextChoices):
        SALE = "sale", "Sales"
        PURCHASE = "purchase", "Purchases"

    class Kind(models.TextChoices):
        VAT = "vat", "VAT (added to the price)"
        WITHHOLDING = "withholding", "Withholding tax (deducted from the amount due)"
        # Item #28 -- FC's Section 21 review: "other ETA tax types (table/excise T2, entertainment T3,
        # stamp tax, ...) are not supported, only VAT (T1) and withholding (T4)." A flat percentage of
        # the line subtotal, same mechanics as VAT, posted to the Tax code's own `account`. [Verify]
        # real excise/table-tax rules often STACK on top of VAT (VAT computed on the tax-inclusive
        # price) rather than sitting beside it flat -- confirm the exact taxable base and stacking
        # order for a specific good/service with the tax advisor before relying on this for excise.
        OTHER = "other", "Other ETA tax -- table/entertainment/stamp, etc. (flat %, added to the price)"

    code = models.CharField(max_length=20)
    name = models.CharField(max_length=120)
    name_ar = models.CharField(max_length=120, blank=True)
    scope = models.CharField(max_length=10, choices=Scope.choices)
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.VAT)
    rate = models.DecimalField(max_digits=7, decimal_places=4, help_text="Percent, e.g. 14 for 14%")
    # Egyptian Tax Authority e-invoice codes, e.g. T1/V009 (VAT general), T4/W004 (WHT services)
    eta_type = models.CharField(max_length=4, blank=True)
    eta_subtype = models.CharField(max_length=10, blank=True)
    # Withholding applies only when the document's untaxed amount (base currency) reaches this value.
    min_base = models.DecimalField(max_digits=20, decimal_places=2, default=Decimal("0"))
    price_include = models.BooleanField(default=False)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = [("company", "code")]
        verbose_name_plural = "taxes"

    def __str__(self):
        return f"{self.code} ({self.rate}%)"


class CitWorksheetState(models.TextChoices):
    DRAFT = "draft", "Draft"
    FINAL = "final", "Final"


@audited
class CitWorksheet(CompanyScoped):
    """Item #24 -- FC's review: "Keep it manual in phase 1 with a computation worksheet at
    22.5%: tax adjustments, thin capitalisation (2:1), bad-debt rules (Law 151/2026), withholding
    credits and the dividend exemption." This only computes the corporate income tax due for a
    fiscal year; booking it stays a normal manual journal entry against the existing Corporate
    Income Tax Expense/Payable accounts -- nothing here posts to the ledger."""
    fiscal_year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="cit_worksheets")
    accounting_profit = models.DecimalField(
        **MONEY, help_text="Net profit before tax per the financial statements.")
    thin_cap_disallowed_interest = models.DecimalField(
        **MONEY, help_text="Interest expense added back where debt exceeds 2:1 of equity.")
    bad_debt_disallowed = models.DecimalField(
        **MONEY, help_text="Bad-debt write-offs that fail Law 151/2026's deductibility criteria, added back.")
    dividend_exemption = models.DecimalField(
        **MONEY, help_text="Dividend income exempt from corporate income tax, deducted from the taxable base.")
    withholding_credits = models.DecimalField(
        **MONEY, help_text="Withholding tax already suffered, credited against the tax due.")
    notes = models.TextField(blank=True)
    state = models.CharField(max_length=5, choices=CitWorksheetState.choices, default=CitWorksheetState.DRAFT)

    class Meta:
        unique_together = [("company", "fiscal_year")]
        ordering = ["-fiscal_year__start_date"]

    def __str__(self):
        return f"CIT worksheet {self.fiscal_year}"

    @property
    def adjustments_total(self):
        return sum((line.amount for line in self.lines.all()), Decimal("0"))

    @property
    def taxable_income(self):
        return (self.accounting_profit + self.adjustments_total + self.thin_cap_disallowed_interest
                + self.bad_debt_disallowed - self.dividend_exemption)

    @property
    def tax_due(self):
        base = max(self.taxable_income, Decimal("0"))
        return (base * Decimal("0.225")).quantize(Decimal("0.01")) - self.withholding_credits


class CitAdjustmentLine(models.Model):
    """A free-form book-to-tax adjustment (e.g. non-deductible entertainment, excess tax
    depreciation). The thin-cap/bad-debt/dividend/withholding adjustments the FC named
    specifically get their own dedicated fields on CitWorksheet above; this covers everything
    else."""
    worksheet = models.ForeignKey(CitWorksheet, on_delete=models.CASCADE, related_name="lines")
    sequence = models.PositiveSmallIntegerField(default=0)
    description = models.CharField(max_length=200)
    amount = models.DecimalField(**MONEY, help_text="Positive adds back to taxable income; negative deducts.")

    class Meta:
        ordering = ["sequence", "id"]

    def __str__(self):
        return f"{self.description}: {self.amount}"


@audited
class TaxRateChangeRequest(CompanyScoped):
    """The maker-checker 'document' the generic approval engine (apps.approvals) acts on for a
    proposed change to a Tax code's rate. Per FC's review (Section 17, item 5): Level 4
    (Financial Controller) still owns tax codes day-to-day (ledger.tax.manage), but an actual
    *rate* change on an existing code now requires a separate, CFO-level (Level 5) approval --
    creating a brand-new Tax code is unaffected. See apps.ledger.services.request_tax_rate_change
    / apply_tax_rate_change, and TaxSerializer.validate() which blocks a direct 'rate' edit on an
    existing instance."""
    tax = models.ForeignKey(Tax, on_delete=models.PROTECT, related_name="rate_change_requests")
    current_rate = models.DecimalField(max_digits=7, decimal_places=4)
    proposed_rate = models.DecimalField(max_digits=7, decimal_places=4)
    reason = models.TextField(blank=True)
    state = models.CharField(max_length=10, default="draft")

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Rate change for {self.tax.code}: {self.current_rate}% -> {self.proposed_rate}%"


@audited
class PeriodReopenRequest(CompanyScoped):
    """The maker-checker 'document' for reopening a LOCKED or CLOSED fiscal period (item #8 / FC's
    Section 17 item 4 and Section 3 review; extended to CLOSED periods per FC's 2026-12-16
    transaction-test report, item #1): a Controller (ledger.period.close) may propose reopening a
    locked or closed period with a recorded reason, but it only takes effect once a second,
    CFO/CEO-level approver clears it via the generic apps.approvals flow. See
    apps.ledger.services.request_period_reopen / apply_period_reopen."""
    period = models.ForeignKey(FiscalPeriod, on_delete=models.PROTECT, related_name="reopen_requests")
    from_state = models.CharField(max_length=8, choices=PeriodState.choices)
    reason = models.TextField(blank=True)
    state = models.CharField(max_length=10, default="draft")

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Reopen {self.period.name} (from {self.from_state})"


@audited
class YearEndCloseRequest(CompanyScoped):
    """The maker-checker 'document' for running the year-end close (item #8 / FC's Section 17
    item 4): the CFO (ledger.year.close) may propose closing a fiscal year with a recorded
    reason, but the closing entry is only posted once a second approver (another CFO, or the
    CEO acting via the cross-company override in apps.iam.models.User) clears it. See
    apps.ledger.services.request_year_end_close / apply_year_end_close."""
    fiscal_year = models.ForeignKey(FiscalYear, on_delete=models.PROTECT, related_name="close_requests")
    reason = models.TextField(blank=True)
    state = models.CharField(max_length=10, default="draft")

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Year-end close for {self.fiscal_year.name}"


@audited
class ClosedPeriodPostingRequest(CompanyScoped):
    """The maker-checker 'document' for posting into a CLOSED (not locked) fiscal period (item #9
    / FC's Section 17 item 4 review continued): holding ledger.period.post_closed alone no longer
    lets a single actor post into a closed period -- a reason must be recorded and a second,
    CFO/CEO-level approver must clear this request first. Once approved, it authorises exactly one
    subsequent posting into `period`: apps.ledger.services.check_posting_date() consumes it
    (state -> "done") the moment a document actually posts, so each closed-period posting needs
    its own approved request. See apps.ledger.services.request_closed_period_posting."""
    period = models.ForeignKey(FiscalPeriod, on_delete=models.PROTECT, related_name="closed_posting_requests")
    reason = models.TextField(blank=True)
    state = models.CharField(max_length=10, default="draft")
    consumed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    consumed_at = models.DateTimeField(null=True, blank=True)
    # FC screen-review item #6 (2026-12-13): which JournalEntry this override actually authorised,
    # so reports.post_close_entries() can list real post-close postings instead of only the
    # override requests themselves. Set by services.check_posting_date() at the same moment as
    # consumed_by/consumed_at, above. Nullable/SET_NULL: older rows predate this field, and a
    # deleted-but-unlikely entry must not block deleting the request.
    entry = models.ForeignKey("JournalEntry", null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="closed_period_override")

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Post into closed period {self.period.name}"


class AccountingSettings(models.Model):
    """Default accounts the sub-ledgers post to."""
    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name="accounting")
    receivable_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    payable_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    grni_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    price_variance_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    inventory_adjustment_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    fx_gain_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    fx_loss_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    retained_earnings_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    opening_equity_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    cheques_receivable_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    cheques_payable_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    cheque_bounce_fee_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+",
                                                   help_text="Where bounced-cheque bank fees post (FC review).")
    unrealized_fx_gain_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    unrealized_fx_loss_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    asset_disposal_gain_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    asset_disposal_loss_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    landed_cost_clearing_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    wip_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    labour_absorbed_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    overhead_absorbed_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    production_scrap_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    subcontracting_clearing_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT,
                                                         related_name="+")
    # FC screen-review item #1 (2026-12-13): where inventory.services.transfer() reclasses our own
    # stock's value when it crosses into/out of a consignment-out warehouse (a partner's premises,
    # goods we still own) -- see transfer()'s docstring for why this needs separating from the
    # product's normal inventory account.
    consignment_out_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    # Item #11 -- a vendor bill's input VAT is parked here at posting time (instead of the real
    # input-VAT account) until a Controller signs off on the matching ETA e-invoice; see
    # billing.services.post_invoice and einvoice.services.signoff_match.
    vat_input_unmatched_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    depreciation_journal = models.ForeignKey(Journal, null=True, on_delete=models.PROTECT, related_name="+")
    opening_journal = models.ForeignKey(Journal, null=True, on_delete=models.PROTECT, related_name="+")
    sales_journal = models.ForeignKey(Journal, null=True, on_delete=models.PROTECT, related_name="+")
    purchase_journal = models.ForeignKey(Journal, null=True, on_delete=models.PROTECT, related_name="+")
    inventory_journal = models.ForeignKey(Journal, null=True, on_delete=models.PROTECT, related_name="+")
    general_journal = models.ForeignKey(Journal, null=True, on_delete=models.PROTECT, related_name="+")
    closing_journal = models.ForeignKey(Journal, null=True, on_delete=models.PROTECT, related_name="+")
    # Expected Credit Loss (ECL) provisioning rates applied to AR aging buckets (see
    # apps.billing.services.aging / BUCKETS) to compute a bad-debt provision for the
    # "ECL aged receivables" report. Percentages, e.g. 5.00 = 5%.
    #
    # Defaults below are a standard conservative simplified-approach matrix (IFRS 9 / EAS 47),
    # not a company-specific FC estimate -- the handbook and FC review comments were checked
    # and neither proposes concrete rates (only the aging bucket boundaries themselves: not due,
    # 1-30, 31-60, 61-90, over 90). Each company's FC/controller should still review and override
    # these per their own loss history via Settings; see AccountingSettings in the admin/API.
    ecl_rate_current = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    ecl_rate_1_30 = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("5"))
    ecl_rate_31_60 = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("10"))
    ecl_rate_61_90 = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("25"))
    ecl_rate_over_90 = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("50"))
    # Where apps.billing.services.write_off_invoice posts the debit side when a specific
    # receivable is confirmed uncollectible. The ECL rates above are only an *estimate* shown on
    # the "ECL aged receivables" report -- nothing posts them to the GL today, so a write-off here
    # correctly expenses the full amount rather than drawing down an allowance balance that was
    # never actually booked (see write_off_invoice's docstring).
    bad_debt_expense_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    # Item #36 -- future-dated document control. "allow" preserves prior behaviour (no check at
    # all, so existing companies/tests are unaffected by default); "warn" lets the post go through
    # but records a non-blocking audit-trail entry a Controller/Auditor can review; "block" refuses
    # the post outright via the same BusinessError mechanism as the existing lock_date/period checks.
    future_date_policy = models.CharField(max_length=10, choices=[("allow", "Allow"), ("warn", "Warn"),
                                                                   ("block", "Block")], default="allow")
    # Item #16 -- bank overdraft control, same allow/warn/block shape as future_date_policy above
    # and the same default ("allow" = no check at all, so existing companies/tests are unaffected
    # until a company opts in). "block" can still be overridden by a Financial Controller (level
    # 4+) or above -- same convention as billing.services._three_way_match's price-tolerance
    # check -- so an urgent payment is never truly un-postable. See ledger.services.check_overdraft.
    overdraft_policy = models.CharField(max_length=10, choices=[("allow", "Allow"), ("warn", "Warn"),
                                                                 ("block", "Block")], default="allow")
    # Item #26 -- imprest / petty-cash controls (FC review, Section 17 item 6): a cap on any single
    # cash payment out of an imprest fund, and a cap on any single top-up in (checked against the
    # fund's own Journal.imprest_amount ceiling). Same allow/warn/block shape, same default, and
    # the same Financial Controller (level 4+) override valve as overdraft_policy above -- see
    # apps.ledger.services.check_imprest. imprest_company_ceiling is the FC's proposed company-wide
    # aggregate across every custodian's float, enforced unconditionally at Journal save time (see
    # JournalSerializer.validate) since it is a setup-time constraint, not a day-to-day posting
    # policy; imprest_single_payment_cap is the FC's proposed per-payment cap.
    imprest_policy = models.CharField(max_length=10, choices=[("allow", "Allow"), ("warn", "Warn"),
                                                               ("block", "Block")], default="allow")
    imprest_company_ceiling = models.DecimalField(max_digits=20, decimal_places=4, default=Decimal("50000"))
    imprest_single_payment_cap = models.DecimalField(max_digits=20, decimal_places=4, default=Decimal("100000"))
    # Item #17 -- the accounts the dedicated per-employee payroll import (apps.ledger.imports
    # .payroll_journal) posts to, auto-wired for new/upgraded companies in DEFAULT_ACCOUNTS to the
    # same standard accounts the generic "Payroll summary" journal-import preset already used
    # (520101/520103/210305/210203/210201). employer_social_insurance_pct is the employer's own
    # statutory contribution rate -- a company-specific/legally-set figure, never guessed here;
    # defaults to 0 until Finance enters it, same caution as the ecl_rate_* fields above.
    salaries_expense_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    social_insurance_expense_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT,
                                                          related_name="+")
    social_insurance_payable_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT,
                                                          related_name="+")
    payroll_tax_payable_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    accrued_salaries_account = models.ForeignKey(Account, null=True, on_delete=models.PROTECT, related_name="+")
    employer_social_insurance_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))


class EntryState(models.TextChoices):
    DRAFT = "draft", "Draft"
    TO_APPROVE = "to_approve", "Waiting approval"
    APPROVED = "approved", "Approved"
    POSTED = "posted", "Posted"
    CANCELLED = "cancelled", "Cancelled"


# States in which an entry has no number and can still be edited / deleted.
UNPOSTED_STATES = ("draft", "to_approve", "approved")


class JournalEntry(CompanyScoped):
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name="entries")
    branch = models.ForeignKey(Branch, on_delete=models.PROTECT, related_name="entries",
                               help_text="Defaults to the company's main branch when not specified.")
    number = models.CharField(max_length=40, blank=True, db_index=True)  # assigned at posting
    date = models.DateField(db_index=True)
    period = models.ForeignKey(FiscalPeriod, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reference = models.CharField(max_length=120, blank=True)
    narration = models.TextField(blank=True)
    state = models.CharField(max_length=10, choices=EntryState.choices, default=EntryState.DRAFT, db_index=True)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+")
    rate = models.DecimalField(**RATE, default=Decimal("1"))
    # Origin document (invoice, payment, stock move ...). Manual entries have none.
    source_type = models.CharField(max_length=40, blank=True)
    source_id = models.BigIntegerField(null=True, blank=True)
    total_debit = models.DecimalField(**MONEY)
    total_credit = models.DecimalField(**MONEY)
    posted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+")
    posted_at = models.DateTimeField(null=True, blank=True)
    reversal_of = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="reversed_by")
    is_closing = models.BooleanField(default=False)
    # Accruals: when set, posting also posts the reversal on this date.
    auto_reverse_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name_plural = "journal entries"
        constraints = [
            models.UniqueConstraint(fields=["company", "number"], condition=~Q(number=""), name="entry_number_unique"),
            # CANCELLED is exempt too: cancel_entry() moves TO_APPROVE/APPROVED entries straight to
            # CANCELLED without ever posting them, so they never get a real GL sequence number --
            # they were never posted in the first place. Found while testing withdraw_entry() (FC's
            # 2026-12-16 transaction-test report, open item #8): the existing cancel_entry() (already
            # deployed) hits this exact constraint.
            models.CheckConstraint(condition=Q(state__in=UNPOSTED_STATES) | Q(state=EntryState.CANCELLED)
                                   | ~Q(number=""), name="posted_has_number"),
        ]
        indexes = [models.Index(fields=["source_type", "source_id"])]

    def __str__(self):
        return self.number or f"Draft #{self.pk}"

    @property
    def is_manual(self):
        return not self.source_type


class JournalLine(models.Model):
    entry = models.ForeignKey(JournalEntry, on_delete=models.CASCADE, related_name="lines")
    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="+")
    sequence = models.PositiveIntegerField(default=0)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines")
    partner = models.ForeignKey("partners.Partner", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="journal_lines")
    description = models.CharField(max_length=255, blank=True)
    debit = models.DecimalField(**MONEY)   # base currency
    credit = models.DecimalField(**MONEY)  # base currency
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name="+")
    amount_currency = models.DecimalField(**MONEY)  # signed, transaction currency (+debit / -credit)
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    sector = models.ForeignKey(Sector, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tax = models.ForeignKey(Tax, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    tax_base = models.DecimalField(**MONEY)
    product = models.ForeignKey("inventory.Product", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="+")
    quantity = models.DecimalField(**QTY)
    due_date = models.DateField(null=True, blank=True)
    # Denormalized for fast reporting; kept in sync by the posting service and checked by DB trigger.
    date = models.DateField(null=True, blank=True, db_index=True)
    posted = models.BooleanField(default=False, db_index=True)
    # Copy of account.account_type at the time the line was written. The dashboard and other
    # reports filter heavily by account type (cash/bank/receivable/payable/...); doing that via
    # a join to ledger_account has no supporting index and falls back to a full sequential scan
    # of this table once it gets large (confirmed with EXPLAIN ANALYZE under load testing:
    # ~400ms per aggregate at ~1M lines, scaling linearly with table size). Denormalizing it here,
    # the same way `date`/`posted` already are, lets those queries use an index instead.
    account_type = models.CharField(max_length=30, choices=ACCOUNT_TYPE_CHOICES, blank=True)
    # Copy of entry.branch_id, same rationale and same enforcement mechanism (DB trigger, see
    # migration 0008) as account_type above: branch-level reports filter/group by branch over
    # the whole line table, and doing that via a join to ledger_journalentry has no supporting
    # index at this table's scale.
    branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["entry_id", "sequence", "id"]
        indexes = [models.Index(fields=["company", "account", "date"]),
                   models.Index(fields=["company", "partner", "account"]),
                   models.Index(fields=["company", "account_type", "posted", "date"]),
                   models.Index(fields=["company", "branch", "posted", "date"], name="ledger_jour_branch_idx")]
        constraints = [
            models.CheckConstraint(condition=Q(debit__gte=0) & Q(credit__gte=0), name="line_non_negative"),
            models.CheckConstraint(condition=~(Q(debit__gt=0) & Q(credit__gt=0)), name="line_one_side"),
        ]

    @property
    def balance(self):
        return self.debit - self.credit
