# -*- coding: utf-8 -*-
"""
Modèles Pydantic : contrat d'entrée et de sortie de l'API.

POURQUOI tout décrire ici : ces modèles produisent la documentation automatique de
/docs et valident les réponses. Un champ oublié devient une erreur de validation au
lieu d'une réponse silencieusement incomplète.

RÈGLE REPRISE DU CONTRAT DE DONNÉES : chaque objet qui porte une valeur de capteur
porte aussi `donnees_non_calibrees` ou `calibrable`. Il doit être impossible de lire
un chiffre de cette API sans savoir s'il est confirmé par une station de référence.
"""

import os
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator

# Zone servie par l'application quand aucune cible n'est donnée. Définie ici
# plutôt que dans main.py : le schéma en a besoin, et main.py la relit.
# Les autres zones restent accessibles en les nommant explicitement.
ZONE_APPLICATION = os.environ.get("ZONE_APPLICATION", "los_angeles")

Referentiel = Literal["epa", "oms"]
Public = Literal["population_generale", "personnes_sensibles"]
SourceMesures = Literal["nettoyees", "brutes"]
MethodeFusion = Literal["moyenne_simple", "poids_fixes", "poids_adaptatifs"]
StatutSerie = Literal["ok", "periode_vide"]


# =====================================================================
# santé
# =====================================================================
class Sante(BaseModel):
    """État de l'API et de la base."""
    statut: Literal["ok", "degrade"] = Field(description="ok si la base répond")
    api: str = Field(description="Version de l'API")
    base: str = Field(description="État de la connexion PostgreSQL")
    postgis: Optional[str] = Field(default=None, description="Version de PostGIS")
    n_capteurs: Optional[int] = None
    n_mesures: Optional[int] = None
    n_alertes: Optional[int] = None
    detail: Optional[str] = Field(default=None,
                                  description="Explication si statut = degrade")


# =====================================================================
# capteurs
# =====================================================================
class Capteur(BaseModel):
    """Fiche d'un capteur, avec ses garde-fous d'usage."""
    code: str
    nom: Optional[str] = None
    ville: Optional[str] = None
    pays: Optional[str] = None
    type: Optional[str] = Field(default=None, description="reference ou bas_cout")
    calibrable: bool = Field(
        description="Faux quand aucune station de référence co-localisée n'existe : "
                    "les valeurs de ce capteur ne sont pas confirmées")
    fiabilite: str = Field(description="fiable, peu_fiable ou exclu")
    trous_pct: Optional[float] = Field(default=None,
                                       description="Part d'heures manquantes")
    seuil_local: Optional[float] = Field(
        default=None, description="p99 du site, seuil d'anomalie des capteurs non "
                                  "calibrés, en µg/m³")
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    licence: Optional[str] = None
    date_premiere_mesure: Optional[datetime] = None
    date_derniere_mesure: Optional[datetime] = None


class ListeCapteurs(BaseModel):
    n: int
    capteurs: list[Capteur]


# =====================================================================
# séries de mesures
# =====================================================================
class Point(BaseModel):
    """Une heure de la série. `valeur` à null signifie un trou, jamais comblé."""
    ts: datetime
    valeur: Optional[float] = Field(
        default=None, description="µg/m³ ; null = heure manquante, aucune imputation")
    hors_bornes: Optional[bool] = None
    pic_isole: Optional[bool] = None


class SerieMesures(BaseModel):
    """Série d'un capteur. Les trous sont conservés : c'est une règle du projet."""
    statut: StatutSerie
    message: Optional[str] = Field(
        default=None, description="Renseigné quand la période ne contient rien")
    code: str
    calibrable: bool
    fiabilite: str
    source: SourceMesures
    n_points: int
    n_valides: int = Field(description="Heures réellement mesurées")
    trous_pct: float
    points: list[Point]


class PointFusion(BaseModel):
    ts: datetime
    valeur: Optional[float] = None
    n_capteurs: int = Field(description="Capteurs ayant contribué à cette heure")
    poids: dict[str, float] = Field(
        default_factory=dict,
        description="Poids réellement appliqués, par capteur, pour les trois "
                    "méthodes. Ils sont masqués sur les capteurs absents puis "
                    "renormalisés, donc ils somment à 1 (à 1e-6 près, arrondi de "
                    "stockage) dès qu'au moins un capteur mesure. {} quand aucun "
                    "capteur ne mesure à cette heure : la valeur fusionnée est "
                    "alors nulle, car la fusion ne comble pas les trous. "
                    "'moyenne_simple' apparaît comme une fusion à poids égaux, "
                    "ce qui rend les trois méthodes comparables sur un même "
                    "graphique. Produits par etl_07_poids_fusion.py.")


