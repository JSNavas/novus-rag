"""The naming pattern is the project's own: measured on its methods, enforced on new ones."""
import naming as n

ES = ["editarUsuario", "crearUsuario", "listarUsuarios", "eliminarCliente", "obtenerPedido",
      "actualizarPedido", "crearPedido", "eliminarPedido", "validarPago", "enviarCorreo",
      "obtenerCliente", "editarCliente"]
EN = ["getUser", "createUser", "updateUser", "deleteUser", "findOrder", "createOrder", "deleteOrder",
      "updateOrder", "validatePayment", "sendMail", "getClient"]


def test_spanish_project_flags_english_and_noun_first():
    p = n.patron(ES)
    assert p["lang"] == "es" and p["order"] == "first"
    assert n.revisar_nombre("eliminarUsuario", p) == []
    assert n.revisar_nombre("userDelete", p)[0].endswith("→ `eliminarUsuario`")
    assert n.revisar_nombre("usuarioEliminar", p)[0].endswith("→ `eliminarUsuario`")


def test_project_verb_wins_over_synonym():
    p = n.patron(ES)
    assert "`borrar` donde el proyecto usa `eliminar`" in n.revisar_nombre("borrarUsuario", p)[0]
    q = n.patron(EN)
    assert n.revisar_nombre("editUser", q)[0].endswith("→ `updateUser`")


def test_english_project_translates_with_its_own_vocabulary():
    q = n.patron(EN)
    assert n.revisar_nombre("obtenerCliente", q)[0].endswith("→ `getClient`")


def test_no_pattern_without_enough_methods():
    assert n.patron(["getUser", "createUser"]) is None
    assert n.instrucciones(None) == []


def test_pascal_case_functions_do_not_break_camel_case():
    q = n.patron(EN + ["CreateUserSwagger", "GetUserSwagger"])
    assert q["case"] == "camelCase"
    assert n.revisar_nombre("DeleteOrderSwagger", q) == []
    assert "snake_case" in n.revisar_nombre("delete_invoice", q)[0]


def test_one_pattern_per_language():
    metodos = ([{"name": x, "path": "src/a.ts"} for x in EN]
               + [{"name": x, "path": "app/b.py"} for x in
                  ["get_user", "create_user", "update_user", "delete_user", "find_order", "create_order",
                   "delete_order", "update_order", "validate_payment", "send_mail"]])
    pats = n.patrones(metodos)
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
    p = n.patron_bd(ESQ_ES)
    assert n.revisar_tabla("saldos_usuario", p) == []
    assert "en inglés" in n.revisar_tabla("user_balances", p)[0]
    assert "en singular" in n.revisar_tabla("saldo", p)[0]
    assert "PascalCase" in n.revisar_tabla("SaldosUsuario", p)[0]
    assert n.revisar_columna("usuario_id", p) == []
    assert "camelCase" in n.revisar_columna("usuarioId", p)[0]
    assert "fecha con otro nombre" in n.revisar_columna("created_at", p)[0]


def test_boolean_columns_follow_the_prefix_rule():
    b = n.patron_booleanas(n.booleanas(ESQ_ES))
    assert b["value"] == "sin prefijo"
    assert n.revisar_booleana("es_activo", b) and not n.revisar_booleana("bloqueado", b)


def test_files_and_routes():
    f = n.patron_ficheros([f"src/m{i}/dto/create-x{i}.dto.ts" for i in range(5)] + ["src/a/user-list.service.ts"])
    assert "kebab-case" in n.revisar_fichero("src/z/dto/CreateY.dto.ts", f)[0]
    assert "sufijo `.dto`" in n.revisar_fichero("src/z/dto/create-y.ts", f)[0]
    r = n.patron_rutas(["/fantasy-teams", "/user-balances/:id", "/match-events", "/auth/refresh-token"])
    assert n.revisar_ruta("/order-items", r) == []
    assert "camelCase" in n.revisar_ruta("/orderItems", r)[0]
    assert n.rutas_nuevas("@Get('order_items')\n") == [("order_items", 1)]


def test_python_only_counts_def_not_code_inside_strings():
    src = 'def make():\n    return """\n  async obtenerPorId(id) {\n  }\n"""\n'
    assert n.definidos(src, "gen.py") == [("make", 1)]


def test_words_shared_by_both_languages_do_not_decide():
    assert n.idioma_palabras("notebook_id") != "es"
    assert n.idioma_palabras("template_id") != "es"
    assert n.idioma_palabras("cliente_id") == "es"
    assert n.idioma_palabras("created_at") == "en"
