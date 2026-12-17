from decimal import Decimal

from django.db.models import Sum
from rest_framework import serializers

from apps.core.serializers_base import CompanyScopedSerializer, DocumentSerializer

from .models import (Account, AccountingSettings, CitAdjustmentLine, CitWorksheet, ClosedPeriodPostingRequest,
                     FiscalPeriod, FiscalYear, Journal, JournalEntry, JournalLine, PeriodReopenRequest, Tax,
                     TaxRateChangeRequest, YearEndCloseRequest)


class AccountSerializer(CompanyScopedSerializer):
    run_model_clean = True
    parent_code = serializers.CharField(source="parent.code", read_only=True, default=None)
    is_group = serializers.BooleanField(read_only=True)

    class Meta:
        model = Account
        fields = ["id", "code", "name", "name_ar", "parent", "parent_code", "account_class", "account_type", "level",
                  "is_group", "cash_flow_category",
                  "reconcilable", "is_control", "currency", "requires_cost_center", "description", "active",
                  "is_intercompany", "ic_counterparty", "overdraft_limit"]
        read_only_fields = ["level"]

    def validate(self, attrs):
        parent = attrs.get("parent", getattr(self.instance, "parent", None))
        if parent and "account_class" not in attrs and not self.instance:
            attrs["account_class"] = parent.account_class
        return super().validate(attrs)


