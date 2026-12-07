"""
Tests unitaires pour le moteur de refente et nesting 1D/2D (nesting_engine).
Spécification technique : Section 3.3 du Cahier des Charges.
"""

import random

import pytest
from app.core.constants import OFFICIAL_MATERIALS, RACK_SCRAP_WIDTHS, resolve_material_spec, round_meters
from app.models.coils import CoilSummaryEntry
from app.models.optimizer import OptimizationRequest, OptimizationResponse, SlitNestResultModel, SlitStripModel
from app.models.pieces import ShapedPieceModel
from app.models.pieces_summary import PieceSummaryEntry
from app.services.d365_order import build_d365_order
from app.services.nesting_engine import (
    _cut_positions,
    rack_scrap_cut,
    run_nesting_optimization,
    split_to_max_sheet_length,
)


def test_material_segregation() -> None:
    """
    Étape 1 : Ségrégation par matière.
    Les pièces en Zinc et Aluminium ne doivent jamais être découpées sur une même feuille mère.
    """
    pieces = [
        ShapedPieceModel(
            id="p-zinc",
            label="Bavette Zinc",
            dev=250,
            length=2.0,
            quantity=2,
            bends=2,
            material="Zinc Naturel 0.7",
        ),
        ShapedPieceModel(
            id="p-alu",
            label="Bavette Alu",
            dev=250,
            length=2.0,
            quantity=2,
            bends=2,
            material="Alu 7016 gris bleu 0.7",
        ),
    ]

    req = OptimizationRequest(
        client_name="Test Client",
        chantier_ref="Chantier Mixte",
        material="Zinc Naturel 0.7",
        pieces=pieces,
    )

    resp = run_nesting_optimization(req)

    # Vérification que chaque laize mère ne contient qu'une seule matière
    assert len(resp.slits) >= 2
    for slit in resp.slits:
        materials_in_slit = {s.material for s in slit.strips}
        assert len(materials_in_slit) == 1
        # La matière de la laize correspond à la matière des bandes
        assert slit.material in ("Zinc Naturel 0.7", "Alu RAL 7016 0.7", "Alu 7016 gris bleu 0.7")


def test_length_cohort_partitioning() -> None:
    """
    Étape 2 : Cohortes de longueur.
    Les bandes sont partitionnées par longueur unitaire L.
    Une feuille de 2.0m ne peut pas contenir de bandes de 3.0m.
    """
    pieces = [
        ShapedPieceModel(
            id="p-2m",
            label="Pièce 2m",
            dev=200,
            length=2.0,
            quantity=2,
            bends=1,
            material="Zinc Naturel 0.7",
        ),
        ShapedPieceModel(
            id="p-3m",
            label="Pièce 3m",
            dev=200,
            length=3.0,
            quantity=2,
            bends=1,
            material="Zinc Naturel 0.7",
        ),
    ]

    req = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
    )

    resp = run_nesting_optimization(req)

    for slit in resp.slits:
        lengths_in_slit = {s.length for s in slit.strips}
        assert len(lengths_in_slit) == 1
        assert slit.mother_length in (2.0, 3.0)


def test_transversal_combination_perfect_fit() -> None:
    """
    Étape 3 : Combinaison transversale (Subset-Sum / Branch & Bound).
    Deux bandes de 250 mm et une bande de 500 mm sur une laize de 1000 mm :
    Développé total = 250 + 250 + 500 = 1000 mm -> Chute = 0 mm.
    """
    pieces = [
        ShapedPieceModel(
            id="p-250",
            label="Couvre-mur 250",
            dev=250,
            length=2.5,
            quantity=2,
            bends=2,
            material="Zinc Naturel 0.7",
        ),
        ShapedPieceModel(
            id="p-500",
            label="Couvre-mur 500",
            dev=500,
            length=2.5,
            quantity=1,
            bends=2,
            material="Zinc Naturel 0.7",
        ),
    ]

    req = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        available_mother_widths=[1000],
    )

    resp = run_nesting_optimization(req)

    assert len(resp.slits) == 1
    slit = resp.slits[0]
    assert slit.mother_width == 1000
    assert slit.used_width == 1000
    assert slit.scrap_width == 0
    assert resp.net_loss_surface_m2 == 0.0
    assert resp.material_efficiency_rate == 100.0


def test_reusable_scrap_qualification() -> None:
    """
    Étape 4 : Qualification des chutes.
    Une chute de largeur >= 100 mm et longueur >= 1.0 m est qualifiée de chute réutilisable
    avec code CHU-MAT-WIDTH-LENM.
    Si largeur < 100 mm, perte sèche.
    """
    # 1 pièce de dev 800 mm sur laize 1000 mm, longueur 2.0 m -> chute de 200 mm >= 100 mm
    pieces = [
        ShapedPieceModel(
            id="p-800",
            label="Bande 800",
            dev=800,
            length=2.0,
            quantity=1,
            bends=1,
            material="Zinc Naturel 0.7",
        )
    ]

    req = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        available_mother_widths=[1000],
    )

    resp = run_nesting_optimization(req)

    assert len(resp.slits) == 1
    slit = resp.slits[0]
    assert slit.scrap_width == 200
    assert slit.is_scrap_reusable is True
    assert slit.suggested_scrap_ref == "CHU-ZN-200-2.0M"
    # Surface chute réutilisable = 0.20 * 2.0 = 0.40 m²
    assert resp.reusable_scrap_surface_m2 == 0.40
    # Perte sèche = 0.0
    assert resp.net_loss_surface_m2 == 0.0
    # Rendement = 1.60 / 2.00 = 80 % : la chute rangée ne compte pas comme matière utilisée
    assert resp.material_efficiency_rate == 80.0


def test_rack_scrap_detection_and_substitution() -> None:
    """
    Étape 5 : Détection des chutes de rack.
    Si une tôle isolée génère une perte >= 45%, émettre une proposition de rack scrap.
    Si use_workshop_scraps est True, substituer et éviter le débit de la tôle mère.
    """
    # 1 pièce isolée de dev 120 mm, longueur 2.0m
    # Sur laize min Zinc (600 mm) : chute = 480 mm -> 480/600 = 80% de perte (> 45%)
    pieces = [
        ShapedPieceModel(
            id="p-iso",
            label="Profilé isolé",
            dev=120,
            length=2.0,
            quantity=1,
            bends=2,
            material="Zinc Naturel 0.7",
        )
    ]

    # Sans substitution (baseline)
    req_baseline = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        use_workshop_scraps=False,
    )
    resp_baseline = run_nesting_optimization(req_baseline)

    assert len(resp_baseline.workshop_scrap_proposals) >= 1
    prop = resp_baseline.workshop_scrap_proposals[0]
    assert prop.piece_id == "p-iso"
    assert prop.recommended_scrap_dev == 120  # Trouve la bande de 120 mm dans [100, 120, 150, 200, 250]
    assert prop.area_saved_m2 > 0

    # Chutes de l'atelier activées, aucune proposition acceptée : aucune substitution (plan de base)
    resp_none = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        use_workshop_scraps=True,
    ))
    assert resp_none.applied_workshop_scraps == []
    assert len(resp_none.slits) == len(resp_baseline.slits)
    assert resp_none.material_efficiency_rate == resp_baseline.material_efficiency_rate
    # Les propositions rendues sont celles du calcul de base : leurs ids peuvent être acceptés
    assert [p.id for p in resp_none.workshop_scrap_proposals] == [
        p.id for p in resp_baseline.workshop_scrap_proposals
    ]

    # Avec substitution activée et la proposition acceptée par l'opérateur
    req_with_scraps = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        use_workshop_scraps=True,
        accepted_proposal_ids=[prop.id],
    )
    resp_scraps = run_nesting_optimization(req_with_scraps)

    # La pièce a été substituée par une chute de rack -> aucune bobine mère débitée
    assert len(resp_scraps.slits) == 0
    assert len(resp_scraps.applied_workshop_scraps) == 1
    assert resp_scraps.applied_workshop_scraps[0].scrap_dev == 120
    # Surface brute = 0.12 * 2.0 = 0.24 m² (au lieu de 0.60 * 2.0 = 1.20 m²)
    assert resp_scraps.total_gross_surface_m2 == 0.24
    # Aucune feuille sortie : rien à mesurer, rendement 100 %
    assert resp_scraps.new_sheet_surface_m2 == 0.0
    assert resp_scraps.material_efficiency_rate == 100.0


