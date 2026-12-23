# NZ BESS dispatch & revenue dashboard

This dashboard shows how New Zealand's grid-scale batteries are dispatched and what they earn. It is built automatically every night from the Electricity Authority's public EMI datasets, with no API key needed.

- **Revenue** per battery and in total: energy arbitrage, FIR and SIR reserves, and estimated constrained-on compensation, viewable by day, week, month or year
- **Volumes and prices**: MWh charged and discharged, average buy and sell prices, spread, cycles and round-trip efficiency
- **When they make money**: a daily revenue calendar, revenue by hour of day, and the best 10 days for arbitrage and for reserves
- **What was going on**: every half-hour is tagged with Transpower system events (low residual CANs, HVDC outages, trips and frequency excursions) and with North/South Island price separation. The tags show up as bands on the Day view, in the best-days tables, and in a "revenue earned during events" table. They show what coincided, not what caused it.
- **How each battery is run**: a Day view (48 half-hours: price, energy bought and sold, reserves held) and a Week view (daily totals), both with hover breakdowns
- **Phase 2 (parked)**: what the batteries push out of the merit order. The code is in `pipeline/displacement.py`, but it is switched off (`run_displacement: false`) because a reliable answer needs a constraint-aware market re-run (vSPD).

## How it works

```
GitHub Actions (02:30 NZT nightly)
   └─ pipeline/build.py   downloads yesterday's EMI files, re-does the last 4 days (interim → final prices)
        ├─ pipeline/bess.py          discharge / charge / reserves / revenue per battery per half-hour
        ├─ pipeline/constrained.py   estimated constrained-on compensation (offers, bids, 5-min dispatch vs final price)
        ├─ pipeline/events.py        Transpower CAN + Excursion notices (PDFs, cached in data/events/) and NI/SI prices
        └─ pipeline/displacement.py  (phase 2, off) merit-order shift on the offer stack
   └─ commits data/processed/ (half-hourly history) and docs/data/ (dashboard JSON)
GitHub Pages serves docs/ → the dashboard
```

| EMI dataset | Used for |
|---|---|
| DispatchAndPricing/ClearedOffers | Discharge MW (injection unit), FIR/SIR cleared MW (both units) |
| DispatchAndPricing/FinalEnergyPrices | Node price for each half-hour |
| DispatchAndPricing/FinalReservePrices | FIR/SIR price for each island |
| DispatchAndPricing/NodalPricesAndVolumes | Charging (dispatched load on the offtake unit) |
| BidsAndOffers/Offers | Battery energy and reserve offers (last offer per half-hour) for constrained-on |
| BidsAndOffers/Bids | Battery charging bids for constrained-on |
| Generation/GenerationFleet/Existing | Fuel tags and automatic detection of new batteries |
| Transpower Customer Advice Notices and Excursion Notices (transpower.co.nz) | Low residual windows, HVDC outages and reduced capability, trips and frequency excursions |

## Adding a new battery

Edit `config/bess.yaml`, copy a block, fill in the connection point (POC), the injection and offtake unit codes, and the commission date, then commit. The next nightly run back-fills it from `start_date`. Batteries that EMI's plant list tags `BAT` but that aren't in the config are added automatically, show as *auto-detected* on the dashboard, and are listed in the data notes.

## One-time setup (about 15 minutes)

1. **Create a GitHub account** at github.com (the free plan is fine).
2. **Create a repository**: click **+ → New repository**, name it `nz-bess-dashboard`, set it to *Public* (Pages is free for public repos; a private repo needs a paid plan for Pages) and leave everything else unticked.
3. **Put this code in it**: either let Claude push it (connect GitHub in Claude and share the repo name), or use **Add file → Upload files** and drag in the whole folder contents, including the hidden `.github` folder.
4. **Let the job push data**: go to **Settings → Actions → General → Workflow permissions**, choose *Read and write permissions* and save.
5. **Check the data layout**: go to **Actions → Probe EMI schemas → Run workflow**. When it finishes, open the run. The summary shows the real column names and battery codes. Fix any `# verify` codes in `config/bess.yaml` (or ask Claude to, with the report).
6. **Back-fill**: go to **Actions → Nightly BESS update → Run workflow**. One run back-fills the whole history from 1 January 2026 (about 15 seconds per day).
7. **Publish the dashboard**: go to **Settings → Pages → Build and deployment**, choose *Deploy from a branch*, select `main` and `/docs`, and save. The dashboard appears at `https://<your-username>.github.io/nz-bess-dashboard/`.

## Running locally