class JournalSerializer(CompanyScopedSerializer):
    class Meta:
        model = Journal
        fields = ["id", "code", "name", "type", "default_account", "currency", "allow_manual",
                  "is_imprest", "imprest_amount", "custodian", "active"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        t = attrs.get("type", getattr(self.instance, "type", None))
        acc = attrs.get("default_account", getattr(self.instance, "default_account", None))
        if t in ("bank", "cash"):
            if not acc or acc.account_type != t:
                raise serializers.ValidationError({"default_account": f"A {t} journal needs a {t}-type account."})
        is_imprest = attrs.get("is_imprest", getattr(self.instance, "is_imprest", False))
        if is_imprest and t != "cash":
            raise serializers.ValidationError({"is_imprest": "Only cash journals can be an imprest fund."})
        if is_imprest:
            custodian = attrs.get("custodian", getattr(self.instance, "custodian", None))
            if not custodian:
                raise serializers.ValidationError({"custodian": "An imprest fund needs a custodian."})
            company = self.context["company"]
            others = Journal.objects.filter(company=company, is_imprest=True, custodian=custodian)
            if self.instance:
                others = others.exclude(pk=self.instance.pk)
            if others.exists():
                raise serializers.ValidationError(
                    {"custodian": f"{custodian.username} already holds an imprest account ({others.first().code})."})
            # Each custodian's ceiling is enforced against their own account's GL balance (see
            # apps.ledger.services.check_imprest) -- two custodians sharing one cash account would
            # make that meaningless, so every imprest journal needs its own default_account too.
            same_acct = Journal.objects.filter(company=company, is_imprest=True, default_account=acc)
            if self.instance:
                same_acct = same_acct.exclude(pk=self.instance.pk)
            if acc and same_acct.exists():
                raise serializers.ValidationError(
                    {"default_account": f"{same_acct.first().code} already uses this account for its imprest "
                                        "float; each custodian needs their own cash account."})
            amount = attrs.get("imprest_amount", getattr(self.instance, "imprest_amount", Decimal("0")))
            others_total = Journal.objects.filter(company=company, is_imprest=True).exclude(
                pk=self.instance.pk if self.instance else None).aggregate(t=Sum("imprest_amount"))["t"] \
                or Decimal("0")
            ceiling = getattr(company, "accounting", None)
            ceiling = ceiling.imprest_company_ceiling if ceiling else Decimal("50000")
            if others_total + amount > ceiling:
                raise serializers.ValidationError(
                    {"imprest_amount": f"This would bring the company's total imprest float to "
                                       f"{others_total + amount:,.2f}, above its {ceiling:,.2f} ceiling "
                                       "(Settings → Defaults)."})
        return attrs


class FiscalPeriodSerializer(serializers.ModelSerializer):
    class Meta:
        model = FiscalPeriod
        fields = ["id", "fiscal_year", "number", "name", "start_date", "end_date", "state"]
        read_only_fields = fields


class FiscalYearSerializer(serializers.ModelSerializer):
    periods = FiscalPeriodSerializer(many=True, read_only=True)
    closing_entry_number = serializers.CharField(source="closing_entry.number", read_only=True, default=None)

    class Meta:
        model = FiscalYear
        fields = ["id", "name", "start_date", "end_date", "closed", "closing_entry", "closing_entry_number", "periods"]
        read_only_fields = fields


class CitAdjustmentLineSerializer(CompanyScopedSerializer):
    id = serializers.IntegerField(required=False)

    class Meta:
        model = CitAdjustmentLine
        fields = ["id", "description", "amount"]


class CitWorksheetSerializer(DocumentSerializer):
    line_model = CitAdjustmentLine
    line_fk = "worksheet"
    lines = CitAdjustmentLineSerializer(many=True)
    fiscal_year_name = serializers.CharField(source="fiscal_year.name", read_only=True)
    adjustments_total = serializers.ReadOnlyField()
    taxable_income = serializers.ReadOnlyField()
    tax_due = serializers.ReadOnlyField()

    class Meta:
        model = CitWorksheet
        fields = ["id", "fiscal_year", "fiscal_year_name", "accounting_profit", "thin_cap_disallowed_interest",
                  "bad_debt_disallowed", "dividend_exemption", "withholding_credits", "notes", "state", "lines",
                  "adjustments_total", "taxable_income", "tax_due"]
        read_only_fields = ["state"]


class TaxSerializer(CompanyScopedSerializer):
    class Meta:
        model = Tax
        fields = ["id", "code", "name", "name_ar", "scope", "kind", "rate", "price_include", "account", "eta_type",
                  "eta_subtype", "min_base", "active"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        acc = attrs.get("account", getattr(self.instance, "account", None))
        scope = attrs.get("scope", getattr(self.instance, "scope", None))
        if acc and acc.is_group:
            raise serializers.ValidationError({"account": "Choose a postable (non-group) account."})
        kind = attrs.get("kind", getattr(self.instance, "kind", "vat"))
        expected = {("sale", "vat"): "tax_output", ("purchase", "vat"): "tax_input",
                    ("purchase", "withholding"): "wht_payable", ("sale", "withholding"): "wht_receivable",
                    ("sale", "other"): "other_tax_output", ("purchase", "other"): "other_tax_input"}[(scope, kind)]
        if acc and acc.account_type != expected:
            raise serializers.ValidationError({"account": f"A {scope} {kind} tax must post to a '{expected}' account."})
        if kind in ("withholding", "other") and attrs.get("price_include"):
            raise serializers.ValidationError({"price_include": f"{'Withholding' if kind == 'withholding' else 'Other'} "
                                                                 "taxes cannot be price-inclusive."})
        rate = attrs.get("rate")
        if rate is not None and not (0 <= rate <= 100):
            raise serializers.ValidationError({"rate": "Rate must be between 0 and 100."})
        # Item #3 (FC review, Section 17): a *rate* change on an existing tax code must go through
        # maker-checker (see TaxRateChangeRequest / request_tax_rate_change), never a direct PATCH --
        # even for a user who otherwise holds ledger.tax.manage. Creating a brand-new Tax (no
        # self.instance yet) is unaffected.
        if self.instance is not None and rate is not None and rate != self.instance.rate:
            raise serializers.ValidationError(
                {"rate": "A tax rate cannot be changed directly. Submit a rate-change request via "
                         "/api/tax-rate-change-requests/ instead -- it requires CFO approval."})
        return attrs


class TaxRateChangeRequestSerializer(CompanyScopedSerializer):
    """Read/write for the tax-rate maker-checker workflow (item #3). Creation goes through
    request_tax_rate_change() (see TaxRateChangeRequestViewSet.create), not a bare .save(), so
    current_rate is always snapshotted correctly and ensure_approved() always runs."""
    tax_code = serializers.CharField(source="tax.code", read_only=True)

    class Meta:
        model = TaxRateChangeRequest
        fields = ["id", "tax", "tax_code", "current_rate", "proposed_rate", "reason", "state", "created_at",
                  "created_by"]
        read_only_fields = ["id", "current_rate", "state", "created_at", "created_by"]

    def validate_proposed_rate(self, value):
        if not (0 <= value <= 100):
            raise serializers.ValidationError("Rate must be between 0 and 100.")
        return value


class PeriodReopenRequestSerializer(CompanyScopedSerializer):
    """Read/write for the locked-period-reopen maker-checker workflow (item #8). Creation goes
    through request_period_reopen() (see FiscalPeriodViewSet.request_reopen), never a bare
    .save() -- from_state is always snapshotted correctly and ensure_approved() always runs."""
    period_name = serializers.CharField(source="period.name", read_only=True)

    class Meta:
        model = PeriodReopenRequest
        fields = ["id", "period", "period_name", "from_state", "reason", "state", "created_at", "created_by"]
        read_only_fields = ["id", "from_state", "state", "created_at", "created_by"]


class YearEndCloseRequestSerializer(CompanyScopedSerializer):
    """Read/write for the year-end-close maker-checker workflow (item #8). Creation goes through
    request_year_end_close() (see FiscalYearViewSet.close_year), never a bare .save()."""
    fiscal_year_name = serializers.CharField(source="fiscal_year.name", read_only=True)

    class Meta:
        model = YearEndCloseRequest
        fields = ["id", "fiscal_year", "fiscal_year_name", "reason", "state", "created_at", "created_by"]
        read_only_fields = ["id", "state", "created_at", "created_by"]


class ClosedPeriodPostingRequestSerializer(CompanyScopedSerializer):
    """Read/write for the closed-period-posting maker-checker workflow (item #9). Creation goes
    through request_closed_period_posting() (see FiscalPeriodViewSet.request_closed_posting),
    never a bare .save() -- ensure_approved() always runs. Once approved, check_posting_date()
    consumes it (state -> "done") the moment something actually posts into `period`."""
    period_name = serializers.CharField(source="period.name", read_only=True)

    class Meta:
        model = ClosedPeriodPostingRequest
        fields = ["id", "period", "period_name", "reason", "state", "consumed_by", "consumed_at", "created_at",
                  "created_by"]
        read_only_fields = ["id", "state", "consumed_by", "consumed_at", "created_at", "created_by"]


class AccountingSettingsSerializer(CompanyScopedSerializer):
    class Meta:
        model = AccountingSettings
        exclude = ["id", "company"]


class JournalLineSerializer(CompanyScopedSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)
    partner_name = serializers.CharField(source="partner.name", read_only=True, default=None)

    class Meta:
        model = JournalLine
        fields = ["id", "sequence", "account", "account_code", "account_name", "partner", "partner_name",
                  "description", "debit", "credit", "currency", "amount_currency", "cost_center", "project",
                  "sector", "tax", "tax_base", "due_date"]
        read_only_fields = ["sequence", "currency", "amount_currency", "tax_base"]


class JournalEntrySerializer(CompanyScopedSerializer):
    """For manual entries: line debit/credit are entered in the entry currency; base amounts are
    computed by the server."""
    lines = JournalLineSerializer(many=True)
    journal_code = serializers.CharField(source="journal.code", read_only=True)
    posted_by_name = serializers.CharField(source="posted_by.username", read_only=True, default=None)
    created_by_name = serializers.CharField(source="created_by.username", read_only=True, default=None)
    reversal_of_number = serializers.CharField(source="reversal_of.number", read_only=True, default=None)
    reversed_by = serializers.SerializerMethodField()
    # FC's 2026-12-16 transaction-test report, open item #12 -- see JournalEntryViewSet.get_queryset()
    # for the subquery annotations these two read from.
    approved_by_name = serializers.CharField(source="approved_by_username", read_only=True, default=None)
    approved_at = serializers.DateTimeField(source="approved_at_sub", read_only=True, default=None)

    class Meta:
        model = JournalEntry
        fields = ["id", "number", "journal", "journal_code", "branch", "date", "reference", "narration", "state",
                  "currency", "rate", "source_type", "source_id", "total_debit", "total_credit", "posted_by_name",
                  "posted_at", "created_by", "created_by_name", "created_at", "reversal_of", "reversal_of_number",
                  "reversed_by", "approved_by_name", "approved_at", "is_closing", "auto_reverse_date", "lines"]
        read_only_fields = ["number", "state", "source_type", "source_id", "total_debit", "total_credit",
                            "posted_at", "reversal_of", "is_closing"]
        extra_kwargs = {"currency": {"required": False}, "rate": {"required": False}, "branch": {"required": False}}

    def get_reversed_by(self, obj):
        try:
            return {"id": obj.reversed_by.pk, "number": obj.reversed_by.number}
        except JournalEntry.reversed_by.RelatedObjectDoesNotExist:
            return None

    def validate(self, attrs):
        attrs = super().validate(attrs)
        journal = attrs.get("journal", getattr(self.instance, "journal", None))
        if journal and not journal.allow_manual:
            raise serializers.ValidationError({"journal": f"Journal {journal.code} does not accept manual entries."})
        lines = attrs.get("lines")
        if lines is not None:
            if len(lines) < 2:
                raise serializers.ValidationError({"lines": "At least two lines are required."})
            for i, ln in enumerate(lines, 1):
                d, c = ln.get("debit") or 0, ln.get("credit") or 0
                if d < 0 or c < 0:
                    raise serializers.ValidationError({"lines": f"Line {i}: amounts cannot be negative."})
                if d and c:
                    raise serializers.ValidationError({"lines": f"Line {i}: enter either a debit or a credit, not both."})
                if not d and not c:
                    raise serializers.ValidationError({"lines": f"Line {i}: amount is zero."})
            if sum(ln.get("debit") or 0 for ln in lines) != sum(ln.get("credit") or 0 for ln in lines):
                raise serializers.ValidationError({"lines": "Total debits must equal total credits."})
        return attrs
