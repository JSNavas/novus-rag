"""Resolving real tasks against the index."""
import index_project as ip
import novus_mcp  # noqa: F401  (loads keys before the indexer)
import task_resolver as tr


def test_es_to_en_glossary_and_conjugated_forms():
    t = tr.terminos("Actualizar los power ups Aumento de Cláusula: al vender, se activan y desactivan; tienda")
    assert "powerups" in t                                  # compound word joined, no fixed translation
    assert "clause" in t["clausula"] and "sell" in t["vender"]
    assert "activar" in t and "desactivar" in t          # activan / desactivan
    assert "store" in t["tienda"]
    assert "update_index" not in t and "los" not in t       # stopwords


def test_definition_and_literal_callers():
    d = {"codigo": [
        {"path": "src/m/market.service.ts", "line": 10,
         "body": "  async sellPlayer(userId: string) {\n    const x = 1;\n    return x;\n  }\n"},
        {"path": "src/m/market.controller.ts", "line": 20,
         "body": "  sell(@Body() dto) {\n    return this.service.sellPlayer(dto.userId);\n  }\n"},
    ]}
    ln, body = tr.definicion(d, "sellPlayer", "src/m/market.service.ts")
    assert ln == 10 and "return x" in body
    assert tr.callers(d, "sellPlayer", "src/m/market.service.ts") == ["src/m/market.controller.ts:21"]


def test_task_vs_code_finds_the_current_percentage():
    body = "const clauseIncreasePct = hasClauseIncrease ? 20 : 0;\nconst total = base * (1 + clauseIncreasePct / 100);"
    out = tr.task_code_gap("al vender aumenta un 25%", [("src/m/market.service.ts:263", body)])
    assert any("25%" in o for o in out) and any("market.service.ts:263" in o for o in out)


def test_typeorm_entity_schema():
    src = """
@Entity('active_item_effects')
export class ActiveItemEffect {
  @PrimaryGeneratedColumn('uuid') id: string;
  @Column({ name: 'league_id', nullable: true }) leagueId: string;
  @Column({ type: 'timestamp', nullable: true }) expirationDate: Date | null;
  @ManyToOne(() => FantasyTeam, { nullable: true }) team: FantasyTeam;
}
"""
    out = ip._esquema_de_entidades(src, "src/core/entities/x.entity.ts")
    assert out and out[0].startswith("DB_SCHEMA: table 'active_item_effects'")
    assert "id: string (PK)" in out[0]
    assert "leagueId: string (col=league_id, nullable=true)" in out[0]
    assert "expirationDate: Date | null (type='timestamp', nullable=true)" in out[0]
    assert "team: FantasyTeam (ManyToOne" in out[0]


def test_symfony_laravel_and_nest_queues():
    php = """<?php
class CreateInvoiceHandler implements MessageHandlerInterface {
  public function __invoke(CreateInvoice $message) {}
}"""
    assert ip._file_queues(php, "php", "src/MessageHandler/CreateInvoiceHandler.php") == [
        "QUEUE: HANDLE CreateInvoice BY CreateInvoiceHandler.__invoke [src/MessageHandler/CreateInvoiceHandler.php]"]
    lar = "<?php\nclass SyncJob implements ShouldQueue { public function handle() {} }"
    assert any(x.startswith("QUEUE: JOB SyncJob") for x in ip._file_queues(lar, "php", "app/Jobs/SyncJob.php"))
    m = ip._method_queues("store", "event(new PaymentCreated($p)); SyncJob::dispatch($u);", "php", "a.php")
    assert "EVENT: EMIT PaymentCreated FROM store [a.php]" in m
    assert "QUEUE: DISPATCH SyncJob FROM store [a.php]" in m
    ts = "@OnEvent('order.created')\n  handleOrder(payload) {}"
    assert ip._file_queues(ts, "typescript", "x.ts") == ["EVENT: CONSUME 'order.created' BY handleOrder [x.ts]"]


def test_plural_and_concept_coverage():
    assert "rank" in tr._partes("recalculateAllRanks")
    assert "player" in tr._partes("getPlayers")


