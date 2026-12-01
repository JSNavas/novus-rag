import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo raiz: los tests viven en test/
"""Las escrituras de un ORM, leidas como codigo (V11.9.123).

Todo salio de UNA respuesta multi-proyecto de backoffice (gateway + ms-customer):

  1. COLUMNAS: se sacaban con `(\\w+)\\s*:` sobre el texto hasta la primera `}`.
     `exemptIva: data.exemptIva ? 1 : 0` publicaba la columna `1`, el string
     `'a:0:{}'` cerraba el objeto antes de tiempo (columnas `a` y `0`) y una
     propiedad abreviada (`{ clientId }`) no salia nunca.
  2. TABLA: un servicio NestJS escribe por un repositorio inyectado y la tabla
     vive en otro fichero (`@Entity`). Las 31 escrituras de ms-customer salian
     sin tabla; en orders, 5 de 40.
  3. OPERACION: toda `.update(`/`.save(` del cuerpo contaba, de quien fuera:
     delegar en otro servicio salia como escritura, `createQueryBuilder` era
     una "operacion" (un SELECT se publicaba como escritura) y el `create` de
     TypeORM, que solo arma la entidad, tambien.
  4. WHERE de una subconsulta con el `)` de fuera pegado.
  5. El indice de metodos del prompt tomaba palabras de la prosa ("arranque
     (main)") y la query las convertia en "metodos obligatorios".
"""
# novus_mcp PRIMERO: carga las claves del .zshrc al importarse.
import novus_mcp as m
import index_project as ip


# ============================================================
# 1. Columnas
# ============================================================

def test_ternario_no_es_columna_y_abreviada_si():
    src = """repo.insert({
        clientId,
        exemptIva: data.exemptIva ? 1 : 0,
        status: data.status,
    })"""
    assert ip._columnas_escritas(src) == ["clientId", "exemptIva", "status"]


def test_string_con_llaves_no_cierra_el_objeto():
    src = """repo.create({
        message: params.message,
        context: params.context ? phpSerialize(params.context) : 'a:0:{}',
        formatted: `[${fmt(now, 'yyyy-MM-dd')}] ${params.channel}`,
        clientId: params.clientId,
    })"""
    assert ip._columnas_escritas(src) == ["message", "context", "formatted", "clientId"]


def test_update_valores_segun_el_orm():
    # TypeORM: criterio y valores. Sequelize: valores y { where }. Knex: valores.
    assert ip._columnas_escritas("repo.update({ clientId }, { status: s })") == ["status"]
    assert ip._columnas_escritas("M.update({ a: 1, b }, { where: { id } })") == ["a", "b"]
    assert ip._columnas_escritas("knex('t').update({ a: 1 })") == ["a"]
    # EntityManager: la entidad delante.
    assert ip._columnas_escritas("manager.update(User, { id }, { name: n })") == ["name"]


def test_mongo_operadores_y_comentarios():
    src = "M.updateOne({ _id: id }, { $set: { name: n, 'x': 2 }, $inc: { hits: 1 } })"
    assert ip._columnas_escritas(src) == ["name", "x", "hits"]
    src = "repo.save({ a: 1, // it's, raro\n b: 2 /* c: 3 */ })"
    assert ip._columnas_escritas(src, comentarios=True) == ["a", "b"]


def test_lo_que_no_es_un_objeto_no_da_columnas():
    assert ip._columnas_escritas("cache.set(key, { a: 1 })") == []
    assert ip._columnas_escritas("repo.save(entity)") == []
    assert ip._columnas_escritas("repo.save({ ...dto, updatedAt: now })") == ["updatedAt"]


def test_supabase_usa_el_mismo_lector():
    _acc = ip._supabase_accesos("sb.from('t').update({ s: c ? 1 : 0, n }).eq('id', id)")
    assert _acc == [("update", "t", ["s", "n"], ["id = id"])]


# ============================================================
# 2-3. Tabla y operacion, sobre un proyecto NestJS de verdad (en tmp)
# ============================================================

