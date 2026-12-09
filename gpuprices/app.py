"""The terminal app: a local page in your browser, fed only from the cache.

  python3 -m gpuprices app

Starts one background fetcher (same schedule and backoff as `run`) and a small
web server on 127.0.0.1 (this computer only). The page never calls a provider;
it asks this server, which reads the SQLite cache.
"""
from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .models import CHIPS, UNPRICED
from .sources import all_sources
from .store import Store

PORT = int(os.environ.get("GPUPRICES_PORT", "8777"))
UI_FILE = Path(__file__).with_name("ui.html")
HOUR = 3600

# Display name and stock ticker for each source / underlying cloud.
COMPANY = {
    "coreweave": ("CoreWeave", "CRWV"), "nebius": ("Nebius", "NBIS"), "lambda": ("Lambda", ""),
    "lambdalabs": ("Lambda", ""), "oracle": ("Oracle", "ORCL"), "azure": ("Azure", "MSFT"),
    "aws": ("AWS", "AMZN"), "gcp": ("Google Cloud", "GOOGL"), "gcp-tpu": ("Google Cloud", "GOOGL"),
    "runpod": ("Runpod", ""), "vast": ("Vast.ai", ""), "sfcompute": ("SF Compute", ""),
    "shadeform": ("Shadeform", ""), "crusoe": ("Crusoe", ""), "voltagepark": ("Voltage Park", ""),
    "hyperstack": ("Hyperstack", ""), "datacrunch": ("DataCrunch", ""), "verda": ("Verda", ""),
    "denvr": ("Denvr", ""), "massedcompute": ("Massed Compute", ""), "paperspace": ("Paperspace", ""),
    "digitalocean": ("DigitalOcean", "DOCN"), "vultr": ("Vultr", ""), "fluidstack": ("Fluidstack", ""),
    "tensorwave": ("TensorWave", ""), "together": ("Together AI", ""), "scaleway": ("Scaleway", ""),
    "ibm": ("IBM Cloud", "IBM"), "akash": ("Akash", ""), "latitude": ("Latitude.sh", ""),
    "excesssupply": ("Excess Supply", ""), "boostrun": ("Boost Run", ""), "horizon": ("Horizon", ""),
}


def company(source: str, provider: str | None) -> tuple[str, str]:
    if source == "shadeform" and provider:
        name, tick = COMPANY.get(provider.lower(), (provider.replace("_", " ").title(), ""))
        return f"{name} (via Shadeform)", tick
    return COMPANY.get(source, (source.title(), ""))


