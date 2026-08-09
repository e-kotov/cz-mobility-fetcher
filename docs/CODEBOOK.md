# Codebook

Column-by-column documentation of the tables this tool produces. Section references
(§7.1, §7.2, §7.3) point at the provider's methodology document, *Metodický postup řešení*
(INTENS Corporation for the Ministry of the Interior); a summary is in
[`METHODOLOGY.md`](METHODOLOGY.md). Column letters (A, B, C…) are the ones used in that
document, so any field here can be traced back to its definition.

`reference/column_crosswalk.csv` holds the column mapping in machine-readable form;
`reference/trip_types.csv` maps each numeric source value to its official code, semantic
output label, Czech name, English meaning and assignment criteria.

---

## Official mobility labels

The letters are the provider's official methodology codes, not names created by this
project. English output columns use descriptive names; the codes remain here and in
`trip_type` so every value can be traced to the source methodology.

| Official code | Czech origin | English meaning | Assignment criteria | Destinations |
|---|---|---|---|---|
| `D` | `domov` | home / resident municipality | Most night-time hours, with records from ≥10 nights | exactly one |
| `D2` | `druhý domov` | second home | ≥6 qualifying overnights in a weekday-night or weekend-night pattern | at most one |
| `T1` | `typ 1` | work/school commute category | ≥13 visited days **and** ≥50 h total | at most one |
| `T2` | `typ 2` | intensive service-commute category | ≥4 visited days **and** ≥8 h total | multiple allowed |
| `T3` | `typ 3` | occasional service-commute category | ≥2 visited days **and** ≥4 h total | multiple allowed |
| `PN` | `přenocující návštěvník` | overnight visitor | ≥1 qualifying overnight and no higher primary label | multiple allowed |
| `N` | `návštěvník` | visitor | ≥1 continuous stay of 3 h and no higher primary label | multiple allowed |
| `vPD` | `v pracovní době` | during working hours | Same label criteria using Mon–Fri 06:00–18:00 as the classification window | follows base label |

### Assignment tracks and overlap

The labels do **not** form one simple seven-step hierarchy:

1. Every retained SIM receives exactly one home label (`D`). For non-home municipalities,
   the primary relationship is selected in the order `T1 → T2 → T3 → PN → N`.
2. `D2` is assigned on a separate track and can overlap a primary relationship. This is why
   the hourly second-home field is a non-additive subset rather than another total component.
3. `T1vPD`, `T2vPD`, `T3vPD` and `NvPD` are a third, working-hours track. They are exposed
   through `persons_workhours`, not as separate rows.

The destination rule matters when aggregating. A person can hold T2, T3, PN or N towards
several municipalities, so summing those flows can count that person more than once. T1 and
D2 are each limited to one destination.

> **Purpose is inferred, not observed.** The source contains mobile-network signalling and
> classifies relationships from visit frequency and duration. It does not directly observe
> whether a journey was actually for work, school, shopping or another service. “Work/school”
> and “services” are the official methodology's interpretations of the resulting patterns.

---

## `flows` — Table 2, inter-municipal OD matrix (§7.2)

One row per origin, destination, period and trip type. Built from the outbound (`_vyjizdka`)
side of the portal exports only; see "Why only one side" below.

| Column | Czech source | Col | Type | Notes |
|---|---|---|---|---|
| `origin_code` | `kod_zdroj` | A | string | ČSÚ municipality code |
| `origin_name` | `obec_zdroj` | B | string | No okres disambiguation suffix; use the code as the key |
| `destination_code` | `kod_cil` | C | string | |
| `destination_name` | `obec_cil` | D | string | |
| `period_id` | — | — | int8 | 1–4, see `reference/periods.csv` |
| `period_label` | `obdobi` | — | string | e.g. `zima 2022/2023` |
| `trip_type` | `typ_cesty` | E | int8 | 1=T1, 2=T2, 3=T3, 4=D2, 5=PN, 6=N |
| `trip_type_label` | — | — | string | Derived semantic label: `work_school`, `services_intensive`, `services_occasional`, `second_home`, `overnight_visitor`, or `visitor` |
| `persons` | `pocet_osob` | F | float64 | Residents of the origin holding this label towards the destination. **Null when suppressed.** |
| `persons_workhours` | `pocet_osob_pd` | G | float64 | Same population restricted to Mon–Fri 06:00–18:00. **A subset of `persons`, never additive to it.** |
| `suppressed` | — | — | bool | Derived: true where the source cell was blank |

