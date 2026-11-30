"""
Plan de coupe groupé selon l'ordre de saisie (nesting_engine).
Les pièces saisies l'une après l'autre restent sur les mêmes feuilles, les feuilles suivent
l'ordre de saisie, la chute reste proche de l'optimum et la largeur n'est jamais dépassée.
"""

import random
import re
from typing import Optional

from app.core.constants import (
    COHERENCE_SCRAP_TOLERANCE_RATIO,
    OFFICIAL_MATERIALS,
    resolve_material_spec,
)
from app.models.optimizer import OptimizationRequest, OptimizationResponse, SlitNestResultModel
from app.models.pieces import ShapedPieceModel
from app.services.nesting_engine import (
    FlattenedCut,
    _find_best_slit_combination,
    run_nesting_optimization,
    split_to_max_sheet_length,
)

ZINC = "Zinc Naturel 0.7"
ALU = "Alu RAL 7016 0.7"
DEVS = [150, 175, 187, 200, 250, 285, 300, 333, 375, 400, 450, 500, 600]
LENGTHS = [1.0, 1.5, 2.0, 2.5, 3.0, 3.0, 4.0, 4.0, 5.0, 6.0]


def _piece(i: int, dev: int, length: float, qty: int = 1, material: str = ZINC) -> ShapedPieceModel:
    return ShapedPieceModel(
        id=f"p{i}", label=f"Pièce {i}", dev=dev, length=length, quantity=qty, bends=2, material=material
    )


def _dataset(seed: int, n: int, materials: list[str]) -> list[ShapedPieceModel]:
    """Commande réaliste : dév 150-600 mm, longueurs 1-6 m, quantités 1-4."""
    r = random.Random(seed)
    return [
        _piece(i + 1, r.choice(DEVS), r.choice(LENGTHS), r.choice([1, 1, 1, 2, 2, 3, 4]), r.choice(materials))
        for i in range(n)
    ]


def _run(
    pieces: list[ShapedPieceModel],
    widths: Optional[dict[str, list[int]]] = None,
    use_generated_scraps: bool = True,
    use_workshop_scraps: bool = False,
) -> OptimizationResponse:
    return run_nesting_optimization(
        OptimizationRequest(
            client_name="Atelier",
            chantier_ref="Ordre de saisie",
            material=ZINC,
            pieces=pieces,
            mother_widths_by_material=widths,
            use_generated_scraps=use_generated_scraps,
            use_workshop_scraps=use_workshop_scraps,
        )
    )


def _ranks(pieces: list[ShapedPieceModel]) -> dict[str, int]:
    return {p.id: i for i, p in enumerate(pieces)}


def _sheet_key(slits: list[SlitNestResultModel], rank: dict[str, int]) -> list[int]:
    """Clé de tri attendue : plus petit rang de la feuille, jamais avant la feuille d'origine d'une reprise."""
    keys: list[int] = []
    for slit in slits:
        key = min(rank[s.piece_id] for s in slit.strips)
        if slit.source_type == "REUSED_OFFCUT" and slit.source_op_index:
            key = max(key, keys[slit.source_op_index - 1])
        keys.append(key)
    return keys


