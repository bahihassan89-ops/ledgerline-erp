from rest_framework import serializers

from .models import OutboundEmail


class OutboundEmailSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutboundEmail
        fields = ["id", "kind", "invoice", "partner", "statement_date_from", "statement_date_to",
                  "to", "cc", "subject", "status", "attempts", "last_error", "sent_at", "created_at"]
