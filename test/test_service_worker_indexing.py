"""Service workers are code: `public/**` must not hide them from the RAG.

Observed on an indexed app: `public/sw.js` holds the background-sync consumer,
but the pack excluded it, so the health section declared a false GAP ("no
consumer drains the queue") while the app did have one.
"""
import index_project as ip
import novus_pack


def test_service_worker_survives_public_exclusion(tmp_path):
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "sw.js").write_text("self.addEventListener('sync', () => {});\n")
    (tmp_path / "public" / "logo.svg").write_text("<svg></svg>\n")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.ts").write_text("export const main = 1;\n")

    packed = dict(novus_pack.pack_files(str(tmp_path)))

    assert "public/sw.js" in packed
    assert "public/logo.svg" not in packed
    assert "src/main.ts" in packed


def test_should_ignore_keeps_sw_only():
    assert ip.should_ignore("public/sw.js") is False
    assert ip.should_ignore("public/service-worker.js") is False
    assert ip.should_ignore("public/logo.svg") is True


def test_walk_keeps_public_directory_with_service_worker(tmp_path):
    (tmp_path / "public").mkdir()
    (tmp_path / "public" / "sw.js").write_text("self.addEventListener('sync', () => {});\n")

    assert "public" in ip.prune_walk_dirs(["public", "src"], str(tmp_path))
