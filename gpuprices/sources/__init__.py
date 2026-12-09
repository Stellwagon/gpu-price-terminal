"""Source registry. Each source declares its section, schedule and fetch()."""
from __future__ import annotations

import os
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Callable

from ..models import Quote, normalize_gpu

MIN = 60
HOUR = 3600
DAY = 86400


@dataclass
class Source:
    name: str
    section: str
    interval_s: int                 # normal schedule
    fetch: Callable                 # fetch(state_row) -> FetchResult
    key_env: str | None = None      # env var holding an API key, if one is needed
    scraped: bool = False           # pricing page, not an API: once a day, conditional GET

    def has_key(self) -> bool:
        return self.key_env is None or bool(os.environ.get(self.key_env))


@dataclass
class FetchResult:
    quotes: list[Quote]
    etag: str | None = None
    last_modified: str | None = None
    unchanged: bool = False   # 304 / same version: keep last snapshot, don't re-save


def aggregate_offers(source: str, section: str, offers: list[tuple[str, str, float, str]]) -> list[Quote]:
    """offers: (raw_name, tier, usd_per_gpu_hr, provider[, gpus_per_instance]).
    Returns median/low/count per (gpu, tier, provider, instance size): 1x and 8x stay apart."""
    groups: dict[tuple, list[float]] = defaultdict(list)
    raw: dict[tuple, str] = {}
    for raw_name, tier, price, provider, *size in offers:
        gpu = normalize_gpu(raw_name)
        if gpu is None or price is None or price <= 0:
            continue
        k = (gpu, tier, provider, int(size[0]) if size and size[0] else 1)
        groups[k].append(price)
        raw.setdefault(k, raw_name)
    out = []
    for (gpu, tier, provider, n), prices in groups.items():
        out.append(Quote(
            source=source, section=section, gpu=gpu, tier=tier, gpus_per_unit=n,
            usd_per_gpu_hr=round(statistics.median(prices), 4),
            low=round(min(prices), 4), n_offers=len(prices),
            provider=provider, raw_name=raw[(gpu, tier, provider, n)],
        ))
    return out


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def html_to_text(html: str) -> str:
    p = _TextExtractor()
    p.feed(html)
    return " | ".join(p.parts)


PRICE_RE = re.compile(r"\$\s?(\d{1,4}(?:,\d{3})*(?:\.\d{1,4})?)")


def prices_after(text: str, label_regex: str, window: int = 400, max_prices: int = 2) -> list[float]:
    """First dollar amounts that follow a label in page text. Used by the pricing-page scrapers."""
    m = re.search(label_regex, text, flags=re.I)
    if not m:
        return []
    chunk = text[m.end(): m.end() + window]
    return [float(x.replace(",", "")) for x in PRICE_RE.findall(chunk)[:max_prices]]


def all_sources() -> list[Source]:
    from . import live, listed, scraped
    return live.SOURCES + listed.SOURCES + scraped.SOURCES
