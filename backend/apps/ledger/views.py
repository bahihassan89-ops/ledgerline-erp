from datetime import date

from decimal import Decimal

from django.db.models import DateTimeField, OuterRef, Subquery, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers as drf_serializers
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.approvals.models import DocumentType
from apps.core.api import CompanyReadOnlyViewSet, CompanyViewSet
from apps.core.exceptions import BusinessError
from apps.core.models import Branch, CostCenter, Project, Sector
from apps.iam.access import ErpPermission, GlobalPermission, has_perm, require, require_global, resolve_company

from . import consolidation, reports, services
from .models import (Account, CitWorksheet, ClosedPeriodPostingRequest, EntryState, FiscalPeriod, FiscalYear,
                     Journal, JournalEntry, JournalLine, PeriodReopenRequest, PeriodState, Tax,
                     TaxRateChangeRequest, YearEndCloseRequest)
from .serializers import (AccountingSettingsSerializer, AccountSerializer, CitWorksheetSerializer,
                          ClosedPeriodPostingRequestSerializer, FiscalPeriodSerializer, FiscalYearSerializer,
                          JournalEntrySerializer, JournalSerializer, PeriodReopenRequestSerializer,
                          TaxRateChangeRequestSerializer, TaxSerializer, YearEndCloseRequestSerializer)


def parse_date(value, default=None, name="date"):
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise drf_serializers.ValidationError({name: "Use YYYY-MM-DD."})


class AccountViewSet(CompanyViewSet):
    queryset = Account.objects.select_related("parent")
    serializer_class = AccountSerializer
    perms = {"list": "ledger.account.view", "tree": "ledger.account.view", "balances": "ledger.account.view",
             "*": "ledger.account.manage"}
    filterset_fields = ["account_class", "account_type", "active", "parent", "level", "reconcilable"]
    search_fields = ["code", "name"]
    ordering = ["code"]
    pagination_class = None

    def perform_destroy(self, instance):
        if instance.lines.exists() or instance.children.exists():
            raise BusinessError("Account has postings or sub-accounts; deactivate it instead.", "in_use")
        instance.delete()

    @action(detail=False)
    def tree(self, request):
        """Whole chart as a nested tree with closing balances (base currency)."""
        as_of = parse_date(request.query_params.get("as_of"), timezone.localdate())
        tb = reports.trial_balance(self.company, date(1900, 1, 1), as_of, hide_zero=False)
        bal = {r["account_id"]: r["closing"] for r in tb["rows"]}
        nodes = {}
        for a in Account.objects.filter(company=self.company).order_by("code"):
            nodes[a.pk] = {"id": a.pk, "code": a.code, "name": a.name, "name_ar": a.name_ar, "level": a.level, "is_group": a.is_group,
                           "account_class": a.account_class, "account_type": a.account_type, "active": a.active,
                           "is_control": a.is_control, "reconcilable": a.reconcilable,
                           "balance": bal.get(a.pk, "0"), "parent": a.parent_id, "children": []}
        roots = []
        for n in nodes.values():
            (nodes[n["parent"]]["children"] if n["parent"] else roots).append(n)
        return Response(roots)


class JournalViewSet(CompanyViewSet):
    queryset = Journal.objects.all()
    serializer_class = JournalSerializer
    perms = {"list": ["ledger.entry.view", "billing.payment.view"], "*": "ledger.journal.manage"}
    filterset_fields = ["type", "active"]
    pagination_class = None


class TaxViewSet(CompanyViewSet):
    queryset = Tax.objects.all()
    serializer_class = TaxSerializer
    perms = {"list": "authenticated", "*": "ledger.tax.manage"}
    filterset_fields = ["scope", "active", "kind"]
    pagination_class = None


class TaxRateChangeRequestViewSet(CompanyViewSet):
    """Maker-checker workflow for tax-rate changes (item #3). Creating a request here never
    touches Tax.rate -- it only takes effect once `decide` (the generic apps.approvals endpoint)
    approves it AND `apply` below has run. See apps.ledger.services for the full rationale."""
    queryset = TaxRateChangeRequest.objects.select_related("tax")
    serializer_class = TaxRateChangeRequestSerializer
    http_method_names = ["get", "post", "head", "options"]
    perms = {"list": "authenticated", "retrieve": "authenticated", "create": "ledger.tax.manage",
             "apply": "ledger.tax.manage"}
    filterset_fields = ["tax", "state"]

    def create(self, request, *args, **kwargs):
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        v = s.validated_data
        tax = get_object_or_404(Tax, pk=v["tax"].pk, company=self.company)
        req = services.request_tax_rate_change(tax, request.user, proposed_rate=v["proposed_rate"],
                                                reason=v.get("reason", ""))
        return Response(self.get_serializer(req).data, status=201)

    @action(detail=True, methods=["post"])
    def apply(self, request, pk=None):
        services.apply_tax_rate_change(self.get_object(), request.user)
        return Response(self.get_serializer(self.get_object()).data)


