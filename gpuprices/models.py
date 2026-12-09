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
RESERVED_1Y = "1y"     # 1-year reserved / committed contract, no upfront, per hour
RESERVED_3Y = "3y"     # 3-year reserved / committed contract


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
    (r"ironwood|tpu\s*v?7", "TPU v7 Ironwood"),
    (r"trillium|tpu\s*v6", "TPU v6e Trillium"),
    (r"tpu\s*v5p", "TPU v5p"),
    (r"tpu\s*v5\s*(e|lite)", "TPU v5e"),
    (r"trainium\s*3|\btrn3\b", "Trainium3"),
    (r"trainium\s*2|\btrn2\b", "Trainium2"),
    (r"trainium|\btrn1", "Trainium"),
    (r"inferentia\s*2|\binf2\b", "Inferentia2"),
    (r"gaudi\s*3", "Gaudi 3"),
    (r"gaudi\s*2", "Gaudi 2"),
    (r"gaudi|\bdl1\b", "Gaudi"),
    (r"v100", "V100"),
]

# Chip catalog in display order: vendor, then relevance (flagship / current gen first).
# (canonical name, vendor, generation)
CHIPS: list[tuple[str, str, str]] = [
    ("GB300", "NVIDIA", "Blackwell Ultra"),
    ("B300", "NVIDIA", "Blackwell Ultra"),
    ("GB200", "NVIDIA", "Blackwell"),
    ("B200", "NVIDIA", "Blackwell"),
    ("H200", "NVIDIA", "Hopper"),
    ("GH200", "NVIDIA", "Hopper"),
    ("H100 SXM", "NVIDIA", "Hopper"),
    ("H100 NVL", "NVIDIA", "Hopper"),
    ("H100 PCIe", "NVIDIA", "Hopper"),
    ("RTX PRO 6000", "NVIDIA", "Blackwell"),
    ("A100 80GB", "NVIDIA", "Ampere"),
    ("A100 80GB PCIe", "NVIDIA", "Ampere"),
    ("A100 40GB", "NVIDIA", "Ampere"),
    ("L40S", "NVIDIA", "Ada"),
    ("L40", "NVIDIA", "Ada"),
    ("RTX 6000 Ada", "NVIDIA", "Ada"),
    ("L4", "NVIDIA", "Ada"),
    ("RTX 5090", "NVIDIA", "Blackwell (consumer)"),
    ("RTX 4090", "NVIDIA", "Ada (consumer)"),
    ("V100", "NVIDIA", "Volta"),
    ("MI355X", "AMD", "CDNA 4"),
    ("MI325X", "AMD", "CDNA 3"),
    ("MI300X", "AMD", "CDNA 3"),
    ("TPU v7 Ironwood", "Google", "TPU"),
    ("TPU v6e Trillium", "Google", "TPU"),
    ("TPU v5p", "Google", "TPU"),
    ("TPU v5e", "Google", "TPU"),
    ("Trainium3", "AWS", "Trainium"),
    ("Trainium2", "AWS", "Trainium"),
    ("Trainium", "AWS", "Trainium"),
    ("Inferentia2", "AWS", "Inferentia"),
    ("Gaudi 3", "Intel", "Gaudi"),
    ("Gaudi 2", "Intel", "Gaudi"),
    ("Gaudi", "Intel", "Gaudi"),
]

# AI chips with no public per-hour rental price (sold per token, internal-only, or quote-only).
UNPRICED: list[tuple[str, str, str]] = [
    ("Rubin / Vera Rubin", "NVIDIA", "next gen, not yet rentable"),
    ("MI400 series", "AMD", "next gen, not yet rentable"),
    ("Groq LPU", "Groq", "sold per token only"),
    ("Cerebras WSE-3", "Cerebras", "sold per token only"),
    ("SambaNova SN40L", "SambaNova", "sold per token only"),
    ("Maia 100 / 200", "Microsoft", "internal to Azure services"),
    ("MTIA", "Meta", "internal only"),
    ("Trainium2 / Trainium3", "AWS", "capacity blocks and quotes, no on-demand list price yet"),
    ("Gaudi 3", "Intel", "IBM Cloud / Intel Tiber quotes; no public hourly list"),
]

TRACKED = [canon for canon, _, _ in CHIPS]


def normalize_gpu(name: str) -> str | None:
    """Map a vendor string (e.g. 'NVIDIA H100 80GB HBM3', 'H100_SXM') to a canonical model."""
    s = name.lower().replace("_", " ").replace("-", " ")
    for pat, canon in _PATTERNS:
        if re.search(pat, s):
            return canon
    return None
