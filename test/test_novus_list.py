"""`novus-rag list` reports the current on-disk size of the active DB."""
import novus_list


def test_database_size_line(tmp_path):
    (tmp_path / "code_index.lance").write_bytes(b"x" * (1024 * 1024))
    line = novus_list.database_size_line(str(tmp_path))
    assert line is not None
    assert "GiB" in line
    assert str(tmp_path) in line


def test_remote_db_has_no_local_size():
    assert novus_list.database_size_line("s3://bucket/index") is None


def test_missing_db_has_no_size(tmp_path):
    assert novus_list.database_size_line(str(tmp_path / "absent")) is None
