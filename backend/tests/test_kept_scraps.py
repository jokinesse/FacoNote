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


def _scrap_to_keep(resp: OptimizationResponse, width: int, length: float) -> str:
    """Identifiant de la chute reprise de cette largeur et de cette longueur d'origine."""
    [found] = [s for s in _reused(resp) if s.mother_width == width and s.original_offcut_length == length]
    assert found.reused_scrap_id
    return found.reused_scrap_id


def test_second_kept_scrap_that_cancels_the_first_is_reported() -> None:
    """La 2e chute gardée déplace la pièce de 350 : la tôle de la 1re chute gardée n'existe plus, c'est dit."""
    pieces = [(330, 5.0, 1), (350, 3.0, 1), (200, 1.0, 1), (120, 4.0, 1)]
    first = _scrap_to_keep(_run(pieces), 250, 3.0)
    one = _run(pieces, [first])
    assert one.lost_kept_scrap_ids == []
    second = _scrap_to_keep(one, 270, 5.0)
    both = _run(pieces, [first, second])
    assert [s.kept_scrap_id for s in both.slits if s.kept_scrap_id] == [second]
    assert both.lost_kept_scrap_ids == [first]


def test_piece_removed_from_the_sheet_of_a_kept_scrap_is_reported() -> None:
    """Pièce de 100 passée en chute : le reste de 150 gardé devient un reste de 250, réemployé, c'est dit."""
    pieces = [(350, 4.0, 1), (100, 4.0, 1), (120, 3.0, 1)]
    kept = _scrap_to_keep(_run(pieces), 150, 4.0)
    assert _run(pieces, [kept]).lost_kept_scrap_ids == []
    assert _run([pieces[0], pieces[2]], [kept]).lost_kept_scrap_ids == [kept]


def test_scrap_too_small_for_the_rack_cannot_be_kept() -> None:
    """Reste de 80 mm repris par une pièce de 60 : pas d'identifiant, il ne peut pas être gardé."""
    resp = _run([(350, 4.0, 1), (170, 3.0, 1), (60, 2.0, 1)])
    assert [(s.mother_width, s.reused_scrap_id is not None) for s in _reused(resp)] == [(250, True), (80, False)]


def test_no_lost_scrap_when_reuse_is_off_or_nothing_is_kept() -> None:
    pieces = [(350, 4.0, 1), (200, 3.0, 1)]
    assert _run(pieces).lost_kept_scrap_ids == []
    assert _run(pieces, ["inconnu"], use_generated_scraps=False).lost_kept_scrap_ids == []
    assert _run(pieces, ["inconnu"]).lost_kept_scrap_ids == ["inconnu"]
