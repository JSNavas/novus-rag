"""ROUTES call annotations must follow the real handler node, not a text window.

Two verbatim extracts pin the defect reported in ``relaciones-indice-aislado.md``:

* demo-notes@7eaae928 ``src/server/notes.routes.ts`` — the ``PUT /:id`` handler is
  long; ``repo.ownsNotebook`` and ``repo.update`` live past the old 14-line
  window, while ``repo.moveToTrash`` belongs to the NEXT handler.
* bench-api@85125a8 ``src/modules/coupons/coupons.controller.ts`` — the
  ``@Post() create`` method must not inherit ``listCoupons``/``getCoupon``
  from the following methods just because the indented ``}`` did not stop a
  line-based scan.

Additional self-contained extracts cover the precision gaps the AST window must
close: two route calls on one line, a multiline callback whose function starts
on a later line, middleware/sibling methods sharing a row, a nested block whose
closing ``}`` sits at column 0, and strings/comments that merely mention a
``repo.<x>(`` call. The named-handler case only asserts the pre-existing
contract (it never resolves a body declared elsewhere).

Every assertion is semantic (per route, through ``extract_all_chunks`` and the
real ``load_state`` consumer) — never an internal helper or a cap constant.
"""
import re

import pytest

import index_project as ip
import novus_mcp  # noqa: F401  (loads keys before the indexer)
import task_resolver as tr

# Verbatim extract, demo-notes@7eaae928 src/server/notes.routes.ts:382-441.
PUT_SRC = """router.put('/:id', (req, res) => {
  const { userId } = res.locals;
  const { id } = req.params;
  const input = req.body as Partial<NoteInput>;

  if (!input.content || input.content.trim() === '') {
    res.status(400).json({ error: 'content is required and cannot be empty' });
    return;
  }

  if (input.tagIds && input.tagIds.length > 0) {
    if (!repo.ownsTags(userId, input.tagIds)) {
      res.status(400).json({ error: 'one or more tag ids do not exist' });
      return;
    }
  }

  if (input.color !== undefined && !isNoteColor(input.color)) {
    res.status(400).json({ error: 'invalid color' });
    return;
  }

  if (input.notebookId !== undefined && input.notebookId !== null) {
    if (!repo.ownsNotebook(userId, input.notebookId)) {
      res.status(400).json({ error: 'notebook not found' });
      return;
    }
  }

  if (input.remindAt !== undefined) {
    const validated = validateRemindAt(input.remindAt);
    if (validated === undefined) {
      res.status(400).json({ error: 'invalid remindAt' });
      return;
    }
    input.remindAt = validated;
  }

  const note = repo.update(userId, id, input as NoteInput);

  if (!note) {
    res.status(404).json({ error: 'note not found' });
    return;
  }

  res.json(note);
});

router.delete('/:id', (req, res) => {
  const { userId } = res.locals;
  const { id } = req.params;
  const deleted = repo.moveToTrash(userId, id);

  if (!deleted) {
    res.status(404).json({ error: 'note not found' });
    return;
  }

  res.status(204).send();
});
"""

# Verbatim, bench-api@85125a8 src/modules/coupons/coupons.controller.ts.
NEST_SRC = """import { Body, Controller, Delete, Get, Param, ParseIntPipe, Patch, Post } from '@nestjs/common';
import { CouponsService } from './coupons.service';
import { Coupon } from './coupon.entity';
import { CreateCouponDto } from './dto/create-coupon.dto';
import { UpdateCouponDto } from './dto/update-coupon.dto';

@Controller('coupons')
export class CouponsController {
  constructor(private readonly couponsService: CouponsService) {}

  @Post()
  create(@Body() dto: CreateCouponDto): Promise<Coupon> {
    return this.couponsService.createCoupon(dto);
  }

  @Get()
  list(): Promise<Coupon[]> {
    return this.couponsService.listCoupons();
  }

  @Get(':id')
  get(@Param('id', ParseIntPipe) id: number): Promise<Coupon> {
    return this.couponsService.getCoupon(id);
  }

  @Patch(':id')
  update(@Param('id', ParseIntPipe) id: number, @Body() dto: UpdateCouponDto): Promise<Coupon> {
    return this.couponsService.updateCoupon(id, dto);
  }

  @Delete(':id')
  delete(@Param('id', ParseIntPipe) id: number): Promise<void> {
    return this.couponsService.deleteCoupon(id);
  }
}
"""

