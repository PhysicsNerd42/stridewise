# Developing Stridewise

## Running without Docker

Needs Python 3.12 or newer.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                        # add GARMIN_API_KEY
.venv/bin/python -m stridewise serve        # dashboard on http://localhost:8000
```

Other commands:

```bash
.venv/bin/python -m stridewise sync              # download new data
.venv/bin/python -m stridewise report --open     # build the report and open it
.venv/bin/python -m stridewise daily             # sync, then build
.venv/bin/python -m stridewise log               # morning check-in in the terminal
```

Without Docker, the coach's note can also use the Claude Code CLI (`claude -p`) when no API key is
set.

## Building the image

```bash
docker build -t ghcr.io/physicsnerd42/stridewise:latest .
docker compose up -d
```

## Demo data

`demo` fills an empty data folder with a made-up runner's year of data and builds the report. Use a
separate folder; it won't write to one that already has a database.

```bash
STRIDEWISE_DATA_DIR=/tmp/stridewise-demo .venv/bin/python -m stridewise demo
STRIDEWISE_DATA_DIR=/tmp/stridewise-demo .venv/bin/python -m stridewise serve --port 8001
```

`demo --site DIR` also writes a static copy of the report to `DIR`. The
[live demo](https://physicsnerd42.github.io/stridewise/) and the screenshots in `docs/images/` come
from this data.

## Code layout

| Path | What it does |
|---|---|
| `sync.py`, `api.py`, `store.py` | Downloads from Garmin (first full download, then daily updates) and stores the raw responses in SQLite |
| `metrics.py` | Turns raw responses into daily and per-activity tables; reads FIT files |
| `config.py`, `units.py` | Paths, settings and secrets; metric and imperial units |
| `daniels.py`, `training.py` | VDOT, race equivalents and training paces; per-run VDOT, zone minutes and session types |
| `plan.py` | The weekly plan: phases, volume, returning after a break, group runs, health downgrades |
| `health.py`, `checkin.py` | Sick indicator, training load, readiness; the morning check-in |
| `sleep.py`, `breathing.py`, `body.py`, `strength.py` | Sleep, breathing and blood oxygen, weight and nutrition, strength program |
| `insights.py` | Callouts, the last-24-hours list, scorecard and data-confidence rows |
| `narrative.py` | The optional coach's note |
| `report.py` | Builds the report page |
| `tiles.py`, `svg.py`, `charts.py`, `theme.py` | Dashboard tiles, gauges and sparklines, Plotly charts, colours |
| `templates/`, `static/` | Page templates, stylesheet and scripts |
| `web.py`, `jobs.py`, `goals.py`, `templating.py` | Web server, background sync and daily schedule, Goals page rules, template setup |
| `demo.py` | The demo runner's data |

All of these are in `stridewise/`. Tests are in `tests/`.

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```