class CitWorksheetViewSet(CompanyViewSet):
    """Item #24 -- FC: keep corporate income tax manual in phase 1, but give the computation its
    own worksheet (tax adjustments, thin capitalisation, bad-debt add-backs, the dividend
    exemption and withholding credits) instead of a spreadsheet off to the side."""
    queryset = CitWorksheet.objects.select_related("fiscal_year").prefetch_related("lines")
    serializer_class = CitWorksheetSerializer
    perms = {"list": "ledger.report.view", "retrieve": "ledger.report.view", "*": "ledger.cit_worksheet.manage"}
    pagination_class = None

    @action(detail=True, methods=["post"])
    def finalize(self, request, pk=None):
        ws = services.finalize_cit_worksheet(self.get_object(), request.user)
        return Response(self.get_serializer(ws).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        ws = services.reopen_cit_worksheet(self.get_object(), request.user)
        return Response(self.get_serializer(ws).data)


class FiscalYearViewSet(CompanyReadOnlyViewSet):
    queryset = FiscalYear.objects.prefetch_related("periods")
    serializer_class = FiscalYearSerializer
    perms = {"list": "ledger.entry.view", "open_year": "ledger.period.manage", "close_year": "ledger.year.close",
             "apply_close_year": "ledger.year.close"}
    http_method_names = ["get", "post", "head", "options"]
    pagination_class = None

    @action(detail=False, methods=["post"], url_path="open")
    def open_year(self, request):
        try:
            year = int(request.data.get("start_year"))
        except (TypeError, ValueError):
            raise drf_serializers.ValidationError({"start_year": "Give the calendar year the fiscal year starts in."})
        fy = services.create_fiscal_year(self.company, year, request.user)
        return Response(FiscalYearSerializer(fy).data, status=201)

    @action(detail=True, methods=["post"])
    def close_year(self, request, pk=None):
        # Item #8 (FC's Section 17 item 4 review): running the year-end close now always opens a
        # maker-checker request instead of posting the closing entry immediately -- see
        # services.request_year_end_close / apply_year_end_close.
        fy = self.get_object()
        req = services.request_year_end_close(fy, request.user, reason=request.data.get("reason", ""))
        return Response({"pending_approval": req.state not in ("approved", "done"),
                         "request": YearEndCloseRequestSerializer(req).data}, status=202)

    @action(detail=False, methods=["post"], url_path="apply-close-year")
    def apply_close_year(self, request):
        req = get_object_or_404(YearEndCloseRequest, pk=request.data.get("request"), company=self.company)
        entry = services.apply_year_end_close(req, request.user)
        return Response({"closed": True, "closing_entry": entry.number if entry else None})


class FiscalPeriodViewSet(CompanyReadOnlyViewSet):
    queryset = FiscalPeriod.objects.all()
    serializer_class = FiscalPeriodSerializer
    perms = {"list": "ledger.entry.view", "set_state": ["ledger.period.close", "ledger.period.lock"],
             "request_reopen": "ledger.period.close", "apply_reopen": "ledger.period.close",
             "reopen_requests": "ledger.period.close",
             "request_closed_posting": "ledger.period.post_closed"}
    http_method_names = ["get", "post", "head", "options"]
    filterset_fields = ["fiscal_year", "state"]
    pagination_class = None

    @action(detail=True, methods=["post"])
    def set_state(self, request, pk=None):
        state = request.data.get("state")
        if state not in PeriodState.values:
            raise drf_serializers.ValidationError({"state": f"One of {PeriodState.values}"})
        p = services.set_period_state(self.get_object(), state, request.user)
        return Response(FiscalPeriodSerializer(p).data)

    @action(detail=True, methods=["post"], url_path="request-reopen")
    def request_reopen(self, request, pk=None):
        # Item #8 (FC's Section 3 and Section 17 item 4 review): reopening a LOCKED period now
        # always requires a second, CFO/CEO-level approval with a recorded reason -- see
        # services.request_period_reopen / apply_period_reopen and set_period_state()'s
        # force_reopen guard, which only apply_period_reopen() may ever pass True.
        req = services.request_period_reopen(self.get_object(), request.user, reason=request.data.get("reason", ""))
        return Response({"pending_approval": req.state not in ("approved", "done"),
                         "request": PeriodReopenRequestSerializer(req).data}, status=202)

    @action(detail=False, methods=["post"], url_path="apply-reopen")
    def apply_reopen(self, request):
        req = get_object_or_404(PeriodReopenRequest, pk=request.data.get("request"), company=self.company)
        p = services.apply_period_reopen(req, request.user)
        return Response(FiscalPeriodSerializer(p).data)

    @action(detail=False, methods=["get"], url_path="reopen-requests")
    def reopen_requests(self, request):
        """So the frontend has somewhere to show a period-reopen request and offer Apply once it
        clears approval -- apply_reopen above had no caller before this (same pre-existing gap as
        CompanyViewSet.settings_change_requests / apply_settings_change had: approval only flips
        the request's own state, it never applies anything). Surfaced by the 2026-12-16
        transaction-test report making CLOSED-period reopening, which goes through this same
        request/apply flow, a real test case rather than a rarely-used LOCKED-period path."""
        qs = (PeriodReopenRequest.objects.filter(company=self.company).select_related("period")
             .order_by("-created_at")[:20])
        return Response(PeriodReopenRequestSerializer(qs, many=True).data)

    @action(detail=True, methods=["post"], url_path="request-closed-posting")
    def request_closed_posting(self, request, pk=None):
        # Item #9 (FC's Section 17 item 4 review continued): posting into a CLOSED period now
        # always requires a second, CFO/CEO-level approval with a recorded reason -- see
        # services.request_closed_period_posting / check_posting_date, which consumes the approved
        # request the moment something actually posts into this period.
        req = services.request_closed_period_posting(self.get_object(), request.user,
                                                      reason=request.data.get("reason", ""))
        return Response({"pending_approval": req.state not in ("approved", "done"),
                         "request": ClosedPeriodPostingRequestSerializer(req).data}, status=202)


class JournalEntryViewSet(CompanyViewSet):
    queryset = (JournalEntry.objects.select_related("journal", "posted_by", "created_by", "reversal_of")
                .prefetch_related("lines__account", "lines__partner"))
    serializer_class = JournalEntrySerializer
    perms = {"list": "ledger.entry.view", "create": "ledger.entry.create", "update": "ledger.entry.create",
             "destroy": "ledger.entry.create", "post": "ledger.entry.post", "reverse": "ledger.entry.reverse",
             "cancel": "ledger.entry.create", "withdraw": "ledger.entry.create"}
    filterset_fields = {"state": ["exact"], "journal": ["exact"], "date": ["gte", "lte", "exact"],
                        "source_type": ["exact"]}
    search_fields = ["number", "reference", "narration"]
    ordering_fields = ["date", "number", "total_debit"]

    def get_queryset(self):
        qs = super().get_queryset()
        acc = self.request.query_params.get("account")
        if acc:
            qs = qs.filter(lines__account_id=acc).distinct()
        # FC's 2026-12-16 transaction-test report, open item #12: show who approved the entry on
        # its own screen, instead of making reviewers open the audit trail. Annotated as a
        # subquery (not a per-row SerializerMethodField query) since this serializer also backs
        # the paginated list endpoint.
        from apps.approvals.models import ApprovalDecision
        latest_decision = ApprovalDecision.objects.filter(
            request__document_type=DocumentType.JOURNAL_ENTRY, request__document_id=OuterRef("pk"), approved=True,
        ).order_by("-step", "-at")
        qs = qs.annotate(
            approved_by_username=Subquery(latest_decision.values("user__username")[:1]),
            approved_at_sub=Subquery(latest_decision.values("at")[:1], output_field=DateTimeField()),
        )
        return qs

    def _specs(self, company, lines, currency, rate, on_date):
        specs = [services.LineSpec(account=ln["account"], debit=ln.get("debit") or 0, credit=ln.get("credit") or 0,
                                   partner=ln.get("partner"), description=ln.get("description", ""),
                                   cost_center=ln.get("cost_center"), project=ln.get("project"),
                                   sector=ln.get("sector"), tax=ln.get("tax"),
                                   due_date=ln.get("due_date")) for ln in lines]
        rate = services.resolve_rate(company, currency, on_date, rate)
        return services.lines_from_document_amounts(company, rate, specs), rate

    def create_document(self, request, *args, **kwargs):
        s = self.get_serializer(data=request.data)
        s.is_valid(raise_exception=True)
        v = s.validated_data
        company = self.company
        currency = getattr(v.get("currency"), "code", None) or company.base_currency_id
        specs, rate = self._specs(company, v["lines"], currency, v.get("rate"), v["date"])
        entry = services.create_entry(company, v["journal"], v["date"], specs, user=request.user,
                                      reference=v.get("reference", ""), narration=v.get("narration", ""),
                                      currency=currency, rate=rate, branch=v.get("branch"))
        if v.get("auto_reverse_date"):
            entry.auto_reverse_date = v["auto_reverse_date"]
            entry.save(update_fields=["auto_reverse_date"])
        # FC's 2026-12-20 transaction-test report, round 4, "Checks at entry": warn the preparer
        # about a control-account or closed/locked-period problem right away, not only once they
        # try to submit -- a draft still saves either way.
        return Response({**self.get_serializer(entry).data, "warnings": services.draft_warnings(entry)}, status=201)

    def update(self, request, *args, **kwargs):
        entry = self.get_object()
        if entry.state != EntryState.DRAFT or entry.source_type:
            raise BusinessError("Only manual draft entries can be edited.", "not_draft")
        s = self.get_serializer(entry, data=request.data, partial=kwargs.get("partial", False))
        s.is_valid(raise_exception=True)
        v = s.validated_data
        for f in ("journal", "branch", "date", "reference", "narration", "auto_reverse_date"):
            if f in v:
                setattr(entry, f, v[f])
        if "currency" in v:
            entry.currency = v["currency"]
        # Lines carry a denormalized copy of entry.branch (see JournalLine.branch) -- if branch
        # changed, existing lines must be rewritten even when the line amounts themselves didn't
        # change, otherwise they'd drift out of sync with the entry (caught by the DB trigger
        # extended in migration 0008 the moment this entry is posted).
        if "lines" in v or "branch" in v:
            lines = v.get("lines")
            if lines is None:
                lines = [{"account": ln.account, "debit": ln.debit, "credit": ln.credit, "partner": ln.partner,
                         "description": ln.description, "cost_center": ln.cost_center, "project": ln.project,
                         "sector": ln.sector, "tax": ln.tax, "due_date": ln.due_date} for ln in entry.lines.all()]
            specs, rate = self._specs(self.company, lines, entry.currency_id, v.get("rate"), entry.date)
            entry.rate = rate
            services.replace_lines(entry, specs)
        entry.save()
        return Response({**self.get_serializer(entry).data, "warnings": services.draft_warnings(entry)})

    def perform_destroy(self, instance):
        if instance.state not in (EntryState.DRAFT,) or instance.source_type:
            raise BusinessError("Only manual draft entries can be deleted.", "not_draft")
        instance.delete()

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        entry = self.get_object()
        # post_entry() now validates the entry fully -- including the control-account and
        # closed/locked-period checks -- before sending it for approval, and only then opens the
        # approval request and returns it in "to_approve" state (FC screen-review item #2,
        # 2026-12-16 transaction-test report). Still 202 (not 200) while that's its state, so the
        # frontend keeps showing "sent for approval" rather than "posted".
        entry = services.post_entry(entry, request.user)
        status = 202 if entry.state == EntryState.TO_APPROVE else 200
        return Response(self.get_serializer(entry).data, status=status)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        entry = self.get_object()
        rev = services.reverse_entry(entry, request.user, parse_date(request.data.get("date")),
                                     request.data.get("reason", ""))
        # FC's 2026-12-23 round-5 addendum, new finding #1: this always reported 201 ("created and
        # posted"), even when reverse_entry() actually left the reversal in "to_approve" -- same
        # 202-vs-200 distinction the `post` action above already makes.
        status = 202 if rev.state == EntryState.TO_APPROVE else 201
        return Response(self.get_serializer(rev).data, status=status)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        entry = self.get_object()
        entry = services.cancel_entry(entry, request.user, request.data.get("reason", ""))
        return Response(self.get_serializer(entry).data)

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        entry = self.get_object()
        entry = services.withdraw_entry(entry, request.user)
        return Response(self.get_serializer(entry).data)


class AccountingSettingsView(APIView):
    permission_classes = [ErpPermission]
    perms = {"get": "ledger.account.view", "patch": "ledger.account.manage"}

    def get(self, request):
        return Response(AccountingSettingsSerializer(services.settings_for(resolve_company(request))).data)

    def patch(self, request):
        company = resolve_company(request)
        s = AccountingSettingsSerializer(services.settings_for(company), data=request.data, partial=True,
                                         context={"company": company, "request": request})
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)


