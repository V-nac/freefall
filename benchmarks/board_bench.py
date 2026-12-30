"""Ten whiteboard requests against a real model: does it draw what was asked?

    python benchmarks/board_bench.py chatgpt:gpt-6-luna deepseek:deepseek-flash --runs 3 --out board.json

Counts, wireframes and diagrams are checked here; pictures are only checked for
being whole, so look at them. Needs the provider's own sign-in or key.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import re
import time

from PIL import Image

from freefall.act.events import HeldState
from freefall.act.executor import ExecResult
from freefall.brain import BrainConfig
from freefall.brain.loop import Brain
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.config import load_config
from freefall.providers import get_provider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import Frame

W, H = 1280, 800


def grids(*counts):
    def check(cmds):
        got = sorted(c.args["count"] for c in cmds if c.verb == "grid")
        return got == sorted(counts) or f"grids {got}, wanted {sorted(counts)}"

    return check


def picture(cmds):
    pics = [c.args["svg"] for c in cmds if c.verb == "picture"]
    shapes = max((len(re.findall(r"<(?:path|rect|circle|ellipse|polygon|line)", s)) for s in pics), default=0)
    return shapes >= 8 or f"{len(pics)} pictures, {shapes} shapes"


def screen(kind):
    def check(cmds):
        found = [c for c in cmds if c.verb == "screen" and c.args["kind"] == kind]
        parts = max((len(c.args["parts"]) for c in found), default=0)
        return parts >= 5 or f"no {kind} screen with 5 parts ({parts})"

    return check


def flow(cmds):
    arrows = sum(p.count("->") for c in cmds if c.verb == "flow" for p in c.args["parts"])
    return arrows >= 2 or f"{arrows} arrows"


CASES = {
    "boxes-200": ("Draw 200 boxes, each representing 20 dollars", grids(200)),
    "compare": ("Show me the difference between 12 customers and 87 customers", grids(12, 87)),
    "count-in-words": ("I save 5 dollars a day for 30 days. Draw one box per day", grids(30)),
    "cat": ("Draw a picture of a cat", picture),
    "bicycle": ("draw a bicycle", picture),
    "shop": ("Draw a small coffee shop from the street", picture),
    "phone": ("Sketch the phone screen where a guest books a hotel room", screen("phone")),
    "website": ("wireframe the home page of a website for a car wash", screen("browser")),
    "process": ("Map how a customer orders food: they order by phone, the kitchen cooks, a rider delivers", flow),
    "decision": ("Draw what happens when a customer asks for a refund, it can be approved or refused", flow),
}


class Recorder:
    def __init__(self):
        self.held, self.killswitch, self.cmds = HeldState(), KillSwitch(), []

    async def execute(self, cmd, frame):
        self.cmds.append(cmd)
        return ExecResult(cmd, posted_t=0.0)

    def release_all(self):
        return []


async def ask(spec: str, text: str) -> dict:
    page = io.BytesIO()
    Image.new("RGB", (W, H), "white").save(page, "JPEG")
    ring = FrameRing(2)
    ring.push(Frame(page.getvalue(), W, H, 0.1), seq=1)
    rec = Recorder()
    brain = Brain(
        provider=get_provider(spec, load_config()),
        decider=None,
        ring=ring,
        executor=rec,
        gate=SafetyGate(None),
        clock=SessionClock(),
        printer=lambda _: None,
        config=BrainConfig(guide=True, board=True, dry_run=False, max_tokens=8000),
    )
    t = time.monotonic()
    result = await brain.run(text)
    return {
        "seconds": round(time.monotonic() - t, 1),
        "turns": result.turns,
        "error": result.error,
        "unfinished": brain.unfinished,
        "lines": [c.raw for c in rec.cmds],
        "_cmds": rec.cmds,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--only", nargs="*", choices=CASES)
    ap.add_argument("--out", default="")
    ap.add_argument("--parallel", type=int, default=6)
    a = ap.parse_args()
    os.environ["FREEFALL_GUIDE_PROMPT"] = "board"
    gate = asyncio.Semaphore(a.parallel)

    async def one(model, name, run):
        text, check = CASES[name]
        async with gate:
            try:
                r = await ask(model, text)
            except Exception as exc:  # a dead provider is a failed row, not a failed bench
                r = {"seconds": 0, "turns": 0, "error": str(exc)[:200], "unfinished": True, "lines": [], "_cmds": []}
        verdict = r["error"] or check(r.pop("_cmds"))
        r.pop("_cmds", None)
        ok = verdict is True and not r["unfinished"]
        why = "" if ok else f"  {verdict if verdict is not True else 'unfinished'}"
        print(
            f"{'ok  ' if ok else 'FAIL'} {model} {name} #{run} {r['seconds']} s, {r['turns']} turn(s){why}", flush=True
        )
        return {"model": model, "case": name, "run": run, "ok": ok, **r}

    jobs = [one(m, n, i) for m in a.models for n in (a.only or CASES) for i in range(1, a.runs + 1)]
    rows = await asyncio.gather(*jobs)
    for m in a.models:
        mine = [r for r in rows if r["model"] == m]
        print(f"{m}: {sum(r['ok'] for r in mine)}/{len(mine)}")
    if a.out:
        with open(a.out, "w") as f:
            json.dump(rows, f, indent=1)


if __name__ == "__main__":
    asyncio.run(main())
