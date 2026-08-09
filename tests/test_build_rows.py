"""Mapping source CSV rows onto the output schema, in both naming styles."""

from __future__ import annotations

import pytest


class TestResidents:
    def test_english_names_and_values(self, mod, bydlici_row):
        [row] = mod.build_rows([bydlici_row], mod.RESIDENTS_COLUMNS, 4, "english", "residents")
        assert row["municipality_code"] == "537501"
        assert row["residents_total"] == 13636.5
        assert row["residents_commute_work_school"] == 4363.1
        assert row["period_id"] == 4
        assert row["period_label"] == "zima 2022/2023"

    def test_inbound_prefix_marks_the_direction_trap(self, mod, bydlici_row):
        """Columns I-K count residents of OTHER municipalities."""
        [row] = mod.build_rows([bydlici_row], mod.RESIDENTS_COLUMNS, 4, "english", "residents")
        assert row["inbound_second_home_users"] == 404.5
        assert row["inbound_overnight_visitors"] == 1656.3
        assert row["inbound_visitors"] == 3281.8

    def test_czech_names_same_values(self, mod, bydlici_row):
        [en] = mod.build_rows([bydlici_row], mod.RESIDENTS_COLUMNS, 4, "english", "residents")
        [cz] = mod.build_rows([bydlici_row], mod.RESIDENTS_COLUMNS, 4, "czech", "residents")
        assert cz["rezidenti"] == en["residents_total"]
        assert cz["druhe_bydleni"] == en["inbound_second_home_users"]
        assert cz["kod"] == en["municipality_code"]

    def test_czech_mode_keeps_derived_columns_in_english(self, mod, bydlici_row):
        # period_id has no source equivalent, so it has no Czech name to fall back on.
        [cz] = mod.build_rows([bydlici_row], mod.RESIDENTS_COLUMNS, 4, "czech", "residents")
        assert cz["period_id"] == 4

    def test_blank_becomes_none_not_zero(self, mod, bydlici_row):
        row = {**bydlici_row, "nevyjizdejici": ""}
        [out] = mod.build_rows([row], mod.RESIDENTS_COLUMNS, 1, "english", "residents")
        assert out["residents_no_commute"] is None


class TestHourly:
    def test_day_and_hour_are_derived(self, mod, denni_chod_row):
        [row] = mod.build_rows([denni_chod_row], mod.HOURLY_COLUMNS, 4, "english", "hourly")
        assert row["day_of_week"] == "pondělí"
        assert row["day_of_week_num"] == 1
        assert row["hour_label"] == "00:00 - 01:00"
        assert row["hour_of_day"] == 0

    def test_present_total_matches_the_portal(self, mod, denni_chod_row):
        [row] = mod.build_rows([denni_chod_row], mod.HOURLY_COLUMNS, 4, "english", "hourly")
        assert row["present_total"] == 11590.7

    def test_d2_is_carried_but_named_as_a_subset(self, mod, denni_chod_row):
        """The subset suffix is what stops someone summing it into the total."""
        [row] = mod.build_rows([denni_chod_row], mod.HOURLY_COLUMNS, 4, "english", "hourly")
        assert row["present_second_home_subset"] == 136.4
        assert "present_second_home_subset" not in mod.HOURLY_TOTAL_PARTS

    def test_components_sum_to_total(self, mod, denni_chod_row):
        [row] = mod.build_rows([denni_chod_row], mod.HOURLY_COLUMNS, 4, "english", "hourly")
        total = sum(row[c] for c in mod.HOURLY_TOTAL_PARTS)
        assert abs(total - row["present_total"]) / row["present_total"] < 0.001

    def test_adding_d2_breaks_the_total(self, mod, denni_chod_row):
        [row] = mod.build_rows([denni_chod_row], mod.HOURLY_COLUMNS, 4, "english", "hourly")
        inflated = sum(row[c] for c in mod.HOURLY_TOTAL_PARTS) + row["present_second_home_subset"]
        assert abs(inflated - row["present_total"]) / row["present_total"] > 0.01

    def test_unclassified_is_not_transit(self, mod, denni_chod_row):
        [row] = mod.build_rows([denni_chod_row], mod.HOURLY_COLUMNS, 4, "english", "hourly")
        assert row["present_unclassified"] == 12.5

    @pytest.mark.parametrize("day,num", [
        ("pondělí", 1), ("úterý", 2), ("středa", 3), ("čtvrtek", 4),
        ("pátek", 5), ("sobota", 6), ("neděle", 7),
    ])
    def test_every_weekday_maps(self, mod, denni_chod_row, day, num):
        row = {**denni_chod_row, "casovy_interval_den": day}
        [out] = mod.build_rows([row], mod.HOURLY_COLUMNS, 4, "english", "hourly")
        assert out["day_of_week_num"] == num


