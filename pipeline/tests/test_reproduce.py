"""The reproducibility check's fingerprinting and comparison."""
from pipeline import reproduce


def make(tmp_path, files):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp_path


def test_identical_releases_match(tmp_path):
    a = make(tmp_path / "a", {"rankings/x/1.json": "[1]", "matrix.json": "{}", "manifest.json": "one"})
    b = make(tmp_path / "b", {"rankings/x/1.json": "[1]", "matrix.json": "{}", "manifest.json": "two"})
    assert reproduce.compare(reproduce.digest(a), reproduce.digest(b)) == []      # manifest is not compared


def test_a_changed_ranking_file_is_reported(tmp_path):
    a = make(tmp_path / "a", {"rankings/x/1.json": "[1]"})
    b = make(tmp_path / "b", {"rankings/x/1.json": "[2]"})
    assert reproduce.compare(reproduce.digest(a), reproduce.digest(b)) == ["changed: rankings/x/1.json"]


def test_site_stage_files_are_not_expected_from_a_data_rebuild(tmp_path):
    a = make(tmp_path / "a", {"matrix.json": "{}", "rank_changes.json": "[]", "rank_history.json": "[]"})
    b = make(tmp_path / "b", {"matrix.json": "{}"})
    assert reproduce.compare(reproduce.digest(a), reproduce.digest(b)) == []


def test_missing_and_new_files_are_reported(tmp_path):
    a = make(tmp_path / "a", {"a.json": "1"})
    b = make(tmp_path / "b", {"b.json": "1"})
    assert reproduce.compare(reproduce.digest(a), reproduce.digest(b)) == ["missing after rebuild: a.json", "new after rebuild: b.json"]


def test_bulk_files_are_skipped_but_ranking_rows_are_compared(tmp_path):
    import duckdb
    for name, v in (("a", 1), ("b", 2)):
        d = tmp_path / name / "bulk"
        d.mkdir(parents=True)
        duckdb.connect().execute(f"COPY (SELECT {v} AS rank) TO '{(d / 'ranking_results.parquet').as_posix()}' (FORMAT parquet)")
        (d / "other.csv.gz").write_bytes(name.encode())                          # bytes differ, ignored
    da, db = reproduce.digest(tmp_path / "a"), reproduce.digest(tmp_path / "b")
    assert "bulk/other.csv.gz" not in da
    assert reproduce.compare(da, db) == ["changed: bulk/ranking_results (rows)"]