class ReportView(APIView):
    """GET /api/reports/<name>/"""
    permission_classes = [ErpPermission]
    perms = {"get": "ledger.report.view"}

    def get(self, request, name):
        company = resolve_company(request)
        q = request.query_params
        today = timezone.localdate()
        year_start = date(today.year, company.fiscal_year_start_month, 1)
        if year_start > today:
            year_start = date(today.year - 1, company.fiscal_year_start_month, 1)
        dfrom = parse_date(q.get("date_from"), year_start, "date_from")
        dto = parse_date(q.get("date_to"), today, "date_to")
        level = int(q["level"]) if q.get("level", "").isdigit() else None
        # Optional ?branch=<id> scopes trial-balance/balance-sheet/income-statement to a single
        # Branch; omitted (the default) means the company-wide, all-branches view. ?cost_center=,
        # ?sector= and ?project= scope the same three reports (plus general-ledger) to that
        # analytic dimension instead -- FC's 2026-12-27 go-live requirements, section 3.
        branch = get_object_or_404(Branch, pk=q["branch"], company=company) if q.get("branch") else None
        cost_center = get_object_or_404(CostCenter, pk=q["cost_center"], company=company) if q.get("cost_center") else None
        sector = get_object_or_404(Sector, pk=q["sector"], company=company) if q.get("sector") else None
        project = get_object_or_404(Project, pk=q["project"], company=company) if q.get("project") else None
        dims = dict(cost_center=cost_center, sector=sector, project=project)
        if name == "trial-balance":
            return Response(reports.trial_balance(company, dfrom, dto, max_level=level,
                                                  hide_zero=q.get("hide_zero", "1") != "0", branch=branch, **dims))
        if name == "general-ledger":
            acc = get_object_or_404(Account, pk=q.get("account"), company=company)
            partner = q.get("partner") or None
            limit = int(q["limit"]) if q.get("limit", "").isdigit() else None
            offset = int(q["offset"]) if q.get("offset", "").isdigit() else 0
            return Response(reports.general_ledger(company, acc, dfrom, dto, partner=partner,
                                                    limit=limit, offset=offset, **dims))
        if name == "balance-sheet":
            as_of = parse_date(q.get("as_of"), today, "as_of")
            if q.get("compare_as_of"):
                return Response(reports.comparative(reports.balance_sheet, company, (as_of, level),
                                                    (parse_date(q["compare_as_of"]), level)))
            return Response(reports.balance_sheet(company, as_of, level, branch=branch, **dims))
        if name == "income-statement":
            if q.get("compare_from") and q.get("compare_to"):
                return Response(reports.comparative(reports.income_statement, company, (dfrom, dto, level),
                                                    (parse_date(q["compare_from"]), parse_date(q["compare_to"]), level)))
            return Response(reports.income_statement(company, dfrom, dto, level, branch=branch, **dims))
        if name == "branch-income-statement":
            # Every active branch's income statement plus the consolidated company-wide total
            # (see reports.branch_income_statement -- the user-facing "roll-up" report).
            return Response(reports.branch_income_statement(company, dfrom, dto, level))
        if name == "agency-profitability":
            # Cost-center equivalent of branch-income-statement -- FC's 2026-12-27 go-live
            # requirements, section 3 ("the item that matters most for our monthly reporting").
            # Optional ?budget=<id> adds each agency's budgeted income/expense for the same period.
            budget = None
            if q.get("budget"):
                from apps.planning.models import Budget
                budget = get_object_or_404(Budget, pk=q["budget"], company=company)
            return Response(reports.agency_profitability(company, dfrom, dto, budget=budget, max_level=level))
        if name in ("ar-aging", "ap-aging"):
            from apps.billing.services import aging
            as_of = parse_date(q.get("as_of"), today, "as_of")
            # FC's 2026-12-27 go-live requirements, item 1: "today the aging report is by
            # customer only" -- optional ?sales_rep=<id> scopes it to one rep's customers.
            from apps.partners.models import SalesRep
            rep = get_object_or_404(SalesRep, pk=q["sales_rep"], company=company) if q.get("sales_rep") else None
            data = aging(company, "receivable" if name == "ar-aging" else "payable", as_of, sales_rep=rep)
            if name == "ar-aging":
                # Merge the ECL provision estimate (apps.billing.services.ecl_aged_receivables)
                # directly onto the aging report, so the FC doesn't have to cross-reference a
                # separate "ECL Receivables" report to see both the balance and its provision.
                from apps.billing.services import ecl_aged_receivables
                ecl = ecl_aged_receivables(company, as_of)
                provision_by_partner = {r["partner_id"]: r["total_provision"] for r in ecl["rows"]}
                for row in data["rows"]:
                    row["ecl_provision"] = provision_by_partner.get(row["partner_id"], "0")
                data["totals"]["ecl_provision"] = ecl["total_provision"]
            return Response(data)
        if name == "subledger-reconciliation":
            from apps.billing.services import subledger_reconciliation
            return Response(subledger_reconciliation(company, parse_date(q.get("as_of"), today, "as_of")))
        if name == "inventory-valuation":
            require(request, "inventory.valuation.view")
            from apps.inventory.services import valuation_report
            data = valuation_report(company)
            gl_inv = JournalLine.objects.filter(company=company, posted=True, account__account_type="inventory")
            agg = gl_inv.aggregate(d=Sum("debit"), c=Sum("credit"))
            data["general_ledger_value"] = str((agg["d"] or 0) - (agg["c"] or 0))
            return Response(data)
        if name == "vat":
            return Response(vat_report(company, dfrom, dto))
        if name == "vat-return":
            from apps.billing.services import vat_return
            return Response(vat_return(company, dfrom, dto))
        if name in ("withholding", "withholding-customers"):
            from apps.billing.services import withholding_report
            return Response(withholding_report(company, dfrom, dto, "purchase" if name == "withholding" else "sale"))
        if name == "sales-by-rep":
            from apps.billing.services import sales_by_rep
            return Response(sales_by_rep(company, dfrom, dto))
        if name == "cash-flow":
            return Response(reports.cash_flow(company, dfrom, dto))
        if name == "fixed-assets":
            from apps.assets.services import register
            return Response(register(company, parse_date(q.get("as_of"), today, "as_of")))
        if name == "cheques":
            from apps.billing.services import cheque_register
            return Response(cheque_register(company, q.get("direction"), q.get("state")))
        if name == "guarantee-cheques":
            from apps.billing.services import guarantee_cheque_register
            return Response(guarantee_cheque_register(company, q.get("direction"), q.get("state")))
        if name == "consignment-stock":
            require(request, "inventory.stock.view")
            from apps.inventory.services import consignment_register
            return Response(consignment_register(company, q.get("direction")))
        if name == "consignment-statement":
            require(request, "inventory.stock.view")
            from apps.inventory.services import consignment_statement
            warehouse_id = int(q["warehouse"]) if q.get("warehouse", "").isdigit() else None
            return Response(consignment_statement(company, dfrom, dto, q.get("direction"), warehouse_id))
        if name == "liquidity":
            horizon = int(q["horizon_days"]) if q.get("horizon_days", "").isdigit() else 30
            return Response(reports.liquidity_view(company, parse_date(q.get("as_of"), today, "as_of"), horizon))
        if name == "ecl-receivables":
            from apps.billing.services import ecl_aged_receivables
            return Response(ecl_aged_receivables(company, parse_date(q.get("as_of"), today, "as_of")))
        if name == "petty-cash":
            return Response(reports.petty_cash_register(company, parse_date(q.get("as_of"), today, "as_of")))
        # FC screen-review items #3/#6 (2026-12-13): company-scoped reports Ibrahim's review
        # found missing from this tab (distinct from the GLOBAL intercompany-reconciliation
        # report on GlobalReportView below, which covers a different balance -- see
        # reports.related_party_balances's docstring).
        if name == "related-parties":
            return Response(reports.related_party_balances(company, parse_date(q.get("as_of"), today, "as_of")))
        if name == "related-party-disclosure":
            return Response(reports.related_party_disclosure(company, parse_date(q.get("as_of"), today, "as_of")))
        if name == "post-close-entries":
            return Response(reports.post_close_entries(company, dfrom, dto))
        raise drf_serializers.ValidationError({"report": "Unknown report."})


