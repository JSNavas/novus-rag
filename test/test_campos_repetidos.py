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
