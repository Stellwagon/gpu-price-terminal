# GPU Price Terminal

Personal terminal for GPU rental prices, in two sections shown side by side:

- **LIVE**: marketplace prices that move all day (Shadeform, Vast.ai, SF Compute).
- **LISTED**: published cloud prices (CoreWeave, Nebius, Lambda, Oracle, Runpod, Azure, AWS, Google Cloud).

Every price is normalized to **USD per single GPU-hour**, with tiers (on-demand, spot, community, traded) kept in separate rows.

This repo is phase 2: the data pipeline. The desktop UI comes next and will read the same cache.

## How it stays safe to run

The UI never calls a provider. One background fetcher pulls each source on a schedule into a local SQLite cache:

| Kind | Sources | Interval |
| --- | --- | --- |
| Live APIs | Vast.ai | 10 min |
| Live APIs | Shadeform, SF Compute | 15 min |
| Listed APIs / price files | Azure, AWS, Oracle, Google Cloud | daily (AWS downloads only when its version changes) |
| Listed pricing pages | CoreWeave, Nebius, Lambda, Runpod | daily at a random time, conditional request |

Errors back off 1, 2, 4, 8 ... minutes (max 1 hour), honoring `Retry-After`. After 3 failures a source is marked stale and waits for its next normal slot. A page that parses to nothing keeps yesterday's prices. Total traffic is under ~1,000 requests a day.

## Setup (Mac or Windows)

1. Mac: run `xcode-select --install` in Terminal (gives git + Python 3.9). Windows: install Python 3.9+ from python.org.
2. Download this repo (green **Code** button > Download ZIP, or `git clone`).
3. Copy `.env.example` to `.env` and paste in your keys. Sources without a key are skipped.
4. In a terminal, from the repo folder:

```
python -m gpuprices check    # fetch everything once and report what worked
python -m gpuprices show     # print LIVE and LISTED tables
python -m gpuprices run      # leave running to keep the cache fresh
python -m gpuprices status   # health of each source
```

No packages to install: standard library only. The cache lives at `~/.gpu-price-terminal/prices.db`.

## Status

| Source | Verified |
| --- | --- |
| AWS, Vast.ai, Shadeform, Azure, Oracle | Yes, tested 2026-12-09 |
| CoreWeave, Nebius, Lambda, Runpod | Page parsers checked against live pages 2026-12-09 |
| SF Compute, GCP | Built from official API docs; need a key, confirm on first `check` |
| TensorDock | Removed: API shut down (now Lightning AI) |

Tests: `python -m unittest discover tests`

Everything here is free: no paid data, no provider credit, no hosting.
