import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repo root: the tests live in test/
"""ORM writes, read as code (V11.9.123).

Everything came from ONE multi-project answer from admin (gateway + ms-customer):

  1. COLUMNS: they were pulled with `(\\w+)\\s*:` over the text up to the first `}`.
     `exemptIva: data.exemptIva ? 1 : 0` published the column `1`, the string
     `'a:0:{}'` closed the object early (columns `a` and `0`) and a shorthand
     property (`{ clientId }`) never came out.
  2. TABLE: a NestJS service writes through an injected repository and the table
     lives in another file (`@Entity`). The 31 ms-customer writes came out
     without a table; in orders, 5 of 40.
  3. OPERATION: every `.update(`/`.save(` in the body counted, whoever it
     belonged to: delegating to another service came out as a write,
     `createQueryBuilder` was an "operation" (a SELECT published as a write) and
     TypeORM's `create`, which only builds the entity, too.
  4. WHERE of a subquery with the outer `)` stuck to it.
  5. The prompt's method index took words from the prose ("arranque (main)")
     and the query turned them into "required methods".
"""
# Both read their configuration at import time; this block stays sorted.
import index_project as ip
import novus_mcp as m

# ============================================================
# 1. Columns
# ============================================================

def test_ternary_is_not_a_column_and_shorthand_is():
    src = """repo.insert({
        clientId,
        exemptIva: data.exemptIva ? 1 : 0,
        status: data.status,
    })"""
    assert ip._written_columns(src) == ["clientId", "exemptIva", "status"]


def test_string_with_braces_does_not_close_the_object():
    src = """repo.create({
        message: params.message,
        context: params.context ? phpSerialize(params.context) : 'a:0:{}',
        formatted: `[${fmt(now, 'yyyy-MM-dd')}] ${params.channel}`,
        clientId: params.clientId,
    })"""
    assert ip._written_columns(src) == ["message", "context", "formatted", "clientId"]


def test_update_values_depend_on_the_orm():
    # TypeORM: criteria and values. Sequelize: values and { where }. Knex: values.
    assert ip._written_columns("repo.update({ clientId }, { status: s })") == ["status"]
    assert ip._written_columns("M.update({ a: 1, b }, { where: { id } })") == ["a", "b"]
    assert ip._written_columns("knex('t').update({ a: 1 })") == ["a"]
    # EntityManager: the entity comes first.
    assert ip._written_columns("manager.update(User, { id }, { name: n })") == ["name"]


def test_mongo_operators_and_comments():
    src = "M.updateOne({ _id: id }, { $set: { name: n, 'x': 2 }, $inc: { hits: 1 } })"
    assert ip._written_columns(src) == ["name", "x", "hits"]
    src = "repo.save({ a: 1, // it's, raro\n b: 2 /* c: 3 */ })"
    assert ip._written_columns(src, comentarios=True) == ["a", "b"]


def test_what_is_not_an_object_gives_no_columns():
    assert ip._written_columns("cache.set(key, { a: 1 })") == []
    assert ip._written_columns("repo.save(entity)") == []
    assert ip._written_columns("repo.save({ ...dto, updatedAt: now })") == ["updatedAt"]


def test_supabase_uses_the_same_reader():
    _acc = ip._supabase_accesos("sb.from('t').update({ s: c ? 1 : 0, n }).eq('id', id)")
    assert _acc == [("update", "t", ["s", "n"], ["id = id"])]


