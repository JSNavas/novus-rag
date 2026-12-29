"""The review does not block correct code: text that looks like code, borrowed names, nouns."""
import pytest

import naming
import qa_review
import task_resolver

VERB_FIRST = naming.pattern([
    "create_order", "update_order", "update_stock", "delete_order", "get_client", "get_order", "validate_payment",
    "run_controls", "run_calibration", "publish_records", "publish_graph", "save_index", "calculate_total"])


@pytest.mark.parametrize("name", [
    "storage_change", "_only_this_change", "_change_request_note", "merge_insert", "_prepare_review", "_git_show",
    "_emit_state", "order_list", "is_new"])
def test_names_that_are_right_are_not_reported(name):
    assert naming.review_name(name, VERB_FIRST) == []


@pytest.mark.parametrize("name, suggested", [
    ("order_update", "update_order"), ("order_delete", "delete_order"), ("change_order", "update_order"),
    ("eliminar_order", "delete_order"), ("remove_order", None), ("change_password", "update_password")])
def test_names_that_break_the_pattern_still_are(name, suggested):
    verbs = {**VERB_FIRST["verbs"], "delete": {**VERB_FIRST["verbs"]["delete"], "count": 2}}
    found = naming.review_name(name, {**VERB_FIRST, "verbs": verbs})
    assert len(found) == 1
    assert suggested is None or f"`{suggested}`" in found[0]


def test_a_project_that_writes_the_verb_last_keeps_its_rule():
    last = naming.pattern(["orderUpdate", "orderDelete", "orderCreate", "userUpdate", "userDelete", "userCreate",
                           "clientGet", "clientUpdate"])
    assert "`orderList`" not in "".join(naming.review_name("orderList", last))
    assert naming.review_name("deleteClient", last)


@pytest.mark.parametrize("line", [
    # A generator writes a TypeScript method; {bt} is a backtick.
    """        f"    const query = {bt}SELECT * FROM orders WHERE status = '${{status}}'{bt};\\n\"""",
    """x = ("\\n  find(s) {\\n return this.db.query(`SELECT * FROM orders WHERE status = '${s}'`);\\n }")"""])
def test_sql_of_a_program_kept_in_a_string_is_not_run_here(line):
    assert not qa_review.pastes_sql(line, "src/generator.py")


@pytest.mark.parametrize("line, path", [
    ("const q = `SELECT * FROM orders WHERE status = '${status}'`;", "src/orders.ts"),
    ("return this.db.query(`DELETE FROM orders WHERE id = ${id}`);", "src/orders.service.ts"),
    ("""db.execute(f"SELECT * FROM orders WHERE status = '{status}'")""", "src/orders.py"),
    ("""rows = db.query("SELECT * FROM orders WHERE id = " + order_id)""", "src/orders.py"),
    ("""q = f"WITH x AS (SELECT id FROM t WHERE n = {n}) SELECT * FROM x\"""", "src/orders.py")])
def test_pasted_sql_is_still_found(line, path):
    assert qa_review.pastes_sql(line, path)


GENERATOR = '''TEMPLATE = """
@Get('/users/:id')
async findOne(@Param('id') id: string) { return this.repo.find(id); }
$table->string('UserName');
"""


@app.get("/orders/{order_id}")
def get_order(order_id):
    return db.query(Order).get(order_id)


SCHEMA = "CREATE TABLE user_profile (id int)"
'''


def test_code_inside_a_string_declares_nothing_and_lines_do_not_move():
    clean = naming.without_embedded_code(GENERATOR, "src/generator.py", (qa_review._ROUTE_DEF,))
    assert len(clean.splitlines()) == len(GENERATOR.splitlines())
    assert naming.new_routes(clean) == [("/orders/{order_id}", 8)]
    assert naming.bd_nuevas(clean) == ([("user_profile", 13)], [])


def test_the_real_route_next_to_it_is_still_checked():
    found = [f for f in qa_review.review_routes({"src/generator.py": GENERATOR}) if "id de la URL" in f]
    assert len(found) == 1 and "src/generator.py:8" in found[0]


def test_a_typescript_generator_is_read_the_same_way():
    text = "const tpl = `\n@Get('/a_b')\nfind() {}\n`;\n@Get('/c_d')\nfind() {}\n"
    assert naming.new_routes(naming.without_embedded_code(text, "src/gen.ts")) == [("/c_d", 5)]


@pytest.mark.parametrize("path, test", [
    ("test/test_orders.py", True), ("tests/conftest.py", True), ("src/orders.spec.ts", True),
    ("src/__tests__/a.ts", True), ("pkg/orders_test.go", True),
    ("src/orders.py", False), ("src/latest/orders.ts", False), ("src/contest.py", False)])
def test_which_files_are_tests(path, test):
    assert bool(task_resolver._TEST_FILE.search("/" + path)) is test
