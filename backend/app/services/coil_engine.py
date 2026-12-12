"""
Moteur du calculateur Bobine.
- encode_coil_entry : valide et calcule une saisie (largeur / quantité / longueur).
- summarize_coils : regroupe les saisies par largeur × matière, calcule surfaces,
  poids, totaux, résumé ALU/ZINC et chutes par matière (chutes hors totaux).
Fonctions pures, sans dépendance web.
"""

from typing import Literal

from app.core.constants import (
    DEV_BOBINE_BOUNDS,
    calculate_surface_m2,
    D365_COIL_ARTICLE_LABELS,
    D365_COIL_ARTICLES,
    calculate_weight_kg,
    d365_coil_article_codes,
    resolve_material_spec,
    round_meters,
)
from app.models.coils import (
    CoilArticleChoice,
    CoilArticleOption,
    CoilChuteModel,
    CoilEncodeResponse,
    CoilFamilyTotals,
    CoilMaterialTotals,
    CoilRowModel,
    CoilSheetDetail,
    CoilSummaryEntry,
    CoilSummaryResponse,
    CoilTotalsModel,
    MetalFamily,
)
from app.services.math_parser import evaluate_expression
from app.services.reference_service import official_materials_for_width, spec_family


def metal_family(material: str) -> MetalFamily:
    """Famille de métal d'une matière, selon la table officielle des nuances."""
    return spec_family(resolve_material_spec(material))


def is_standard_width(material: str, width: int) -> bool:
    """Largeur de bobine standard pour cette matière (ex. 1100 : seulement en Zinc Naturel 0.8)."""
    return width in resolve_material_spec(material).standard_mother_widths_mm


def d365_quantity_m(length_m: float) -> float:
    """Quantité saisie dans la grille Nomenclature de D365 : mètres, 2 décimales."""
    return round(length_m, 2)


def encode_coil_entry(
    width_expr: str,
    quantity: int,
    length_expr: str,
    length_unit: Literal["m", "mm"] = "m",
    material_name: str = "Zinc Naturel 0.7",
) -> CoilEncodeResponse:
    """
    Valide une saisie bobine.
    Lève ValueError si la largeur, la quantité ou la longueur est invalide,
    ZeroDivisionError en cas de division par zéro dans une expression.
    """
    try:
        width_value = evaluate_expression(width_expr)
    except ValueError as exc:
        raise ValueError(f"Largeur de bobine invalide : {exc}") from exc
    if width_value < 0:
        raise ValueError("Largeur de bobine invalide (en mm, ou 0 pour une chute)")
    width = round(width_value)

    if quantity < 1:
        raise ValueError("Quantité invalide (1 minimum)")

    try:
        length_value = evaluate_expression(length_expr)
    except ValueError as exc:
        raise ValueError(f"Longueur invalide : {exc}") from exc
    unit_length_m = length_value / 1000.0 if length_unit == "mm" else length_value
    unit_length_m = round_meters(unit_length_m)
    if unit_length_m <= 0:
        raise ValueError("La longueur doit être strictement supérieure à 0")

    return CoilEncodeResponse(
        width=width,
        quantity=quantity,
        unit_length_m=unit_length_m,
        total_length_m=round_meters(unit_length_m * quantity),
        material=resolve_material_spec(material_name).name,
        is_chute=width == 0,
        is_standard=is_standard_width(material_name, width),
    )


def _chosen_articles(choices: list[CoilArticleChoice]) -> dict[tuple[int, str], list[str]]:
    """Codes choisis par largeur et matière officielle, sans doublon (plus d'un code = choix contradictoires)."""
    chosen: dict[tuple[int, str], list[str]] = {}
    for choice in choices:
        codes = chosen.setdefault((choice.width, resolve_material_spec(choice.material).name), [])
        if choice.article not in codes:
            codes.append(choice.article)
    return chosen


def _retained_article(material: str, width: int, chosen: list[str]) -> tuple[str | None, str | None]:
    """
    Code AR retenu pour une bobine et message d'erreur : sans choix, le code par défaut (None s'il n'y en a pas).
    Choix inconnu ou contradictoire : pas de code et un message, jamais le code par défaut en silence.
    """
    codes = d365_coil_article_codes(material, width)
    if not chosen:
        return (codes[0] if codes else None), None
    if len(chosen) > 1:
        return None, (
            f"{material} : plusieurs codes choisis pour la bobine {width} ({', '.join(chosen)}). Gardez-en un seul."
        )
    if chosen[0] not in codes:
        return None, (
            f"{material} : code {chosen[0]} inconnu pour la bobine {width}. Choisissez un code de la liste."
        )
    return chosen[0], None