# ============================================================
# 2-3. Table and operation, on a real NestJS project (in tmp)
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
    "src/user/user-wallet.entity.ts": """
import { Entity } from 'typeorm';
@Entity()
export class UserWallet {}
""",
    "src/team/team.entity.ts": """
import { Entity } from 'typeorm';
@Entity('fantasy_teams')
export class FantasyTeam {}
""",
    "src/user/app-user.repository.ts": """
import { Repository } from 'typeorm';
export class AppUserRepository extends Repository<UserWallet> {}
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

  async addWallet(manager: EntityManager): Promise<void> {
    let wallet = await manager.findOne(UserWallet, { where: { id: 1 } });
    wallet = manager.create(UserWallet, { balance: 0 });
    await manager.save(wallet);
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


def _service_db(tmp_path, monkeypatch):
    for _rel, _src in _ENTIDADES.items():
        _f = tmp_path / _rel
        _f.parent.mkdir(parents=True, exist_ok=True)
        _f.write_text(_src)
    _svc = tmp_path / "src/epy/epy.service.ts"
    _svc.write_text(_SERVICIO)
    monkeypatch.chdir(tmp_path)
    ip._entity_table_timestamps.cache_clear()
    try:
        _r = ip.extract_all_chunks("src/epy/epy.service.ts", _SERVICIO, "typescript")
    finally:
        ip._entity_table_timestamps.cache_clear()
    return {l.split()[1]: l for l in _r["db_impact"] if l.startswith("DB_IMPACT")}


def test_entity_map(tmp_path, monkeypatch):
    for _rel, _src in _ENTIDADES.items():
        _f = tmp_path / _rel
        _f.parent.mkdir(parents=True, exist_ok=True)
        _f.write_text(_src)
    monkeypatch.chdir(tmp_path)
    ip._entity_table_timestamps.cache_clear()
    try:
        _map = ip._entity_table_timestamps()
    finally:
        ip._entity_table_timestamps.cache_clear()
    assert _map["EpyManagement"] == "epy_management"
    assert _map["ManageLogEntity"] == "manage_log"       # object, with schema
    assert _map["UserWallet"] == "user_wallet"           # @Entity() -> snake_case
    assert _map["AppUserRepository"] == "user_wallet"    # extends Repository<X>
    assert _map["CollectRepository"] == "fantasy_teams"  # wrapper of ONE repo
    assert "Country" not in _map                          # Mongoose without collection


def test_table_through_injected_repository(tmp_path, monkeypatch):
    db = _service_db(tmp_path, monkeypatch)
    assert "tables=[epy_management]" in db["upsertEpy"]
    assert "columns=[status]" in db["upsertEpy"]
    assert "tables=[manage_log]" in db["saveLog"]           # local getRepository
    assert "tables=[user_wallet]" in db["addWallet"]       # manager.save(var)
    assert "tables=[user_wallet]" in db["buy"]              # own repository
    assert "tables=[fantasy_teams]" in db["assignFormation"]  # method return


def test_operations_by_receiver(tmp_path, monkeypatch):
    db = _service_db(tmp_path, monkeypatch)
    # TypeORM's create does not write: what writes is save.
    assert "ops=[save]" in db["buy"]
    assert "onlyBuild" not in db
    # Delegating to another service is not writing.
    assert "updateRecognition" not in db
    # A SELECT through QueryBuilder is not a write; a DELETE is.
    assert "listClients" not in db
    assert "ops=[delete]" in db["purge"] and "tables=[epy_management]" in db["purge"]
    # Mongoose without collection: the model, not an invented table.
    assert "models=[Country]" in db["syncCountries"] and "tables=" not in db["syncCountries"]


# ============================================================
# 4. WHERE of a subquery
# ============================================================

def test_where_without_the_outer_parenthesis():
    assert ip._hasta_parentesis_sin_abrir("client_id = c.Id)") == "client_id = c.Id"
    assert ip._hasta_parentesis_sin_abrir("a = (b) AND c IN (1, 2)") == "a = (b) AND c IN (1, 2)"
    src = ("async findMultiAccounts() { return this.ds.query(`SELECT * FROM users u "
           "LEFT JOIN ca ON ca.id = (SELECT MIN(id) FROM commercial_activity "
           "WHERE client_id = c.Id)`); }")
    _r = ip.extract_all_chunks("src/u.service.ts", "import { DataSource } from 'typeorm';\n"
                               "export class U {\n" + src + "\n}\n", "typescript")
    _reads = [l for l in _r["db_impact"] if l.startswith("DB_READ")]
    assert _reads and "WHERE=[client_id = c.Id]" in _reads[0]


# ============================================================
# 5. The prompt's method index
# ============================================================

def test_prose_does_not_supply_words_as_methods():
    _chunks = [
        {"type": "architecture", "text": "Interceptor que controla escritura y arranque (main). "
                                        "Rutas legal-representatives (GET/PATCH) del customer (ms). "
                                        "Miembros: .commit(), startsAsJSON(), get_user(x), configuraciones"},
        {"type": "code", "text": "func main() { i.commit(); json.marshal(x); handleRequest (ctx) }"},
    ]
    _n = set(m._method_names(_chunks))
    assert {"commit", "startsAsJSON", "get_user", "marshal", "handleRequest"} <= _n
    # Whitespace before '(' is legal in a CODE call. Prose words remain noise.
    assert not ({"arranque", "representatives", "customer", "configuraciones"} & _n)


def test_method_index_does_not_drag_what_follows():
    _ctx = ("\n--- [CODE] PROYECTO: p | ARCHIVO: a.ts ---\nfoo()\n"
            "\n--- [METHOD INDEX] MÉTODOS EN CONTEXTO ---\ngetUser, saveLog\n"
            "\n--- [CODE INDEX] ÚNICOS MÉTODOS ---\ngetUser @ src/modules/customer/a.ts\n"
            "\n--- [DDL LITERAL] ESQUEMA ---\nCREATE TABLE customer (id int)\n")
    _t = m._method_index_section(_ctx)
    assert "getUser, saveLog" in _t
    assert "CODE INDEX" not in _t and "customer" not in _t
    assert m._method_index_section("sin indice") == ""


# ============================================================
# Django ORM writes
# ============================================================

def test_django_create_columns():
    assert ip._written_columns("User.objects.create(username=u, email=e)") == ["username", "email"]


def test_django_update_after_filter():
    src = 'Order.objects.filter(pk=1, active=True).update(status="paid", total=t)'
    assert ip._written_columns(src) == ["status", "total"]


def test_django_get_or_create_includes_defaults():
    # `defaults` holds fields written on create, so its keys are columns too.
    src = "Tag.objects.get_or_create(name=n, defaults={'color': c})"
    assert ip._written_columns(src) == ["name", "color"]


def test_django_bulk_create_reads_first_instance():
    src = "User.objects.bulk_create([User(name=a, age=1), User(name=b, age=2)], batch_size=10)"
    assert ip._written_columns(src) == ["name", "age"]


def test_django_comparison_is_not_a_column():
    assert ip._written_columns("User.objects.update(active=a == b)") == ["active"]



# ============================================================
# 6. Django ORM writes (PR #8 — Venkatnvs)
# ============================================================

def test_django_manager_writes_expose_columns():
    # The five verbs that reach db_impact, with their field names.
    assert ip._written_columns("User.objects.create(name=x, active=True)") == ["name", "active"]
    assert ip._written_columns("User.objects.update(name=x)") == ["name"]
    assert ip._written_columns("User.objects.get_or_create(name=x)") == ["name"]
    assert ip._written_columns(
        'User.objects.update_or_create(name=x, defaults={"email": e})') == ["name", "email"]
    assert ip._written_columns(
        "User.objects.bulk_create([User(name=x, email=e) for x in xs])") == ["name", "email"]
    # `.save()` writes the fields named in update_fields.
    assert ip._written_columns('u.save(update_fields=["name", "email"])') == ["name", "email"]


def test_django_ops_filter_is_per_call_not_per_column_list():
    _src = "User.objects.create(name=a); User.objects.update(status=b)"
    # A `create` filter must not let the neighbouring `.update()` column in.
    assert ip._written_columns(_src, ops=("create",)) == ["name"]
    assert ip._written_columns(_src, ops=("update",)) == ["status"]
    # The raw Django verb keeps its own columns (the PR's review found this
    # was the case that silently disappeared).
    assert ip._written_columns("User.objects.get_or_create(name=g)",
                               ops=("get_or_create",)) == ["name"]
    assert ip._written_columns("User.objects.get_or_create(name=g)", ops=("create",)) == []
    # The two families the generic callers already use keep working.
    assert ip._written_columns(_src, ops=("insert",)) == ["name"]
    assert ip._written_columns(_src, ops=("update",)) == ["status"]
    assert ip._written_columns(_src) == ["name", "status"]


def test_django_defaults_keys_are_columns():
    # `defaults` is WHERE update_or_create puts the fields it really changes.
    # The PR pinned this case to `['name']`; the correct semantics include
    # every key of defaults, quoted or shorthand.
    assert ip._written_columns(
        'User.objects.update_or_create(name=x, defaults={"email": e, age: 3})'
    ) == ["name", "email", "age"]
    assert ip._written_columns(
        'User.objects.get_or_create(name=x, defaults={"email": e})'
    ) == ["name", "email"]
    # Query knobs are not fields.
    assert ip._written_columns(
        "User.objects.bulk_create(objs, batch_size=10, ignore_conflicts=True)"
    ) == []


def test_django_comments_and_strings_are_not_writes():
    assert ip._written_columns("# User.objects.create(secret=s)") == []
    assert ip._written_columns('msg = "User.objects.create(fake=f)"') == []
    # The same line with a real call next to it keeps only the real one.
    assert ip._written_columns(
        '# User.objects.create(secret=s)\nUser.objects.create(name=x)'
    ) == ["name"]


def test_django_managers_and_nested_calls():
    # Custom managers and relation chains are still manager calls.
    assert ip._written_columns("User.active_objects.create(name=x)") == ["name"]
    assert ip._written_columns("u.orders.filter(id=1).create(name=x)") == ["name"]
    # Two levels of nesting inside an argument must not split it.
    assert ip._written_columns("User.objects.filter(a=g(f(x))).update(name=x)") == ["name"]


def test_django_limits_are_explicit():
    # A variable or a constructor with only positional args has NO field
    # names to read: better no columns than invented ones.
    assert ip._written_columns("User.objects.bulk_create(objs, batch_size=10)") == []
    assert ip._written_columns("User.objects.bulk_create([User(x) for x in xs])") == []
    # `u.name = x; u.save()` is an assignment, not a call argument.
    assert ip._written_columns("u.name = x; u.save()") == []


_DJANGO_SERVICE = '''from django.db import models

class User(models.Model):
    name = models.CharField(max_length=50)

class Repo:
    def create_user(self, s):
        return User.objects.create(name=s)

    def update_user(self, s):
        return User.objects.filter(id=1).update(name=s)

    def get_or_create_user(self, s):
        return User.objects.get_or_create(name=s)

    def update_or_create_user(self, s):
        return User.objects.update_or_create(name=s, defaults={"email": s})

    def bulk_users(self, xs):
        return User.objects.bulk_create([User(name=x) for x in xs])

    def bulk_users_anonymous(self, xs):
        return User.objects.bulk_create([User(x) for x in xs])

    def write_user(self, u):
        return u.save(update_fields=["name"])

    def write_after_assign(self, u, s):
        u.name = s
        return u.save()
'''


def _django_db():
    _r = ip.extract_all_chunks("app/repo.py", _DJANGO_SERVICE, "python")
    return {l.split()[1]: l for l in _r["db_impact"] if l.startswith("DB_IMPACT")}


def test_django_db_impact_end_to_end():
    # Not the helper: the real chunk emitted by extract_all_chunks.
    db = _django_db()
    assert "ops=[create]" in db["create_user"] and "columns=[name]" in db["create_user"]
    assert "ops=[update]" in db["update_user"] and "columns=[name]" in db["update_user"]
    assert "ops=[get_or_create]" in db["get_or_create_user"]
    assert "columns=[name]" in db["get_or_create_user"]
    assert "ops=[update_or_create]" in db["update_or_create_user"]
    assert "columns=[name, email]" in db["update_or_create_user"]
    assert "ops=[bulk_create]" in db["bulk_users"] and "columns=[name]" in db["bulk_users"]
    assert "ops=[save]" in db["write_user"] and "columns=[name]" in db["write_user"]
    # Documented limits, also at the chunk level.
    assert "bulk_users_anonymous" in db and "columns=" not in db["bulk_users_anonymous"]
    assert "write_after_assign" in db and "columns=" not in db["write_after_assign"]
