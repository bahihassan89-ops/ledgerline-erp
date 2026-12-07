from apps.core.api import CompanyReadOnlyViewSet

from .models import OutboundEmail
from .serializers import OutboundEmailSerializer


class OutboundEmailViewSet(CompanyReadOnlyViewSet):
    queryset = OutboundEmail.objects.select_related("invoice", "partner")
    serializer_class = OutboundEmailSerializer
    perms = {"list": ["billing.invoice.view", "billing.bill.view", "partners.partner.view"]}
    filterset_fields = ["invoice", "partner", "kind", "status"]
