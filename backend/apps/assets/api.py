import calendar

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.billing.models import InvoiceLine
from apps.core.api import CompanyViewSet
from apps.core.exceptions import BusinessError
from apps.core.serializers_base import CompanyScopedSerializer
from apps.inventory.models import Product
from apps.ledger.models import Account, Tax
from apps.ledger.views import parse_date
from apps.partners.models import Partner

from . import services
from .models import Asset, AssetCategory, AssetUnderConstruction, DepreciationLine, Lease, LeaseCategory, \
    LeaseScheduleLine


class AssetCategorySerializer(CompanyScopedSerializer):
    class Meta:
        model = AssetCategory
        fields = ["id", "name", "name_ar", "asset_account", "accumulated_account", "expense_account", "method",
                  "useful_life_months", "declining_rate", "tax_method", "tax_rate_pct"]


class DepreciationLineSerializer(serializers.ModelSerializer):
    entry_number = serializers.CharField(source="entry.number", read_only=True, default=None)

    class Meta:
        model = DepreciationLine
        fields = ["id", "date", "amount", "posted", "entry", "entry_number"]


class AssetSerializer(CompanyScopedSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    accumulated = serializers.DecimalField(max_digits=20, decimal_places=4, read_only=True)
    net_book_value = serializers.DecimalField(max_digits=20, decimal_places=4, read_only=True)
    bill_number = serializers.CharField(source="bill_line.invoice.number", read_only=True, default=None)
    sale_invoice_number = serializers.CharField(source="sale_invoice.number", read_only=True, default=None)
    sale_invoice_state = serializers.CharField(source="sale_invoice.state", read_only=True, default=None)

    class Meta:
        model = Asset
        fields = ["id", "code", "name", "name_ar", "category", "category_name", "serial_number", "location",
                  "custodian", "cost_center", "acquisition_date", "in_service_date", "depreciation_start", "cost",
                  "salvage_value", "opening_accumulated", "useful_life_months", "method", "declining_rate", "state",
                  "accumulated", "net_book_value", "bill_line", "bill_number", "sale_invoice", "sale_invoice_number",
                  "sale_invoice_state", "disposal_date", "disposal_proceeds", "disposal_entry",
                  "vat_suspended_amount", "vat_suspension_date", "vat_suspension_expiry", "notes"]
        read_only_fields = ["state", "bill_line", "sale_invoice", "disposal_date", "disposal_proceeds",
                           "disposal_entry"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance and self.instance.state != "draft":
            locked = {"cost", "salvage_value", "opening_accumulated", "useful_life_months", "method", "category",
                      "in_service_date", "depreciation_start", "declining_rate"}
            if locked & set(attrs):
                raise serializers.ValidationError("Depreciation parameters of a confirmed asset cannot change.")
        cat = attrs.get("category")
        if cat and not self.instance:
            attrs.setdefault("useful_life_months", cat.useful_life_months)
            attrs.setdefault("method", cat.method)
            attrs.setdefault("declining_rate", cat.declining_rate)
        # Item #18 -- Law 149/2026: VAT suspension on qualifying machinery runs one year from the
        # suspension date, extendable but never beyond three years total.
        amount = attrs.get("vat_suspended_amount", getattr(self.instance, "vat_suspended_amount", None))
        susp_date = attrs.get("vat_suspension_date", getattr(self.instance, "vat_suspension_date", None))
        expiry = attrs.get("vat_suspension_expiry", getattr(self.instance, "vat_suspension_expiry", None))
        if amount:
            if not susp_date:
                raise serializers.ValidationError(
                    {"vat_suspension_date": "Required when a VAT-suspended amount is recorded."})
            y = susp_date.year + 3
            max_expiry = susp_date.replace(year=y, day=min(susp_date.day, calendar.monthrange(y, susp_date.month)[1]))
            if expiry and expiry > max_expiry:
                raise serializers.ValidationError(
                    {"vat_suspension_expiry": "A VAT suspension cannot be extended beyond three years."})
        return attrs


class AssetUnderConstructionSerializer(CompanyScopedSerializer):
    accumulated_cost = serializers.SerializerMethodField()
    wip_account_label = serializers.SerializerMethodField()
    target_category_name = serializers.CharField(source="target_category.name", read_only=True)
    capitalized_asset_code = serializers.CharField(source="capitalized_asset.code", read_only=True, default=None)

    class Meta:
        model = AssetUnderConstruction
        fields = ["id", "code", "name", "name_ar", "wip_account", "wip_account_label", "target_category",
                  "target_category_name", "cost_center", "start_date", "state", "accumulated_cost",
                  "capitalized_date", "capitalized_asset", "capitalized_asset_code", "notes"]
        read_only_fields = ["state", "capitalized_date", "capitalized_asset"]

    def get_wip_account_label(self, obj):
        return f"{obj.wip_account.code} {obj.wip_account.name}"

    def get_accumulated_cost(self, obj):
        return str(services.auc_accumulated_cost(obj))

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance and self.instance.state != "in_progress":
            locked = {"wip_account", "target_category", "start_date"}
            if locked & set(attrs):
                raise serializers.ValidationError("A capitalized construction project cannot change.")
        return attrs


class AssetCategoryViewSet(CompanyViewSet):
    module_code = "assets"
    queryset = AssetCategory.objects.all()
    serializer_class = AssetCategorySerializer
    perms = {"list": "assets.asset.view", "*": "assets.asset.manage"}
    pagination_class = None


class AssetViewSet(CompanyViewSet):
    module_code = "assets"
    queryset = Asset.objects.select_related("category", "bill_line__invoice", "sale_invoice")
    serializer_class = AssetSerializer
    perms = {"list": "assets.asset.view", "schedule": "assets.asset.view", "register": "assets.asset.view",
             "tax_depreciation": "assets.asset.view", "unregistered": "assets.asset.view",
             "create": "assets.asset.manage", "update": "assets.asset.manage", "destroy": "assets.asset.manage",
             "confirm": "assets.asset.manage", "from_bill_line": "assets.asset.manage",
             "run_depreciation": "assets.depreciation.run", "dispose": "assets.asset.dispose",
             "disposal_invoice": "assets.asset.dispose"}
    filterset_fields = ["state", "category"]
    search_fields = ["code", "name", "serial_number", "custodian"]

    def perform_destroy(self, instance):
        if instance.state != "draft":
            raise BusinessError("Only draft assets can be deleted.", "not_draft")
        instance.delete()

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        return Response(self.get_serializer(services.confirm(self.get_object(), request.user)).data)

    @action(detail=True)
    def schedule(self, request, pk=None):
        return Response(DepreciationLineSerializer(self.get_object().lines.select_related("entry"), many=True).data)

    @action(detail=True, methods=["post"])
    def dispose(self, request, pk=None):
        asset = self.get_object()
        acc = None
        if request.data.get("proceeds_account"):
            acc = get_object_or_404(Account, pk=request.data["proceeds_account"], company=self.company)
        proceeds = request.data.get("proceeds")
        # A disposal invoice already fixes the proceeds amount -- the asset register doesn't need
        # it retyped (and dispose() cross-checks it against the invoice line regardless).
        if (proceeds is None or proceeds == "") and asset.sale_invoice_id:
            proceeds = asset.sale_invoice.lines.get().subtotal
        a = services.dispose(asset, parse_date(request.data.get("date"), timezone.localdate()),
                             proceeds or 0, acc, request.user, request.data.get("reason", ""))
        return Response(self.get_serializer(a).data)

    @action(detail=True, methods=["post"], url_path="disposal-invoice")
    def disposal_invoice(self, request, pk=None):
        """Item #15 -- draft a customer invoice (output VAT, ETA) to sell this asset. Post it
        through the normal Customer Invoices screen, then call dispose() with the proceeds left
        blank -- it will be read off the posted invoice."""
        partner = get_object_or_404(Partner, pk=request.data.get("partner"), company=self.company)
        product = get_object_or_404(Product, pk=request.data.get("product"), company=self.company)
        tax = get_object_or_404(Tax, pk=request.data.get("tax"), company=self.company)
        inv = services.create_disposal_invoice(
            self.get_object(), parse_date(request.data.get("date"), timezone.localdate()), partner, product, tax,
            request.data.get("proceeds") or 0, request.user)
        return Response({"invoice": inv.pk, "invoice_number": inv.number or f"Draft #{inv.pk}"}, status=201)

    @action(detail=False, methods=["post"], url_path="run-depreciation")
    def run_depreciation(self, request):
        entries = services.run_depreciation(self.company, parse_date(request.data.get("up_to"), timezone.localdate()),
                                            request.user)
        return Response({"entries": [e.number for e in entries]})

    @action(detail=False, methods=["post"], url_path="from-bill-line")
    def from_bill_line(self, request):
        line = get_object_or_404(InvoiceLine, pk=request.data.get("line"), invoice__company=self.company)
        cat = None
        if request.data.get("category"):
            cat = get_object_or_404(AssetCategory, pk=request.data["category"], company=self.company)
        return Response(self.get_serializer(services.create_from_bill_line(line, request.user, cat)).data, status=201)

    @action(detail=False)
    def unregistered(self, request):
        return Response([{"line": l.pk, "bill": l.invoice.number, "date": l.invoice.date, "description": l.description,
                          "account": f"{l.account.code} {l.account.name}", "amount": str(l.subtotal),
                          "currency": l.invoice.currency_id} for l in services.unregistered_capex(self.company)])

    @action(detail=False)
    def register(self, request):
        return Response(services.register(self.company, parse_date(request.query_params.get("as_of"),
                                                                   timezone.localdate())))

    @action(detail=False, url_path="tax-depreciation")
    def tax_depreciation(self, request):
        return Response(services.tax_depreciation(self.company, int(request.query_params.get(
            "year", timezone.localdate().year))))


class AssetUnderConstructionViewSet(CompanyViewSet):
    module_code = "assets"
    queryset = AssetUnderConstruction.objects.select_related("target_category", "wip_account", "capitalized_asset")
    serializer_class = AssetUnderConstructionSerializer
    perms = {"list": "assets.asset.view", "cost_lines": "assets.asset.view", "unattached_wip": "assets.asset.view",
             "create": "assets.asset.manage", "update": "assets.asset.manage", "destroy": "assets.asset.manage",
             "attach_cost": "assets.asset.manage", "capitalize": "assets.asset.manage"}
    filterset_fields = ["state"]
    search_fields = ["code", "name"]
    pagination_class = None

    def perform_destroy(self, instance):
        if instance.state != "in_progress" or instance.cost_lines.exists():
            raise BusinessError("Only an empty, not-yet-capitalized construction project can be deleted.", "not_empty")
        instance.delete()

    @action(detail=True, methods=["post"], url_path="attach-cost")
    def attach_cost(self, request, pk=None):
        line = get_object_or_404(InvoiceLine, pk=request.data.get("line"), invoice__company=self.company)
        auc = services.attach_bill_line_to_auc(self.get_object(), line, request.user)
        return Response(self.get_serializer(auc).data)

    @action(detail=True, methods=["post"])
    def capitalize(self, request, pk=None):
        asset = services.capitalize_auc(self.get_object(), parse_date(request.data.get("date"), timezone.localdate()),
                                        request.user, request.data.get("code") or None)
        return Response(AssetSerializer(asset).data, status=201)

    @action(detail=True, url_path="cost-lines")
    def cost_lines(self, request, pk=None):
        auc = self.get_object()
        return Response([{"line": l.pk, "bill": l.invoice.number, "date": l.invoice.date,
                          "description": l.description, "amount": str(l.subtotal),
                          "currency": l.invoice.currency_id} for l in auc.cost_lines.select_related("invoice")])

    @action(detail=False, url_path="unattached-wip")
    def unattached_wip(self, request):
        return Response([{"line": l.pk, "bill": l.invoice.number, "date": l.invoice.date,
                          "description": l.description, "account": f"{l.account.code} {l.account.name}",
                          "account_id": l.account_id, "amount": str(l.subtotal), "currency": l.invoice.currency_id}
                         for l in services.unattached_wip_costs(self.company)])


class LeaseCategorySerializer(CompanyScopedSerializer):
    class Meta:
        model = LeaseCategory
        fields = ["id", "name", "name_ar", "rou_asset_account", "accumulated_amortization_account",
                  "lease_liability_account", "interest_expense_account", "amortization_expense_account"]


class LeaseScheduleLineSerializer(serializers.ModelSerializer):
    liability_entry_number = serializers.CharField(source="liability_entry.number", read_only=True, default=None)
    rou_entry_number = serializers.CharField(source="rou_entry.number", read_only=True, default=None)

    class Meta:
        model = LeaseScheduleLine
        fields = ["id", "date", "payment_amount", "interest_amount", "principal_amount", "liability_balance_after",
                  "rou_amortization_amount", "posted_liability", "liability_entry", "liability_entry_number",
                  "posted_rou", "rou_entry", "rou_entry_number"]


class LeaseSerializer(CompanyScopedSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    lessor_name = serializers.CharField(source="lessor.name", read_only=True)
    rou_net_book_value = serializers.DecimalField(max_digits=20, decimal_places=4, read_only=True)
    liability_outstanding = serializers.DecimalField(max_digits=20, decimal_places=4, read_only=True)

    class Meta:
        model = Lease
        fields = ["id", "code", "name", "name_ar", "lessor", "lessor_name", "category", "category_name",
                  "cost_center", "commencement_date", "lease_term_months", "payment_amount",
                  "payment_frequency_months", "discount_rate_annual_pct", "initial_direct_costs", "payment_journal",
                  "rou_asset_cost", "liability_opening", "rou_net_book_value", "liability_outstanding", "state",
                  "termination_date", "termination_penalty", "notes"]
        read_only_fields = ["rou_asset_cost", "liability_opening", "state", "termination_date",
                            "termination_penalty"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance and self.instance.state != "draft":
            locked = {"commencement_date", "lease_term_months", "payment_amount", "payment_frequency_months",
                      "discount_rate_annual_pct", "initial_direct_costs", "category", "payment_journal"}
            if locked & set(attrs):
                raise serializers.ValidationError("Terms of a confirmed lease cannot change.")
        term = attrs.get("lease_term_months", getattr(self.instance, "lease_term_months", None))
        if term is not None and term <= 12:
            raise serializers.ValidationError(
                {"lease_term_months": "Leases of 12 months or less are out of scope for right-of-use accounting -- "
                                      "post this as an ordinary rent bill instead."})
        return attrs


class LeaseCategoryViewSet(CompanyViewSet):
    module_code = "assets"
    queryset = LeaseCategory.objects.all()
    serializer_class = LeaseCategorySerializer
    perms = {"list": "assets.lease.view", "*": "assets.lease.manage"}
    pagination_class = None


class LeaseViewSet(CompanyViewSet):
    module_code = "assets"
    queryset = Lease.objects.select_related("category", "lessor", "payment_journal")
    serializer_class = LeaseSerializer
    perms = {"list": "assets.lease.view", "schedule": "assets.lease.view", "register": "assets.lease.view",
             "create": "assets.lease.manage", "update": "assets.lease.manage", "destroy": "assets.lease.manage",
             "confirm": "assets.lease.manage", "run_amortization": "assets.lease.run",
             "terminate": "assets.lease.terminate", "modify": "assets.lease.modify"}
    filterset_fields = ["state", "category"]
    search_fields = ["code", "name"]

    def perform_destroy(self, instance):
        if instance.state != "draft":
            raise BusinessError("Only draft leases can be deleted.", "not_draft")
        instance.delete()

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        return Response(self.get_serializer(services.confirm_lease(self.get_object(), request.user)).data)

    @action(detail=True)
    def schedule(self, request, pk=None):
        lines = self.get_object().schedule_lines.select_related("liability_entry", "rou_entry")
        return Response(LeaseScheduleLineSerializer(lines, many=True).data)

    @action(detail=False, methods=["post"], url_path="run-amortization")
    def run_amortization(self, request):
        result = services.run_lease_amortization(
            self.company, parse_date(request.data.get("up_to"), timezone.localdate()), request.user)
        return Response({"rou_entries": [e.number for e in result["rou_entries"]],
                         "liability_entries": [e.number for e in result["liability_entries"]]})

    @action(detail=True, methods=["post"])
    def terminate(self, request, pk=None):
        acc = None
        if request.data.get("penalty_account"):
            acc = get_object_or_404(Account, pk=request.data["penalty_account"], company=self.company)
        lease = services.terminate_lease(
            self.get_object(), parse_date(request.data.get("date"), timezone.localdate()), request.user,
            request.data.get("penalty") or 0, acc, request.data.get("reason", ""))
        return Response(self.get_serializer(lease).data)

    @action(detail=True, methods=["post"])
    def modify(self, request, pk=None):
        lease = services.modify_lease(
            self.get_object(), parse_date(request.data.get("date"), timezone.localdate()), request.user,
            request.data.get("new_remaining_months"), request.data.get("new_discount_rate_annual_pct") or None,
            request.data.get("new_payment_amount") or None, request.data.get("reason", ""))
        return Response(self.get_serializer(lease).data)

    @action(detail=False)
    def register(self, request):
        return Response(services.lease_register(self.company, parse_date(request.query_params.get("as_of"),
                                                                          timezone.localdate())))
