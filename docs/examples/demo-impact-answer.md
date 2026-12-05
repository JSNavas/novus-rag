Recorded answer from the isolated sample-shop validation (2026-12-05).
Question: If I change GET /orders and GET /orders/:id response fields, which Vue screens and API client files need review?

Citation check: OrderDetail.vue:14 starts the template block; rendering statements are lines 16–17.
This is recorded evidence, not a new live query or proof of exact statement-line precision.

Based on the indexed context, review these client-side files:

| Type | Path | Lines | Why |
|---|---|---:|---|
| API client | `src/api/orders.ts` | `12`, `16` | `src/api/orders.ts:12` defines `listOrders(): Promise<Order[]>` calling `/orders`; `src/api/orders.ts:16` defines `getOrder(id): Promise<Order>` calling `/orders/${id}`. This file also defines the local `Order` interface with `id`, `customerId`, `total`, `status`, `isPaid`, `createdAt`. |
| Vue screen | `src/views/orders/OrderList.vue` | `5` | `src/views/orders/OrderList.vue:5` declares `items` as `ref<Order[]>`. The indexed intent also says it imports `Order` from `../../api/orders`, calls `listOrders()` on mount, and renders links using `item.id`, but no line numbers are indexed for those references. |
| Vue screen | `src/views/orders/OrderDetail.vue` | `14` | `src/views/orders/OrderDetail.vue:14` renders `item.id` and the raw `{{ item }}` object. The indexed intent also says it calls `getOrder()` from `../../api/orders` and stores `Order | null`, but no line number is indexed for the fetch call. |

Context limits: the index does **not** provide an exact line number for the `Order` interface declaration in `src/api/orders.ts`, nor for the `listOrders()` / `getOrder()` calls inside the two Vue screens, so I’m not inferring those lines.

Also checked but not field-specific: `src/api/http-client.ts:3` is a generic `fetchJson<T>` that casts JSON as `T`; the indexed context shows no `Order` field-specific logic there.
