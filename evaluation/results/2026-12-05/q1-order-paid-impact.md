When payment succeeds, the order is marked paid and then an `order.paid` event is emitted.

- Direct state change: `OrdersRepository.markPaid` sets `isPaid: true` and `status: 'paid'` — `src/modules/orders/orders.repository.ts:34`.
- Triggering event: `this.events.emit('order.paid', { orderId, customerId, total })` — `src/modules/orders/orders.service.ts:49` (inside `markOrderPaid`, whose block starts at `src/modules/orders/orders.service.ts:44`).

The indexed context shows two listeners reacting to `order.paid`:

1. **Invoice creation**: `InvoicesService.createInvoiceForOrder` consumes `order.paid` and auto-creates the invoice with a generated `invoiceNumber` (`src/modules/invoices/invoices.service.ts`).  
   **Line caveat:** the context identifies the file and listener, but does **not** provide an exact `file:line` for this listener, so I cannot cite one without inventing it.

2. **Shipment preparation**: `ShipmentsService.prepareShipmentForPaidOrder` consumes `order.paid` and creates a shipment with `status: 'preparing'` and `carrier: 'pending'` — listener method shown at `src/modules/shipments/shipments.service.ts:50`.  
   **Line caveat:** the `@OnEvent` decorator line itself is not shown; line 50 is the listener method in the indexed snippet.

The business-rule summary confirms the same outcome: paying emits `order.paid`, the invoice is created, and the shipment is prepared — `docs/business-rules.md:3`. No other listeners are present in the indexed context.
