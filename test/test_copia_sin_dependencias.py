"""A copy of the repo (worktree) without node_modules gets a clear skip, not a failure."""
import os
import subprocess

import novus_mcp as M


def _git(*a, cwd):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def test_worktree_without_node_modules_points_to_the_main_copy(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git("init", "-q", cwd=main)
    (main / "a.ts").write_text("export const a = 1;\n")
    (main / "package.json").write_text("{}")
    _git("add", ".", cwd=main)
    _git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x", cwd=main)
    (main / "node_modules").mkdir()
    copia = tmp_path / "copia"
    _git("worktree", "add", "-q", "--detach", str(copia), cwd=main)
    assert M._copia_sin_dependencias(".ts", str(copia)) == os.path.realpath(str(main)) or \
        os.path.realpath(M._copia_sin_dependencias(".ts", str(copia))) == os.path.realpath(str(main))
    razon, detalle = M._verify_skip_diagnosis(".ts", str(copia))
    assert razon == "copy_without_dependencies" and "node_modules" in detalle
    assert M._copia_sin_dependencias(".ts", str(main)) is None
    assert M._copia_sin_dependencias(".md", str(copia)) is None
