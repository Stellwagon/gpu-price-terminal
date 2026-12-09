"""The terminal app: a local page in your browser, fed only from the cache.

  python3 -m gpuprices app

Starts one background fetcher (same schedule and backoff as `run`) and a small
web server on 127.0.0.1 (this computer only). The page never calls a provider;
it asks this server, which reads the SQLite cache.
"""
from __future__ import annotations

import bisect
import json
import os
import statistics
import threading
import time
import webbrowser
from datetime import date, datetime, timedelta, timezone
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


def parse_key(k: str) -> dict:
    section, gpu, source, provider, tier, n = k.split("|")
    return {"section": section, "gpu": gpu, "source": source, "provider": provider or None,
            "tier": tier, "gpus_per_unit": int(n)}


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


# --- chip index: one price per company, then the median across companies ------
# (the same idea as the SemiAnalysis and Silicon Data GPU rental indices, on free data)
def chip_stats(items) -> dict:
    """items: (key_dict, price, offers). Returns {(section, gpu): stats}."""
    g: dict = {}
    for k, price, offers in items:
        if price is None:
            continue
        s = g.setdefault((k["section"], k["gpu"]), {"od": {}, "spot": {}, "1y": {}, "3y": {}, "avail": 0, "all": []})
        co = company(k["source"], k["provider"])[0]
        bucket = {"on_demand": "od", "spot": "spot", "1y": "1y", "3y": "3y"}.get(k["tier"])
        if bucket:
            s[bucket].setdefault(co, []).append(price)
        if k["tier"] == "on_demand":
            s["all"].append(price)
        s["avail"] += offers or 0
    out = {}
    for key, s in g.items():
        def mid(d):
            return round(statistics.median(statistics.median(v) for v in d.values()), 4) if d else None
        out[key] = {"mid": mid(s["od"]), "lo": min(s["all"]) if s["all"] else None,
                    "hi": max(s["all"]) if s["all"] else None, "nprov": len(s["od"]),
                    "spot": mid(s["spot"]), "r1y": mid(s["1y"]), "r3y": mid(s["3y"]), "avail": s["avail"]}
    return out


# --- company spreads: each listed cloud's on-demand price vs the live market index ---
NEOCLOUDS = {"CoreWeave", "Nebius", "Lambda", "Runpod"}   # everything else listed = hyperscaler


def spreads_from(prices: dict, stats: dict | None = None) -> dict:
    """prices: row key -> price. Returns {(company, gpu): {...}} with gpu "ALL" for the
    company's median premium across chips. Spread = company price / live index - 1, in %."""
    if stats is None:
        stats = chip_stats((parse_key(k), v, 0) for k, v in prices.items() if v is not None)
    co: dict = {}
    for k, v in prices.items():
        if v is None:
            continue
        p = parse_key(k)
        if p["section"] != "listed" or p["tier"] != "on_demand":
            continue
        co.setdefault((company(p["source"], p["provider"])[0], p["gpu"]), []).append(v)
    out: dict = {}
    for (name, gpu), vals in co.items():
        price = statistics.median(vals)
        mkt = (stats.get(("live", gpu)) or {}).get("mid")
        peers = (stats.get(("listed", gpu)) or {}).get("mid")
        out[(name, gpu)] = {"price": round(price, 4), "mkt": mkt,
                            "spr": round((price / mkt - 1) * 100, 2) if mkt else None,
                            "peers": round((price / peers - 1) * 100, 2) if peers else None}
    by_co: dict = {}
    for (name, gpu), v in out.items():
        if v["spr"] is not None:
            by_co.setdefault(name, []).append(v["spr"])
    for name, sprs in by_co.items():
        out[(name, "ALL")] = {"price": None, "mkt": None, "spr": round(statistics.median(sprs), 2),
                              "peers": None, "nchips": len(sprs)}
    return out


def closes_for(rows) -> dict:
    prices = {row_key(r): r["usd_per_gpu_hr"] for r in rows}
    stats = chip_stats((parse_key(k), v, 0) for k, v in prices.items())
    out = dict(prices)
    for (section, gpu), st in stats.items():
        for f in ("mid", "lo", "hi", "spot", "r1y", "r3y"):
            out[f"IDX|{section}|{gpu}|{f}"] = st[f]
    for (name, gpu), v in spreads_from(prices, stats).items():
        out[f"SPR|{name}|{gpu}"] = v["spr"]
    return out


def local_day(ts: float) -> date:
    return datetime.fromtimestamp(ts).date()


