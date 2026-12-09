"""LISTED sources with no API: public pricing pages, fetched once a day.

Each page is read with a conditional request, so an unchanged page costs one
tiny 304 response. If a page parses to nothing (layout changed, or the prices
are drawn by JavaScript), the fetcher keeps yesterday's values and flags the
source instead of retrying.

The label patterns below were written from the pages' visible text on
2026-12-09 and must be checked on the first real run (`python -m gpuprices check`).
"""
from __future__ import annotations

from .. import http
from ..models import COMMUNITY, LISTED, ON_DEMAND, SPOT, Quote
from . import DAY, FetchResult, Source, html_to_text, prices_after


class ParseError(Exception):
    pass


def _page_source(name: str, url: str, rows: list[tuple]):
    """rows: (label_regex, gpu, gpus_per_price, tiers) where tiers lists the tier
    of each consecutive $ amount after the label, e.g. (ON_DEMAND, SPOT)."""

    def fetch(state) -> FetchResult:
        try:
            r = http.request(url, etag=state["etag"], last_modified=state["last_modified"])
        except http.NotModified:
            return FetchResult([], unchanged=True)
        text = html_to_text(r.text())
        quotes = []
        for label, gpu, divisor, tiers in rows:
            prices = prices_after(text, label, max_prices=len(tiers))
            for tier, p in zip(tiers, prices):
                if p > 0:
                    quotes.append(Quote(name, LISTED, gpu, tier, round(p / divisor, 4),
                                        gpus_per_unit=divisor, raw_name=label))
        if not quotes:
            raise ParseError(f"{name}: no prices found; page layout may have changed")
        return FetchResult(quotes, etag=r.etag, last_modified=r.last_modified)

    return Source(name, LISTED, DAY, fetch, scraped=True)


OD = (ON_DEMAND,)

SOURCES = [
    # CoreWeave lists price per instance (8 GPUs; GB200 NVL72 instances hold 4).
    _page_source("coreweave", "https://www.coreweave.com/gpu-cloud-pricing", [
        (r"GB200 NVL72", "GB200", 4, OD),
        (r"HGX B300", "B300", 8, OD),
        (r"HGX B200", "B200", 8, OD),
        (r"HGX H200", "H200", 8, OD),
        (r"HGX H100", "H100 SXM", 8, OD),
        (r"\bGH200", "GH200", 1, OD),
        (r"\bA100\b", "A100 80GB", 8, OD),
        (r"\bL40S\b", "L40S", 8, OD),
        (r"RTX PRO 6000", "RTX PRO 6000", 8, OD),
    ]),
    # Nebius lists per GPU-hour: on-demand, then preemptible.
    _page_source("nebius", "https://nebius.com/prices", [
        (r"HGX B300", "B300", 1, (ON_DEMAND, SPOT)),
        (r"HGX B200", "B200", 1, (ON_DEMAND, SPOT)),
        (r"HGX H200", "H200", 1, (ON_DEMAND, SPOT)),
        (r"HGX H100", "H100 SXM", 1, (ON_DEMAND, SPOT)),
        (r"RTX PRO 6000", "RTX PRO 6000", 1, (ON_DEMAND, SPOT)),
        (r"L40S", "L40S", 1, (ON_DEMAND, SPOT)),
    ]),
    # Lambda lists per GPU-hour.
    _page_source("lambda", "https://lambda.com/pricing", [
        (r"HGX B200", "B200", 1, OD),
        (r"HGX H100", "H100 SXM", 1, OD),
        (r"HGX A100[^|]*\|[^$]*80 ?GB", "A100 80GB", 1, OD),
        (r"HGX A100[^|]*\|[^$]*40 ?GB", "A100 40GB", 1, OD),
    ]),
    # Runpod: public pricing page (its API key needs paid credit). Per GPU-hour;
    # first price is Secure Cloud, second Community Cloud where both are shown.
    _page_source("runpod", "https://www.runpod.io/gpu-pricing", [
        (r"\bB200\b", "B200", 1, (ON_DEMAND, COMMUNITY)),
        (r"\bH200\b", "H200", 1, (ON_DEMAND, COMMUNITY)),
        (r"H100 SXM", "H100 SXM", 1, (ON_DEMAND, COMMUNITY)),
        (r"H100 PCIe", "H100 PCIe", 1, (ON_DEMAND, COMMUNITY)),
        (r"A100 SXM", "A100 80GB", 1, (ON_DEMAND, COMMUNITY)),
        (r"\bL40S\b", "L40S", 1, (ON_DEMAND, COMMUNITY)),
        (r"MI300X", "MI300X", 1, (ON_DEMAND, COMMUNITY)),
        (r"RTX 4090", "RTX 4090", 1, (ON_DEMAND, COMMUNITY)),
    ]),
    # Oracle lists a GPU price per hour per shape.
    _page_source("oracle", "https://www.oracle.com/cloud/compute/pricing/", [
        (r"BM\.GPU\.GB200", "GB200", 1, OD),
        (r"BM\.GPU\.B200\.8", "B200", 1, OD),
        (r"BM\.GPU\.H200\.8", "H200", 1, OD),
        (r"BM\.GPU\.H100\.8", "H100 SXM", 1, OD),
        (r"BM\.GPU\.A100-v2\.8", "A100 80GB", 1, OD),
        (r"BM\.GPU\.L40S", "L40S", 1, OD),
        (r"BM\.GPU\.MI300X\.8", "MI300X", 1, OD),
    ]),
]
