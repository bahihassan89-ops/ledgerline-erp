from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.billing import services as billing
from apps.billing.models import Invoice, InvoiceLine

from .conftest import PWD, make_user
from apps.iam.models import User


def client(env, user):
    c = APIClient()
    c.force_authenticate(user)
    c.credentials(HTTP_X_COMPANY=str(env.c.pk))
    return c


def test_new_endpoints_respond(eg):
    cl = client(eg, eg.cfo)
    for url in ["/api/assets/", "/api/assets/register/", "/api/assets/tax-depreciation/", "/api/asset-categories/",
                "/api/bank-statements/", f"/api/bank-statements/reconciliation/?journal={eg.J['BNK'].pk}",
                "/api/eta-documents/", "/api/eta-settings/", "/api/budgets/", "/api/recurring-entries/",
                "/api/work-centers/", "/api/boms/", "/api/manufacturing-orders/", "/api/manufacturing-orders/wip/",
                "/api/landed-costs/", "/api/close-checklist/", "/api/fx-revaluation/", "/api/payments/cheques/",
                "/api/reports/vat-return/", "/api/reports/withholding/", "/api/reports/withholding-customers/",
                "/api/reports/cash-flow/", "/api/reports/fixed-assets/",
                "/api/reports/income-statement/?compare_from=2025-01-01&compare_to=2025-12-31"]:
        r = cl.get(url)
        assert r.status_code == 200, (url, r.status_code, r.content[:300])


def test_close_checklist_rejects_malformed_period_instead_of_500(eg):
    # Item #16: FiscalPeriod's pk is an integer field, and get_object_or_404 only catches
    # Http404/DoesNotExist -- it does NOT catch the bare ValueError Django's ORM raises when
    # asked to filter an integer pk by a non-numeric string, so a stray/garbled `period` query
    # param (e.g. a date string, or a typo) used to bubble up as an unhandled 500 instead of a
    # clean 404. Also covers the global exception-handler backstop in apps/core/exceptions.py
    # for the same ValueError shape, which several other endpoints share (journal csv import,
    # etc.) without each one adding its own int-coercion guard.
    cl = client(eg, eg.cfo)
    r = cl.get("/api/close-checklist/", {"period": "not-a-number"})
    assert r.status_code == 404, (r.status_code, r.content[:300])
    r = cl.get("/api/close-checklist/", {"period": "999999999"})  # well-formed but nonexistent
    assert r.status_code == 404, (r.status_code, r.content[:300])


def test_eta_secret_never_returned(eg):
    cl = client(eg, eg.cfo)
    # Item #3 (FC review, Section 17 item 5): EtaSettingsView.patch() now only accepts the
    # rotatable secret fields (client_secret/signer_token) -- any non-secret field must go through
    # /api/eta-settings-change-requests/ instead. A mixed payload is rejected wholesale.
    r = cl.patch("/api/eta-settings/", {"client_secret": "TOPSECRET", "taxpayer_activity_code": "4620"}, format="json")
    assert r.status_code == 400
    r = cl.patch("/api/eta-settings/", {"client_secret": "TOPSECRET"}, format="json")
    assert r.status_code == 200 and "TOPSECRET" not in r.content.decode() and r.data["has_secret"]


def test_eta_settings_change_request_flow_via_api(eg):
    acc = client(eg, eg.accountant)
    cfo = client(eg, eg.cfo)
    r = acc.post("/api/eta-settings-change-requests/", {"payload": {"taxpayer_activity_code": "4620"}},
                format="json")
    assert r.status_code == 403, r.content[:300]  # einvoice.settings.manage is Controller+, not Accountant

    controller = client(eg, make_user(eg.c, "eg_controller", "Financial Controller"))
    r = controller.post("/api/eta-settings-change-requests/", {"payload": {"taxpayer_activity_code": "4620"}},
                        format="json")
    assert r.status_code == 201, r.content[:300]
    req_id = r.data["id"]
    assert r.data["state"] == "to_approve"

    # Only a CFO (Level 5) decision via the generic approvals endpoint moves this to "approved".
    from apps.approvals.models import ApprovalRequest
    approval_id = ApprovalRequest.objects.get(document_id=req_id, document_type="eta_settings_change").pk
    r = cfo.post(f"/api/approval-requests/{approval_id}/approve/")
    assert r.status_code == 200, r.content[:300]

    r = cfo.post(f"/api/eta-settings-change-requests/{req_id}/apply/")
    assert r.status_code == 200, r.content[:300]
    r = cfo.get("/api/eta-settings/")
    assert r.data["taxpayer_activity_code"] == "4620"


