from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api import CompanyReadOnlyViewSet, CompanyViewSet
from apps.core.serializers_base import CompanyScopedSerializer
from apps.iam.access import ErpPermission, resolve_company

from . import services
from .models import ETA_SECRET_FIELDS, EtaDocument, EtaReceivedDocument, EtaSettings, EtaSettingsChangeRequest


class EtaSettingsSerializer(serializers.ModelSerializer):
    client_secret = serializers.CharField(write_only=True, required=False, allow_blank=True)
    signer_token = serializers.CharField(write_only=True, required=False, allow_blank=True)
    has_secret = serializers.SerializerMethodField()

    class Meta:
        model = EtaSettings
        exclude = ["id", "company"]

    def get_has_secret(self, obj):
        return bool(obj.client_secret)

    def validate(self, attrs):
        env = attrs.get("environment", getattr(self.instance, "environment", "preprod"))
        mode = attrs.get("signer_mode", getattr(self.instance, "signer_mode", "service"))
        if env == "prod" and mode == "unsigned_preprod":
            raise serializers.ValidationError({"signer_mode": "Production requires a signing agent (USB token)."})
        url = attrs.get("signer_url")
        if url and not url.startswith("https://") and not url.startswith("http://127.0.0.1") \
                and not url.startswith("http://localhost"):
            raise serializers.ValidationError({"signer_url": "Use HTTPS (or a local agent on localhost)."})
        for f in ("client_secret", "signer_token"):  # empty = keep the stored secret
            if f in attrs and not attrs[f]:
                attrs.pop(f)
        return attrs


class EtaSettingsView(APIView):
    permission_classes = [ErpPermission]
    perms = {"get": "einvoice.document.view", "patch": "einvoice.settings.manage"}

    def get(self, request):
        st, _ = EtaSettings.objects.get_or_create(company=resolve_company(request))
        return Response(EtaSettingsSerializer(st).data)

    def patch(self, request):
        """Item #3 (FC review, Section 17 item 5): only the rotatable secret fields may still be
        PATCHed directly here -- every other EtaSettings field now requires a CFO-approved change
        request via EtaSettingsChangeRequestViewSet (services.request_eta_settings_change)."""
        st, _ = EtaSettings.objects.get_or_create(company=resolve_company(request))
        unknown = set(request.data) - ETA_SECRET_FIELDS
        if unknown:
            raise serializers.ValidationError(
                {"detail": f"{', '.join(sorted(unknown))} can no longer be changed directly -- submit a "
                           f"request via /api/eta-settings-change-requests/ instead (requires CFO approval). "
                           f"Only {', '.join(sorted(ETA_SECRET_FIELDS))} may be PATCHed here."})
        s = EtaSettingsSerializer(st, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)


class EtaSettingsChangeRequestSerializer(CompanyScopedSerializer):
    """Read/write for the ETA-settings maker-checker workflow (item #3). Creation goes through
    request_eta_settings_change() (see EtaSettingsChangeRequestViewSet.create), not a bare .save(),
    so `previous` is always snapshotted correctly and ensure_approved() always runs."""
    class Meta:
        model = EtaSettingsChangeRequest
        fields = ["id", "payload", "previous", "reason", "state", "created_at", "created_by"]
        read_only_fields = ["id", "previous", "state", "created_at", "created_by"]

    def validate_payload(self, value):
        if not value:
            raise serializers.ValidationError("No settings were changed.")
        bad = set(value) & ETA_SECRET_FIELDS
        if bad:
            raise serializers.ValidationError(
                f"{', '.join(sorted(bad))} cannot go through a settings change request -- update it directly.")
        return value


class EtaSettingsChangeRequestViewSet(CompanyViewSet):
    """Maker-checker workflow for EtaSettings' non-secret fields (item #3). Creating a request here
    never touches EtaSettings -- it only takes effect once `decide` (the generic apps.approvals
    endpoint) approves it AND `apply` below has run. See apps.einvoice.services for the rationale."""
    queryset = EtaSettingsChangeRequest.objects.all()
    serializer_class = EtaSettingsChangeRequestSerializer
    http_method_names = ["get", "post", "head", "options"]
    perms = {"list": "einvoice.settings.manage", "retrieve": "einvoice.settings.manage",
             "create": "einvoice.settings.manage", "apply": "einvoice.settings.manage"}
    filterset_fields = ["state"]

    def create(self, request, *args, **kwargs):
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        v = s.validated_data
        req = services.request_eta_settings_change(
            self.company, request.user, v["payload"], reason=v.get("reason", ""))
        return Response(self.get_serializer(req).data, status=201)

    @action(detail=True, methods=["post"])
    def apply(self, request, pk=None):
        services.apply_eta_settings_change(self.get_object(), request.user)
        return Response(self.get_serializer(self.get_object()).data)


class EtaDocumentSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    partner = serializers.CharField(source="invoice.partner.name", read_only=True)
    date = serializers.DateField(source="invoice.date", read_only=True)
    total = serializers.DecimalField(source="invoice.amount_total", max_digits=20, decimal_places=4, read_only=True)
    url = serializers.SerializerMethodField()

    class Meta:
        model = EtaDocument
        fields = ["id", "invoice", "invoice_number", "partner", "date", "total", "document_type", "internal_id",
                  "state", "uuid", "long_id", "submission_uuid", "errors", "attempts", "submitted_at", "validated_at",
                  "url"]

    def get_url(self, obj):
        return obj.public_url()


class EtaDocumentViewSet(CompanyReadOnlyViewSet):
    queryset = EtaDocument.objects.select_related("invoice", "invoice__partner")
    serializer_class = EtaDocumentSerializer
    http_method_names = ["get", "post", "head", "options"]
    perms = {"list": "einvoice.document.view", "payload": "einvoice.document.view",
             "received": "einvoice.document.view", "cancel": "einvoice.document.cancel",
             "signoff": "einvoice.vendor_match.signoff", "*": "einvoice.document.submit"}
    filterset_fields = ["state", "document_type"]
    search_fields = ["internal_id", "uuid", "invoice__partner__name"]

    @action(detail=False, methods=["post"], url_path="submit-pending")
    def submit_pending(self, request):
        return Response({"submitted": services.submit_pending(self.company),
                         "refreshed": services.refresh_submitted(self.company)})

    @action(detail=True, methods=["post"])
    def refresh(self, request, pk=None):
        return Response(self.get_serializer(services.refresh(self.get_object())).data)

    @action(detail=True, methods=["post"])
    def resubmit(self, request, pk=None):
        doc = services.resubmit(self.get_object())
        services.submit_pending(self.company, docs=[doc])
        doc.refresh_from_db()
        return Response(self.get_serializer(doc).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        doc = services.request_cancel(self.get_object(), request.data.get("reason", ""), request.user)
        return Response(self.get_serializer(doc).data)

    @action(detail=True)
    def payload(self, request, pk=None):
        doc = self.get_object()
        st = services.eta_settings(self.company)
        body = doc.payload or services.build_document(doc.invoice, st)
        return Response({"document": body, "canonical": services.serialize(body)})

    @action(detail=False, methods=["get", "post"])
    def received(self, request):
        if request.method == "POST":
            services.fetch_received(self.company)
        rows = EtaReceivedDocument.objects.filter(company=self.company).select_related("bill")[:500]
        return Response([{"id": r.pk, "uuid": r.uuid, "internal_id": r.internal_id, "issuer_id": r.issuer_id,
                          "issuer_name": r.issuer_name, "date": r.date_issued, "total": str(r.total),
                          "status": r.status, "bill": r.bill.number if r.bill else None,
                          "bill_id": r.bill_id, "vat_withheld": bool(r.bill and r.bill.vat_input_withheld),
                          "signed_off_at": r.signed_off_at} for r in rows])

    @action(detail=False, methods=["post"])
    def signoff(self, request):
        """Item #11 -- Controller sign-off on a vendor e-invoice match; releases the bill's
        withheld input VAT. Pass {"id": <received-document id>, "bill_id": <optional, to link
        manually when fetch_received()'s auto-match missed it>}."""
        doc = EtaReceivedDocument.objects.get(pk=request.data["id"], company=self.company)
        doc = services.signoff_match(doc, request.user, bill_id=request.data.get("bill_id"))
        return Response({"id": doc.pk, "bill": doc.bill.number if doc.bill else None,
                         "signed_off_at": doc.signed_off_at})
