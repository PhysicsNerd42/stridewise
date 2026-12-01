"""Optional coach's note written by Claude from the computed facts.

Only a compact summary of numbers already in the report is sent, never raw Garmin payloads.
Claude doesn't calculate anything: every number comes from Stridewise's own code, and the prompt
forbids inventing facts. Two ways to enable it:
  * ANTHROPIC_API_KEY in .env (works in Docker), model from CLAUDE_MODEL;
  * otherwise, the Claude Code CLI (`claude -p`) if it's installed and logged in.
With neither, or on any error, the report is built without the note.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess

log = logging.getLogger("stridewise.narrative")

PROMPT = """You are an experienced running coach who follows Jack Daniels' Running Formula.
Write today's coach's note for the athlete, based ONLY on the facts in the JSON below.

Rules:
- 110–170 words, plain second person, warm but direct. No greeting, no sign-off.
- First sentence: how they are today (health + readiness) and what that means for today's session.
- Then the 2–3 most important things to act on this week, each tied to a specific number from the facts.
- Use Daniels vocabulary (E, T, I, R, L, M pace) where helpful. Distances and paces are in the unit named by 'units' (miles for imperial, km for metric).
- Never invent numbers or facts not in the JSON. If a fact is missing, don't mention it.
- If today_plan.state is 'done', today's session is already completed (see today_plan.completed): say how it went
  and what's next. Don't tell them to go do it.
- If 'checkin' is present, use how the athlete says they feel (soreness, energy, symptoms, note); it outranks the sensors.
- If 'load_ramp_acwr' is above 1.3, mention keeping the next runs easy.
- No medical diagnosis. If the health status is 'possible' or 'likely', advise rest and checking how they feel.
- Output plain text paragraphs (you may use at most 3 short '- ' bullets).

FACTS:
"""


def write(facts: dict, timeout_s: int = 180) -> str | None:
    prompt = PROMPT + json.dumps(facts, indent=1, default=str)
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return _write_api(prompt, timeout_s)
    return _write_cli(prompt, timeout_s)


def _write_api(prompt: str, timeout_s: int) -> str | None:
    try:
        import anthropic
    except ImportError:
        log.warning("anthropic package not installed; skipping coach's note")
        return None
    client = anthropic.Anthropic(timeout=timeout_s)
    try:
        # Server-side fallback: if the model declines, the API retries on a fallback model.
        res = client.beta.messages.create(
            model=os.environ.get("CLAUDE_MODEL", "").strip() or "claude-opus-5-5",
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.AuthenticationError:
        log.warning("ANTHROPIC_API_KEY was rejected; skipping coach's note")
        return None
    except anthropic.APIStatusError as e:
        log.warning("Claude API error %s (request %s); skipping coach's note", e.status_code, e.request_id)
        return None
    except anthropic.APIConnectionError:
        log.warning("couldn't reach the Claude API; skipping coach's note")
        return None
    if res.stop_reason == "refusal":
        log.warning("Claude declined to write the note; skipping it")
        return None
    text = "".join(b.text for b in res.content if b.type == "text").strip()
    return text or None


def _write_cli(prompt: str, timeout_s: int) -> str | None:
    exe = shutil.which("claude")
    if not exe:
        log.info("no ANTHROPIC_API_KEY and no claude CLI; skipping coach's note")
        return None
    try:
        res = subprocess.run(
            [exe, "-p", "--output-format", "text"],
            input=prompt, capture_output=True, text=True, timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        log.warning("claude -p timed out; skipping coach's note")
        return None
    if res.returncode != 0 or not res.stdout.strip():
        log.warning("claude -p failed (%s): %s", res.returncode, res.stderr.strip()[:200])
        return None
    return res.stdout.strip()
