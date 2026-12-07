"""Assets under construction / capital work in progress, and biological assets (item #22).

The FC's handbook review asked for two gaps in the fixed-asset design: (1) "assets under
construction (pre-operating costs accumulate before the in-service date)" -- the default chart
already had an account named "Projects Under Construction" (120107), but it was wired as a plain
depreciable fixed_asset, so nothing stopped it from being registered and depreciated from day one
like any other asset; and (2) "biological assets (orchards) for the agricultural companies" -- no
account type existed for them at all. Both are built to the same depth as the existing fixed-asset
register: capital_wip is a new non-depreciating staging account type with its own
AssetUnderConstruction model (accumulate cost from vendor bills, then capitalize() reclasses the
total into a real Asset at the in-service date); biological_asset is a new account type recognized
by the *existing* create_from_bill_line() capex flow, since an orchard needs no staging phase."""
import pytest
from rest_framework.test import APIClient

from apps.assets import services as fa
from apps.assets.models import AssetCategory, AssetUnderConstruction
from apps.billing import services as billing
from apps.billing.models import Invoice, InvoiceLine
from apps.core.exceptions import BusinessError
from apps.ledger import reports
from apps.ledger.models import Account

from .conftest import D, make_user


def client(env, user):
    c = APIClient()
    c.force_authenticate(user)
    c.credentials(HTTP_X_COMPANY=str(env.c.pk))
    return c


def post_wip_bill(eg, amount, day=(2, 1), currency="EGP", rate=1):
    # No reference: vendor_bill_ref_unique only applies to a non-blank reference, and several
    # tests post more than one bill to the same vendor.
    b = Invoice.objects.create(company=eg.c, move_type="in_invoice", partner=eg.vendor, currency_id=currency,
                               rate=rate, date=eg.d(*day))
    InvoiceLine.objects.create(invoice=b, description="Construction cost", account=eg.A["120107"], quantity=1,
                               unit_price=amount, tax=eg.T["VAT14-P"])
    return billing.post_invoice(b, eg.cfo)


# ------------------------------------------------------------------ API CRUD + permission


def test_auc_api_crud_and_permission(eg):
    senior = make_user(eg.c, "eg_senior", "Senior Accountant")
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    sc = client(eg, senior)
    r = sc.post("/api/assets-under-construction/", {
        "code": "AUC1", "name": "New plant", "wip_account": eg.A["120107"].pk, "target_category": cat.pk,
        "start_date": str(eg.d(1, 1))}, format="json")
    assert r.status_code == 201, r.content
    assert r.data["state"] == "in_progress" and D(r.data["accumulated_cost"]) == D(0)

    clerk = make_user(eg.c, "eg_auc_clerk", "Accounting Clerk")
    cl = client(eg, clerk)
    assert cl.get("/api/assets-under-construction/").status_code == 200
    assert cl.post("/api/assets-under-construction/", {
        "code": "AUC2", "name": "Other", "wip_account": eg.A["120107"].pk, "target_category": cat.pk,
        "start_date": str(eg.d(1, 1))}, format="json").status_code == 403


def test_auc_scoped_to_company(eg, env):
    cat_eg = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="Local", wip_account=eg.A["120107"],
                                          target_category=cat_eg, start_date=eg.d(1, 1))
    cat_env = AssetCategory.objects.get(company=env.c, name="Machinery & Equipment")
    foreign = AssetUnderConstruction.objects.create(company=env.c, code="AUC1", name="Foreign",
                                                    wip_account=env.A["120107"], target_category=cat_env,
                                                    start_date=env.d(1, 1))
    cfo = client(eg, eg.cfo)
    # pagination_class = None on this viewset -- the list response is a bare array, not a
    # {"results": [...]} page.
    codes = {a["code"] for a in cfo.get("/api/assets-under-construction/").data}
    assert codes == {"AUC1"}
    assert foreign.company_id == env.c.pk


# ------------------------------------------------------------------ attaching bill-line costs