Only inter-municipal relations are published — there are no self-loops, which the QA report
asserts on every run.

### Why only one side

Every pair A→B appears twice upstream: in A's `_vyjizdka.csv` and in B's `_dojizdka.csv`.
Cross-checking 12 connected municipalities over two periods found the two sides to be exact
mirrors — identical key sets (739 = 739 with both endpoints in sample) and 1,475 keys with
byte-identical values including `pocet_osob_pd`. Building from the outbound side alone is
therefore complete and duplicate-free, with no deduplication step and no multi-gigabyte
in-memory join. `--verify-mirror` re-runs that check against the inbound files.

---

## `residents` — Table 1, resident population (§7.1)

One row per municipality and period.

> **Direction trap.** Columns C–H count *residents of this municipality*. Columns I–K count
> *residents of other municipalities* who are present here. The `inbound_` prefix marks the
> second group.

| Column | Czech source | Col | Notes |
|---|---|---|---|
| `municipality_code` | `kod` | A | ČSÚ code |
| `municipality_name` | `obec` | B | |
| `period_id` | — | — | 1–4 |
| `period_label` | `obdobi` | — | |
| `residents_total` | `rezidenti` | C | Persons labelled `D` here. Equals the sum of D–H **before** anonymisation |
| `residents_no_commute` | `nevyjizdejici` | D | No T1/T2/T3 towards any municipality |
| `residents_commute_services_occasional` | `vyjizdejici_obcasne` | E | Residents whose highest commute label anywhere is T3 |
| `residents_commute_services_intensive` | `vyjizdejici_intenzivne` | F | Residents whose highest commute label anywhere is T2 |
| `residents_commute_work_school` | `vyjizdejici_prace` | G | Residents holding T1 towards another municipality. Defined as the sum of non-suppressed `trip_type=1` outflows |
| `residents_no_sim` | `bez_sim` | H | **Modelled**, not measured — from ČSÚ age structure and survey data |
| `inbound_second_home_users` | `druhe_bydleni` | I | **Inbound.** Non-residents for whom this is a second home (D2) |
| `inbound_overnight_visitors` | `nocujici` | J | **Inbound.** Non-resident overnight visitors (PN) |
| `inbound_visitors` | `navstevnici` | K | **Inbound.** Non-resident visitors (N) |

`residents_total` and the sum of D–H diverge by a few percent in the published tables
(observed median ~3%, up to ~13% in small municipalities). The methodology attributes this
to rounding of partial values and to anonymisation. The QA report tracks the distribution
but does not fail on it.

Column L of the source table (`Počet T1 anon.`, the count of anonymised T1 relations) is
**not** present in the portal's CSV export.

---

## `hourly_presence` — Table 3, hourly present population (§7.3)

One row per municipality, period, weekday and hour: 24 × 7 = 168 rows per municipality and
period. Values are averages over the four measured weeks, each observation contributing 0.25.

| Column | Czech source | Col | Notes |
|---|---|---|---|
| `municipality_code` | `kod` | A | |
| `municipality_name` | `obec` | B | |
| `period_id` | — | — | 1–4 |
| `period_label` | `obdobi` | — | |
| `day_of_week` | `casovy_interval_den` | C | Czech day name as published |
| `day_of_week_num` | — | — | Derived: 1 = Monday … 7 = Sunday |
| `hour_label` | `casovy_interval_cas` | D | e.g. `00:00 - 01:00` |
| `hour_of_day` | — | — | Derived: 0–23, interval start |
| `present_total` | `pritomni_celkem` | E | **Sum of F–L. Excludes M.** |
| `present_residents` | `rezidenti` | F | Present persons holding label D here |
| `present_commuters_work_school` | `dojizdejici_prace` | G | Present persons holding label T1 here |
| `present_commuters_services_intensive` | `dojizdejici_intenzivne` | H | Present persons holding label T2 here |
| `present_commuters_services_occasional` | `dojizdejici_obcasne` | I | Present persons holding label T3 here |
| `present_overnight_visitors` | `nocujici` | J | Present persons holding label PN here |
| `present_visitors` | `navstevnici` | K | Present persons holding label N here |
| `present_unclassified` | `tranzitujici` | L | **No label at all** — a stay of ≥30 min with no assigned label. Despite the Czech name this is not transit traffic |
| `present_second_home_subset` | `druhe_bydleni` | M | **Subset.** Label D2. These people are already counted under T2/T3, so this column is supplementary and **excluded from `present_total`** |

### The second-home subset

