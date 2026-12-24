"""The planner asks only when a domain body demonstrably implements the task.

A partial candidate (the shipment status exists, the requested tracking number does not) must
never stop the guide: it becomes a non-blocking warning. Matching is by exact token, so `read`
does not match `already`, and the action is read from the task text even when `terminos()` drops
the word as a stopword (`update`, `view`, `ver`).
"""
import asyncio

import novus_mcp as M
import task_resolver as tr

PURCHASE_TASK = (
    "Al comprar un consumible con créditos, el saldo del usuario debe descontarse y quedar "
    "registrado el movimiento. Si no hay saldo suficiente, la compra debe rechazarse sin descontar nada."
)

PURCHASE_BODY = """async purchaseItemWithFunds(userId: string, itemType: string, quantity = 1) {
  const price = (await this.getItemPrice(itemType)) * quantity;
  await this.userItemRepository.manager.transaction(async (manager) => {
    await this.walletService.deductFunds(userId, price, `Purchase ${quantity}x`, manager);
    await this.addItem(userId, itemType, quantity, manager);
  });
}"""

FULL_PURCHASE_BODY = """async purchaseItemWithFunds(userId: string, itemType: string, quantity = 1) {
  const price = (await this.getItemPrice(itemType)) * quantity;
  await this.userItemRepository.manager.transaction(async (manager) => {
    await this.walletService.deductBalance(userId, price, manager);
    await this.addItem(userId, itemType, quantity, manager);
  });
}"""

SHIPMENT_BODY = """async showShipmentStatus(orderId: string) {
  const shipment = await this.shipmentsRepository.findByOrder(orderId);
  return { status: shipment.status };
}"""

FULL_SHIPMENT_BODY = """async showShipmentStatus(orderId: string) {
  const shipment = await this.shipmentsRepository.findByOrder(orderId);
  return { status: shipment.status, trackingNumber: shipment.trackingNumber };
}"""


def _patch(monkeypatch, body, name="purchaseItemWithFunds",
           path="src/modules/items/services/items.service.ts", language="es", score=42):
    monkeypatch.setattr(M, "_get_table", lambda: None)
    monkeypatch.setattr(M, "_language_output", lambda: language)
    monkeypatch.setattr(tr, "resolve_symbol", lambda *a, **k: {"por_project": {"proj": {"cands": [
        {"name": name, "path": path, "score": score}]}}})
    monkeypatch.setattr(tr, "load_state", lambda *a, **k: {"metodos": []})
    monkeypatch.setattr(tr, "definicion", lambda *a, **k: (29, body))


def _shipment(monkeypatch, body, language):
    _patch(monkeypatch, body, name="showShipmentStatus",
           path="src/modules/shipments/shipments.service.ts", language=language)


def _guide_heading():
    """The cached body is Spanish; the outer tool translates it to the configured language.

    Assert the real heading for the active language instead of a hardcoded
    Spanish one, so the same test passes in the EN and ES suites without hiding
    a translation regression.
    """
    return ("# Implementation guide" if M._language_output() == "en"
            else "# Guía de implementación")


# --- Full matches keep the blocking question ------------------------------------------------

def test_full_english_shipment_match_blocks(monkeypatch):
    _shipment(monkeypatch, FULL_SHIPMENT_BODY, "en")
    notice, warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Show shipment status and tracking number"))
    assert notice and "Possible existing implementation" in notice
    assert "showShipmentStatus" in notice and "trackingNumber" in notice
    assert "Limitation" in notice and "does not confirm" in notice
    assert warning is None


def test_full_spanish_shipment_match_blocks(monkeypatch):
    _shipment(monkeypatch, FULL_SHIPMENT_BODY, "es")
    notice, warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Mostrar el estado del envío y el número de seguimiento."))
    assert notice and "Posible implementación" in notice
    assert "showShipmentStatus" in notice and "trackingNumber" in notice
    assert "Limitación" in notice and "no confirma" in notice
    assert warning is None


def test_full_purchase_match_blocks(monkeypatch):
    _patch(monkeypatch, FULL_PURCHASE_BODY, language="en")
    notice, warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Purchase an item with the user's funds and deduct the balance."))
    assert notice and "Possible existing implementation" in notice
    assert "purchaseItemWithFunds" in notice and "deductBalance" in notice
    assert warning is None


def test_view_is_an_action_that_blocks_a_full_match(monkeypatch):
    _patch(monkeypatch, """async viewInvoiceDetail(invoiceId: string) {
  const invoice = await this.invoicesRepository.findById(invoiceId);
  return { invoice, paymentStatus: invoice.paymentStatus };
}""", name="viewInvoiceDetail", path="src/modules/invoices/invoices.service.ts")
    notice, _warning = asyncio.run(M._existing_implementation_scan(
        "proj", "View the invoice detail and its payment status"))
    assert notice and "viewInvoiceDetail" in notice


