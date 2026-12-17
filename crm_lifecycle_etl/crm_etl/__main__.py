"""Command line.

    python -m crm_etl run --as-of 2026-11-16            # nightly run
    python -m crm_etl analytics                         # Part C answers from the warehouse
    python -m crm_etl replay --from 2026-10-19 --to 2026-11-16 --every 7   # stage history (stretch)

Exit codes: 0 success, 1 error, 2 quality gate failed (nothing loaded).
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, timedelta
from pathlib import Path

from .analytics import run_analytics
from .config import ConfigError
from .extract import SchemaError
from .pipeline import DEFAULTS, run
from .quality import QualityGateError


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {text!r}") from None


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--data-dir", type=Path, default=DEFAULTS["data_dir"], help="folder with the five CSV files")
    p.add_argument("--db", type=Path, default=DEFAULTS["db_path"], help="SQLite warehouse file")
    p.add_argument("--out", type=Path, default=DEFAULTS["out_dir"], help="folder for queue/rejects files")
    p.add_argument("--rules", type=Path, default=DEFAULTS["rules_path"], help="rules TOML file")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crm_etl", description="CRM lifecycle ETL")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="run the pipeline for one business date")
    p_run.add_argument("--as-of", type=_date, required=True, help="the business date ('today'), YYYY-MM-DD")
    p_run.add_argument("--extract-date", type=_date, help="date the extract was taken (default: --as-of)")
    _common(p_run)

    p_rep = sub.add_parser("replay", help="build snapshots for a range of past dates from today's extract")
    p_rep.add_argument("--from", dest="start", type=_date, required=True)
    p_rep.add_argument("--to", dest="end", type=_date, required=True, help="also the extract date")
    p_rep.add_argument("--every", type=int, default=7, help="days between snapshots")
    _common(p_rep)

    p_an = sub.add_parser("analytics", help="print the Part C answers")
    p_an.add_argument("--db", type=Path, default=DEFAULTS["db_path"])
    p_an.add_argument("--write", type=Path, help="also save the answers to this Markdown file")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-5s %(message)s", datefmt="%H:%M:%S")

    try:
        if args.command == "run":
            run(args.as_of, extract_date=args.extract_date, data_dir=args.data_dir, db_path=args.db,
                out_dir=args.out, rules_path=args.rules)
        elif args.command == "replay":
            if args.start > args.end or args.every < 1:
                parser.error("--from must not be after --to, and --every must be at least 1")
            days = [args.start + timedelta(days=n) for n in range(0, (args.end - args.start).days, args.every)]
            for day in days + [args.end]:
                # Past days go to the warehouse only; queue files always describe the latest day.
                run(day, extract_date=args.end, data_dir=args.data_dir, db_path=args.db, out_dir=args.out,
                    rules_path=args.rules, write_files=day == args.end)
        else:
            if not Path(args.db).is_file():
                print(f"No warehouse at {args.db}. Run 'python -m crm_etl run --as-of YYYY-MM-DD' first.", file=sys.stderr)
                return 1
            report = run_analytics(args.db)
            print(report)
            if args.write:
                args.write.write_text("# Part C results\n\n" + report, encoding="utf-8")
        return 0
    except QualityGateError as exc:
        logging.error("quality gate failed, nothing was loaded: %s", exc)
        return 2
    except (ConfigError, SchemaError, ValueError) as exc:
        logging.error("%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
