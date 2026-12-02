"""
Routes API pour l'optimisation, calepinage et encodage rapide.
Spécification technique : Section 4.3 du Cahier des Charges.
"""

from fastapi import APIRouter, HTTPException, Response, status
from app.core.constants import OFFICIAL_MATERIALS
from app.models.coils import (
    CoilEncodeRequest,
    CoilEncodeResponse,
    CoilSummaryRequest,
    CoilSummaryResponse,
)
from app.models.d365_order import D365OrderRequest, D365OrderResponse
from app.models.optimizer import (
    AutoBreakdownRequest,
    AutoPieceBreakdownResponse,
    OptimizationRequest,
    OptimizationResponse,
)
from app.models.pieces import FastEncoderEntryResponse, FastEncoderInputRequest
from app.models.pieces_summary import (
    PiecesEncodeRequest,
    PiecesEncodeResponse,
    PiecesSummaryRequest,
    PiecesSummaryResponse,
)
from app.models.reference import ReferenceResponse
from app.services.breakdown_engine import resolve_auto_piece_breakdown
from app.services.coil_engine import encode_coil_entry, summarize_coils
from app.services.d365_order import build_d365_order
from app.services.encoder_engine import encode_three_fields, parse_composite_input
from app.services.nesting_engine import run_nesting_optimization
from app.services.pieces_engine import encode_pieces, summarize_pieces
from app.services.reference_service import build_reference
from app.services.sheet_generator import generate_workshop_sheet_html

router = APIRouter(prefix="/optimizer", tags=["Optimiseur & Calepinage"])


@router.get(
    "/materials",
    response_model=list[str],
    status_code=status.HTTP_200_OK,
    summary="Liste officielle des matières autorisées Facozinc",
)
def get_materials_endpoint() -> list[str]:
    """
    Retourne la liste stricte des matières et finitions officielles d'atelier.
    """
    return list(OFFICIAL_MATERIALS)


@router.get(
    "/reference",
    response_model=ReferenceResponse,
    status_code=status.HTTP_200_OK,
    summary="Données de référence atelier (matières, largeurs de bobines, bornes)",
)
def get_reference_endpoint() -> ReferenceResponse:
    """
    Matières officielles avec famille, épaisseur, densité et largeurs de bobines,
    bornes du calculateur Pièce, grille Bobine et largeurs de chutes de rack.
    """
    return build_reference()


@router.post(
    "/auto-breakdown",
    response_model=AutoPieceBreakdownResponse,
    status_code=status.HTTP_200_OK,
    summary="Auto-calepinage du métrage linéaire sans quantité",
)
def auto_breakdown_endpoint(request: AutoBreakdownRequest) -> AutoPieceBreakdownResponse:
    """
    Exécute l'algorithme d'auto-métrage (Section 3.2) pour proposer les découpages
    d'atelier optimaux (0 chute / standards plieuse / alignement pièces existantes).
    """
    try:
        return resolve_auto_piece_breakdown(
            total_meters=request.total_meters,
            current_pieces=request.current_pieces,
            target_material=request.target_material,
            forced_length=request.forced_length,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Erreur lors du calcul d'auto-calepinage : {exc}",
        ) from exc


@router.post(
    "/calculate",
    response_model=OptimizationResponse,
    status_code=status.HTTP_200_OK,
    summary="Calcul d'imbrication et refente longitudinale (Nesting 1D/2D)",
)
def calculate_nesting_endpoint(request: OptimizationRequest) -> OptimizationResponse:
    """
    Exécute le moteur de refente sur tôles mères et chutes de rack (Section 3.3).
    Garantit la ségrégation par matière et calcule les métriques de synthèse d'atelier.
    """
    if not request.pieces:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La liste des pièces à usiner ne peut pas être vide.",
        )

    try:
        return run_nesting_optimization(request)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors de l'optimisation de refente : {exc}",
        ) from exc


@router.post(
    "/quick-encode",
    response_model=FastEncoderEntryResponse,
    status_code=status.HTTP_200_OK,
    summary="Analyse et validation d'une saisie rapide atelier (FastEncoder)",
)
def quick_encode_endpoint(request: FastEncoderInputRequest) -> FastEncoderEntryResponse:
    """
    Décode une expression d'atelier (ex: '175/8*3' ou '250/3*2+1.5') et affecte
    sur la première borne standard B >= dev.
    """
    try:
        if request.dev_expr is not None and request.dev_expr.strip():
            item = encode_three_fields(
                dev_expr=request.dev_expr,
                quantity=1 if request.quantity is None else request.quantity,
                length_expr=request.length_expr or "",
                material_name=request.material,
                length_unit=request.length_unit,
            )
        else:
            item = parse_composite_input(
                input_str=request.raw_input,
                material_name=request.material,
                length_unit=request.length_unit,
                preset=request.preset,
            )
        return FastEncoderEntryResponse(
            raw_input=item.raw_input,
            dev=item.dev,
            unit_length_m=item.unit_length_m,
            quantity=item.quantity,
            total_length_m=item.total_length_m,
            matched_bound=item.matched_bound,
            is_chute=item.is_chute,
            is_auto_breakdown=item.is_auto_breakdown,
            surface_net_m2=item.surface_net_m2,
            weight_net_kg=item.weight_net_kg,
            material=item.material,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except ZeroDivisionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Division par zéro dans l'expression arithmétique",
        ) from exc


