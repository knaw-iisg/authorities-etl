from __future__ import annotations

import argparse
from pathlib import Path

DEFAULT_DIR = Path(__file__).resolve().parent.parent.parent / "static" / "archive-names"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m authorities_etl.archive_names")
    ap.add_argument("step", choices=["extract", "match"])
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR, help=f"snapshot folder (default: {DEFAULT_DIR})")
    a = ap.parse_args(argv)
    if a.step == "extract":
        from .extract import run
    else:
        from .match import run
    run(a.dir)


if __name__ == "__main__":
    main()
