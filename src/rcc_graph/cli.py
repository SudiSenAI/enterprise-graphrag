"""Command line for pipeline stages and operations. Each ECS task runs one of these commands."""

from __future__ import annotations

import argparse
import logging
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

from rcc_graph.config import get_settings
from rcc_graph.observability import configure_logging, correlation_id

log = logging.getLogger("rcc_graph.cli")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rcc", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    def staged(name: str, text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text)
        command.add_argument("--run-id", required=True, help="Same ID for every stage and retry of one run")
        return command

    build = staged("build", "Read the sources and write a candidate graph")
    # Step Functions cannot leave an argument out, so it always passes --force=true or --force=false.
    build.add_argument(
        "--force",
        nargs="?",
        const="true",
        default="false",
        choices=("true", "false"),
        help="Rebuild even if no source changed",
    )
    build.add_argument("--snapshot-key", default="", help="Use a snapshot ZIP in object storage as the source")
    staged("extract", "Turn queued text into grounded claims with the local model")
    staged("publish", "Load, embed, verify and activate the candidate")

    run = commands.add_parser("run", help="All stages in one process, for local use")
    run.add_argument("--force", action="store_true")
    seed = commands.add_parser("seed", help="Publish a graph snapshot ZIP from disk")
    seed.add_argument("zip", type=Path)
    rollback = commands.add_parser("rollback", help="Make an earlier revision live again")
    rollback.add_argument("version")
    commands.add_parser("status", help="Show the live revision and its history")
    audit = commands.add_parser("audit", help="Write the DIT revenue audit of the live revision as HTML")
    audit.add_argument("output", type=Path)
    key = commands.add_parser("new-api-key", help="Create an API key and its RCC_API_KEYS entry")
    key.add_argument("id")
    key.add_argument("--role", choices=("reader", "admin"), default="reader")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "new-api-key":
        return _new_api_key(args.id, args.role)

    settings = get_settings()
    configure_logging(settings.log_level)
    run_id = getattr(args, "run_id", None) or f"{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    correlation_id.set(run_id)
    try:
        _dispatch(args, run_id)
    except Exception:
        log.exception("command failed", extra={"command": args.command})
        return 1
    return 0


def _dispatch(args: argparse.Namespace, run_id: str) -> None:
    from rcc_graph.pipeline import stages
    from rcc_graph.pipeline.wiring import dependencies

    deps = dependencies(get_settings())
    if args.command == "build":
        stages.build(deps, run_id, force=args.force == "true", snapshot_key=args.snapshot_key)
    elif args.command == "extract":
        stages.extract(deps, run_id)
    elif args.command == "publish":
        stages.publish(deps, run_id)
    elif args.command in ("run", "seed"):
        snapshot_key = ""
        if args.command == "seed":
            snapshot_key = "inbox/snapshots/seed.zip"
            deps.objects.put(snapshot_key, args.zip.read_bytes())
        stages.build(deps, run_id, force=getattr(args, "force", False), snapshot_key=snapshot_key)
        stages.extract(deps, run_id)
        stages.publish(deps, run_id)
    elif args.command == "rollback":
        stages.rollback(deps, run_id, args.version)
    elif args.command == "status":
        pointer = deps.revisions.active()
        print(pointer.model_dump_json(indent=2) if pointer else "Nothing is published yet.")
    elif args.command == "audit":
        from rcc_graph.finance.audit import render_audit

        pointer = deps.revisions.active()
        if pointer is None:
            raise FileNotFoundError("Nothing is published yet")
        html = render_audit(deps.revisions.load_revision(pointer.version), pointer.reference_date)
        args.output.write_text(html, encoding="utf-8", newline="\n")


def _new_api_key(identifier: str, role: str) -> int:
    from rcc_graph.services.auth import new_api_key

    key, entry = new_api_key(identifier, role)
    print("Key (shown once, give it to the caller):")
    print(f"  {key}")
    print("Entry for the RCC_API_KEYS list:")
    print(f"  {entry}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