def test_cross_length_generated_chute_reuse() -> None:
    """
    Test du cas réel utilisateur :
    Pièce 1 : dev 280 mm, longueur 4.0 m
    Pièce 2 : dev 280 mm, longueur 3.5 m
    Sur laize 600 mm (Zinc Naturel 0.7 ; l'Alu 7016 n'existe qu'en 1000) :
    - Sans réemploi de chute générée : 2 tôles mères de 600 mm (4.0m et 3.5m) -> brute = 4.50 m², rendement = 46.7%
    - Avec réemploi de chute générée : Pièce 2 débitée dans la chute 320 mm x 4.0 m de l'OP #1 !
      -> 1 seule tôle mère de 600 mm x 4.0m débitée (brute = 2.40 m² au lieu de 4.50 m²)
      -> rendement matière = 87.5% !
    """
    pieces = [
        ShapedPieceModel(
            id="p-4m",
            label="Façonnage Dév 280 mm (4m)",
            dev=280,
            length=4.0,
            quantity=1,
            material="Zinc Naturel 0.7",
        ),
        ShapedPieceModel(
            id="p-3m50",
            label="Façonnage Dév 280 mm (3.5m)",
            dev=280,
            length=3.5,
            quantity=1,
            material="Zinc Naturel 0.7",
        ),
    ]

    # 1. Avec réemploi actif (par défaut)
    req_optimized = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        available_mother_widths=[600],
        use_generated_scraps=True,
    )
    resp_opt = run_nesting_optimization(req_optimized)

    assert len(resp_opt.slits) == 2
    op1 = resp_opt.slits[0]
    op2 = resp_opt.slits[1]

    # OP #1 est sur bobine mère neuve
    assert op1.source_type == "MOTHER_COIL"
    assert op1.mother_width == 600
    assert op1.mother_length == 4.0
    assert op1.used_width == 280
    assert op1.scrap_width == 320

    # OP #2 est une reprise sur la chute issue de OP #1
    assert op2.source_type == "REUSED_OFFCUT"
    assert op2.source_op_index == 1
    assert op2.mother_width == 320  # largeur de la chute
    assert op2.mother_length == 3.5  # longueur utile
    assert op2.original_offcut_length == 4.0
    assert op2.offcut_cut_length == 0.5  # tronçonnage en bout (4.0 - 3.5)
    assert op2.used_width == 280
    assert op2.scrap_width == 40  # 320 - 280

    # Surface brute ne compte que la tôle mère d'origine de 4.0 m
    assert resp_opt.total_gross_surface_m2 == 2.40
    # Rendement = 2.10 / 2.40 = 87.5%
    assert resp_opt.material_efficiency_rate == 87.5

    # 2. Sans réemploi (calcul traditionnel en cohortes étanches)
    req_disabled = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        available_mother_widths=[600],
        use_generated_scraps=False,
    )
    resp_dis = run_nesting_optimization(req_disabled)

    assert len(resp_dis.slits) == 2
    assert resp_dis.slits[0].source_type == "MOTHER_COIL"
    assert resp_dis.slits[1].source_type == "MOTHER_COIL"
    assert resp_dis.total_gross_surface_m2 == 4.50  # 2 tôles mères complètes (2.40 + 2.10)
    # L'OP #2 consomme une pleine laize de 600 mm au lieu de la chute de 320 mm
    assert resp_dis.slits[1].mother_width == 600


def test_manual_rack_scrap_piece_exclusion() -> None:
    """
    Vérifie qu'une pièce marquée explicitement source_type='RACK_SCRAP'
    est exclue du calcul de refente sur bobine mère et directement assignée
    aux chutes d'atelier (manual_rack_scraps).
    """
    pieces = [
        ShapedPieceModel(
            id="p-standard",
            label="Gouttière",
            dev=450,
            length=3.0,
            quantity=1,
            bends=3,
            material="Zinc Naturel 0.7",
            source_type="BOBINE",
        ),
        ShapedPieceModel(
            id="p-chute",
            label="Petite pièce 150mm",
            dev=150,
            length=2.0,
            quantity=1,
            bends=1,
            material="Zinc Naturel 0.7",
            source_type="RACK_SCRAP",
        ),
    ]

    req = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        available_mother_widths=[500, 600],
    )

    resp = run_nesting_optimization(req)

    # La pièce en chute manuelle doit figurer dans applied_workshop_scraps
    assert len(resp.applied_workshop_scraps) == 1
    assert resp.applied_workshop_scraps[0].piece_label == "Petite pièce 150mm"
    assert resp.applied_workshop_scraps[0].piece_dev == 150
    assert resp.applied_workshop_scraps[0].piece_length == 2.0
    assert resp.applied_workshop_scraps[0].scrap_dev >= 150

    # Seule la pièce 'p-standard' doit être refendue sur bobine
    all_strips_pieces = [
        strip.label
        for slit in resp.slits
        for strip in slit.strips
    ]
    assert "Petite pièce 150mm" not in all_strips_pieces
    assert "Gouttière" in all_strips_pieces


def test_partial_piece_split_155mm_individual_scrap() -> None:
    """
    Cas réel : 4 pièces de 155 mm sur bobine de 600 mm (3 rentrent sur la 1ère feuille = 465 mm,
    la 4ème déborde seule sur une 2ème feuille).
    Lorsque l'opérateur bascule uniquement 1 pièce sur les 4 en RACK_SCRAP (3 sur BOBINE + 1 en RACK_SCRAP),
    la 2ème feuille disparaît et les 3 premières pièces restent sur la 1ère feuille mère.
    """
    # Avant scission : 4 pièces de 155 mm sur BOBINE -> nécessite 2 feuilles de 600 mm
    req_before = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[
            ShapedPieceModel(
                id="p-155",
                label="Façonnage Dév 155 mm",
                dev=155,
                length=2.0,
                quantity=4,
                bends=2,
                material="Zinc Naturel 0.7",
                source_type="BOBINE",
            )
        ],
        available_mother_widths=[600],
    )
    resp_before = run_nesting_optimization(req_before)
    assert len(resp_before.slits) == 2

    # Après scission unitaire : 3 pièces sur BOBINE + 1 pièce en RACK_SCRAP
    req_after = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[
            ShapedPieceModel(
                id="p-155",
                label="Façonnage Dév 155 mm",
                dev=155,
                length=2.0,
                quantity=3,
                bends=2,
                material="Zinc Naturel 0.7",
                source_type="BOBINE",
            ),
            ShapedPieceModel(
                id="p-155-chute",
                label="Façonnage Dév 155 mm",
                dev=155,
                length=2.0,
                quantity=1,
                bends=2,
                material="Zinc Naturel 0.7",
                source_type="RACK_SCRAP",
            ),
        ],
        available_mother_widths=[600],
    )
    resp_after = run_nesting_optimization(req_after)

    # Une seule feuille mère de 600 mm contient les 3 pièces (3 x 155 = 465 mm)
    assert len(resp_after.slits) == 1
    assert resp_after.slits[0].used_width == 465
    assert resp_after.slits[0].strips[0].qty == 3

    # Et 1 seule pièce est prélevée en chute rack (200 mm)
    assert len(resp_after.applied_workshop_scraps) == 1
    assert resp_after.applied_workshop_scraps[0].piece_dev == 155
    assert resp_after.applied_workshop_scraps[0].scrap_dev == 200




def test_split_to_max_sheet_length() -> None:
    """Feuilles de 6 m maximum : coupe en parts égales, somme exacte."""
    assert split_to_max_sheet_length(6.0) == [6.0]
    assert split_to_max_sheet_length(2.5) == [2.5]
    assert split_to_max_sheet_length(8.0) == [4.0, 4.0]
    assert split_to_max_sheet_length(12.0) == [6.0, 6.0]
    parts = split_to_max_sheet_length(13.0)
    assert len(parts) == 3 and max(parts) <= 6.0
    assert round(sum(parts), 3) == 13.0


def test_long_piece_cut_into_sheets_of_6m_max() -> None:
    """Une pièce de 8 m sort en 2 feuilles de 4 m ; aucune feuille ne dépasse 6 m."""
    req = OptimizationRequest(
        pieces=[
            ShapedPieceModel(
                id="long", label="Rive 8 m", dev=300, length=8.0, quantity=1, material="Zinc Quartz 0.7"
            ),
            ShapedPieceModel(
                id="court", label="Bavette", dev=300, length=2.0, quantity=1, material="Zinc Quartz 0.7"
            ),
        ],
    )
    res = run_nesting_optimization(req)
    assert all(s.mother_length <= 6.0 for s in res.slits)
    long_strips = [(s.mother_length, st.qty) for s in res.slits for st in s.strips if st.piece_id == "long"]
    assert sum(length * qty for length, qty in long_strips) == pytest.approx(8.0)
    assert all(length == 4.0 for length, _ in long_strips)


def test_mother_widths_by_material_are_independent() -> None:
    """
    Les laizes choisies sont propres à chaque matière : désactiver 1000 pour le zinc
    ne doit pas retirer 1000 à l'alu, et inversement.
    """
    pieces = [
        ShapedPieceModel(id="z", label="Zinc", dev=500, length=2.0, quantity=1, bends=2, material="Zinc Naturel 0.7"),
        ShapedPieceModel(id="a", label="Alu", dev=500, length=2.0, quantity=1, bends=2, material="Alu RAL 9005 0.7"),
    ]
    req = OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        mother_widths_by_material={
            "Zinc Naturel 0.7": [600],
            "Alu RAL 9005 0.7": [650],
        },
    )
    resp = run_nesting_optimization(req)
    widths = {s.material: s.mother_width for s in resp.slits}
    assert widths == {"Zinc Naturel 0.7": 600, "Alu RAL 9005 0.7": 650}