class GlobalReportView(APIView):
    """GET /api/global-reports/<name>/ -- cross-company reports for central roles (CEO, Central
    Financial Controller, Central Accounting Manager; see GLOBAL_CATALOG: report.intercompany,
    report.consolidated). Unlike ReportView these aren't scoped by X-Company -- they look across
    every company in the install."""
    permission_classes = [GlobalPermission]
    global_perms = {"get": ["report.intercompany", "report.consolidated"]}

    def get(self, request, name):
        q = request.query_params
        today = timezone.localdate()
        as_of = parse_date(q.get("as_of"), today, "as_of")
        if name == "intercompany-reconciliation":
            require_global(request, "report.intercompany")
            return Response(reports.intercompany_reconciliation(as_of))
        if name in ("consolidated", "consolidated-balance-sheet", "consolidated-income-statement"):
            require_global(request, "report.consolidated")
            from apps.core.models import Company
            root_id = q.get("root")
            if not root_id:
                raise drf_serializers.ValidationError({"root": "This field is required."})
            root = get_object_or_404(Company, pk=root_id)
            level = int(q["level"]) if q.get("level", "").isdigit() else None
            companies = consolidation.group_companies(root)
            elim = consolidation.elimination_company_for(root)
            eliminated = elim is not None
            if elim:
                companies = companies + [elim]
            if name == "consolidated":
                dfrom = parse_date(q.get("date_from"), date(today.year, 1, 1), "date_from")
                dto = parse_date(q.get("date_to"), today, "date_to")
                out = reports.consolidated_trial_balance(companies, dfrom, dto, max_level=level)
            elif name == "consolidated-balance-sheet":
                out = reports.consolidated_balance_sheet(companies, as_of, max_level=level)
            else:
                dfrom = parse_date(q.get("date_from"), date(today.year, 1, 1), "date_from")
                dto = parse_date(q.get("date_to"), today, "date_to")
                out = reports.consolidated_income_statement(companies, dfrom, dto, max_level=level)
            out["intercompany_eliminated"] = eliminated
            return Response(out)
        raise drf_serializers.ValidationError({"report": "Unknown report."})