def _ts(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()


def row_key(r) -> str:
    return f"{r['section']}|{r['gpu']}|{r['source']}|{r['provider'] or ''}|{r['tier']}|{r['gpus_per_unit'] or 0}"


def bucketed(rows, start: float, step: float, end: float) -> dict[str, list]:
    """Last price in each time bucket per row key, carried forward across gaps."""
    n = int((end - start) // step) + 1
    raw: dict[str, dict[int, float]] = {}
    for r in rows:
        i = max(0, int((_ts(r["fetched_at"]) - start) // step))
        raw.setdefault(row_key(r), {})[min(i, n - 1)] = r["usd_per_gpu_hr"]
    out = {}
    for k, pts in raw.items():
        series, cur = [], None
        for i in range(n):
            cur = pts.get(i, cur)
            series.append(cur)
        out[k] = series
    return out


class Data:
    """Builds the page's JSON from the cache, rebuilt only when the cache changes."""

    def __init__(self):
        self.local = threading.local()
        self.lock = threading.Lock()
        self.cache_ver = None
        self.cache = b""

    def store(self) -> Store:
        if not hasattr(self.local, "s"):
            from .__main__ import DB_PATH
            self.local.s = Store(DB_PATH)
        return self.local.s

    def snapshot(self) -> bytes:
        st = self.store()
        ver = (st.version(), int(time.time() // 60))
        with self.lock:
            if ver != self.cache_ver:
                self.cache = json.dumps(self._build(st)).encode()
                self.cache_ver = ver
            return self.cache

    def _build(self, st: Store) -> dict:
        now = time.time()
        start = (now // HOUR) * HOUR - 7 * 24 * HOUR
        since = datetime.fromtimestamp(start, timezone.utc).isoformat(timespec="seconds")
        spark = bucketed(st.history(since), start, HOUR, now)
        rows = []
        for r in st.latest():
            k = row_key(r)
            s = spark.get(k) or []
            prev = s[-25] if len(s) >= 25 else None
            d24 = (r["usd_per_gpu_hr"] / prev - 1) * 100 if prev else None
            name, tick = company(r["source"], r["provider"])
            rows.append({
                "key": k, "section": r["section"], "gpu": r["gpu"], "source": r["source"],
                "company": name, "ticker": tick, "tier": r["tier"], "n": r["gpus_per_unit"] or 0,
                "price": r["usd_per_gpu_hr"], "low": r["low"], "offers": r["n_offers"],
                "region": r["region"], "raw": r["raw_name"], "at": r["fetched_at"],
                "d24": None if d24 is None else round(d24, 2),
                "spark": [None if v is None else round(v, 4) for v in s[-7 * 24:]],
            })
        states = {s["source"]: s for s in st.all_states()}
        sources = []
        for src in all_sources():
            s = states.get(src.name)
            sources.append({
                "name": src.name, "section": src.section, "interval": src.interval_s,
                "has_key": src.has_key(), "key_env": src.key_env,
                "last_ok": s["last_ok"] if s else None, "stale": bool(s and s["stale"]),
                "fails": s["fail_count"] if s else 0, "error": s["last_error"] if s else None,
            })
        return {"now": now, "rows": rows, "sources": sources,
                "chips": [{"name": c, "vendor": v, "gen": g} for c, v, g in CHIPS],
                "unpriced": [{"name": c, "vendor": v, "why": w} for c, v, w in UNPRICED]}

    def history(self, gpu: str, section: str, days: int) -> dict:
        now = time.time()
        if days <= 2:
            step = 600
        elif days <= 31:
            step = HOUR
        else:
            step = 6 * HOUR
        start = now - days * 86400
        since = datetime.fromtimestamp(start, timezone.utc).isoformat(timespec="seconds")
        rows = [r for r in self.store().history(since, gpu=gpu) if r["section"] == section]
        meta = {row_key(r): r for r in rows}
        series = []
        for k, vals in bucketed(rows, start, step, now).items():
            r = meta[k]
            name, _ = company(r["source"], r["provider"])
            pts = [[int((start + i * step) * 1000), v] for i, v in enumerate(vals) if v is not None]
            series.append({"key": k, "company": name, "tier": r["tier"],
                           "n": r["gpus_per_unit"] or 0, "points": pts})
        return {"gpu": gpu, "section": section, "days": days, "series": series}


DATA = Data()


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: bytes, ctype: str):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        try:
            if u.path == "/":
                self._send(UI_FILE.read_bytes(), "text/html; charset=utf-8")
            elif u.path == "/api/data":
                self._send(DATA.snapshot(), "application/json")
            elif u.path == "/api/history":
                q = parse_qs(u.query)
                days = max(1, min(3650, int(q.get("days", ["7"])[0])))
                body = DATA.history(q["gpu"][0], q.get("section", ["live"])[0], days)
                self._send(json.dumps(body).encode(), "application/json")
            else:
                self.send_error(404)
        except Exception as e:  # noqa: BLE001
            self.send_error(500, str(e)[:200])

    def log_message(self, *args):  # keep the terminal quiet
        pass


def main():
    from .__main__ import DB_PATH, acquire_fetcher_lock, fetch_loop
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print(f"The terminal is already running. Opening {url}")
        webbrowser.open(url)
        return
    lock = None if os.environ.get("GPUPRICES_NO_FETCH") else acquire_fetcher_lock()
    if lock:
        stop = threading.Event()
        threading.Thread(target=fetch_loop, args=(Store(DB_PATH), stop), daemon=True).start()
        print("Background fetcher started (live every 10-15 min, listed daily).")
    elif not os.environ.get("GPUPRICES_NO_FETCH"):
        print("A fetcher is already running elsewhere; the UI will read its cache.")
    print(f"GPU Price Terminal: {url}  (leave this window open; Ctrl+C to quit)")
    if not os.environ.get("GPUPRICES_NO_BROWSER"):
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
