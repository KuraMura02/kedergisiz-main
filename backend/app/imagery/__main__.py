"""Command line: python -m app.imagery [status|scan|analyze] [--force] [--source NAME] [--limit N]"""

import argparse
import json
import logging

from ..db import SessionLocal, init_db
from . import service


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.imagery")
    parser.add_argument("command", choices=["status", "scan", "analyze"])
    parser.add_argument("--force", action="store_true", help="re-check areas that are not due yet")
    parser.add_argument("--source", help="kartaview | panoramax | commons | mapillary")
    parser.add_argument("--limit", type=int, help="analyze: at most N photos")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    init_db()
    if args.command == "scan":
        result = service.scan(SessionLocal, force=args.force, only=args.source)
    elif args.command == "analyze":
        result = service.analyze_pending(SessionLocal, limit=args.limit)
    else:
        with SessionLocal() as db:
            result = service.status(db)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
