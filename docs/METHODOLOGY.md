# Methodology Summary — Czech Republic Mobility Data

Source: *Metodický postup řešení* (Methodological Procedure) by INTENS Corporation for the Ministry of Interior of the Czech Republic. Data from kamdojizdime.cz.

## Overview

The project produces a model of daily mobility for the Czech population using cellular network signaling data from all three major operators (T-Mobile, O2, Vodafone). The data is **not GPS** — each SIM card is located only to the cell tower it is connected to, and cell coverage maps are used to assign SIM cards to municipalities (6,254 municipalities, Prague counted as one).

Each measurement covers **28 days** across four seasons. All four datasets use the **same methodology**; the only differences are minor adjustments in the relocation mechanism and the exact reduced SIM base.

---

## Data Processing Pipeline

1. **Data cleaning** — Remove technical SIMs (M2M, tablets), inactive SIMs (no activity in ≥14 of 28 days), and SIMs without an assigned home municipality.
2. **Clustering** — Group consecutive cell pings into stay-points, eliminating cell jitter ("ping-pong" effect).
3. **Cell mapping** — Assign each stay-point to a municipality using coverage maps weighted by built-up area and Czech Statistical Office (ČSÚ) population data.
4. **Relocation mechanism** — Automatically reallocate residents between neighboring municipalities where the cell-mapping assignment deviates from ČSÚ counts. A manual expert correction step follows.
5. **Label assignment** — Each SIM card receives mobility labels (see below) for each municipality it visits.
6. **Representativeness correction** — Apply three correction coefficients (see below).
7. **Population projection** — Scale results to match the total Czech population (~10.5 million) from ČSÚ.
8. **Anonymization** — Values below 7 are suppressed ("xx"); values are further perturbed by at most a few percentage points.

---

## Mobility Labels (Analytical Categories)

Each retained SIM has exactly one home (`D`). For non-home municipalities, the primary
relationship is assigned hierarchically (`T1 → T2 → T3 → PN → N`). Second home (`D2`) is
assigned on a separate track and can overlap the primary relationship.

| Label | Name | Criteria |
|-------|------|----------|
| **D** | Resident (home) | Most nighttime hours in a municipality, ≥10 nights |
| **T1** | Commute to work/school | ≥13 visits, ≥50 hours total (most intensive) |
| **T2** | Intensive service commute | ≥4 visits, ≥8 hours total |
| **T3** | Occasional service commute | ≥2 visits, ≥4 hours total |
| **D2** | Second home | ≥6 overnights in a regular pattern (weekend or weekday) |
| **PN** | Overnight visitor | ≥1 overnight, no other label |
| **N** | Visitor | ≥1 visit lasting ≥3 hours, no other label |

Labels T1vPD, T2vPD, T3vPD, NvPD form a third track using the same criteria restricted to
working hours (6:00–18:00, weekdays only).

Work/school and service purposes are methodology interpretations of visit frequency and
duration; journey purpose is not directly observed in the signalling data.

---

## Representativeness Correction Coefficients

Three structural biases are corrected per municipality:

1. **Multi-SIM correction** — People with 2+ SIM cards are overrepresented. Average ratio: 1.18 SIM cards per person. Coefficients range from 1.14 to 1.21 by municipality.
2. **No-SIM estimation** — ~12% of Czechs have no SIM card (varies by age: 4–7% for ages 15–84, 24% for 85+, 58% for ages 5–9). Estimated using ČSÚ age structure data and a 2021 household survey.
3. **Virtual operator correction** — Virtual operators (not directly participating) are compensated using their share of total signaling volume.

After corrections, the reduced base of ~10.3 million SIM cards represents ~10.1 million individuals, which is then scaled to the full population.

---

## Output Tables

| Table | Description |
|-------|-------------|
| **Table 1** | Resident population by municipality, broken down by mobility category (resident, no-SIM, T1, T2, T3, D2, PN, N) |
| **Table 2** | Origin-destination matrix: inter-municipal commute flows by trip type |
| **Table 3** | Hourly population by municipality: 24 hours × 7 days, broken down by mobility category |

---

## Differences Between the Four Measurement Periods

| Aspect | FD1 (Podzim 2021) | FD2 (Jaro 2022) | FD3 (Léto 2022) | FD4 (Zima 2022/2023) |
|--------|-------------------|-----------------|-----------------|----------------------|
| **Period** | Sep–Oct 2021 | Mar–Jun 2022 | Jul–Aug 2022 | Dec 2022 – Jan 2023 |
| **Document version** | V1.2 | V1.1 | V1.0 | V1.0 |
| **Reduced SIM base** | 10.276M | 10.300M | 10.287M | 10.316M |
| **SIMs removed** | ~10.3M from base | 3.9M removed | 4.0M removed | 4.1M removed |
| **Relocation rate** | 1.0% of population | 1.1% | 1.4% | 1.3% |
| **Population factor** | 1.02 | 1.02 | 1.02 | 1.02 |
| **No-SIM rate** | 12% | 12% | 12% | 12% |
| **Multi-SIM ratio** | 1.18 | 1.18 | 1.18 | 1.18 |

### Key notes on differences

- **Methodology is identical** across all four datasets. The same labels, correction coefficients, and processing pipeline are used.
- **Relocation rate increases** from 1.0% (FD1) to 1.4% (FD3), suggesting the summer period has more cell-mapping ambiguity, likely due to tourism and seasonal population shifts.
- **FD2 (Jaro 2022)** notes the impact of Ukrainian refugees — the extended measurement window (spread over 3 months) helped filter out short-term SIM holders.
- **FD4 (Zima 2022/2023)** is the first document to explicitly summarize the SIM base fluctuation across all four datasets in a single table.
- **FD3 (Léto 2022)** was originally labeled "očekáváno" (expected) in FD1/FD2 documents, indicating it was planned but not yet produced when those were written.

---

## Validation

Results are compared against ČSÚ census data (2021). Within a ±25% deviation band, 99.5% of the Czech population is covered. Systematic overestimation occurs in Prague (+14%) and Brno (+16%), likely capturing students and remote workers. Underestimation occurs in border regions (foreign network access) and mountainous areas (poor coverage).

---

## Data Access

All three output tables are retrievable. See [`API_FINDINGS.md`](API_FINDINGS.md) for the
endpoint details and their quirks.

| Resource | URL | What you get |
|----------|-----|-------------|
| **Methodology PDFs** | `/ke-stazeni` | The 4 methodology PDFs |
| **Data Portal** | `/portal-geolokacnich-dat` | Interactive map, **and** a per-municipality ZIP export (`do=exportGeodata`) containing Tables 1, 2 and 3 as CSV |
| **Map Apps** | `/mapove-aplikace` | Visualisations of inter-municipal commutes and regionalisations |
| **ArcGIS FeatureServer** | `services5.arcgis.com/.../FeatureServer` | 12 flow layers plus `obceJoinedKomplet` municipality boundaries |

**Tables 1 and 3 come from the portal ZIP export**, one municipality at a time; iterating the
municipality list retrieves them in full. **Table 2 also comes from the ZIP export**, not from
ArcGIS: the ArcGIS flow layers publish only trip types 1–3 (T1, T2, T3), carry municipality
names rather than codes, and omit suppressed relations entirely.

The ArcGIS layers remain useful for two things: `obceJoinedKomplet` (layer 4) is the
authoritative municipality boundary set and code list, and the flow-line endpoints are the
official representative points used in the published cartography.

Downloading is subject to the provider's terms — non-commercial use, attribution, no
modification, and a volume limit that a full harvest exceeds. See `TERMS.md`.