class SerieFusion(BaseModel):
    statut: StatutSerie
    message: Optional[str] = None
    zone: str
    methode: MethodeFusion
    calibrable: bool = Field(
        default=True, description="Vrai : la fusion ne porte que sur des capteurs "
                                 "calibrés contre une référence")
    n_points: int
    n_valides: int
    points: list[PointFusion]


# =====================================================================
# prévisions
# =====================================================================
class Prevision(BaseModel):
    ts_emission: datetime
    horizon_h: int
    ts_cible: datetime
    valeur_prevue: Optional[float] = Field(
        default=None, description="null quand l'historique nécessaire manque")
    modele: str = Field(
        description="« Persistance » à 1 h : elle bat les modèles appris à cet "
                    "horizon (RMSE 1,128 contre 1,176)")
    seuil_pic: float
    pic_annonce: bool


class ReponsePrevisions(BaseModel):
    statut: StatutSerie
    message: Optional[str] = None
    zone: str
    seuil_pic_utilise: Optional[float] = None
    n: int
    previsions: list[Prevision]


class QualitePrevision(BaseModel):
    """Comparaison des prévisions passées aux mesures réelles ET à la persistance."""
    zone: str
    horizon_h: int
    modele: str
    n: int
    mae: Optional[float] = None
    rmse: Optional[float] = None
    biais: Optional[float] = None
    mae_persistance: Optional[float] = None
    rmse_persistance: Optional[float] = None
    gain_rmse_pct: Optional[float] = Field(
        default=None, description="Positif : le modèle fait mieux que la persistance")
    verdict: str = Field(
        description="modele_utile, persistance_meilleure ou indecidable")


class ReponseQualite(BaseModel):
    n: int
    qualite: list[QualitePrevision]


# =====================================================================
# anomalies
# =====================================================================
class Anomalie(BaseModel):
    ts: datetime
    valeur: Optional[float] = None
    seuil: float
    seuil_origine: str = Field(
        description="absolu_35 (données calibrées) ou p99_site (non calibrées) : "
                    "à lire avant la valeur, les deux n'ont pas le même sens")
    depasse_seuil: bool
    score: Optional[float] = Field(
        default=None, description="Score Isolation Forest, informatif")
    anomalie_iforest: bool = Field(
        description="Drapeau du modèle. Hors de Los Angeles il ne déclenche rien : "
                    "entraîné là-bas, il signalait 11 à 18 % des heures au Maroc")


class ReponseAnomalies(BaseModel):
    statut: StatutSerie
    message: Optional[str] = None
    cible: str
    calibrable: bool
    donnees_non_calibrees: bool
    fiabilite: Optional[str] = None
    seuil: Optional[float] = None
    seuil_origine: Optional[str] = None
    n_heures_mesurees: int
    n_anomalies: int
    taux_pct: float
    anomalies: list[Anomalie]


# =====================================================================
# alertes
# =====================================================================
class Alerte(BaseModel):
    id: int
    ts_emission: datetime
    type: str = Field(
        description="sanitaire, anomalie_locale, pic_prevu ou panne_capteur")
    niveau: str = Field(description="info, vigilance ou alerte")
    zone: Optional[str] = None
    ville: Optional[str] = None
    capteur: Optional[str] = None
    message: str
    recommandation: Optional[str] = None
    valeur: Optional[float] = None
    seuil: Optional[float] = None
    horizon_h: Optional[int] = None
    statut: Optional[str] = None
    donnees_non_calibrees: bool = Field(
        description="Vrai : capteur non calibré. Le message porte alors la mention "
                    "« non calibré » et ne contient aucune consigne sanitaire")


class ListeAlertes(BaseModel):
    n: int
    alertes: list[Alerte]