_ENTIDADES = {
    "src/epy/epy.entity.ts": """
import { Entity, Column } from 'typeorm';
@Entity('epy_management')
export class EpyManagement { @Column() status: string; }
""",
    "src/log/log.entity.ts": """
import { Entity } from 'typeorm';
@Entity({ name: 'manage_log', schema: 'audit' })
@Index(['clientId'])
export class ManageLogEntity {}
""",
    "src/user/user-credit.entity.ts": """
import { Entity } from 'typeorm';
@Entity()
export class UserCredit {}
""",
    "src/team/team.entity.ts": """
import { Entity } from 'typeorm';
@Entity('fantasy_teams')
export class FantasyTeam {}
""",
    "src/user/app-user.repository.ts": """
import { Repository } from 'typeorm';
export class AppUserRepository extends Repository<UserCredit> {}
""",
    "src/collect/collect.repository.ts": """
import { InjectRepository } from '@nestjs/typeorm';
export class CollectRepository {
  constructor(@InjectRepository(FantasyTeam) private readonly repo: Repository<FantasyTeam>) {}
  async save(t) { return this.repo.save(t); }
}
""",
    "src/country/country.schema.ts": """
@Schema({ timestamps: true })
export class Country {}
""",
}

_SERVICIO = """
import { Injectable } from '@nestjs/common';
import { InjectRepository, InjectModel } from '@nestjs/typeorm';
import { Repository } from 'typeorm';

@Injectable()
export class EpyService {
  constructor(
    @InjectRepository(EpyManagement)
    private readonly epyRepository: Repository<EpyManagement>,
    private readonly appUserRepository: AppUserRepository,
    private readonly collectRepository: CollectRepository,
    private readonly recognitionService: RecognitionService,
    @InjectModel(Country.name) private readonly countryModel: Model<Country>,
  ) {}

  async upsertEpy(clientId: number, data: any): Promise<void> {
    await this.epyRepository.update({ clientId }, { status: data.status ? 1 : 0 });
  }

  async saveLog(manager: EntityManager): Promise<void> {
    const repo = manager.getRepository(ManageLogEntity);
    const log = repo.create({ message: 'x' });
    await repo.save(log);
  }

  async addCredits(manager: EntityManager): Promise<void> {
    let credits = await manager.findOne(UserCredit, { where: { id: 1 } });
    credits = manager.create(UserCredit, { balance: 0 });
    await manager.save(credits);
  }

  async buy(): Promise<void> {
    const u = this.appUserRepository.create({ name: 'n' });
    await this.appUserRepository.save(u);
  }

  async assignFormation(teamId: string): Promise<void> {
    const team = await this.fetchTeam(teamId);
    await this.dataSource.transaction(async (manager) => {
      await manager.save(team);
    });
  }

  private async fetchTeam(id: string): Promise<FantasyTeam | null> {
    return null;
  }

  async updateRecognition(): Promise<void> {
    await this.recognitionService.upsert(1, { a: 1 });
  }

  async listClients(): Promise<any> {
    return this.epyRepository.createQueryBuilder('e').where('e.status = 1').getMany();
  }

  async onlyBuild(): Promise<any> {
    return this.epyRepository.create({ status: 'x' });
  }

  async syncCountries(ops: any[]): Promise<void> {
    await this.countryModel.bulkWrite(ops);
  }

  async purge(): Promise<void> {
    await this.epyRepository.createQueryBuilder().delete().where('status = 0').execute();
  }
}
"""


def _db_del_servicio(tmp_path, monkeypatch):
    for _rel, _src in _ENTIDADES.items():
        _f = tmp_path / _rel
        _f.parent.mkdir(parents=True, exist_ok=True)
        _f.write_text(_src)
    _svc = tmp_path / "src/epy/epy.service.ts"
    _svc.write_text(_SERVICIO)
    monkeypatch.chdir(tmp_path)
    ip._ts_tablas_de_entidades.cache_clear()
    try:
        _r = ip.extract_all_chunks("src/epy/epy.service.ts", _SERVICIO, "typescript")
    finally:
        ip._ts_tablas_de_entidades.cache_clear()
    return {l.split()[1]: l for l in _r["db_impact"] if l.startswith("DB_IMPACT")}


def test_mapa_de_entidades(tmp_path, monkeypatch):
    for _rel, _src in _ENTIDADES.items():
        _f = tmp_path / _rel
        _f.parent.mkdir(parents=True, exist_ok=True)
        _f.write_text(_src)
    monkeypatch.chdir(tmp_path)
    ip._ts_tablas_de_entidades.cache_clear()
    try:
        _mapa = ip._ts_tablas_de_entidades()
    finally:
        ip._ts_tablas_de_entidades.cache_clear()
    assert _mapa["EpyManagement"] == "epy_management"
    assert _mapa["ManageLogEntity"] == "manage_log"       # objeto, con schema
    assert _mapa["UserCredit"] == "user_credit"           # @Entity() -> snake_case
    assert _mapa["AppUserRepository"] == "user_credit"    # extends Repository<X>
    assert _mapa["CollectRepository"] == "fantasy_teams"  # envoltorio de UN repo
    assert "Country" not in _mapa                          # Mongoose sin collection


