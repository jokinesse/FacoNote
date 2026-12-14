"""
Récapitulatif des feuilles / bobines mères à sortir du magasin, par matière et par format.
Calculé à partir des opérations de refente du moteur d'imbrication.
Les reprises sur chutes déjà sorties (REUSED_OFFCUT) ne demandent pas de nouvelle feuille.
build_cut_coils en tire les bobines et chutes de la découpe envoyées vers D365.
"""

from app.core.constants import calculate_surface_m2, resolve_material_spec, round_meters
from app.models.coils import CoilSummaryEntry
from app.models.optimizer import (
    AppliedWorkshopScrapModel,
    SheetFormatRecapModel,
    SheetPieceCountModel,
    SheetsCumulMaterialModel,
    SheetsCumulWidthModel,
    SheetsRecapMaterialModel,
    SheetsRecapTotalsModel,
    SlitNestResultModel,
    StockRecapResponse,
)
from app.models.pieces_summary import PieceSummaryEntry


def build_sheets_recap(
    slits: list[SlitNestResultModel],
) -> tuple[list[SheetsRecapMaterialModel], SheetsRecapTotalsModel]:
    """Regroupe les feuilles mères neuves par matière puis par format (largeur × longueur)."""
    by_material: dict[str, dict[tuple[int, float], list[SlitNestResultModel]]] = {}
    for slit in slits:
        if slit.source_type == "REUSED_OFFCUT":
            continue
        formats = by_material.setdefault(slit.material, {})
        formats.setdefault((slit.mother_width, slit.mother_length), []).append(slit)

    materials: list[SheetsRecapMaterialModel] = []
    for material, formats in by_material.items():
        density = resolve_material_spec(material).surface_density_kg_m2
        format_models: list[SheetFormatRecapModel] = []
        # Du plus grand au plus petit : largeur, puis longueur
        for (width, length), sheets in sorted(formats.items(), key=lambda kv: (-kv[0][0], -kv[0][1])):
            count = len(sheets)
            total_length = round_meters(length * count)
            surface = calculate_surface_m2(float(width), total_length)
            pieces: dict[tuple[str, int], int] = {}
            for sheet in sheets:
                for strip in sheet.strips:
                    key = (strip.label, strip.dev)
                    pieces[key] = pieces.get(key, 0) + (strip.qty or 1)
            format_models.append(
                SheetFormatRecapModel(
                    mother_width=width,
                    mother_length=length,
                    count=count,
                    total_length_m=total_length,
                    total_surface_m2=surface,
                    total_weight_kg=round(surface * density, 2),
                    pieces=[
                        SheetPieceCountModel(label=label, dev=dev, count=n)
                        for (label, dev), n in pieces.items()
                    ],
                )
            )
        materials.append(_material_recap(material, density, format_models))
    return materials, _recap_totals(materials)


def _material_recap(
    material: str, density: float, formats: list[SheetFormatRecapModel]
) -> SheetsRecapMaterialModel:
    return SheetsRecapMaterialModel(
        material=material,
        surface_density_kg_m2=density,
        total_sheets=sum(f.count for f in formats),
        total_length_m=round_meters(sum(f.total_length_m for f in formats)),
        total_surface_m2=round(sum(f.total_surface_m2 for f in formats), 2),
        total_weight_kg=round(sum(f.total_weight_kg for f in formats), 2),
        formats=formats,
    )


def _recap_totals(materials: list[SheetsRecapMaterialModel]) -> SheetsRecapTotalsModel:
    return SheetsRecapTotalsModel(
        total_sheets=sum(m.total_sheets for m in materials),
        total_length_m=round_meters(sum(m.total_length_m for m in materials)),
        total_surface_m2=round(sum(m.total_surface_m2 for m in materials), 2),
        total_weight_kg=round(sum(m.total_weight_kg for m in materials), 2),
    )


def build_stock_recap(
    cut_recap: list[SheetsRecapMaterialModel], coils: list[CoilSummaryEntry]
) -> StockRecapResponse:
    """
    Toutes les feuilles à sortir du stock : celles de la découpe (sheets_recap) et les bobines saisies à la
    main. Une bobine saisie garde sa propre ligne de format, sans pièce débitée (pieces vide). Les chutes
    (largeur 0) ne sortent pas du stock de bobines : ignorées.
    """
    by_hand: dict[str, dict[tuple[int, float], int]] = {}
    for coil in coils:
        if coil.width > 0:
            formats = by_hand.setdefault(resolve_material_spec(coil.material).name, {})
            key = (coil.width, coil.unit_length_m)
            formats[key] = formats.get(key, 0) + coil.quantity
    cut_by_material = {m.material: m for m in cut_recap}

    materials: list[SheetsRecapMaterialModel] = []
    for material in dict.fromkeys([*cut_by_material, *by_hand]):  # découpe d'abord, ordre gardé
        density = resolve_material_spec(material).surface_density_kg_m2
        cut = cut_by_material.get(material)
        all_formats = list(cut.formats) if cut else []
        for (width, length), count in by_hand.get(material, {}).items():
            total_length = round_meters(length * count)
            surface = calculate_surface_m2(float(width), total_length)
            all_formats.append(
                SheetFormatRecapModel(
                    mother_width=width,
                    mother_length=length,
                    count=count,
                    total_length_m=total_length,
                    total_surface_m2=surface,
                    total_weight_kg=round(surface * density, 2),
                    pieces=[],
                )
            )
        all_formats.sort(key=lambda f: (-f.mother_width, -f.mother_length))
        materials.append(_material_recap(material, density, all_formats))
    return StockRecapResponse(
        materials=materials,
        totals=_recap_totals(materials),
        cumul=build_sheets_cumul(materials),
        manual_sheets=sum(sum(formats.values()) for formats in by_hand.values()),
    )


