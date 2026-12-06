import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(
    _os.path.abspath(__file__))))  # repository root: tests live in test/
#!/usr/bin/env python3
"""V11.9.101 — the row cache cannot survive a reindex.

The bug: `_lancedb_cache` keeps results for 5 minutes and the `commit_sha`
travels inside those rows. After `novus-rag update` the table was already
refreshed, but a HIT returned rows from the previous index and
`_branch_moved()` compared the old sha against the new HEAD: "la rama se
movio" over a fresh index.

This checks that `_get_table()` drops the cache when the dataset version
changes, and that it does NOT drop it when it does not change (the cache must
serve).
"""
import sys

import novus_mcp as M


class FakeTable:
    def __init__(self, version):
        self.v = version
        self.checkouts = 0

    def checkout_latest(self):
        self.checkouts += 1

    @property
    def version(self):
        return self.v


def _state(table, seen_version):
    M._table = table
    M._table_version = seen_version
    M._lancedb_cache.clear()
    M._lancedb_cache["k"] = (["old row"], 1e18)  # far TTL: does not expire


def case(name, table, seen_version, should_empty):
    _state(table, seen_version)
    M._get_table()
    empty = not M._lancedb_cache
    ok = empty == should_empty
    print(f"  {'✅' if ok else '❌'} {name}")
    print(f"      cache {'emptied' if empty else 'intact'}"
          f" (expected: {'emptied' if should_empty else 'intact'})")
    return ok


def stamp_case():
    """`reseat_branch` stamps the WHOLE branch, not only the reindexed part.

    It is the other side of the same bug: the cache served old shas, and the
    index produced them. If this stops stamping, the MCP goes back to rejecting
    for "rama movida" after every commit.
    """
    import index_project as I
    print("\n[6] Re-stamping the branch after an incremental")
    seen = {}

    class StampTable:
        def update(self, where, values):
            seen["where"] = where
            seen["values"] = values
            return type("R", (), {"rows_updated": 758})()

    n = I.reseat_branch(StampTable(), "example-app", "main", "28e8fb6cabc")
    ok = (n == 758
          and seen["values"] == {"commit_sha": "28e8fb6cabc"}
          and "project = 'example-app'" in seen["where"]
          and "branch = 'main'" in seen["where"]
          and "path" not in seen["where"])  # the whole branch, not one file
    print(f"  {'✅' if ok else '❌'} stamps the whole branch, without filtering by path")
    print(f"      where={seen.get('where')!r} rows={n}")

    class BrokenTable:
        def update(self, where, values):
            raise RuntimeError("missing column")

    n2 = I.reseat_branch(BrokenTable(), "P", "main", "abc")
    ok2 = n2 == 0
    print(f"  {'✅' if ok2 else '❌'} a failure returns 0 and warns, it does not fake success")

    n3 = I.reseat_branch(StampTable(), "P", "main", "")
    ok3 = n3 == 0
    print(f"  {'✅' if ok3 else '❌'} without a sha (repo without git) it invents none")
    return ok and ok2 and ok3


def main():
    print("=" * 60)
    print("ROW CACHE vs DATASET VERSION")
    print("=" * 60)
    res = []

    print("\n[1] The dataset was reindexed (version 3 -> 4)")
    res.append(case("discarded: those rows describe another index",
                    FakeTable(4), 3, True))

    print("\n[2] The dataset did not move (version 4 == 4)")
    res.append(case("kept: the cache is valid and saves a search",
                    FakeTable(4), 4, False))

    print("\n[3] lancedb with no readable `version`")
    class NoVersion(FakeTable):
        @property
        def version(self):
            raise AttributeError("no version")
    res.append(case("discarded: not knowing whether it changed does not allow serving it",
                    NoVersion(None), 7, True))

    print("\n[4] First call of the process (nothing seen yet)")
    res.append(case("kept: there is no reindex yet to invalidate it",
                    FakeTable(9), None, False))

    print("\n[5] The table is reopened because the refresh fails")
    class Broken(FakeTable):
        def checkout_latest(self):
            raise RuntimeError("dataset rewritten")
    _state(Broken(2), 2)
    opened = {"n": 0}
    orig = M.lancedb.connect

    class FakeDB:
        def open_table(self, _):
            opened["n"] += 1
            return FakeTable(5)

    M.lancedb.connect = lambda *_a, **_k: FakeDB()
    try:
        M._get_table()
    finally:
        M.lancedb.connect = orig
    ok = opened["n"] == 1 and not M._lancedb_cache
    print(f"  {'✅' if ok else '❌'} reopens and discards the dead view cache")
    print(f"      open_table={opened['n']} cache_empty={not M._lancedb_cache}")
    res.append(ok)

    res.append(stamp_case())

    print("\n" + "=" * 60)
    if all(res):
        print(f"✅ ALL {len(res)} CACHE CASES PASS")
        return 0
    print(f"❌ {res.count(False)} of {len(res)} CASES FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
