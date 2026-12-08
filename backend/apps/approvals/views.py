from django.db.models import Q
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import CompanyReadOnlyViewSet, CompanyViewSet

from . import services
from .models import ApprovalRequest, ApprovalRule, DocumentType
from .serializers import ApprovalRequestSerializer, ApprovalRuleSerializer


class ApprovalRuleViewSet(CompanyViewSet):
    queryset = ApprovalRule.objects.all()
    serializer_class = ApprovalRuleSerializer
    perms = {"list": "approvals.request.view", "matrix": "approvals.rule.manage", "*": "approvals.rule.manage"}
    pagination_class = None

    @action(detail=False, methods=["get"])
    def matrix(self, request):
        """Item #65 -- consistency report between ApprovalRule thresholds and Role approval
        limits/levels for this company. Read-only; fixing a flagged issue means editing the
        relevant Role or ApprovalRule, there's nothing to "apply" here."""
        result = services.approval_matrix(self.company)
        return Response({
            "rule_issues": [
                {"rule": ApprovalRuleSerializer(ri["rule"]).data, "issues": ri["issues"]}
                for ri in result["rule_issues"]
            ],
            "cross_rule_issues": [
                {"document_type": ci["document_type"], "detail": ci["detail"],
                 "lower_rule": ApprovalRuleSerializer(ci["lower_rule"]).data,
                 "higher_rule": ApprovalRuleSerializer(ci["higher_rule"]).data}
                for ci in result["cross_rule_issues"]
            ],
        })


class ApprovalRequestViewSet(CompanyReadOnlyViewSet):
    queryset = ApprovalRequest.objects.select_related("requested_by", "rule").prefetch_related("decisions__user")
    serializer_class = ApprovalRequestSerializer
    perms = {"list": "approvals.request.view", "approve": "approvals.request.decide",
             "reject": "approvals.request.decide", "awaiting_posting": "approvals.request.view"}
    http_method_names = ["get", "post", "head", "options"]
    filterset_fields = ["state", "document_type"]

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("mine") == "1":
            # pending requests the caller can decide now
            u = self.request.user
            level = u.approval_level_for(self.company.pk)
            pending = qs.filter(state="pending")
            is_ceo = u.is_superuser or u.has_global_perm("company.activate")
            if is_ceo:
                # Mirrors decide()'s narrow self-approval exception: a CEO's own request only
                # stays visible to decide if it's a Company Settings Change -- every other
                # document type is still excluded like normal (SoD, decide() would reject it).
                pending = pending.filter(~Q(requested_by=u) | Q(document_type=DocumentType.COMPANY_SETTINGS_CHANGE))
            else:
                pending = pending.exclude(requested_by=u)
            ids = [r.pk for r in pending if r.required_level and r.required_level <= level]
            qs = qs.filter(pk__in=ids)
        return qs

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        r = services.decide(self.get_object(), request.user, True, request.data.get("comment", ""))
        return Response(self.get_serializer(r).data)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        r = services.decide(self.get_object(), request.user, False, request.data.get("comment", ""))
        return Response(self.get_serializer(r).data)

    @action(detail=False, methods=["get"])
    def awaiting_posting(self, request):
        """Item #10 -- see services.awaiting_posting."""
        return Response(services.awaiting_posting(self.company))
