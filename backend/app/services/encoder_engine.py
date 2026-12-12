"""
Moteur d'encodage rapide atelier (FastEncoder) et affectation sur bornes standards.
Spécification technique : Section 2.1 du Cahier des Charges.
"""

from dataclasses import dataclass
from typing import Literal

from app.core.constants import (
    DEV_BOBINE_BOUNDS,
    calculate_surface_m2,
    round_meters,
)
from app.services.material_ref import matched_bound, net_weight_kg, ref_from_text
from app.services.math_parser import evaluate_expression


@dataclass(frozen=True)
class FastEncodingItem:
    raw_input: str
    dev: int
    unit_length_m: float
    quantity: int
    total_length_m: float
    matched_bound: int
    is_chute: bool
    is_auto_breakdown: bool  # Déclenché si quantity == 0
    surface_net_m2: float
    weight_net_kg: float | None  # None : matière sans métal (saisie et envoi seulement)
    material: str  # clé de groupe (nom officiel ou « TYPE · MATIERE · EPAISSEUR »)


def find_matched_bound(dev_mm: float, bounds: tuple[int, ...]) -> int:
    """
    Règle d'affectation du cahier des charges (Section 2.1) :
    'La pièce est cumulée sur la première borne standard B >= dev.
    Si dev dépasse toutes les bornes, elle est affectée à la borne max.'
    Pièces : passer par material_ref.matched_bound (bornes du type de façonnage).
    """
    for bound in bounds:
        if bound >= dev_mm:
            return bound
    return bounds[-1]


def encode_three_fields(
    dev_expr: str,
    quantity: int,
    length_expr: str,
    material_name: str = "Zinc Naturel 0.7",
    length_unit: Literal["m", "mm"] = "m",
) -> FastEncodingItem:
    """
    Saisie en 3 cases (Développement / Quantité / Longueur), chaque case lue séparément :
    une formule de longueur s'applique à une pièce (qté 4, longueur '2+1' -> 4 × 3 m).
    Quantité 0 = auto-métrage : la longueur est alors le métrage total demandé.
    Mode pièce uniquement (développé > 0).
    """
    try:
        evaluated_dev = evaluate_expression(dev_expr)
    except ValueError as exc:
        raise ValueError(f"Développement invalide : {exc}") from exc
    dev_int = round(evaluated_dev)
    if dev_int <= 0:
        raise ValueError("Développement de pièce invalide (> 0 mm requis)")
    if quantity < 0:
        raise ValueError("Quantité invalide")

    try:
        unit_length_m = evaluate_expression(length_expr)
    except ValueError as exc:
        raise ValueError(f"Longueur invalide : {exc}") from exc
    if length_unit == "mm":
        unit_length_m = unit_length_m / 1000.0
    if unit_length_m <= 0:
        raise ValueError("La longueur doit être strictement supérieure à 0")

    is_auto_breakdown = quantity == 0
    total_length_m = round_meters(unit_length_m if is_auto_breakdown else unit_length_m * quantity)
    ref, _ = ref_from_text(material_name)
    return FastEncodingItem(
        raw_input=f"{dev_expr}/{quantity}*{length_expr}",
        dev=dev_int,
        unit_length_m=round_meters(unit_length_m),
        quantity=quantity,
        total_length_m=total_length_m,
        matched_bound=matched_bound(ref, dev_int),
        is_chute=False,
        is_auto_breakdown=is_auto_breakdown,
        surface_net_m2=calculate_surface_m2(float(dev_int), total_length_m),
        weight_net_kg=net_weight_kg(ref, float(dev_int), total_length_m),
        material=ref.key,
    )


def parse_composite_input(
    input_str: str,
    material_name: str = "Zinc Naturel 0.7",
    length_unit: Literal["m", "mm"] = "m",
    preset: Literal["DEV_PIECE", "DEV_BOBINE"] = "DEV_PIECE",
) -> FastEncodingItem:
    """
    Parse une saisie atelier avec barre oblique :
    Formats supportés :
    - '175/8*3' -> dev = 175, longueur évaluée = 24.0 (ou qty=8, len=3)
    - '250/3*2+1.5' -> dev = 250, expression longueur = 3*2+1.5 -> 7.5 m
    - '15+120+40/2.5' -> dev évalué = 175, longueur = 2.5 m
    - '0/4.5' -> chute de longueur 4.5m (autorisée en DEV_BOBINE)
    """
    clean_input = input_str.strip()
    if "/" not in clean_input:
        raise ValueError("Format attendu avec barre oblique : 'développé / longueur' (ex: '250/3*2+1.5' ou '0/4.5')")

    parts = clean_input.split("/", 1)
    dev_part = parts[0].strip()
    rest_part = parts[1].strip()

    # 1. Évaluation du développé
    evaluated_dev = evaluate_expression(dev_part)
    if evaluated_dev < 0:
        raise ValueError(f"Le développé ne peut pas être négatif ({evaluated_dev})")

    dev_int = round(evaluated_dev)
    is_chute = dev_int == 0

    if is_chute and preset != "DEV_BOBINE":
        raise ValueError("Un développé de 0 (chute) est autorisé uniquement en mode DEV_BOBINE")

    # 2. Borne : grille Bobine, ou bornes du type de façonnage de la matière (pièce)
    ref, _ = ref_from_text(material_name)
    if preset == "DEV_BOBINE":
        bound = find_matched_bound(float(dev_int), DEV_BOBINE_BOUNDS)
    else:
        bound = matched_bound(ref, dev_int)

    # 3. Décomposition de la partie longueur / quantité
    # Support des patterns tels que : '8*3' (8 pièces de 3m) ou '3*2+1.5'
    # Si le format est 'quantité * longueur' où quantité est un entier
    quantity = 1
    unit_length_m = 0.0

    # Vérification si on a explicitement 'quantite * longueur'
    if "*" in rest_part and not ("+" in rest_part or "-" in rest_part or "/" in rest_part):
        qty_sub, len_sub = rest_part.split("*", 1)
        try:
            parsed_qty = int(qty_sub.strip())
            parsed_len = evaluate_expression(len_sub.strip())
            if parsed_qty >= 0 and parsed_len > 0:
                quantity = parsed_qty
                unit_length_m = parsed_len
        except (ValueError, ZeroDivisionError):
            quantity = 1
            unit_length_m = evaluate_expression(rest_part)
    else:
        unit_length_m = evaluate_expression(rest_part)

    if length_unit == "mm":
        unit_length_m = unit_length_m / 1000.0

    if unit_length_m <= 0:
        raise ValueError("La longueur doit être strictement supérieure à 0")

    is_auto_breakdown = quantity == 0
    total_length_m = round_meters(unit_length_m if is_auto_breakdown else unit_length_m * quantity)

    # 4. Calculs physiques (masse et surface ; pas de poids sans métal)
    surface_net = calculate_surface_m2(float(dev_int), total_length_m)
    weight_net = net_weight_kg(ref, float(dev_int), total_length_m)

    return FastEncodingItem(
        raw_input=clean_input,
        dev=dev_int,
        unit_length_m=round_meters(unit_length_m),
        quantity=quantity,
        total_length_m=total_length_m,
        matched_bound=bound,
        is_chute=is_chute,
        is_auto_breakdown=is_auto_breakdown,
        surface_net_m2=surface_net,
        weight_net_kg=weight_net,
        material=ref.key,
    )
