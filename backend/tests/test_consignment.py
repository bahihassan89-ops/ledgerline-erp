"""Item #25 -- FC's review (Section 6, AR/sales cycle): "Add: (a) goods held by customers or
agents (consignment): a customer-location stock with a statement reconciled periodically, and
revenue recognised only on sale." Already implemented (see Warehouse.is_consignment / the
consignment_receive/consignment_return/consignment_register functions below) but had no test
coverage -- this file closes that gap.

- 'out' warehouses: our own goods held at a partner's premises. Still owned by us, so the normal
  receive/issue/transfer/valuation machinery applies unchanged; selling from there is a plain
  sale (revenue recognised only then, matching the FC's ask).
- 'in' warehouses: a partner's goods held at our premises. We never own this stock, so it must
  never touch ProductValuation or post to the GL -- only consignment_receive/consignment_return
  (quantity-only) may touch it; ordinary receive()/issue()/transfer() refuse.
"""
from decimal import Decimal

import pytest

from apps.core.exceptions import BusinessError
from apps.inventory import services as stock
from apps.inventory.models import ConsignmentDirection, MoveType, ProductValuation, StockQuant, Warehouse

D = Decimal


def make_cons_warehouse(env, code, direction, partner=None):
    return Warehouse.objects.create(company=env.c, code=code, name=code, is_consignment=True,
                                    consignment_direction=direction, consignment_partner=partner or env.customer)


def receive_main(env, prod, qty, cost, day=1):
    return stock.receive(env.c, prod, env.wh, qty, cost, env.d(5, day), env.cfo, counter_account=env.A["320102"],
                         move_type=MoveType.OPENING)


def test_ordinary_receive_blocks_consignment_in_warehouse(env):
    cons_in = make_cons_warehouse(env, "CIN1", ConsignmentDirection.IN)
    with pytest.raises(BusinessError, match="holds goods on consignment that we don't own"):
        stock.receive(env.c, env.fifo_prod, cons_in, 5, 10, env.d(5, 1), env.cfo, counter_account=env.A["320102"])


def test_ordinary_transfer_blocks_consignment_in_destination(env):
    cons_in = make_cons_warehouse(env, "CIN2", ConsignmentDirection.IN)
    receive_main(env, env.fifo_prod, 10, 5)
    with pytest.raises(BusinessError, match="use consignment_receive instead of transfer"):
        stock.transfer(env.c, env.fifo_prod, env.wh, cons_in, 5, env.d(5, 2), env.cfo)


def test_transfer_into_consignment_out_warehouse_works_normally(env):
    cons_out = make_cons_warehouse(env, "COUT1", ConsignmentDirection.OUT, partner=env.customer)
    receive_main(env, env.fifo_prod, 10, D("5"))
    valuation_before = ProductValuation.objects.get(company=env.c, product=env.fifo_prod)

    stock.transfer(env.c, env.fifo_prod, env.wh, cons_out, 4, env.d(5, 2), env.cfo)

    assert StockQuant.objects.get(company=env.c, product=env.fifo_prod, warehouse=env.wh).quantity == D("6")
    assert StockQuant.objects.get(company=env.c, product=env.fifo_prod, warehouse=cons_out).quantity == D("4")
    # transfer() never touches valuation (it's company-wide, not per-warehouse) -- a consignment-out
    # warehouse is no exception, since we still own the stock.
    valuation_after = ProductValuation.objects.get(company=env.c, product=env.fifo_prod)
    assert valuation_after.quantity == valuation_before.quantity
    assert valuation_after.value == valuation_before.value


def test_consignment_receive_tracks_quantity_only_no_valuation_impact(env):
    cons_in = make_cons_warehouse(env, "CIN3", ConsignmentDirection.IN, partner=env.customer)
    receive_main(env, env.fifo_prod, 10, D("5"))  # unrelated owned stock, to prove it's untouched
    valuation_before = ProductValuation.objects.get(company=env.c, product=env.fifo_prod)

    move = stock.consignment_receive(env.c, env.fifo_prod, cons_in, 20, env.d(5, 3), env.cfo)

    assert move.move_type == MoveType.CONSIGN_IN
    assert move.partner_id == env.customer.pk  # defaulted from warehouse.consignment_partner
    assert StockQuant.objects.get(company=env.c, product=env.fifo_prod, warehouse=cons_in).quantity == D("20")
    valuation_after = ProductValuation.objects.get(company=env.c, product=env.fifo_prod)
    assert valuation_after.quantity == valuation_before.quantity
    assert valuation_after.value == valuation_before.value


