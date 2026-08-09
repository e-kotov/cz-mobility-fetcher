"""PartitionedWriter round-trips and the QA checks."""

from __future__ import annotations

import pandas as pd
import pytest


class TestPartitionedWriter:
    def test_round_trip_preserves_values_and_types(self, mod, tmp_path, vyjizdka_row):
        schema = mod.schema_for(mod.FLOWS_COLUMNS, "english")
        w = mod.PartitionedWriter(tmp_path / "flows", "flows", schema)
        w.add(4, mod.build_rows([vyjizdka_row], mod.FLOWS_COLUMNS, 4, "english", "flows"))
        w.close()

        df = pd.read_parquet(tmp_path / "flows")
        assert len(df) == 1
        assert df.iloc[0]["persons"] == 2355.5
        assert df.iloc[0]["period_id"] == 4
        assert str(df.dtypes["period_id"]) == "int8"
        assert str(df.dtypes["trip_type"]) == "int8"

    def test_one_file_per_period_each_self_describing(self, mod, tmp_path, vyjizdka_row):
        schema = mod.schema_for(mod.FLOWS_COLUMNS, "english")
        w = mod.PartitionedWriter(tmp_path / "flows", "flows", schema)
        for period in (1, 4):
            w.add(period, mod.build_rows([vyjizdka_row], mod.FLOWS_COLUMNS, period,
                                         "english", "flows"))
        w.close()

        files = sorted(p.name for p in (tmp_path / "flows").glob("*.parquet"))
        assert files == ["flows-period-1.parquet", "flows-period-4.parquet"]
        # Not hive-partitioned: period_id survives inside each file on its own.
        one = pd.read_parquet(tmp_path / "flows" / "flows-period-1.parquet")
        assert one.iloc[0]["period_id"] == 1

    def test_batching_across_flushes_keeps_every_row(self, mod, tmp_path, vyjizdka_row):
        schema = mod.schema_for(mod.FLOWS_COLUMNS, "english")
        w = mod.PartitionedWriter(tmp_path / "flows", "flows", schema, batch_rows=10)
        rows = mod.build_rows([vyjizdka_row] * 25, mod.FLOWS_COLUMNS, 4, "english", "flows")
        for r in rows:
            w.add(4, [r])
        w.close()
        assert len(pd.read_parquet(tmp_path / "flows")) == 25
        assert w.counts[4] == 25

    def test_suppressed_values_stay_null_through_parquet(self, mod, tmp_path,
                                                         suppressed_vyjizdka_row):
        schema = mod.schema_for(mod.FLOWS_COLUMNS, "english")
        w = mod.PartitionedWriter(tmp_path / "flows", "flows", schema)
        w.add(4, mod.build_rows([suppressed_vyjizdka_row], mod.FLOWS_COLUMNS, 4,
                                "english", "flows"))
        w.close()
        df = pd.read_parquet(tmp_path / "flows")
        assert pd.isna(df.iloc[0]["persons"])   # null, never 0
        assert bool(df.iloc[0]["suppressed"]) is True

    def test_add_nothing_writes_nothing(self, mod, tmp_path):
        schema = mod.schema_for(mod.FLOWS_COLUMNS, "english")
        w = mod.PartitionedWriter(tmp_path / "flows", "flows", schema)
        w.add(4, [])
        w.close()
        assert not (tmp_path / "flows").exists() or not list((tmp_path / "flows").glob("*.parquet"))


class TestQaReport:
    def test_passes_when_all_hard_checks_pass(self, mod):
        r = mod.QaReport()
        r.hard("a", True, "fine")
        r.soft("b", "info")
        assert r.hard_ok is True
        assert "Overall: **PASS**" in r.render()

    def test_one_hard_failure_fails_the_run(self, mod):
        r = mod.QaReport()
        r.hard("a", True, "fine")
        r.hard("b", False, "broken")
        assert r.hard_ok is False
        assert "Overall: **FAIL**" in r.render()

    def test_soft_failures_never_fail_the_run(self, mod):
        r = mod.QaReport()
        r.soft("anything", "even alarming")
        assert r.hard_ok is True

    def test_render_puts_the_verdict_first(self, mod):
        r = mod.QaReport()
        r.hard("a", True, "fine")
        lines = r.render().splitlines()
        assert lines[0] == "# QA report"
        assert lines[1].startswith("Overall:")


class TestSeriesAgree:
    def test_two_missing_agree(self, mod):
        a = pd.Series([float("nan"), 1.0])
        b = pd.Series([float("nan"), 1.0])
        assert mod.series_agree(a, b).tolist() == [True, True]

    def test_missing_vs_present_disagree(self, mod):
        a = pd.Series([float("nan"), 1.0])
        b = pd.Series([0.0, 1.0])
        assert mod.series_agree(a, b).tolist() == [False, True]

    def test_different_values_disagree(self, mod):
        a = pd.Series([1.0])
        b = pd.Series([2.0])
        assert mod.series_agree(a, b).tolist() == [False]