def test_mother_widths_by_material_fallback_when_nothing_compatible() -> None:
    """Aucune laize compatible pour la matière : retour à toutes ses laizes."""
    pieces = [
        ShapedPieceModel(id="a", label="Alu", dev=900, length=2.0, quantity=1, bends=2, material="Alu RAL 7016 0.7"),
    ]
    req = OptimizationRequest(
        material="Alu RAL 7016 0.7",
        pieces=pieces,
        available_mother_widths=[600],
        mother_widths_by_material={"Alu RAL 7016 0.7": []},
    )
    resp = run_nesting_optimization(req)
    assert [s.mother_width for s in resp.slits] == [1000]


def test_chute_de_chute_chained_reuse() -> None:
    """
    Cas d'atelier (capture du 2026-11-20) : Alu RAL 9005 0.7 sur laize 650,
    trois pièces de 100 mm en 3 m, 2,5 m et 2 m.
    OP #1 : feuille 650 → chute 550. OP #2 reprend la chute de l'OP #1 (550 → reste 450).
    OP #3 reprend le reste de l'OP #2 (chute de chute : 450, pas 550) → reste 350.
    """
    pieces = [
        ShapedPieceModel(id=f"p-{i}", label=f"Dév 100 ({length} m)", dev=100, length=length, quantity=1,
                         material="Alu RAL 9005 0.7")
        for i, length in enumerate([3.0, 2.5, 2.0])
    ]
    resp = run_nesting_optimization(
        OptimizationRequest(
            material="Alu RAL 9005 0.7",
            pieces=pieces,
            available_mother_widths=[650],
            use_generated_scraps=True,
        )
    )
    assert len(resp.slits) == 3
    op1, op2, op3 = resp.slits

    assert op1.source_type == "MOTHER_COIL"
    assert (op1.mother_width, op1.scrap_width) == (650, 550)

    assert op2.source_type == "REUSED_OFFCUT"
    assert op2.source_op_index == 1
    assert (op2.mother_width, op2.scrap_width) == (550, 450)

    assert op3.source_type == "REUSED_OFFCUT"
    assert op3.source_op_index == 2  # vient du reste de l'OP #2, pas de la feuille #1
    assert (op3.mother_width, op3.scrap_width) == (450, 350)

    # Les restes repris sont marqués « Réemployée », seul le dernier reste est une perte
    assert "Réemployée" in (op1.suggested_scrap_ref or "")
    assert "Réemployée" in (op2.suggested_scrap_ref or "")
    assert "Réemployée" not in (op3.suggested_scrap_ref or "")

    # Une seule feuille sortie du stock : surface brute = 650 × 3 m
    assert resp.total_gross_surface_m2 == pytest.approx(1.95)


def test_efficiency_counts_new_sheets_only() -> None:
    """
    Rendement = m² de pièces faites dans les feuilles sorties / m² de feuilles sorties.
    La chute créée compte en perte ; la pièce faite dans une chute du stock est hors calcul.
    """
    pieces = [
        ShapedPieceModel(id="p-800", label="Bande 800", dev=800, length=2.0, quantity=1, bends=1,
                         material="Zinc Naturel 0.7"),
        ShapedPieceModel(id="p-120", label="Profilé 120", dev=120, length=3.0, quantity=1, bends=2,
                         material="Zinc Naturel 0.7"),
    ]
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=pieces,
        available_mother_widths=[1000],
        use_workshop_scraps=True,
        accepted_proposal_ids=[
            p.id for p in run_nesting_optimization(OptimizationRequest(
                material="Zinc Naturel 0.7", pieces=pieces, available_mother_widths=[1000],
            )).workshop_scrap_proposals
        ],
    ))
    assert len(resp.applied_workshop_scraps) == 1
    # Feuille sortie 1.00 × 2.0 = 2.00 m² ; pièce faite dedans 0.80 × 2.0 = 1.60 m² (la 120 vient du stock)
    assert resp.new_sheet_surface_m2 == 2.00
    assert resp.new_sheet_pieces_surface_m2 == 1.60
    assert resp.material_efficiency_rate == 80.0


# --- Rendement : une chute reprise (chute de chute comprise) n'est pas de la perte ---


def _zinc(id_: str, dev: int, length: float, qty: int = 1) -> ShapedPieceModel:
    return ShapedPieceModel(
        id=id_, label=f"Pièce {id_}", dev=dev, length=length, quantity=qty, material="Zinc Naturel 0.7"
    )


def test_yield_simple_sheet_unchanged() -> None:
    """Non-régression : une pièce de 800 mm sur une feuille de 1000 × 2 m = 80 %, sur la feuille et au total."""
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("p-800", 800, 2.0)],
        available_mother_widths=[1000],
    ))
    assert len(resp.slits) == 1
    assert resp.slits[0].yield_percent == 80.0
    assert resp.new_sheet_pieces_surface_m2 == 1.60
    assert resp.new_sheet_surface_m2 == 2.00
    assert resp.material_efficiency_rate == 80.0


def test_sheet_yield_unchanged_without_offcut_reuse() -> None:
    """Sans reprise de chute, le rendement d'une tôle reste largeur utilisée / largeur (calcul d'avant)."""
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("p-4m", 280, 4.0), _zinc("p-3m50", 280, 3.5), _zinc("p-333", 333, 2.0, 5)],
        use_generated_scraps=False,
    ))
    assert all(s.source_type == "MOTHER_COIL" for s in resp.slits)
    for s in resp.slits:
        assert s.yield_percent == round(s.used_width / s.mother_width * 100, 1)


def test_offcut_reuse_counts_as_used_not_loss() -> None:
    """
    Reprise de chute : feuille 600 × 4 m pour une pièce de 280 mm ; sa chute de 320 mm est reprise
    pour une pièce de 280 mm × 3,5 m. La pièce faite dans la reprise compte comme surface utilisée.
    - Feuille #1 : (0,28 × 4 + 0,28 × 3,5) / (0,60 × 4) = 2,10 / 2,40 = 87,5 % (avant : 46,7 %, chute en perte).
    - Reprise #2 : 280 / 320 = 87,5 % (rien n'est repris après elle).
    - Seul le reste non repris est de la perte : 40 mm × 3,5 m et 280 mm × 0,5 m tronçonnés = 0,30 m².
    """
    pieces = [_zinc("p-4m", 280, 4.0), _zinc("p-3m50", 280, 3.5)]
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=pieces, available_mother_widths=[600],
    ))
    assert [s.source_type for s in resp.slits] == ["MOTHER_COIL", "REUSED_OFFCUT"]
    assert [s.yield_percent for s in resp.slits] == [87.5, 87.5]
    assert resp.new_sheet_pieces_surface_m2 == 2.10
    assert resp.new_sheet_surface_m2 == 2.40
    assert resp.material_efficiency_rate == 87.5
    assert resp.net_loss_surface_m2 == 0.30

    # Sans reprise, il faut une deuxième feuille : le rendement retombe à 46,7 %
    resp_without = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=pieces, available_mother_widths=[600], use_generated_scraps=False,
    ))
    assert [s.yield_percent for s in resp_without.slits] == [46.7, 46.7]
    assert resp_without.material_efficiency_rate == 46.7


def test_chute_de_chute_counts_for_every_sheet_upstream() -> None:
    """
    Chute de chute (Alu RAL 9005 0.7, laize 650, trois pièces de 100 mm en 3 m, 2,5 m et 2 m) :
    #1 feuille 650 × 3 m, #2 reprend sa chute (550 mm), #3 reprend le reste de #2 (450 mm).
    Chaque tôle compte les pièces des reprises qui en descendent :
    - #1 : (0,1 × 3 + 0,1 × 2,5 + 0,1 × 2) / (0,65 × 3) = 0,75 / 1,95 = 38,5 % (avant : 15,4 %) ;
    - #2 : (0,1 × 2,5 + 0,1 × 2) / (0,55 × 2,5) = 0,45 / 1,375 = 32,7 % (avant : 18,2 %) ;
    - #3 : 100 / 450 = 22,2 % (dernière reprise, inchangé).
    Une seule feuille sortie : le rendement global est celui de la feuille #1.
    """
    pieces = [
        ShapedPieceModel(id=f"p-{i}", label=f"Dév 100 ({length} m)", dev=100, length=length, quantity=1,
                         material="Alu RAL 9005 0.7")
        for i, length in enumerate([3.0, 2.5, 2.0])
    ]
    resp = run_nesting_optimization(OptimizationRequest(
        material="Alu RAL 9005 0.7", pieces=pieces, available_mother_widths=[650],
    ))
    assert [s.source_type for s in resp.slits] == ["MOTHER_COIL", "REUSED_OFFCUT", "REUSED_OFFCUT"]
    assert [s.source_op_index for s in resp.slits] == [None, 1, 2]
    assert [s.yield_percent for s in resp.slits] == [38.5, 32.7, 22.2]
    assert resp.new_sheet_pieces_surface_m2 == 0.75
    assert resp.new_sheet_surface_m2 == 1.95
    assert resp.material_efficiency_rate == 38.5


