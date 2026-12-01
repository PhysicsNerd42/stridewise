"""Command line: python -m stridewise {sync,report,daily,log,serve,demo}."""

from __future__ import annotations

import argparse
import json
import logging

from .config import load_settings


def main() -> None:
    p = argparse.ArgumentParser(prog="stridewise", description="Garmin data → daily running dashboard")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="download new Garmin data")
    s.add_argument("--full", action="store_true", help="re-download all history")
    r = sub.add_parser("report", help="build the HTML report from stored data")
    r.add_argument("--no-ai", action="store_true", help="skip the Claude narrative")
    r.add_argument("--open", action="store_true", help="open the report in a browser")
    d = sub.add_parser("daily", help="sync then report (what the scheduler runs)")
    d.add_argument("--no-ai", action="store_true")
    d.add_argument("--open", action="store_true")
    lg = sub.add_parser("log", help="30-second check-in: effort, soreness, energy, stress, illness",
                        description="Record how you feel today. With no options it asks the questions; "
                                    "with options it saves them directly (e.g. stridewise log --legs 2 --sick above).")
    lg.add_argument("--date", help="YYYY-MM-DD (default: today)")
    lg.add_argument("--rpe", type=int, help="yesterday's hardest session effort 1-10")
    lg.add_argument("--legs", type=int, help="leg soreness 1 fresh .. 5 very sore")
    lg.add_argument("--energy", type=int, help="energy 1 drained .. 5 great")
    lg.add_argument("--stress", type=int, help="life stress 1 calm .. 5 very stressed")
    lg.add_argument("--sick", choices=["none", "above", "below"],
                    help="neck check: above = head cold only, below = chest/fever/aches")
    lg.add_argument("--note", help="free text, e.g. 'slept badly, work deadline'")
    lg.add_argument("--show", action="store_true", help="list the last 14 check-ins and exit")
    sv = sub.add_parser("serve", help="run the web dashboard (what the Docker container runs)")
    sv.add_argument("--host", default="0.0.0.0")
    sv.add_argument("--port", type=int, default=8000)
    dm = sub.add_parser("demo", help="fill an empty data folder with a made-up runner's data and build the report",
                        description="Try Stridewise without a Garmin account: writes a year of synthetic data "
                                    "into the data folder (it must be empty) and builds the report.")
    dm.add_argument("--site", metavar="DIR", help="also write a static copy of the report to DIR (the online demo)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    if args.cmd == "log":
        _log(args)
        return

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("garmin_personal_api").setLevel(logging.WARNING)
    if args.cmd == "serve":
        from .web import serve

        serve(args.host, args.port)
        return
    if args.cmd == "demo":
        from . import demo

        demo.build()
    settings = load_settings()

    if args.cmd in ("sync", "daily"):
        from .jobs import run_sync

        try:
            print(json.dumps(run_sync(settings, full=getattr(args, "full", False)), indent=2))
        except RuntimeError as e:
            raise SystemExit(str(e)) from None

    if args.cmd in ("report", "daily", "demo"):
        from .report import build_report

        path = build_report(settings, use_ai=not getattr(args, "no_ai", args.cmd == "demo"))
        print(f"Report: {path}")
        if getattr(args, "site", None):
            from pathlib import Path

            from .report import export_site

            print(f"Static site: {export_site(settings, Path(args.site))}")
        if getattr(args, "open", False):
            import webbrowser

            webbrowser.open(path.as_uri())


def _log(args) -> None:
    from datetime import date

    from . import checkin
    from .config import ensure_dirs
    from .store import Store

    ensure_dirs()
    with Store() as store:
        if args.show:
            t = checkin.load(store).tail(14)
            if t.empty:
                print("No check-ins yet. Run: python -m stridewise log")
            for d in t.index:
                print(checkin.summary(checkin.get(store, d.date())))
            return
        day = date.fromisoformat(args.date) if args.date else date.today()
        existing = checkin.get(store, day)
        flags = {k: getattr(args, k) for k in ("rpe", "legs", "energy", "stress", "sick", "note")}
        if any(v is not None for v in flags.values()):
            c = existing or checkin.CheckIn(day)
            for k, v in flags.items():
                if v is not None:
                    setattr(c, k, v)
        else:
            try:
                c = checkin.interactive(existing, day)
            except (EOFError, KeyboardInterrupt):
                raise SystemExit("\nNot saved.") from None
        try:
            checkin.save(store, c)
        except ValueError as e:
            raise SystemExit(f"Not saved: {e}") from None
        print("Saved: " + checkin.summary(c))
        print("Rebuild the report to use it: python -m stridewise report --open")


if __name__ == "__main__":
    main()