# A multiline decorator between @Post and the method, then a sibling method:
# the decorator method name must survive and must not borrow its neighbour.
MULTILINE_DECORATOR_SRC = """@Controller('coupons')
export class CouponsController {
  @Post()
  @ApiResponse({ status: 201,
                 description: 'created',
                 type: Coupon })
  create(@Body() dto: CreateCouponDto) {
    return this.couponsService.createCoupon(dto);
  }

  @Get()
  list() {
    return this.couponsService.listCoupons();
  }
}
"""

# One-line arrow handlers and named handlers whose bodies live elsewhere. No
# handler may borrow its neighbour's call; the named body is NOT resolved.
ONELINE_SRC = """router.get('/ping', (req, res) => { res.json(repo.ping()); });
router.get('/next', (req, res) => { res.json(repo.next()); });
router.put('/:id', updateNote);
router.delete('/:id', deleteNote);
function updateNote(req, res) { res.json(repo.update(req.params.id)); }
function deleteNote(req, res) { res.json(repo.remove(req.params.id)); }
"""

# Two route calls on ONE line: both share src_line but not their AST handler.
SAME_LINE_SRC = """router.get('/alpha', (req,res)=>{res.json(repo.alpha())}),router.get('/beta', (req,res)=>{res.json(repo.beta())})
router.get('/gamma', (req,res)=>{res.json(repo.gamma())})
"""

# The route call spans lines; its arrow function starts on a later line, then a
# sibling route follows. The late signature must still bound the handler.
MULTILINE_CALLBACK_SRC = """router.post(
  '/deploy',
  (req, res) => {
    res.json(repo.deploy());
  }
);
router.post('/cleanup', (req,res)=>{res.json(repo.cleanup())})
"""

# Middleware on the SAME row as the handler: its call is not the route's callee.
MIDDLEWARE_SRC = """router.get('/secure', repo.auth(), (req,res)=>{res.json(repo.secureData());});
router.get('/open', (req,res)=>{res.json(repo.openData());});
"""

# Two sibling methods on the SAME row: each decorator owns only its own method.
SIBLING_ROW_SRC = """@Controller('x')
export class X {
  @Get() list() { return this.repo.listItems(); } @Post() create() { return this.repo.createItem(); }
}
"""

# A nested block closes at column 0 INSIDE the handler; the old `startswith('}')`
# break truncated the scan before the handler's own late calls.
NESTED_BLOCK_SRC = """router.put('/:id', (req, res) => {
function local() {
  repo.deep();
}
  repo.update();
  res.json(repo.done());
});
router.delete('/:id', (req, res) => { repo.remove(); });
"""

# Strings and comments that merely mention a receiver call are NOT calls.
FAKE_CALL_SRC = """router.get('/safe', (req, res) => {
  // repo.fake()
  const s = "repo.fake()";
  /* repo.fakeToo() */
  res.json(repo.real());
});
router.get('/next', (req, res) => { res.json(repo.next()); });
"""

# A `repo.<x>(` INSIDE another call's argument is text, not a call: the callee
# is `res.json`/`res.send`, so no receiver may be attributed from its arguments.
# A genuine nested call in the same handler must still be attributed.
FAKE_ARG_SRC = """router.get('/safe', (req, res) => {
  // repo.ghost()
  res.json('repo.fake(');
  res.send(`repo.fakeToo(`);
  res.status(200).json(repo.real());
});
router.get('/next', (req, res) => { res.json(repo.next()); });
"""

# Five REAL receivers, one duplicate, and a false `repo.fake(` in an argument.
# The cap stays at four and the first four must be the earliest in SOURCE order.
ORDER_SRC = """router.get('/ordered', (req, res) => {
  repo.alpha();
  repo.beta();
  repo.alpha();
  repo.gamma();
  repo.delta();
  res.json('repo.fake(');
  repo.epsilon();
});
"""


def _route_items(src, lang="typescript"):
    """The rendered ROUTES items of a source, in declaration order."""
    result = ip.extract_all_chunks("src/fixture.ts", src, lang)
    routes = [c for c in result["contracts"] if c.startswith("ROUTES:")]
    assert len(routes) == 1
    contract = routes[0]
    starts = [m.start() for m in re.finditer(
        r"\b(?:GET|POST|PUT|PATCH|DELETE)\s+\S+\s+en\s+\S+?:\d+", contract)]
    end = contract.rfind(" [src/fixture.ts]")
    return [contract[s:starts[i + 1] if i + 1 < len(starts) else end].strip().rstrip(";")
            for i, s in enumerate(starts)]