# =====================================================================
# agents
# =====================================================================
class DemandeRun(BaseModel):
    """Entrée de POST /agents/run : exactement une cible, zone ou capteur."""
    zone: Optional[str] = Field(default=None, examples=["los_angeles"])
    code_capteur: Optional[str] = Field(default=None, examples=["pm25_air_main"])
    ts: Optional[datetime] = Field(
        default=None, description="Heure de fin d'analyse ; dernière heure si absent")
    public: Public = "population_generale"
    referentiel: Referentiel = "epa"
    seuil_pic: Any = Field(
        default="relatif", description="'relatif', 'absolu' ou un nombre en µg/m³")
    horizons: list[int] = Field(default=[1, 2, 3])
    publier: bool = Field(
        default=False, description="Faux par défaut : le cycle est calculé et tracé, "
                                  "mais aucune alerte n'est écrite")

    @model_validator(mode="after")
    def une_seule_cible(self):
        # Sans cible, le cycle part sur la zone de l'application : Los Angeles.
        # POURQUOI un défaut plutôt qu'une erreur : la page d'accueil lance ses
        # cycles sur la zone servie, et un corps vide ne doit pas être un piège.
        # Deux cibles restent refusées : un capteur et une zone ne se moyennent
        # pas.
        if self.zone is not None and self.code_capteur is not None:
            raise ValueError("Fournir soit zone, soit code_capteur, pas les deux.")
        if self.zone is None and self.code_capteur is None:
            self.zone = ZONE_APPLICATION
        for h in self.horizons:
            if h not in (1, 2, 3):
                raise ValueError(f"Horizon {h} non entraîné : seuls 1, 2 et 3 h "
                                 f"sont disponibles.")
        return self


class Bulletin(BaseModel):
    """Bulletin citoyen. `conseils` est VIDE sur un capteur non calibré."""
    statut: str
    type_alerte: Optional[str] = None
    niveau_alerte: Optional[str] = None
    niveau_libelle: Optional[str] = Field(
        default=None, description="Libellé du référentiel ; null si non calibré")
    indice_aqi: Optional[int] = None
    valeur: Optional[float] = None
    methode_valeur: Optional[str] = Field(
        default=None, description="nowcast_epa ou valeur_horaire_brute")
    seuil: Optional[float] = None
    conseils: list[str] = Field(
        default_factory=list,
        description="Toujours vide quand non_calibre est vrai : aucune consigne "
                    "sanitaire ne peut être donnée sans station de référence")
    masque: Optional[bool] = None
    fenetres: Optional[str] = None
    message: str
    non_calibre: bool
    fiabilite: Optional[str] = None
    mention_fiabilite: Optional[str] = None
    lieu: Optional[str] = None
    source: Optional[str] = Field(default=None,
                                  description="Référentiel et version des seuils")


class ResultatRun(BaseModel):
    run_id: str
    statut_final: str = Field(description="termine, panne ou incomplet")
    motif_final: Optional[str] = None
    cible: str
    donnees: Optional[dict] = None
    coherence: Optional[dict] = Field(
        default=None, description="statut valide / incoherent / indecidable + raison")
    degradation: Optional[str] = Field(
        default=None, description="Réserve ajoutée au bulletin le cas échéant")
    anomalies: Optional[dict] = None
    previsions: list[Prevision] = Field(default_factory=list)
    qualite_prevision: list[QualitePrevision] = Field(default_factory=list)
    bulletin: Optional[Bulletin] = None
    alertes_ecrites: int = 0
    essais_collecte: int = 0
    essais_calibration: int = 0
    journal: list[str] = Field(default_factory=list)


class Decision(BaseModel):
    """Une ligne de la mémoire des agents."""
    id: int
    parent_id: Optional[int] = None
    ts: datetime
    agent: str
    action: str
    outil: Optional[str] = None
    entree: Optional[dict] = None
    sortie: Optional[dict] = None
    justification: Optional[str] = None
    statut: str
    duree_ms: Optional[int] = None
    zone: Optional[str] = None
    ville: Optional[str] = None


class JournalRun(BaseModel):
    run_id: str
    n: int
    decisions: list[Decision]


class ResumeRun(BaseModel):
    run_id: str
    debut: datetime
    fin: datetime
    etapes: int
    echecs: int


class ListeRuns(BaseModel):
    n: int
    runs: list[ResumeRun]


