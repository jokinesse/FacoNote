"""
Synchro entre le backend et l'extension « Façonote → D365 » : les bornes de chaque type de façonnage
et le libellé des champs « Longueur » sont écrits des deux côtés. Le bloc entre les repères de
extension-d365/common.js est du JSON pur, lu tel quel.
"""

import json
from pathlib import Path
from typing import Any

from app.core.constants import D365_FACONNAGE_BOUNDS

COMMON_JS = Path(__file__).parents[2] / "extension-d365" / "common.js"
START, END = "// FACONNAGES-DEBUT", "// FACONNAGES-FIN"

# Libellé des champs de la page D365 ({n} = borne), relevé par Antoine sur chaque type
FIELD_LABELS = {
    "FSM": "Longueur (DEV{n})",
    "FSMALU": "Longueur (DEV{n})",
    "FSMSPEC": "Longueur (DEV{n})",
    "FTO": "Longueur (DEV{n})",
    "JD": "Longueur DEV UTILE {n}",
}


def extension_faconnages() -> dict[str, Any]:
    text = COMMON_JS.read_text(encoding="utf-8")
    assert text.count(START) == 1 and text.count(END) == 1
    block: dict[str, Any] = json.loads(text.split(START)[1].split(END)[0])
    return block


def test_extension_bounds_same_as_backend() -> None:
    bounds = {code: tuple(f["bounds"]) for code, f in extension_faconnages().items()}
    assert bounds == D365_FACONNAGE_BOUNDS
    assert list(bounds) == list(D365_FACONNAGE_BOUNDS)


def test_extension_field_labels() -> None:
    assert {code: f["field"] for code, f in extension_faconnages().items()} == FIELD_LABELS


def test_extension_block_has_nothing_else() -> None:
    assert all(set(f) == {"bounds", "field"} for f in extension_faconnages().values())
