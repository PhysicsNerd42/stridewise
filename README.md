# Stridewise

A self-hosted running coach for your Garmin data: daily readiness, early illness signals, and an
adaptive training plan based on Jack Daniels' Running Formula.

Stridewise downloads your data through Garmin's Personal API, stores it on your own server, and
builds a dashboard each morning. It compares last night's heart rate, HRV, breathing rate and sleep
with your own recent normal; a combined rise often shows up 1-3 days before you feel ill. It plans
the week around what you actually ran, how hard it was and how you slept, including runs with a club
or group. It also tracks your fitness with Daniels' VDOT and sets your training paces from it.

Your data stays on your server. The only exception is the optional coach's note, which sends a short
summary of the report's numbers to Claude.

![The Stridewise dashboard with a made-up runner's health tank, readiness, today's session and recovery tiles](docs/images/dashboard.png)

The screenshots use demo data from a made-up runner. There's also a
[live demo](https://physicsnerd42.github.io/stridewise/), rebuilt daily.

## What's on the dashboard

| Section | What it does |
|---|---|
| Health and readiness | A sick indicator based on your own baselines (mornings after hard sessions count for less), and a 0-100 readiness score from HRV, sleep, training load and your check-in. |
| This week | Each day's session with paces. Group runs are read after the fact and the rest of the week adjusts so hard days don't stack. A health warning or a reported cold downgrades today's session. |
| Plan vs actual | Each finished week's target against what you ran. After a short week, next week's target stays the same instead of going up. |
| Running fitness | VDOT from heart rate and races, E/M/T/I/R paces, race equivalents, weekly volume, intensity zones, and heart-rate drift on steady runs. |
| Sleep | Which habits (late workouts, late bedtimes and others) lower your sleep score, from your own history, plus a breathing and blood-oxygen screen. |
| Weight and nutrition | Smoothed weight trend, with calorie and protein targets for losing or holding weight. |
| Strength | A short bodyweight program placed around your running days. |
| Data confidence | How much data each number is based on. |
| Coach's note (optional) | A short summary of the report, written by Claude. |

Distances, paces and weights show in metric or imperial units; you choose on the Goals page.

![Training paces, race equivalents, and VDOT and aerobic-efficiency trends](docs/images/running.png)

## How it works

```
Garmin Connect ──Personal API──► sync ──► SQLite (raw responses, kept verbatim)
                                              │
               check-ins, goals ─────────────►├─► analysis: baselines, VDOT, plan, sleep, load
                                              │
                                              └─► static HTML report ──► small web server (Refresh / Check in / Goals)
                                                        │
                       optional: computed facts only ───┴──► Claude ──► coach's note
```

Stridewise's own code calculates every number. The coach's note receives only those finished
numbers, never raw Garmin data, and its instructions tell it not to add facts.

Raw API responses are stored as they arrive, so a change to the analysis can be re-run on your whole
history without downloading it again. The server syncs once a day at a time you choose, and
whenever you press Refresh.

## Try it with demo data

This runs the full app on a made-up runner's year of data. You don't need a Garmin account, and
everything is deleted when you stop it with Ctrl+C:

```bash
docker run --rm -p 8000:8000 ghcr.io/physicsnerd42/stridewise:latest \
  sh -c "python -m stridewise demo && exec python -m stridewise serve"
```

Wait about 30 seconds for the data to generate, then open `http://localhost:8000`.

## Install with Docker

You need Docker and a Garmin Connect account.

**1. Download the compose file and the settings template**

```bash
mkdir stridewise && cd stridewise
curl -O https://raw.githubusercontent.com/PhysicsNerd42/stridewise/main/compose.yaml
curl -o .env https://raw.githubusercontent.com/PhysicsNerd42/stridewise/main/.env.example
```

**2. Create a Garmin Personal API key**

Sign in at [connect.garmin.com](https://connect.garmin.com) and go to Settings → Personal API Key.
Create a key and copy it. Keys expire after the period you choose (30, 90, 180 or 365 days); when
yours expires, create a new one and replace it in `.env`.

**3. Add the key to `.env`**

```bash
nano .env
```

Paste the key after `GARMIN_API_KEY=`. If anyone else can reach your server, also set
`STRIDEWISE_PASSWORD`.

**4. Check `compose.yaml`**

Set `TZ` to your time zone. Set `user` to your user and group IDs (run `id -u` and `id -g`; usually
`1000:1000`) so you own the files in `./data`. To use a port other than 8000, change the first
number under `ports`.

**5. Start it**

```bash
docker compose up -d
```

Open `http://<your-server>:8000`, check the Goals page, then press Refresh. The first download
fetches your whole history and takes 10-30 minutes. After that it syncs on its own every morning.

### Updating

```bash
docker compose pull && docker compose up -d
```

Your data is in `./data` on the host, so updates don't touch it. Back that folder up.

## The coach's note (optional)

Add an `ANTHROPIC_API_KEY` from [console.anthropic.com](https://console.anthropic.com) to `.env`
and restart. Each rebuild then adds a short note at the top of the report: how you are today, what
that means for today's session, and what to focus on this week. `CLAUDE_MODEL` in `compose.yaml`
sets the model. API use is billed by Anthropic separately from a Claude.ai subscription. Without a
key, the report has no note and everything else works the same.

## Settings

Set your goal race, weekly schedule, units and weight goal on the Goals page, which explains each
setting. They're saved in `data/config.yaml`, which you can also edit by hand.

## Development

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for running without Docker, the code layout and the
tests.

## Current limitations

- One person per install. There are no user accounts; each person runs their own copy.
- The race block follows one structure (weekly threshold work, and long runs that alternate with
  marathon-pace finishes). It suits 10K to marathon training best.

## License

[MIT](LICENSE). You can use, change and share it, including commercially, as long as the copyright
notice stays with the code.

## Credits and disclaimer

The training logic follows Jack Daniels' *Daniels' Running Formula*: VDOT paces, intensity limits,
training phases and volume progression. Stridewise is not affiliated with Garmin or Jack Daniels.
Garmin and Garmin Connect are trademarks of Garmin Ltd.

Stridewise is not medical advice. The illness and breathing signals are screens, not diagnoses. See
a doctor about any symptoms, whatever the dashboard shows.
