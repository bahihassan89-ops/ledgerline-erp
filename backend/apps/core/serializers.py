from rest_framework import serializers

from .models import (AuditLog, B2CEreceiptStatus, Branch, Company, CompanyDeactivationDecision,
                     CompanyDeactivationRequest, CompanyModule, CompanySettingsChangeRequest, CompanyType,
                     CostCenter, Currency, ExchangeRate, Notification, Project, PushSubscription, Sector)
from .modules import MODULE_REGISTRY
from .serializers_base import CompanyScopedSerializer


class CurrencySerializer(serializers.ModelSerializer):
    class Meta:
        model = Currency
        fields = ["code", "name", "symbol", "decimals", "active"]


class CompanyLiteSerializer(serializers.ModelSerializer):
    """Minimal, non-financial projection of Company -- just enough to pick one as the
    Partner.linked_company for an intercompany partner record. See CompanyLiteViewSet."""
    class Meta:
        model = Company
        fields = ["id", "code", "name", "name_ar"]


class CompanySerializer(serializers.ModelSerializer):
    parent_name = serializers.CharField(source="parent.name", read_only=True, default=None)
    b2c_ereceipt_checked_by_name = serializers.CharField(source="b2c_ereceipt_checked_by.username",
                                                          read_only=True, default=None)

    class Meta:
        model = Company
        fields = ["id", "name", "name_ar", "legal_name", "code", "tax_number", "registration_number", "tax_office",
                  "base_currency",
                  "country", "address", "fiscal_year_start_month", "lock_date", "bill_price_tolerance_pct",
                  "require_cost_center_on_expenses", "active",
                  "parent", "parent_name", "ownership_pct", "consolidation_method",
                  "b2c_ereceipt_status", "b2c_ereceipt_note", "b2c_ereceipt_checked_by_name",
                  "b2c_ereceipt_checked_at"]
        read_only_fields = ["code", "base_currency", "active",
                            "b2c_ereceipt_status", "b2c_ereceipt_note", "b2c_ereceipt_checked_at"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        parent = attrs.get("parent", getattr(self.instance, "parent", None))
        pct = attrs.get("ownership_pct", getattr(self.instance, "ownership_pct", None))
        if parent and pct is None:
            raise serializers.ValidationError(
                {"ownership_pct": "Required when a parent company is set, so NCI can be calculated."})
        if parent and self.instance and parent.pk == self.instance.pk:
            raise serializers.ValidationError({"parent": "A company cannot be its own parent."})
        if parent and self.instance:
            node, seen = parent, {self.instance.pk}
            while node is not None:
                if node.pk in seen:
                    raise serializers.ValidationError({"parent": "Circular parent/subsidiary relationship detected."})
                seen.add(node.pk)
                node = node.parent
        return attrs

    # Item #8 (FC's Section 3 and Section 17 item 4 review): moving lock_date backwards used to
    # need a direct ledger.period.lock check right here. That's now redundant -- EVERY field on
    # this serializer, in EITHER direction, is routed through the mandatory second-approval flow
    # in apps.core.services.request_company_settings_change (see CompanyViewSetCurrent.current),
    # which is strictly stricter than this single-field special case ever was.


class ExchangeRateSerializer(CompanyScopedSerializer):
    run_model_clean = True

    class Meta:
        model = ExchangeRate
        fields = ["id", "currency", "date", "rate"]


class CostCenterSerializer(CompanyScopedSerializer):
    class Meta:
        model = CostCenter
        fields = ["id", "code", "name", "parent", "active"]


class ProjectSerializer(CompanyScopedSerializer):
    class Meta:
        model = Project
        fields = ["id", "code", "name", "active"]


class SectorSerializer(CompanyScopedSerializer):
    class Meta:
        model = Sector
        fields = ["id", "code", "name", "active"]


class BranchSerializer(CompanyScopedSerializer):
    class Meta:
        model = Branch
        fields = ["id", "code", "name", "address", "is_main", "active"]


class CompanyDraftCreateSerializer(serializers.Serializer):
    """Input for starting a new company draft -- not a ModelSerializer: a handful of these
    fields (currency, vat, year) are only used once, by setup_company.setup(), not stored."""
    name = serializers.CharField(max_length=200)
    name_ar = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    code = serializers.SlugField(max_length=20)
    company_type = serializers.ChoiceField(choices=CompanyType.choices)
    country = serializers.CharField(max_length=2, required=False, allow_blank=True, default="")
    currency = serializers.CharField(max_length=3, required=False, allow_null=True, default=None)
    vat = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True, default=None)
    fy_start_month = serializers.IntegerField(required=False, min_value=1, max_value=12, default=1)
    year = serializers.IntegerField(required=False, allow_null=True, default=None)