def _check_plan(resp: OptimizationResponse, pieces: list[ShapedPieceModel]) -> None:
    """Invariants : largeur jamais dépassée, références OP cohérentes, toutes les pièces placées, ordre de saisie."""
    slits = resp.slits
    rank = _ranks(pieces)
    for idx, slit in enumerate(slits, start=1):
        strips_width = sum(s.dev * s.qty for s in slit.strips)
        # Contrainte absolue : jamais plus de largeur que la feuille ou la chute réemployée
        assert strips_width == slit.used_width
        assert slit.used_width <= slit.mother_width
        assert slit.scrap_width == slit.mother_width - slit.used_width
        assert all(s.material == slit.material for s in slit.strips)
        # Bandes dans l'ordre de saisie
        strip_ranks = [rank[s.piece_id] for s in slit.strips]
        assert strip_ranks == sorted(strip_ranks)

        if slit.source_type == "REUSED_OFFCUT":
            src = slit.source_op_index
            assert src is not None and 1 <= src < idx  # la reprise suit sa feuille d'origine
            parent = slits[src - 1]
            assert parent.material == slit.material
            assert parent.mother_length >= slit.mother_length
            # La reprise ne prend que la chute laissée par la tôle d'origine
            assert slit.mother_width == parent.scrap_width
            assert f"(Issue de OP #{src})" in (slit.source_label or "")
            assert f"Réemployée dans OP #{idx})" in (parent.suggested_scrap_ref or "")
        else:
            assert slit.source_op_index is None

        m = re.search(r"Réemployée dans OP #(\d+)", slit.suggested_scrap_ref or "")
        if m:
            child = slits[int(m.group(1)) - 1]
            assert child.source_type == "REUSED_OFFCUT" and child.source_op_index == idx

    # Feuilles d'une matière dans l'ordre de saisie, matières jamais mêlées
    by_material: dict[str, list[int]] = {}
    for i, slit in enumerate(slits):
        by_material.setdefault(slit.material, []).append(i)
    for positions in by_material.values():
        assert positions == list(range(positions[0], positions[-1] + 1))
        keys = _sheet_key(slits, rank)
        block = [keys[i] for i in positions]
        assert block == sorted(block)

    # Chaque morceau de pièce est placé une fois (feuilles + chutes de rack)
    expected: dict[str, int] = {}
    for p in pieces:
        if p.source_type == "RACK_SCRAP":
            continue
        expected[p.id] = p.quantity * len(split_to_max_sheet_length(p.length))
    placed: dict[str, int] = {}
    for slit in slits:
        for s in slit.strips:
            placed[s.piece_id] = placed.get(s.piece_id, 0) + s.qty
    for sc in resp.applied_workshop_scraps:
        placed[sc.piece_id] = placed.get(sc.piece_id, 0) + 1
    assert placed == expected


def test_neighbours_grouped_where_old_algorithm_mixed() -> None:
    """
    Feuilles de 1000 mm, pièces de 3 m saisies dans l'ordre p1..p10.
    L'ancien calcul (chute minimale d'abord) donnait p1+p2+p10, p3+p4+p5+p7, p6+p9, p8.
    Avec l'ordre de saisie : p1+p2+p3, p4+p5+p6, p7+p8+p9, p10, pour la même chute totale (967 mm).
    """
    devs = [400, 400, 150, 300, 300, 333, 250, 250, 450, 200]
    pieces = [_piece(i + 1, d, 3.0) for i, d in enumerate(devs)]
    resp = _run(pieces, widths={ZINC: [1000]}, use_generated_scraps=False)

    assert [[s.piece_id for s in sl.strips] for sl in resp.slits] == [
        ["p1", "p2", "p3"],
        ["p4", "p5", "p6"],
        ["p7", "p8", "p9"],
        ["p10"],
    ]
    assert sum(sl.scrap_width for sl in resp.slits) == 967
    _check_plan(resp, pieces)


def test_sheets_follow_entry_order_across_lengths() -> None:
    """Les cohortes de longueurs ne dictent plus l'ordre : la feuille de la pièce 1 sort en premier."""
    pieces = [
        _piece(1, 300, 2.0, 2),
        _piece(2, 400, 2.0),
        _piece(3, 500, 6.0),
        _piece(4, 450, 6.0),
        _piece(5, 250, 4.0, 3),
    ]
    resp = _run(pieces, widths={ZINC: [1000]}, use_generated_scraps=False)
    firsts = [sl.strips[0].piece_id for sl in resp.slits]
    assert firsts == ["p1", "p3", "p5"]
    _check_plan(resp, pieces)


def test_materials_keep_their_order() -> None:
    """Les matières restent séparées, dans l'ordre de leur première pièce saisie."""
    pieces = [_piece(1, 300, 2.0, 1, ALU), _piece(2, 300, 2.0, 1, ZINC), _piece(3, 300, 2.0, 1, ALU)]
    resp = _run(pieces)
    mats = [sl.material for sl in resp.slits]
    assert mats == [resolve_material_spec(ALU).name, resolve_material_spec(ZINC).name]
    _check_plan(resp, pieces)


def test_offcut_reuse_renumbered_after_sort() -> None:
    """
    Pièce 1 courte saisie en premier, pièce 2 longue : la feuille de 4 m (pièce 2) laisse une chute
    reprise pour la pièce 3. Après tri, la feuille de la pièce 1 passe devant : les OP sont renumérotées.
    """
    pieces = [
        _piece(1, 600, 1.5),
        _piece(2, 600, 4.0),
        _piece(3, 300, 3.5),
    ]
    resp = _run(pieces, widths={ZINC: [1000]})
    slits = resp.slits
    assert slits[0].strips[0].piece_id == "p1"
    reused = [i for i, s in enumerate(slits, start=1) if s.source_type == "REUSED_OFFCUT"]
    assert reused, "la pièce 3 doit être reprise dans la chute de la pièce 2"
    for idx in reused:
        src = slits[idx - 1].source_op_index
        assert src is not None
        assert slits[src - 1].strips[0].piece_id == "p2"
        assert f"Réemployée dans OP #{idx})" in (slits[src - 1].suggested_scrap_ref or "")
    _check_plan(resp, pieces)


