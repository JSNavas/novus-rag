"""Módulos hechos de `export const f = async () => {}` (V11.9.124).

En admin-frontend (Remix) ninguna función de ese estilo se indexaba:
el walk solo conocía declaraciones de función/método, y las constantes de
módulo daban un chunk que desactivaba el respaldo de "fichero entero". De
customers.api.server.ts (403 líneas, 28 funciones) solo quedaba `API_URL`, y el
proyecto entero tenía 0 llamadas HTTP indexadas: la base de la URL vive en una
constante (`${API_URL}/list`), y el path no empezaba por `/`.
"""
import novus_mcp  # noqa: F401  (carga claves antes que el indexador)
import index_project as ip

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


def test_funciones_flecha_de_modulo_son_metodos():
    r = ip.extract_all_chunks("app/services/customers.api.server.ts", SRC, "typescript")
    assert {"listClients", "getClientConfig", "helper"} <= set(r["symbols"])
    firmas = " ".join(r["contracts"])
    assert "listClients(params: TableParams = {}, request: Request) -> Promise<Res>" in firmas
    assert "getClientConfig(clientId: string | number, request: Request)" in firmas
    # El callback interno no es una función de módulo.
    assert "x" not in r["symbols"]


def test_base_de_url_en_constante_y_genericos():
    r = ip.extract_all_chunks("app/services/customers.api.server.ts", SRC, "typescript")
    cc = "\n".join(r["cross_calls"])
    assert "POST /customer/api/v1/manage/list FROM listClients" in cc
    assert "GET /customer/api/v1/manage/{id}/config FROM getClientConfig" in cc


def test_bases_encadenadas_y_host():
    b = ip._bases_url_del_fichero(
        "const API_URL = `${envs.baseUrlApiFlow}/customer/api`;\n"
        "const url = `${API_URL}/info/${id}`;\n"
        "const X = `${BASE_URL}/v1/a`;\nconst Y = `${foo}/no`;")
    assert b["API_URL"] == "/customer/api"
    assert b["url"] == "/customer/api/info/${id}"
    assert b["X"] == "/v1/a"
    assert "Y" not in b


def test_tests_hermanos_se_registran(tmp_path, monkeypatch):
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
