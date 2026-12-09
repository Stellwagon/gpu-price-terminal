"""LISTED sources with no API: public pricing pages, fetched once a day.

Each page is read with a conditional request, so an unchanged page costs one
tiny 304 response. If a page parses to nothing (layout changed, or the prices
are drawn by JavaScript), the fetcher keeps yesterday's values and flags the
source instead of retrying.

Parsers were checked against the live pages on 2026-12-09.
"""
from __future__ import annotations

import json
import re
from typing import Callable

from .. import http
from ..models import COMMUNITY, LISTED, ON_DEMAND, RESERVED_1Y, RESERVED_3Y, SPOT, Quote, normalize_gpu
from . import DAY, FetchResult, Source, html_to_text, prices_after


class ParseError(Exception):
    pass


def _page_source(name: str, url: str, parse: Callable[[str], list]):
    """parse(html) -> list[Quote]. Handles conditional GET and empty-parse errors."""

    def fetch(state) -> FetchResult:
        try:
            r = http.request(url, etag=state["etag"], last_modified=state["last_modified"])
        except http.NotModified:
            return FetchResult([], unchanged=True)
        quotes = parse(r.text())
        if not quotes:
            raise ParseError(f"{name}: no prices found; page layout may have changed")
        return FetchResult(quotes, etag=r.etag, last_modified=r.last_modified)

    return Source(name, LISTED, DAY, fetch, scraped=True)


def label_parser(name: str, rows: list[tuple], start: str | None = None):
    """rows: (label_regex, gpu, gpus_per_price, tiers[, gpus_per_instance]) where tiers lists the tier
    of each consecutive $ amount after the label, e.g. (SPOT, ON_DEMAND).
    start: optional regex; only page text after its first match is searched."""

    def parse(html: str) -> list[Quote]:
        text = html_to_text(html)
        if start:
            m = re.search(start, text, flags=re.I)
            text = text[m.end():] if m else ""
        quotes = []
        for label, gpu, divisor, tiers, *size in rows:
            prices = prices_after(text, label, max_prices=len(tiers))
            for tier, p in zip(tiers, prices):
                if p > 0:
                    quotes.append(Quote(name, LISTED, gpu, tier, round(p / divisor, 4),
                                        gpus_per_unit=size[0] if size else divisor, raw_name=label))
        return quotes

    return parse


# --- CoreWeave: per-instance prices, "On-Demand Price: | $X | / Hour | Spot Price: | $Y|N/A"
COREWEAVE_ROWS = [  # (label as shown after "NVIDIA ", gpu, GPUs per instance)
    ("GB300 NVL72", "GB300", 4),
    ("GB200 NVL72", "GB200", 4),
    ("HGX B300", "B300", 8),
    ("HGX B200", "B200", 8),
    ("HGX H200", "H200", 8),
    ("HGX H100", "H100 SXM", 8),
    ("GH200", "GH200", 1),
    ("A100", "A100 80GB", 8),
    ("L40S", "L40S", 8),
    ("L40", "L40", 8),
    ("RTX PRO 6000 Blackwell Server Edition (Standard Memory)", "RTX PRO 6000", 8),
]
_MONEY = r"\$([\d,]+(?:\.\d+)?)"


def parse_coreweave(html: str) -> list[Quote]:
    text = html_to_text(html)
    quotes = []
    for label, gpu, n in COREWEAVE_ROWS:
        m = re.search(r"NVIDIA " + re.escape(label) +
                      r" \| On-Demand Price: \| ([^|]+) \| / Hour \| Spot Price: \| ([^|]+) \|", text)
        if not m:
            continue
        for tier, raw in ((ON_DEMAND, m.group(1)), (SPOT, m.group(2))):
            pm = re.fullmatch(_MONEY, raw.strip())
            if pm:
                quotes.append(Quote("coreweave", LISTED, gpu, tier,
                                    round(float(pm.group(1).replace(",", "")) / n, 4),
                                    gpus_per_unit=n, raw_name="NVIDIA " + label))
    return quotes


