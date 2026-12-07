"""Item #27 (FC's Section 2 chart-of-accounts review): "inventory split into raw materials, work
in progress and finished goods from day one (several of our industrial companies currently use a
single balance)."

All three legs already existed as distinct GL accounts (110302 Raw Materials, 110304 Work in
Progress, 110301 Finished Goods / Merchandise) and apps.manufacturing.services already posts
through them correctly -- see its module docstring (Dr WIP / Cr Raw materials on consume, Dr WIP
/ Cr Labour-Overhead absorbed on record_operations, Dr Finished goods / Cr WIP on produce). The
one real gap was that a manufactured item's own category -- distinct from "Merchandise", which is
for goods bought in for resale, not made -- was never seeded; see setup_company's new "Finished
Goods" category (shares the 110301 account with Merchandise by design: that account's own name
already treats "finished goods ready to sell" and "merchandise ready to sell" as one line, and the
FC's ask was RM/WIP/FG, not FG-vs-Merchandise).

This file demonstrates the three-way split holds end to end: receiving raw materials, consuming
them into WIP, absorbing labour/overhead, and producing finished goods each lands on its own
account, never a single combined inventory balance.
"""
from decimal import Decimal

from apps.inventory import services as stock
from apps.inventory.models import MoveType, Product, ProductCategory
from apps.ledger import services as gl
from apps.manufacturing import services as mrp
from apps.manufacturing.models import Bom, BomComponent, BomOperation, ManufacturingOrder, WorkCenter

from .conftest import D, tb


def test_finished_goods_category_is_seeded_distinct_from_merchandise_and_raw_materials(env):
    fg = ProductCategory.objects.get(company=env.c, name="Finished Goods")
    merch = ProductCategory.objects.get(company=env.c, name__startswith="Merchandise (FIFO")
    raw = ProductCategory.objects.get(company=env.c, name="Raw Materials")
    assert fg.pk != merch.pk and fg.pk != raw.pk
    assert fg.inventory_account_id == merch.inventory_account_id  # shares the FG/Merchandise line by design
    assert fg.inventory_account_id != raw.inventory_account_id


def test_rm_wip_fg_land_on_three_separate_accounts_through_a_manufacturing_cycle(eg):
    steel = Product.objects.create(company=eg.c, sku="RM-STEEL", name="Steel sheet", category=eg.raw)
    cabinet = Product.objects.create(company=eg.c, sku="FG-CAB", name="Cabinet", category=eg.fg)
    stock.receive(eg.c, steel, eg.wh, 100, 200, eg.d(3, 1), eg.cfo, counter_account=eg.A["320102"],
                 move_type=MoveType.OPENING)
    t = tb(eg)
    assert t["110302"] == D(20000)  # raw materials only -- WIP and finished goods are still empty
    assert t.get("110304", 0) == 0
    assert t.get("110301", 0) == 0

    wc = WorkCenter.objects.create(company=eg.c, code="ASM", name="Assembly", labour_rate=D(100),
                                   overhead_rate=D(50))
    bom = Bom.objects.create(company=eg.c, code="BOM-CAB", product=cabinet, quantity=1)
    BomComponent.objects.create(bom=bom, product=steel, quantity=D(2))
    BomOperation.objects.create(bom=bom, name="Assemble", work_center=wc, minutes=D(60))
    mo = ManufacturingOrder.objects.create(company=eg.c, product=cabinet, bom=bom, quantity=D(10),
                                           warehouse=eg.wh, planned_date=eg.d(3, 5))
    mrp.confirm(mo, eg.cfo)

    mrp.consume(mo, eg.accountant, on_date=eg.d(3, 5))  # 2 steel/unit x 10 units x 200 = 4000
    t = tb(eg)
    assert t["110302"] == D(20000 - 4000)
    assert t["110304"] == D(4000)
    assert t.get("110301", 0) == 0  # finished goods still untouched -- nothing produced yet

    op = mo.operations.get()
    mrp.record_operations(mo, eg.accountant, {op.pk: D(600)}, on_date=eg.d(3, 5))  # 600 min = 10 units x 60
    t = tb(eg)
    assert t["110302"] == D(16000)  # raw materials unaffected by conversion cost
    assert t["110304"] == D(4000 + 1000 + 500)  # + labour (600/60*100) + overhead (600/60*50)
    assert t.get("110301", 0) == 0

    mrp.produce(mo, eg.accountant, 10, finish=True, on_date=eg.d(3, 5))
    t = tb(eg)
    assert t["110302"] == D(16000)  # raw materials untouched by production
    assert t.get("110304", 0) == 0  # all WIP cleared into the finished unit
    assert t["110301"] == D(5500)  # the finished-goods account, distinct from both of the above

    mo.refresh_from_db()
    assert mo.product.category_id == eg.fg.pk