@router.post(
    "/pieces-encode",
    response_model=PiecesEncodeResponse,
    status_code=status.HTTP_200_OK,
    summary="Validation et calcul d'un lot de pièces déjà décomposées (import IA, auto-métrage)",
)
def pieces_encode_endpoint(request: PiecesEncodeRequest) -> PiecesEncodeResponse:
    """
    Valide chaque pièce (développé, quantité, longueur unitaire, matière) et calcule
    borne, métrage, surface et poids, comme une saisie rapide.
    """
    try:
        return PiecesEncodeResponse(entries=encode_pieces(request.items))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.post(
    "/pieces-summary",
    response_model=PiecesSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Tableau du calculateur Pièce (vue par développement, grille des bornes, totaux)",
)
def pieces_summary_endpoint(request: PiecesSummaryRequest) -> PiecesSummaryResponse:
    """
    Regroupe les saisies par développement et par borne, calcule surfaces, poids,
    parts en %, totaux par matière et par famille, et les repères « même développement ».
    """
    return summarize_pieces(request.entries)


@router.post(
    "/coil-encode",
    response_model=CoilEncodeResponse,
    status_code=status.HTTP_200_OK,
    summary="Validation et calcul d'une saisie du calculateur Bobine",
)
def coil_encode_endpoint(request: CoilEncodeRequest) -> CoilEncodeResponse:
    """
    Valide une saisie bobine (largeur en mm, 0 = chute / quantité / longueur)
    et calcule la longueur unitaire et le métrage total.
    """
    try:
        return encode_coil_entry(
            width_expr=request.width,
            quantity=request.quantity,
            length_expr=request.length,
            length_unit=request.length_unit,
            material_name=request.material,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except ZeroDivisionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Division par zéro dans l'expression arithmétique",
        ) from exc


@router.post(
    "/coil-summary",
    response_model=CoilSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="Tableau récapitulatif du calculateur Bobine",
)
def coil_summary_endpoint(request: CoilSummaryRequest) -> CoilSummaryResponse:
    """
    Regroupe les saisies bobines par largeur × matière (métrage, surface, poids),
    calcule les totaux, le résumé ALU/ZINC et les chutes par matière (hors totaux).
    cut_entries (bobines de la découpe) : ajoutées aux saisies, pour les comptes de l'envoi.
    """
    return summarize_coils(request.entries + request.cut_entries)


@router.post(
    "/d365-order",
    response_model=D365OrderResponse,
    response_model_exclude_unset=True,
    status_code=status.HTTP_200_OK,
    summary="Commande pour l'extension D365 : pièces (DEV) et bobines par matière",
)
def d365_order_endpoint(request: D365OrderRequest) -> D365OrderResponse:
    """
    Assemble la commande envoyée vers l'extension « Façonote → D365 » : un groupe par matière
    avec les longueurs DEV (pieces-summary) et les bobines à saisir (coil-summary, codes AR).
    Pièces seules : version 1, groupes identiques au message d'avant. errors non vide = envoi refusé.
    """
    return build_d365_order(
        request.order_number, request.pieces, request.coils, request.cut_coils, request.cut_chute_pieces
    )


@router.post(
    "/print-sheet",
    response_class=Response,
    status_code=status.HTTP_200_OK,
    summary="Génère la fiche de débit atelier A4 normalisée (HTML/Print)",
)
def print_sheet_endpoint(request: OptimizationRequest) -> Response:
    """
    Génère la fiche de débit d'atelier A4 (Section 2.5) prête pour l'impression
    au massicot et à la plieuse avec nomenclature, bon de sortie et récapitulatif.
    """
    if not request.pieces:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La liste des pièces ne peut pas être vide pour générer la fiche de débit.",
        )

    try:
        opt_result = run_nesting_optimization(request)
        html_sheet = generate_workshop_sheet_html(
            client_name=request.client_name,
            chantier_ref=request.chantier_ref,
            pieces=request.pieces,
            optimization=opt_result,
        )
        return Response(content=html_sheet, media_type="text/html")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erreur lors de la génération de la fiche de débit : {exc}",
        ) from exc
