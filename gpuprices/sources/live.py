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
        offers.append((cfg.get("gpu_type", ""), ON_DEMAND, usd / n, it.get("cloud")))
    return FetchResult(aggregate_offers("shadeform", LIVE, offers))


# --- Vast.ai: per-machine offers --------------------------------------------
VAST_GPUS = ["H100_SXM", "H100_PCIE", "H100_NVL", "H200", "H200_NVL", "B200", "GH200_SXM",
             "A100_SXM4", "A100_PCIE", "L40S", "L40", "RTX_PRO_6000", "RTX_5090", "RTX_4090", "MI300X"]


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
                offers.append((o.get("gpu_name", ""), tier, price / n, None))
        time.sleep(2)  # space the two calls
    return FetchResult(aggregate_offers("vast", LIVE, offers))


# --- RunPod: already per-GPU, secure vs community ----------------------------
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
                offers.append((accel, TRADED, float(p) / 8, None))
        time.sleep(2)
    return FetchResult(aggregate_offers("sfcompute", LIVE, offers))


# --- TensorDock ---------------------------------------------------------------
def fetch_tensordock(state) -> FetchResult:
    headers = {}
    if os.environ.get("TENSORDOCK_API_KEY"):
        headers["Authorization"] = f"Bearer {os.environ['TENSORDOCK_API_KEY']}"
    data = http.request("https://dashboard.tensordock.com/api/v2/hostnodes", headers=headers).json()
    nodes = data.get("data", {}).get("hostnodes", data.get("hostnodes", []))
    offers = []
    for node in nodes:
        for g in node.get("gpus", []) or node.get("available_resources", {}).get("gpus", []):
            if g.get("price_per_hr"):
                offers.append((g.get("v0Name") or g.get("name", ""), ON_DEMAND, float(g["price_per_hr"]), None))
    return FetchResult(aggregate_offers("tensordock", LIVE, offers))


SOURCES = [
    Source("shadeform", LIVE, 15 * MIN, fetch_shadeform),
    Source("vast", LIVE, 10 * MIN, fetch_vast, key_env="VAST_API_KEY"),
    Source("runpod", LIVE, 10 * MIN, fetch_runpod, key_env="RUNPOD_API_KEY"),
    Source("sfcompute", LIVE, 15 * MIN, fetch_sfcompute, key_env="SFCOMPUTE_TOKEN"),
    Source("tensordock", LIVE, 15 * MIN, fetch_tensordock),
]
