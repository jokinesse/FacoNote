"""
Longueurs de feuille : coupe d'une longueur en parts égales de MAX_SHEET_LENGTH_M au plus.
Module neutre (dépend seulement des constantes) : partagé par le moteur de découpe et la feuille seule.
"""

from app.core.constants import MAX_SHEET_LENGTH_M, round_meters


def split_to_max_sheet_length(length_m: float, max_length_m: float = MAX_SHEET_LENGTH_M) -> list[float]:
    """
    Coupe une longueur en parts égales de max_length_m au plus (pas de marge).
    Ex. : 8 m -> [4, 4] ; 13 m -> [4.333, 4.333, 4.334] ; 6 m -> [6].
    La dernière part absorbe l'arrondi pour que la somme reste exacte.
    """
    total = round_meters(length_m)
    if total <= max_length_m:
        return [total]
    parts = int(-(-total // max_length_m))  # arrondi supérieur
    part = round_meters(total / parts)
    return [part] * (parts - 1) + [round_meters(total - part * (parts - 1))]