class TestHourlyTotalsCheck:
    def _frame(self, mod, rows):
        return pd.DataFrame(rows)

    def _row(self, total, parts, d2):
        cols = ["present_residents", "present_commuters_work_school",
                "present_commuters_services_intensive", "present_commuters_services_occasional",
                "present_overnight_visitors", "present_visitors", "present_unclassified"]
        row = dict(zip(cols, parts, strict=True))
        row["present_total"] = total
        row["present_second_home_subset"] = d2
        row["municipality_code"] = "537501"
        row["period_id"] = 4
        return row

    def test_passes_when_d2_is_excluded(self, mod):
        # components sum exactly to the total; D2 sits on top as a subset
        rows = [self._row(100.0, [50, 20, 10, 10, 5, 3, 2], 8.0) for _ in range(168)]
        r = mod.QaReport()
        mod.check_hourly_totals(r, self._frame(mod, rows))
        assert r.hard_ok is True

    def test_fails_when_totals_include_d2(self, mod):
        """If upstream ever started adding D2 into the total, this must trip."""
        rows = [self._row(108.0, [50, 20, 10, 10, 5, 3, 2], 8.0) for _ in range(168)]
        r = mod.QaReport()
        mod.check_hourly_totals(r, self._frame(mod, rows))
        assert r.hard_ok is False

    def test_empty_table_fails_loudly(self, mod):
        r = mod.QaReport()
        mod.check_hourly_totals(r, pd.DataFrame())
        assert r.hard_ok is False


class TestFlowIntegrityCheck:
    def _stats(self, mod, **kw):
        st = mod.FlowStats()
        for k, v in kw.items():
            setattr(st, k, v)
        return st

    def test_clean_stats_pass(self, mod):
        st = self._stats(mod, n_rows=10, codes={"537501", "554782"}, trip_types={1, 2, 6})
        r = mod.QaReport()
        mod.check_flow_integrity(r, st, {"537501", "554782"})
        assert r.hard_ok is True

    def test_self_loops_fail(self, mod):
        st = self._stats(mod, n_rows=10, self_loops=3, codes={"537501"}, trip_types={1})
        r = mod.QaReport()
        mod.check_flow_integrity(r, st, {"537501"})
        assert r.hard_ok is False

    def test_unknown_code_fails(self, mod):
        st = self._stats(mod, n_rows=10, codes={"537501", "000000"}, trip_types={1})
        r = mod.QaReport()
        mod.check_flow_integrity(r, st, {"537501"})
        assert r.hard_ok is False
        assert "000000" in r.render()

    def test_out_of_range_trip_type_fails(self, mod):
        st = self._stats(mod, n_rows=10, codes={"537501"}, trip_types={1, 7})
        r = mod.QaReport()
        mod.check_flow_integrity(r, st, {"537501"})
        assert r.hard_ok is False

    def test_empty_flows_does_not_divide_by_zero(self, mod):
        r = mod.QaReport()
        mod.check_flow_integrity(r, self._stats(mod), set())
        assert "empty" in r.render()


class TestCoverageCheck:
    def test_lists_failed_downloads(self, mod, tmp_path):
        manifest = tmp_path / "manifest.csv"
        pd.DataFrame([
            {"municipality_code": "537501", "period_id": 4, "status": "downloaded"},
            {"municipality_code": "554782", "period_id": 4, "status": "empty_zip"},
        ]).to_csv(manifest, index=False)
        r = mod.QaReport()
        mod.check_coverage(r, manifest)
        out = r.render()
        assert "1 of 2 municipality-periods retrieved" in out
        assert "## Failed downloads" in out
        assert "554782" in out

    def test_silent_when_everything_succeeded(self, mod, tmp_path):
        manifest = tmp_path / "manifest.csv"
        pd.DataFrame([
            {"municipality_code": "537501", "period_id": 4, "status": "cached"},
        ]).to_csv(manifest, index=False)
        r = mod.QaReport()
        mod.check_coverage(r, manifest)
        assert "## Failed downloads" not in r.render()

    def test_missing_manifest_is_not_an_error(self, mod, tmp_path):
        r = mod.QaReport()
        mod.check_coverage(r, tmp_path / "nope.csv")
        assert r.hard_ok is True


class TestCli:
    def test_terms_gate_blocks_by_default(self, mod, capsys):
        assert mod.main([]) == 2
        out = capsys.readouterr().out
        assert "--i-have-read-the-terms" in out
        assert "osr@mvcr.cz" in out
        assert "--help" in out

    def test_rejects_unknown_period(self, mod):
        assert mod.main(["--i-have-read-the-terms", "--periods", "9"]) == 2

    @pytest.mark.parametrize("flag,attr,expected", [
        ([], "column_names", "english"),
        (["--column-names", "czech"], "column_names", "czech"),
        ([], "verify_mirror", "sample"),
        ([], "request_delay", 0.2),
    ])
    def test_defaults(self, mod, flag, attr, expected):
        args = mod.parse_args(["--i-have-read-the-terms", *flag])
        assert getattr(args, attr) == expected
