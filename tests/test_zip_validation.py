"""ZIP validation and CSV extraction.

The portal returns HTTP 200 and a well-formed ZIP for unknown municipalities and
out-of-range periods, so response-level checks are worthless and content has to be
validated instead.
"""

from __future__ import annotations

import io
import zipfile


def _zip_with(names: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, payload in names.items():
            zf.writestr(name, payload)
    return buf.getvalue()


class TestZipIsValid:
    def test_accepts_properly_prefixed_archive(self, mod):
        payload = _zip_with({
            "537501_bydlici.csv": b"a;b\n1;2\n",
            "537501_denni_chod.csv": b"a;b\n1;2\n",
            "537501_vyjizdka.csv": b"a;b\n1;2\n",
            "537501_dojizdka.csv": b"a;b\n1;2\n",
        })
        assert mod.zip_is_valid(payload, "537501") is True

    def test_rejects_unknown_city_response(self, mod):
        """city=999999 returns a 785-byte ZIP whose members lack the code prefix."""
        payload = _zip_with({
            "_bydlici.csv": b"",
            "_denni_chod.csv": b"",
            "_vyjizdka.csv": b"",
            "_dojizdka.csv": b"",
        })
        assert mod.zip_is_valid(payload, "999999") is False

    def test_rejects_archive_for_a_different_municipality(self, mod):
        payload = _zip_with({
            "537501_bydlici.csv": b"", "537501_denni_chod.csv": b"",
        })
        assert mod.zip_is_valid(payload, "554782") is False

    def test_rejects_non_zip_bytes(self, mod):
        assert mod.zip_is_valid(b"<html>error</html>", "537501") is False

    def test_rejects_truncated_archive(self, mod):
        payload = _zip_with({"537501_bydlici.csv": b"x" * 5000,
                             "537501_denni_chod.csv": b"y" * 5000})
        assert mod.zip_is_valid(payload[: len(payload) // 2], "537501") is False

    def test_requires_both_expected_members(self, mod):
        payload = _zip_with({"537501_bydlici.csv": b""})  # denni_chod missing
        assert mod.zip_is_valid(payload, "537501") is False


class TestReadCsvFromZip:
    def test_strips_utf8_bom(self, mod):
        """_bydlici.csv carries a BOM; the other three do not. Without utf-8-sig
        the first column name becomes '﻿obec'."""
        content = "﻿obec;kod\nMilovice;537501\n".encode()
        payload = _zip_with({"537501_bydlici.csv": content})
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            rows = mod.read_csv_from_zip(zf, "537501_bydlici.csv")
        assert list(rows[0].keys()) == ["obec", "kod"]
        assert rows[0]["obec"] == "Milovice"

    def test_semicolon_delimited_with_diacritics(self, mod):
        content = "obec;kod\nŽelechovice nad Dřevnicí;500011\n".encode()
        payload = _zip_with({"500011_bydlici.csv": content})
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            rows = mod.read_csv_from_zip(zf, "500011_bydlici.csv")
        assert rows[0]["obec"] == "Želechovice nad Dřevnicí"
        assert rows[0]["kod"] == "500011"