def test_rack_proposal_ids_point_to_sorted_sheets() -> None:
    """Les propositions de chute de rack « prop-<pièce>-<n>-<q> » désignent la feuille n du plan trié."""
    pieces = [_piece(1, 600, 2.0), _piece(2, 200, 3.0), _piece(3, 500, 2.0), _piece(4, 150, 1.0)]
    resp = _run(pieces, widths={ZINC: [1000]}, use_generated_scraps=False)
    assert resp.workshop_scrap_proposals
    for prop in resp.workshop_scrap_proposals:
        m = re.fullmatch(r"prop-(.+)-(\d+)-(\d+)", prop.id)
        assert m is not None
        sheet = resp.slits[int(m.group(2))]
        assert any(s.piece_id == prop.piece_id for s in sheet.strips)


def test_width_never_exceeded_random_plans() -> None:
    """Contrainte absolue sur des centaines de commandes : toutes matières, toutes laizes, chutes reprises."""
    r = random.Random(20261130)
    for case in range(250):
        materials = r.sample(OFFICIAL_MATERIALS, k=r.choice([1, 1, 2, 3]))
        pieces = [
            _piece(
                i + 1,
                r.randint(60, 1150),
                r.choice([0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 7.5, 9.0]),
                r.randint(1, 5),
                r.choice(materials),
            )
            for i in range(r.randint(1, 30))
        ]
        widths: Optional[dict[str, list[int]]] = None
        if r.random() < 0.5:
            widths = {}
            for mat in materials:
                std = list(resolve_material_spec(mat).standard_mother_widths_mm)
                widths[mat] = r.sample(std, k=r.randint(1, len(std)))
        resp = _run(
            pieces,
            widths=widths,
            use_generated_scraps=r.random() < 0.8,
            use_workshop_scraps=r.random() < 0.3,
        )
        try:
            _check_plan(resp, pieces)
        except AssertionError as exc:  # pragma: no cover - message utile en cas d'échec
            raise AssertionError(f"cas {case}") from exc


def test_combination_within_width_and_tolerance() -> None:
    """Une feuille seule : jamais plus large, chute ≤ chute minimale + tolérance, coupes > 18 comprises."""
    r = random.Random(7)
    for _ in range(400):
        width = r.choice([600, 650, 670, 750, 1000, 1100])
        cuts = [
            FlattenedCut(
                id=f"c{i}", piece_id=f"p{i // r.randint(1, 3)}", label="x",
                dev=r.randint(80, 1200), length=2.0, material=ZINC, order=i,
            )
            for i in range(r.randint(1, 40))
        ]
        res = _find_best_slit_combination(cuts, width)
        if all(c.dev > width for c in cuts):
            assert res is None
            continue
        assert res is not None and res.packed
        assert res.used_width == sum(c.dev for c in res.packed) <= width
        assert res.scrap_width <= res.min_scrap_width + COHERENCE_SCRAP_TOLERANCE_RATIO * width
        assert len({c.id for c in res.packed}) == len(res.packed)


# Chute totale (surface brute - surface nette, m²) de l'ancien calcul, mesurée le 2026-11-30
# sur les mêmes commandes (feuilles par cohorte de longueur, chute minimale d'abord).
OLD_SCRAP_M2 = {
    "A": (11, 15, [ZINC], 3.24),
    "B": (22, 28, [ZINC], 3.55),
    "C": (33, 40, [ZINC, ALU], 9.72),
}


def test_scrap_close_to_previous_on_examples() -> None:
    """Sur 3 commandes réalistes (15, 28, 40 pièces), la chute reste ≤ ancienne chute + tolérance."""
    for name, (seed, n, mats, old_scrap) in OLD_SCRAP_M2.items():
        pieces = _dataset(seed, n, mats)
        resp = _run(pieces)
        new_scrap = round(resp.total_gross_surface_m2 - resp.total_net_surface_m2, 2)
        allowed = old_scrap + COHERENCE_SCRAP_TOLERANCE_RATIO * resp.total_gross_surface_m2
        assert new_scrap <= allowed, f"{name} : {new_scrap} m² > {allowed:.2f} m²"
        _check_plan(resp, pieces)
