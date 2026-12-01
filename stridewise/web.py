"""Web server: shows the report and adds Refresh, Check in, Goals and History.

The report is a static file built by report.py; these routes serve it and the small pages around
it. Page layout is in templates/, background work in jobs.py, Goals form rules in goals.py.
"""

from __future__ import annotations

import hmac
import logging
import os
import threading
from datetime import date

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
)

from . import checkin, goals
from .config import (
    REPORTS_DIR,
    ensure_config,
    garmin_key_present,
    load_settings,
    save_settings,
)
from .jobs import Jobs, run_daily
from .store import Store
from .templating import STATIC_DIR, env

log = logging.getLogger("stridewise.web")

app = Flask(__name__)
app.jinja_env = env  # one Jinja setup for the report and these pages (see templating.py)
JOBS = Jobs()


def page(template: str, **context) -> str:
    return render_template(template, assets="/static/", **context)


# Optional password


@app.before_request
def require_password():
    pw = os.environ.get("STRIDEWISE_PASSWORD", "")
    if not pw or request.path == "/api/health":
        return None
    a = request.authorization
    if a and a.password and hmac.compare_digest(a.password, pw):
        return None
    return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Stridewise"'})


# Reports


@app.get("/")
def today():
    latest = REPORTS_DIR / "latest.html"
    if latest.exists():
        return latest.read_text(encoding="utf-8")
    return page("welcome.html", key=garmin_key_present(), status=JOBS.status())


@app.get("/history")
def history():
    idx = REPORTS_DIR / "index.html"
    return idx.read_text(encoding="utf-8") if idx.exists() else redirect("/")


@app.get("/reports/<path:name>")
def report_file(name: str):
    f = (REPORTS_DIR / name).resolve()
    if REPORTS_DIR.resolve() not in f.parents or not f.exists():
        abort(404)
    return send_from_directory(REPORTS_DIR, name)


@app.get("/favicon.ico")
def favicon():
    return send_from_directory(STATIC_DIR, "favicon.ico")


@app.get("/assets/<path:name>")
def assets(name: str):
    return send_from_directory(REPORTS_DIR / "assets", name)


# API


@app.get("/api/status")
def api_status():
    return jsonify(JOBS.status())


@app.post("/api/refresh")
def api_refresh():
    JOBS.start("sync" if garmin_key_present() else "rebuild")
    return jsonify(JOBS.status())


@app.get("/api/health")
def api_health():
    return jsonify({"ok": True})


# Check-in


@app.route("/checkin", methods=["GET", "POST"])
def checkin_page():
    ensure_config()
    day = date.today()
    flash, error = None, None
    with Store() as store:
        if request.method == "POST":
            f = request.form
            c = checkin.CheckIn(day, sick=f.get("sick", "none"), note=f.get("note", "").strip()[:500])
            for k in checkin.FIELDS:
                v = f.get(k, "").strip()
                setattr(c, k, int(v) if v.isdigit() else None)
            try:
                checkin.save(store, c)
                JOBS.start("rebuild")
                flash = "Saved. The report is rebuilding with your check-in."
            except ValueError as e:
                error = f"Not saved: {e}"
        current = checkin.get(store, day) or checkin.CheckIn(day)
    return page("checkin.html", day=day, current=current, fields=checkin.FIELDS, sick_help=checkin.SICK_HELP,
                flash=flash, error=error)


# Goals


@app.route("/settings", methods=["GET", "POST"])
def settings_page():
    s = load_settings().raw
    flash, error = None, None
    if request.method == "POST":
        try:
            s = goals.apply_form(s, request.form)
            save_settings(s)
            JOBS.start("rebuild")
            flash = "Saved. The report is rebuilding with your new goals."
        except ValueError as e:
            error = f"Not saved: {e}"
    return page("settings.html", flash=flash, error=error, **goals.form_values(s))


# Entry point


def serve(host: str = "0.0.0.0", port: int = 8000) -> None:
    import signal
    import sys

    from waitress import serve as waitress_serve

    # As a container's main process, Python ignores SIGTERM unless told otherwise; exit promptly on stop.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    ensure_config()
    threading.Thread(target=run_daily, args=(JOBS,), daemon=True, name="scheduler").start()
    log.info("Stridewise on http://%s:%s", host, port)
    waitress_serve(app, host=host, port=port, threads=4)
