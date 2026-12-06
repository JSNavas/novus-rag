"""The planner must ask when a domain body already implements the task, instead of planning."""
import asyncio

import novus_mcp as M
import task_resolver as tr

TASK = ("Al comprar un consumible con créditos, el saldo del usuario debe descontarse y quedar "
        "registrado el movimiento. Si no hay saldo suficiente, la compra debe rechazarse sin descontar nada.")

BODY = """async purchaseItemWithFunds(userId: string, itemType: string, quantity = 1) {
  const price = (await this.getItemPrice(itemType)) * quantity;
  await this.userItemRepository.manager.transaction(async (manager) => {
    await this.walletService.deductFunds(userId, price, `Purchase ${quantity}x`, manager);
    await this.addItem(userId, itemType, quantity, manager);
  });
}"""


def _patch(monkeypatch, body):
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_language_output", lambda: "es")
    monkeypatch.setattr(tr, "resolve_symbol", lambda *a, **k: {"por_project": {"proj": {"cands": [
        {"name": "purchaseItemWithFunds",
         "path": "src/modules/items/services/items.service.ts", "score": 42}]}}})
    monkeypatch.setattr(tr, "load_state", lambda *a, **k: {"metodos": []})
    monkeypatch.setattr(tr, "definicion", lambda *a, **k: (29, body))


def test_already_implemented_domain_body_returns_the_question(monkeypatch):
    _patch(monkeypatch, BODY)
    out = asyncio.run(M._existing_implementation_notice("proj", TASK))
    assert out and "Posible implementación" in out
    assert "purchaseItemWithFunds" in out and "deductFunds" in out
    assert "¿Es esto lo que querías implementar" in out


def test_unrelated_body_does_not_block_the_guide(monkeypatch):
    _patch(monkeypatch, "async getProfile(userId: string) { return this.repo.findById(userId); }")
    assert asyncio.run(M._existing_implementation_notice("proj", TASK)) is None
