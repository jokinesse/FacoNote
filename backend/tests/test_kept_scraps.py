"""Garder une chute au lieu de la réemployer dans le débit (kept_scrap_ids)."""

from collections import Counter

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.optimizer import OptimizationRequest, OptimizationResponse, SlitNestResultModel
from app.services.nesting_engine import run_nesting_optimization

client = TestClient(app)
MAT = "Zinc Naturel 0.7"


def _request(pieces: list[tuple[int, float, int]], kept: list[str] | None = None, **extra: object) -> dict[str, object]:
    return {
        "material": MAT,
        "pieces": [
            {"id": f"p{i}", "label": f"Pièce {i}", "dev": dev, "length": length, "quantity": qty, "material": MAT}
            for i, (dev, length, qty) in enumerate(pieces)
        ],
        "mother_widths_by_material": {MAT: [600]},
        **({"kept_scrap_ids": kept} if kept is not None else {}),
        **extra,
    }


def _run(pieces: list[tuple[int, float, int]], kept: list[str] | None = None, **extra: object) -> OptimizationResponse:
    return run_nesting_optimization(OptimizationRequest.model_validate(_request(pieces, kept, **extra)))


def _reused(resp: OptimizationResponse) -> list[SlitNestResultModel]:
    return [s for s in resp.slits if s.source_type == "REUSED_OFFCUT"]


def _cut_pieces(resp: OptimizationResponse) -> Counter[tuple[int, float]]:
    count: Counter[tuple[int, float]] = Counter()
    for slit in resp.slits:
        for strip in slit.strips:
            count[(strip.dev, strip.length)] += strip.qty
    return count


def test_kept_scrap_goes_to_rack_and_piece_to_another_sheet() -> None:
    """350 × 4 m laisse 250 ; la pièce de 200 × 3 m y allait : chute gardée = pièce sur une feuille neuve."""
    pieces = [(350, 4.0, 1), (200, 3.0, 1)]
    before = _run(pieces)
    [reuse] = _reused(before)
    assert reuse.reused_scrap_id

    after = _run(pieces, [reuse.reused_scrap_id])
    assert [s.source_type for s in after.slits] == ["MOTHER_COIL", "MOTHER_COIL"]
    kept = after.slits[0]
    assert (kept.scrap_width, kept.scrap_kind, kept.kept_scrap_id) == (250, "RANGEE", reuse.reused_scrap_id)
    assert any(s.width_mm == 250 and s.length_m == 4.0 for s in after.reusable_scraps)
    assert _cut_pieces(after) == _cut_pieces(before)


def test_kept_scrap_piece_can_use_another_scrap() -> None:
    """Deux feuilles identiques laissent chacune 250 : en garder une envoie la pièce dans l'autre."""
    pieces = [(350, 4.0, 2), (200, 3.0, 1)]
    [first] = _reused(_run(pieces))
    assert first.reused_scrap_id
    after = _run(pieces, [first.reused_scrap_id])
    [second] = _reused(after)
    assert second.reused_scrap_id not in (None, first.reused_scrap_id)
    assert sum(s.kept_scrap_id is not None for s in after.slits) == 1
    # les deux gardées : plus aucune reprise
    both = _run(pieces, [first.reused_scrap_id, str(second.reused_scrap_id)])
    assert _reused(both) == []
    assert sum(s.kept_scrap_id is not None for s in both.slits) == 2


def test_keep_the_rest_of_a_reuse() -> None:
    """Chute de chute : garder le reste de la première reprise ne touche pas à celle-ci."""
    pieces = [(100, 5.0, 1), (200, 4.0, 1), (200, 3.0, 1)]
    before = _run(pieces)
    first, second = _reused(before)
    assert first.reused_scrap_id != second.reused_scrap_id
    after = _run(pieces, [str(second.reused_scrap_id)])
    [only] = _reused(after)
    assert only.reused_scrap_id == first.reused_scrap_id
    assert (only.scrap_width, only.scrap_kind, only.kept_scrap_id) == (300, "RANGEE", second.reused_scrap_id)
    assert _cut_pieces(after) == _cut_pieces(before)


def test_ids_stay_the_same_between_two_runs() -> None:
    pieces = [(350, 4.0, 3), (200, 3.0, 2), (120, 2.0, 2)]
    ids = [s.reused_scrap_id for s in _reused(_run(pieces))]
    assert ids == [s.reused_scrap_id for s in _reused(_run(pieces))]
    assert len(set(ids)) == len(ids) and all(ids)


@pytest.mark.parametrize("kept", [None, [], ["inconnu"]])
def test_no_or_unknown_choice_changes_nothing(kept: list[str] | None) -> None:
    pieces = [(350, 4.0, 2), (200, 3.0, 3), (120, 2.0, 2)]
    ref, resp = _run(pieces), _run(pieces, kept)
    assert resp.slits == ref.slits
    assert resp.cut_coils == ref.cut_coils
    assert all(s.kept_scrap_id is None for s in resp.slits)


def test_reuse_switched_off_shows_no_kept_scrap() -> None:
    pieces = [(350, 4.0, 1), (200, 3.0, 1)]
    [reuse] = _reused(_run(pieces))
    off = _run(pieces, [str(reuse.reused_scrap_id)], use_generated_scraps=False)
    assert all(s.kept_scrap_id is None and s.reused_scrap_id is None for s in off.slits)


def test_piece_of_a_reuse_taken_from_workshop_scraps() -> None:
    """Pièce d'une reprise passée en chute de l'atelier : plus de reprise, la pièce part sur la ligne CHUTE."""
    payload = _request([(350, 4.0, 1), (200, 3.0, 1)])
    pieces = payload["pieces"]
    assert isinstance(pieces, list)
    pieces[1]["source_type"] = "RACK_SCRAP"
    data = client.post("/api/v1/optimizer/calculate", json=payload).json()
    assert [s["source_type"] for s in data["slits"]] == ["MOTHER_COIL"]
    assert data["slits"][0]["scrap_kind"] == "RANGEE"
    assert [(c["width"], c["unit_length_m"]) for c in data["cut_coils"]] == [(600, 4.0), (0, 3.0)]
    assert [p["dev"] for p in data["cut_chute_pieces"]] == [200]
