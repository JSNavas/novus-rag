"""Modules made of `export const f = async () => {}` (V11.9.124).

In admin-frontend (Remix) no function written this way was indexed: the walk
only knew about function/method declarations, and module constants produced a
chunk that disabled the "whole file" fallback. From customers.api.server.ts
(403 lines, 28 functions) only `API_URL` was left, and the whole project had 0
indexed HTTP calls: the base of the URL lives in a constant
(`${API_URL}/list`), and the path did not start with `/`.
"""
import index_project as ip
import novus_mcp  # noqa: F401  (loads keys before the indexer)

SRC = """
import { envs } from '~/infrastructure/envs';
const API_URL = `${envs.baseUrlApiFlow}/customer/api/v1/manage`;

export const listClients = async (params: TableParams = {}, request: Request): Promise<Res> => {
  const { data } = await apiFetcher.post<ResultsApi<Page<Client>>>(`${API_URL}/list`, { a: 1 });
  return data;
};

export const getClientConfig = async (clientId: string | number, request: Request) => {
  const { data } = await apiFetcher.get<ClientConfigResponse>(`${API_URL}/${clientId}/config`);
  return data;
};

function helper() { return [1].map((x) => x * 2); }
"""


def test_module_arrow_functions_are_methods():
    r = ip.extract_all_chunks("app/services/customers.api.server.ts", SRC, "typescript")
    assert {"listClients", "getClientConfig", "helper"} <= set(r["symbols"])
    signatures = " ".join(r["contracts"])
    assert "listClients(params: TableParams = {}, request: Request) -> Promise<Res>" in signatures
    assert "getClientConfig(clientId: string | number, request: Request)" in signatures
    # The inner callback is not a module function.
    assert "x" not in r["symbols"]


def test_url_base_in_a_constant_and_generics():
    r = ip.extract_all_chunks("app/services/customers.api.server.ts", SRC, "typescript")
    cc = "\n".join(r["cross_calls"])
    assert "POST /customer/api/v1/manage/list FROM listClients" in cc
    assert "GET /customer/api/v1/manage/{id}/config FROM getClientConfig" in cc


def test_chained_bases_and_host():
    b = ip._bases_url_del_fichero(
        "const API_URL = `${envs.baseUrlApiFlow}/customer/api`;\n"
        "const url = `${API_URL}/info/${id}`;\n"
        "const X = `${BASE_URL}/v1/a`;\nconst Y = `${foo}/no`;")
    assert b["API_URL"] == "/customer/api"
    assert b["url"] == "/customer/api/info/${id}"
    assert b["X"] == "/v1/a"
    assert "Y" not in b


def test_sibling_tests_are_registered(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src/m").mkdir(parents=True)
    (tmp_path / "src/m/market.service.ts").write_text("export class M {}")
    (tmp_path / "src/m/market.service.spec.ts").write_text(
        "describe('MarketService', () => { it('compra con descuento', () => {}); test(`vende`, () => {}); });")
    (tmp_path / "core").mkdir()
    (tmp_path / "core/audio.py").write_text("def analyze(): pass")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_audio.py").write_text("def test_bpm():\n    pass\nasync def test_decode():\n    pass\n")
    ts = ip._contrato_de_tests("src/m/market.service.ts")
    assert "src/m/market.service.spec.ts (3 casos)" in ts and "compra con descuento" in ts
    py = ip._contrato_de_tests("core/audio.py")
    assert "tests/test_audio.py (2 casos): test_bpm | test_decode" in py
    assert ip._contrato_de_tests("src/m/market.service.spec.ts") is None