class ConsolidationEliminationView(APIView):
    """POST /api/consolidation/eliminate/ -- post the group's intercompany elimination entry for a
    date range (apps.ledger.consolidation.run_intercompany_elimination). Gated by a stricter
    permission than viewing consolidated reports: posting a group elimination entry is a
    write/accounting action, not a read."""
    permission_classes = [GlobalPermission]
    global_perms = {"post": ["report.consolidated_eliminate"]}

    def post(self, request):
        from apps.core.models import Company
        data = request.data
        root = get_object_or_404(Company, pk=data.get("root"))
        today = timezone.localdate()
        dfrom = parse_date(data.get("date_from"), date(today.year, 1, 1), "date_from")
        dto = parse_date(data.get("date_to"), today, "date_to")
        entry = consolidation.run_intercompany_elimination(root, dfrom, dto, request.user)
        if entry is None:
            return Response({"posted": False, "entry": None})
        return Response({"posted": True, "entry": {"id": entry.pk, "number": entry.number}})


def vat_report(company, dfrom, dto):
    """Output VAT (sales) and input VAT (purchases) by tax code, with the taxable base."""
    rows = []
    output_tax = input_tax = Decimal(0)
    for tax in Tax.objects.filter(company=company, kind="vat").select_related("account"):
        agg = (JournalLine.objects.filter(company=company, posted=True, date__gte=dfrom, date__lte=dto, tax=tax,
                                          account=tax.account)
               .aggregate(d=Sum("debit"), c=Sum("credit"), b=Sum("tax_base")))
        amt = (agg["c"] or 0) - (agg["d"] or 0)
        if tax.scope == "purchase":
            amt = -amt
            input_tax += amt
        else:
            output_tax += amt
        if amt or agg["b"]:
            rows.append({"tax": tax.code, "name": tax.name, "scope": tax.scope, "rate": str(tax.rate),
                         "taxable_base": str(agg["b"] or 0), "tax_amount": str(amt)})
    return {"date_from": dfrom, "date_to": dto, "rows": rows, "output_tax": str(output_tax),
            "input_tax": str(input_tax), "net_payable": str(output_tax - input_tax)}
