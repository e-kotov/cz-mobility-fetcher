# cz-mobility-fetcher

A reproducible fetcher for Czech municipal mobility data from
[kamdojizdime.cz](https://www.kamdojizdime.cz/portal-geolokacnich-dat) — mobile-network
signalling data modelled into resident population, origin–destination flows and hourly
presence for all 6,258 Czech municipalities across four seasonal measurement periods.

**This repository contains no data.** It contains the tool that retrieves it, the
documentation needed to interpret it correctly, and the reference tables that make the
output self-describing.

---

## Data terms — read before running

The data provider is **Česká republika – Ministerstvo vnitra** (Czech Republic – Ministry of
the Interior). The MIT licence in `LICENSE` covers **the code only**. The data is governed by
the provider's terms, reproduced in full in [`TERMS.md`](TERMS.md). In short:

| | |
|---|---|
| **Non-commercial** | The data must not be used for commercial purposes. |
| **Attribution** | Credit the Ministry of the Interior as the source, without implying endorsement. |
| **No modification** | Values must not be altered. This tool never rounds, imputes or rescales anything. |
| **Redistribution** | Any handling of the data requires the Ministry's consent. Publish your analysis, not the dataset. |
| **Volume limit** | **A full harvest is 25,032 requests.** The terms say larger volumes require a free licence agreement. **Contact `osr@mvcr.cz` before running a full harvest.** |

The script refuses to run until you pass `--i-have-read-the-terms`, which asserts that you
visited the portal and read the terms yourself. Please also pass `--contact-email` so your
requests are identifiable.

---

## Install and run

The script uses [PEP 723](https://peps.python.org/pep-0723/) inline dependencies, so
[uv](https://docs.astral.sh/uv/) handles the environment for you. This matters here because
`geopandas` and `pyarrow` pull compiled GEOS/PROJ/Arrow wheels, which is the usual source of
"works on my machine" failures.

```bash
# install uv (once)
curl -LsSf https://astral.sh/uv/install.sh | sh     # or: brew install uv

# see what a full run would do, without downloading anything
uv run download_cz_mobility.py --i-have-read-the-terms --dry-run

# start small
uv run download_cz_mobility.py --i-have-read-the-terms \
    --contact-email you@example.org \
    --municipalities 537501,554782 --periods 4

# restricted HPC environment — single proxy
uv run download_cz_mobility.py --i-have-read-the-terms \
    --contact-email you@example.org \
    --proxy http://corporate-proxy.example.org:3128 \
    --municipalities 537501,554782 --periods 4

# full harvest — only after arranging the licence agreement (osr@mvcr.cz)
uv run download_cz_mobility.py --i-have-read-the-terms --contact-email you@example.org
```

A full run makes 25,032 portal requests plus 12 ArcGIS layer downloads and takes several
hours. It is fully resumable: ZIPs are cached and re-runs skip what is already on disk.

For byte-exact dependency reproducibility, lock the script's inline dependencies:

```bash
uv lock --script download_cz_mobility.py
```

---

## Schema

```mermaid
erDiagram
    MUNICIPALITIES ||--o{ RESIDENTS : "has"
    MUNICIPALITIES ||--o{ HOURLY_PRESENCE : "has"
    MUNICIPALITIES ||--o{ FLOWS : "origin"
    MUNICIPALITIES ||--o{ FLOWS : "destination"
    MUNICIPALITIES ||--|| MUNICIPALITY_POINTS : "represented by"

    MUNICIPALITIES {
        string municipality_code PK
        string municipality_name
        geometry geometry "polygon, EPSG:4326"
    }
    MUNICIPALITY_POINTS {
        string municipality_code PK
        geometry rep_point "flow-line endpoint, NOT the centroid"
    }
    RESIDENTS {
        string municipality_code FK
        int    period_id "1-4"
        float  residents_total "C = sum(D..H)"
        float  residents_no_commute "D"
        float  residents_commute_services_occasional "E"
        float  residents_commute_services_intensive "F"
        float  residents_commute_work_school "G"
        float  residents_no_sim "H"
        float  inbound_second_home_users "I - NON-residents"
        float  inbound_overnight_visitors "J - NON-residents"
        float  inbound_visitors "K - NON-residents"
    }
    FLOWS {
        string origin_code FK
        string destination_code FK
        int    period_id
        int    trip_type "1=T1 2=T2 3=T3 4=D2 5=PN 6=N"
        float  persons "null if suppressed"
        float  persons_workhours "Mon-Fri 06-18, a SUBSET of persons"
        bool   suppressed
    }
    HOURLY_PRESENCE {
        string municipality_code FK
        int    period_id
        int    day_of_week_num "1=Mon"
        int    hour_of_day "0-23"
        float  present_total "E = sum(F..L)"
        float  present_residents "F"
        float  present_commuters_work_school "G"
        float  present_commuters_services_intensive "H"
        float  present_commuters_services_occasional "I"
        float  present_overnight_visitors "J"
        float  present_visitors "K"
        float  present_unclassified "L - no label, NOT transit"
        float  present_second_home_subset "M - subset, EXCLUDED from total"
    }
```

Full field-by-field documentation and the official Czech label glossary:
[`docs/CODEBOOK.md`](docs/CODEBOOK.md).
Machine-readable lookups: [`reference/`](reference/) —
`column_crosswalk.csv` (Czech ↔ English ↔ methodology column letter),
`trip_types.csv`, `periods.csv`.

### Output layout

```
data/
├── reference/
│   ├── municipalities.parquet          GeoParquet, 6,258 polygons
│   └── municipality_points.parquet     GeoParquet, representative points
├── raw/
│   ├── zip/                            cached portal exports (resumable)
│   └── manifest.csv                    per-request status + sha256
├── processed/
│   ├── residents/residents-period-N.parquet
│   ├── hourly_presence/hourly_presence-period-N.parquet
│   ├── flows/flows-period-N.parquet
│   └── arcgis_flows/{season}_{type}.parquet
└── qa_report.md
```

One file per period, deliberately **not** hive-partitioned: `period_id` stays a real column
inside every file, so a single file opened on its own is still self-describing.

---

## Interpretation caveats

These are the things most likely to produce a wrong number. Details and evidence in
[`docs/CODEBOOK.md`](docs/CODEBOOK.md).

**1. `present_second_home_subset` is not an eighth category.** It re-counts people
already inside T2/T3 and is excluded from `present_total`. Adding it inflates the total by
~1.6% (median). The QA report asserts this on every run.

**2. Suppression is encoded differently in each table.** Values below 7 are withheld, but:

| Table | Suppressed value appears as | Distinguishable from a true zero? |
|---|---|---|
| `flows` | blank → `null`, plus a `suppressed` flag | yes |
| `residents` | blank → `null` | yes |
| `hourly_presence` | **`0`** | **no** |

So a `0` in `hourly_presence` means "zero or suppressed". This is also why the components
sum to slightly less than `present_total` in small municipalities (median 0.0006%, up to
~5%): the missing mass sits in suppressed categories.

**3. `residents` mixes two directions in one row.** Columns C–H describe *this
municipality's residents*. Columns I–K (`inbound_*`) describe *residents of other
municipalities* present here. The `inbound_` prefix exists to make that impossible to miss.

**4. `present_unclassified` is not transit.** The Czech source column is `tranzitujici`, but
the methodology defines it as a stay of ≥30 minutes with *no label at all* — an unclassified
presence, not through-traffic.

**5. Flow sums exceed person counts for most trip types.** The primary relationship follows
the official hierarchy D, otherwise T1 → T2 → T3 → PN → N. D2 is assigned on a parallel
track and may overlap the primary relationship. T1 and D2 are single-destination labels;
T2, T3, PN and N can be assigned towards several municipalities, so summing those flows can
double-count people by design.

**6. `persons_workhours` is a subset, never an addend.** It is the same population restricted
to Mon–Fri 06:00–18:00.

**7. The four measurement windows are not comparable like-for-like.** Only summer 2022 is a
contiguous four-week window. Spring 2022 is four scattered weeks spread over nearly three
months (operator outages), and winter 2022/23 is three blocks straddling the Christmas
holidays. See `reference/periods.csv`.

**8. ArcGIS flow layers cover only trip types 1–3.** The `*_Denni`, `*_Intenzivni` and
`*_Obcasna` services correspond to T1, T2 and T3. Types 4 (D2), 5 (PN) and 6 (N) exist only
in the portal ZIP exports, which is why `flows` is built from those and not from ArcGIS.

**9. Representative points are not centroids.** The flow-line endpoints in the official maps
sit up to ~1 km from the polygon centroid. `municipality_points.parquet` preserves the
official points; use `municipalities.parquet` if you want true centroids.

**10. This is modelled data, not a census.** Validation against ČSÚ 2021 shows systematic
overestimation in Prague (+14%) and Brno (+16%), and underestimation in border regions
(roaming onto foreign networks) and mountainous areas. See `docs/METHODOLOGY.md`.

---

## CLI reference

| Flag | Default | Purpose |
|---|---|---|
| `--i-have-read-the-terms` | — | **Required.** Asserts you read the provider's terms. |
| `--contact-email EMAIL` | — | Sent in the User-Agent. Strongly encouraged. |
| `--stages 1,2,3,4,5` | all | 1 boundaries, 2 ArcGIS, 3 harvest, 4 build, 5 QA. |
| `--periods 1,2,3,4` | all | Measurement periods to process. |
| `--municipalities CODES` | all | Explicit comma-separated codes. |
| `--limit-municipalities N` | — | First N codes only. |
| `--dry-run` | off | Print the work plan, download nothing. |
| `--column-names english\|czech` | `english` | Output naming. Czech gives verbatim source headers. |
| `--data-dir PATH` | `data` | Root output directory. |
| `--raw-dir PATH` | `<data-dir>/raw/zip` | ZIP cache location. |
| `--refresh` | off | Re-download cached ZIPs. |
| `--clean-raw` | off | Delete the ZIP cache after a **successful** build. |
| `--verify-mirror off\|sample\|full` | `sample` | Cross-check flows against the mirrored inbound files. `sample` uses 100 municipalities spread across the code range. |
| `--proxy URL_OR_FILE` | — | Proxy configuration. Pass a proxy URL directly for single-proxy setups (common in restricted HPC environments), or a Python hook file for custom rotation logic. |
| `--request-delay SECONDS` | `0.2` | Politeness delay between requests. |
| `--fail-fast` | off | Abort on the first failed download. |

Caching is always on — a multi-hour harvest has to be resumable, and rebuilding from cache
takes seconds. `--clean-raw` controls cleanup afterwards, not whether to cache.

`--column-names czech` keeps values byte-identical and only changes headers; derived columns
(`period_id`, `trip_type_label`, `suppressed`) keep English names because they have no source
equivalent. Note that Czech mode loses the `inbound_` prefix and `_subset` suffix that guard
against caveats 1 and 3 above, and QA is skipped because the checks are written against the
English names.

## Quality assurance

Every run writes `data/qa_report.md` and exits non-zero if a hard check fails.

**Hard checks** — `present_total` excludes the D2 subset (compared against the alternative
where it is included); no self-loops in `flows`; every endpoint code resolves to a known
municipality; `trip_type` is always 1–6; mirror verification finds zero disagreements.

**Soft checks** — reported, never fatal: reconstruction error distributions, suppression
rate, `residents_total` vs its components, `residents_commute_work_school` vs summed T1 outflows,
and full harvest coverage with a table of every failed download.

Mirror verification is worth explaining. Every inter-municipal pair A→B appears twice
upstream: in A's outbound export and in B's inbound export. This tool builds `flows` from the
outbound side only, which is provably complete and duplicate-free, then uses the inbound side
as an independent consistency check across separately generated exports rather than
discarding it.

## Development

```bash
uv run --with-requirements tests/requirements.txt pytest -q     # 131 unit tests, offline
uv run --with ruff ruff check --line-length 110 download_cz_mobility.py tests/
```

The tests import the script by path (see `tests/conftest.py`) and cover the parsing layer,
ZIP validation, both column-naming styles, Parquet round-trips and the QA checks. They run
entirely offline against synthetic fixtures — no portal requests. The fixtures use real
values from Milovice (537501), winter 2022/23, so the expected numbers are checkable against
the portal by hand.

Several tests exist specifically to pin down bugs found during development: suppressed values
must stay null rather than becoming zero, `NaN` and `None` must both count as missing when
comparing Parquet against CSV, an unknown-municipality ZIP must be rejected despite being
well-formed, and `present_total` must break if the D2 subset is ever folded into it.

## Documentation

- [`docs/CODEBOOK.md`](docs/CODEBOOK.md) — label glossary and every column, with methodology references
- [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md) — how the source data is produced
- [`docs/API_FINDINGS.md`](docs/API_FINDINGS.md) — the upstream endpoints and their quirks
- [`TERMS.md`](TERMS.md) — the provider's terms in full

## Citation

**These are two separate citations, and they are not interchangeable.**

**For the data — always.** Every figure, table or statistic you derive comes from the
Ministry, not from this tool. Attribution is required by their terms:

> Ministerstvo vnitra České republiky (2023). *Analýza mobility obyvatel České republiky
> z geolokačních dat mobilních operátorů*. https://www.kamdojizdime.cz/portal-geolokacnich-dat

**For this tool — only when the acquisition method is itself relevant**, for example in a
data or methods section describing how the data was retrieved, validated and reshaped:

> Kotov, E. (2026). *cz-mobility-fetcher* (version 1.0.0).
> https://github.com/e-kotov/cz-mobility-fetcher

Citing this tool never substitutes for citing the Ministry. `CITATION.cff` carries the same
guidance in machine-readable form, with the data source and the methodology document as
`references` entries, so tools that read it pick up all three.

The Ministry of the Interior does not endorse this tool or any analysis produced with it.

## Licence

Code: MIT (see [`LICENSE`](LICENSE)). Data: see [`TERMS.md`](TERMS.md) — not open, and not
redistributable without the Ministry's consent.