The methodology is explicit (§7.3, column M): *"Tento příznak je doplňkový a nefiguruje
v součtech, jelikož již jsou SIM karty započítány v rámci příznaků T2 a T3."*

Measured on real data, reconstructing `present_total` from the seven components gives a
median error of **0.0006%**; adding `present_second_home_subset` raises it to
**1.5922%**. That comparison is a hard QA check on every run.

Think of it as a staffing table: *total staff 100, of which part-time 30*. You do not add
the 30.

### Zeros are ambiguous here

Unlike the other two tables, `hourly_presence` never uses blank cells — small categories
appear as `0`. A `0` therefore means "zero **or** suppressed", and cannot be distinguished
from a true zero. This is also why the seven components sum to slightly *less* than
`present_total` in small municipalities (up to ~5%): the missing mass sits in suppressed
categories. Aggregating small municipalities will understate the minor categories.

---

## `municipalities` and `municipality_points`

`municipalities.parquet` — GeoParquet, 6,258 rows, EPSG:4326, from the ArcGIS
`obceJoinedKomplet` service (**layer 4**, not layer 0, which is empty).

| Column | Source | Notes |
|---|---|---|
| `municipality_code` | `KOD_OBCE` | ČSÚ code — the join key for every other table |
| `municipality_name` | `OBEC` | With full okres disambiguation, e.g. `Adamov (okr. Blansko)` |
| `geometry` | geometry | Polygon / MultiPolygon. A small number of upstream polygons are self-intersecting |

The geometry column is called `geometry`, not `boundary`, on purpose: `boundary` would shadow
GeoPandas' `.boundary` property, so `gdf.boundary` would silently return exterior rings of the
active geometry rather than the polygons — and `gdf["boundary"]` would be needed to get the
column. `rep_point` in the points file collides with nothing and keeps joins unambiguous.

`municipality_points.parquet` — the representative points used as flow-line endpoints in the
official maps, recovered from the first and last vertex of each ArcGIS flow line and matched
to a municipality by point-in-polygon.

Coverage is 6,243 of 6,258 municipalities. Every harvested endpoint resolved to exactly one
polygon (zero unmatched), and two codes were reached under more than one flow-layer name, so
the first is kept. The 15 municipalities with no point are ones no flow line touches, because
all of their relations fall below the suppression threshold — mostly very small places and
the Libavá military area.

These are **not** polygon centroids: for Milovice the flow endpoint sits ~1.2 km from the
centroid. They are likely the built-up-area representative points described in the
methodology. Use `municipality_points` to reproduce the official cartography, and the
polygons in `municipalities` if you want true centroids.

### A note on names

Three different naming conventions are in play, which is why every join in this tool goes
through the **code**, never the name:

| Source | Style |
|---|---|
| ArcGIS flow layers | `Adamov (okr. BK)` — abbreviated okres |
| `obceJoinedKomplet` | `Adamov (okr. Kutná Hora)` — full okres name |
| Portal CSV exports | `Adamov` — no disambiguation at all, but carries the code |

Joining flow-layer names directly to the boundary layer fails for 1,460 of 6,191 distinct
names (24%). The point-in-polygon approach avoids the problem entirely.

---

## `arcgis_flows`

The 12 published ArcGIS flow layers, stored verbatim as GeoParquet with straight-line
geometry. Kept for cartographic reproduction only.

They cover **trip types 1–3 only**: `*_Denni` = T1, `*_Intenzivni` = T2, `*_Obcasna` = T3
(verified by value matching). Types 4 (D2), 5 (PN) and 6 (N) are not published there. The
layers also carry names rather than codes, and `Po_Pa` is a *string* field containing `"xx"`
for suppressed cells — unlike the CSV exports, where suppression is a blank. Use the `flows`
table for analysis.

---

## Suppression summary

Values below 7 are withheld, and values are perturbed by at most a few percent
(anonymisation, see METHODOLOGY.md). The encoding differs by table:

| Table | Suppressed appears as | Recoverable? |
|---|---|---|
| `flows` | blank → `null`, plus `suppressed = true` | yes, flagged |
| `residents` | blank → `null` | yes |
| `hourly_presence` | `0` | **no** |
| `arcgis_flows` | `"xx"` in the `Po_Pa` string field; row omitted entirely for suppressed flows | partly |

In a typical run roughly two thirds of `flows` rows are suppressed. Those rows are kept
rather than dropped: knowing that a relation exists but falls below the threshold is
information that the ArcGIS layers discard.
