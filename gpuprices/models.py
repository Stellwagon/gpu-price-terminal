"""Quote record and GPU model-name normalization.

Every price leaving a source is USD per single GPU-hour.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

LIVE = "live"
LISTED = "listed"

# Tiers are kept apart, never blended into one number.
ON_DEMAND = "on_demand"
SPOT = "spot"          # spot / preemptible / interruptible
COMMUNITY = "community"
TRADED = "traded"      # actual fills on an exchange (SF Compute)


@dataclass
class Quote:
    source: str
    section: str          # LIVE or LISTED
    gpu: str              # canonical model, e.g. "H100 SXM"
    tier: str
    usd_per_gpu_hr: float
    gpus_per_unit: int = 1
    region: str | None = None
    provider: str | None = None   # underlying cloud for aggregators (Shadeform)
    raw_name: str | None = None
    low: float | None = None      # live markets: lowest offer; usd_per_gpu_hr is the median
    n_offers: int | None = None   # live markets: depth behind the median
    fetched_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))


# Order matters: more specific patterns first.
_PATTERNS: list[tuple[str, str]] = [
    (r"gb300", "GB300"),
    (r"gb200", "GB200"),
    (r"gh200", "GH200"),
    (r"b300", "B300"),
    (r"b200", "B200"),
    (r"h200", "H200"),
    (r"h100.*(pcie)", "H100 PCIe"),
    (r"h100.*nvl", "H100 NVL"),
    (r"h100", "H100 SXM"),
    (r"a100.*(40\s*gb|40g)", "A100 40GB"),
    (r"a100.*(pcie)", "A100 80GB PCIe"),
    (r"a100", "A100 80GB"),
    (r"l40s", "L40S"),
    (r"\bl40\b", "L40"),
    (r"\bl4\b", "L4"),
    (r"rtx\s*pro\s*6000", "RTX PRO 6000"),
    (r"rtx\s*6000\s*ada", "RTX 6000 Ada"),
    (r"rtx\s*_?5090", "RTX 5090"),
    (r"rtx\s*_?4090", "RTX 4090"),
    (r"mi355", "MI355X"),
    (r"mi325", "MI325X"),
    (r"mi300", "MI300X"),
    (r"v100", "V100"),
]

TRACKED = [canon for _, canon in _PATTERNS]


def normalize_gpu(name: str) -> str | None:
    """Map a vendor string (e.g. 'NVIDIA H100 80GB HBM3', 'H100_SXM') to a canonical model."""
    s = name.lower().replace("_", " ").replace("-", " ")
    for pat, canon in _PATTERNS:
        if re.search(pat, s):
            return canon
    return None
