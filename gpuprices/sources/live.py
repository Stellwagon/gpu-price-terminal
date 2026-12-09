"""LIVE market sources: official marketplace APIs, polled every 10-15 minutes."""
from __future__ import annotations

import os
import time

from .. import http
from ..models import COMMUNITY, LIVE, ON_DEMAND, SPOT, TRADED, Quote, normalize_gpu
from . import MIN, FetchResult, Source, aggregate_offers


# --- Shadeform: one call covers ~20 neoclouds ------------------------------
def fetch_shadeform(state) -> FetchResult:
    headers = {}
    if os.environ.get("SHADEFORM_API_KEY"):
        headers["X-API-KEY"] = os.environ["SHADEFORM_API_KEY"]
    data = http.request("https://api.shadeform.ai/v1/instances/types", headers=headers).json()
    offers = []
    for it in data.get("instance_types", []):
        cfg = it.get("configuration") or {}
        n = cfg.get("num_gpus") or 0
        if n <= 0:
            continue
        # Only count instance types launchable right now. The documented on-demand
        # price is in cents; the per-region spot price has unstated units, so skip it.
        if not any(av.get("available") and av.get("rental_type", "on_demand") == "on_demand"
                   for av in it.get("availability", [])):
            continue
        usd = (it.get("hourly_price") or 0) / 100
        offers.append((cfg.get("gpu_type", ""), ON_DEMAND, usd / n, it.get("cloud"), n))
    return FetchResult(aggregate_offers("shadeform", LIVE, offers))


# --- Vast.ai: per-machine offers --------------------------------------------
# Exact gpu_name strings as the API returns them (spaces, not underscores), checked 2026-12-09.
VAST_GPUS = ["H100 SXM", "H100 PCIE", "H100 NVL", "H200", "H200 NVL", "B200", "B300", "GB200",
             "GH200 SXM", "A100 SXM4", "A100 PCIE", "L40S", "L40", "RTX PRO 6000 S",
             "RTX PRO 6000 WS", "RTX PRO 6000 Max-Q", "RTX 6000Ada", "RTX 5090", "RTX 4090", "MI300X",
             "MI325X", "MI355X", "GB300", "L4"]


def fetch_vast(state) -> FetchResult:
    key = os.environ["VAST_API_KEY"]
    offers = []
    for kind, tier in (("ondemand", ON_DEMAND), ("bid", SPOT)):
        body = {
            "limit": 1000,
            "type": kind,
            "rentable": {"eq": True},
            "rented": {"eq": False},
            "verified": {"eq": True},
            "gpu_name": {"in": VAST_GPUS},
        }
        data = http.request("https://console.vast.ai/api/v0/bundles/", method="POST",
                            headers={"Authorization": f"Bearer {key}"}, body=body).json()
        rows = data.get("offers", [])
        if isinstance(rows, dict):
            rows = [rows]
        for o in rows:
            n = o.get("num_gpus") or 0
            price = o.get("min_bid") if kind == "bid" else o.get("dph_total")
            if n and price:
                offers.append((o.get("gpu_name", ""), tier, price / n, None, n))
        time.sleep(2)  # space the two calls
    return FetchResult(aggregate_offers("vast", LIVE, offers))


# --- RunPod API (needs a key; Runpod keys need account credit, so unused) ----
# Runpod is read from its public pricing page instead: see scraped.py.
def fetch_runpod(state) -> FetchResult:
    key = os.environ["RUNPOD_API_KEY"]
    data = http.request("https://api.runpod.io/v2/catalog/gpus",
                        headers={"Authorization": f"Bearer {key}"}).json()
    quotes = []
    for g in data.get("gpus", []):
        gpu = normalize_gpu(g.get("id", "") + " " + g.get("name", ""))
        if not gpu:
            continue
        price = g.get("price") or {}
        for field, tier in (("secure", ON_DEMAND), ("community", COMMUNITY)):
            if price.get(field):
                quotes.append(Quote("runpod", LIVE, gpu, tier, float(price[field]),
                                    raw_name=g.get("id"), provider="RunPod " + field))
    return FetchResult(quotes)


# --- SF Compute: actual traded prices ----------------------------------------
def fetch_sfcompute(state) -> FetchResult:
    key = os.environ["SFCOMPUTE_TOKEN"]
    now = int(time.time())
    # Fills for delivery windows starting in the next ~day; price is per NODE-hour (8 GPUs).
    url = ("https://api.sfcompute.com/preview/v2/orderbook/fills"
           f"?start_at={now}&end_at={now + 86400}&limit=200&since_at={now - 86400}")
    offers = []
    for accel in ("H100", "H200", "B200"):
        try:
            data = http.request(url + f"&requirements=accelerator:{accel}",
                                headers={"Authorization": f"Bearer {key}"}).json()
        except http.RateLimited:
            raise
        except Exception:
            continue  # accelerator not offered
        for f in data.get("data", data.get("fills", [])):
            p = f.get("dollars_per_node_hour")
            if p:
                offers.append((accel, TRADED, float(p) / 8, None, 8))
        time.sleep(2)
    return FetchResult(aggregate_offers("sfcompute", LIVE, offers))


# --- TensorDock: API shut down (HTTP 410, "TensorDock is now Lightning AI"). Removed.


SOURCES = [
    Source("shadeform", LIVE, 15 * MIN, fetch_shadeform),
    Source("vast", LIVE, 10 * MIN, fetch_vast, key_env="VAST_API_KEY"),
    Source("sfcompute", LIVE, 15 * MIN, fetch_sfcompute, key_env="SFCOMPUTE_TOKEN"),
]
