#!/usr/bin/env python3
"""
`verify_file` has to tell the truth in BOTH directions.

A false positive (an invented error) is the worst of the two: the agent starts
"fixing" code that is fine, and the contract forbids it from ignoring the
verifier. The three there were:

  · a fixed `--module commonjs` => TS1343 on `import.meta` of any ESM file that
    compiles perfectly.
  · `paths` cannot be passed on the CLI => TS2307 on every aliased import
    (`@core/*`), which is the de facto standard in Nest.
  · without a local TypeScript, `npx tsc` falls into npm's joke `tsc` package and
    its rc=1 was reported as a compilation failure.

And a false negative is just as bad the other way, so each case also checks
that the REAL errors still come out.

Run: ./venv_v9/bin/python test_verify_tsconfig.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root
import novus_mcp as M

failures = []


def ok(cond, name, detail=""):
    print(f"  {'✅' if cond else '❌'} {name}")
    if detail:
        print(f"      {detail}")
    if not cond:
        failures.append(name)


def project(files: dict) -> str:
    root = tempfile.mkdtemp(prefix="novus-verify-test-")
    for rel, content in files.items():
        target = os.path.join(root, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)
    return root


CFG_CLIENT = json.dumps({
    "compilerOptions": {"module": "ESNext", "moduleResolution": "bundler",
                        "jsx": "react-jsx", "strict": True},
    "include": ["src/client/**/*", "src/shared/**/*"],
    "exclude": ["node_modules", "dist"],
})
CFG_SERVER = json.dumps({
    "compilerOptions": {"module": "NodeNext", "moduleResolution": "NodeNext",
                        "strict": True},
    "include": ["src/server/**/*", "src/shared/**/*"],
    "exclude": ["node_modules", "dist"],
})

print("\n[1] The tsconfig that governs the file is chosen by its PATH")
# The client/server split with a single package.json is done this way, and
# notes-app has no tsconfig.json: picking one fixed is picking the wrong one
# half the time.
root = project({
    "tsconfig.client.json": CFG_CLIENT,
    "tsconfig.server.json": CFG_SERVER,
    "src/server/repo.ts": "export const a = import.meta.url;\n",
    "src/client/ui.tsx": "export const b = 1;\n",
})
cfg_srv = M._tsconfig_para(os.path.join(root, "src/server/repo.ts"), root)
cfg_cli = M._tsconfig_para(os.path.join(root, "src/client/ui.tsx"), root)
ok(cfg_srv and os.path.basename(cfg_srv) == "tsconfig.server.json",
   "a file from src/server picks the server tsconfig",
   f"-> {cfg_srv and os.path.basename(cfg_srv)}")
ok(cfg_cli and os.path.basename(cfg_cli) == "tsconfig.client.json",
   "a file from src/client picks the client one",
   f"-> {cfg_cli and os.path.basename(cfg_cli)}")
opts = M._tsconfig_options(cfg_srv)
ok(opts.get("module") == "NodeNext",
   "and from there comes the real module, not an invented commonjs",
   f"module={opts.get('module')}")

print("\n[2] The `include` glob cannot cross the slashes")
# With fnmatch, "src/client/**/*" matches src/server/repo.ts, because its `*`
# goes through directories. That would be silently picking the wrong tsconfig.
import re as _re

ok(not _re.match(M._ts_glob_a_regex("src/client/**/*"), "src/server/repo.ts"),
   "src/client/**/* does NOT match src/server/repo.ts")
ok(bool(_re.match(M._ts_glob_a_regex("src/client/**/*"), "src/client/a/b/c.ts")),
   "but it does at any depth under src/client")
ok(bool(_re.match(M._ts_glob_a_regex("src/server"), "src/server/x.ts")),
   "a pattern with no wildcards is a directory: it includes what is below")

print("\n[3] `exclude` wins over `include`")
root2 = project({
    "tsconfig.json": json.dumps({
        "compilerOptions": {"module": "ESNext"},
        "include": ["src/**/*"],
        "exclude": ["src/generado/**/*"],
    }),
    "src/a.ts": "export const a = 1;\n",
    "src/generado/b.ts": "export const b = 1;\n",
})
ok(M._tsconfig_para(os.path.join(root2, "src/a.ts"), root2) is not None,
   "an included file finds its tsconfig")
ok(M._tsconfig_para(os.path.join(root2, "src/generado/b.ts"), root2) is None,
   "an excluded file is claimed by nobody")

print("\n[4] The `extends` chain is resolved")
# In a monorepo or with @tsconfig/node20 the `module` lives in the base.
root3 = project({
    "base/tsconfig.base.json": json.dumps({
        "compilerOptions": {"module": "NodeNext", "strict": True,
                            "target": "ES2020"},
    }),
    "tsconfig.json": json.dumps({
        "extends": "./base/tsconfig.base.json",
        "compilerOptions": {"target": "ES2022"},
    }),
    "src/a.ts": "export const a = 1;\n",
})
o3 = M._tsconfig_options(os.path.join(root3, "tsconfig.json"))
ok(o3.get("module") == "NodeNext", "it inherits what only the base declares",
   f"module={o3.get('module')}")
ok(o3.get("target") == "ES2022", "and the child wins where it overrides the base",
   f"target={o3.get('target')}")

print("\n[5] A tsconfig is JSONC, not JSON")
root4 = project({
    "tsconfig.json": '''{
  // a line comment
  "compilerOptions": {
    /* and a block one */
    "module": "ESNext",
    "paths": { "@app/*": ["src/*"] },   // with a trailing comma below
  },
}''',
})
o4 = M._tsconfig_options(os.path.join(root4, "tsconfig.json"))
ok(o4.get("module") == "ESNext",
   "it survives comments and trailing commas", f"module={o4.get('module')}")
root5 = project({
    "tsconfig.json": json.dumps({
        "compilerOptions": {"module": "ESNext",
                            "comentario": "ver https://algo/x#y"},
    }),
})
o5 = M._tsconfig_options(os.path.join(root5, "tsconfig.json"))
ok(o5.get("comentario") == "ver https://algo/x#y",
   "a // INSIDE a string is not a comment",
   f"-> {o5.get('comentario')!r}")

print("\n[6] The bridge lives inside the project and is deleted")
root6 = project({
    "tsconfig.json": json.dumps({"compilerOptions": {"module": "NodeNext"}}),
    "src/a.ts": "export const a = 1;\n",
})
os.makedirs(os.path.join(root6, "node_modules"), exist_ok=True)
file6 = os.path.join(root6, "src/a.ts")
bridge = M._tsconfig_puente(file6, root6)
ok(bridge is not None, "a bridge is generated when there is a tsconfig")
# @types discovery starts from the config's directory and goes up looking for
# node_modules/@types: from /var/folders it finds nothing and the NodeJS
# namespace is lost in files that compile.
ok(bridge and os.path.realpath(bridge).startswith(os.path.realpath(root6)),
   "and it lives INSIDE the project, so @types resolves as when compiling",
   f"-> {bridge and os.path.relpath(bridge, root6)}")
with open(bridge, encoding="utf-8") as _f:
    content = json.load(_f)
ok(content.get("extends") == os.path.abspath(
       os.path.join(root6, "tsconfig.json")),
   "it extends the project tsconfig by absolute path")
ok(content.get("files") == [os.path.abspath(file6)],
   "and narrows the check to that single file")
ok(content["compilerOptions"].get("composite") is False,
   "it turns composite off: a composite project rejects --noEmit (TS6304)")
M._run_verifier_sync(["true"], root6, bridge)
ok(not os.path.exists(bridge), "the runner deletes it after running")
M._run_verifier_sync(["false"], root6, bridge)
ok(True, "deleting it twice does not blow up")
# Without a tsconfig there is no bridge: it continues with loose flags.
root7 = project({"src/a.ts": "export const a = 1;\n"})
ok(M._tsconfig_puente(os.path.join(root7, "src/a.ts"), root7) is None,
   "without a tsconfig there is no bridge (it falls back to flags)")

print("\n[7] Integration with the real tsc")
_tsc = None
for _cand in tuple(x for x in (os.environ.get("NOVUS_TEST_NODE_MODULES", ""),) if x):
    if os.path.isfile(os.path.join(_cand, ".bin", "tsc")):
        _tsc = _cand
        break
if not _tsc:
    print("  ⏭️  skipped: there is no local TypeScript at hand")
else:
    root8 = project({
        # With NodeNext, whether a .ts is ESM or CJS is decided by the `type` of
        # the nearest package.json. Without this, `import.meta` gives TS1470 and
        # the fixture would be lying, not the code.
        "package.json": json.dumps({"name": "fx", "type": "module"}),
        "tsconfig.json": json.dumps({
            # ESNext + bundler is the real tandem of a front end with Vite (and
            # the one in notes-app's tsconfig.client.json): it accepts
            # `import.meta` and aliases without extension. With NodeNext one
            # would have to write '@app/dep.js', and then the fixture would be
            # testing something else.
            "compilerOptions": {"module": "ESNext",
                                "moduleResolution": "bundler",
                                "strict": True, "baseUrl": ".",
                                "paths": {"@app/*": ["src/*"]}},
            "include": ["src/**/*"],
        }),
        "src/dep.ts": "export const field_value: number = 1;\n",
        # import.meta: what the fixed commonjs turned into TS1343.
        # @app/* alias: what cannot be passed on the CLI.
        "src/good.ts": ("import { field_value } from '@app/dep';\n"
                        "export const url = import.meta.url;\n"
                        "export const n: number = field_value;\n"),
        "src/bad.ts": ("import { field_value } from '@app/dep';\n"
                       "export const s: string = field_value;\n"),
    })
    os.symlink(_tsc, os.path.join(root8, "node_modules"))

    def run(rel):
        spec = M._verifier_for_typescript(os.path.join(root8, rel), root8)
        r = M._run_verifier_sync(spec["cmd"], root8, spec.get("cleanup"))
        output = "" if isinstance(r, str) else (r.stdout or "") + (r.stderr or "")
        return (0 if isinstance(r, str) else r.returncode), output

    rc_good, out_good = run("src/good.ts")
    ok(rc_good == 0, "an ESM file with import.meta and aliases COMPILES",
       out_good.strip()[:160] or "no errors")
    rc_bad, out_bad = run("src/bad.ts")
    ok(rc_bad != 0 and "TS2322" in out_bad,
       "and a real type error still comes out",
       out_bad.strip()[:160])

    # The flags fallback, without a tsconfig but with tsc.
    root9 = project({"src/bad.ts": 'export const n: number = "x";\n'})
    os.symlink(_tsc, os.path.join(root9, "node_modules"))
    spec9 = M._verifier_for_typescript(os.path.join(root9, "src/bad.ts"), root9)
    ok(spec9 is not None and "-p" not in spec9["cmd"],
       "without a tsconfig it verifies by flags, not by bridge")
    r9 = M._run_verifier_sync(spec9["cmd"], root9, spec9.get("cleanup"))
    ok(not isinstance(r9, str) and r9.returncode != 0,
       "and it catches the error too")

print("\n[8] Without a real TypeScript: SKIP, not an invented failure")
_before = dict(M._TSC_GLOBAL_OK)
try:
    root10 = project({
        "tsconfig.json": json.dumps({"compilerOptions": {"module": "ESNext"}}),
        "src/a.ts": "export const a = 1;\n",
    })
    M._TSC_GLOBAL_OK[root10] = False
    spec10 = M._verifier_for_typescript(os.path.join(root10, "src/a.ts"), root10)
    ok(spec10 is None,
       "no verifier is returned, so the flow emits VERIFY_SKIP")
    leftovers = [f for f in os.listdir(root10) if f.startswith(".novus-verify-")]
    ok(not leftovers, "and the bridge already created is not left orphaned", f"leftovers={leftovers}")
    reason, detail = M._verify_skip_diagnosis(".ts", root10)
    ok(reason == "verifier_not_installed" and "no es TypeScript" in detail,
       "the skip reason names the joke package")
finally:
    M._TSC_GLOBAL_OK.clear()
    M._TSC_GLOBAL_OK.update(_before)

print("\n[9] The global `tsc` of this machine")
real = M._tsc_global_es_typescript()
print(f"  ℹ️  npx --no-install tsc {'IS' if real else 'is NOT'} TypeScript")
ver = shutil.which("tsc")
if ver:
    try:
        out = subprocess.run([ver, "--version"], capture_output=True,
                             text=True, timeout=20, check=False).stdout.strip()
        print(f"      tsc on PATH: {ver} -> {out[:60]!r}")
    except (OSError, subprocess.SubprocessError):
        pass

print("\n" + "=" * 60)
if failures:
    print(f"❌ {len(failures)} FAILURES")
    for f in failures:
        print("  •", f)
    sys.exit(1)
print("✅ VERIFY_FILE TELLS THE TRUTH IN BOTH DIRECTIONS")
