"""Module gating: disabling a non-core module (sales/purchasing/manufacturing/assets) blocks its
ViewSet's endpoints via ErpPermission.has_permission's module_code check (apps/iam/access.py).
CORE_MODULES (ledger, billing, partners, inventory, banking, einvoice, planning) are always
provisioned and never gated -- no ViewSet declares module_code for them -- so disabling their
CompanyModule row (if any) must have no effect, covered by test_core_modules_are_never_gated."""
from rest_framework.test import APIClient

from apps.core.models import CompanyModule
from apps.core.modules import CORE_MODULES, MODULE_REGISTRY
from apps.core.services import set_modules


def disable(env, code):
    set_modules(env.c, [c for c in MODULE_REGISTRY if c != code])


def enable_all(env):
    set_modules(env.c, list(MODULE_REGISTRY))


def test_setup_enables_every_module_by_default(env):
    """env fixture's setup() call (conftest.py) must provision a CompanyModule row, enabled, for
    every registered module -- otherwise every module-gated endpoint would 403 for every test
    fixture company and the standalone setup_company CLI command, which never calls set_modules()
    itself."""
    codes = {m.module_code: m.enabled for m in CompanyModule.objects.filter(company=env.c)}
    assert codes == {c: True for c in MODULE_REGISTRY}


def test_sales_order_list_blocked_when_sales_disabled(env, api):
    disable(env, "sales")
    r = api(env.cfo).get("/api/sales-orders/")
    assert r.status_code == 403
    enable_all(env)
    r = api(env.cfo).get("/api/sales-orders/")
    assert r.status_code == 200


def test_purchase_order_list_blocked_when_purchasing_disabled(env, api):
    disable(env, "purchasing")
    r = api(env.cfo).get("/api/purchase-orders/")
    assert r.status_code == 403
    enable_all(env)
    r = api(env.cfo).get("/api/purchase-orders/")
    assert r.status_code == 200


def test_manufacturing_endpoints_blocked_when_manufacturing_disabled(env, api):
    disable(env, "manufacturing")
    cl = api(env.cfo)
    assert cl.get("/api/work-centers/").status_code == 403
    assert cl.get("/api/boms/").status_code == 403
    assert cl.get("/api/manufacturing-orders/").status_code == 403
    enable_all(env)
    assert cl.get("/api/work-centers/").status_code == 200
    assert cl.get("/api/boms/").status_code == 200
    assert cl.get("/api/manufacturing-orders/").status_code == 200


def test_assets_endpoints_blocked_when_assets_disabled(env, api):
    disable(env, "assets")
    cl = api(env.cfo)
    assert cl.get("/api/asset-categories/").status_code == 403
    assert cl.get("/api/assets/").status_code == 403
    enable_all(env)
    assert cl.get("/api/asset-categories/").status_code == 200
    assert cl.get("/api/assets/").status_code == 200


def test_core_modules_are_never_gated(env, api):
    """No ViewSet declares module_code for a CORE_MODULES entry, so even if its CompanyModule row
    is disabled, the endpoints it would theoretically map to stay fully accessible."""
    for code in CORE_MODULES:
        CompanyModule.objects.filter(company=env.c, module_code=code).update(enabled=False)
    cl = api(env.cfo)
    assert cl.get("/api/products/").status_code == 200
    assert cl.get("/api/partners/").status_code == 200
    assert cl.get("/api/journal-entries/").status_code == 200
    enable_all(env)


def test_disabling_module_on_one_company_does_not_affect_another(env, eg, api):
    """Cross-company isolation: env and eg are two independent companies -- disabling "sales" on
    env must not touch eg's CompanyModule rows at all. The `api` fixture always scopes its
    X-Company header to env.c, so eg's request needs its own client scoped to eg.c (same pattern
    used elsewhere for cross-company requests, e.g. test_modules.py)."""
    disable(env, "sales")
    assert CompanyModule.objects.get(company=eg.c, module_code="sales").enabled is True
    cl = APIClient()
    cl.force_authenticate(eg.cfo)
    cl.credentials(HTTP_X_COMPANY=str(eg.c.pk))
    r = cl.get("/api/sales-orders/")
    assert r.status_code == 200
    enable_all(env)


def test_reenabling_module_restores_access(env, api):
    disable(env, "assets")
    assert api(env.cfo).get("/api/assets/").status_code == 403
    set_modules(env.c, list(MODULE_REGISTRY))
    assert api(env.cfo).get("/api/assets/").status_code == 200