def test_yield_never_above_100_percent() -> None:
    """
    Cas limite : la chute de la feuille est reprise deux fois jusqu'au dernier millimètre, et une pièce
    vient d'une chute du stock. Feuille 1000 × 4 m (pièce 600 mm) ; reprise #2 de sa chute de 400 mm
    (pièce 200 × 3 m) ; reprise #3 du reste de 200 mm (pièce 200 × 2 m, remplie à 100 %).
    Les pièces des reprises comptent une seule fois, à leur longueur :
    - #1 : (0,6 × 4 + 0,2 × 3 + 0,2 × 2) / (1,0 × 4) = 3,4 / 4,0 = 85 % ;
    - #2 : (0,2 × 3 + 0,2 × 2) / (0,4 × 3) = 83,3 % ; #3 : 200 / 200 = 100 %.
    Compter la chute reprise elle-même (0,4 × 4 = 1,6 m²) en plus des pièces coupées dedans donnerait 125 % ;
    compter la pièce faite dans la chute du stock (0,25 × 6 = 1,5 m²) donnerait 122,5 %.
    """
    pieces = [
        _zinc("a", 600, 4.0),
        _zinc("b", 200, 3.0),
        _zinc("c", 200, 2.0),
        ShapedPieceModel(id="stock", label="Pièce en chute du stock", dev=250, length=6.0, quantity=1,
                         material="Zinc Naturel 0.7", source_type="RACK_SCRAP"),
    ]
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=pieces, available_mother_widths=[1000],
    ))
    assert [s.source_type for s in resp.slits] == ["MOTHER_COIL", "REUSED_OFFCUT", "REUSED_OFFCUT"]
    assert [s.scrap_width for s in resp.slits] == [400, 200, 0]
    assert [s.yield_percent for s in resp.slits] == [85.0, 83.3, 100.0]
    assert len(resp.applied_workshop_scraps) == 1
    assert resp.new_sheet_pieces_surface_m2 == 3.40
    assert resp.new_sheet_surface_m2 == 4.00
    assert resp.material_efficiency_rate == 85.0


def test_sheet_yields_random_plans() -> None:
    """
    Sur des centaines de commandes au hasard (toutes matières, reprises de chute, chutes du stock) :
    - aucune tôle et aucun plan au-dessus de 100 % ;
    - une tôle ne descend jamais sous sa largeur utilisée / largeur ;
    - les pièces d'une feuille neuve et de toutes ses reprises tiennent dans la feuille ;
    - rendement global = moyenne des rendements des feuilles neuves pondérée par leur surface.
    """
    rng = random.Random(20261201)
    lengths = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 7.5, 9.0]
    reprises = 0
    chutes_de_chute = 0
    for case in range(300):
        materials = rng.sample(OFFICIAL_MATERIALS, k=rng.choice([1, 1, 2]))
        pieces = [
            ShapedPieceModel(
                id=f"p{i}", label=f"Pièce {i}", dev=rng.randint(60, 1150), length=rng.choice(lengths),
                quantity=rng.randint(1, 5), material=rng.choice(materials),
                source_type="RACK_SCRAP" if rng.random() < 0.05 else "BOBINE",
            )
            for i in range(rng.randint(1, 30))
        ]
        resp = run_nesting_optimization(OptimizationRequest(
            material=materials[0],
            pieces=pieces,
            use_generated_scraps=rng.random() < 0.9,
            use_workshop_scraps=rng.random() < 0.3,
        ))
        slits = resp.slits
        # Feuille neuve d'origine de chaque tôle, et surface (mm × m) des pièces de chaque feuille et de ses reprises
        root_of: list[int] = []
        tree_area: dict[int, float] = {}
        for k, s in enumerate(slits):
            root = k
            if s.source_type == "REUSED_OFFCUT" and s.source_op_index:
                root = root_of[s.source_op_index - 1]
                reprises += 1
                if slits[s.source_op_index - 1].source_type == "REUSED_OFFCUT":
                    chutes_de_chute += 1
            root_of.append(root)
            tree_area[root] = tree_area.get(root, 0.0) + sum(st.dev * st.qty * st.length for st in s.strips)
        for k, s in enumerate(slits):
            where = f"cas {case}, OP #{k + 1}"
            assert s.yield_percent <= 100.0, where
            assert s.yield_percent >= round(s.used_width / s.mother_width * 100, 1), where
            if s.source_type == "MOTHER_COIL":
                assert tree_area[k] <= s.mother_width * s.mother_length + 1e-6, where
        assert resp.material_efficiency_rate <= 100.0
        roots = [s for s in slits if s.source_type == "MOTHER_COIL"]
        surface = sum(s.mother_width * s.mother_length for s in roots)
        if surface > 0:
            weighted = sum(s.yield_percent * s.mother_width * s.mother_length for s in roots) / surface
            assert abs(weighted - resp.material_efficiency_rate) <= 0.1 + 1e-9, f"cas {case}"
    # Le hasard produit bien des reprises et des chutes de chute
    assert reprises > 100
    assert chutes_de_chute > 10


# --- Reste d'une reprise de chute : rangé comme la chute d'une feuille neuve (>= 100 mm et >= 1 m) ---


def _reprise_plan(dev_reprise: int) -> OptimizationResponse:
    """Feuille 1000 × 4 m pour une pièce de 600 mm ; sa chute de 400 mm est reprise pour une pièce × 3 m."""
    return run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("a", 600, 4.0), _zinc("b", dev_reprise, 3.0)],
        available_mother_widths=[1000],
    ))


def test_reprise_rest_350_is_ranged_like_a_sheet_chute() -> None:
    """
    Feuille 1000 × 4 m (pièce 400 mm), chute 600 mm reprise pour une pièce de 250 mm × 3 m :
    le reste de 350 mm × 3 m (longueur utile de la reprise) est une chute à ranger, entière à sa largeur,
    même référence que la chute d'une feuille neuve. Elle reste de la perte pour le rendement (inchangé).
    """
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("a", 400, 4.0), _zinc("b", 250, 3.0)],
        available_mother_widths=[1000],
    ))
    sheet, reprise = resp.slits
    assert sheet.source_type == "MOTHER_COIL" and "Réemployée dans OP #2" in (sheet.suggested_scrap_ref or "")
    assert sheet.is_scrap_reusable is False
    assert reprise.source_type == "REUSED_OFFCUT"
    assert (reprise.mother_width, reprise.mother_length, reprise.scrap_width) == (600, 3.0, 350)
    assert reprise.is_scrap_reusable is True
    assert reprise.suggested_scrap_ref == "CHU-ZN-350-3.0M"
    assert (reprise.scrap_rack_widths_mm, reprise.scrap_rack_loss_mm) == ([250, 100], 0)
    assert (sheet.scrap_rack_widths_mm, sheet.scrap_rack_loss_mm) == ([], 0)  # chute reprise : rien à ranger
    # Chutes à ranger : bout tronçonné en tête 600 × 1 m (250 + 250 + 100 = 0,60 m²) + reste 350 × 3 m
    # ((0,25 + 0,10) × 3 = 1,05 m²) = 1,65 m², 5 bandes ; perte : 4,00 - 2,35 (pièces) - 1,65 = 0
    assert resp.reusable_scrap_surface_m2 == 1.65
    assert resp.reusable_scrap_bands_count == 5
    assert resp.net_loss_surface_m2 == 0.0
    # Rendement : la chute rangée reste de la perte (règle du 2026-11-30) : 2,35 / 4,00
    assert resp.material_efficiency_rate == 58.8
    assert [s.yield_percent for s in resp.slits] == [58.8, 41.7]


def test_reprise_rest_exactly_100_is_ranged() -> None:
    """Reste de 100 mm tout juste (400 - 300) : chute à ranger, 0,10 × 3 = 0,30 m²."""
    resp = _reprise_plan(300)
    reprise = resp.slits[1]
    assert reprise.source_type == "REUSED_OFFCUT" and reprise.scrap_width == 100
    assert reprise.is_scrap_reusable is True
    assert reprise.suggested_scrap_ref == "CHU-ZN-100-3.0M"
    assert (reprise.scrap_rack_widths_mm, reprise.scrap_rack_loss_mm) == ([100], 0)
    # + bout tronçonné en tête 400 × 1 m (250 + 150 = 0,40 m²)
    assert resp.reusable_scrap_surface_m2 == 0.70
    assert resp.net_loss_surface_m2 == 0.0
    assert resp.material_efficiency_rate == 82.5