# =====================================================================
# flux simulé
# =====================================================================
class DemandeFlux(BaseModel):
    """Entrée de POST /flux/start : exactement une cible, zone ou capteur."""
    zone: Optional[str] = Field(default=None, examples=["los_angeles"])
    code: Optional[str] = Field(default=None, examples=["pm25_air_main"])
    debut: Optional[datetime] = None
    fin: Optional[datetime] = None
    pas_h: int = Field(default=1, ge=1, description="Heures livrées par pas")
    pas_max: int = Field(
        default=48, ge=1, le=500,
        description="Borne du rejeu. Un cycle des quatre agents coûte environ "
                    "3,5 s : 48 pas durent donc près de 3 minutes")
    vitesse: float = Field(
        default=0.0, ge=0.0, le=10.0,
        description="Secondes d'attente entre deux pas, pour un affichage lisible")
    referentiel: Referentiel = "epa"
    public: Public = "population_generale"
    horizons: list[int] = Field(default=[1, 2, 3])
    publier: bool = Field(
        default=False,
        description="Faux par défaut : rejouer le passé en publiant daterait des "
                    "alertes anciennes comme si elles venaient d'être émises")

    @model_validator(mode="after")
    def une_seule_cible(self):
        if (self.zone is None) == (self.code is None):
            raise ValueError("Fournir soit zone, soit code, pas les deux.")
        for h in self.horizons:
            if h not in (1, 2, 3):
                raise ValueError(f"Horizon {h} non entraîné : seuls 1, 2 et 3 h "
                                 f"sont disponibles.")
        return self


class VerificationPrevision(BaseModel):
    """Une prévision arrivée à échéance, confrontée à la mesure réelle."""
    horizon_h: int
    ts_emission: datetime
    valeur_prevue: Optional[float] = None
    valeur_reelle: Optional[float] = None
    erreur: Optional[float] = Field(
        default=None, description="Écart absolu en µg/m³ ; null si l'heure visée "
                                  "est un trou")
    modele: Optional[str] = None


class PasFlux(BaseModel):
    """Un pas de rejeu : une heure, un cycle complet des quatre agents."""
    indice: int
    reste: int
    ts: datetime
    valeur_reelle: Optional[float] = None
    statut_final: Optional[str] = None
    motif_final: Optional[str] = None
    coherence: Optional[str] = None
    n_anomalies: Optional[int] = None
    taux_pct: Optional[float] = None
    seuil_origine: Optional[str] = None
    previsions: list[Prevision] = Field(default_factory=list)
    verifications: list[VerificationPrevision] = Field(default_factory=list)
    n_alertes: int = 0
    duree_s: float
    run_id: str
    bulletin_type: Optional[str] = None
    bulletin_niveau: Optional[str] = None
    bulletin_message: Optional[str] = None
    bulletin_non_calibre: Optional[bool] = None
    bulletin_niveau_libelle: Optional[str] = Field(
        default=None, description="Libellé du référentiel (Bon, Modéré...) ; "
                                  "null sur un capteur non calibré")
    bulletin_aqi: Optional[int] = Field(
        default=None, description="Indice AQI ; null sur un capteur non calibré")
    bulletin_conseils: list[str] = Field(
        default_factory=list,
        description="Toujours vide quand bulletin_non_calibre est vrai")


class EtatFlux(BaseModel):
    """État de la simulation : c'est ce que le tableau de bord interroge."""
    statut: Literal["inactif", "en_cours", "arret_demande", "arrete",
                    "termine", "erreur"]
    en_cours: bool
    run_id: Optional[str] = Field(
        default=None, description="Partagé par tous les pas : relisible avec "
                                  "GET /agents/log/{run_id}")
    parametres: Optional[dict] = None
    n_pas: int = 0
    erreur: Optional[str] = None
    pas: list[PasFlux] = Field(default_factory=list)


# =====================================================================
# erreurs
# =====================================================================
class Erreur(BaseModel):
    """Corps de réponse de toute erreur, pour que le client n'ait qu'une forme à lire."""
    erreur: str = Field(description="capteur_inconnu, capteur_exclu, "
                                    "contrat_donnees, periode_invalide ou base")
    detail: str = Field(description="Explication lisible, reprise telle quelle des "
                                    "messages des outils")
    aide: Optional[str] = Field(default=None,
                                description="Ce que le client peut faire à la place")