def test_attach_bill_line_requires_posted_bill(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    draft = Invoice.objects.create(company=eg.c, move_type="in_invoice", partner=eg.vendor, currency_id="EGP",
                                   date=eg.d(2, 1))
    InvoiceLine.objects.create(invoice=draft, description="x", account=eg.A["120107"], quantity=1, unit_price=1000,
                              tax=eg.T["VAT14-P"])
    with pytest.raises(BusinessError, match="must be posted"):
        fa.attach_bill_line_to_auc(auc, draft.lines.get(), eg.cfo)


def test_attach_bill_line_rejects_wrong_account(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    b = Invoice.objects.create(company=eg.c, move_type="in_invoice", partner=eg.vendor, currency_id="EGP",
                               date=eg.d(2, 1))
    InvoiceLine.objects.create(invoice=b, description="Not WIP", account=eg.A["120103"], quantity=1, unit_price=1000,
                              tax=eg.T["VAT14-P"])
    b = billing.post_invoice(b, eg.cfo)
    with pytest.raises(BusinessError, match="WIP account"):
        fa.attach_bill_line_to_auc(auc, b.lines.get(), eg.cfo)


def test_attach_bill_line_rejects_duplicate_attachment(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    b = post_wip_bill(eg, 10000)
    fa.attach_bill_line_to_auc(auc, b.lines.get(), eg.cfo)
    with pytest.raises(BusinessError, match="already attached"):
        fa.attach_bill_line_to_auc(auc, b.lines.get(), eg.cfo)


def test_accumulated_cost_sums_every_attached_bill_in_base_currency(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    b1 = post_wip_bill(eg, 100000, day=(2, 1))
    # Stays under the "Large vendor bill -> Controller" rule (min_amount 2,500,000 EGP) --
    # otherwise post_invoice diverts it to to_approve instead of posting it outright.
    b2 = post_wip_bill(eg, 20000, day=(3, 1), currency="USD", rate=50)  # 1,000,000 EGP
    fa.attach_bill_line_to_auc(auc, b1.lines.get(), eg.cfo)
    fa.attach_bill_line_to_auc(auc, b2.lines.get(), eg.cfo)
    assert fa.auc_accumulated_cost(auc) == D(1100000)


def test_unattached_wip_costs_lists_lines_with_no_auc(eg):
    assert fa.unattached_wip_costs(eg.c).count() == 0
    b = post_wip_bill(eg, 10000)
    assert fa.unattached_wip_costs(eg.c).count() == 1
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    fa.attach_bill_line_to_auc(auc, b.lines.get(), eg.cfo)
    assert fa.unattached_wip_costs(eg.c).count() == 0


# ------------------------------------------------------------------ capitalize


def test_capitalize_creates_asset_and_reclass_entry_and_depreciates_only_from_in_service(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")  # 120103 / 120203, 25% declining... no, straight_line 120mo per DEFAULT_CATEGORIES
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    b = post_wip_bill(eg, 1200000, day=(1, 15))
    fa.attach_bill_line_to_auc(auc, b.lines.get(), eg.cfo)
    asset = fa.capitalize_auc(auc, eg.d(7, 1), eg.cfo, code="FA-PLANT")
    assert asset.code == "FA-PLANT" and asset.cost == D(1200000) and asset.category_id == cat.pk
    assert asset.acquisition_date == eg.d(1, 1) and asset.in_service_date == eg.d(7, 1)
    auc.refresh_from_db()
    assert auc.state == "capitalized" and auc.capitalized_asset_id == asset.pk and auc.capitalized_date == eg.d(7, 1)

    t = {r["code"]: D(r["closing"]) for r in reports.trial_balance(eg.c, eg.d(1, 1), eg.d(7, 1))["rows"]}
    assert t["120103"] == D(1200000)  # reclassed onto the real fixed-asset account
    assert t.get("120107", 0) == 0    # ...and out of the WIP account entirely

    # No depreciation accrued for the Jan-Jun construction period -- confirm() builds the schedule
    # starting at in_service_date (Jul), not acquisition_date (Jan).
    fa.confirm(asset, eg.cfo)
    fa.run_depreciation(eg.c, eg.d(12, 31), eg.cfo)
    monthly = D(1200000) / 120  # Machinery & Equipment: 120-month straight line
    t2 = {r["code"]: D(r["closing"]) for r in reports.trial_balance(eg.c, eg.d(1, 1), eg.d(12, 31))["rows"]}
    assert t2["520501"] == monthly * 6  # Jul-Dec only, six months -- not twelve


def test_capitalize_rejects_no_cost_attached(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    with pytest.raises(BusinessError, match="No costs"):
        fa.capitalize_auc(auc, eg.d(6, 1), eg.cfo)


def test_capitalize_rejects_in_service_date_before_start(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(3, 1))
    b = post_wip_bill(eg, 10000, day=(3, 15))
    fa.attach_bill_line_to_auc(auc, b.lines.get(), eg.cfo)
    with pytest.raises(BusinessError, match="before the construction project started"):
        fa.capitalize_auc(auc, eg.d(1, 1), eg.cfo)


def test_capitalize_twice_rejected(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    b = post_wip_bill(eg, 10000, day=(1, 15))
    fa.attach_bill_line_to_auc(auc, b.lines.get(), eg.cfo)
    fa.capitalize_auc(auc, eg.d(6, 1), eg.cfo)
    with pytest.raises(BusinessError, match="already been capitalized"):
        fa.capitalize_auc(auc, eg.d(6, 1), eg.cfo)


def test_attach_bill_line_rejects_already_capitalized_project(eg):
    cat = AssetCategory.objects.get(company=eg.c, name="Machinery & Equipment")
    auc = AssetUnderConstruction.objects.create(company=eg.c, code="AUC1", name="New plant",
                                                wip_account=eg.A["120107"], target_category=cat, start_date=eg.d(1, 1))
    b1 = post_wip_bill(eg, 10000, day=(1, 15))
    fa.attach_bill_line_to_auc(auc, b1.lines.get(), eg.cfo)
    fa.capitalize_auc(auc, eg.d(6, 1), eg.cfo)
    auc.refresh_from_db()  # capitalize_auc() fetches and saves its own copy, not this object
    b2 = post_wip_bill(eg, 5000, day=(7, 1))
    with pytest.raises(BusinessError, match="already been capitalized"):
        fa.attach_bill_line_to_auc(auc, b2.lines.get(), eg.cfo)


# ------------------------------------------------------------------ biological assets


def test_biological_asset_account_type_registers_as_a_fixed_asset_from_a_bill(eg):
    orchard_acc = Account.objects.create(company=eg.c, code="120108", name="Orchards", account_class="asset",
                                         account_type="biological_asset")
    accum_acc = Account.objects.create(company=eg.c, code="120207", name="Accumulated Depreciation - Orchards",
                                       account_class="asset", account_type="accumulated_depreciation")
    expense_acc = Account.objects.get(company=eg.c, code="520501")
    cat = AssetCategory.objects.create(company=eg.c, name="Biological Assets", asset_account=orchard_acc,
                                       accumulated_account=accum_acc, expense_account=expense_acc,
                                       method="straight_line", useful_life_months=240)
    b = Invoice.objects.create(company=eg.c, move_type="in_invoice", partner=eg.vendor, currency_id="EGP",
                               date=eg.d(1, 1))
    InvoiceLine.objects.create(invoice=b, description="Mango orchard", account=orchard_acc, quantity=1,
                              unit_price=500000, tax=eg.T["VAT14-P"])
    b = billing.post_invoice(b, eg.cfo)
    assert fa.unregistered_capex(eg.c).count() == 1
    a = fa.create_from_bill_line(b.lines.first(), eg.cfo)
    assert a.cost == D(500000) and a.category_id == cat.pk
    assert fa.unregistered_capex(eg.c).count() == 0
    fa.confirm(a, eg.cfo)  # register() excludes draft assets from its totals -- same as any fixed asset
    reg = fa.register(eg.c, eg.d(1, 1))
    assert reg["reconciled"]  # register's GL cost check now includes biological_asset


# ------------------------------------------------------------------ cash-flow classification


def test_cash_flow_classifies_wip_additions_as_investing_not_operating(eg):
    post_wip_bill(eg, 100000, day=(2, 1))
    cf = reports.cash_flow(eg.c, eg.d(1, 1), eg.d(12, 31))
    labels = {r["label"]: D(r["amount"]) for r in cf["investing"]["rows"]}
    assert labels["Additions to assets under construction"] == D(-100000)
    op_labels = {r["label"] for r in cf["operating"]["rows"]}
    assert "Additions to assets under construction" not in op_labels