def test_stopword_verb_update_still_blocks_a_full_match(monkeypatch):
    _patch(monkeypatch, """async updateShipmentStatus(orderId: string, status: string) {
  return this.shipmentsRepository.update(orderId, { status });
}""", name="updateShipmentStatus", path="src/modules/shipments/shipments.service.ts")
    notice, _warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Update the shipment status"))
    assert notice and "updateShipmentStatus" in notice


def test_spanish_infinitive_update_still_blocks(monkeypatch):
    _patch(monkeypatch, """async updateShipmentStatus(orderId: string, status: string) {
  return this.shipmentsRepository.update(orderId, { status });
}""", name="updateShipmentStatus", path="src/modules/shipments/shipments.service.ts")
    notice, _warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Actualizar el estado del envío"))
    assert notice and "updateShipmentStatus" in notice


# --- Partial / superficial matches never block ----------------------------------------------

def test_english_partial_shipment_is_a_nonblocking_warning(monkeypatch):
    _shipment(monkeypatch, SHIPMENT_BODY, "en")
    notice, warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Show shipment status and tracking number"))
    assert notice is None
    assert warning and "showShipmentStatus" in warning
    assert "does not block the guide" in warning
    assert "`tracking`" in warning


def test_spanish_partial_shipment_is_a_nonblocking_warning(monkeypatch):
    _shipment(monkeypatch, SHIPMENT_BODY, "es")
    notice, warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Mostrar en el detalle del pedido el estado del envío y su número de seguimiento."))
    assert notice is None
    assert warning and "showShipmentStatus" in warning
    assert "no bloquea la guía" in warning


def test_long_spanish_purchase_without_the_rejection_is_advisory(monkeypatch):
    """The candidate deducts but never rejects an insufficient balance: not the whole task."""
    _patch(monkeypatch, PURCHASE_BODY)
    notice, warning = asyncio.run(M._existing_implementation_scan("proj", PURCHASE_TASK))
    assert notice is None
    assert warning and "purchaseItemWithFunds" in warning
    assert "no bloquea la guía" in warning


def test_unrelated_body_does_not_block_the_guide(monkeypatch):
    _patch(monkeypatch, "async getProfile(userId: string) { return this.repo.findById(userId); }",
           name="getProfile", path="src/modules/users/users.service.ts")
    assert asyncio.run(M._existing_implementation_notice("proj", PURCHASE_TASK)) is None


# --- Opposite actions: a candidate doing the reverse must never block ------------------------

REJECT_REFUND_BODY = """async rejectRefundRequestCustomer(customerId: string, refundId: string) {
  const refund = await this.refundsRepository.findById(refundId);
  await this.refundsRepository.update(refundId, { status: 'rejected' });
  return { refund, customerId };
}"""

CHARGE_INVOICE_BODY = """async chargeCustomerInvoice(customerId: string, invoiceId: string) {
  const invoice = await this.invoicesRepository.findById(invoiceId);
  await this.paymentsRepository.insert({ invoiceId, charge: invoice.total });
  return invoice;
}"""

SEND_NOTIFICATION_BODY = """async sendNotificationUserShipment(userId: string, shipmentId: string) {
  const shipment = await this.shipmentsRepository.findById(shipmentId);
  await this.notificationsRepository.insert({ userId, notification: shipment.status });
  return shipment;
}"""

OPPOSITE_CASES = [
    ("en", "Approve the refund request for the customer", "rejectRefundRequestCustomer",
     "src/modules/refunds/refunds.service.ts", REJECT_REFUND_BODY),
    ("en", "Refund the charge for the customer invoice", "chargeCustomerInvoice",
     "src/modules/invoices/invoices.service.ts", CHARGE_INVOICE_BODY),
    ("en", "Receive the notification for the user shipment", "sendNotificationUserShipment",
     "src/modules/shipments/shipments.service.ts", SEND_NOTIFICATION_BODY),
    ("es", "Aprobar la solicitud de reembolso del cliente", "rejectRefundRequestCustomer",
     "src/modules/refunds/refunds.service.ts", REJECT_REFUND_BODY),
    ("es", "Reembolsar el cargo de la factura del cliente", "chargeCustomerInvoice",
     "src/modules/invoices/invoices.service.ts", CHARGE_INVOICE_BODY),
    ("es", "Recibir la notificación del envío del usuario", "sendNotificationUserShipment",
     "src/modules/shipments/shipments.service.ts", SEND_NOTIFICATION_BODY),
]


