#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "pandas>=2.2,<3",
#     "pyarrow>=16,<22",
#     "geopandas>=1.0,<2",
#     "shapely>=2.0,<3",
#     "tqdm>=4.66,<5",
# ]
# ///
"""Fetch and consolidate Czech municipal mobility data from kamdojizdime.cz.

Data provider: Czech Republic - Ministry of the Interior. This script downloads
data on your behalf; it does not grant you any rights to it. Read TERMS.md and
https://www.kamdojizdime.cz/portal-geolokacnich-dat before running.

Run:  uv run download_cz_mobility.py --i-have-read-the-terms --contact-email you@example.org
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import http.cookiejar
import io
import json
import logging
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from tqdm import tqdm

log = logging.getLogger("cz-mobility")

# --------------------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------------------

PORTAL = "https://www.kamdojizdime.cz/portal-geolokacnich-dat"
ARCGIS = "https://services5.arcgis.com/MfU6KC7XBpWCgAhW/arcgis/rest/services"

# obceJoinedKomplet exposes its polygons on layer 4, NOT layer 0 (layer 0 is empty).
MUNICIPALITY_LAYER = f"{ARCGIS}/obceJoinedKomplet/FeatureServer/4"
EXPECTED_MUNICIPALITIES = 6258

ARCGIS_SEASONS = ["PODZIM", "JARO", "LETO", "ZIMA"]
# These three layers correspond to trip_type 1, 2 and 3 only. Types 4 (D2), 5 (PN)
# and 6 (N) are not published on ArcGIS and exist only in the portal ZIP exports.
ARCGIS_TYPES = ["Denni", "Intenzivni", "Obcasna"]

PERIODS = {1: "podzim 2021", 2: "jaro 2022", 3: "léto 2022", 4: "zima 2022/2023"}

TRIP_TYPE_LABELS = {
    1: "work_school",
    2: "services_intensive",
    3: "services_occasional",
    4: "second_home",
    5: "overnight_visitor",
    6: "visitor",
}

DAYS_CS = {
    "pondělí": 1,
    "úterý": 2,
    "středa": 3,
    "čtvrtek": 4,
    "pátek": 5,
    "sobota": 6,
    "neděle": 7,
}

TERMS_TEXT = """
================================================================================
  PODMÍNKY STAHOVÁNÍ / DOWNLOAD TERMS
  Source: https://www.kamdojizdime.cz/portal-geolokacnich-dat
================================================================================

Poskytovatelem dat je Česká republika - Ministerstvo vnitra.
The data provider is the Czech Republic - Ministry of the Interior.

  * Stažením dat nenabývá uživatel vlastnických práv k datům.
    Downloading grants you no ownership rights to the data.

  * Jakékoli nakládání s daty je možné pouze se souhlasem Ministerstva vnitra.
    Any handling of the data requires the consent of the Ministry of the Interior.

  * Uživatel je povinen uvádět Poskytovatele jako zdroj dat, aniž by vznikl dojem,
    že Poskytovatel podporuje uživatele či způsob využití dat.
    You must credit the provider as the data source, without implying that the
    provider endorses you or your use of the data.

  * Data nesmí být užita ke komerčním účelům.
    The data must not be used for commercial purposes.

  * Údaje nesmí být jakkoli měněny či modifikovány.
    The values must not be altered or modified in any way.

  * Ministerstvo vnitra se zříká odpovědnosti za případné škody.
    The Ministry of the Interior disclaims liability for any damages.

  * OBJEM STAHOVANÝCH DAT JE OMEZEN. V případě potřeby stažení většího objemu dat
    budete vyzváni k uzavření bezplatné licenční smlouvy o poskytnutí dat.
    THE VOLUME OF DOWNLOADED DATA IS LIMITED. For larger volumes you will be asked
    to conclude a free licence agreement.

    >>> A full harvest is 25,032 requests. That is a "larger volume". Contact
    >>> osr@mvcr.cz for the licence agreement BEFORE running a full harvest.

  Contact: osr@mvcr.cz

