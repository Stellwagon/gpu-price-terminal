# GPU Price Terminal

Personal terminal for GPU rental prices, in two sections shown side by side:

- **LIVE**: marketplace prices that move all day (Shadeform, Vast.ai, SF Compute).
- **LISTED**: published cloud prices (CoreWeave, Nebius, Lambda, Oracle, Runpod, Azure, AWS, Google Cloud).

Every price is normalized to **USD per single GPU-hour** (per chip-hour for TPUs, Trainium, Inferentia, Gaudi), with tiers (on-demand, spot, community, traded) and instance sizes (1x, 8x, NVL72 ...) kept in separate rows.

## Open the terminal (Mac app)

1. Double-click **`Build Mac App.command`** once (first time: right-click > Open). It builds **GPU Terminal.app** in this folder with the free Xcode command line tools and opens it. Drag the app to your Dock.
2. From then on just open **GPU Terminal**. It starts the one background fetcher itself and stops it when you quit. Re-run the build only when the app's code changes.

(`GPU Terminal.command` still works as a fallback that opens the same screen in your browser.)

### Using it

- The window is a workspace of panels, Bloomberg-Launchpad style. Drag a panel by its title bar, resize from its edges, and edges snap to each other. **+ PANEL** adds one, **TILE** arranges all, **RESET** restores the default. Your layout is saved.
- **⧉** pops a panel out into its own window, which you can move to another monitor. Popped-out windows reopen where you left them. **⌘N** opens another full workspace window. **⌘+ / ⌘-** change text size.
- Clicking any row selects it everywhere. Every HISTORY panel (in any window) charts it: an index shows its median with the low-high band, a quote shows its line against the other companies for that chip.
- Panels:
  - **LIVE / LISTED · CHIP INDEX**: one row per chip, grouped by family (Blackwell, Hopper, AMD Instinct, Google TPU, AWS, Intel). The index is the median of each company's on-demand price, one vote per company, like the SemiAnalysis and Silicon Data GPU indices. Shows %1D, %1W, %1M, YTD (vs daily closes), low, high, companies quoting and live availability.
  - **LIVE / LISTED · QUOTES**: every quote, grouped by chip (or by company with tickers), cheapest first. GPU/NODE shows how many GPUs come in one rentable unit (1, 8, NVL72·4, /GPU = sold per GPU). TERM shows OD, SPOT, COMM, 1Y and 3Y reserved.
  - **SPREADS & TERMS**: market vs list price (list premium), spot discount, 1Y and 3Y reserved discounts.
  - **HISTORY**: chart of the selected row (1D to ALL).
  - **SOURCES & LEGEND**: feed health, definitions, and AI chips with no public hourly price.
- Each panel has its own vendor filter. GPU/NODE, TERM and FIND at the top apply to all panels. Narrow panels hide their less important columns.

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
| AWS Trainium/Inferentia/Gaudi/B300 + 1Y/3Y reserved, Google TPU page + commitments | Parsed from live data 2026-12-09 |
| Azure 1Y/3Y reservations | Built from API docs; confirm on first run |
| CoreWeave, Nebius, Lambda, Runpod | Page parsers checked against live pages 2026-12-09 |
| SF Compute, GCP | Built from official API docs; need a key, confirm on first `check` |
| TensorDock | Removed: API shut down (now Lightning AI) |

Tests: `python -m unittest discover tests`

Everything here is free: no paid data, no provider credit, no hosting.