def test_reprise_rest_99_is_loss() -> None:
    """Reste de 99 mm (400 - 301) : pas une chute, c'est de la perte."""
    resp = _reprise_plan(301)
    reprise = resp.slits[1]
    assert reprise.source_type == "REUSED_OFFCUT" and reprise.scrap_width == 99
    assert reprise.is_scrap_reusable is False
    assert reprise.suggested_scrap_ref is None
    assert (reprise.scrap_rack_widths_mm, reprise.scrap_rack_loss_mm) == ([], 0)
    # Seul le bout tronçonné en tête 400 × 1 m est rangé (0,40 m²) ; reste 99 × 3 m = perte
    assert resp.reusable_scrap_surface_m2 == 0.40
    assert resp.net_loss_surface_m2 == 0.30


def test_chute_de_chute_only_last_rest_is_ranged() -> None:
    """
    Chute de chute (650, pièces de 100 mm en 3 m, 2,5 m et 2 m) : les restes repris restent « Réemployée »,
    seul le dernier reste (350 mm × 2 m, longueur utile de la reprise #3) est une chute à ranger.
    Perte : 1,95 - 0,75 - 0,70 = 0,50 m² (avant : 1,20 m², le reste de 350 mm y était compté).
    Les rendements ne changent pas : la chute rangée reste de la perte.
    """
    pieces = [
        ShapedPieceModel(id=f"p-{i}", label=f"Dév 100 ({length} m)", dev=100, length=length, quantity=1,
                         material="Alu RAL 9005 0.7")
        for i, length in enumerate([3.0, 2.5, 2.0])
    ]
    resp = run_nesting_optimization(OptimizationRequest(
        material="Alu RAL 9005 0.7", pieces=pieces, available_mother_widths=[650],
    ))
    op1, op2, op3 = resp.slits
    for op in (op1, op2):
        assert op.is_scrap_reusable is False and "Réemployée" in (op.suggested_scrap_ref or "")
        assert (op.scrap_rack_widths_mm, op.scrap_rack_loss_mm) == ([], 0)
    assert op3.is_scrap_reusable is True
    assert op3.suggested_scrap_ref == "CHU-ALU-350-2.0M"
    assert (op3.scrap_rack_widths_mm, op3.scrap_rack_loss_mm) == ([250, 100], 0)
    assert resp.reusable_scrap_surface_m2 == 0.70
    assert resp.net_loss_surface_m2 == 0.50
    assert [s.yield_percent for s in resp.slits] == [38.5, 32.7, 22.2]
    assert resp.material_efficiency_rate == 38.5


def test_ranged_rest_not_sent_to_d365() -> None:
    """
    Envoi D365 de la découpe : seulement les pièces et les feuilles neuves (comme avant).
    Le reste rangé d'une reprise n'est ni une bobine ni une « CHUTE » (chute consommée, saisie dans Bobine).
    """
    pieces = [_zinc("a", 400, 4.0), _zinc("b", 250, 3.0)]
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=pieces, available_mother_widths=[1000],
    ))
    assert resp.slits[1].is_scrap_reusable is True
    # Bobines de la découpe telles que l'interface les envoie (feuilles neuves du récapitulatif)
    coils = [
        CoilSummaryEntry(id=f"cut-{i}", width=f.mother_width, quantity=f.count, unit_length_m=f.mother_length,
                         material=m.material)
        for m in resp.sheets_recap
        for i, f in enumerate(m.formats)
    ]
    order = build_d365_order(
        "CC00000000001",
        [PieceSummaryEntry(id=p.id, dev=p.dev, quantity=p.quantity, unit_length_m=p.length, material=p.material)
         for p in pieces],
        coils,
    )
    assert order.errors == []
    [group] = order.groups
    assert group.coils is not None
    assert [(c.width_mm, c.quantity_m) for c in group.coils] == [(1000, 4.0)]
    assert group.chute_m == 0.0


def test_ranged_chutes_counted_once_random_plans() -> None:
    """
    Sur des centaines de commandes au hasard : une chute à ranger par feuille neuve au plus
    (sa chute, ou le dernier reste de ses reprises), jamais une chute reprise ;
    chaque chute rangée = bandes du rack + reste sous 100 mm ;
    surface à ranger = somme des bandes du rack ; pièces + chutes rangées + perte = surface brute.
    """
    rng = random.Random(20261202)
    lengths = [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 7.5, 9.0]
    ranged_rests = 0
    for case in range(300):
        materials = rng.sample(OFFICIAL_MATERIALS, k=rng.choice([1, 1, 2]))
        pieces = [
            ShapedPieceModel(
                id=f"p{i}", label=f"Pièce {i}", dev=rng.randint(60, 1150), length=rng.choice(lengths),
                quantity=rng.randint(1, 5), material=rng.choice(materials),
                source_type="RACK_SCRAP" if rng.random() < 0.05 else "BOBINE",
            )
            for i in range(rng.randint(1, 30))
        ]
        resp = run_nesting_optimization(OptimizationRequest(
            material=materials[0],
            pieces=pieces,
            use_generated_scraps=rng.random() < 0.9,
            use_workshop_scraps=rng.random() < 0.3,
        ))
        slits = resp.slits
        root_of: list[int] = []
        reused: set[int] = set()
        for k, s in enumerate(slits):
            root = k
            if s.source_type == "REUSED_OFFCUT" and s.source_op_index:
                root = root_of[s.source_op_index - 1]
                reused.add(s.source_op_index - 1)
            root_of.append(root)
        ranged_per_root: dict[int, int] = {}
        ranged_surface = 0.0
        for k, s in enumerate(slits):
            where = f"cas {case}, OP #{k + 1}"
            if not s.is_scrap_reusable:
                assert (s.scrap_rack_widths_mm, s.scrap_rack_loss_mm) == ([], 0), where
                continue
            assert k not in reused, where  # une chute reprise n'est plus à ranger
            assert s.scrap_width >= 100 and s.mother_length >= 1.0, where
            assert (s.suggested_scrap_ref or "").startswith("CHU-"), where
            assert "Réemployée" not in (s.suggested_scrap_ref or ""), where
            assert s.scrap_rack_widths_mm and set(s.scrap_rack_widths_mm) <= set(RACK_SCRAP_WIDTHS), where
            assert sum(s.scrap_rack_widths_mm) + s.scrap_rack_loss_mm == s.scrap_width, where
            assert 0 <= s.scrap_rack_loss_mm < 100, where
            ranged_per_root[root_of[k]] = ranged_per_root.get(root_of[k], 0) + 1
            ranged_surface += sum(s.scrap_rack_widths_mm) / 1000 * s.mother_length
            if s.source_type == "REUSED_OFFCUT":
                ranged_rests += 1
        assert all(n == 1 for n in ranged_per_root.values()), f"cas {case}"
        # Bout tronçonné en tête de chaque reprise (largeur reprise × longueur coupée) : rangé s'il fait
        # au moins 100 mm × 1 m ; il est coupé dans le reste précédent de la chaîne (sa longueur utile)
        head_bands = 0
        for s in slits:
            if s.source_type != "REUSED_OFFCUT":
                continue
            parent = slits[(s.source_op_index or 0) - 1]
            assert s.original_offcut_length == parent.mother_length, f"cas {case}"
            cut_len = s.offcut_cut_length or 0.0
            if s.mother_width >= 100 and cut_len >= 1.0:
                bands = rack_scrap_cut(s.mother_width)[0]
                head_bands += len(bands)
                ranged_surface += sum(bands) / 1000 * cut_len
        assert abs(resp.reusable_scrap_surface_m2 - ranged_surface) <= 0.01, f"cas {case}"
        assert abs(resp.reusable_scrap_surface_m2 - sum(sc.surface_m2 for sc in resp.reusable_scraps)) <= (
            0.005 * len(resp.reusable_scraps) + 0.01
        )  # arrondis de chaque chute
        # Total « Chutes à ranger » : bandes du rack des chutes finales et des bouts tronçonnés (reprises : aucune)
        assert resp.reusable_scrap_bands_count == (
            sum(len(s.scrap_rack_widths_mm) for s in slits) + head_bands
        ), f"cas {case}"
        assert resp.reusable_scrap_bands_count == sum(len(sc.rack_widths_mm) for sc in resp.reusable_scraps)
        rest = resp.total_gross_surface_m2 - resp.total_net_surface_m2 - resp.reusable_scrap_surface_m2
        assert rest >= -0.02, f"cas {case}"  # rien n'est compté deux fois : la perte n'est jamais négative
        assert abs(resp.net_loss_surface_m2 - max(0.0, rest)) <= 0.02, f"cas {case}"
    assert ranged_rests > 20  # le hasard produit bien des restes de reprise rangés


# --- Chutes à ranger découpées en bandes du rack (100, 120, 150, 200, 250 mm) ---