def test_clerk_cannot_run_depreciation_or_revaluation(eg):
    clerk = make_user(eg.c, "eg_clerk", "Accounting Clerk")
    cl = client(eg, clerk)
    assert cl.post("/api/assets/run-depreciation/", {}, format="json").status_code == 403
    assert cl.post("/api/fx-revaluation/", {}, format="json").status_code == 403
    assert cl.post("/api/imports/opening-balances/", {"rows": []}, format="json").status_code == 403


def test_attachments(eg):
    inv = Invoice.objects.create(company=eg.c, move_type="out_invoice", partner=eg.customer, currency_id="EGP",
                                 date=eg.d(3, 1))
    InvoiceLine.objects.create(invoice=inv, product=eg.service, description="x", account=eg.A["410102"], quantity=1,
                               unit_price=100, tax=eg.T["VAT14-S"])
    cl = client(eg, eg.cfo)
    pdf = SimpleUploadedFile("contract.pdf", b"%PDF-1.4 test", content_type="application/pdf")
    r = cl.post("/api/attachments/", {"object_type": "billing.invoice", "object_id": inv.pk, "file": pdf},
                format="multipart")
    assert r.status_code == 201, r.content
    aid = r.data["id"]
    fake = SimpleUploadedFile("evil.pdf", b"MZ\x90\x00 not a pdf", content_type="application/pdf")
    assert cl.post("/api/attachments/", {"object_type": "billing.invoice", "object_id": inv.pk, "file": fake},
                   format="multipart").status_code == 400
    exe = SimpleUploadedFile("run.exe", b"MZ", content_type="application/octet-stream")
    assert cl.post("/api/attachments/", {"object_type": "billing.invoice", "object_id": inv.pk, "file": exe},
                   format="multipart").status_code == 400
    r = cl.get(f"/api/attachments/{aid}/download/")
    assert r.status_code == 200 and b"".join(r.streaming_content).startswith(b"%PDF")
    billing.post_invoice(inv, eg.cfo)
    assert cl.delete(f"/api/attachments/{aid}/").status_code == 422  # evidence of a posted invoice
    auditor = make_user(eg.c, "eg_aud", "Auditor (read-only)")
    assert client(eg, auditor).get(f"/api/attachments/?object_type=billing.invoice&object_id={inv.pk}").status_code == 200
    admin = make_user(eg.c, "eg_admin", "System Administrator")
    assert client(eg, admin).get(f"/api/attachments/{aid}/download/").status_code == 403


def test_elimination_ledger_company_excluded_from_lite_list(eg):
    # Item #20: the system-generated group elimination ledger (Company.is_elimination_ledger)
    # is not a real legal entity -- it must never appear in the intercompany-partner picker
    # (CompanyLiteViewSet, mounted at /api/companies/) even though it is state=ACTIVE/active=True
    # like any other company.
    from apps.core.models import Company
    elim = Company.objects.create(name="Group Elimination Ledger", code="elim", base_currency_id="EGP",
                                  is_elimination_ledger=True)
    cl = client(eg, eg.cfo)
    r = cl.get("/api/companies/")
    assert r.status_code == 200
    codes = {row["code"] for row in r.data}
    assert "nile" in codes and "elim" not in codes
    assert elim.pk not in {row["id"] for row in r.data}


def test_elimination_ledger_company_excluded_from_superuser_switcher(eg):
    # Item #20 continued: MeView's superuser/CEO fallback (fires when the account has no
    # per-company Membership) lists every active company for the switcher dropdown -- the
    # elimination ledger never gets a Membership by convention, so without this exclusion it
    # would only ever surface through this fallback path.
    from apps.core.models import Company
    Company.objects.create(name="Group Elimination Ledger", code="elim", base_currency_id="EGP",
                           is_elimination_ledger=True)
    su = User.objects.create_superuser(username="root", email="root@t.local", password=PWD)
    cl = APIClient()
    cl.force_authenticate(su)
    cl.credentials(HTTP_X_COMPANY=str(eg.c.pk))
    r = cl.get("/api/auth/me/")
    assert r.status_code == 200
    codes = {row["code"] for row in r.data["companies"]}
    assert "nile" in codes and "elim" not in codes