def test_consignment_receive_rejects_non_consignment_or_wrong_direction_warehouse(env):
    with pytest.raises(BusinessError, match="is not set up as a 'in' consignment warehouse"):
        stock.consignment_receive(env.c, env.fifo_prod, env.wh, 5, env.d(5, 1), env.cfo)
    cons_out = make_cons_warehouse(env, "COUT2", ConsignmentDirection.OUT)
    with pytest.raises(BusinessError, match="is not set up as a 'in' consignment warehouse"):
        stock.consignment_receive(env.c, env.fifo_prod, cons_out, 5, env.d(5, 1), env.cfo)


def test_consignment_return_decrements_and_rejects_insufficient_stock(env):
    cons_in = make_cons_warehouse(env, "CIN4", ConsignmentDirection.IN, partner=env.customer)
    stock.consignment_receive(env.c, env.fifo_prod, cons_in, 10, env.d(5, 1), env.cfo)

    move = stock.consignment_return(env.c, env.fifo_prod, cons_in, 4, env.d(5, 5), env.cfo)
    assert move.move_type == MoveType.CONSIGN_OUT
    assert StockQuant.objects.get(company=env.c, product=env.fifo_prod, warehouse=cons_in).quantity == D("6")

    with pytest.raises(BusinessError, match="held on consignment at"):
        stock.consignment_return(env.c, env.fifo_prod, cons_in, 10, env.d(5, 6), env.cfo)


def test_consignment_register_lists_in_and_out_separately(env):
    cons_in = make_cons_warehouse(env, "CIN5", ConsignmentDirection.IN, partner=env.vendor)
    cons_out = make_cons_warehouse(env, "COUT3", ConsignmentDirection.OUT, partner=env.customer)
    receive_main(env, env.fifo_prod, 10, D("5"))
    stock.transfer(env.c, env.fifo_prod, env.wh, cons_out, 3, env.d(5, 2), env.cfo)
    stock.consignment_receive(env.c, env.avg_prod, cons_in, 7, env.d(5, 2), env.cfo)

    all_rows = stock.consignment_register(env.c)
    by_wh = {r["warehouse"]: r for r in all_rows}
    assert by_wh["COUT3"]["direction"] == "out" and by_wh["COUT3"]["quantity"] == "3.0000"
    assert by_wh["COUT3"]["partner"] == env.customer.name
    assert by_wh["CIN5"]["direction"] == "in" and by_wh["CIN5"]["quantity"] == "7.0000"
    assert by_wh["CIN5"]["partner"] == env.vendor.name

    only_in = stock.consignment_register(env.c, direction="in")
    assert {r["warehouse"] for r in only_in} == {"CIN5"}
    only_out = stock.consignment_register(env.c, direction="out")
    assert {r["warehouse"] for r in only_out} == {"COUT3"}


# ---------------------------------------------------------------- API

def test_api_consignment_receive_and_return(api, env):
    cons_in = make_cons_warehouse(env, "CIN6", ConsignmentDirection.IN, partner=env.customer)
    cl = api(env.accountant)

    r = cl.post("/api/stock-moves/consignment-receive/",
               {"product": env.fifo_prod.pk, "warehouse": cons_in.pk, "quantity": "15"}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["move_type"] == "consign_in"

    r2 = cl.post("/api/stock-moves/consignment-return/",
                {"product": env.fifo_prod.pk, "warehouse": cons_in.pk, "quantity": "5"}, format="json")
    assert r2.status_code == 201, r2.data
    assert StockQuant.objects.get(company=env.c, product=env.fifo_prod, warehouse=cons_in).quantity == D("10")


def test_clerk_cannot_consignment_receive(api, env):
    cons_in = make_cons_warehouse(env, "CIN7", ConsignmentDirection.IN, partner=env.customer)
    cl = api(env.clerk)
    r = cl.post("/api/stock-moves/consignment-receive/",
               {"product": env.fifo_prod.pk, "warehouse": cons_in.pk, "quantity": "1"}, format="json")
    assert r.status_code == 403
