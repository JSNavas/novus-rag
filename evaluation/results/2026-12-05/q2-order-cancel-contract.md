The endpoint is **`POST /orders/:id/cancel`**, handled by `cancel()` in `src/modules/orders/orders.controller.ts:42`, which calls `ordersService.cancelOrder(id)`.

The indexed context identifies the endpoint as `POST /orders/:id/cancel`, but it does **not** provide a separate line for the `@Post(':id/cancel')` decorator; the only indexed line for that endpoint is the handler at `src/modules/orders/orders.controller.ts:42`.

Cancellation is refused when the order is already shipped:

```ts
if (order.status === 'shipped') throw new BadRequestException('A shipped order cannot be cancelled');
```

— `src/modules/orders/orders.service.ts:54` (inside the `cancelOrder` block indexed from `src/modules/orders/orders.service.ts:52`).