@pytest.mark.parametrize(
    "width, bands, loss",
    [
        (350, (250, 100), 0),
        (300, (200, 100), 0),  # et non 250 + 50 de perte
        (180, (150,), 30),
        (100, (100,), 0),
        (99, (), 99),
    ],
)
def test_rack_scrap_cut_examples(width: int, bands: tuple[int, ...], loss: int) -> None:
    """Découpage d'Antoine : le moins de perte possible, puis les bandes les plus larges."""
    assert rack_scrap_cut(width) == (bands, loss)


def test_rack_scrap_cut_least_loss_every_width() -> None:
    """De 100 à 1200 mm : bandes du rack seulement, de la plus large à la plus étroite, perte < 100 et minimale."""
    reachable = {0}  # largeurs atteignables exactement avec des bandes du rack
    for total in range(1, 1201):
        if any(total - w in reachable for w in RACK_SCRAP_WIDTHS):
            reachable.add(total)
    for width in range(100, 1201):
        bands, loss = rack_scrap_cut(width)
        assert all(b in RACK_SCRAP_WIDTHS for b in bands) and list(bands) == sorted(bands, reverse=True)
        assert sum(bands) + loss == width and 0 <= loss < 100
        assert loss == width - max(r for r in reachable if r <= width)


def test_new_sheet_chute_300_and_180_in_rack_bands() -> None:
    """
    Chute d'une feuille neuve 1000 × 2 m, affichée entière (même référence), rangée en bandes du rack :
    - pièce 700 : chute 300 = 200 + 100, 0,60 m² à ranger, aucune perte ;
    - pièce 820 : chute 180 = 150 + 30 mm de perte : 0,30 m² à ranger, 0,06 m² de perte (avant : 0,36 et 0).
    Rendement inchangé : la chute rangée reste de la perte.
    """
    resp_300 = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=[_zinc("a", 700, 2.0)], available_mother_widths=[1000],
    ))
    [sheet] = resp_300.slits
    assert (sheet.scrap_width, sheet.suggested_scrap_ref) == (300, "CHU-ZN-300-2.0M")
    assert (sheet.scrap_rack_widths_mm, sheet.scrap_rack_loss_mm) == ([200, 100], 0)
    assert (resp_300.reusable_scrap_surface_m2, resp_300.net_loss_surface_m2) == (0.60, 0.0)
    assert resp_300.material_efficiency_rate == 70.0

    resp_180 = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=[_zinc("a", 820, 2.0)], available_mother_widths=[1000],
    ))
    [sheet] = resp_180.slits
    assert (sheet.scrap_width, sheet.suggested_scrap_ref) == (180, "CHU-ZN-180-2.0M")
    assert (sheet.scrap_rack_widths_mm, sheet.scrap_rack_loss_mm) == ([150], 30)
    assert (resp_180.reusable_scrap_surface_m2, resp_180.net_loss_surface_m2) == (0.30, 0.06)
    assert resp_180.material_efficiency_rate == 82.0


def test_reprise_rest_180_in_rack_bands() -> None:
    """
    Reste d'une reprise : feuille 1000 × 4 m (pièce 600), chute 400 reprise pour 220 × 3 m, reste 180 × 3 m.
    Rangé 150 × 3 m = 0,45 m² + bout tronçonné en tête 400 × 1 m (250 + 150) = 0,40 m² ;
    perte = 4,00 - 3,06 (pièces) - 0,85 = 0,09 m² (30 mm × 3 m).
    Totaux : brute = pièces + rangé + perte. Rendement inchangé : (2,4 + 0,66) / 4,0 = 76,5 %.
    """
    resp = _reprise_plan(220)
    reprise = resp.slits[1]
    assert (reprise.source_type, reprise.scrap_width, reprise.suggested_scrap_ref) == (
        "REUSED_OFFCUT", 180, "CHU-ZN-180-3.0M"
    )
    assert (reprise.scrap_rack_widths_mm, reprise.scrap_rack_loss_mm) == ([150], 30)
    assert resp.reusable_scrap_surface_m2 == 0.85
    assert resp.net_loss_surface_m2 == 0.09
    assert resp.total_gross_surface_m2 == pytest.approx(
        resp.total_net_surface_m2 + resp.reusable_scrap_surface_m2 + resp.net_loss_surface_m2
    )
    assert resp.material_efficiency_rate == 76.5


# --- Total « Chutes à ranger » : bandes du rack des chutes finales, jamais les chutes reprises ---


def test_chutes_a_ranger_total_counts_rack_bands() -> None:
    """
    3 chutes entières (180, 200 et 350 mm) = 4 bandes du rack : 150 ; 200 ; 250 + 100.
    m² = 0,15 × 2 + 0,20 × 4 + (0,25 + 0,10) × 3 = 2,15 ; les 30 mm sous 100 vont en perte (0,06 m²).
    """
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("a", 820, 2.0), _zinc("b", 400, 4.0), _zinc("c", 250, 3.0)],
        available_mother_widths=[600, 1000],
    ))
    assert [(s.scrap_width, s.scrap_rack_widths_mm) for s in resp.slits] == [
        (180, [150]), (200, [200]), (350, [250, 100]),
    ]
    assert resp.reusable_scrap_bands_count == 4
    assert resp.reusable_scrap_surface_m2 == 2.15
    assert resp.net_loss_surface_m2 == 0.06


def test_chutes_a_ranger_total_ignores_reused_chutes() -> None:
    """Chute de chute (650, 3 × 100 mm) : chutes 550 et 450 reprises, jamais comptées ; reste 350 = 250 + 100."""
    pieces = [
        ShapedPieceModel(id=f"p-{i}", label=f"Dév 100 ({length} m)", dev=100, length=length, quantity=1,
                         material="Alu RAL 9005 0.7")
        for i, length in enumerate([3.0, 2.5, 2.0])
    ]
    resp = run_nesting_optimization(OptimizationRequest(
        material="Alu RAL 9005 0.7", pieces=pieces, available_mother_widths=[650],
    ))
    assert resp.reusable_scrap_bands_count == 2
    assert resp.reusable_scrap_surface_m2 == 0.70


def test_chutes_a_ranger_total_zero_without_chute() -> None:
    """Feuille pleine (250 + 250 + 500 sur 1000) : rien à ranger."""
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("a", 250, 2.5, 2), _zinc("b", 500, 2.5)],
        available_mother_widths=[1000],
    ))
    assert (resp.reusable_scrap_bands_count, resp.reusable_scrap_surface_m2) == (0, 0.0)


# --- Bout tronçonné en tête d'une reprise : chute à ranger ; poids des chutes calculé par le moteur ---


def test_head_cut_of_reprise_is_ranged_600_x_1m() -> None:
    """
    Chute 600 × 4 m (feuille 1000, pièce 400), pièce 250 × 3 m : bout tronçonné en tête 600 × 1 m
    = 250 + 250 + 100, rangé ; reste 350 × 3 m = 250 + 100. Total : 5 bandes, 1,65 m², perte 0.
    Poids zinc (5,04 kg/m²) : 0,60 × 5,04 = 3,02 kg ; 1,05 × 5,04 = 5,29 kg ; total 8,32 kg.
    """
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("a", 400, 4.0), _zinc("b", 250, 3.0)],
        available_mother_widths=[1000],
    ))
    head, rest = resp.reusable_scraps
    assert (head.ref, head.width_mm, head.length_m) == ("CHU-ZN-600-1.0M", 600, 1.0)
    assert (head.rack_widths_mm, head.rack_loss_mm, head.surface_m2, head.weight_kg) == ([250, 250, 100], 0, 0.6, 3.02)
    assert head.source_label == "Bout tronçonné en tête de OP #2"
    assert (rest.ref, rest.rack_widths_mm, rest.surface_m2, rest.weight_kg) == ("CHU-ZN-350-3.0M", [250, 100], 1.05, 5.29)
    assert (resp.reusable_scrap_bands_count, resp.reusable_scrap_surface_m2) == (5, 1.65)
    assert resp.reusable_scrap_weight_kg == 8.32
    assert resp.net_loss_surface_m2 == 0.0
    assert resp.total_gross_surface_m2 == pytest.approx(
        resp.total_net_surface_m2 + resp.reusable_scrap_surface_m2 + resp.net_loss_surface_m2
    )
    assert resp.material_efficiency_rate == 58.8  # rendement inchangé


def test_head_cut_shorter_than_1m_is_loss() -> None:
    """Pièce 250 × 3,95 m dans la chute 600 × 4 m : bout 600 × 0,05 m, trop court, perte (0,03 m²)."""
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("a", 400, 4.0), _zinc("b", 250, 3.95)],
        available_mother_widths=[1000],
    ))
    assert [sc.source_label for sc in resp.reusable_scraps] == ["Reste de OP #2"]
    assert resp.reusable_scrap_bands_count == 2
    assert resp.net_loss_surface_m2 == 0.03


