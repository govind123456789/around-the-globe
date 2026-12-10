"""Reproducibility check: rebuilding the release from the same raw files must give the same result.

    python -m pipeline.reproduce [--strict]

Run after a build. It records a fingerprint of the release in dist/, runs the data build again from the same
raw files into a temporary folder (dist/ is not touched), and compares. Everything is compared byte for byte (rankings, country files, matrix, sources,
attribution), except the manifest (it lists checksums of the bulk files) and the bulk tables themselves, whose
file bytes can differ without the data differing. For `ranking_results` the rows are compared instead.

The raw source files are not archived with each release, so an older release cannot be rebuilt later: this
checks the build is deterministic, which is what a rebuild from archived inputs would also depend on.
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

from .config import DIST

SKIP = {"manifest.json"}
# Written into the release folder by the site build, not by the data build, so a data rebuild never has them.
SITE_STAGE = {"rank_changes.json", "rank_history.json"}


def digest(rel_dir: Path) -> dict[str, str]:
    """sha256 of every file under a release directory, except the manifest and the bulk tables, plus a
    row-level hash of the bulk ranking_results table."""
    out: dict[str, str] = {}
    for p in sorted(rel_dir.rglob("*")):
        rel = p.relative_to(rel_dir).as_posix()
        if not p.is_file() or rel in SKIP or rel.startswith("bulk/"):
            continue
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    table = rel_dir / "bulk" / "ranking_results.parquet"
    if table.exists():
        import duckdb
        rows = duckdb.connect().execute(f"SELECT * FROM read_parquet('{table.as_posix()}') ORDER BY ALL").fetchall()
        out["bulk/ranking_results (rows)"] = hashlib.sha256(repr(rows).encode()).hexdigest()
    return out


def compare(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Human-readable differences; empty when the two builds are identical."""
    problems = [f"changed: {k}" for k in sorted(before.keys() & after.keys()) if before[k] != after[k]]
    problems += [f"missing after rebuild: {k}" for k in sorted(before.keys() - after.keys() - SITE_STAGE)]
    problems += [f"new after rebuild: {k}" for k in sorted(after.keys() - before.keys())]
    return problems


def main(argv: list[str] | None = None) -> int:
    import argparse

    from . import build_data
    ap = argparse.ArgumentParser()
    ap.add_argument("--strict", action="store_true", help="same licence gate as the release build")
    args = ap.parse_args(argv)
    releases = DIST / "v1" / "releases.json"
    if not releases.exists():
        print("No build in dist/: run the build first.", file=sys.stderr)
        return 2
    release = json.loads(releases.read_text(encoding="utf-8"))[0]["release"]
    rel_dir = DIST / "v1" / "releases" / release
    before = digest(rel_dir)
    print(f"Release {release}: {len(before)} fingerprints; rebuilding from the same raw files")
    build_data.RELEASE = release                      # a rebuild after midnight must not pick a new date
    real_dist = build_data.DIST
    with tempfile.TemporaryDirectory() as tmp:
        build_data.DIST = Path(tmp)                   # export() writes under DIST: keep the real dist/ intact
        try:
            build_data.build(strict=args.strict)
        finally:
            build_data.DIST = real_dist
        problems = compare(before, digest(Path(tmp) / "v1" / "releases" / release))
    if problems:
        print("NOT REPRODUCIBLE:\n  " + "\n  ".join(problems[:50]), file=sys.stderr)
        return 1
    print(f"Reproducible: the rebuild matches ({len(before)} fingerprints).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