# --- Runpod: the page embeds schema.org JSON-LD with both clouds' prices -------
def parse_runpod(html: str) -> list[Quote]:
    quotes = []
    for block in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        items = data.get("@graph", [data]) if isinstance(data, dict) else data
        for it in items:
            if not isinstance(it, dict) or it.get("@type") != "Product":
                continue
            name = re.sub(r"\s*GPU on Runpod$", "", it.get("name", ""))
            gpu = normalize_gpu(name)
            if not gpu:
                continue
            offers = it.get("offers") or {}
            for o in offers.get("offers", [offers]):
                tier = {"Secure Cloud": ON_DEMAND, "Community Cloud": COMMUNITY}.get(o.get("name"))
                try:
                    price = float(o.get("price"))
                except (TypeError, ValueError):
                    continue
                if tier and price > 0 and o.get("priceCurrency", "USD") == "USD":
                    quotes.append(Quote("runpod", LISTED, gpu, tier, price,
                                        raw_name=name, provider="Runpod " + o["name"]))
    return quotes


# --- Google Cloud TPU: static HTML table, per chip-hour, on-demand column first ----
# Row shape: "Ironwood | us-central1 | Iowa | $12.00 | ..." (first region listed per version).
TPU_LABELS = {"Ironwood": "TPU v7 Ironwood", "Trillium": "TPU v6e Trillium",
              "TPU v5p": "TPU v5p", "TPU v5e": "TPU v5e"}


def parse_gcp_tpu(html: str) -> list[Quote]:
    text = html_to_text(html)
    m = re.search(r"\(per chip-hour\)", text)
    text = text[m.end():] if m else text
    quotes = []
    for label, gpu in TPU_LABELS.items():
        # Columns: on-demand | DWS flex-start | DWS calendar | 1-year commit | 3-year commit
        r = re.search(re.escape(label) + r" \| ([a-z]+-[a-z]+\d+) \| [^|]+ \| \$([\d.]+)"
                      r"(?: \| ([^|]+) \| ([^|]+) \| \$([\d.]+) \| \$([\d.]+))?", text)
        if not (r and 0 < float(r.group(2)) < 100):   # sanity: hourly, not the monthly table
            continue
        for tier, val in ((ON_DEMAND, r.group(2)), (RESERVED_1Y, r.group(5)), (RESERVED_3Y, r.group(6))):
            if val and 0 < float(val) < 100:
                quotes.append(Quote("gcp-tpu", LISTED, gpu, tier, float(val), gpus_per_unit=0,
                                    region=r.group(1), raw_name=label + " (per chip-hour)"))
    return quotes


SOURCES = [
    _page_source("coreweave", "https://www.coreweave.com/pricing", parse_coreweave),
    # Nebius lists per GPU-hour (instance size not shown, so stored as 0 = per GPU): preemptible ("from $X", the spot floor), then on-demand.
    _page_source("nebius", "https://nebius.com/prices", label_parser("nebius", [
        (r"NVIDIA HGX B300", "B300", 1, (SPOT, ON_DEMAND), 0),
        (r"NVIDIA HGX B200", "B200", 1, (SPOT, ON_DEMAND), 0),
        (r"NVIDIA HGX H200", "H200", 1, (SPOT, ON_DEMAND), 0),
        (r"NVIDIA HGX H100", "H100 SXM", 1, (SPOT, ON_DEMAND), 0),
        (r"NVIDIA RTX PRO 6000", "RTX PRO 6000", 1, (SPOT, ON_DEMAND), 0),
        (r"NVIDIA L40S with Intel CPU", "L40S", 1, (SPOT, ON_DEMAND), 0),
    ], start=r"NVIDIA GPU Instances")),
    # Lambda lists per GPU-hour. Read the on-demand "Instances pricing" tables,
    # not the 1-Click Clusters table above them; first match is the 8x table.
    _page_source("lambda", "https://lambda.com/pricing", label_parser("lambda", [
        (r"NVIDIA HGX B200 \| 180 GB", "B200", 1, (ON_DEMAND,), 8),
        (r"NVIDIA HGX H100 \| 80 GB", "H100 SXM", 1, (ON_DEMAND,), 8),
        (r"NVIDIA H100 PCIe \| 80 GB", "H100 PCIe", 1, (ON_DEMAND,), 1),
        (r"NVIDIA HGX A100 \| 80 GB", "A100 80GB", 1, (ON_DEMAND,), 8),
        (r"NVIDIA HGX A100 \| 40 GB", "A100 40GB", 1, (ON_DEMAND,), 8),
        (r"NVIDIA GH200 \| 96 GB", "GH200", 1, (ON_DEMAND,), 1),
    ], start=r"Instances pricing")),
    _page_source("runpod", "https://www.runpod.io/pricing", parse_runpod),
    _page_source("gcp-tpu", "https://cloud.google.com/tpu/pricing", parse_gcp_tpu),
    # Oracle's pricing page fills prices with JavaScript; it is read from
    # Oracle's public price-list API instead: see listed.py.
]