def test_head_cut_narrower_than_100_is_loss() -> None:
    """
    Feuille 1000 × 4 m (pièce 850) : chute 150. Reprise 70 × 3 m : bout 150 × 1 m rangé (150), reste 80 × 3 m.
    Chute de chute 60 × 2 m dans ce reste de 80 : bout 80 × 1 m (< 100 mm) = perte, reste 20 × 2 m = perte.
    """
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("a", 850, 4.0), _zinc("b", 70, 3.0), _zinc("c", 60, 2.0)],
        available_mother_widths=[1000],
    ))
    assert [s.source_type for s in resp.slits] == ["MOTHER_COIL", "REUSED_OFFCUT", "REUSED_OFFCUT"]
    assert [(s.mother_width, s.offcut_cut_length) for s in resp.slits[1:]] == [(150, 1.0), (80, 1.0)]
    assert [(sc.ref, sc.rack_widths_mm) for sc in resp.reusable_scraps] == [("CHU-ZN-150-1.0M", [150])]
    assert (resp.reusable_scrap_bands_count, resp.reusable_scrap_surface_m2) == (1, 0.15)
    # 4,00 - (3,4 + 0,21 + 0,12) - 0,15 = 0,12 m² (80 × 1 m + 20 × 2 m)
    assert resp.net_loss_surface_m2 == 0.12


def test_chute_de_chute_head_cut_from_previous_rest_no_double_count() -> None:
    """
    Alu 650 laize 1000 : feuille 1000 × 3 m (100), reprises 100 × 2,5 m puis 100 × 2 m.
    Chaque bout est coupé dans le reste précédent : 900 × 0,5 m puis 800 × 0,5 m (trop courts : perte),
    jamais 800 × 1 m (déjà coupé à 2,5 m). Seul le dernier reste 700 × 2 m est rangé.
    Poids alu (1,89 kg/m²) : 1,40 × 1,89 = 2,65 kg.
    """
    resp = run_nesting_optimization(OptimizationRequest(
        material="Alu RAL 7016 0.7",
        pieces=[
            ShapedPieceModel(id=f"p{i}", label=f"p{i}", dev=100, length=ln, quantity=1, material="Alu RAL 7016 0.7")
            for i, ln in enumerate((3.0, 2.5, 2.0))
        ],
        available_mother_widths=[1000],
    ))
    third = resp.slits[2]
    assert (third.mother_width, third.original_offcut_length, third.offcut_cut_length) == (800, 2.5, 0.5)
    assert [(sc.ref, sc.rack_widths_mm, sc.weight_kg) for sc in resp.reusable_scraps] == [
        ("CHU-ALU-700-2.0M", [250, 250, 200], 2.65)
    ]
    assert resp.reusable_scrap_weight_kg == 2.65
    assert resp.total_gross_surface_m2 == pytest.approx(
        resp.total_net_surface_m2 + resp.reusable_scrap_surface_m2 + resp.net_loss_surface_m2
    )


def test_scrap_weight_zinc_and_alu_totals() -> None:
    """Poids des chutes = surface des bandes × poids au m² de la référence matières, total = somme."""
    zinc = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=[_zinc("a", 650, 4.0)], available_mother_widths=[1000],
    ))
    (sc,) = zinc.reusable_scraps
    assert (sc.ref, sc.rack_widths_mm, sc.surface_m2) == ("CHU-ZN-350-4.0M", [250, 100], 1.4)
    assert sc.weight_kg == round(1.4 * resolve_material_spec("Zinc Naturel 0.7").surface_density_kg_m2, 2) == 7.06
    assert zinc.reusable_scrap_weight_kg == 7.06
    alu = run_nesting_optimization(OptimizationRequest(
        material="Alu RAL 7016 0.7",
        pieces=[ShapedPieceModel(id="a", label="a", dev=500, length=2.0, quantity=1, material="Alu RAL 7016 0.7")],
        available_mother_widths=[1000],
    ))
    (sc,) = alu.reusable_scraps
    assert (sc.rack_widths_mm, sc.surface_m2) == ([250, 250], 1.0)
    assert sc.weight_kg == resolve_material_spec("Alu RAL 7016 0.7").surface_density_kg_m2 == 1.89
    assert alu.reusable_scrap_weight_kg == 1.89
    none = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=[_zinc("a", 1000, 4.0)], available_mother_widths=[1000],
    ))
    assert (none.reusable_scraps, none.reusable_scrap_weight_kg) == ([], 0.0)


# --- Plan imprimé au verso : cotes des passes et nature de la chute (cut_positions, scrap_kind) ---


def _strip(piece_id: str, dev: int, qty: int, length: float = 2.0) -> SlitStripModel:
    return SlitStripModel(piece_id=piece_id, label=f"Bande {piece_id}", dev=dev, length=length, qty=qty,
                          material="Zinc Naturel 0.7")


def _assert_cut_positions(resp: OptimizationResponse) -> None:
    """Invariants du plan imprimé, sur chaque tôle de la réponse."""
    for idx, slit in enumerate(resp.slits, start=1):
        cuts = slit.cut_positions
        # Une passe par exemplaire, dans l'ordre de strips
        expected = [(s.piece_id, s.dev, s.length) for s in slit.strips for _ in range(s.qty)]
        assert [(c.piece_id, c.dev, c.length) for c in cuts] == expected
        assert [c.pass_number for c in cuts] == list(range(1, len(cuts) + 1))
        # Contiguës depuis 0, dernière passe = used_width
        assert cuts and cuts[0].x_start_mm == 0
        for prev, cur in zip(cuts, cuts[1:]):
            assert cur.x_start_mm == prev.x_end_mm
        assert all(c.x_end_mm - c.x_start_mm == c.dev for c in cuts)
        assert cuts[-1].x_end_mm == slit.used_width
        assert slit.used_width + slit.scrap_width == slit.mother_width
        # Nature de la chute : décidée par le backend, cohérente avec les champs existants
        if slit.scrap_width == 0:
            assert slit.scrap_kind == "AUCUNE"
        elif slit.scrap_reused_by_op_index is not None:
            assert slit.scrap_kind == "REEMPLOYEE"
            child = resp.slits[slit.scrap_reused_by_op_index - 1]
            assert slit.scrap_reused_by_op_index > idx
            assert child.source_type == "REUSED_OFFCUT" and child.source_op_index == idx
            assert child.mother_width == slit.scrap_width
            assert f"Réemployée dans OP #{slit.scrap_reused_by_op_index})" in (slit.suggested_scrap_ref or "")
        elif slit.is_scrap_reusable:
            assert slit.scrap_kind == "RANGEE" and slit.scrap_rack_widths_mm
        else:
            assert slit.scrap_kind == "PERTE" and not slit.scrap_rack_widths_mm
        if slit.scrap_kind != "REEMPLOYEE":
            assert slit.scrap_reused_by_op_index is None
    # Chaque reprise est pointée par sa tôle d'origine, et une seule fois
    reprises = [i for i, s in enumerate(resp.slits, start=1) if s.source_type == "REUSED_OFFCUT"]
    pointed = [s.scrap_reused_by_op_index for s in resp.slits if s.scrap_reused_by_op_index is not None]
    assert sorted(pointed) == reprises


def test_cut_positions_pure_function() -> None:
    """Passes contiguës depuis 0, une par exemplaire (qty 3 -> 3 passes), ordre de strips ; vide -> []."""
    assert _cut_positions([]) == []
    cuts = _cut_positions([_strip("a", 333, 3), _strip("b", 150, 1, 3.0)])
    assert [(c.pass_number, c.piece_id, c.x_start_mm, c.x_end_mm) for c in cuts] == [
        (1, "a", 0, 333), (2, "a", 333, 666), (3, "a", 666, 999), (4, "b", 999, 1149),
    ]
    assert cuts[3].length == 3.0 and cuts[3].label == "Bande b"


def test_cut_fields_defaults() -> None:
    """Valeurs par défaut : une tôle construite sans les nouveaux champs reste valable."""
    slit = SlitNestResultModel(mother_width=1000, mother_length=2.0, material="Zinc Naturel 0.7",
                               strips=[_strip("a", 250, 4)], used_width=1000, scrap_width=0,
                               is_scrap_reusable=False)
    assert slit.cut_positions == []
    assert slit.scrap_kind == "AUCUNE"
    assert slit.scrap_reused_by_op_index is None


def _nest(pieces: list[ShapedPieceModel], widths: list[int], **kw: object) -> OptimizationResponse:
    return run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7", pieces=pieces, available_mother_widths=widths, **kw,
    ))


def _zn(pid: str, dev: int, length: float, qty: int = 1, material: str = "Zinc Naturel 0.7") -> ShapedPieceModel:
    return ShapedPieceModel(id=pid, label=f"Pièce {pid}", dev=dev, length=length, quantity=qty, bends=2,
                            material=material)