def test_tabla_por_repositorio_inyectado(tmp_path, monkeypatch):
    db = _db_del_servicio(tmp_path, monkeypatch)
    assert "tables=[epy_management]" in db["upsertEpy"]
    assert "columns=[status]" in db["upsertEpy"]
    assert "tables=[manage_log]" in db["saveLog"]           # getRepository local
    assert "tables=[user_credit]" in db["addCredits"]       # manager.save(var)
    assert "tables=[user_credit]" in db["buy"]              # repositorio propio
    assert "tables=[fantasy_teams]" in db["assignFormation"]  # retorno del metodo


def test_operaciones_por_receptor(tmp_path, monkeypatch):
    db = _db_del_servicio(tmp_path, monkeypatch)
    # create de TypeORM no escribe: lo que escribe es el save.
    assert "ops=[save]" in db["buy"]
    assert "onlyBuild" not in db
    # Delegar en otro servicio no es escribir.
    assert "updateRecognition" not in db
    # Un SELECT por QueryBuilder no es una escritura; un DELETE si.
    assert "listClients" not in db
    assert "ops=[delete]" in db["purge"] and "tables=[epy_management]" in db["purge"]
    # Mongoose sin collection: el modelo, no una tabla inventada.
    assert "models=[Country]" in db["syncCountries"] and "tables=" not in db["syncCountries"]


# ============================================================
# 4. WHERE de una subconsulta
# ============================================================

def test_where_sin_el_parentesis_de_fuera():
    assert ip._hasta_parentesis_sin_abrir("client_id = c.Id)") == "client_id = c.Id"
    assert ip._hasta_parentesis_sin_abrir("a = (b) AND c IN (1, 2)") == "a = (b) AND c IN (1, 2)"
    src = ("async findMultiAccounts() { return this.ds.query(`SELECT * FROM users u "
           "LEFT JOIN ca ON ca.id = (SELECT MIN(id) FROM commercial_activity "
           "WHERE client_id = c.Id)`); }")
    _r = ip.extract_all_chunks("src/u.service.ts", "import { DataSource } from 'typeorm';\n"
                               "export class U {\n" + src + "\n}\n", "typescript")
    _lec = [l for l in _r["db_impact"] if l.startswith("DB_READ")]
    assert _lec and "WHERE=[client_id = c.Id]" in _lec[0]


# ============================================================
# 5. Indice de metodos del prompt
# ============================================================

def test_prosa_no_aporta_palabras_como_metodos():
    _chunks = [
        {"type": "architecture", "text": "Interceptor que controla escritura y arranque (main). "
                                        "Rutas legal-representatives (GET/PATCH) del customer (ms). "
                                        "Miembros: .commit(), startsAsJSON(), get_user(x), configuraciones"},
        {"type": "code", "text": "func main() { i.commit(); json.marshal(x); handleRequest (ctx) }"},
    ]
    _n = set(m._nombres_de_metodos(_chunks))
    assert {"commit", "startsAsJSON", "get_user", "marshal", "handleRequest"} <= _n
    # Whitespace before '(' is legal in a CODE call. Prose words remain noise.
    assert not ({"arranque", "representatives", "customer", "configuraciones"} & _n)


def test_indice_de_metodos_no_arrastra_lo_que_va_detras():
    _ctx = ("\n--- [CODE] PROYECTO: p | ARCHIVO: a.ts ---\nfoo()\n"
            "\n--- [METHOD INDEX] MÉTODOS EN CONTEXTO ---\ngetUser, saveLog\n"
            "\n--- [CODE INDEX] ÚNICOS MÉTODOS ---\ngetUser @ src/modules/customer/a.ts\n"
            "\n--- [DDL LITERAL] ESQUEMA ---\nCREATE TABLE customer (id int)\n")
    _t = m._tramo_indice_metodos(_ctx)
    assert "getUser, saveLog" in _t
    assert "CODE INDEX" not in _t and "customer" not in _t
    assert m._tramo_indice_metodos("sin indice") == ""