================================================================================
This script will not run until you confirm you have visited the portal and read
these terms yourself, by passing:  --i-have-read-the-terms
================================================================================
"""

# --------------------------------------------------------------------------------------
# Column schemas. English names encode direction and meaning so the two documented
# semantic traps (see README) cannot be fallen into by accident.
# --------------------------------------------------------------------------------------

RESIDENTS_COLUMNS = [
    # (czech source header or None for derived, english name, arrow type)
    ("kod", "municipality_code", pa.string()),
    ("obec", "municipality_name", pa.string()),
    (None, "period_id", pa.int8()),
    ("obdobi", "period_label", pa.string()),
    ("rezidenti", "residents_total", pa.float64()),
    ("nevyjizdejici", "residents_no_commute", pa.float64()),
    ("vyjizdejici_obcasne", "residents_commute_services_occasional", pa.float64()),
    ("vyjizdejici_intenzivne", "residents_commute_services_intensive", pa.float64()),
    ("vyjizdejici_prace", "residents_commute_work_school", pa.float64()),
    ("bez_sim", "residents_no_sim", pa.float64()),
    ("druhe_bydleni", "inbound_second_home_users", pa.float64()),
    ("nocujici", "inbound_overnight_visitors", pa.float64()),
    ("navstevnici", "inbound_visitors", pa.float64()),
]

HOURLY_COLUMNS = [
    ("kod", "municipality_code", pa.string()),
    ("obec", "municipality_name", pa.string()),
    (None, "period_id", pa.int8()),
    ("obdobi", "period_label", pa.string()),
    ("casovy_interval_den", "day_of_week", pa.string()),
    (None, "day_of_week_num", pa.int8()),
    ("casovy_interval_cas", "hour_label", pa.string()),
    (None, "hour_of_day", pa.int8()),
    ("pritomni_celkem", "present_total", pa.float64()),
    ("rezidenti", "present_residents", pa.float64()),
    ("dojizdejici_prace", "present_commuters_work_school", pa.float64()),
    ("dojizdejici_intenzivne", "present_commuters_services_intensive", pa.float64()),
    ("dojizdejici_obcasne", "present_commuters_services_occasional", pa.float64()),
    ("nocujici", "present_overnight_visitors", pa.float64()),
    ("navstevnici", "present_visitors", pa.float64()),
    ("tranzitujici", "present_unclassified", pa.float64()),
    # Supplementary: already counted inside T2/T3, excluded from present_total.
    ("druhe_bydleni", "present_second_home_subset", pa.float64()),
]

FLOWS_COLUMNS = [
    ("kod_zdroj", "origin_code", pa.string()),
    ("obec_zdroj", "origin_name", pa.string()),
    ("kod_cil", "destination_code", pa.string()),
    ("obec_cil", "destination_name", pa.string()),
    (None, "period_id", pa.int8()),
    ("obdobi", "period_label", pa.string()),
    ("typ_cesty", "trip_type", pa.int8()),
    (None, "trip_type_label", pa.string()),
    ("pocet_osob", "persons", pa.float64()),
    ("pocet_osob_pd", "persons_workhours", pa.float64()),
    (None, "suppressed", pa.bool_()),
]

# The 7 components that sum to present_total. present_second_home_subset is
# deliberately absent: it is a subset of T2/T3, not an eighth category.
HOURLY_TOTAL_PARTS = [
    "present_residents",
    "present_commuters_work_school",
    "present_commuters_services_intensive",
    "present_commuters_services_occasional",
    "present_overnight_visitors",
    "present_visitors",
    "present_unclassified",
]

RESIDENTS_TOTAL_PARTS = [
    "residents_no_commute",
    "residents_commute_services_occasional",
    "residents_commute_services_intensive",
    "residents_commute_work_school",
    "residents_no_sim",
]


def schema_for(columns, style: str) -> pa.Schema:
    idx = 0 if style == "czech" else 1
    fields = []
    for cz, en, typ in columns:
        name = (cz or en) if idx == 0 else en
        fields.append(pa.field(name, typ))
    return pa.schema(fields)


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------


def load_proxy_provider(value: str) -> Callable[[str, int, int], str | None]:
    """Load proxy provider from URL string or Python hook file.

    Args:
        value: Either a proxy URL (http://...) or path to a .py file exporting get_proxy()

    Returns:
        Callable that takes (muni_code, period_id, attempt) and returns proxy URL or None
    """
    from importlib.util import spec_from_file_location, module_from_spec

    path = Path(value)

    if path.suffix == '.py' and path.exists():
        # Load Python hook - user must define get_proxy(muni_code, period_id, attempt)
        spec = spec_from_file_location("proxy_hook", path)
        if spec is None or spec.loader is None:
            raise ValueError(f"Cannot load proxy hook: {path}")
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        if not hasattr(module, 'get_proxy'):
            raise ValueError(f"Proxy hook {path} must export get_proxy(muni_code, period_id, attempt)")
        return module.get_proxy

    if value.startswith('http://') or value.startswith('https://'):
        # Static proxy - always return the same URL
        def static_proxy(muni_code: str, period_id: int, attempt: int) -> str:
            return value

        # Lets Fetcher also use it for requests that belong to no municipality
        static_proxy.static_url = value
        return static_proxy

    raise ValueError(f"Invalid proxy config: {value}. Provide a URL or .py file path.")


class Fetcher:
    """Cookie-aware HTTP client with retries. Uses stdlib urllib only."""

    def __init__(self, contact_email: str | None, delay: float = 0.2, proxy_provider: Callable | None = None):
        self.jar = http.cookiejar.CookieJar()
        self.proxy_provider = proxy_provider
        self.delay = delay
        self._portal_primed = False
        self._contact_email = contact_email
        # A fixed proxy applies to every request. A hook is only asked about downloads,
        # because it needs a municipality and a period to decide.
        self._static_proxy: str | None = getattr(proxy_provider, "static_url", None)
        self._default_handlers: list = [urllib.request.HTTPCookieProcessor(self.jar)]
        self._build_opener(self._static_proxy)

    def _build_opener(self, proxy: str | None = None) -> None:
        """Build opener with optional proxy for current request."""
        handlers = list(self._default_handlers)
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        self.opener = urllib.request.build_opener(*handlers)
        ua = "cz-mobility-fetcher/1.0 (+https://github.com/e-kotov/cz-mobility-fetcher)"
        if self._contact_email:
            ua += f" contact:{self._contact_email}"
        self.opener.addheaders = [("User-Agent", ua), ("Accept-Encoding", "gzip")]

    def get(self, url: str, *, timeout: int = 90, retries: int = 4,
            muni_code: str | None = None, period_id: int | None = None) -> tuple[dict, bytes]:
        last: Exception | None = None
        for attempt in range(retries):
            # Resolve proxy for this request
            proxy = self._static_proxy
            if self.proxy_provider and muni_code is not None and period_id is not None:
                proxy = self.proxy_provider(muni_code, period_id, attempt)

            # Rebuild opener with resolved proxy
            self._build_opener(proxy)

            try:
                with self.opener.open(url, timeout=timeout) as resp:
                    headers = dict(resp.headers)
                    body = resp.read()
                if headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                time.sleep(self.delay)
                return headers, body
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
                last = exc
                sleep = min(2.0 * (2**attempt), 30.0)
                log.debug("GET failed (%s), retry %d/%d in %.0fs", exc, attempt + 1, retries, sleep)
                time.sleep(sleep)
        raise RuntimeError(f"GET failed after {retries} attempts: {url}") from last

    def get_json(self, url: str, params: dict, **kw) -> dict:
        full = f"{url}?{urllib.parse.urlencode(params)}"
        _, body = self.get(full, **kw)
        data = json.loads(body)
        if isinstance(data, dict) and "error" in data:
            raise RuntimeError(f"ArcGIS error for {full}: {data['error']}")
        return data

    def prime_portal(self) -> None:
        if not self._portal_primed:
            self.get(PORTAL)
            self._portal_primed = True


# --------------------------------------------------------------------------------------
# Parsing helpers
# --------------------------------------------------------------------------------------


def parse_number(raw: str | None) -> float | None:
    """Blank means suppressed (below the anonymisation threshold of 7), not zero."""
    if raw is None:
        return None
    s = raw.strip()
    if s == "" or s.lower() == "xx":
        return None
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return None


def parse_hour(raw: str) -> int | None:
    """'00:00 - 01:00' -> 0."""
    s = raw.strip().strip('"')
    try:
        return int(s.split(":", 1)[0])
    except (ValueError, IndexError):
        return None


def read_csv_from_zip(zf: zipfile.ZipFile, name: str) -> list[dict]:
    """Source CSVs are semicolon-separated; _bydlici.csv carries a UTF-8 BOM."""
    with zf.open(name) as fh:
        text = fh.read().decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


# --------------------------------------------------------------------------------------
# Stage 1 - municipality universe
# --------------------------------------------------------------------------------------


def arcgis_paginate(fetcher: Fetcher, layer_url: str, order_field: str, desc: str) -> list[dict]:
    """Page through an ArcGIS layer as GeoJSON. Explicit ordering keeps paging stable."""
    total = fetcher.get_json(
        f"{layer_url}/query", {"f": "json", "where": "1=1", "returnCountOnly": "true"}
    ).get("count", 0)
    if total == 0:
        raise RuntimeError(f"{desc}: layer reported 0 records; refusing to continue")

    features: list[dict] = []
    with tqdm(total=total, desc=desc, unit="feat") as bar:
        while len(features) < total:
            page = fetcher.get_json(
                f"{layer_url}/query",
                {
                    "f": "geojson",
                    "where": "1=1",
                    "outFields": "*",
                    "outSR": "4326",
                    "orderByFields": order_field,
                    "resultOffset": len(features),
                    "resultRecordCount": 2000,
                },
            )
            batch = page.get("features", [])
            if not batch:
                break
            features.extend(batch)
            bar.update(len(batch))
    if len(features) != total:
        log.warning("%s: expected %d features, got %d", desc, total, len(features))
    return features


def stage1_municipalities(fetcher: Fetcher, out_dir: Path) -> Path:
    import geopandas as gpd

    out = out_dir / "municipalities.parquet"
    if out.exists():
        log.info("Stage 1: %s already exists, skipping", out)
        return out

    log.info("Stage 1: municipality boundaries from obceJoinedKomplet layer 4")
    meta = fetcher.get_json(MUNICIPALITY_LAYER, {"f": "json"})
    oid = meta.get("uniqueIdField", {}).get("name") or "OBJECTID_1"

    feats = arcgis_paginate(fetcher, MUNICIPALITY_LAYER, oid, "municipalities")
    gdf = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")
    gdf = gdf.rename(columns={"KOD_OBCE": "municipality_code", "OBEC": "municipality_name"})
    # Keep the geometry column called "geometry": naming it "boundary" would shadow
    # GeoPandas' .boundary property, so gdf.boundary would silently return exterior
    # rings of the active geometry instead of the polygons.
    gdf = gdf[["municipality_code", "municipality_name", "geometry"]]

    if len(gdf) != EXPECTED_MUNICIPALITIES:
        log.warning(
            "Expected %d municipalities, got %d - the upstream layer may have changed",
            EXPECTED_MUNICIPALITIES,
            len(gdf),
        )
    dupes = gdf["municipality_code"].duplicated().sum()
    if dupes:
        raise RuntimeError(f"{dupes} duplicate municipality codes in the boundary layer")

    out.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(out)
    log.info("Stage 1: wrote %s (%d municipalities)", out, len(gdf))
    return out


def load_municipality_codes(ref_dir: Path) -> list[str]:
    import pandas as pd

    path = ref_dir / "municipalities.parquet"
    if not path.exists():
        raise RuntimeError(f"{path} missing - run stage 1 first")
    df = pd.read_parquet(path, columns=["municipality_code"])
    return sorted(df["municipality_code"].astype(str).tolist())


# --------------------------------------------------------------------------------------
# Stage 2 - ArcGIS flow layers and representative points
# --------------------------------------------------------------------------------------


def stage2_arcgis_flows(fetcher: Fetcher, ref_dir: Path, flows_dir: Path) -> None:
    import geopandas as gpd
    from shapely.geometry import Point

    flows_dir.mkdir(parents=True, exist_ok=True)
    endpoints: dict[str, tuple[float, float]] = {}

    for season in ARCGIS_SEASONS:
        for typ in ARCGIS_TYPES:
            service = f"{season}_{typ}"
            out = flows_dir / f"{service.lower()}.parquet"
            layer = f"{ARCGIS}/{service}/FeatureServer/0"

            if out.exists():
                log.info("Stage 2: %s already exists, skipping download", out)
                gdf = gpd.read_parquet(out)
            else:
                feats = arcgis_paginate(fetcher, layer, "OID", service)
                gdf = gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")
                gdf.to_parquet(out)
                log.info("Stage 2: wrote %s (%d flows)", out, len(gdf))

            # Harvest representative points: the first vertex belongs to ZDROJOVA,
            # the last to CILOVA. These are NOT polygon centroids.
            for name_col, pick_first in (("ZDROJOVA", True), ("CILOVA", False)):
                if name_col not in gdf.columns:
                    continue
                for name, geom in zip(gdf[name_col], gdf.geometry, strict=True):
                    if geom is None or geom.is_empty:
                        continue
                    parts = geom.geoms[0] if geom.geom_type == "MultiLineString" else geom
                    coords = list(parts.coords)
                    if not coords:
                        continue
                    x, y = coords[0] if pick_first else coords[-1]
                    endpoints.setdefault(str(name).strip(), (x, y))

    if not endpoints:
        log.warning("Stage 2: no endpoints harvested, skipping representative points")
        return

    log.info("Stage 2: resolving %d representative points by point-in-polygon", len(endpoints))
    muni = gpd.read_parquet(ref_dir / "municipalities.parquet")
    pts = gpd.GeoDataFrame(
        {"flow_name": list(endpoints.keys())},
        geometry=[Point(xy) for xy in endpoints.values()],
        crs="EPSG:4326",
    )
    joined = gpd.sjoin(pts, muni[["municipality_code", "geometry"]], how="left", predicate="within")

    unmatched = int(joined["municipality_code"].isna().sum())
    if unmatched:
        log.warning("Stage 2: %d representative points fell outside every polygon", unmatched)

    joined = joined.dropna(subset=["municipality_code"])
    # A code should resolve to exactly one point; flag it if not.
    multi = joined.groupby("municipality_code").size()
    if (multi > 1).any():
        log.warning(
            "Stage 2: %d municipality codes resolved to more than one point; keeping the first",
            int((multi > 1).sum()),
        )
    joined = joined.drop_duplicates(subset=["municipality_code"])

    out = ref_dir / "municipality_points.parquet"
    result = gpd.GeoDataFrame(
        {
            "municipality_code": joined["municipality_code"].astype(str).values,
            "flow_layer_name": joined["flow_name"].values,
        },
        geometry=joined.geometry.values,
        crs="EPSG:4326",
    ).rename_geometry("rep_point")
    result.to_parquet(out)
    log.info("Stage 2: wrote %s (%d points)", out, len(result))


# --------------------------------------------------------------------------------------
# Stage 3 - ZIP harvest
# --------------------------------------------------------------------------------------


@dataclass
class HarvestResult:
    code: str
    period: int
    status: str
    size: int
    sha256: str


def zip_is_valid(payload: bytes, code: str) -> bool:
    """An unknown city still returns HTTP 200 and a well-formed ZIP, but its CSVs
    are empty and unprefixed ('_bydlici.csv'). Checking the namelist catches that."""
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            names = zf.namelist()
    except zipfile.BadZipFile:
        return False
    return f"{code}_bydlici.csv" in names and f"{code}_denni_chod.csv" in names


def harvest_one(fetcher: Fetcher, code: str, period: int, raw_dir: Path, refresh: bool) -> HarvestResult:
    dest = raw_dir / f"{code}_period{period}.zip"
    if dest.exists() and not refresh:
        payload = dest.read_bytes()
        return HarvestResult(code, period, "cached", len(payload), hashlib.sha256(payload).hexdigest())

    url = f"{PORTAL}?city={code}&period={period}&do=exportGeodata"
    try:
        headers, payload = fetcher.get(url, muni_code=code, period_id=period)
    except RuntimeError as exc:
        log.warning("Download failed for %s period %d: %s", code, period, exc)
        return HarvestResult(code, period, "http_error", 0, "")

    if "zip" not in headers.get("Content-Type", ""):
        log.warning("Non-ZIP response for %s period %d (%s)", code, period, headers.get("Content-Type"))
        return HarvestResult(code, period, "not_zip", len(payload), "")

    if not zip_is_valid(payload, code):
        log.warning("Empty or unprefixed ZIP for %s period %d (%d bytes)", code, period, len(payload))
        return HarvestResult(code, period, "empty_zip", len(payload), "")

    tmp = dest.with_suffix(".zip.part")
    tmp.write_bytes(payload)
    tmp.replace(dest)  # atomic: an interrupt never leaves a truncated .zip behind
    return HarvestResult(code, period, "downloaded", len(payload), hashlib.sha256(payload).hexdigest())


def stage3_harvest(
    fetcher: Fetcher, codes: list[str], periods: list[int], raw_dir: Path,
    manifest_path: Path, refresh: bool, fail_fast: bool,
) -> list[HarvestResult]:
    raw_dir.mkdir(parents=True, exist_ok=True)
    fetcher.prime_portal()

    results: list[HarvestResult] = []
    total = len(codes) * len(periods)
    log.info("Stage 3: harvesting %d ZIPs (%d municipalities x %d periods)", total, len(codes), len(periods))

    with tqdm(total=total, desc="ZIP harvest", unit="zip") as bar:
        for period in periods:
            for code in codes:
                res = harvest_one(fetcher, code, period, raw_dir, refresh)
                results.append(res)
                if fail_fast and res.status not in ("downloaded", "cached"):
                    raise RuntimeError(f"Aborting: {res.code} period {res.period} -> {res.status}")
                bar.update(1)

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["municipality_code", "period_id", "status", "bytes", "sha256"])
        for r in results:
            w.writerow([r.code, r.period, r.status, r.size, r.sha256])

    failed = [r for r in results if r.status not in ("downloaded", "cached")]
    log.info("Stage 3: %d ok, %d failed. Manifest: %s",
             len(results) - len(failed), len(failed), manifest_path)
    if failed:
        log.warning("Stage 3: FAILURES - the dataset is incomplete. See %s", manifest_path)
    return results


# --------------------------------------------------------------------------------------
# Stage 4 - build tables
# --------------------------------------------------------------------------------------


class PartitionedWriter:
    """Streams record batches to data/<table>/<table>-period-<p>.parquet.

    One file per period, but deliberately NOT hive-partitioned: period_id stays a
    real column inside every file, so a single file opened on its own is still
    self-describing. Never accumulates the whole table - flows alone runs to tens
    of millions of rows.
    """

    def __init__(self, root: Path, name: str, schema: pa.Schema, batch_rows: int = 200_000):
        self.root = root
        self.name = name
        self.schema = schema
        self.batch_rows = batch_rows
        self._writers: dict[int, pq.ParquetWriter] = {}
        self._buffers: dict[int, list[dict]] = {}
        self.counts: dict[int, int] = {}

    def add(self, period: int, rows: list[dict]) -> None:
        if not rows:
            return
        buf = self._buffers.setdefault(period, [])
        buf.extend(rows)
        self.counts[period] = self.counts.get(period, 0) + len(rows)
        if len(buf) >= self.batch_rows:
            self._flush(period)

    def _flush(self, period: int) -> None:
        buf = self._buffers.get(period)
        if not buf:
            return
        table = pa.Table.from_pylist(buf, schema=self.schema)
        if period not in self._writers:
            self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / f"{self.name}-period-{period}.parquet"
            self._writers[period] = pq.ParquetWriter(path, self.schema, compression="zstd")
        self._writers[period].write_table(table)
        self._buffers[period] = []

    def close(self) -> None:
        for period in list(self._buffers):
            self._flush(period)
        for w in self._writers.values():
            w.close()


def build_rows(
    raw_rows: list[dict], columns, period: int, style: str, kind: str
) -> list[dict]:
    """Map source CSV rows onto the output schema, in either naming style."""
    key = (lambda cz, en: cz or en) if style == "czech" else (lambda cz, en: en)
    out = []
    for src in raw_rows:
        rec: dict = {}
        for cz, en, typ in columns:
            name = key(cz, en)
            if cz is not None:
                raw = src.get(cz)
                if typ == pa.string():
                    rec[name] = None if raw is None else raw.strip().strip('"')
                elif typ == pa.int8():
                    v = parse_number(raw)
                    rec[name] = None if v is None else int(v)
                else:
                    rec[name] = parse_number(raw)
            else:
                rec[name] = None  # filled in below
        # derived fields
        pid = key(None, "period_id")
        rec[pid] = period
        if kind == "hourly":
            day = (src.get("casovy_interval_den") or "").strip().strip('"').lower()
            rec[key(None, "day_of_week_num")] = DAYS_CS.get(day)
            rec[key(None, "hour_of_day")] = parse_hour(src.get("casovy_interval_cas") or "")
        elif kind == "flows":
            tt = rec.get(key("typ_cesty", "trip_type"))
            rec[key(None, "trip_type_label")] = TRIP_TYPE_LABELS.get(tt)
            rec[key(None, "suppressed")] = parse_number(src.get("pocet_osob")) is None
        out.append(rec)
    return out


def stage4_build(
    codes: list[str], periods: list[int], raw_dir: Path, processed: Path, style: str
) -> dict[str, dict[int, int]]:
    residents_w = PartitionedWriter(
        processed / "residents", "residents", schema_for(RESIDENTS_COLUMNS, style))
    hourly_w = PartitionedWriter(
        processed / "hourly_presence", "hourly_presence", schema_for(HOURLY_COLUMNS, style))
    flows_w = PartitionedWriter(
        processed / "flows", "flows", schema_for(FLOWS_COLUMNS, style))

    missing = corrupt = 0
    total = len(codes) * len(periods)
    log.info("Stage 4: building tables from the ZIP cache (naming style: %s)", style)

    try:
        with tqdm(total=total, desc="build", unit="zip") as bar:
            for period in periods:
                for code in codes:
                    bar.update(1)
                    path = raw_dir / f"{code}_period{period}.zip"
                    if not path.exists():
                        missing += 1
                        continue
                    try:
                        with zipfile.ZipFile(path) as zf:
                            names = set(zf.namelist())
                            if f"{code}_bydlici.csv" in names:
                                residents_w.add(
                                    period,
                                    build_rows(read_csv_from_zip(zf, f"{code}_bydlici.csv"),
                                               RESIDENTS_COLUMNS, period, style, "residents"),
                                )
                            if f"{code}_denni_chod.csv" in names:
                                hourly_w.add(
                                    period,
                                    build_rows(read_csv_from_zip(zf, f"{code}_denni_chod.csv"),
                                               HOURLY_COLUMNS, period, style, "hourly"),
                                )
                            # _vyjizdka.csv alone is complete and duplicate-free:
                            # every inter-municipal pair A->B appears in A's outbound
                            # file. _dojizdka.csv is an exact mirror, used only by
                            # --verify-mirror.
                            if f"{code}_vyjizdka.csv" in names:
                                flows_w.add(
                                    period,
                                    build_rows(read_csv_from_zip(zf, f"{code}_vyjizdka.csv"),
                                               FLOWS_COLUMNS, period, style, "flows"),
                                )
                    except (zipfile.BadZipFile, EOFError, OSError) as exc:
                        corrupt += 1
                        log.warning("Unreadable ZIP %s: %s", path, exc)
    finally:
        residents_w.close()
        hourly_w.close()
        flows_w.close()

    if missing:
        log.warning("Stage 4: %d of %d ZIPs missing from the cache", missing, total)
    if corrupt:
        log.warning("Stage 4: %d ZIPs were unreadable", corrupt)

    counts = {"residents": residents_w.counts, "hourly_presence": hourly_w.counts, "flows": flows_w.counts}
    for name, per_period in counts.items():
        log.info("Stage 4: %s -> %d rows", name, sum(per_period.values()))
    return counts


# --------------------------------------------------------------------------------------
# Stage 5 - QA
# --------------------------------------------------------------------------------------


class QaReport:
    """Collects check results and renders the Markdown report.

    A hard check failing makes the whole run fail; a soft check only reports.
    """

    def __init__(self) -> None:
        self.lines: list[str] = ["# QA report", ""]
        self.hard_ok = True

    def hard(self, name: str, ok: bool, detail: str) -> None:
        self.hard_ok = self.hard_ok and ok
        self.lines.append(f"- **{'PASS' if ok else 'FAIL'}** (hard) {name} - {detail}")

    def soft(self, name: str, detail: str) -> None:
        self.lines.append(f"- INFO (soft) {name} - {detail}")

    def note(self, line: str) -> None:
        self.lines.append(line)

    def render(self) -> str:
        head = f"Overall: **{'PASS' if self.hard_ok else 'FAIL'}** (hard checks)"
        return "\n".join([self.lines[0], head, "", *self.lines[1:]]) + "\n"


@dataclass
class FlowStats:
    """Aggregates computed in a single streaming pass over the flows table."""

    n_rows: int = 0
    n_suppressed: int = 0
    self_loops: int = 0
    codes: set[str] = field(default_factory=set)
    trip_types: set[int] = field(default_factory=set)
    t1_sums: dict[tuple[str, int], float] = field(default_factory=dict)


def scan_flows(processed: Path) -> FlowStats:
    """Stream the flows table in record batches.

    The full table runs to tens of millions of rows, so it must never be
    materialised in pandas all at once.
    """
    import pyarrow.dataset as pads

    st = FlowStats()
    ds = pads.dataset(processed / "flows", format="parquet")
    for batch in ds.to_batches(columns=["origin_code", "destination_code", "period_id",
                                        "trip_type", "persons", "suppressed"]):
        b = batch.to_pydict()
        st.n_rows += len(b["origin_code"])
        st.codes.update(b["origin_code"])
        st.codes.update(b["destination_code"])
        st.trip_types.update(t for t in b["trip_type"] if t is not None)
        for o, d, p, t, persons, sup in zip(
            b["origin_code"], b["destination_code"], b["period_id"],
            b["trip_type"], b["persons"], b["suppressed"], strict=True
        ):
            if o == d:
                st.self_loops += 1
            if sup:
                st.n_suppressed += 1
            elif t == 1 and persons is not None:
                key = (o, int(p))
                st.t1_sums[key] = st.t1_sums.get(key, 0.0) + float(persons)
    return st


def check_hourly_totals(report: QaReport, hourly) -> None:
    """present_total must exclude the D2 subset.

    Per-row error is dominated by anonymisation in small municipalities, where
    suppressed categories are written as 0 and the components under-sum. So the
    robust test is comparative: does including D2 make the reconstruction better
    or worse across the whole table?
    """
    if not len(hourly):
        report.hard("hourly present_total check", False, "hourly_presence is empty")
        return

    parts = hourly[HOURLY_TOTAL_PARTS].fillna(0).sum(axis=1)
    tot = hourly["present_total"].fillna(0)
    d2 = hourly["present_second_home_subset"].fillna(0)
    nz = tot > 0
    err_without = ((parts[nz] - tot[nz]).abs() / tot[nz] * 100)
    err_with = ((parts[nz] + d2[nz] - tot[nz]).abs() / tot[nz] * 100)
    m_without, m_with = float(err_without.median()), float(err_with.median())

    report.hard("present_total excludes present_second_home_subset",
                m_without < m_with and m_without < 0.1,
                f"median reconstruction error {m_without:.4f}% without D2 vs {m_with:.4f}% with D2 "
                f"({int(nz.sum())} rows) - D2 is a subset of T2/T3, never an eighth category")
    report.soft("hourly reconstruction error without D2",
                f"median {m_without:.4f}%, p95 {float(err_without.quantile(0.95)):.3f}%, "
                f"max {float(err_without.max()):.3f}% - the tail is anonymisation in small "
                "municipalities, where suppressed categories are written as 0")
    under = int((parts[nz] <= tot[nz] + 1e-9).sum())
    report.soft("components never exceed present_total",
                f"{under} of {int(nz.sum())} rows have sum(components) <= total, as expected "
                "if anonymisation only ever removes")

    per = hourly.groupby(["municipality_code", "period_id"]).size()
    bad = int((per != 168).sum())
    report.soft("rows per municipality-period in hourly_presence",
                f"{bad} of {len(per)} groups differ from the expected 24x7=168")


def check_flow_integrity(report: QaReport, stats: FlowStats, known_codes: set[str]) -> None:
    report.hard("flows contain no self-loops", stats.self_loops == 0,
                f"{stats.self_loops} rows where origin == destination")

    unknown = stats.codes - known_codes
    report.hard("every flow endpoint exists in municipalities", len(unknown) == 0,
                f"{len(unknown)} unknown codes"
                + (f" e.g. {sorted(unknown)[:5]}" if unknown else ""))

    bad_types = stats.trip_types - set(TRIP_TYPE_LABELS)
    report.hard("trip_type is always 1-6", len(bad_types) == 0,
                f"unexpected values: {sorted(bad_types)}")

    report.soft("suppression rate in flows",
                f"{stats.n_suppressed / stats.n_rows * 100:.1f}% of {stats.n_rows:,} rows "
                "are below the threshold of 7" if stats.n_rows else "flows table is empty")


def check_residents_reconciliation(report: QaReport, residents, t1_sums: dict) -> None:
    """Both checks are soft: the methodology says these diverge by design."""
    import pandas as pd

    if not len(residents):
        return

    s = residents[RESIDENTS_TOTAL_PARTS].fillna(0).sum(axis=1)
    t = residents["residents_total"].fillna(0)
    nz = t > 0
    e = ((s[nz] - t[nz]).abs() / t[nz] * 100)
    report.soft("residents_total vs sum(D-H)",
                f"median {float(e.median()):.2f}%, p95 {float(e.quantile(0.95)):.2f}%, "
                f"max {float(e.max()):.2f}% "
                "(methodology attributes this to rounding and perturbation)")

    if not t1_sums:
        return
    t1 = pd.Series(t1_sums, name="t1_sum")
    t1.index = pd.MultiIndex.from_tuples(t1.index, names=["municipality_code", "period_id"])
    merged = residents.merge(t1, left_on=["municipality_code", "period_id"],
                             right_index=True, how="inner")
    if not len(merged):
        return
    d = ((merged["t1_sum"] - merged["residents_commute_work_school"]).abs()
         / merged["residents_commute_work_school"].replace(0, float("nan")) * 100).dropna()
    report.soft("residents_commute_work_school vs sum of non-suppressed trip_type=1 outflows",
                f"median {float(d.median()):.3f}%, max {float(d.max()):.3f}% over "
                f"{len(d)} municipality-periods")


def read_inbound_mirror(raw_dir: Path, sample: list[str], periods: list[int]) -> list[dict]:
    """Read the inbound (_dojizdka) side for the sampled municipalities."""
    inbound: list[dict] = []
    for period in periods:
        for code in sample:
            path = raw_dir / f"{code}_period{period}.zip"
            if not path.exists():
                continue
            try:
                with zipfile.ZipFile(path) as zf:
                    name = f"{code}_dojizdka.csv"
                    if name not in zf.namelist():
                        continue
                    for row in read_csv_from_zip(zf, name):
                        inbound.append({
                            "origin_code": row["kod_zdroj"].strip(),
                            "destination_code": row["kod_cil"].strip(),
                            "period_id": period,
                            "trip_type": int(row["typ_cesty"]),
                            "persons_in": parse_number(row["pocet_osob"]),
                            "persons_workhours_in": parse_number(row["pocet_osob_pd"]),
                        })
            except (zipfile.BadZipFile, OSError):
                continue
    return inbound


def check_mirror(
    report: QaReport, codes: list[str], periods: list[int],
    raw_dir: Path, processed: Path, mode: str,
) -> None:
    """Cross-check the built flows against the redundant inbound exports."""
    import pandas as pd
    import pyarrow.dataset as pads

    sample = codes if mode == "full" else codes[:: max(1, len(codes) // 100)][:100]
    inbound = read_inbound_mirror(raw_dir, sample, periods)
    if not inbound:
        report.soft("mirror verification", "no inbound files available for the sample")
        return

    inb = pd.DataFrame(inbound)
    # Filter pushdown: only the sampled destinations are read off disk.
    vy = pads.dataset(processed / "flows", format="parquet").to_table(
        columns=["origin_code", "destination_code", "period_id",
                 "trip_type", "persons", "persons_workhours"],
        filter=pads.field("destination_code").isin(set(sample)),
    ).to_pandas()
    vy["period_id"] = vy["period_id"].astype(int)
    vy["trip_type"] = vy["trip_type"].astype(int)
    m = inb.merge(vy, on=["origin_code", "destination_code", "period_id", "trip_type"], how="inner")

    agree = series_agree(m["persons_in"], m["persons"]) & \
        series_agree(m["persons_workhours_in"], m["persons_workhours"])
    mismatched = int((~agree).sum())
    report.hard(f"mirror verification ({mode}, {len(sample)} municipalities)",
                mismatched == 0,
                f"{len(m):,} OD keys cross-checked, {mismatched} disagreements")


def series_agree(a, b):
    """Element-wise equality treating two missing values as agreement.

    Parquet nulls arrive as NaN rather than None, so both spellings of missing
    have to be normalised before comparing.
    """
    return (a.isna() & b.isna()) | ((a - b).abs() < 1e-9).fillna(False)


def check_coverage(report: QaReport, manifest_path: Path) -> None:
    import pandas as pd

    if not manifest_path.exists():
        return
    man = pd.read_csv(manifest_path, dtype={"municipality_code": str})
    good = man["status"].isin(["downloaded", "cached"])
    report.soft("harvest coverage",
                f"{int(good.sum()):,} of {len(man):,} municipality-periods retrieved")
    bad = man[~good]
    if len(bad):
        report.note("")
        report.note("## Failed downloads")
        report.note("")
        report.note("| municipality_code | period_id | status |")
        report.note("|---|---|---|")
        for r in bad.itertuples():
            report.note(f"| {r.municipality_code} | {r.period_id} | {r.status} |")


def stage5_qa(
    codes: list[str], periods: list[int], raw_dir: Path, processed: Path, ref_dir: Path,
    manifest_path: Path, style: str, verify_mirror: str, report_path: Path,
) -> bool:
    import pandas as pd

    if style == "czech":
        log.warning("Stage 5: QA checks are written against English column names; skipping")
        return True

    for table in ("residents", "hourly_presence", "flows"):
        path = processed / table
        if not path.exists() or not any(path.glob("*.parquet")):
            raise RuntimeError(
                f"{path} has no Parquet files - stage 4 produced nothing to check. "
                "Run stages 3 and 4 first, and check data/raw/manifest.csv for download failures."
            )

    report = QaReport()
    known = set(
        pd.read_parquet(ref_dir / "municipalities.parquet", columns=["municipality_code"])
        ["municipality_code"].astype(str)
    )

    check_hourly_totals(report, pd.read_parquet(processed / "hourly_presence"))
    stats = scan_flows(processed)
    check_flow_integrity(report, stats, known)
    check_residents_reconciliation(report, pd.read_parquet(processed / "residents"), stats.t1_sums)
    if verify_mirror != "off":
        check_mirror(report, codes, periods, raw_dir, processed, verify_mirror)
    check_coverage(report, manifest_path)

    rendered = report.render()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(rendered, encoding="utf-8")
    log.info("Stage 5: wrote %s", report_path)
    print(rendered, end="")
    return report.hard_ok


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Fetch Czech municipal mobility data from kamdojizdime.cz.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Data provider: Czech Republic - Ministry of the Interior. See TERMS.md.",
    )
    p.add_argument("--i-have-read-the-terms", action="store_true",
                   help="Confirm you have visited the portal and read the download terms. Required.")
    p.add_argument("--contact-email", metavar="EMAIL",
                   help="Sent in the User-Agent so the provider can reach you. Strongly encouraged.")
    p.add_argument("--stages", default="1,2,3,4,5",
                   help="Comma-separated stages to run (default: 1,2,3,4,5).")
    p.add_argument("--periods", default="1,2,3,4",
                   help="Comma-separated period ids (default: 1,2,3,4).")
    p.add_argument("--limit-municipalities", type=int, metavar="N",
                   help="Only process the first N municipality codes.")
    p.add_argument("--municipalities", metavar="CODES",
                   help="Comma-separated municipality codes to process instead of all of them.")
    p.add_argument("--dry-run", action="store_true",
                   help="Resolve the work list and print counts without downloading.")
    p.add_argument("--column-names", choices=["english", "czech"], default="english",
                   help="Output column naming (default: english).")
    p.add_argument("--data-dir", type=Path, default=Path("data"), help="Root output directory.")
    p.add_argument("--raw-dir", type=Path, help="ZIP cache directory (default: <data-dir>/raw/zip).")
    p.add_argument("--refresh", action="store_true", help="Re-download ZIPs even if cached.")
    p.add_argument("--clean-raw", action="store_true",
                   help="Delete the ZIP cache after a successful build.")
    p.add_argument("--verify-mirror", choices=["off", "sample", "full"], default="sample",
                   help="Cross-check flows against the mirrored inbound files (default: sample).")
    p.add_argument("--proxy", metavar="URL_OR_FILE",
                   help="Proxy configuration. Pass a proxy URL directly for single-proxy setups "
                        "(common in restricted HPC environments), or a Python hook file exporting "
                        "get_proxy(muni_code, period_id, attempt) for custom rotation logic.")
    p.add_argument("--request-delay", type=float, default=0.2, help="Seconds between requests.")
    p.add_argument("--fail-fast", action="store_true", help="Abort on the first failed download.")
    p.add_argument("-v", "--verbose", action="store_true", help="Debug logging.")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    if not args.i_have_read_the_terms:
        print(TERMS_TEXT)
        print(f"Portal: {PORTAL}")
        print(
            "\nOnce you have read them, a small first run looks like this:\n"
            "\n"
            "  uv run download_cz_mobility.py --i-have-read-the-terms \\\n"
            "      --contact-email you@example.org \\\n"
            "      --municipalities 537501,554782 --periods 4\n"
            "\n"
            "Preview a full run without downloading:  --dry-run\n"
            "All options:                             --help\n"
        )
        log.error("Refusing to run without --i-have-read-the-terms")
        return 2

    if not args.contact_email:
        log.warning(
            "No --contact-email given. Running an identifiable User-Agent is basic courtesy "
            "for a public-sector portal, and the provider may need to reach you about volume."
        )

    stages = {int(s) for s in args.stages.split(",") if s.strip()}
    periods = [int(s) for s in args.periods.split(",") if s.strip()]
    for p in periods:
        if p not in PERIODS:
            log.error("Unknown period %s (valid: %s)", p, sorted(PERIODS))
            return 2

    data_dir: Path = args.data_dir
    ref_dir = data_dir / "reference"
    processed = data_dir / "processed"
    raw_dir: Path = args.raw_dir or (data_dir / "raw" / "zip")
    manifest = data_dir / "raw" / "manifest.csv"

    fetcher = Fetcher(args.contact_email, delay=args.request_delay,
                      proxy_provider=load_proxy_provider(args.proxy) if args.proxy else None)

    if 1 in stages:
        stage1_municipalities(fetcher, ref_dir)

    codes: list[str] = []
    if stages & {2, 3, 4, 5}:
        codes = load_municipality_codes(ref_dir)
        if args.municipalities:
            wanted = [c.strip() for c in args.municipalities.split(",") if c.strip()]
            unknown = sorted(set(wanted) - set(codes))
            if unknown:
                log.error("Unknown municipality codes: %s", unknown)
                return 2
            codes = [c for c in codes if c in set(wanted)]
        if args.limit_municipalities:
            codes = codes[: args.limit_municipalities]

    if args.dry_run:
        log.info("DRY RUN - nothing will be downloaded")
        log.info("  municipalities : %d", len(codes))
        log.info("  periods        : %s", periods)
        log.info("  ZIP requests   : %d", len(codes) * len(periods))
        log.info("  ArcGIS layers  : %d", len(ARCGIS_SEASONS) * len(ARCGIS_TYPES) if 2 in stages else 0)
        log.info("  raw cache      : %s", raw_dir)
        return 0

    if 2 in stages:
        stage2_arcgis_flows(fetcher, ref_dir, processed / "arcgis_flows")

    if 3 in stages:
        stage3_harvest(fetcher, codes, periods, raw_dir, manifest, args.refresh, args.fail_fast)

    if 4 in stages:
        stage4_build(codes, periods, raw_dir, processed, args.column_names)

    ok = True
    if 5 in stages:
        ok = stage5_qa(codes, periods, raw_dir, processed, ref_dir, manifest,
                       args.column_names, args.verify_mirror, data_dir / "qa_report.md")

    if args.clean_raw:
        if 5 not in stages:
            log.warning(
                "--clean-raw ignored: stage 5 did not run, so the build is unverified. "
                "Keeping the ZIP cache at %s", raw_dir
            )
        elif not ok:
            log.warning("QA failed - keeping the ZIP cache at %s", raw_dir)
        else:
            shutil.rmtree(raw_dir, ignore_errors=True)
            log.info("Removed the ZIP cache at %s", raw_dir)

    log.info("Done.")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log.warning("Interrupted. Cached ZIPs are intact - re-run to resume.")
        sys.exit(130)
    except RuntimeError as exc:
        # Expected, actionable failures (missing prerequisites, upstream errors).
        # Anything else keeps its traceback, because it is a bug worth reporting.
        log.error("%s", exc)
        sys.exit(1)