def test_cut_positions_new_sheet_kinds() -> None:
    """Feuille neuve, sans reprise : chute rangée (334) et perte (40) ; feuille pleine : aucune chute."""
    resp = _nest([_zn("a", 333, 3.0, 2), _zn("b", 960, 2.0), _zn("c", 250, 1.0, 4)], [1000],
                 use_generated_scraps=False)
    _assert_cut_positions(resp)
    by_first = {s.strips[0].piece_id: s for s in resp.slits}
    a, b, c = by_first["a"], by_first["b"], by_first["c"]
    assert [(p.x_start_mm, p.x_end_mm) for p in a.cut_positions] == [(0, 333), (333, 666)]
    assert (a.scrap_width, a.scrap_kind, a.scrap_reused_by_op_index) == (334, "RANGEE", None)
    assert (b.scrap_width, b.scrap_kind) == (40, "PERTE")
    assert (c.scrap_width, c.scrap_kind, len(c.cut_positions)) == (0, "AUCUNE", 4)


def test_cut_positions_chute_de_chute_after_sort() -> None:
    """
    Chute de chute 1000 -> 690 -> 345, puis tri par ordre de saisie : la feuille pleine « d », saisie
    en premier, passe devant. Les numéros de reprise suivent le tri : #2 -> #3 -> #4.
    """
    resp = _nest([_zn("d", 1000, 1.0), _zn("a", 310, 3.0), _zn("b", 345, 2.0), _zn("c", 300, 1.5)], [1000])
    _assert_cut_positions(resp)
    s = resp.slits
    assert [(x.mother_width, x.scrap_width) for x in s] == [(1000, 0), (1000, 690), (690, 345), (345, 45)]
    assert [x.source_op_index for x in s] == [None, None, 2, 3]
    assert [x.scrap_reused_by_op_index for x in s] == [None, 3, 4, None]
    assert [x.scrap_kind for x in s] == ["AUCUNE", "REEMPLOYEE", "REEMPLOYEE", "PERTE"]
    # Reprise : cotes depuis 0 de la chute reprise
    assert [(p.x_start_mm, p.x_end_mm) for p in s[2].cut_positions] == [(0, 345)]
    assert [(p.x_start_mm, p.x_end_mm) for p in s[3].cut_positions] == [(0, 300)]


def test_cut_positions_chained_reuse_rangee_at_end() -> None:
    """Chute de chute 650 -> 550 -> 450 -> reste 350 rangé au rack."""
    alu = "Alu RAL 9005 0.7"
    resp = run_nesting_optimization(OptimizationRequest(
        material=alu, pieces=[_zn(f"p{i}", 100, ln, 1, alu) for i, ln in enumerate([3.0, 2.5, 2.0])],
        available_mother_widths=[650],
    ))
    _assert_cut_positions(resp)
    assert [x.scrap_kind for x in resp.slits] == ["REEMPLOYEE", "REEMPLOYEE", "RANGEE"]
    assert [x.scrap_reused_by_op_index for x in resp.slits] == [2, 3, None]


def test_cut_positions_wider_than_mother_widths_2000() -> None:
    """Pièce plus large que les laizes : la tôle prend la largeur de la pièce, jusqu'à 2000 mm."""
    resp = _nest([_zn("w", 1500, 2.0), _zn("x", 2000, 1.0)], [1000])
    _assert_cut_positions(resp)
    widths = {s.strips[0].piece_id: s for s in resp.slits}
    x = widths["x"]
    assert (x.mother_width, x.used_width, x.scrap_width, x.scrap_kind) == (2000, 2000, 0, "AUCUNE")
    assert [(p.x_start_mm, p.x_end_mm) for p in x.cut_positions] == [(0, 2000)]
    assert widths["w"].mother_width == 1500


def test_cut_positions_with_accepted_rack_proposals() -> None:
    """Pièce passée en chute de rack : absente des passes, la tôle recalculée garde ses invariants."""
    pieces = [_zn("p-800", 800, 2.0), _zn("p-120", 120, 3.0)]
    ids = [p.id for p in _nest(pieces, [1000]).workshop_scrap_proposals]
    resp = _nest(pieces, [1000], use_workshop_scraps=True, accepted_proposal_ids=ids)
    _assert_cut_positions(resp)
    assert len(resp.applied_workshop_scraps) == 1
    assert all(p.piece_id != "p-120" for s in resp.slits for p in s.cut_positions)


@pytest.mark.parametrize("seed", [1, 7, 42, 2026])
def test_cut_positions_random_orders(seed: int) -> None:
    """Commandes au hasard, deux matières, reprises et chutes de chute : invariants sur chaque tôle."""
    r = random.Random(seed)
    devs = [150, 175, 187, 200, 250, 285, 300, 333, 375, 400, 450, 500, 600, 1200]
    pieces = [
        _zn(f"p{i}", r.choice(devs), r.choice([1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0]),
            r.choice([1, 1, 2, 3]), r.choice(["Zinc Naturel 0.7", "Alu RAL 7016 0.7"]))
        for i in range(35)
    ]
    resp = run_nesting_optimization(OptimizationRequest(material="Zinc Naturel 0.7", pieces=pieces))
    _assert_cut_positions(resp)


def test_cut_positions_large_order() -> None:
    """Gros volume : une passe par coupe, taille des cotes dans la réponse proportionnelle aux passes."""
    r = random.Random(500)
    pieces = [_zn(f"p{i}", r.choice([150, 200, 250, 333, 400, 500]), r.choice([1.0, 2.0, 3.0, 6.0]),
                  r.choice([1, 2, 4, 10])) for i in range(150)]
    resp = _nest(pieces, [1000])
    _assert_cut_positions(resp)
    passes = sum(len(s.cut_positions) for s in resp.slits)
    assert passes == sum(p.quantity for p in pieces)
    cut_json = sum(len(c.model_dump_json()) for s in resp.slits for c in s.cut_positions)
    assert cut_json < 160 * passes


def test_reprise_head_cut_for_print() -> None:
    """
    Plan imprimé : une reprise raccourcie dit la chute d'origine, ce qu'on tronçonne en tête et ce qu'on garde,
    trois valeurs rendues telles quelles par le moteur (le navigateur ne soustrait rien).
    Zinc laize 1000 : feuille 1000 × 2 m (400), reprise 600 × 1,7 m (250) : chute 2 m, tronçonner 0,3 m.
    Chute de chute 350 × 1,2 m (200) dans le reste de la reprise : chute 1,7 m, tronçonner 0,5 m.
    Feuille neuve : aucune mention (None).
    """
    resp = run_nesting_optimization(OptimizationRequest(
        material="Zinc Naturel 0.7",
        pieces=[_zinc("a", 400, 2.0), _zinc("b", 250, 1.7), _zinc("c", 200, 1.2)],
        available_mother_widths=[1000],
    ))
    assert [
        (s.source_type, s.source_op_index, s.mother_width, s.original_offcut_length, s.offcut_cut_length,
         s.mother_length, s.scrap_reused_by_op_index)
        for s in resp.slits
    ] == [
        ("MOTHER_COIL", None, 1000, None, None, 2.0, 2),
        ("REUSED_OFFCUT", 1, 600, 2.0, 0.3, 1.7, 3),
        ("REUSED_OFFCUT", 2, 350, 1.7, 0.5, 1.2, None),
    ]


def test_reprise_head_cut_random_plans() -> None:
    """
    Sur des commandes au hasard : toute reprise a un bout tronçonné en tête > 0 (une pièce de même longueur
    est dans la même cohorte, jamais reprise pleine longueur), égal à chute d'origine - longueur gardée,
    la chute d'origine étant la longueur de la tôle parente. Feuille neuve : ni chute d'origine ni bout.
    """
    rng = random.Random(20261207)
    lengths = [0.5, 1.0, 1.25, 1.5, 1.7, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0]
    reprises = 0
    for case in range(200):
        materials = rng.sample(OFFICIAL_MATERIALS, k=rng.choice([1, 1, 2]))
        pieces = [
            ShapedPieceModel(
                id=f"p{i}", label=f"Pièce {i}", dev=rng.randint(60, 1150), length=rng.choice(lengths),
                quantity=rng.randint(1, 5), material=rng.choice(materials),
            )
            for i in range(rng.randint(1, 25))
        ]
        resp = run_nesting_optimization(OptimizationRequest(material=materials[0], pieces=pieces))
        for k, s in enumerate(resp.slits, start=1):
            where = f"cas {case}, tôle #{k}"
            if s.source_type == "MOTHER_COIL":
                assert (s.original_offcut_length, s.offcut_cut_length) == (None, None), where
                continue
            reprises += 1
            parent = resp.slits[(s.source_op_index or 0) - 1]
            assert parent.scrap_reused_by_op_index is not None, where
            assert s.original_offcut_length == parent.mother_length, where
            assert s.offcut_cut_length is not None and s.offcut_cut_length > 0, where
            assert s.offcut_cut_length == round_meters(s.original_offcut_length - s.mother_length), where
    assert reprises > 50