def test_project_declared_identity():
    t = tr.terminos("Crear botón para ocultar un equipo en el CMS")
    assert "cms" in t and "admin" in t["cms"]


def test_php_docblock_comes_with_the_method():
    php = '''<?php
class C {
    /**
     * Guarda el medio de pago.
     * @Route(
     *     "/{id}", methods={"POST"}
     * )
     * @Security("is_granted('ROLE_EDIT_SALE_PRESENT')")
     */
    public function savePaymentMethod(int $id): JsonResponse
    {
        return $this->json([]);
    }
}'''
    r = ip.extract_all_chunks("src/Controller/C.php", php, "php")
    t = next(c["text"] for c in r["chunks"] if "function savePaymentMethod" in c["text"] and not c["text"].startswith("class"))
    assert '@Route( "/{id}", methods={"POST"} )' in t and "ROLE_EDIT_SALE_PRESENT" in t
    assert "Guarda el medio" not in t                      # annotations only, no prose


def test_negation_does_not_count():
    t = tr.terminos("Venta Presente")
    sc_no, _ = tr._score({"sale", "not", "present"}, "salenotpresent.vue", t)
    sc_yes, _ = tr._score({"sale", "present"}, "salepresent.vue", t)
    assert sc_no < sc_yes


def test_brand_enumeration_is_one_concept():
    t = tr.terminos("Configuración de franquicias Visa, Mastercard, Diners y Amex con Datafono POS y Tap to Phone")
    assert "visa" not in t and "amex" in t["franquicias"]
    assert "pos" not in t and "pos" in t["datafono"]          # contained in another term
    assert "phone" not in t and "taptophone" in t["tap"]


def test_frontend_call_matches_with_the_route():
    assert tr._home_route("/api/client/payment/", "/api/client/payment/{id}")
    assert not tr._home_route("/api/client/payment/", "/api/client/payment/pse")
    assert tr._home_route("/api/client/payment/pse/site/config", "/api/client/payment/pse/site/config")


def test_readers_of_a_table_through_its_entity():
    d = {"bd": [{"kind": "DB_SCHEMA", "tables": ["cfg"], "method": "", "path": "src/e/cfg.entity.ts"},
                {"kind": "DB_IMPACT", "tables": ["cfg"], "method": "save", "path": "src/s/cfg.service.ts"}],
         "codigo": [
             {"path": "src/e/cfg.entity.ts", "line": 1, "body": "export class Cfg { id: number }"},
             {"path": "src/r/cfg.repository.ts", "line": 3, "body": "export class CfgRepository extends Repository<Cfg> {}"},
             {"path": "src/r/cfg.repository.ts", "line": 9,
              "body": "  findActive() {\n    return this.createQueryBuilder('c').getMany();\n  }"},
             {"path": "src/q/cron.ts", "line": 20, "body": "  run() {\n    return this.repo.findActive();\n  }"}]}
    out = tr._lectores(d, "cfg", "save")
    assert any("findActive" in o and "cfg.repository.ts:9" in o for o in out)
    assert any("src/q/cron.ts" in o for o in out)                 # one hop: who calls the reader


def test_project_named_as_the_change_site():
    ps = ["admin-monolith", "payouts-service"]
    t = "Reemplazar las queries en admin-monolith por llamadas al endpoint de legacy-payouts"
    assert tr._project_nombrado(t, ps, r"\b(?:en|dentro de|desde)\s+(?:el\s+|la\s+)?") == "admin-monolith"


def test_ambiguous_callers_require_the_class():
    d = {"metodos": [{"name": "validate", "path": "src/V/ProviderValidator.php"},
                     {"name": "validate", "path": "src/F/Form.php"}],
         "codigo": [{"path": "src/C/ModalController.php", "line": 10, "body": "  $form->validate($x);"},
                    {"path": "src/S/Svc.php", "line": 3, "body": "  $this->providerValidator->validate($x);"}]}
    out = tr.callers(d, "validate", "src/V/ProviderValidator.php")
    assert out == ["src/S/Svc.php:3"]


