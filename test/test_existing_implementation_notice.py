"""The planner must ask when a domain body already implements the task, instead of planning."""
import asyncio

import novus_mcp as M
import task_resolver as tr

TASK = ("Al comprar un consumible con créditos, el saldo del usuario debe descontarse y quedar "
        "registrado el movimiento. Si no hay saldo suficiente, la compra debe rechazarse sin descontar nada.")

BODY = """async purchaseConsumableWithCredits(userId: string, consumableType: string, quantity = 1) {
  const price = (await this.getConsumablePrice(consumableType)) * quantity;
  await this.userConsumableRepository.manager.transaction(async (manager) => {
    await this.creditsService.deductCredits(userId, price, `Purchase ${quantity}x`, manager);
    await this.addConsumable(userId, consumableType, quantity, manager);
  });
}"""


def _patch(monkeypatch, body):
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_language_output", lambda: "es")
    monkeypatch.setattr(tr, "resolver", lambda *a, **k: {"por_project": {"proj": {"cands": [
        {"name": "purchaseConsumableWithCredits",
         "path": "src/modules/consumables/services/consumables.service.ts", "score": 42}]}}})
    monkeypatch.setattr(tr, "cargar", lambda *a, **k: {"metodos": []})
    monkeypatch.setattr(tr, "definicion", lambda *a, **k: (29, body))


def test_already_implemented_domain_body_returns_the_question(monkeypatch):
    _patch(monkeypatch, BODY)
    out = asyncio.run(M._existing_implementation_notice("proj", TASK))
    assert out and "Posible implementación" in out
    assert "purchaseConsumableWithCredits" in out and "deductCredits" in out
    assert "¿Es esto lo que querías implementar" in out


def test_unrelated_body_does_not_block_the_guide(monkeypatch):
    _patch(monkeypatch, "async getProfile(userId: string) { return this.repo.findById(userId); }")
    assert asyncio.run(M._existing_implementation_notice("proj", TASK)) is None
