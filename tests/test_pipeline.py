"""Pipeline logic driven by synthetic ZIPs - no network, no portal.

Covers stage4_build, scan_flows, the mirror verification and the download
validation path, which the parsing-level tests do not reach.
"""

from __future__ import annotations

import zipfile

import pandas as pd
import pytest

BYDLICI_HEADER = (
    "obec;kod;obdobi;rezidenti;nevyjizdejici;vyjizdejici_obcasne;"
    "vyjizdejici_intenzivne;vyjizdejici_prace;bez_sim;druhe_bydleni;nocujici;navstevnici"
)
DENNI_HEADER = (
    "obec;kod;obdobi;casovy_interval_den;casovy_interval_cas;pritomni_celkem;rezidenti;"
    "dojizdejici_prace;dojizdejici_intenzivne;dojizdejici_obcasne;nocujici;navstevnici;"
    "tranzitujici;druhe_bydleni"
)
FLOW_HEADER = "obec_zdroj;kod_zdroj;obec_cil;kod_cil;obdobi;typ_cesty;pocet_osob;pocet_osob_pd"

DAYS = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]


def make_zip(raw_dir, code, period, *, outflows, inflows=None, name="Town",
             bydlici_total="1000", full_hourly=True):
    """Write a portal-shaped ZIP. `outflows`/`inflows` are (other_code, typ, persons, pd)."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    label = "zima 2022/2023"

    bydlici = f"﻿{BYDLICI_HEADER}\n{name};{code};\"{label}\";{bydlici_total};100;50;200;300;350;20;30;40\n"

    hourly = [DENNI_HEADER]
    days = DAYS if full_hourly else DAYS[:1]
    hours = range(24) if full_hourly else range(1)
    for day in days:
        for h in hours:
            # components sum exactly to the total; D2 is a subset sitting outside it
            hourly.append(
                f"{name};{code};\"{label}\";{day};\"{h:02d}:00 - {h + 1:02d}:00\";"
                "100;50;20;10;10;5;3;2;8"
            )

    def flow_rows(rows, outbound):
        out = [FLOW_HEADER]
        for other, typ, persons, pers_pd in rows:
            src, dst = (code, other) if outbound else (other, code)
            out.append(f"{name};{src};Other;{dst};\"{label}\";{typ};{persons};{pers_pd}")
        return "\n".join(out) + "\n"

    path = raw_dir / f"{code}_period{period}.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{code}_bydlici.csv", bydlici)
        zf.writestr(f"{code}_denni_chod.csv", "\n".join(hourly) + "\n")
        zf.writestr(f"{code}_vyjizdka.csv", flow_rows(outflows, True))
        zf.writestr(f"{code}_dojizdka.csv", flow_rows(inflows or [], False))
    return path


@pytest.fixture
def built(mod, tmp_path):
    """Two municipalities, A=537501 and B=554782, whose flows mirror each other.

    The "other municipality" in each tuple is relative to whose file it is, so the
    same A->B relation is spelled differently in A's outbound and B's inbound file.
    """
    raw = tmp_path / "raw"
    a_out = [("554782", "1", "100.5", "80.1"), ("554782", "2", "", "")]   # A -> B
    b_in = [("537501", "1", "100.5", "80.1"), ("537501", "2", "", "")]    # same, seen from B
    b_out = [("537501", "1", "55.0", "40.0")]                             # B -> A
    a_in = [("554782", "1", "55.0", "40.0")]                              # same, seen from A
    make_zip(raw, "537501", 4, outflows=a_out, inflows=a_in)
    make_zip(raw, "554782", 4, outflows=b_out, inflows=b_in)
    processed = tmp_path / "processed"
    counts = mod.stage4_build(["537501", "554782"], [4], raw, processed, "english")
    return raw, processed, counts


class TestStage4Build:
    def test_row_counts_per_table(self, built):
        _, _, counts = built
        assert sum(counts["residents"].values()) == 2
        assert sum(counts["hourly_presence"].values()) == 2 * 168   # 24h x 7d each
        assert sum(counts["flows"].values()) == 3                   # 2 + 1 outbound rows

    def test_only_outbound_is_ingested(self, built):
        """flows must come from _vyjizdka only; ingesting _dojizdka too would double."""
        _, processed, _ = built
        df = pd.read_parquet(processed / "flows")
        assert len(df) == 3
        assert not df.duplicated(
            subset=["origin_code", "destination_code", "period_id", "trip_type"]).any()

    def test_suppressed_flow_is_null_and_flagged(self, built):
        _, processed, _ = built
        df = pd.read_parquet(processed / "flows")
        sup = df[df.suppressed]
        assert len(sup) == 1
        assert pd.isna(sup.iloc[0]["persons"])

    def test_hourly_is_168_rows_per_municipality(self, built):
        _, processed, _ = built
        df = pd.read_parquet(processed / "hourly_presence")
        per = df.groupby(["municipality_code", "period_id"]).size()
        assert set(per) == {168}

    def test_bom_stripped_from_residents(self, built):
        _, processed, _ = built
        df = pd.read_parquet(processed / "residents")
        assert "municipality_code" in df.columns
        assert not any(c.startswith("﻿") for c in df.columns)

    def test_missing_zip_is_skipped_not_fatal(self, mod, tmp_path):
        raw = tmp_path / "raw"
        make_zip(raw, "537501", 4, outflows=[("554782", "1", "10", "5")])
        counts = mod.stage4_build(["537501", "999999"], [4], raw, tmp_path / "p", "english")
        assert sum(counts["residents"].values()) == 1

    def test_corrupt_zip_is_reported_not_fatal(self, mod, tmp_path):
        raw = tmp_path / "raw"
        make_zip(raw, "537501", 4, outflows=[("554782", "1", "10", "5")])
        bad = make_zip(raw, "554782", 4, outflows=[("537501", "1", "10", "5")])
        bad.write_bytes(bad.read_bytes()[:120])          # truncate
        counts = mod.stage4_build(["537501", "554782"], [4], raw, tmp_path / "p", "english")
        assert sum(counts["residents"].values()) == 1    # the good one still lands


class TestScanFlows:
    def test_aggregates(self, mod, built):
        _, processed, _ = built
        st = mod.scan_flows(processed)
        assert st.n_rows == 3
        assert st.n_suppressed == 1
        assert st.self_loops == 0
        assert st.codes == {"537501", "554782"}
        assert st.trip_types == {1, 2}

    def test_t1_sums_exclude_suppressed(self, mod, built):
        _, processed, _ = built
        st = mod.scan_flows(processed)
        assert st.t1_sums[("537501", 4)] == 100.5
        assert st.t1_sums[("554782", 4)] == 55.0

    def test_detects_self_loops(self, mod, tmp_path):
        raw = tmp_path / "raw"
        make_zip(raw, "537501", 4, outflows=[("537501", "1", "10", "5")])   # A -> A
        processed = tmp_path / "processed"
        mod.stage4_build(["537501"], [4], raw, processed, "english")
        assert mod.scan_flows(processed).self_loops == 1


class TestReadInboundMirror:
    def test_reads_dojizdka_rows(self, mod, built):
        raw, _, _ = built
        rows = mod.read_inbound_mirror(raw, ["537501"], [4])
        assert len(rows) == 1
        assert rows[0]["origin_code"] == "554782"
        assert rows[0]["destination_code"] == "537501"
        assert rows[0]["persons_in"] == 55.0

    def test_missing_zip_is_skipped(self, mod, built):
        raw, _, _ = built
        assert mod.read_inbound_mirror(raw, ["999999"], [4]) == []

    def test_suppressed_inbound_is_none(self, mod, tmp_path):
        raw = tmp_path / "raw"
        make_zip(raw, "537501", 4, outflows=[], inflows=[("554782", "3", "", "")])
        rows = mod.read_inbound_mirror(raw, ["537501"], [4])
        assert rows[0]["persons_in"] is None


class TestCheckMirror:
    def test_passes_when_the_two_sides_agree(self, mod, built):
        raw, processed, _ = built
        r = mod.QaReport()
        mod.check_mirror(r, ["537501", "554782"], [4], raw, processed, "full")
        assert r.hard_ok is True
        assert "0 disagreements" in r.render()

    def test_detects_a_value_disagreement(self, mod, tmp_path):
        """The check must bite - this is the scenario the NaN bug silently broke."""
        raw = tmp_path / "raw"
        make_zip(raw, "537501", 4, outflows=[("554782", "1", "100.5", "80.1")],
                 inflows=[("554782", "1", "55.0", "40.0")])
        # B's inbound disagrees with A's outbound for the same A->B pair
        make_zip(raw, "554782", 4, outflows=[("537501", "1", "55.0", "40.0")],
                 inflows=[("537501", "1", "999.9", "80.1")])
        processed = tmp_path / "processed"
        mod.stage4_build(["537501", "554782"], [4], raw, processed, "english")
        r = mod.QaReport()
        mod.check_mirror(r, ["537501", "554782"], [4], raw, processed, "full")
        assert r.hard_ok is False
        assert "1 disagreements" in r.render()

    def test_suppressed_on_both_sides_counts_as_agreement(self, mod, tmp_path):
        """Null vs NaN must not be reported as a mismatch."""
        raw = tmp_path / "raw"
        make_zip(raw, "537501", 4, outflows=[("554782", "2", "", "")])
        make_zip(raw, "554782", 4, outflows=[], inflows=[("537501", "2", "", "")])
        processed = tmp_path / "processed"
        mod.stage4_build(["537501", "554782"], [4], raw, processed, "english")
        r = mod.QaReport()
        mod.check_mirror(r, ["537501", "554782"], [4], raw, processed, "full")
        assert r.hard_ok is True

    def test_no_inbound_files_is_soft(self, mod, built):
        raw, processed, _ = built
        r = mod.QaReport()
        mod.check_mirror(r, ["999999"], [4], raw, processed, "full")
        assert r.hard_ok is True
        assert "no inbound files" in r.render()


class TestResidentsReconciliation:
    def _residents(self, total, parts):
        cols = ["residents_no_commute", "residents_commute_services_occasional",
                "residents_commute_services_intensive", "residents_commute_work_school",
                "residents_no_sim"]
        row = dict(zip(cols, parts, strict=True))
        row.update(residents_total=total, municipality_code="537501", period_id=4)
        return pd.DataFrame([row])

    def test_reports_but_never_fails(self, mod):
        r = mod.QaReport()
        mod.check_residents_reconciliation(r, self._residents(1000.0, [100, 50, 200, 300, 350]), {})
        assert r.hard_ok is True
        assert "residents_total vs sum(D-H)" in r.render()

    def test_compares_t1_against_flow_sums(self, mod):
        r = mod.QaReport()
        mod.check_residents_reconciliation(
            r, self._residents(1000.0, [100, 50, 200, 300, 350]), {("537501", 4): 300.0})
        assert "residents_commute_work_school vs sum" in r.render()

    def test_empty_table_is_a_no_op(self, mod):
        r = mod.QaReport()
        mod.check_residents_reconciliation(r, pd.DataFrame(), {})
        assert r.hard_ok is True


class StubFetcher:
    def __init__(self, headers, body):
        self._headers, self._body = headers, body
        self.calls = 0

    def get(self, url, **kw):
        self.calls += 1
        return self._headers, self._body


class TestHarvestOne:
    def _good_zip(self, code):
        import io
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(f"{code}_bydlici.csv", "a;b\n1;2\n")
            zf.writestr(f"{code}_denni_chod.csv", "a;b\n1;2\n")
        return buf.getvalue()

    def test_downloads_and_leaves_no_partial(self, mod, tmp_path):
        payload = self._good_zip("537501")
        f = StubFetcher({"Content-Type": "application/zip"}, payload)
        res = mod.harvest_one(f, "537501", 4, tmp_path, refresh=False)
        assert res.status == "downloaded"
        assert (tmp_path / "537501_period4.zip").read_bytes() == payload
        assert not list(tmp_path.glob("*.part"))

    def test_interrupted_write_leaves_no_file_at_the_final_path(self, mod, tmp_path,
                                                                monkeypatch):
        """The point of the .part + rename dance.

        A truncated file at the final path would be treated as a valid cache hit
        forever, because the resume check only tests existence.
        """
        from pathlib import Path

        real_write = Path.write_bytes

        def die_midway(self, data):
            real_write(self, data[: len(data) // 2])
            raise OSError("interrupted")

        monkeypatch.setattr(Path, "write_bytes", die_midway)
        f = StubFetcher({"Content-Type": "application/zip"}, self._good_zip("537501"))
        with pytest.raises(OSError):
            mod.harvest_one(f, "537501", 4, tmp_path, refresh=False)
        assert not (tmp_path / "537501_period4.zip").exists()

    def test_second_call_uses_the_cache(self, mod, tmp_path):
        f = StubFetcher({"Content-Type": "application/zip"}, self._good_zip("537501"))
        mod.harvest_one(f, "537501", 4, tmp_path, refresh=False)
        res = mod.harvest_one(f, "537501", 4, tmp_path, refresh=False)
        assert res.status == "cached"
        assert f.calls == 1                          # no second request

    def test_refresh_forces_a_new_request(self, mod, tmp_path):
        f = StubFetcher({"Content-Type": "application/zip"}, self._good_zip("537501"))
        mod.harvest_one(f, "537501", 4, tmp_path, refresh=False)
        mod.harvest_one(f, "537501", 4, tmp_path, refresh=True)
        assert f.calls == 2

    def test_unknown_city_zip_is_rejected_and_not_written(self, mod, tmp_path):
        """HTTP 200 + valid ZIP, but the members lack the code prefix."""
        import io
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("_bydlici.csv", "")
            zf.writestr("_denni_chod.csv", "")
        f = StubFetcher({"Content-Type": "application/zip"}, buf.getvalue())
        res = mod.harvest_one(f, "999999", 4, tmp_path, refresh=False)
        assert res.status == "empty_zip"
        assert not list(tmp_path.glob("*.zip"))

    def test_html_response_is_rejected(self, mod, tmp_path):
        f = StubFetcher({"Content-Type": "text/html"}, b"<html>nope</html>")
        res = mod.harvest_one(f, "537501", 4, tmp_path, refresh=False)
        assert res.status == "not_zip"
        assert not list(tmp_path.glob("*.zip"))

    def test_records_sha256_for_the_manifest(self, mod, tmp_path):
        import hashlib
        payload = self._good_zip("537501")
        f = StubFetcher({"Content-Type": "application/zip"}, payload)
        res = mod.harvest_one(f, "537501", 4, tmp_path, refresh=False)
        assert res.sha256 == hashlib.sha256(payload).hexdigest()


class TestProxyConfiguration:
    def _proxy_handler(self, fetcher):
        import urllib.request
        for h in fetcher.opener.handlers:
            if isinstance(h, urllib.request.ProxyHandler):
                return h
        return None

    def test_explicit_proxy_is_installed(self, mod):
        provider = mod.load_proxy_provider("http://proxy.example.org:3128")
        f = mod.Fetcher(None, proxy_provider=provider)
        h = self._proxy_handler(f)
        assert h.proxies["https"] == "http://proxy.example.org:3128"

    def _proxies_used(self, mod, monkeypatch, provider, **request):
        """Run one request without network access and return the proxies it would use."""
        import io
        import urllib.request
        seen = []

        def fake_open(opener, url, *args, **kwargs):
            seen.extend(h.proxies for h in opener.handlers if isinstance(h, urllib.request.ProxyHandler))
            resp = io.BytesIO(b"{}")
            resp.headers = {}
            return resp

        for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
                    "ALL_PROXY", "all_proxy"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)
        mod.Fetcher(None, delay=0, proxy_provider=provider).get("https://example.org", **request)
        return [p["https"] for p in seen]

    def test_static_proxy_covers_requests_without_a_municipality(self, mod, monkeypatch):
        """The municipality list and the portal page are fetched before any download."""
        provider = mod.load_proxy_provider("http://proxy.example.org:3128")
        assert self._proxies_used(mod, monkeypatch, provider) == ["http://proxy.example.org:3128"]

    def test_hook_is_only_asked_about_downloads(self, mod, monkeypatch):
        def hook(muni_code, period_id, attempt):
            return f"http://proxy-{muni_code}-{period_id}.example.org"

        assert self._proxies_used(mod, monkeypatch, hook) == []
        assert self._proxies_used(mod, monkeypatch, hook, muni_code="537501", period_id=4) == [
            "http://proxy-537501-4.example.org"]

    def test_env_proxy_is_honoured_when_no_flag(self, mod, monkeypatch):
        monkeypatch.setenv("HTTPS_PROXY", "http://institution.example.org:8080")
        h = self._proxy_handler(mod.Fetcher(None))
        assert h.proxies.get("https") == "http://institution.example.org:8080"

    def test_no_proxy_by_default(self, mod, monkeypatch):
        for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
                    "ALL_PROXY", "all_proxy"):
            monkeypatch.delenv(var, raising=False)
        # urllib registers no ProxyHandler at all when there is nothing to proxy.
        assert self._proxy_handler(mod.Fetcher(None)) is None