class TestFlows:
    def test_trip_type_and_label(self, mod, vyjizdka_row):
        [row] = mod.build_rows([vyjizdka_row], mod.FLOWS_COLUMNS, 4, "english", "flows")
        assert row["trip_type"] == 1
        assert row["trip_type_label"] == "work_school"
        assert row["origin_code"] == "537501"
        assert row["destination_code"] == "554782"

    def test_persons_and_workhours(self, mod, vyjizdka_row):
        [row] = mod.build_rows([vyjizdka_row], mod.FLOWS_COLUMNS, 4, "english", "flows")
        assert row["persons"] == 2355.5
        assert row["persons_workhours"] == 1839.7
        assert row["suppressed"] is False

    def test_suppressed_row_is_flagged_and_null(self, mod, suppressed_vyjizdka_row):
        [row] = mod.build_rows([suppressed_vyjizdka_row], mod.FLOWS_COLUMNS, 4, "english", "flows")
        assert row["persons"] is None
        assert row["suppressed"] is True

    @pytest.mark.parametrize("typ,label", [
        ("1", "work_school"), ("2", "services_intensive"), ("3", "services_occasional"),
        ("4", "second_home"), ("5", "overnight_visitor"), ("6", "visitor"),
    ])
    def test_all_six_trip_types(self, mod, vyjizdka_row, typ, label):
        row = {**vyjizdka_row, "typ_cesty": typ}
        [out] = mod.build_rows([row], mod.FLOWS_COLUMNS, 4, "english", "flows")
        assert out["trip_type"] == int(typ)
        assert out["trip_type_label"] == label

    def test_czech_style_uses_source_headers(self, mod, vyjizdka_row):
        [cz] = mod.build_rows([vyjizdka_row], mod.FLOWS_COLUMNS, 4, "czech", "flows")
        assert cz["kod_zdroj"] == "537501"
        assert cz["pocet_osob"] == 2355.5
        assert cz["typ_cesty"] == 1


class TestSchemas:
    @pytest.mark.parametrize("columns", ["RESIDENTS_COLUMNS", "HOURLY_COLUMNS", "FLOWS_COLUMNS"])
    def test_schema_field_names_match_built_rows(self, mod, columns, bydlici_row,
                                                 denni_chod_row, vyjizdka_row):
        cols = getattr(mod, columns)
        src, kind = {
            "RESIDENTS_COLUMNS": (bydlici_row, "residents"),
            "HOURLY_COLUMNS": (denni_chod_row, "hourly"),
            "FLOWS_COLUMNS": (vyjizdka_row, "flows"),
        }[columns]
        for style in ("english", "czech"):
            schema = mod.schema_for(cols, style)
            [row] = mod.build_rows([src], cols, 4, style, kind)
            assert list(row.keys()) == schema.names

    def test_no_duplicate_column_names(self, mod):
        for columns in (mod.RESIDENTS_COLUMNS, mod.HOURLY_COLUMNS, mod.FLOWS_COLUMNS):
            for style in ("english", "czech"):
                names = mod.schema_for(columns, style).names
                assert len(names) == len(set(names))