def build_sheets_cumul(materials: list[SheetsRecapMaterialModel]) -> list[SheetsCumulMaterialModel]:
    """Cumule les longueurs de toutes les feuilles par matière puis par borne, de la plus large à la plus étroite."""
    result: list[SheetsCumulMaterialModel] = []
    for mat in materials:
        by_width: dict[int, list[SheetFormatRecapModel]] = {}
        for fmt in mat.formats:
            by_width.setdefault(fmt.mother_width, []).append(fmt)
        widths = [
            SheetsCumulWidthModel(
                mother_width=width,
                total_length_m=round_meters(sum(f.total_length_m for f in fmts)),
                total_sheets=sum(f.count for f in fmts),
                total_weight_kg=round(sum(f.total_weight_kg for f in fmts), 2),
            )
            for width, fmts in sorted(by_width.items(), key=lambda kv: -kv[0])
        ]
        result.append(
            SheetsCumulMaterialModel(
                material=mat.material,
                total_length_m=mat.total_length_m,
                total_sheets=mat.total_sheets,
                total_weight_kg=mat.total_weight_kg,
                widths=widths,
            )
        )
    return result


# Plafond de CoilSummaryEntry.quantity / PieceSummaryEntry.quantity : au-delà, l'entrée est coupée en plusieurs
_MAX_ENTRY_QUANTITY = 10000


def _split_quantity(count: int) -> list[int]:
    """Coupe un nombre en parts de _MAX_ENTRY_QUANTITY au plus (somme inchangée)."""
    parts = [_MAX_ENTRY_QUANTITY] * (count // _MAX_ENTRY_QUANTITY)
    if count % _MAX_ENTRY_QUANTITY:
        parts.append(count % _MAX_ENTRY_QUANTITY)
    return parts


def build_cut_coils(
    sheets_recap: list[SheetsRecapMaterialModel],
    applied_scraps: list[AppliedWorkshopScrapModel],
) -> tuple[list[CoilSummaryEntry], list[PieceSummaryEntry]]:
    """
    Bobines et chutes de la découpe, au format des saisies Bobine (pour coil-summary et d365-order).
    - Feuilles neuves : une entrée par format (largeur × longueur, nombre de feuilles), dans l'ordre
      de sheets_recap, ids cut-s-N.
    - Pièces prises dans les chutes de l'atelier (passées à la main, ou propositions acceptées) :
      une chute (largeur 0) par matière et longueur, quantité = nombre de pièces, ids cut-c-N.
      Elle devient la ligne CHUTE de la matière (longueur × nombre, en mètres) dans d365-order.
    - Les mêmes pièces, par matière, développé et longueur (ids cut-p-N) : d365-order vérifie qu'elles sont
      dans la saisie (elles restent dans les DEV).
    Ids courts (≤ 64 caractères), sans nom de matière.
    """
    coils: list[CoilSummaryEntry] = []
    for mat in sheets_recap:
        for fmt in mat.formats:
            for count in _split_quantity(fmt.count):
                coils.append(
                    CoilSummaryEntry(
                        id=f"cut-s-{len(coils) + 1}",
                        width=fmt.mother_width,
                        quantity=count,
                        unit_length_m=fmt.mother_length,
                        material=mat.material,
                    )
                )

    # Ordre d'apparition gardé (matière, puis longueur ou développé)
    chutes: dict[tuple[str, float], int] = {}
    chute_pieces: dict[tuple[str, int, float], int] = {}
    for scrap in applied_scraps:
        chutes[(scrap.material, scrap.piece_length)] = chutes.get((scrap.material, scrap.piece_length), 0) + 1
        key = (scrap.material, scrap.piece_dev, scrap.piece_length)
        chute_pieces[key] = chute_pieces.get(key, 0) + 1

    n = 0
    for (material, length), total in chutes.items():
        for count in _split_quantity(total):
            n += 1
            coils.append(
                CoilSummaryEntry(id=f"cut-c-{n}", width=0, quantity=count, unit_length_m=length, material=material)
            )

    pieces: list[PieceSummaryEntry] = []
    for (material, dev, length), total in chute_pieces.items():
        for count in _split_quantity(total):
            pieces.append(
                PieceSummaryEntry(
                    id=f"cut-p-{len(pieces) + 1}", dev=dev, quantity=count, unit_length_m=length, material=material
                )
            )
    return coils, pieces