def summarize_coils(
    entries: list[CoilSummaryEntry], coil_articles: list[CoilArticleChoice] | None = None
) -> CoilSummaryResponse:
    """
    Calcule le tableau du calculateur Bobine.
    Les saisies sont attendues de la plus ancienne à la plus récente ;
    le détail des feuilles garde cet ordre.
    coil_articles : codes AR choisis à la place des codes par défaut ; un choix sans bobine est ignoré.
    """
    chosen = _chosen_articles(coil_articles or [])
    groups: dict[tuple[int, str], list[CoilSummaryEntry]] = {}
    chute_groups: dict[str, list[CoilSummaryEntry]] = {}

    for entry in entries:
        # Regroupement par matière officielle (un alias rejoint sa matière)
        material = resolve_material_spec(entry.material).name
        if entry.width == 0:
            chute_groups.setdefault(material, []).append(entry)
        else:
            groups.setdefault((entry.width, material), []).append(entry)

    materials_per_width: dict[int, int] = {}
    for width, _material in groups:
        materials_per_width[width] = materials_per_width.get(width, 0) + 1

    rows: list[CoilRowModel] = []
    for (width, material), group in groups.items():
        length_m = round_meters(sum(e.unit_length_m * e.quantity for e in group))
        density = resolve_material_spec(material).surface_density_kg_m2
        article, article_error = _retained_article(material, width, chosen.get((width, material), []))
        rows.append(
            CoilRowModel(
                width=width,
                material=material,
                family=metal_family(material),
                is_standard=is_standard_width(material, width),
                is_empty=False,
                quantity=sum(e.quantity for e in group),
                length_m=length_m,
                surface_m2=calculate_surface_m2(float(width), length_m),
                weight_kg=calculate_weight_kg(float(width), length_m, density),
                materials_in_width=materials_per_width[width],
                available_materials=official_materials_for_width(width),
                sheets=[
                    CoilSheetDetail(id=e.id, quantity=e.quantity, unit_length_m=e.unit_length_m)
                    for e in group
                ],
                d365_article=article,
                d365_articles=[
                    CoilArticleOption(article=code, label=D365_COIL_ARTICLE_LABELS.get(code), is_default=i == 0)
                    for i, code in enumerate(d365_coil_article_codes(material, width))
                ],
                d365_article_error=article_error,
            )
        )

    # Largeurs standard sans saisie : lignes vides pour garder la grille complète
    for width in DEV_BOBINE_BOUNDS:
        if width not in materials_per_width:
            rows.append(
                CoilRowModel(
                    width=width,
                    material="",
                    family="AUTRE",
                    is_standard=True,
                    is_empty=True,
                    quantity=0,
                    length_m=0.0,
                    surface_m2=0.0,
                    weight_kg=0.0,
                    materials_in_width=0,
                    available_materials=official_materials_for_width(width),
                    sheets=[],
                )
            )

    rows.sort(key=lambda r: (r.width, r.material))

    chutes = [
        CoilChuteModel(
            material=material,
            family=metal_family(material),
            quantity=sum(e.quantity for e in group),
            length_m=round_meters(sum(e.unit_length_m * e.quantity for e in group)),
            sheets=[
                CoilSheetDetail(id=e.id, quantity=e.quantity, unit_length_m=e.unit_length_m)
                for e in group
            ],
        )
        for material, group in sorted(chute_groups.items())
    ]

    filled = [r for r in rows if not r.is_empty]

    def family_totals(family: MetalFamily) -> CoilFamilyTotals:
        selected = [r for r in filled if r.family == family]
        return CoilFamilyTotals(
            quantity=sum(r.quantity for r in selected),
            length_m=round_meters(sum(r.length_m for r in selected)),
            weight_kg=round(sum(r.weight_kg for r in selected), 2),
        )

    # Totaux par matière précise (chutes exclues), triés par nom
    materials = [
        CoilMaterialTotals(
            material=name,
            family=metal_family(name),
            quantity=sum(r.quantity for r in filled if r.material == name),
            length_m=round_meters(sum(r.length_m for r in filled if r.material == name)),
            weight_kg=round(sum(r.weight_kg for r in filled if r.material == name), 2),
        )
        for name in sorted({r.material for r in filled})
    ]

    totals = CoilTotalsModel(
        quantity=sum(r.quantity for r in filled),
        length_m=round_meters(sum(r.length_m for r in filled)),
        surface_m2=round(sum(r.surface_m2 for r in filled), 2),
        weight_kg=round(sum(r.weight_kg for r in filled), 2),
        chutes_quantity=sum(c.quantity for c in chutes),
        chutes_length_m=round_meters(sum(c.length_m for c in chutes)),
    )

    return CoilSummaryResponse(
        rows=rows,
        chutes=chutes,
        totals=totals,
        alu=family_totals("ALU"),
        zinc=family_totals("ZINC"),
        materials=materials,
        standard_widths=list(DEV_BOBINE_BOUNDS),
        # Lignes qui partiront vers D365 (code AR et quantité arrondie > 0)
        d365_coils_to_send=sum(
            1 for r in filled if r.d365_article is not None and d365_quantity_m(r.length_m) > 0
        ),
        d365_chutes_to_send=sum(
            1 for c in chutes if c.material in D365_COIL_ARTICLES and d365_quantity_m(c.length_m) > 0
        ),
    )
