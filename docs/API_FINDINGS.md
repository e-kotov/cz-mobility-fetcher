# Upstream API findings

What the two upstream sources actually expose, and the traps in each. Everything here was
verified against the live services; where a claim rests on a sample rather than an
exhaustive check, that is stated.

---

## 1. Portal ZIP export (the primary source)

**Endpoint**

```
GET https://www.kamdojizdime.cz/portal-geolokacnich-dat?city={code}&period={1..4}&do=exportGeodata
```

Returns `application/zip` containing four semicolon-separated CSVs:

| File | Content | Methodology |
|---|---|---|
| `{code}_bydlici.csv` | Resident population by mobility category | Table 1, §7.1 |
| `{code}_denni_chod.csv` | Hourly presence, 24 h × 7 d = 168 rows | Table 3, §7.3 |
| `{code}_vyjizdka.csv` | Outbound OD flows | Table 2, §7.2 |
| `{code}_dojizdka.csv` | Inbound OD flows (exact mirror of other municipalities' outbound) | Table 2, §7.2 |

`period` maps to seasons as: 1 = podzim 2021, 2 = jaro 2022, 3 = léto 2022,
4 = zima 2022/2023. Confirmed by reading the `obdobi` column of the returned CSVs.

### Traps

**`do=loadData` is not required.** Earlier scripts issued a `?do=loadData&city=…&period=…`
call before the export to set server-side session state. Tested on a fresh session with no
cookies: the export alone returns the correct period's data. Dropping it halves a full
harvest from ~50,000 requests to ~25,032.

**An unknown municipality returns HTTP 200 and a valid ZIP.** `city=999999` yields a
785-byte archive containing `_bydlici.csv`, `_dojizdka.csv`, `_vyjizdka.csv`,
`_denni_chod.csv` — note the missing code prefix — with no data rows. A `Content-Type`
check alone therefore reports success for garbage. Validate by testing for
`{code}_bydlici.csv` in the archive's namelist.

**An out-of-range period also returns HTTP 200 and a valid ZIP**, with a well-formed row
whose every numeric field is empty. The portal never signals an error, so no response-level
check is trustworthy; only content validation is.

**`_bydlici.csv` carries a UTF-8 BOM.** The other three do not. Read all four with
`utf-8-sig` or the first column name becomes `﻿obec`.

**Suppression encoding is inconsistent between the files.** `_vyjizdka` / `_dojizdka` and
`_bydlici` leave suppressed cells blank; `_denni_chod` writes `0`, which is
indistinguishable from a true zero. See the data dictionary.

### Outbound and inbound are exact mirrors

Every inter-municipal pair A→B appears in A's `_vyjizdka.csv` and again in B's
`_dojizdka.csv`. Checked across 12 connected municipalities over two periods
(314,950 rows read):

- restricting to pairs with both endpoints in the sample, the two key sets were identical
  (739 = 739, zero on either side only)
- 1,475 keys cross-checked from both directions: **100% identical**, including
  `pocet_osob_pd`
- zero self-loops

So reading `_vyjizdka.csv` from every municipality yields the complete, duplicate-free OD
matrix. `_dojizdka.csv` is redundancy — this tool uses it as an independent consistency
check instead of discarding it.

---

## 2. ArcGIS FeatureServer (supplementary)

**Base:** `https://services5.arcgis.com/MfU6KC7XBpWCgAhW/arcgis/rest/services/`

`maxRecordCount` is 2000 and `supportsPagination` is true, so all queries need
`resultOffset` paging. Always pass `orderByFields` — offset paging without an explicit
order is not contractually stable.

### `obceJoinedKomplet` — municipality boundaries

**The polygons are on layer 4, not layer 0.** Layer 0 returns no fields and no features;
querying it is the kind of silent empty result that looks like a network problem. Layer 4
has 6,258 features with `KOD_OBCE`, `OBEC` and polygon geometry.

This is the authoritative municipality universe and the correct seed list for a harvest.

### The 12 flow layers

`{PODZIM,JARO,LETO,ZIMA}_{Denni,Intenzivni,Obcasna}`, ~38k–113k features each.

**They contain names, not codes.** `ZDROJOVA` and `CILOVA` are `esriFieldTypeString`
holding municipality names such as `Želechovice nad Dřevnicí`. A count query for any value
beginning with a digit returns **0**. Any pipeline that tries to extract municipality codes
from these fields gets an empty set.

**They cover only three of the six trip types.** Matching values against the CSV exports for
one municipality and season:

| Layer | CSV `typ_cesty` | Values matching |
|---|---|---|
| `*_Denni` | 1 (T1) | 32 / 32 |
| `*_Intenzivni` | 2 (T2) | 56 / 58 |
| `*_Obcasna` | 3 (T3) | 84 / 88 |

Types 4 (D2), 5 (PN) and 6 (N) have no ArcGIS equivalent. The methodology confirms the
numbering directly: *"Typ cesty 1 = T1; 2 = T2; 3 = T3; 4 = D2; 5 = PN; 6 = N"* (§7.2).

**`Po_Pa` is a string, not a number.** It contains `"xx"` for suppressed cells. The
equivalent CSV field `pocet_osob_pd` is numeric with blanks.

**Suppressed flows are omitted entirely**, unlike the CSV exports which list them with blank
values. The ArcGIS layers therefore lose the information that a below-threshold relation
exists at all.

### Geometry

Flow lines are densified straight geodesics — evenly spaced vertices along a single path,
10–18 of them depending on distance. They are not routed, and carry no information beyond
their two endpoints.

The endpoints are **not** polygon centroids. For Milovice the flow origin is
`14.88871, 50.22602` while the polygon centroid is `14.87901, 50.23405` — about 1.2 km
apart. They are probably the built-up-area representative points from the methodology.

Endpoints do fall inside the correct polygon, so a point-in-polygon join recovers the code:

```
14.8887102162567,50.2260246274226 -> {'KOD_OBCE': '537501', 'OBEC': 'Milovice (okr. Nymburk)'}
14.8235135395647,50.2909183736206 -> {'KOD_OBCE': '535451', 'OBEC': 'Benátky nad Jizerou'}
```

### Do not join on names

Three incompatible conventions:

| Source | Style |
|---|---|
| ArcGIS flow layers | `Adamov (okr. BK)` — abbreviated okres |
| `obceJoinedKomplet` | `Adamov (okr. Kutná Hora)` — full okres name |
| Portal CSV exports | `Adamov` — no disambiguation, but carries the code |

Joining flow-layer names to the boundary layer directly fails for **1,460 of 6,191** distinct
names (24%). Point-in-polygon avoids the problem without an okres-abbreviation crosswalk.

---

## Superseded claims

An earlier version of this document stated that Tables 1 and 3 were unavailable and could
only be viewed one municipality at a time. That was wrong: the `do=exportGeodata` endpoint
returns both, per municipality, and iterating the municipality list retrieves them in full.

It also treated the ArcGIS flow layers as the complete Table 2. They are half of it — three
of six trip types, without codes, without suppressed relations, and without the work-hours
figure as a usable number.
