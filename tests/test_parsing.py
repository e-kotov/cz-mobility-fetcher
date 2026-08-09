"""Parsing helpers - the layer where upstream quirks are absorbed."""

from __future__ import annotations

import pytest


class TestParseNumber:
    def test_plain_decimal(self, mod):
        assert mod.parse_number("13636.5") == 13636.5

    def test_integer(self, mod):
        assert mod.parse_number("1992") == 1992.0

    @pytest.mark.parametrize("raw", ["", "   ", None])
    def test_blank_is_missing_not_zero(self, mod, raw):
        # Suppression below the threshold of 7 must never become a real zero.
        assert mod.parse_number(raw) is None

    def test_xx_marker_is_missing(self, mod):
        # "xx" is how the ArcGIS Po_Pa string field spells suppression.
        assert mod.parse_number("xx") is None
        assert mod.parse_number("XX") is None

    def test_quoted_and_padded(self, mod):
        assert mod.parse_number("  42.5  ") == 42.5

    def test_zero_stays_zero(self, mod):
        # denni_chod writes small categories as 0; that is a value, not a blank.
        assert mod.parse_number("0") == 0.0

    def test_unparseable_is_missing(self, mod):
        assert mod.parse_number("n/a") is None



class TestParseHour:
    @pytest.mark.parametrize("raw,expected", [
        ("00:00 - 01:00", 0),
        ("07:00 - 08:00", 7),
        ("23:00 - 24:00", 23),
        ('"13:00 - 14:00"', 13),
        ("  09:00 - 10:00  ", 9),
    ])
    def test_extracts_start_hour(self, mod, raw, expected):
        assert mod.parse_hour(raw) == expected

    def test_unparseable_is_none(self, mod):
        assert mod.parse_hour("not a time") is None
        assert mod.parse_hour("") is None


class TestDayMapping:
    def test_all_seven_czech_days_present(self, mod):
        assert sorted(mod.DAYS_CS.values()) == [1, 2, 3, 4, 5, 6, 7]

    def test_monday_is_one(self, mod):
        assert mod.DAYS_CS["pondělí"] == 1
        assert mod.DAYS_CS["neděle"] == 7


class TestTripTypes:
    def test_six_types_matching_the_methodology(self, mod):
        # Methodology section 7.2: 1=T1, 2=T2, 3=T3, 4=D2, 5=PN, 6=N.
        assert set(mod.TRIP_TYPE_LABELS) == {1, 2, 3, 4, 5, 6}
        assert mod.TRIP_TYPE_LABELS[1] == "t1_work"
        assert mod.TRIP_TYPE_LABELS[4] == "d2_second_home"
        assert mod.TRIP_TYPE_LABELS[6] == "n_visitor"

    def test_periods_cover_four_seasons(self, mod):
        assert set(mod.PERIODS) == {1, 2, 3, 4}
        assert mod.PERIODS[1].startswith("podzim")
        assert mod.PERIODS[4].startswith("zima")

