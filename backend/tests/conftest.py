from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core import context
from apps.core.management.commands.setup_company import ensure_currencies, setup
from apps.core.models import Company
from apps.iam.models import Membership, Role, User
from apps.inventory.models import Product, ProductCategory, Warehouse
from apps.ledger.models import Account, Journal, Tax
from apps.partners.models import Partner

PWD = "Str0ng!Password#1"
YEAR = timezone.localdate().year


def D(x):
    return Decimal(str(x))


class Env:
    pass


def make_user(company, username, role_name):
    u = User.objects.create_user(username=username, email=f"{username}@t.local", password=PWD)
    m = Membership.objects.create(user=u, company=company, is_default=True)
    m.roles.set([Role.objects.get(company=company, name=role_name)])
    return u


@pytest.fixture(autouse=True)
def _media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture(autouse=True)
def _clear_cache():
    from django.core.cache import cache
    cache.clear()  # resets throttle counters between tests


@pytest.fixture
def env(db):
    ensure_currencies()
    c = Company.objects.create(name="Test Co", code="test", base_currency_id="USD")
    acc, journals, taxes = setup(c, Decimal("15"), YEAR)
    e = Env()
    e.c = c
    e.A = {a.code: a for a in Account.objects.filter(company=c)}
    e.J = {j.code: j for j in Journal.objects.filter(company=c)}
    e.vat_s, e.vat_p = taxes["S"], taxes["P"]
    # Zero-rated codes (also seeded by setup()) -- item #3 requires a tax code on every line, so
    # tests that don't care about VAT arithmetic use these to stay tax-code-compliant without
    # perturbing their expected totals.
    e.vat0_s = Tax.objects.get(company=c, code="VAT0-S")
    e.exempt_p = Tax.objects.get(company=c, code="EXEMPT-P")
    e.wh = Warehouse.objects.get(company=c, code="MAIN")
    e.fifo = ProductCategory.objects.get(company=c, cost_method="fifo")
    e.avg = ProductCategory.objects.get(company=c, name__startswith="Merchandise (Average")
    e.clerk = make_user(c, "clerk", "Accounting Clerk")
    e.accountant = make_user(c, "accountant", "Accountant")
    e.senior = make_user(c, "senior", "Senior Accountant")
    e.controller = make_user(c, "controller", "Financial Controller")
    e.cfo = make_user(c, "cfo", "CFO / Finance Director")
    e.admin = make_user(c, "sysadmin", "System Administrator")
    e.customer = Partner.objects.create(company=c, code="C1", name="Customer One", is_customer=True)
    e.vendor = Partner.objects.create(company=c, code="V1", name="Vendor One", is_vendor=True)
    e.fifo_prod = Product.objects.create(company=c, sku="F1", name="Fifo item", category=e.fifo, sale_price=100)
    e.avg_prod = Product.objects.create(company=c, sku="A1", name="Avg item", category=e.avg, sale_price=100)
    e.d = lambda m, d: date(YEAR, m, d)
    token = context.set_context(context.RequestContext(user=e.cfo, company_id=c.pk, actor_label="test"))
    yield e
    context.reset(token)


@pytest.fixture
def api(env):
    def client_for(user):
        cl = APIClient()
        cl.force_authenticate(user)
        cl.credentials(HTTP_X_COMPANY=str(env.c.pk))
        return cl
    return client_for


