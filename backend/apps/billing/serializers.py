from decimal import Decimal

from rest_framework import serializers

from apps.core.serializers_base import CompanyScopedSerializer, DocumentSerializer
from apps.ledger import services as gl

from . import services
from .models import Allocation, ChequeInstalmentPlan, GuaranteeCheque, Invoice, InvoiceLine, Payment


class InvoiceLineSerializer(CompanyScopedSerializer):
    id = serializers.IntegerField(required=False)
    account_code = serializers.CharField(source="account.code", read_only=True)

    class Meta:
        model = InvoiceLine
        fields = ["id", "product", "description", "account", "account_code", "quantity", "unit_price",
                  "discount_pct", "tax", "withholding_tax", "other_tax", "subtotal", "tax_amount", "wht_amount",
                  "other_tax_amount", "total", "cost_center", "project", "sector", "sales_line", "purchase_line"]
        read_only_fields = ["subtotal", "tax_amount", "wht_amount", "other_tax_amount", "total", "sales_line",
                           "purchase_line"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        acc = attrs.get("account")
        if acc and (acc.is_group or not acc.active):
            raise serializers.ValidationError({"account": "Choose an active postable account."})
        if acc and acc.reconcilable:
            raise serializers.ValidationError({"account": "Invoice lines cannot post to receivable/payable accounts."})
        if attrs.get("tax") and attrs["tax"].kind != "vat":
            raise serializers.ValidationError({"tax": "Choose a VAT code here; withholding goes in its own column."})
        if attrs.get("withholding_tax") and attrs["withholding_tax"].kind != "withholding":
            raise serializers.ValidationError({"withholding_tax": "Choose a withholding tax code."})
        if attrs.get("other_tax") and attrs["other_tax"].kind != "other":
            raise serializers.ValidationError({"other_tax": "Choose an 'other ETA tax' code here (table/"
                                                             "entertainment/stamp, etc.)."})
        return attrs


class AllocationSerializer(serializers.ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    payment_number = serializers.CharField(source="payment.number", read_only=True, default=None)
    credit_note_number = serializers.CharField(source="credit_note.number", read_only=True, default=None)
    fx_entry_number = serializers.CharField(source="fx_entry.number", read_only=True, default=None)

    class Meta:
        model = Allocation
        fields = ["id", "invoice", "invoice_number", "payment", "payment_number", "credit_note",
                  "credit_note_number", "amount", "date", "fx_entry", "fx_entry_number", "created_at"]


class InvoiceSerializer(DocumentSerializer):
    line_model = InvoiceLine
    line_fk = "invoice"
    # sales_line/purchase_line are set by create_refund() when a credit/debit note is first drafted and
    # are read-only to the API (see InvoiceLineSerializer) -- without this, editing a draft return before
    # posting it would silently null them out (DocumentSerializer._write_lines deletes and recreates every
    # line), and _process_return() then rejects the return at post time for looking like it has no
    # originating order line, which also blocks partial returns from validating against qty_delivered/
    # qty_received.
    preserve_line_fields = ("sales_line", "purchase_line")
    lines = InvoiceLineSerializer(many=True)
    partner_name = serializers.CharField(source="partner.name", read_only=True)
    entry_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    origin_number = serializers.CharField(source="origin_invoice.number", read_only=True, default=None)
    allocations = serializers.SerializerMethodField()
    days_overdue = serializers.SerializerMethodField()
    eta = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = ["id", "move_type", "number", "partner", "partner_name", "date", "due_date", "payment_term",
                  "currency", "rate", "reference", "state", "payment_state", "amount_untaxed", "amount_tax",
                  "amount_wht", "amount_total", "amount_total_base", "amount_residual", "journal_entry",
                  "entry_number", "origin_invoice", "origin_number", "sales_order", "purchase_order", "sales_rep",
                  "notes", "reason_code", "return_to_stock", "is_opening", "posted_at", "created_at", "lines",
                  "allocations", "days_overdue", "eta"]
        read_only_fields = ["number", "state", "payment_state", "amount_untaxed", "amount_tax", "amount_wht",
                            "is_opening", "amount_total",
                            "amount_total_base", "amount_residual", "journal_entry", "origin_invoice",
                            "sales_order", "purchase_order", "posted_at"]
        extra_kwargs = {"rate": {"required": False}}

    def get_allocations(self, obj):
        qs = list(obj.allocations.select_related("payment", "credit_note", "fx_entry")) + \
            list(obj.credit_allocations.select_related("invoice", "fx_entry"))
        return AllocationSerializer(qs, many=True).data

    def get_eta(self, obj):
        from apps.einvoice.models import EtaDocument
        try:
            d = obj.eta_document
        except EtaDocument.DoesNotExist:
            return None
        return {"id": d.pk, "state": d.state, "uuid": d.uuid, "long_id": d.long_id, "url": d.public_url(),
                "errors": d.errors, "submitted_at": d.submitted_at, "document_type": d.document_type}

    def get_days_overdue(self, obj):
        from django.utils import timezone
        if obj.state != "posted" or not obj.amount_residual or not obj.due_date:
            return 0
        return max((timezone.localdate() - obj.due_date).days, 0)

    def validate_move_type(self, value):
        allowed = self.context.get("allowed_types")
        if allowed and value not in allowed:
            raise serializers.ValidationError(f"Allowed here: {', '.join(allowed)}")
        if self.instance and value != self.instance.move_type:
            raise serializers.ValidationError("Document type cannot change.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance is None and not attrs.get("lines"):
            raise serializers.ValidationError({"lines": "At least one line is required."})
        return attrs

    def after_lines(self, doc):
        services.recompute(doc)


class PaymentSerializer(CompanyScopedSerializer):
    partner_name = serializers.CharField(source="partner.name", read_only=True)
    journal_code = serializers.CharField(source="journal.code", read_only=True)
    entry_number = serializers.CharField(source="journal_entry.number", read_only=True, default=None)
    allocations = AllocationSerializer(many=True, read_only=True)
    cheque_endorsed_to_name = serializers.CharField(source="cheque_endorsed_to.name", read_only=True, default=None)

    class Meta:
        model = Payment
        fields = ["id", "direction", "number", "partner", "partner_name", "journal", "journal_code", "date",
                  "amount", "currency", "rate", "reference", "memo", "sales_rep", "state", "amount_unallocated",
                  "journal_entry", "entry_number", "posted_at", "allocations", "method", "cheque_number",
                  "cheque_bank", "cheque_due_date", "cheque_state", "cheque_cleared_entry", "cheque_endorsed_to",
                  "cheque_endorsed_to_name", "cheque_endorsed_entry", "instalment_plan"]
        read_only_fields = ["number", "state", "amount_unallocated", "journal_entry", "posted_at", "cheque_state",
                            "cheque_cleared_entry", "cheque_endorsed_to", "cheque_endorsed_entry",
                            "instalment_plan"]
        extra_kwargs = {"rate": {"required": False}}

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance and self.instance.state != "draft":
            raise serializers.ValidationError("Only draft payments can be edited.")
        if attrs.get("amount") is not None and attrs["amount"] <= 0:
            raise serializers.ValidationError({"amount": "Amount must be positive."})
        j = attrs.get("journal")
        if j and j.type not in ("bank", "cash"):
            raise serializers.ValidationError({"journal": "Choose a bank or cash journal."})
        # A foreign-currency draft used to just sit at Payment.rate's model default of 1 until
        # posting -- post_payment() only resolves a real rate at that point, via the `rate != 1`
        # "has the user already set something real" convention below. That left the draft screen
        # showing a misleading 1.0 rate for anything non-base the whole time it's a draft. Resolve
        # it the same way here too, but only when the caller didn't already type their own rate
        # (still at the unset default of 1) -- an explicit non-default rate is left alone.
        company = self.context.get("company")
        currency = attrs.get("currency") or getattr(self.instance, "currency", None)
        date = attrs.get("date", getattr(self.instance, "date", None))
        if (company and currency and date and currency.pk != company.base_currency_id
                and attrs.get("rate", Decimal("1")) == Decimal("1")):
            attrs["rate"] = gl.resolve_rate(company, currency.pk, date)
        return attrs


class ChequeInstalmentPlanSerializer(CompanyScopedSerializer):
    partner_name = serializers.CharField(source="partner.name", read_only=True)
    journal_code = serializers.CharField(source="journal.code", read_only=True)
    invoice_number = serializers.CharField(source="invoice.number", read_only=True, default=None)
    cheque_count = serializers.IntegerField(source="cheques.count", read_only=True)

    class Meta:
        model = ChequeInstalmentPlan
        fields = ["id", "direction", "partner", "partner_name", "journal", "journal_code", "invoice",
                  "invoice_number", "description", "currency", "total_amount", "first_due_date",
                  "number_of_instalments", "frequency_months", "state", "cheque_count"]
        read_only_fields = ["state"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if self.instance and self.instance.state != "draft":
            raise serializers.ValidationError("This plan has already been generated.")
        if attrs.get("total_amount") is not None and attrs["total_amount"] <= 0:
            raise serializers.ValidationError({"total_amount": "Amount must be positive."})
        if attrs.get("number_of_instalments") is not None and attrs["number_of_instalments"] < 1:
            raise serializers.ValidationError({"number_of_instalments": "At least one instalment is required."})
        return attrs


class GuaranteeChequeSerializer(CompanyScopedSerializer):
    partner_name = serializers.CharField(source="partner.name", read_only=True)

    class Meta:
        model = GuaranteeCheque
        fields = ["id", "direction", "partner", "partner_name", "cheque_number", "bank", "amount", "currency",
                  "due_date", "reason", "received_date", "state", "returned_date", "notes"]
        read_only_fields = ["state", "returned_date"]