def test_php_rules_do_not_talk_about_any_or_console():
    php = {"src/Controller/A.php": "/** @Route(\"/a\") @Security(\"is_granted('R')\") */\n"
                                  "public function a(int $id): JsonResponse { $this->logger->info('x'); }"}
    r = "\n".join(tr._php_rules(php))
    assert "any" not in r and "console" not in r and "LoggerInterface" in r and "@Route" in r


def test_laravel_routes_with_groups_and_prefix():
    php = """<?php
$router->post('/login', [AuthController::class, 'login']);
Route::middleware('jwt')->prefix('bank-accounts')->group(function () {
    Route::post('/add', [BankAccountsController::class, 'addOrUpdate']);
    Route::get('/get/{id}', 'BankAccountsController@get');
});
Route::get('/ping', [PingController::class, 'ping']);
"""
    out = ip._laravel_routes(php, "routes/api.php")
    assert (2, "POST", "/login", "AuthController.login") in out
    assert any(r[1:] == ("POST", "/bank-accounts/add", "BankAccountsController.addOrUpdate") for r in out)
    assert any(r[1:] == ("GET", "/bank-accounts/get/{id}", "BankAccountsController.get") for r in out)
    assert any(r[1:] == ("GET", "/ping", "PingController.ping") for r in out)   # outside the group


def test_comparison_question_does_not_count_words_from_the_question():
    t = tr.terminos("como se hacian antes los retiros en x para compararlo con como se procesan ahora")
    assert "antes" not in t and "ahora" not in t and "compararlo" not in t and "hacian" not in t
    assert "process" in t["procesan"]


def test_php_call_with_route_and_verb_as_arguments():
    body = """{
        $response = $this->msService->consult(
            $this->baseMsOrders . self::API_V1,
            "orders/detail/$orderId",
            'GET',
            [], ['timeout' => 300]
        );
    }"""
    out = ip._cross_calls_php("detailOrder", body, {"API_V1": "api/v1/"}, "src/C.php")
    assert "CROSS_CALL: GET /api/v1/orders/detail/{id} FROM detailOrder [src/C.php]" in out


def test_laravel_invokable_routes_and_resource():
    php = """<?php
Route::get('invoices', InvoicesController::class)->name('invoices');
Route::resource('/addresses', AddressController::class);
"""
    out = ip._laravel_routes(php, "routes/web.php")
    assert any(r[1:] == ("GET", "/invoices", "InvoicesController.__invoke") for r in out)
    assert any(r[1:] == ("DELETE", "/addresses/{id}", "AddressController.destroy") for r in out)
    assert len([r for r in out if r[3].startswith("AddressController.")]) == 7


def test_parts_strip_participle_and_gerund():
    p = tr._partes("RequiredDocumentUploadedNotification")
    assert "upload" in p
    assert "process" in tr._partes("processingQueue")


def test_model_and_observer_of_a_table():
    d = {"codigo": [{"path": "app/Models/RecordRequiredDocument.php", "line": 1, "body": "class RecordRequiredDocument extends Model {}"},
                    {"path": "app/Observers/InvoiceObserver.php", "line": 1, "body": "class InvoiceObserver {}"}]}
    assert tr._table_model(d, "record_required_documents") == "app/Models/RecordRequiredDocument.php"
    assert tr._table_observers(d, "invoices") == ["app/Observers/InvoiceObserver.php"]


def test_general_vocabulary_es_en():
    t = tr.terminos("La cirugía queda sin estatus secundario aunque se subió el documento requerido del proveedor")
    assert "surgery" in t["cirugia"] and "status" in t["estatus"] and "upload" in t["subio"]
    assert "supplier" in t["proveedor"] and "queda" not in t and "aunque" not in t


def test_framework_vocabulary():
    t = tr.terminos("Conectar el programador de tareas y registrar las políticas; un oyente del evento encola un trabajo")
    assert "schedule" in t["programador"] and "policy" in t["politicas"]
    assert "listener" in t["oyente"] and "event" in t["evento"] and "job" in t["trabajo"]


