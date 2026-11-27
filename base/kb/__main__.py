"""Command line entry point for importing, indexing, validating and serving the KB."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from uuid import UUID

import uvicorn
from qdrant_client import models
from sqlalchemy import select

from kb.config import settings
from kb.db import SessionLocal
from kb.import_corpus import import_corpus
from kb.indexing import activate_indexed_version, ensure_collection, index_corpus_version
from kb.hybrid import collection_for_version
from kb.models import CorpusVersion
from kb.repository import get_active_corpus_version


def _read_control_checks(path: Path | None) -> list[tuple[str, str, UUID]]:
    if path is None:
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise ValueError("control checks must be a non-empty JSON list")
    checks = []
    for item in raw:
        if not isinstance(item, dict) or not all(item.get(key) for key in ("engine_model", "text", "expected_fragment_id")):
            raise ValueError("each control check needs engine_model, text, expected_fragment_id")
        checks.append((str(item["engine_model"]), str(item["text"]), UUID(item["expected_fragment_id"])))
    return checks


def _cmd_import(args: argparse.Namespace) -> None:
    with SessionLocal() as session, session.begin():
        name = import_corpus(session, args.pdf_dir, revision_tag=args.revision_tag)
    print(f"Imported {name}; it is not active until indexed and validated.")


def _resolve_version(session, name: str | None) -> CorpusVersion:
    version = (
        session.scalar(select(CorpusVersion).where(CorpusVersion.name == name))
        if name
        else session.scalar(select(CorpusVersion).order_by(CorpusVersion.created_at.desc()))
    )
    if version is None:
        raise LookupError("No corpus version found; run `python -m kb import` first")
    return version


def _cmd_index(args: argparse.Namespace) -> None:
    checks = _read_control_checks(args.control_checks)
    with SessionLocal() as session:
        with session.begin():
            version = _resolve_version(session, args.version)
            count = index_corpus_version(session, version.id)
            if args.activate:
                if not checks:
                    raise ValueError("activation requires --control-checks with at least one expected fragment")
                activate_indexed_version(session, version.id, control_queries=checks)
        print(f"Indexed {count} fragments for {version.name}" + (" and activated it." if args.activate else "."))


def _cmd_activate(args: argparse.Namespace) -> None:
    checks = _read_control_checks(args.control_checks)
    with SessionLocal() as session, session.begin():
        version = _resolve_version(session, args.version)
        activate_indexed_version(session, version.id, control_queries=checks)
    print(f"Activated indexed corpus version {version.name}.")


def _cmd_serve(_args: argparse.Namespace) -> None:
    # Do not bind a port until the active revision has a usable Qdrant index.
    with SessionLocal() as session:
        version = get_active_corpus_version(session)
        if version is None:
            raise RuntimeError("no active corpus; import, index and validate a revision first")
        client = ensure_collection(version_id=version.id)
        collection = collection_for_version(str(version.id))
        indexed = client.count(
            collection_name=collection,
            count_filter=models.Filter(must=[
                models.FieldCondition(
                    key="corpus_version_id",
                    match=models.MatchValue(value=str(version.id)),
                )
            ]),
            exact=True,
        ).count
        if indexed < 1:
            raise RuntimeError(f"active corpus {version.name} has no Qdrant points")
    uvicorn.run("kb.api:app", host=settings.app_host, port=settings.app_port, factory=False)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m kb")
    sub = parser.add_subparsers(dest="command", required=True)
    import_parser = sub.add_parser("import", help="validate and import the PDF corpus")
    import_parser.add_argument("--pdf-dir", type=Path, default=Path(settings.pdf_root))
    import_parser.add_argument("--revision-tag", help="create an explicitly named inactive revision")
    import_parser.set_defaults(func=_cmd_import)
    index_parser = sub.add_parser("index", help="index a corpus revision in Qdrant")
    index_parser.add_argument("--version", help="corpus version name; defaults to newest revision")
    index_parser.add_argument("--activate", action="store_true", help="activate after count and control checks pass")
    index_parser.add_argument("--control-checks", type=Path, help="JSON list of engine_model/text/expected_fragment_id")
    index_parser.set_defaults(func=_cmd_index)
    activate_parser = sub.add_parser("activate", help="validate and activate an already indexed corpus revision")
    activate_parser.add_argument("--version", required=True, help="explicit corpus version name")
    activate_parser.add_argument("--control-checks", type=Path, required=True, help="known-answer control queries")
    activate_parser.set_defaults(func=_cmd_activate)
    serve_parser = sub.add_parser("serve", help="serve the active corpus with FastAPI")
    serve_parser.set_defaults(func=_cmd_serve)
    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        print(f"kb {args.command} failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