def test_opposite_actions_never_block(monkeypatch):
    for language, task, name, path, body in OPPOSITE_CASES:
        _patch(monkeypatch, body, name=name, path=path, language=language)
        notice, _warning = asyncio.run(M._existing_implementation_scan("proj", task))
        assert notice is None, f"{task!r} must not be reported as implemented by {name}"


def test_opposite_actions_are_separate_families():
    for left, right in (("approve", "reject"), ("refund", "charge"),
                        ("send", "receive"), ("open", "close"),
                        ("crear", "eliminar"), ("aprobar", "rechazar")):
        assert not (M._impl_action_families(left) & M._impl_action_families(right))


def test_main_action_ignores_object_nouns_that_are_actions():
    assert M._impl_main_action("Approve the refund request for the customer") == "approve"
    assert M._impl_main_action("Refund the charge for the customer invoice") == "refund"
    assert M._impl_main_action("Receive the notification for the user shipment") == "receive"
    assert M._impl_main_action("Mostrar el estado del envío") == "read"
    assert M._impl_main_action("Actualizar el estado del envío") == "update"


def test_task_with_no_action_does_not_block(monkeypatch):
    _patch(monkeypatch, REJECT_REFUND_BODY, name="rejectRefundRequestCustomer",
           path="src/modules/refunds/refunds.service.ts", language="en")
    notice, warning = asyncio.run(M._existing_implementation_scan("proj", "Customer refund details"))
    assert notice is None
    assert warning is None


# --- Exact-token matching: no substring false positives --------------------------------------

def test_read_inside_already_is_not_an_action_match(monkeypatch):
    _patch(monkeypatch, """async alreadyPaidInvoice(invoiceId: string) {
  const invoice = await this.invoicesRepository.findById(invoiceId);
  return invoice.status === 'paid';
}""", name="alreadyPaidInvoice", path="src/modules/invoices/invoices.service.ts",
        language="en")
    notice, warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Read the invoice status"))
    assert notice is None
    assert warning is None


def test_already_read_identifier_in_the_body_does_not_lend_its_action(monkeypatch):
    _patch(monkeypatch, """async invoiceStatus(invoiceId: string) {
  const alreadyRead = this.cache.get(invoiceId);
  return alreadyRead ? alreadyRead.status : null;
}""", name="invoiceStatus", path="src/modules/invoices/invoices.service.ts", language="en")
    notice, _warning = asyncio.run(M._existing_implementation_scan(
        "proj", "Read the invoice status"))
    assert notice is None


# --- Cache and executor paths ----------------------------------------------------------------

def _cache_hit(monkeypatch, weak):
    async def _scan(project, task):
        return None, weak

    async def _memory(projects, text):
        return ""

    monkeypatch.setattr(M, "_existing_implementation_scan", _scan)
    monkeypatch.setattr(M, "_task_memory", _memory)
    monkeypatch.setattr(M, "_read_guide_cache", lambda key: {
        "cuerpo": "# Guía de implementación — proj\n\n<<NOVUS_MEMORIA>>texto<<NOVUS_ESTADO>>",
        "estado": "listo",
        "rutas": [],
    })
    monkeypatch.setattr(M, "_record_telemetry", lambda *a, **k: None)
    monkeypatch.setattr(M, "_guide_freshness", lambda project: "")


def test_cached_guide_still_carries_the_nonblocking_warning(monkeypatch):
    weak = "⚠️ **Warning — related code exists, but this does not block the guide.**\n\n"
    _cache_hit(monkeypatch, weak)
    out = asyncio.run(M.analyze_implementation_task(
        "Show the shipment status and its tracking number.", ["proj"]))
    assert weak in out
    assert _guide_heading() in out


def test_preflight_evidence_appears_for_any_task_without_role_bypass(monkeypatch):
    evidence = "📌 Evidencia de preflight: implementación existente en src/x.ts:10.\n\n"
    weak = "⚠️ **Warning — related code exists, but this does not block the guide.**\n\n"
    _cache_hit(monkeypatch, weak)
    calls = []

    async def _scan(project, task):
        calls.append((project, task))
        return evidence, weak

    monkeypatch.setattr(M, "_existing_implementation_scan", _scan)
    task = "Implement the shipment status and its tracking number."
    out = asyncio.run(M.analyze_implementation_task(task, ["proj"]))
    assert calls == [("proj", task)]
    assert evidence in out
    assert weak in out
    assert _guide_heading() in out