```bash
pip install -r requirements.txt
python -m pipeline.build                     # incremental
python -m pipeline.build --from 2026-03-01 --to 2026-03-31
cd docs && python -m http.server             # open http://localhost:8000

# offline test with synthetic EMI-shaped files
python tests/make_synthetic.py tests/fixtures 2026-01-01 2026-03-31
EMI_LOCAL_DIR=tests/fixtures BESS_CONFIG=tests/bess_test.yaml python -m pipeline.build --from 2026-01-01 --to 2026-03-31
```

## Renewables page (`docs/renewables.html`)

A second page, switched from the header (Batteries | Renewables), covering every dispatched wind, solar,
geothermal and hydro station, built in the same nightly run from the same EMI files plus offer forecasts.

- **Tabs:** Overview (generation by type, wind vs solar, technology table, data quality) · Wind · Solar ·
  Geothermal (same layout: tiles with installed MW, daily volume + capacity factor, GWAP vs TWAP, capture rate by
  month with geothermal as the flat benchmark, correlation matrix, average day by month, cannibalisation scatter,
  lulls/weak days/outages, farm table, day view) · Hydro & interplay (supply stack by half-hour, hydro and
  thermal response slopes, rolling 30-day correlation, daily scatter, which schemes flex).
- **View toggle:** per farm | by island | national | by technology. Aggregates sum half-hourly MWh and revenue;
  they never average farms.
- **New farms:** found automatically from `DispatchedGenerationPlant.csv` and their first cleared output.
  `config/renewables.yaml` holds thresholds and optional per-unit overrides.
- **Pipeline:** `pipeline/renewables.py` stores one small file per trading day in `data/processed/ren/` and
  writes `docs/data/ren/` (meta, daily, lows, rolling, `month/` profiles and correlation statistics, `day/` files).
- **Thermal split:** industrial cogeneration (list in `config/renewables.yaml`) is its own group; "flexible thermal" is the
  price-setting plant. Response figures are faded when flexible thermal ran in <25% of half-hours or curtailment >10%.
- **Battery displacement (est.):** `pipeline/stack_cf.py` - per half-hour, battery discharge is filled from undispatched
  offers priced at/above the node price, charging traced to dispatched offers at/below it; NI-only and national
  scopes give a range. Ignores constraints, unit commitment and reserves.
- **HVDC:** `pipeline/hvdc.py` - signed transfer per half-hour (north +) = NI load − NI generation from dispatch nodal
  volumes; island stacks show import/export layers; monthly check against metered `HVDC_Flows`. The battery estimate
  limits SI offers to the HVDC headroom and treats the link as full when island prices separate ($50 and 1.5×).
- **Curtailment** is estimated from the offered "forecast of generation potential" minus cleared MW.
- **Cross-check:** monthly Generation_MD metered data, compared with dispatched MWh at the same connection points.
- **Not yet included:** daily lake storage (EMI's HMD stops at 2025; NZX Hydro is paid) and weather normalisation.

## Caveats

- **Gross spot value, not profit.** Hedges, frequency keeping, constrained-off payments, transmission and reserve cost allocation, and losses are excluded.
- **Constrained-on is an estimate.** It is rebuilt from public offers, bids and 5-minute dispatch, using Code clauses 13.202–13.204 and the last offer or bid in each half-hour. The clearing manager caps quantities with metered volumes, and excludes frequency-keeping and ramp-down cases, which aren't modelled here. EMI's official constrained-on dataset stopped in February 2022, so there is nothing to validate against. Switch it off with `run_constrained_on: false`.
- **Charging.** Each battery has an injection unit and an offtake unit in EMI (e.g. Ruakākā RUK0/RUK99), and charging is the dispatched load on the offtake unit. The EA's decision moves batteries to a single bid/offer form from 31 March 2028; when that happens the unit mapping will need updating.
- **Displacement is parked.** A merit-order shift ignores transmission constraints, the HVDC link, energy/reserve co-optimisation and unit commitment, so it isn't shown. To rebuild the dashboard files from saved data without downloading anything, run `python -m pipeline.build --publish-only`, or start the nightly workflow with *publish_only* ticked.

## System event tags

`pipeline/events.py` reads Transpower's CAN and Excursion Notice list pages each night, downloads notices it hasn't seen (PDFs) and extracts the affected times. Parsed notices are cached in `data/events/notices.csv`. Bumping `PARSER_VERSION` makes the job re-read them all. Revised notices replace the original, and cancelled notices are dropped. If the Transpower page layout changes, the run keeps the stored notices and adds a warning to the data notes. `tools/print_notices.py` (via the *Probe Transpower notices* workflow) prints notice text for debugging. Island separation thresholds are in `config/bess.yaml` under `price_separation`.

## Next iteration ideas

- More context: weather (wind and solar lulls, cold snaps) and HVDC transfer volumes
- Battery position in the offer stack: the price of the battery's highest cleared tranche against the marginal price
- A vSPD re-run of tight periods without the batteries, for a constraint-aware counterfactual
