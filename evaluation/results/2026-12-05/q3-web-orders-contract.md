The web panel uses a shared HTTP client wrapper:

- The base URL is decided at `src/api/http-client.ts:1`:
  `const API_URL = import.meta.env.VITE_API_URL ?? 'http://localhost:3000';`
  The actual `VITE_API_URL` value is not in the indexed context, so the concrete configured URL cannot be confirmed; the fallback is `http://localhost:3000`.

- The orders list request is built at `src/api/orders.ts:12`:
  `return fetchJson<Order[]>('/orders');`

- The final `fetch` URL is assembled at `src/api/http-client.ts:3`:
  `fetch(`${API_URL}${path}`, ...)`

So, with no `VITE_API_URL` override, the orders list call reaches `http://localhost:3000/orders`; with an override, it reaches `${VITE_API_URL}/orders`.
