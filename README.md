# GPU Price Terminal

Personal terminal for GPU rental prices, in two sections shown side by side:

- **LIVE**: marketplace prices that move all day (Shadeform, Vast.ai, SF Compute).
- **LISTED**: published cloud prices (CoreWeave, Nebius, Lambda, Oracle, Runpod, Azure, AWS, Google Cloud).

Every price is normalized to **USD per single GPU-hour** (per chip-hour for TPUs, Trainium, Inferentia, Gaudi), with tiers (on-demand, spot, community, traded) and instance sizes (1x, 8x, NVL72 ...) kept in separate rows.

## Open the terminal

Double-click **`GPU Terminal.command`** (first time on a Mac: right-click > Open). A Terminal window starts the app and your browser opens `http://127.0.0.1:8777`. Keep that Terminal window open: it is also the background fetcher. To get a standalone app window, in Safari use **File > Add to Dock** on that page.

- Left: **LIVE MARKET** (median, low and depth of marketplace offers). Right: **LISTED CLOUD** (published prices).
- Group by **chip** (vendor, then flagship/current generation first; cheapest first within a chip) or by **company** (with stock ticker). Keys: `1` chip, `2` company, `/` search.
- Filters: vendor (NVIDIA, AMD, Google TPU, AWS, Intel), instance size, tier.
- Every snapshot is kept, so each row has a 7-day sparkline and change; click a row to chart its full history (1D to ALL) against the other companies for that chip.
- The footer lists AI chips with no public hourly price (Groq, Cerebras, Rubin ...).

Chips tracked: GB300, B300, GB200, B200, H200, GH200, H100 (SXM/NVL/PCIe), RTX PRO 6000, A100, L40S, L40, L4, RTX 6000 Ada/5090/4090, AMD MI355X/MI325X/MI300X, Google TPU v7 Ironwood/v6e Trillium/v5p/v5e, AWS Trainium/Trainium2/Inferentia2, Intel Gaudi.

## How it stays safe to run

The UI never calls a provider. One background fetcher pulls each source on a schedule into a local SQLite cache:

| Kind | Sources | Interval |
| --- | --- | --- |
| Live APIs | Vast.ai | 10 min |
| Live APIs | Shadeform, SF Compute | 15 min |
| Listed APIs / price files | Azure, AWS, Oracle, Google Cloud | daily (AWS downloads only when its version changes) |
| Listed pricing pages | CoreWeave, Nebius, Lambda, Runpod, Google TPU | daily at a random time, conditional request |

Errors back off 1, 2, 4, 8 ... minutes (max 1 hour), honoring `Retry-After`. After 3 failures a source is marked stale and waits for its next normal slot. A page that parses to nothing keeps yesterday's prices. Total traffic is under ~1,000 requests a day.

## Setup (Mac or Windows)

1. Mac: run `xcode-select --install` in Terminal (gives git + Python 3.9). Windows: install Python 3.9+ from python.org.
2. Download this repo (green **Code** button > Download ZIP, or `git clone`).
3. Copy `.env.example` to `.env` and paste in your keys. Sources without a key are skipped.
4. In a terminal, from the repo folder:

```
python -m gpuprices app      # the terminal UI + background fetcher (same as the .command file)
python -m gpuprices check    # fetch everything once and report what worked
python -m gpuprices show     # print LIVE and LISTED tables
python -m gpuprices run      # fetcher only, no UI (refuses to start if the app is already fetching)
python -m gpuprices status   # health of each source
```

No packages to install: standard library only. The cache lives at `~/.gpu-price-terminal/prices.db`.

## Status

| Source | Verified |
| --- | --- |
| AWS, Vast.ai, Shadeform, Azure, Oracle | Yes, tested 2026-12-09 |
| AWS Trainium/Inferentia/Gaudi/B300, Google TPU page | Parsed from live data 2026-12-09 |
| CoreWeave, Nebius, Lambda, Runpod | Page parsers checked against live pages 2026-12-09 |
| SF Compute, GCP | Built from official API docs; need a key, confirm on first `check` |
| TensorDock | Removed: API shut down (now Lightning AI) |

Tests: `python -m unittest discover tests`

Everything here is free: no paid data, no provider credit, no hosting.