def test_audit_log_permission_moved_from_controller_to_cfo(eg):
    # Item #3 (FC review, Section 17 item 5): audit.log.view moved off Level 4 (Financial
    # Controller) to Level 5 (CFO) and the independent Auditor role -- a Controller who can also
    # read the audit trail could cover their own tracks on the very actions the trail is meant to
    # catch (chart of accounts, taxes, period close, ETA settings, disposals...).
    controller = make_user(eg.c, "eg_ctrl", "Financial Controller")
    auditor = make_user(eg.c, "eg_aud2", "Auditor (read-only)")
    assert client(eg, controller).get("/api/audit-log/").status_code == 403
    assert client(eg, eg.cfo).get("/api/audit-log/").status_code == 200
    assert client(eg, auditor).get("/api/audit-log/").status_code == 200


def test_tax_rate_change_request_flow_via_api(eg):
    cl = client(eg, eg.cfo)
    tax = eg.T["VAT14-S"]
    # Direct PATCH of an existing tax's rate is blocked -- must go through the change-request flow.
    r = cl.patch(f"/api/taxes/{tax.pk}/", {"rate": "15"}, format="json")
    assert r.status_code == 400, r.content[:300]

    controller = client(eg, make_user(eg.c, "eg_ctrl2", "Financial Controller"))
    r = controller.post("/api/tax-rate-change-requests/",
                        {"tax": tax.pk, "proposed_rate": "15", "reason": "annual review"}, format="json")
    assert r.status_code == 201, r.content[:300]
    req_id = r.data["id"]
    assert r.data["state"] == "to_approve" and r.data["current_rate"] == "14.0000"

    tax.refresh_from_db()
    assert tax.rate == 14  # untouched until applied

    from apps.approvals.models import ApprovalRequest
    approval_id = ApprovalRequest.objects.get(document_id=req_id, document_type="tax_rate_change").pk
    r = cl.post(f"/api/approval-requests/{approval_id}/approve/")  # cfo
    assert r.status_code == 200, r.content[:300]

    r = cl.post(f"/api/tax-rate-change-requests/{req_id}/apply/")
    assert r.status_code == 200, r.content[:300]
    tax.refresh_from_db()
    assert tax.rate == 15


def test_b2c_ereceipt_gate_blocks_company_approval_via_api(eg):
    # Item #4 (FC flagged, ACCOUNTING_DESIGN.md §13.7): a company can't be CEO-approved into
    # go-live while the B2C e-receipt applicability question is still unanswered.
    from apps.iam.models import GlobalRole, User

    ceo = User.objects.create_user(username="eg_ceo", email="eg_ceo@t.local", password=PWD)
    ceo.global_roles.add(GlobalRole.objects.get(name="CEO"))
    cl = APIClient()
    cl.force_authenticate(ceo)

    r = cl.post("/api/company-provisioning/", {"name": "B2C Go-Live Co", "code": "b2capi1",
                                               "company_type": "trading", "country": "EG"}, format="json")
    assert r.status_code == 201, r.content[:300]
    cid = r.data["id"]
    assert r.data["b2c_ereceipt_status"] == "unknown"

    r = cl.post(f"/api/company-provisioning/{cid}/submit/")
    assert r.status_code == 200, r.content[:300]

    r = cl.post(f"/api/company-approvals/{cid}/approve/")
    assert r.status_code == 422, r.content[:300]
    assert "B2C e-receipt" in r.content.decode()

    r = cl.post(f"/api/company-provisioning/{cid}/b2c-ereceipt/", {"status": "applicable"}, format="json")
    assert r.status_code == 422, r.content[:300]  # note required when applicable -- BusinessError, not a serializer error

    r = cl.post(f"/api/company-provisioning/{cid}/b2c-ereceipt/",
               {"status": "not_applicable"}, format="json")
    assert r.status_code == 200 and r.data["b2c_ereceipt_status"] == "not_applicable", r.content[:300]

    r = cl.post(f"/api/company-approvals/{cid}/approve/")
    assert r.status_code == 200, r.content[:300]
