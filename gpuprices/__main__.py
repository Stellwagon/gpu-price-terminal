"""Fetcher CLI.

  python -m gpuprices app     # the terminal: opens the UI and runs the fetcher in the background
  python -m gpuprices run     # fetcher only (no UI): each source on its own schedule
  python -m gpuprices once    # one pass over sources that are due
  python -m gpuprices check   # fetch every source once now (first-run check), print counts
  python -m gpuprices show    # print the cached table: LIVE and LISTED side by side
  python -m gpuprices status  # per-source health
"""
from __future__ import annotations

import os
import random
import re
import sys
import time
import traceback
from pathlib import Path

from . import http
from .models import LISTED, LIVE
from .sources import all_sources
from .store import Store

DB_PATH = os.environ.get("GPUPRICES_DB", str(Path.home() / ".gpu-price-terminal" / "prices.db"))
STALE_AFTER_FAILS = 3
MANUAL_REFRESH_MIN_S = 5 * 60  # forced re-fetch allowed at most once per 5 minutes per source


def load_env_file(path: Path = Path(".env")) -> None:
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                # Drop an inline comment ("KEY=   # hint"), else the hint becomes the value.
                v = re.split(r"(?:^|\s)#", v, maxsplit=1)[0].strip()
                if v:
                    os.environ.setdefault(k.strip(), v)


def run_source(store: Store, src, force: bool = False) -> str:
    st = store.state(src.name)
    now = time.time()
    if not src.has_key():
        return f"skip (set {src.key_env})"
    if not force and st["next_allowed"] and now < st["next_allowed"]:
        return "not due"
    if force and st["last_attempt"] and now - st["last_attempt"] < MANUAL_REFRESH_MIN_S:
        return "too soon (cache used)"
    # Daily sources get a random offset so requests don't land on the hour.
    jitter = random.uniform(0, 3600) if src.interval_s >= 86400 else random.uniform(0, 30)
    try:
        res = src.fetch(st)
        if not res.unchanged:
            store.save_snapshot(src.name, res.quotes)
        store.mark_ok(src.name, now + src.interval_s + jitter, res.etag, res.last_modified)
        return "unchanged" if res.unchanged else f"ok {len(res.quotes)} quotes"
    except http.RateLimited as e:
        fails = st["fail_count"] + 1
        store.mark_fail(src.name, str(e), now + http.backoff_seconds(fails, e.retry_after_s),
                        stale=fails >= STALE_AFTER_FAILS)
        return f"rate limited, backing off ({e})"
    except Exception as e:  # noqa: BLE001 - one bad source must never stop the others
        fails = st["fail_count"] + 1
        # After 3 failures, stop until the next normal slot instead of retrying.
        wait = src.interval_s if fails >= STALE_AFTER_FAILS else http.backoff_seconds(fails)
        store.mark_fail(src.name, f"{type(e).__name__}: {e}", now + wait,
                        stale=fails >= STALE_AFTER_FAILS)
        if os.environ.get("GPUPRICES_DEBUG"):
            traceback.print_exc()
        return f"error: {type(e).__name__}: {e}"


def cmd_once(store, force=False):
    for src in all_sources():
        print(f"{src.name:12} {run_source(store, src, force=force)}")


def acquire_fetcher_lock():
    """Only one fetcher may run on this machine (app or `run`). Returns the held lock file, or None."""
    import fcntl
    path = Path(DB_PATH).parent / "fetcher.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def fetch_loop(store, stop=None):
    """Each source on its own schedule; checks every 30 s which ones are due."""
    while not (stop and stop.is_set()):
        for src in all_sources():
            msg = run_source(store, src)
            if msg != "not due":
                print(time.strftime("%H:%M:%S"), f"{src.name:12} {msg}", flush=True)
        if stop:
            stop.wait(30)
        else:
            time.sleep(30)


def cmd_run(store):
    lock = acquire_fetcher_lock()
    if not lock:
        print("Another fetcher is already running (the app, or another `run`). Not starting a second one.")
        return
    print(f"Fetcher running. Cache: {DB_PATH}. Ctrl+C to stop.")
    fetch_loop(store)


def cmd_show(store):
    rows = store.latest()
    for section in (LIVE, LISTED):
        print(f"\n=== {section.upper()} (USD per GPU-hour) ===")
        sec = sorted((r for r in rows if r["section"] == section),
                     key=lambda r: (r["gpu"], r["usd_per_gpu_hr"]))
        last = None
        for r in sec:
            if r["gpu"] != last:
                print(f"\n{r['gpu']}")
                last = r["gpu"]
            size = f"{r['gpus_per_unit']}x" if r["gpus_per_unit"] else "-"
            extra = f"  low {r['low']:.2f}  n={r['n_offers']}" if r["n_offers"] else ""
            who = r["source"] + (f"/{r['provider']}" if r["provider"] else "")
            print(f"  {r['usd_per_gpu_hr']:8.2f}  {size:>4} {r['tier']:10} {who:28}{extra}  @{r['fetched_at'][5:16]}")


def cmd_status(store):
    for src in all_sources():
        st = store.state(src.name)
        age = f"{(time.time() - st['last_ok']) / 60:.0f} min ago" if st["last_ok"] else "never"
        flag = "STALE" if st["stale"] else ""
        print(f"{src.name:12} last ok {age:>14}  fails={st['fail_count']} {flag} {st['last_error'] or ''}")


def main(argv=None):
    load_env_file()
    argv = argv or sys.argv[1:]
    cmd = argv[0] if argv else "show"
    if cmd == "app":
        from .app import main as app_main
        return app_main()
    store = Store(DB_PATH)
    if cmd == "run":
        cmd_run(store)
    elif cmd == "once":
        cmd_once(store)
    elif cmd == "check":
        cmd_once(store, force=True)
    elif cmd == "show":
        cmd_show(store)
    elif cmd == "status":
        cmd_status(store)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