def test_project_jargon_is_learned_from_the_index():
    # No per-project glossary: "power ups" lives in texts and the code calls it `items`.
    tr._ALIAS_CACHE.clear()
    d = {"project": "demo", "codigo": [
        {"path": "src/modules/items/dto/use-item.dto.ts", "line": 1,
         "body": "  @ApiProperty({ description: 'Activa power ups del equipo' }) id: string;"},
        {"path": "src/migrations/1700-AddItemCategories.ts", "line": 1,
         "body": "  VALUES ('tools', 'Herramientas o Power Ups para el equipo')"},
        {"path": "src/modules/market/market.service.ts", "line": 1, "body": "  sell() { return 1; }"}]}
    assert tr._index_alias(d, "powerups") == ["item"]


def test_enumeration_by_shape_without_a_brand_list():
    t = tr.terminos("Configurar los proveedores Alpha, Beta, Gamma y Delta en el panel")
    assert "alpha" not in t and "delta" in t["proveedores"]


def test_schema_section_says_how_the_project_migrates():
    d = {"api": {"codigo": [
        {"path": "migrations/001_crear_clientes.sql", "line": 1, "body": "CREATE TABLE clientes (id serial);"},
        {"path": "migrations/002_crear_pedidos.sql", "line": 1, "body": "CREATE TABLE pedidos (id serial);"},
        {"path": "src/pedidos/pedido.entity.ts", "line": 1, "body": "@Entity('pedidos')"}]}}
    lines = tr.migraciones_de(d, ["api"], ["pedidos"])
    assert len(lines) == 1
    assert "`migrations/002_crear_pedidos.sql`" in lines[0] and "(`003_…`)" in lines[0]
    assert tr.migraciones_de({"web": {"codigo": []}}, ["web"], ["pedidos"]) == []


def test_express_routes_get_the_prefix_they_are_mounted_on():
    routes = [{"verb": "GET", "route": "/:id", "path": "src/server/notes.routes.ts"},
              {"verb": "GET", "route": "/", "path": "src/server/tags.routes.ts"},
              {"verb": "GET", "route": "/health", "path": "src/server/misc.ts"}]
    code = [{"path": "src/server/app.ts", "line": 1,
             "body": "app.use('/api/notes', notesRouter);\napp.use('/api/tags', requireAuth, tagsRouter);"}]
    tr._prefix_mounted_routes(routes, code)
    assert [r["route"] for r in routes] == ["/api/notes/:id", "/api/tags", "/health"]
    assert routes[0]["route_local"] == "/:id"


def test_read_task_prefers_the_query_method_over_the_event_handler():
    cands = [
        {"name": "prepareShipmentForPaidOrder", "path": "src/modules/shipments/shipments.service.ts", "score": 59.46},
        {"name": "getOrderShipment", "path": "src/modules/shipments/shipments.service.ts", "score": 6.0},
        {"name": "getByOrder", "path": "src/modules/shipments/shipments.repository.ts", "score": 23.78},
    ]
    terms = {"shipment": ["shipment"], "order": ["order"], "status": ["status"]}
    out = tr._prefer_read_candidates(cands, terms, "Expose the shipment status in the order detail")
    assert out[0]["name"] == "getOrderShipment"


def test_spanish_read_task_prefers_the_query_method_too():
    cands = [
        {"name": "prepareShipmentForPaidOrder", "path": "src/modules/shipments/shipments.service.ts", "score": 59.46},
        {"name": "getOrderShipment", "path": "src/modules/shipments/shipments.service.ts", "score": 6.0},
    ]
    terms = tr.terminos("Mostrar el estado del envío en el detalle del pedido")
    out = tr._prefer_read_candidates(cands, terms, "Mostrar el estado del envío en el detalle del pedido")
    assert out[0]["name"] == "getOrderShipment"


def test_spanish_cross_project_terms_reach_the_english_routes():
    terms = novus_mcp._cross_feature_terms(
        "Expón el estado del envío y el seguimiento del pedido a través del gateway")
    assert "shipment" in terms
    assert "order" in terms
