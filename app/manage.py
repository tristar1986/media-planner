"""Offline management commands for media-planner: python -m app.manage <command>."""
import argparse
import sys
from pathlib import Path

from sqlalchemy.engine import Engine
from sqlmodel import Session

from app.db import engine, init_db
from app.services.importer import apply_import, parse_workbook


def import_xlsx_cmd(db: Session, args) -> None:
    path = Path(args.path)
    if not path.is_file():
        sys.exit(f"File not found: {path}")
    preview = parse_workbook(str(path))
    print(
        f"Parsed {len(preview.rows)} items "
        f"(movies={preview.counts_by_type.get('movie', 0)}, tv={preview.counts_by_type.get('tv', 0)})"
    )
    print(f"People columns: {', '.join(preview.people_codes) or '(none)'}")
    print(f"Skipped sheets: {', '.join(preview.skipped_sheets) or '(none)'}")
    print(f"Statuses: {preview.counts_by_status}")
    for w in preview.warnings:
        print(f"WARN: {w}")
    if args.dry_run:
        print("DRY RUN: no changes written.")
        return
    result = apply_import(db, preview, update_existing=args.update_existing)
    print(
        f"DONE: created={result.created_items}, updated={result.updated_items}, "
        f"skipped_duplicates={result.skipped_duplicates}, ratings={result.ratings_written}, "
        f"created_people={result.created_people}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.manage")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import-xlsx", help="import Movies and TV Shows from an .xlsx spreadsheet")
    imp.add_argument("path", help="path to .xlsx file")
    imp.add_argument("--dry-run", action="store_true", help="preview without writing to the database")
    imp.add_argument("--update-existing", action="store_true", help="update items with matching title and type")
    imp.set_defaults(handler=import_xlsx_cmd)
    return parser


def main(argv: list[str] | None = None, db_engine: Engine = engine) -> None:
    args = build_parser().parse_args(argv)
    init_db(db_engine)
    with Session(db_engine) as db:
        args.handler(db, args)


if __name__ == "__main__":
    main()