def _item(items, needle):
    found = [item for item in items if item.startswith(needle + " en ")]
    assert len(found) == 1, (needle, items)
    return found[0]


def _handlers(item):
    """Only the `-> …` annotation, not the verbatim `::` literal which may
    legitimately contain text from neighbouring route calls on the same row."""
    if " -> " not in item:
        return ""
    return item.split(" -> ", 1)[1].split("  // ", 1)[0].strip()


@pytest.fixture
def _restore_load_state_cache():
    """load_state caches by project for 300s: snapshot and restore to avoid leaks."""
    saved = dict(tr._CACHE)
    tr._CACHE.clear()
    yield
    tr._CACHE.clear()
    tr._CACHE.update(saved)


def test_put_handler_keeps_late_calls_and_not_the_next_handler():
    items = _route_items(PUT_SRC, "typescript")
    put = _item(items, "PUT /:id")
    for call in ("ownsTags", "ownsNotebook", "update"):
        assert call in put, (call, put)
    assert "moveToTrash" not in put, put
    delete = _item(items, "DELETE /:id")
    assert "moveToTrash" in delete, delete


def test_nest_create_uses_only_its_own_handler():
    items = _route_items(NEST_SRC, "typescript")
    create = _item(items, "POST /coupons")
    assert "createCoupon" in create, create
    for neighbour in ("listCoupons", "getCoupon", "updateCoupon", "deleteCoupon"):
        assert neighbour not in create, (neighbour, create)
    assert "listCoupons" in _item(items, "GET /coupons"), items
    assert "getCoupon" in _item(items, "GET /coupons/:id"), items
    assert "updateCoupon" in _item(items, "PATCH /coupons/:id"), items
    assert "deleteCoupon" in _item(items, "DELETE /coupons/:id"), items


def test_nest_method_name_survives_multiline_decorator():
    items = _route_items(MULTILINE_DECORATOR_SRC, "typescript")
    create = _item(items, "POST /coupons")
    assert "create" in create, create
    assert "createCoupon" in create, create
    assert "listCoupons" not in create, create


def test_two_route_calls_on_one_line_do_not_share_handler():
    items = _route_items(SAME_LINE_SRC, "javascript")
    alpha = _item(items, "GET /alpha")
    beta = _item(items, "GET /beta")
    gamma = _item(items, "GET /gamma")
    ha, hb, hc = _handlers(alpha), _handlers(beta), _handlers(gamma)
    assert "repo.alpha" in ha and "repo.beta" not in ha and "repo.gamma" not in ha, ha
    assert "repo.beta" in hb and "repo.alpha" not in hb and "repo.gamma" not in hb, hb
    assert "repo.gamma" in hc and "repo.alpha" not in hc and "repo.beta" not in hc, hc


def test_multiline_callback_with_late_signature_bounds_handler():
    items = _route_items(MULTILINE_CALLBACK_SRC, "javascript")
    deploy = _item(items, "POST /deploy")
    cleanup = _item(items, "POST /cleanup")
    assert "repo.deploy" in deploy, deploy
    assert "repo.cleanup" not in deploy, deploy
    assert "repo.cleanup" in cleanup, cleanup
    assert "repo.deploy" not in cleanup, cleanup


def test_middleware_call_on_same_row_is_not_the_handler():
    items = _route_items(MIDDLEWARE_SRC, "javascript")
    secure = _item(items, "GET /secure")
    opened = _item(items, "GET /open")
    hs, ho = _handlers(secure), _handlers(opened)
    assert "repo.secureData" in hs, hs
    assert "repo.auth" not in hs, hs
    assert "repo.openData" not in hs, hs
    assert "repo.openData" in ho, ho
    assert "repo.secureData" not in ho, ho


def test_sibling_methods_on_same_row_do_not_borrow():
    items = _route_items(SIBLING_ROW_SRC, "typescript")
    listing = _item(items, "GET /x")
    create = _item(items, "POST /x")
    hl, hc = _handlers(listing), _handlers(create)
    assert "listItems" in hl and "createItem" not in hl, hl
    assert "createItem" in hc and "listItems" not in hc, hc


def test_nested_block_closing_at_column_zero_does_not_truncate_handler():
    items = _route_items(NESTED_BLOCK_SRC, "javascript")
    put = _item(items, "PUT /:id")
    for call in ("deep", "update", "done"):
        assert call in put, (call, put)
    assert "remove" not in put, put
    assert "remove" in _item(items, "DELETE /:id"), items


