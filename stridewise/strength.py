"""Bodyweight strength for runners who want to lose fat and keep muscle.

Three short sessions (A lower-body/posterior chain, B upper body + core, C single-leg power +
stability). Each exercise has a progression ladder; move up a rung when you can do the top of
the rep range for every set in two sessions in a row. Daniels (ch.10, phase I) recommends light
resistance work after E runs; keep the hardest leg work away from the day before a Q session.
"""

from __future__ import annotations

SESSIONS: dict[str, dict] = {
    "A": {
        "name": "Strength A – legs & posterior chain",
        "minutes": 30,
        "items": [
            ("Split squat → Bulgarian split squat → slow-eccentric Bulgarian (3-1-1 tempo)", "3 × 8–12 / leg"),
            ("Single-leg Romanian deadlift (reach to floor, hips square)", "3 × 8–12 / leg"),
            ("Glute bridge → single-leg hip thrust (shoulders on couch)", "3 × 10–15 / leg"),
            ("Calf raise on step: double → single-leg straight knee → bent knee (soleus)", "3 × 12–20 / leg"),
            ("Side plank (top leg raised to progress)", "3 × 30–45 s / side"),
        ],
    },
    "B": {
        "name": "Strength B – upper body & core",
        "minutes": 25,
        "items": [
            ("Push-up: incline → floor → feet elevated → archer", "4 × 6–15"),
            ("Inverted row under a sturdy table / doorway towel row", "4 × 8–12"),
            ("Pike push-up (shoulders)", "3 × 6–12"),
            ("Prone Y-T-W raises", "2 × 8 each"),
            ("Dead bug → hollow-body hold", "3 × 8 / side or 20–40 s"),
            ("Plank shoulder taps", "3 × 20 taps"),
        ],
    },
    "C": {
        "name": "Strength C – power & stability (keep it quick)",
        "minutes": 20,
        "items": [
            ("Pogo hops (stiff ankles, quick contacts)", "3 × 20"),
            ("Step-up to high step / chair with knee drive", "3 × 8–10 / leg"),
            ("Skater hops (stick each landing 1 s)", "3 × 6 / side"),
            ("Reverse lunge → jump lunge (only when fresh)", "3 × 6–10 / leg"),
            ("Copenhagen plank (short lever → long lever)", "3 × 15–30 s / side"),
            ("Single-leg balance, eyes closed", "2 × 30 s / leg"),
        ],
    },
}

PRINCIPLES = [
    "Stop every set 1–2 reps short of failure. That's enough to keep muscle while you lose weight, and leaves you fresh enough to run.",
    "Layout: B (upper body/core) the day after your long run while your legs recover; A (legs) right after an easy run, "
    "at least 30 h before your next hard session; C (light power) the day before an easy day. "
    "Keep C quick and stop before you tire. Change the days on the Goals page.",
    "Move up a rung when you hit the top of the rep range on every set for two sessions in a row.",
    "Log each session in Garmin as 'Strength' so the report counts it.",
]
