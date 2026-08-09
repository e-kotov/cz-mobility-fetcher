"""Import the single-file fetcher as a module so its internals can be unit-tested.

The script is plain importable Python (``main()`` is ``__main__``-guarded, so nothing
runs on import), but it has to be registered in ``sys.modules`` before ``exec_module``:
``@dataclass`` resolves its own module via ``sys.modules[cls.__module__]`` and raises
``AttributeError`` if it is missing.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "download_cz_mobility.py"


def _load():
    spec = importlib.util.spec_from_file_location("czm", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["czm"] = module
    spec.loader.exec_module(module)
    return module


czm = _load()


@pytest.fixture(scope="session")
def mod():
    return czm


# --- sample source rows, shaped exactly like the portal's CSV exports -----------------

@pytest.fixture
def bydlici_row():
    """Milovice, winter 2022/23 - the values verified against the live portal."""
    return {
        "obec": "Milovice", "kod": "537501", "obdobi": "zima 2022/2023",
        "rezidenti": "13636.5", "nevyjizdejici": "1992", "vyjizdejici_obcasne": "1633.8",
        "vyjizdejici_intenzivne": "3216.5", "vyjizdejici_prace": "4363.1",
        "bez_sim": "1989.7", "druhe_bydleni": "404.5", "nocujici": "1656.3",
        "navstevnici": "3281.8",
    }


@pytest.fixture
def denni_chod_row():
    return {
        "obec": "Milovice", "kod": "537501", "obdobi": "zima 2022/2023",
        "casovy_interval_den": "pondělí", "casovy_interval_cas": "00:00 - 01:00",
        "pritomni_celkem": "11590.7", "rezidenti": "11136.6", "dojizdejici_prace": "192.1",
        "dojizdejici_intenzivne": "182.6", "dojizdejici_obcasne": "38.1", "nocujici": "28.8",
        "navstevnici": "0", "tranzitujici": "12.5", "druhe_bydleni": "136.4",
    }


@pytest.fixture
def vyjizdka_row():
    return {
        "obec_zdroj": "Milovice", "kod_zdroj": "537501",
        "obec_cil": "Praha", "kod_cil": "554782",
        "obdobi": "zima 2022/2023", "typ_cesty": "1",
        "pocet_osob": "2355.5", "pocet_osob_pd": "1839.7",
    }


@pytest.fixture
def suppressed_vyjizdka_row(vyjizdka_row):
    """Below the anonymisation threshold of 7: blank, not zero."""
    return {**vyjizdka_row, "pocet_osob": "", "pocet_osob_pd": ""}
