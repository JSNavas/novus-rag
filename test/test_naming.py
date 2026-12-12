"""The naming pattern is the project's own: measured on its methods, enforced on new ones."""
import naming as n

ES = ["editarUsuario", "crearUsuario", "listarUsuarios", "eliminarCliente", "obtenerPedido",
      "actualizarPedido", "crearPedido", "eliminarPedido", "validarPago", "enviarCorreo",
      "obtenerCliente", "editarCliente"]
EN = ["getUser", "createUser", "updateUser", "deleteUser", "findOrder", "createOrder", "deleteOrder",
      "updateOrder", "validatePayment", "sendMail", "getClient"]


def test_spanish_project_flags_english_and_noun_first():
    p = n.pattern(ES)
    assert p["lang"] == "es" and p["order"] == "first"
    assert n.review_name("eliminarUsuario", p) == []
    assert n.review_name("userDelete", p)[0].endswith("→ `eliminarUsuario`")
    assert n.review_name("usuarioEliminar", p)[0].endswith("→ `eliminarUsuario`")


def test_project_verb_wins_over_synonym():
    p = n.pattern(ES)
    assert "`borrar` donde el proyecto usa `eliminar`" in n.review_name("borrarUsuario", p)[0]
    q = n.pattern(EN)
    assert n.review_name("editUser", q)[0].endswith("→ `updateUser`")


def test_english_project_translates_with_its_own_vocabulary():
    q = n.pattern(EN)
    assert n.review_name("obtenerCliente", q)[0].endswith("→ `getClient`")


def test_no_pattern_without_enough_methods():
    assert n.pattern(["getUser", "createUser"]) is None
    assert n.instrucciones(None) == []


def test_pascal_case_functions_do_not_break_camel_case():
    q = n.pattern(EN + ["CreateUserSwagger", "GetUserSwagger"])
    assert q["case"] == "camelCase"
    assert n.review_name("DeleteOrderSwagger", q) == []
    assert "snake_case" in n.review_name("delete_invoice", q)[0]


def test_one_pattern_per_language():
    metodos = ([{"name": x, "path": "src/a.ts"} for x in EN]
               + [{"name": x, "path": "app/b.py"} for x in
                  ["get_user", "create_user", "update_user", "delete_user", "find_order", "create_order",
                   "delete_order", "update_order", "validate_payment", "send_mail"]])
    pats = n.patterns(metodos)
    assert pats["TypeScript/JavaScript"]["case"] == "camelCase"
    assert pats["Python"]["case"] == "snake_case"


def test_defined_names_with_lines():
    src = "export class X {\n  async clientRemove(id: string) {\n  }\n  if (a) {\n  }\n}\n"
    assert n.definidos(src) == [("clientRemove", 2)]


def test_defined_python_names_do_not_swallow_the_next_def():
    src = "def cache_remove(x):\n    return x\n\n\ndef obtener_tabla() -> int:\n    return 1\n"
    assert n.definidos(src) == [("cache_remove", 1), ("obtener_tabla", 5)]


ESQ_ES = ["DB_SCHEMA: table 'clientes' | COLUMNS: id int(11); nombre varchar(200); cliente_id int(11); fecha_creacion datetime; activo tinyint(1)",
          "DB_SCHEMA: table 'pedidos' | COLUMNS: id int(11); total int(11); cliente_id int(11); fecha_creacion datetime; pagado tinyint(1)",
          "DB_SCHEMA: table 'facturas' | COLUMNS: id int(11); numero_factura varchar(50); pedido_id int(11); fecha_creacion datetime; anulada tinyint(1)",
          "DB_SCHEMA: table 'pagos' | COLUMNS: id int(11); monto int(11); factura_id int(11); fecha_creacion datetime; aprobado tinyint(1)"]


def test_new_table_and_columns_follow_the_schema():
    p = n.db_pattern(ESQ_ES)
    assert n.review_table("saldos_usuario", p) == []
    assert "en inglés" in n.review_table("user_balances", p)[0]
    assert "en singular" in n.review_table("saldo", p)[0]
    assert "PascalCase" in n.review_table("SaldosUsuario", p)[0]
    assert n.review_column("usuario_id", p) == []
    assert "camelCase" in n.review_column("usuarioId", p)[0]
    assert "fecha con otro nombre" in n.review_column("created_at", p)[0]


def test_boolean_columns_follow_the_prefix_rule():
    b = n.booleans_pattern(n.booleanas(ESQ_ES))
    assert b["value"] == "sin prefijo"
    assert n.revisar_booleana("es_activo", b) and not n.revisar_booleana("bloqueado", b)


def test_files_and_routes():
    f = n.files_pattern([f"src/m{i}/dto/create-x{i}.dto.ts" for i in range(5)] + ["src/a/user-list.service.ts"])
    assert "kebab-case" in n.review_file("src/z/dto/CreateY.dto.ts", f)[0]
    assert "sufijo `.dto`" in n.review_file("src/z/dto/create-y.ts", f)[0]
    r = n.routes_pattern(["/fantasy-teams", "/user-balances/:id", "/match-events", "/auth/refresh-token"])
    assert n.review_route("/order-items", r) == []
    assert "camelCase" in n.review_route("/orderItems", r)[0]
    assert n.new_routes("@Get('order_items')\n") == [("order_items", 1)]


def test_component_and_script_file_names_are_measured_apart():
    paths = [f"src/components/NoteCard{i}.tsx" for i in range(8)]
    paths += [f"src/utils/fetchNote{i}.ts" for i in range(8)]
    f = n.files_pattern(paths)

    assert f["styles"]["TypeScript/JavaScript:component"]["value"] == "PascalCase"
    assert f["styles"]["TypeScript/JavaScript:script"]["value"] == "camelCase"
    assert n.review_file("src/components/NewCard.tsx", f) == []
    assert n.review_file("src/utils/notesEmptyState.ts", f) == []


def test_python_only_counts_def_not_code_inside_strings():
    src = 'def make():\n    return """\n  async obtenerPorId(id) {\n  }\n"""\n'
    assert n.definidos(src, "gen.py") == [("make", 1)]


def test_words_shared_by_both_languages_do_not_decide():
    assert n.language_words("notebook_id") != "es"
    assert n.language_words("template_id") != "es"
    assert n.language_words("cliente_id") == "es"
    assert n.language_words("created_at") == "en"
