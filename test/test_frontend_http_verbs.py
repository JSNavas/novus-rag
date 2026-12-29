"""HTTP verb extraction for frontend API clients.

`fetchJson(path, options)` defaults to GET, but an options object with a literal
`method` must carry that verb. Unknown verbs (variable, spread, expression or a
non-literal options argument) must be reported as ALL, never invented as GET.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from index_project import _frontend_http_calls


def _calls(source):
    return _frontend_http_calls("src/api/orders.ts", source)


def _verbs_and_paths(source):
    return [(c["method"], c["path"]) for c in _calls(source)]


def test_delete_single_quotes():
    source = "export function del(id: number) { return fetchJson<void>(`/orders/${id}`, { method: 'DELETE' }); }\n"
    assert _verbs_and_paths(source) == [("DELETE", "/orders/{id}")]


def test_delete_double_quotes():
    source = 'export function del(id: number) { return fetchJson<void>(`/orders/${id}`, { method: "DELETE" }); }\n'
    assert _verbs_and_paths(source) == [("DELETE", "/orders/{id}")]


def test_post_and_patch():
    source = """
export function createOrder(body: Order) {
  return fetchJson<Order>('/orders', { method: 'POST', body: JSON.stringify(body) });
}
export function patchOrder(id: number, body: Partial<Order>) {
  return fetchJson<Order>(`/orders/${id}`, { method: "PATCH", body: JSON.stringify(body) });
}
"""
    assert _verbs_and_paths(source) == [
        ("POST", "/orders"),
        ("PATCH", "/orders/{id}"),
    ]


def test_multiline_options():
    source = """
export function del(id: number) {
  return fetchJson<void>(`/orders/${id}`, {
    headers: { 'Content-Type': 'application/json' },
    method: 'DELETE',
    body: JSON.stringify({ id }),
  });
}
"""
    assert _verbs_and_paths(source) == [("DELETE", "/orders/{id}")]


def test_nested_body_method_is_ignored():
    source = """
export function update(id: number) {
  return fetchJson<void>(`/orders/${id}`, {
    method: 'PATCH',
    body: JSON.stringify({ method: 'DELETE' }),
  });
}
export function onlyBody(id: number) {
  return fetchJson<void>(`/orders/${id}`, {
    body: JSON.stringify({ method: 'DELETE' }),
  });
}
"""
    assert _verbs_and_paths(source) == [
        ("PATCH", "/orders/{id}"),
        ("GET", "/orders/{id}"),
    ]


def test_method_text_in_strings_and_comments_is_ignored():
    source = """
export function one(id: number) {
  return fetchJson<void>(`/orders/${id}`, {
    // method: 'DELETE',
    /* method: "PATCH", */
    body: 'method: DELETE',
  });
}
"""
    assert _verbs_and_paths(source) == [("GET", "/orders/{id}")]


def test_two_consecutive_calls_do_not_bleed_verbs():
    source = """
export function first(id: number) {
  return fetchJson<void>(`/orders/${id}`, { method: 'DELETE' });
}
export function second(id: number) {
  return fetchJson<void>(`/orders/${id}`);
}
export function third(id: number) {
  return fetchJson<void>(`/orders/${id}`, { method: 'POST' });
}
"""
    assert _verbs_and_paths(source) == [
        ("DELETE", "/orders/{id}"),
        ("GET", "/orders/{id}"),
        ("POST", "/orders/{id}"),
    ]


def test_no_options_is_get():
    source = "export function list() { return fetchJson<Order[]>('/orders'); }\n"
    assert _verbs_and_paths(source) == [("GET", "/orders")]


def test_empty_options_object_is_get():
    source = "export function list() { return fetchJson<Order[]>('/orders', {}); }\n"
    assert _verbs_and_paths(source) == [("GET", "/orders")]


def test_variable_method_is_unknown():
    source = """
export function call(id: number, verb: string) {
  return fetchJson<void>(`/orders/${id}`, { method: verb });
}
export function shorthand(id: number, method: string) {
  return fetchJson<void>(`/orders/${id}`, { method });
}
export function expression(id: number) {
  return fetchJson<void>(`/orders/${id}`, { method: 'DE' + 'LETE' });
}
"""
    assert _verbs_and_paths(source) == [
        ("ALL", "/orders/{id}"),
        ("ALL", "/orders/{id}"),
        ("ALL", "/orders/{id}"),
    ]


def test_spread_and_variable_options_are_unknown():
    source = """
export function spread(id: number, opts: RequestInit) {
  return fetchJson<void>(`/orders/${id}`, { ...opts });
}
export function spreadWithMethod(id: number, opts: RequestInit) {
  return fetchJson<void>(`/orders/${id}`, { ...opts, method: 'DELETE' });
}
export function optionsVar(id: number, opts: RequestInit) {
  return fetchJson<void>(`/orders/${id}`, opts);
}
"""
    assert _verbs_and_paths(source) == [
        ("ALL", "/orders/{id}"),
        ("ALL", "/orders/{id}"),
        ("ALL", "/orders/{id}"),
    ]


def test_apifetcher_still_uses_explicit_verb():
    source = """
const ApiUrl = `${baseUrlUserManage}/users/api/v1/manage`;

export async function createRole(request: Request, payload: RolePayload) {
  return apiFetcher.post<Result>(`${ApiUrl}/roles`, payload, {
    remixRequest: request,
  });
}
export async function getRole(id: string) {
  return apiFetcher.get<Result>(`${ApiUrl}/roles/${id}`);
}
"""
    calls = _calls(source)
    assert [(c["method"], c["path"], c["caller"]) for c in calls] == [
        ("POST", "/users/api/v1/manage/roles", "createRole"),
        ("GET", "/users/api/v1/manage/roles/{id}", "getRole"),
    ]
