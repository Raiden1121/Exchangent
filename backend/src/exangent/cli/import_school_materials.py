"""Build a local metadata index from a Google Drive school-material export."""

import argparse
import json
import sys
from pathlib import Path

from exangent.adapters.school_store import SchoolStore
from exangent.config import ROOT
from exangent.services.school_import import scan_material_root


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="Unzipped country/school material root")
    parser.add_argument("--report", required=True, type=Path, help="Local JSON import report path")
    parser.add_argument(
        "--db",
        type=Path,
        default=ROOT / ".local" / "exangent.sqlite",
        help="SQLite database path (defaults to the app's local database)",
    )
    parser.add_argument("--aliases", type=Path, help="Optional local JSON country/school alias map")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    aliases = {}
    if args.aliases:
        aliases = json.loads(args.aliases.read_text(encoding="utf-8"))
        if not isinstance(aliases, dict):
            raise ValueError("alias file must contain a JSON object")
    report = scan_material_root(args.root, SchoolStore(args.db), aliases=aliases)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"report": str(args.report), "counts": report.counts}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
