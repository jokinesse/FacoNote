"""
Modèles Pydantic v2 pour l'authentification Administrateur du Stress Lab.
"""

from pydantic import BaseModel, ConfigDict, Field


class AdminAuthRequest(BaseModel):
    """Requête d'authentification ou d'initialisation du mot de passe administrateur."""

    model_config = ConfigDict(extra="forbid")

    password: str = Field(..., min_length=1, max_length=256, description="Mot de passe administrateur")


class AdminTokenResponse(BaseModel):
    """Réponse contenant le jeton signé éphémère 256 bits."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(..., description="Jeton HMAC-SHA256 à passer dans l'en-tête X-Admin-Token")
    expires_at: float = Field(..., description="Horodatage UNIX d'expiration")
    ttl_sec: int = Field(..., description="Durée de validité restante en secondes")


class AdminStatusResponse(BaseModel):
    """État de configuration et de session du coffre-fort administrateur."""

    model_config = ConfigDict(extra="forbid")

    configured: bool = Field(..., description="True si une empreinte scrypt est présente sur le serveur")
    authenticated: bool = Field(..., description="True si le jeton X-Admin-Token fourni est valide")
    expires_in_sec: int = Field(0, description="Secondes restantes avant expiration de la session")
    locked_out: bool = Field(False, description="True si l'IP est temporairement bannie pour bruteforce")
    retry_after_sec: int = Field(0, description="Secondes restantes avant levée du bannissement IP")


class ClientSearchRequest(BaseModel):
    """Texte cherché, envoyé dans le corps pour ne jamais figurer dans une URL."""

    model_config = ConfigDict(extra="forbid")

    q: str = Field(..., min_length=2, max_length=80, description="Nom, alias ou écriture approchée")


class ClientSearchHit(BaseModel):
    """Un compte client proche de la recherche."""

    model_config = ConfigDict(extra="forbid")

    score: int = Field(..., ge=0, le=100, description="Ressemblance en pour cent")
    nom: str = Field(..., description="Nom officiel du compte client")
    alias: str = Field("", description="Nom d'usage, vide s'il n'y en a pas")


class ClientSearchResult(BaseModel):
    """Résultat de la recherche client du mode admin (3 lignes au plus)."""

    model_config = ConfigDict(extra="forbid")

    available: bool = Field(..., description="False si la liste des clients est absente ou illisible")
    proche: bool = Field(..., description="True si le meilleur score atteint 60 %")
    results: list[ClientSearchHit] = Field(default_factory=list, max_length=3)
