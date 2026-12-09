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


# ---------------------------------------------------------------- periodic reconciliation statement

def test_consignment_statement_in_direction_opening_received_sold_closing(env):
    cons_in = make_cons_warehouse(env, "CIN8", ConsignmentDirection.IN, partner=env.customer)
    stock.consignment_receive(env.c, env.fifo_prod, cons_in, 20, env.d(5, 1), env.cfo)  # before the window
    stock.consignment_return(env.c, env.fifo_prod, cons_in, 4, env.d(5, 5), env.cfo)    # before the window
    stock.consignment_receive(env.c, env.fifo_prod, cons_in, 10, env.d(5, 10), env.cfo)  # within the window
    stock.consignment_return(env.c, env.fifo_prod, cons_in, 6, env.d(5, 12), env.cfo)    # within the window

    rows = stock.consignment_statement(env.c, env.d(5, 8), env.d(5, 15))
    row = next(r for r in rows if r["warehouse"] == "CIN8")
    assert row["opening_qty"] == "16.0000"
    assert row["received_qty"] == "10.0000"
    assert row["returned_or_sold_qty"] == "6.0000"
    assert row["closing_qty"] == "20.0000"


def test_consignment_statement_out_direction_uses_ordinary_move_types(env):
    # 'out' warehouses never see CONSIGN_IN/CONSIGN_OUT -- they use the ordinary TRANSFER_IN/
    # TRANSFER_OUT move types, since we still own the stock. The statement has to tell inbound
    # from outbound via MoveType.INBOUND, not a hardcoded consignment move-type pair.
    cons_out = make_cons_warehouse(env, "COUT4", ConsignmentDirection.OUT, partner=env.customer)
    receive_main(env, env.fifo_prod, 10, D("5"))
    stock.transfer(env.c, env.fifo_prod, env.wh, cons_out, 6, env.d(5, 1), env.cfo)   # before: +6
    stock.transfer(env.c, env.fifo_prod, cons_out, env.wh, 2, env.d(5, 5), env.cfo)   # before: -2 (opening 4)
    stock.transfer(env.c, env.fifo_prod, env.wh, cons_out, 3, env.d(5, 10), env.cfo)  # within: +3
    stock.transfer(env.c, env.fifo_prod, cons_out, env.wh, 1, env.d(5, 12), env.cfo)  # within: -1

    rows = stock.consignment_statement(env.c, env.d(5, 8), env.d(5, 15), direction="out")
    row = next(r for r in rows if r["warehouse"] == "COUT4")
    assert row["opening_qty"] == "4.0000"
    assert row["received_qty"] == "3.0000"
    assert row["returned_or_sold_qty"] == "1.0000"
    assert row["closing_qty"] == "6.0000"


def test_consignment_statement_filters_by_direction_and_warehouse(env):
    cons_in = make_cons_warehouse(env, "CIN9", ConsignmentDirection.IN, partner=env.vendor)
    cons_out = make_cons_warehouse(env, "COUT5", ConsignmentDirection.OUT, partner=env.customer)
    receive_main(env, env.fifo_prod, 10, D("5"))
    stock.transfer(env.c, env.fifo_prod, env.wh, cons_out, 3, env.d(5, 1), env.cfo)
    stock.consignment_receive(env.c, env.avg_prod, cons_in, 7, env.d(5, 1), env.cfo)

    only_in = stock.consignment_statement(env.c, env.d(5, 1), env.d(5, 31), direction="in")
    assert {r["warehouse"] for r in only_in} == {"CIN9"}
    only_out = stock.consignment_statement(env.c, env.d(5, 1), env.d(5, 31), direction="out")
    assert {r["warehouse"] for r in only_out} == {"COUT5"}
    only_cin9 = stock.consignment_statement(env.c, env.d(5, 1), env.d(5, 31), warehouse=cons_in.pk)
    assert {r["warehouse"] for r in only_cin9} == {"CIN9"}


def test_consignment_statement_excludes_products_fully_cleared_before_the_window(env):
    cons_in = make_cons_warehouse(env, "CIN10", ConsignmentDirection.IN, partner=env.customer)
    stock.consignment_receive(env.c, env.fifo_prod, cons_in, 5, env.d(5, 1), env.cfo)
    stock.consignment_return(env.c, env.fifo_prod, cons_in, 5, env.d(5, 2), env.cfo)  # net 0 before the window

    rows = stock.consignment_statement(env.c, env.d(5, 10), env.d(5, 20))
    assert rows == []


def test_api_consignment_statement_report(api, env):
    cons_in = make_cons_warehouse(env, "CIN11", ConsignmentDirection.IN, partner=env.customer)
    stock.consignment_receive(env.c, env.fifo_prod, cons_in, 8, env.d(5, 1), env.cfo)

    r = api(env.cfo).get("/api/reports/consignment-statement/",
                        {"date_from": str(env.d(5, 1)), "date_to": str(env.d(5, 31))})
    assert r.status_code == 200
    row = next(x for x in r.data if x["warehouse"] == "CIN11")
    assert row["received_qty"] == "8.0000" and row["closing_qty"] == "8.0000"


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