def test_strings_and_comments_mentioning_repo_fake_are_not_calls():
    items = _route_items(FAKE_CALL_SRC, "javascript")
    safe = _item(items, "GET /safe")
    assert "repo.real" in safe, safe
    for fake in ("fake", "fakeToo", "next"):
        assert fake not in safe, (fake, safe)
    assert "repo.next" in _item(items, "GET /next"), items


def test_fake_receiver_in_argument_is_not_a_call_nested_real_is():
    items = _route_items(FAKE_ARG_SRC, "javascript")
    safe = _handlers(_item(items, "GET /safe"))
    assert "repo.real" in safe, safe
    for fake in ("fake", "fakeToo", "ghost", "next"):
        assert fake not in safe, (fake, safe)
    assert "repo.next" in _handlers(_item(items, "GET /next")), items


def test_first_four_receivers_follow_source_order_without_fake_slot():
    items = _route_items(ORDER_SRC, "javascript")
    ordered = _handlers(_item(items, "GET /ordered"))
    # duplicate `alpha` and the false `fake` consume no slot; cap stays 4.
    assert ordered == "repo.alpha, repo.beta, repo.gamma, repo.delta", ordered
    assert "fake" not in ordered and "epsilon" not in ordered, ordered


class _StubQuery:
    """The slice of the LanceDB query API that ``load_state`` actually uses.

    Attribute names come from the external API, so they are resolved
    dynamically instead of being declared as local methods.
    """

    def __init__(self, rows):
        self._rows = rows

    def __getattr__(self, name):
        if name in ("where", "limit", "select"):
            return lambda *_args, **_kwargs: self
        if name == "to_list":
            return lambda: list(self._rows)
        raise AttributeError(name)


class _StubTable:
    def __init__(self, rows):
        self._rows = rows

    def search(self):
        return _StubQuery(self._rows)


def _consumed_routes(src, lang, project):
    """Feed REAL extractor output into the REAL ``load_state`` consumer."""
    result = ip.extract_all_chunks("src/fixture.ts", src, lang)
    rows = [{"path": "src/fixture.ts", "type": "contract", "text": text,
             "branch": "develop", "indexed_at": "2026-12-16T00:00:00+00:00"}
            for text in result["contracts"] if text.startswith("ROUTES:")]
    data = tr.load_state(_StubTable(rows), project)
    return {f"{r['verb']} {r['route']}": r for r in data["rutas"]}


def test_load_state_sees_put_update_and_no_false_nest_neighbour(_restore_load_state_cache):
    put = _consumed_routes(PUT_SRC, "typescript", "put-fixture")["PUT /:id"]
    assert "update" in put["handlers"], put
    assert "ownsNotebook" in put["handlers"], put
    assert "moveToTrash" not in put["handlers"], put

    nest = _consumed_routes(NEST_SRC, "typescript", "nest-fixture")["POST /coupons"]
    assert "createCoupon" in nest["handlers"], nest
    for neighbour in ("listCoupons", "getCoupon", "updateCoupon", "deleteCoupon"):
        assert neighbour not in nest["handlers"], (neighbour, nest)


def test_load_state_sees_same_line_and_multiline_handlers(_restore_load_state_cache):
    sm = _consumed_routes(SAME_LINE_SRC, "javascript", "same-line-fixture")
    # load_state keeps only the last dotted segment of each handler name.
    assert "alpha" in sm["GET /alpha"]["handlers"], sm
    assert "beta" not in sm["GET /alpha"]["handlers"], sm
    assert "beta" in sm["GET /beta"]["handlers"], sm
    assert "alpha" not in sm["GET /beta"]["handlers"], sm

    ml = _consumed_routes(MULTILINE_CALLBACK_SRC, "javascript", "multiline-fixture")
    assert "deploy" in ml["POST /deploy"]["handlers"], ml
    assert "cleanup" not in ml["POST /deploy"]["handlers"], ml


def test_oneline_and_named_handlers_do_not_borrow_calls():
    items = _route_items(ONELINE_SRC, "javascript")
    ping = _item(items, "GET /ping")
    assert "repo.ping" in ping, ping
    assert "repo.next" not in ping, ping
    put = _item(items, "PUT /:id")
    assert "repo.update" not in put, put
    assert "repo.remove" not in put, put
