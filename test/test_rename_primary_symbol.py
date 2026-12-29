"""A literally named field being renamed/removed/retyped points to its declaration.

Hermetic reproduction, same style as ``test_alias_calificador.py``: all index
state is mocked via ``tr.load_state``; no bench file, DB or LLM is read.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import task_resolver as tr

ENTITY = "src/modules/orders/order.entity.ts"
DTO = "src/modules/orders/dto/update-order.dto.ts"
REFUND = "src/modules/refunds/refund.entity.ts"
SERVICE = "src/modules/orders/orders.service.ts"

BODIES = {
    ENTITY: (
        "import { Column, Entity, PrimaryGeneratedColumn } from 'typeorm';\n\n"
        "@Entity('orders')\n"
        "export class Order {\n"
        "  @PrimaryGeneratedColumn()\n"
        "  id!: number;\n\n"
        "  @Column({ name: 'customer_id' })\n"
        "  customerId!: number;\n\n"
        "  @Column({ name: 'is_paid' })\n"
        "  isPaid!: boolean;\n\n"
        "  @Column({ name: 'status' })\n"
        "  status!: string;\n"
        "}\n"
    ),
    DTO: (
        "import { IsBoolean } from 'class-validator';\n\n"
        "export class UpdateOrderDto {\n"
        "  @IsBoolean()\n"
        "  isPaid!: boolean;\n"
        "}\n"
    ),
    REFUND: (
        "import { Column, Entity, PrimaryGeneratedColumn } from 'typeorm';\n\n"
        "@Entity('refunds')\n"
        "export class Refund {\n"
        "  @PrimaryGeneratedColumn()\n"
        "  id!: number;\n\n"
        "  @Column({ name: 'is_paid' })\n"
        "  isPaid!: boolean;\n"
        "}\n"
    ),
    SERVICE: (
        "export class OrdersService {\n"
        "  async markOrderPaid(id: number) {\n"
        "    const order = await this.repo.findOne(id);\n"
        "    order.isPaid = true;\n"
        "    return this.repo.save(order);\n"
        "  }\n\n"
        "  async listOrders() {\n"
        "    return this.repo.find();\n"
        "  }\n"
        "}\n"
    ),
}


def _state():
    return {
        "project": "demo-orders",
        "codigo": [{"path": p, "body": b, "line": 1} for p, b in BODIES.items()],
        "metodos": [
            {"name": "markOrderPaid", "cls": "OrdersService", "params": "id: number",
             "ret": "", "path": SERVICE},
            {"name": "listOrders", "cls": "OrdersService", "params": "",
             "ret": "", "path": SERVICE},
        ],
        "bd": [], "rutas": [], "cruces": [], "conv": "", "vacio": False,
        "tests": {}, "ctor": {}, "eventos": [],
    }


@pytest.fixture
def mocked(monkeypatch):
    state = _state()
    monkeypatch.setattr(tr, "load_state", lambda table, project: state)
    tr._ALIAS_CACHE.clear()
    yield state
    tr._ALIAS_CACHE.clear()


def _cands(task):
    res = tr.resolve_symbol(None, ["demo-orders"], task)
    return res["por_project"]["demo-orders"]["cands"]


TASK_EN = "Rename the isPaid field of orders to paid"
TASK_ES = "Renombra el campo isPaid de los pedidos a paid"
TASK_REFUNDS = "Rename the isPaid field of refunds to paid"


def test_en_rename_primary_is_entity_declaration(mocked):
    cands = _cands(TASK_EN)
    assert cands[0]["path"] == ENTITY, cands[:4]
    assert cands[0]["name"] == "Order", cands[:4]
    # The method that uses the field stays as a secondary candidate.
    assert any(c["name"] == "markOrderPaid" and c["path"] == SERVICE for c in cands[1:]), cands
    assert tr.definicion(mocked, cands[0]["name"], cands[0]["path"])[0]


def test_es_rename_primary_is_entity_declaration(mocked):
    cands = _cands(TASK_ES)
    assert cands[0]["path"] == ENTITY, cands[:4]
    assert cands[0]["name"] == "Order", cands[:4]
    assert any(c["name"] == "markOrderPaid" for c in cands[1:]), cands


def test_entity_declaration_precedes_dto(mocked):
    cands = _cands(TASK_EN)
    paths = [(c["name"], c["path"]) for c in cands]
    entity_i = next(i for i, x in enumerate(paths) if x == ("Order", ENTITY))
    dto_i = next(i for i, x in enumerate(paths) if x == ("UpdateOrderDto", DTO))
    assert entity_i < dto_i, paths[:5]


def test_named_entity_leaves_the_other_entity_out(mocked):
    order = _cands(TASK_EN)
    assert order[0]["name"] == "Order" and order[0]["path"] == ENTITY
    # The task names one entity: the same field on another one is not a candidate.
    assert "Refund" not in [c["name"] for c in order]
    tr._ALIAS_CACHE.clear()
    refund = _cands(TASK_REFUNDS)
    assert refund[0]["name"] == "Refund" and refund[0]["path"] == REFUND, refund[:4]
    assert "Order" not in [c["name"] for c in refund]


def test_snake_case_column_name_reaches_entity_declaration(mocked):
    cands = _cands("Rename the is_paid column of orders to paid")
    assert cands[0]["name"] == "Order" and cands[0]["path"] == ENTITY, cands[:4]


def test_method_rename_unchanged(mocked):
    cands = _cands("Rename markOrderPaid to markPaid")
    assert cands[0]["name"] == "markOrderPaid", cands[:4]
    assert cands[0]["path"] == SERVICE, cands[:4]
    assert not any("declaración del campo" in (c.get("via") or "") for c in cands)


def test_task_without_existing_field_unchanged(mocked):
    # Baseline captured before the change: the same two method candidates, same scores.
    cands = _cands("Add priority to orders")
    assert [(c["name"], c["path"], c["score"]) for c in cands] == [
        ("markOrderPaid", SERVICE, 4.9),
        ("listOrders", SERVICE, 4.9),
    ], cands
    missing = _cands("Rename the missingField field of orders to level")
    assert [(c["name"], c["path"], c["score"]) for c in missing] == [
        ("markOrderPaid", SERVICE, 4.9),
        ("listOrders", SERVICE, 4.9),
    ], missing