@pytest.fixture
def eg(db):
    """An Egyptian company (EGP, VAT 14%, withholding codes, ETA configured for pre-production)."""
    from apps.einvoice.models import EtaSettings
    ensure_currencies()
    c = Company.objects.create(name="Nile Trading SAE", name_ar="النيل للتجارة", code="nile", base_currency_id="EGP",
                               country="EG", tax_number="123456789")
    acc, journals, taxes = setup(c, Decimal("14"), YEAR)
    e = Env()
    e.c = c
    e.A = {a.code: a for a in Account.objects.filter(company=c)}
    e.J = {j.code: j for j in Journal.objects.filter(company=c)}
    e.T = {t.code: t for t in Tax.objects.filter(company=c)}
    e.wh = Warehouse.objects.get(company=c, code="MAIN")
    e.fifo = ProductCategory.objects.get(company=c, cost_method="fifo")
    e.avg = ProductCategory.objects.get(company=c, name__startswith="Merchandise (Average")
    e.raw = ProductCategory.objects.get(company=c, name="Raw Materials")
    e.fg = ProductCategory.objects.get(company=c, name="Finished Goods")
    e.svc_cat = ProductCategory.objects.get(company=c, name="Services")
    e.cfo = make_user(c, "eg_cfo", "CFO / Finance Director")
    e.accountant = make_user(c, "eg_acc", "Accountant")
    e.customer = Partner.objects.create(company=c, code="C1", name="Cairo Retail", is_customer=True,
                                        tax_number="987654321", governate="Cairo", region_city="Nasr City",
                                        street="Abbas El Akkad", building_number="12")
    e.vendor = Partner.objects.create(company=c, code="V1", name="Delta Services", is_vendor=True,
                                      tax_number="555666777", withholding_tax=e.T["WHT3-SRV-P"])
    e.item = Product.objects.create(company=c, sku="P1", name="Widget", category=e.fifo, sale_price=1000,
                                    eta_item_code="EG-123456789-P1", sale_tax=e.T["VAT14-S"])
    e.service = Product.objects.create(company=c, sku="S1", name="Consulting", type="service", category=e.svc_cat,
                                       sale_price=5000, eta_item_code="EG-123456789-S1", sale_tax=e.T["VAT14-S"])
    e.eta = EtaSettings.objects.create(company=c, enabled=False, environment="preprod", client_id="cid",
                                       client_secret="secret", taxpayer_activity_code="4620", governate="Cairo",
                                       region_city="Maadi", street="Road 9", building_number="5",
                                       signer_mode="unsigned_preprod", auto_submit=False)
    e.d = lambda m, d: date(YEAR, m, d)
    token = context.set_context(context.RequestContext(user=e.cfo, company_id=c.pk, actor_label="test"))
    yield e
    context.reset(token)


@pytest.fixture
def group(db):
    """A two-company group for apps.ledger.consolidation: `parent` (the root) and `sub`, its
    80%-owned, FULL-method subsidiary, sharing one base currency. `ic_partner_in_parent` /
    `ic_partner_in_sub` are a real, mirrored intercompany partner pair (see
    apps.partners.services.sync_intercompany_mirror) representing each company in the other's
    books."""
    from apps.partners.services import sync_intercompany_mirror
    ensure_currencies()
    parent = Company.objects.create(name="Group Parent Co", code="grp-parent", base_currency_id="USD")
    sub = Company.objects.create(name="Group Sub Co", code="grp-sub", base_currency_id="USD")
    setup(parent, Decimal("0"), YEAR)
    setup(sub, Decimal("0"), YEAR)
    sub.parent = parent
    sub.ownership_pct = Decimal("80")
    sub.full_clean()
    sub.save()
    e = Env()
    e.parent, e.sub = parent, sub
    e.A_parent = {a.code: a for a in Account.objects.filter(company=parent)}
    e.A_sub = {a.code: a for a in Account.objects.filter(company=sub)}
    e.J_parent = {j.code: j for j in Journal.objects.filter(company=parent)}
    e.J_sub = {j.code: j for j in Journal.objects.filter(company=sub)}
    e.cfo_parent = make_user(parent, "grp_parent_cfo", "CFO / Finance Director")
    e.cfo_sub = make_user(sub, "grp_sub_cfo", "CFO / Finance Director")
    e.ic_partner_in_parent = Partner.objects.create(company=parent, code="IC-SUB", name="Group Sub Co",
                                                    is_customer=True, is_vendor=True,
                                                    is_intercompany=True, linked_company=sub)
    sync_intercompany_mirror(e.ic_partner_in_parent)
    e.ic_partner_in_sub = Partner.objects.get(company=sub, is_intercompany=True, linked_company=parent)
    e.d = lambda m, d: date(YEAR, m, d)
    token = context.set_context(context.RequestContext(user=e.cfo_parent, company_id=parent.pk, actor_label="test"))
    yield e
    context.reset(token)


def tb(env):
    from apps.ledger import reports
    return {r["code"]: D(r["closing"]) for r in reports.trial_balance(env.c, date(YEAR, 1, 1), date(YEAR, 12, 31))["rows"]}
