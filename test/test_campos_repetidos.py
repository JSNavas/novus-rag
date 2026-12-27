"""The same property read returned under several names is flagged; legitimate repeats are not."""
import task_resolver as t


def test_flags_one_value_under_two_names():
    src = ("  return {\n    currentStreak: streak.current,\n    bestStreak: streak.best,\n"
           "    currentStreakDays: streak.current,\n    longestStreak: streak.best,\n  };\n")
    assert [(ln, k) for ln, k, _ in t.duplicate_fields(src)] == [(4, "currentStreakDays"), (5, "longestStreak")]


def test_shared_variables_literals_and_other_objects_pass():
    src = ("const a = {\n  createdAt: now,\n  updatedAt: now,\n  active: 0,\n  archived: 0,\n  x: row.total,\n};\n"
           "const b = {\n  y: row.total,\n};\n")
    assert t.duplicate_fields(src) == []


def test_typed_parameters_in_two_python_functions_pass():
    src = ("def first(\n    client: httpx.Client,\n) -> None:\n    pass\n\n"
           "def second(\n    client: httpx.Client,\n) -> None:\n    pass\n")
    assert t.duplicate_fields(src) == []


def test_real_object_after_python_signatures_is_still_flagged():
    src = ("def first(\n    client: httpx.Client,\n) -> None:\n    pass\n\n"
           "const payload = {\n  current: streak.current,\n  currentCopy: streak.current,\n};\n")
    assert [(ln, k) for ln, k, _ in t.duplicate_fields(src)] == [(8, "currentCopy")]


def test_python_signature_parens_in_string_and_comment_keep_body_findings():
    src = ("def build(\n"
           '    delim: str = "(",  # opening paren in a comment (\n'
           "):\n"
           "    return {\n"
           "        primary: row.total,\n"
           "        duplicate: row.total,\n"
           "    }\n")
    assert [(ln, k) for ln, k, _ in t.duplicate_fields(src)] == [(6, "duplicate")]


def test_incomplete_python_signature_does_not_suppress_rest():
    src = ("def build(\n"
           '    delim: str = "(",\n'
           "const payload = {\n"
           "  current: streak.current,\n"
           "  currentCopy: streak.current,\n"
           "};\n")
    assert [(ln, k) for ln, k, _ in t.duplicate_fields(src)] == [(5, "currentCopy")]
