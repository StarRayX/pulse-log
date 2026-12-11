"""Poll a configured JSON source on a schedule and keep encrypted snapshots of what changed.

Configuration comes from the environment (repository secrets), never from this file:
  SOURCE_CONFIG  JSON: {"base", "list_path", "board_path", "stats_path", "a", "b"}
  LOG_KEY        Fernet key; every stored line is encrypted with it

Writes data/<UTC date>.log, one encrypted line per changed item, and commits every few minutes. Prints counts only.

  python poll.py            loop while anything is active or due within a few hours (stops by itself)
  python poll.py --once     one pass
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from cryptography.fernet import Fernet

CFG = json.loads(os.environ["SOURCE_CONFIG"])
BOX = Fernet(os.environ["LOG_KEY"].encode())
DATA = Path(__file__).parent / "data"
EVERY = 30            # seconds between passes
COMMIT_EVERY = 300    # seconds between commits
AHEAD = 3             # hours: keep going while something starts within this window
WINDOW = 4            # hours an item stays active after it starts


def get_list(tab: str) -> list[dict]:
    seen, out = [], []
    while True:
        p = {"eventId": CFG["a"], "lobbyId": CFG["b"], "tab": tab, "limit": 8}
        if seen:
            p["excludeMatchIds"] = ",".join(seen)
        try:
            d = requests.get(CFG["base"] + CFG["list_path"], params=p, timeout=30).json()
        except Exception:
            return out
        items = d if isinstance(d, list) else next((v for v in d.values() if isinstance(v, list)), [])
        new = [m for m in items if m["id"] not in seen]
        if not new:
            return out
        out += new
        seen += [m["id"] for m in new]
        if len(seen) > 40:
            return out


def get_board(item_id: str) -> list[dict]:
    rows, skip = [], 0
    while True:
        body = {"eventId": CFG["a"], "leaderboardType": "match", "skip": skip, "limit": 50, "matchIds": [item_id]}
        page = []
        for k in range(3):
            try:
                page = requests.post(CFG["base"] + CFG["board_path"], json=body, timeout=30).json().get("items", [])
                if page or skip > 0:
                    break
            except Exception:
                pass
            time.sleep(1.5 * (k + 1))
        rows += page
        if len(page) < 50:
            return rows
        skip += 50


def get_stats(item_id: str) -> dict:
    try:
        cs = requests.post(CFG["base"] + CFG["stats_path"], json={"matchId": item_id, "lobbyId": CFG["b"]}, timeout=20).json()
        return {mk["question"]: [mk.get("current_value"), mk.get("prediction_average"), mk.get("status")] for mk in cs.get("markets", [])}
    except Exception:
        return {}


def one_pass(prev: dict) -> tuple[int, bool]:
    now = datetime.now(timezone.utc)
    items = {m["id"]: m for m in get_list("live_now") + get_list("today") + get_list("tomorrow")}
    active, soon = [], False
    for m in items.values():
        t = datetime.fromisoformat(m["opening_time"].replace("Z", "+00:00"))
        if t <= now <= t + timedelta(hours=WINDOW):
            active.append(m)
        elif now < t < now + timedelta(hours=AHEAD):
            soon = True
    n = 0
    for m in active:
        try:
            b = get_board(m["id"])
        except Exception:
            continue
        sc = {e["user_id"]: e.get("score") for e in b if e.get("score") is not None}
        if sc and sc != prev.get(m["id"]):
            prev[m["id"]] = sc
            rec = {"at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "match_id": m["id"], "name": m.get("name"), "scores": sc,
                   "live": get_stats(m["id"])}
            DATA.mkdir(exist_ok=True)
            with (DATA / f"{now:%Y-%m-%d}.log").open("a", encoding="utf-8") as f:
                f.write(BOX.encrypt(json.dumps(rec).encode()).decode() + "\n")
            n += 1
        time.sleep(1.0)
    return n, bool(active) or soon


def commit() -> None:
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    subprocess.run(["git", "add", "data"], check=False)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        return
    subprocess.run(["git", "commit", "-q", "-m", "update"], check=False)
    for _ in range(3):
        subprocess.run(["git", "pull", "-q", "--rebase"], check=False)
        if subprocess.run(["git", "push", "-q"]).returncode == 0:
            return
        time.sleep(5)


def main() -> None:
    prev: dict = {}
    if "--once" in sys.argv:
        print("changed:", one_pass(prev)[0]); commit(); return
    last = time.time()
    while True:
        n, active = one_pass(prev)
        print(datetime.now(timezone.utc).strftime("%H:%M:%S"), "changed:", n, flush=True)
        if time.time() - last > COMMIT_EVERY:
            commit(); last = time.time()
        if not active:
            print("nothing active; stopping")
            break
        time.sleep(EVERY)
    commit()


if __name__ == "__main__":
    main()