class CompanyProvisioningSerializer(serializers.ModelSerializer):
    class Meta:
        model = Company
        fields = ["id", "name", "name_ar", "legal_name", "code", "country", "base_currency", "company_type",
                  "state", "active", "fiscal_year_start_month", "submitted_by", "submitted_at", "approved_by",
                  "approved_at", "rejected_reason", "created_at",
                  "b2c_ereceipt_status", "b2c_ereceipt_note", "b2c_ereceipt_checked_at"]
        read_only_fields = ["id", "code", "base_currency", "state", "active", "submitted_by", "submitted_at",
                            "approved_by", "approved_at", "rejected_reason", "created_at",
                            "b2c_ereceipt_status", "b2c_ereceipt_note", "b2c_ereceipt_checked_at"]


class B2CEreceiptStatusSerializer(serializers.Serializer):
    """Input for recording a company's B2C e-receipt applicability determination -- see
    apps.core.services.set_b2c_ereceipt_status. Not a ModelSerializer: checked_by/checked_at are
    always stamped from the request, never client-supplied."""
    status = serializers.ChoiceField(choices=B2CEreceiptStatus.choices)
    note = serializers.CharField(required=False, allow_blank=True, default="")


class CompanyModuleSerializer(serializers.ModelSerializer):
    description = serializers.SerializerMethodField()

    class Meta:
        model = CompanyModule
        fields = ["id", "module_code", "enabled", "description"]
        read_only_fields = ["id"]

    def get_description(self, obj):
        return MODULE_REGISTRY.get(obj.module_code, "")


class CompanySettingsChangeRequestSerializer(serializers.ModelSerializer):
    """Read-only projection of a company-settings maker-checker request (item #8). Creation and
    application both go through apps.core.services (request_company_settings_change /
    apply_company_settings_change via CompanyViewSetCurrent.current / apply_settings_change),
    never a bare .save() here."""
    class Meta:
        model = CompanySettingsChangeRequest
        fields = ["id", "changes", "diff_summary", "reason", "state", "created_at", "created_by"]
        read_only_fields = fields


class RejectCompanySerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255)


class CompanyDeactivationDecisionSerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanyDeactivationDecision
        fields = ["id", "role", "user", "approved", "comment", "at"]
        read_only_fields = fields


class CompanyDeactivationRequestSerializer(serializers.ModelSerializer):
    """Read-only projection. Creation/decisions both go through apps.core.services
    (request_deactivation / decide_deactivation via CompanyDeactivationViewSet), never a bare
    .save() here -- same convention as CompanySettingsChangeRequestSerializer above."""
    decisions = CompanyDeactivationDecisionSerializer(many=True, read_only=True)
    company_name = serializers.CharField(source="company.name", read_only=True)

    class Meta:
        model = CompanyDeactivationRequest
        fields = ["id", "company", "company_name", "reason", "state", "decided_at", "created_at", "created_by",
                 "decisions"]
        read_only_fields = fields


class RequestDeactivationSerializer(serializers.Serializer):
    reason = serializers.CharField()


class DecideDeactivationSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=CompanyDeactivationRequest.REQUIRED_ROLES)
    approve = serializers.BooleanField()
    comment = serializers.CharField(required=False, allow_blank=True, default="")


class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = ["id", "at", "user", "actor_label", "action", "object_type", "object_id", "object_repr",
                  "changes", "ip", "request_id", "hash"]


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "company", "category", "title", "body", "url", "read_at", "created_at"]
        read_only_fields = fields


class PushSubscriptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = PushSubscription
        fields = ["id", "endpoint", "p256dh", "auth"]