def day_end_iso(d: date) -> str:
    nxt = d + timedelta(days=1)
    t = datetime(nxt.year, nxt.month, nxt.day).timestamp()   # local midnight
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


CLOSES_VERSION = 2   # bump when closes_for() gains new keys: old days get recomputed


def update_closes(st: Store) -> None:
    """Write a closing price for every finished day that doesn't have one yet."""
    first = st.first_time()
    if not first:
        return
    d, today = local_day(_ts(first)), local_day(time.time())
    done = st.closed_days(CLOSES_VERSION)
    while d < today:
        if d.isoformat() not in done:
            rows = st.latest(before=day_end_iso(d))
            if rows:
                st.save_closes(d.isoformat(), {**closes_for(rows), f"META|v{CLOSES_VERSION}": 1})
        d += timedelta(days=1)


class Closes:
    def __init__(self, rows):
        self.by: dict[str, tuple[list, list]] = {}
        for r in rows:
            days, vals = self.by.setdefault(r["key"], ([], []))
            days.append(r["day"])
            vals.append(r["price"])

    def at(self, key: str, d: date):
        """Close on or before day d (prices carry forward)."""
        days, vals = self.by.get(key, ([], []))
        i = bisect.bisect_right(days, d.isoformat())
        return vals[i - 1] if i else None

    def changes(self, key: str, last) -> dict:
        today = local_day(time.time())
        ref = {"d1": today - timedelta(days=1), "w1": today - timedelta(days=7),
               "m1": today - timedelta(days=30), "ytd": date(today.year - 1, 12, 31)}
        out = {}
        for f, d in ref.items():
            v = self.at(key, d)
            if key.startswith("SPR|"):   # spreads move in percentage points
                out[f] = round(last - v, 2) if (v is not None and last is not None) else None
            else:
                out[f] = round((last / v - 1) * 100, 2) if (v and last is not None) else None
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
                update_closes(st)
                self.cache = json.dumps(self._build(st)).encode()
                self.cache_ver = ver
            return self.cache

    def _build(self, st: Store) -> dict:
        cl = Closes(st.closes())
        latest = st.latest()
        quotes = []
        for r in latest:
            k = row_key(r)
            name, tick = company(r["source"], r["provider"])
            quotes.append({
                "key": k, "section": r["section"], "gpu": r["gpu"], "source": r["source"],
                "company": name, "ticker": tick, "tier": r["tier"], "n": r["gpus_per_unit"] or 0,
                "price": r["usd_per_gpu_hr"], "low": r["low"], "avail": r["n_offers"],
                "region": r["region"], "raw": r["raw_name"], "at": r["fetched_at"],
                **cl.changes(k, r["usd_per_gpu_hr"]),
            })
        stats = chip_stats((parse_key(q["key"]), q["price"], q["avail"]) for q in quotes)
        index = []
        for (section, gpu), s in stats.items():
            if all(s[f] is None for f in ("mid", "spot", "r1y", "r3y")):
                continue
            index.append({"section": section, "gpu": gpu, **s,
                          **cl.changes(f"IDX|{section}|{gpu}|mid", s["mid"])})
        spreads = []
        for (name, gpu), v in spreads_from({q["key"]: q["price"] for q in quotes}, stats).items():
            tick = next((q["ticker"] for q in quotes if q["company"] == name), "")
            spreads.append({"company": name, "ticker": tick, "gpu": gpu, **v,
                            "group": "NEOCLOUDS" if name in NEOCLOUDS else "HYPERSCALERS",
                            **(cl.changes(f"SPR|{name}|{gpu}", v["spr"]) if v["spr"] is not None else {})})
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
        return {"now": time.time(), "quotes": quotes, "index": index, "spreads": spreads, "sources": sources,
                "chips": [{"name": c, "vendor": v, "gen": g} for c, v, g in CHIPS],
                "unpriced": [{"name": c, "vendor": v, "why": w} for c, v, w in UNPRICED]}

    def spread_history(self, gpu: str, days: int) -> dict:
        """Every company's spread for one chip (or "ALL" = each company's median), over time."""
        now = time.time()
        st = self.store()
        series: dict[str, list] = {}
        if days > 7:
            with self.lock:
                update_closes(st)
            cutoff = local_day(now - days * 86400).isoformat()
            for r in st.closes("SPR|"):
                if r["day"] >= cutoff and r["key"].endswith("|" + gpu):
                    t = datetime.fromisoformat(r["day"] + "T23:59:00").timestamp()
                    series.setdefault(r["key"], []).append([int(t * 1000), r["price"]])
        else:
            step = 600 if days <= 2 else HOUR
            start = now - days * 86400
            since = datetime.fromtimestamp(start, timezone.utc).isoformat(timespec="seconds")
            b = bucketed(st.history(since, gpu=None if gpu == "ALL" else gpu), start, step, now)
            n = len(next(iter(b.values()))) if b else 0
            for i in range(n):
                t = int((start + i * step) * 1000)
                for (name, g), v in spreads_from({k: vals[i] for k, vals in b.items()}).items():
                    if g == gpu and v["spr"] is not None:
                        series.setdefault(f"SPR|{name}|{g}", []).append([t, v["spr"]])
        cur = spreads_from({row_key(r): r["usd_per_gpu_hr"] for r in st.latest()})
        for (name, g), v in cur.items():
            if g == gpu and v["spr"] is not None:
                series.setdefault(f"SPR|{name}|{g}", []).append([int(now * 1000), v["spr"]])
        return {"gpu": gpu, "days": days, "series": [{"key": k, "label": k.split("|")[1], "points": p}
                                                      for k, p in series.items()]}

    def history(self, gpu: str, section: str, days: int, key: str | None) -> dict:
        """key=None: the chip index (median with low-high band). Otherwise one row,
        drawn against the chip's other rows in grey."""
        now = time.time()
        st = self.store()
        if days > 7:   # daily closes, plus today's live value
            with self.lock:
                update_closes(st)
            cutoff = local_day(now - days * 86400).isoformat()
            prefix = f"IDX|{section}|{gpu}|" if key is None else f"{section}|{gpu}|"
            rows = [r for r in st.closes(prefix) if r["day"] >= cutoff]
            cur = closes_for(st.latest())
            series: dict[str, list] = {}
            for r in rows:
                t = datetime.fromisoformat(r["day"] + "T23:59:00").timestamp()
                series.setdefault(r["key"], []).append([int(t * 1000), r["price"]])
            for k, v in cur.items():
                if k.startswith(prefix) and v is not None:
                    series.setdefault(k, []).append([int(now * 1000), v])
        else:          # every snapshot, bucketed
            step = 600 if days <= 2 else HOUR
            start = now - days * 86400
            since = datetime.fromtimestamp(start, timezone.utc).isoformat(timespec="seconds")
            rows = [r for r in st.history(since, gpu=gpu) if r["section"] == section]
            b = bucketed(rows, start, step, now)
            series = {}
            if key is None:
                n = len(next(iter(b.values()))) if b else 0
                for i in range(n):
                    stt = chip_stats((parse_key(k), v[i], 0) for k, v in b.items()).get((section, gpu))
                    if stt:
                        t = int((start + i * step) * 1000)
                        for f in ("mid", "lo", "hi"):
                            if stt[f] is not None:
                                series.setdefault(f"IDX|{section}|{gpu}|{f}", []).append([t, stt[f]])
            else:
                for k, vals in b.items():
                    series[k] = [[int((start + i * step) * 1000), v] for i, v in enumerate(vals) if v is not None]
        out = []
        for k, pts in series.items():
            if k.startswith("IDX|"):
                out.append({"key": k, "label": k.split("|")[3], "points": pts})
            else:
                p = parse_key(k)
                out.append({"key": k, "label": company(p["source"], p["provider"])[0],
                            "tier": p["tier"], "n": p["gpus_per_unit"], "points": pts})
        return {"gpu": gpu, "section": section, "days": days, "key": key, "series": out}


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
            elif u.path == "/api/spread_history":
                q = parse_qs(u.query)
                days = max(1, min(3650, int(q.get("days", ["30"])[0])))
                self._send(json.dumps(DATA.spread_history(q["gpu"][0], days)).encode(), "application/json")
            elif u.path == "/api/history":
                q = parse_qs(u.query)
                days = max(1, min(3650, int(q.get("days", ["7"])[0])))
                body = DATA.history(q["gpu"][0], q.get("section", ["live"])[0], days,
                                    q.get("key", [None])[0] or None)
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
    if os.environ.get("GPUPRICES_WATCH_PARENT"):
        # Started by the Mac app: stop when the app is gone, even if it crashed.
        parent = os.getppid()

        def watch():
            while os.getppid() == parent:
                time.sleep(2)
            os._exit(0)
        threading.Thread(target=watch, daemon=True).start()
    print(f"GPU Price Terminal: {url}  (leave this window open; Ctrl+C to quit)")
    if not os.environ.get("GPUPRICES_NO_BROWSER"):
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
