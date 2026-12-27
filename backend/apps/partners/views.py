from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.core.api import CompanyViewSet
from apps.core.exceptions import BusinessError
from apps.integrations.events import emit
from apps.ledger.views import parse_date

from .models import Partner, PartnerBankChangeRequest, PaymentTerm, SalesRep
from .serializers import PartnerBankChangeRequestSerializer, PartnerSerializer, PaymentTermSerializer, SalesRepSerializer
from .services import (apply_bank_change, build_statement, request_bank_change, sync_intercompany_mirror,
                       verify_bank_change)


class PaymentTermViewSet(CompanyViewSet):
    queryset = PaymentTerm.objects.all()
    serializer_class = PaymentTermSerializer
    perms = {"list": "partners.partner.view", "*": "partners.partner.manage"}
    pagination_class = None


class SalesRepViewSet(CompanyViewSet):
    queryset = SalesRep.objects.all()
    serializer_class = SalesRepSerializer
    perms = {"list": "partners.partner.view", "*": "partners.partner.manage"}
    pagination_class = None
    filterset_fields = ["active"]


class PartnerViewSet(CompanyViewSet):
    queryset = Partner.objects.select_related("payment_term")
    serializer_class = PartnerSerializer
    perms = {"list": "partners.partner.view", "statement": "partners.partner.view",
             "email_statement": "partners.statement.email", "*": "partners.partner.manage"}
    filterset_fields = ["is_customer", "is_vendor", "active", "on_hold"]
    search_fields = ["code", "name", "email", "tax_number"]
    ordering_fields = ["code", "name"]

    def perform_create(self, serializer):
        p = serializer.save(company=self.company, created_by=self.request.user)
        sync_intercompany_mirror(p)
        emit(self.company, "partner.created", PartnerSerializer(p).data)

    def perform_update(self, serializer):
        p = serializer.save()
        sync_intercompany_mirror(p)
        emit(self.company, "partner.updated", PartnerSerializer(p).data)

    def perform_destroy(self, instance):
        if instance.journal_lines.exists() or instance.invoices.exists():
            raise BusinessError("Partner has transactions; deactivate instead.", "in_use")
        instance.delete()

    @action(detail=True)
    def statement(self, request, pk=None):
        """Running statement of the partner's receivable/payable accounts."""
        p = self.get_object()
        today = timezone.localdate()
        dfrom = parse_date(request.query_params.get("date_from"), today.replace(month=1, day=1))
        dto = parse_date(request.query_params.get("date_to"), today)
        data = build_statement(p, dfrom, dto)
        return Response({"partner": {"id": p.pk, "code": p.code, "name": p.name}, **data})

    @action(detail=True, methods=["post"], url_path="email-statement")
    def email_statement(self, request, pk=None):
        from apps.messaging.services import queue_statement_email
        p = self.get_object()
        today = timezone.localdate()
        dfrom = parse_date(request.data.get("date_from"), today.replace(month=1, day=1))
        dto = parse_date(request.data.get("date_to"), today)
        to = request.data.get("to") or ([p.email] if p.email else [])
        if not to:
            raise ValidationError({"to": "No recipient email address."})
        subject = request.data.get("subject") or f"Statement of account — {p.name}"
        message = request.data.get("message") or ""
        oe = queue_statement_email(p, dfrom, dto, to, request.data.get("cc") or [], subject, message, request.user)
        return Response({"queued": True, "id": oe.pk}, status=202)


class PartnerBankChangeRequestViewSet(CompanyViewSet):
    """Maker-checker workflow for vendor/customer bank-detail changes (item #34). Creating a request
    here never touches Partner.bank_* -- it only takes effect once `decide` (the generic
    apps.approvals endpoint) approves it AND `verify`/`apply` below have both run. See
    apps.partners.services for the full rationale."""
    queryset = PartnerBankChangeRequest.objects.select_related("partner", "verification")
    serializer_class = PartnerBankChangeRequestSerializer
    http_method_names = ["get", "post", "head", "options"]
    perms = {"list": "partners.partner.view", "retrieve": "partners.partner.view",
             "create": "partners.partner.manage", "verify": "partners.bank_change.verify",
             "apply": "partners.partner.manage"}
    filterset_fields = ["partner", "state"]

    def create(self, request, *args, **kwargs):
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        v = s.validated_data
        partner = get_object_or_404(Partner, pk=v["partner"].pk, company=self.company)
        req = request_bank_change(
            partner, request.user, bank_name=v.get("bank_name", ""),
            bank_account_number=v.get("bank_account_number", ""), iban=v.get("iban", ""),
            swift_bic=v.get("swift_bic", ""), bank_country=v.get("bank_country", ""),
            reason_code=v.get("reason_code", ""), reason=v.get("reason", ""))
        return Response(self.get_serializer(req).data, status=201)

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        req = self.get_object()
        verify_bank_change(req, request.user, request.data.get("phone_called", ""),
                           notes=request.data.get("notes", ""))
        return Response(self.get_serializer(req).data)

    @action(detail=True, methods=["post"])
    def apply(self, request, pk=None):
        apply_bank_change(self.get_object(), request.user)
        return Response(self.get_serializer(self.get_object()).data)
