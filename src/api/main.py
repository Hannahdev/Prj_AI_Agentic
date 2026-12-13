# -*- coding: utf-8 -*-
"""
API HTTP du projet : expose les outils et les agents, sans une ligne de SQL.

RÈGLE DE CONSTRUCTION : aucune route n'écrit de requête SQL ni ne charge un modèle.
Tout passe par src/tools/ et src/agents/. C'est ce qui garantit que le contrat de
db/CONTRAT_DONNEES.md s'applique aussi par HTTP, et non seulement en Python.

CONSÉQUENCE VISIBLE DANS CHAQUE RÉPONSE : tout objet qui porte une valeur de capteur
porte aussi `calibrable` ou `donnees_non_calibrees`. Il est impossible de lire un
chiffre de cette API sans savoir s'il est confirmé par une station de référence. Et
aucun conseil sanitaire n'accompagne jamais une donnée non calibrée : le champ
`conseils` du bulletin est alors vide.

Lancement :
    uvicorn src.api.main:app --reload
    http://127.0.0.1:8000/docs
"""

import os
from datetime import datetime
from typing import Optional

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Path, Query
from fastapi.middleware.cors import CORSMiddleware

from src.agents import construire_graphe, executer
from src.tools import (CapteurExclu, CapteurInconnu, ErreurContrat, capteurs_actifs,
                       decrire_capteur, derniers_runs, detecter_anomalies,
                       evaluer_previsions, lire_alertes, lire_fusion, lire_mesures,
                       prevoir, relire_run, resume_fiabilite, seuils_pic)

from . import schemas as sc
from .flux_service import SIMULATION
from .deps import (VERSION, etat_base, message_periode_vide, obtenir_connexion,
                   traduire, verifier_periode)

app = FastAPI(
    title="API — détection et prévision de la pollution de l'air",
    version=VERSION,
    description=(
        "Sujet 31 : agent de détection et de prévision de la pollution de l'air par "
        "fusion de capteurs.\n\n"
        "**Règle à connaître avant de lire un chiffre.** Les capteurs de Los Angeles "
        "sont calibrés contre une station de référence co-localisée (AirNow, à "
        "0,01 km). Les capteurs sans référence co-localisée — ceux du Maroc, gardés "
        "en base pour les travaux de calibration croisée — ne sont pas "
        "confirmés. Chaque réponse porte donc `calibrable` ou "
        "`donnees_non_calibrees`, et aucune consigne sanitaire n'est jamais émise "
        "sur une donnée non calibrée.\n\n"
        "**Les trous ne sont jamais comblés.** Une heure sans mesure vaut `null`, "
        "partout. Aucune imputation dans tout le projet."),
)

# Ouvert en développement, pour que le dashboard puisse appeler l'API localement.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])

REPONSES_ERREUR = {404: {"model": sc.Erreur}, 409: {"model": sc.Erreur},
                   422: {"model": sc.Erreur}, 503: {"model": sc.Erreur}}

# =====================================================================
# périmètre de l'application
# =====================================================================
# L'application sert LOS ANGELES. Quand une route de lecture est appelée sans
# aucun filtre de lieu, elle répond donc pour Los Angeles.
#
# POURQUOI ce n'est PAS une suppression : les capteurs marocains restent en
# base, restent collectés par les scripts ETL, et restent interrogeables par
# l'API — il suffit de nommer le lieu (`?ville=Marrakech`) ou de demander tout
# le catalogue (`?ville=toutes`, `?zone=toutes`). On borne un défaut, on ne
# retire pas une donnée : les travaux de calibration croisée du projet restent
# rejouables.
ZONE_APPLICATION = sc.ZONE_APPLICATION
VILLE_APPLICATION = os.environ.get("VILLE_APPLICATION", "Los Angeles")
# Les mots qui lèvent la restriction, en français comme en anglais.
SANS_RESTRICTION = {"toutes", "tous", "toute", "all", "*"}


def _hors_perimetre(valeur: Optional[str]) -> bool:
    """Vrai si l'appelant demande explicitement tout le catalogue."""
    return bool(valeur) and valeur.strip().lower() in SANS_RESTRICTION

# Le graphe d'agents est compilé une fois par connexion, puis réutilisé.
_graphes = {}


def _graphe_pour(conn):
    """Graphe compilé, mis en cache par connexion (usage interne)."""
    cle = id(conn)
    if cle not in _graphes:
        _graphes.clear()          # une seule connexion vit à la fois
        _graphes[cle] = construire_graphe(conn)
    return _graphes[cle]


def _nombre(valeur):
    """NaN de pandas -> None, pour que le JSON reste valide (usage interne)."""
    if valeur is None:
        return None
    try:
        if pd.isna(valeur):
            return None
    except (TypeError, ValueError):
        return valeur
    return float(valeur)


# =====================================================================
# /health
# =====================================================================
@app.get("/health", response_model=sc.Sante, tags=["santé"],
         summary="État de l'API et de la base")
def health(conn=Depends(obtenir_connexion)):
    """Vérifie que l'API répond et que la base est joignable et chargée.

    Renvoie toujours 200 : c'est le champ `statut` qui dit si tout va bien. Un code
    d'erreur HTTP empêcherait un tableau de bord d'afficher la cause du problème.
    """
    try:
        etat = etat_base(conn)
    except Exception as e:
        return sc.Sante(statut="degrade", api=VERSION,
                        base="injoignable ou schéma absent", detail=str(e))
    if etat["n_capteurs"] == 0:
        return sc.Sante(statut="degrade", api=VERSION, base="connectée", **etat,
                        detail="Base vide : lancer python db/load_data.py")
    return sc.Sante(statut="ok", api=VERSION, base="connectée", **etat)


# =====================================================================
# /capteurs
# =====================================================================
@app.get("/capteurs", response_model=sc.ListeCapteurs, tags=["capteurs"],
         summary="Liste des capteurs, avec fiabilité et statut de calibration")
def liste_capteurs(
    conn=Depends(obtenir_connexion),
    ville: Optional[str] = Query(
        default=None, examples=["Los Angeles"],
        description="Los Angeles par défaut ; « toutes » pour le catalogue entier"),
    calibrable: Optional[bool] = Query(
        default=None, description="true : seuls les capteurs calibrés"),
    inclure_exclus: bool = Query(
        default=True, description="false : masquer les capteurs de fiabilité 'exclu'"),
):
    """Catalogue des capteurs.

    `calibrable` et `fiabilite` sont les deux champs à lire en premier : ils décident
    du régime de seuil applicable et du type d'alerte autorisé.

    Sans `ville`, la réponse porte sur **Los Angeles**, le périmètre de
    l'application. `?ville=toutes` rend le catalogue complet, capteurs marocains
    compris : rien n'a été retiré de la base.
    """
    ville = None if _hors_perimetre(ville) else (ville or VILLE_APPLICATION)
    if inclure_exclus:
        table = resume_fiabilite(conn)
        codes = list(table["code"])
        if ville:
            codes = [c for c, v in zip(table["code"], table["ville"]) if v == ville]
        if calibrable is not None:
            codes = [c for c, cal in zip(table["code"], table["calibrable"])
                     if bool(cal) is calibrable and c in codes]
        fiches = [decrire_capteur(conn, code) for code in codes]
    else:
        fiches = [decrire_capteur(conn, c["code"])
                  for c in capteurs_actifs(conn, ville=ville, calibrable=calibrable)]
    return sc.ListeCapteurs(n=len(fiches), capteurs=[sc.Capteur(**f) for f in fiches])


@app.get("/capteurs/{code}", response_model=sc.Capteur, tags=["capteurs"],
         responses=REPONSES_ERREUR, summary="Fiche d'un capteur")
def fiche_capteur(code: str = Path(examples=["pm25_ref"]),
                  conn=Depends(obtenir_connexion)):
    """Fiche complète d'un capteur, garde-fous compris."""
    try:
        return sc.Capteur(**decrire_capteur(conn, code))
    except (CapteurInconnu, CapteurExclu, ErreurContrat) as e:
        raise traduire(e)


# =====================================================================
# /measurements
# =====================================================================
@app.get("/measurements", response_model=sc.SerieMesures, tags=["mesures"],
         responses=REPONSES_ERREUR, summary="Mesures d'un capteur sur une période")
def measurements(
    code: str = Query(examples=["pm25_ref"]),
    debut: Optional[datetime] = Query(default=None, examples=["2026-12-01T00:00:00Z"]),
    fin: Optional[datetime] = Query(default=None, examples=["2026-12-06T00:00:00Z"]),
    source: sc.SourceMesures = Query(default="nettoyees"),
    conn=Depends(obtenir_connexion),
):
    """Série horaire d'un capteur, trous compris.

    Une heure manquante vaut `null` : elle n'est ni supprimée ni remplacée. C'est une
    règle du projet, car combler un trou fabriquerait de la donnée. Le client doit
    donc gérer les `null` explicitement.

    Une période sans aucune mesure renvoie 200 avec `statut = 'periode_vide'` et une
    explication, non une erreur : la question était valide, la réponse est « rien ».
    """
    verifier_periode(debut, fin)
    try:
        fiche = decrire_capteur(conn, code)
        table = lire_mesures(conn, code, debut, fin, source=source)
    except (CapteurInconnu, CapteurExclu, ErreurContrat) as e:
        raise traduire(e)

    points = [sc.Point(ts=ts, valeur=_nombre(r.get("valeur")),
                       hors_bornes=bool(r["hors_bornes"]) if "hors_bornes" in r else None,
                       pic_isole=bool(r["pic_isole"]) if "pic_isole" in r else None)
              for ts, r in table.iterrows()]
    n_valides = sum(1 for p in points if p.valeur is not None)
    vide = len(points) == 0
    return sc.SerieMesures(
        statut="periode_vide" if vide else "ok",
        message=message_periode_vide(code, debut, fin) if vide else None,
        code=code, calibrable=fiche["calibrable"], fiabilite=fiche["fiabilite"],
        source=source, n_points=len(points), n_valides=n_valides,
        trous_pct=round(100.0 * (1 - n_valides / len(points)), 2) if points else 0.0,
        points=points)


# =====================================================================
# /fusion
# =====================================================================
@app.get("/fusion", response_model=sc.SerieFusion, tags=["mesures"],
         responses=REPONSES_ERREUR, summary="Série fusionnée d'une zone et ses poids")
def fusion(
    zone: str = Query(default="los_angeles"),
    methode: sc.MethodeFusion = Query(default="poids_adaptatifs"),
    debut: Optional[datetime] = Query(default=None),
    fin: Optional[datetime] = Query(default=None),
    conn=Depends(obtenir_connexion),
):
    """Série fusionnée et contribution de chaque capteur, heure par heure.

    `poids` est renormalisé sur les capteurs réellement disponibles à cette heure, et
    vaut `{}` quand aucun ne mesure. La fusion réduit la fréquence des trous, elle ne
    les comble pas : une heure sans aucun capteur reste `null`.
    """
    verifier_periode(debut, fin)
    table = lire_fusion(conn, zone, methode, debut, fin)
    points = [sc.PointFusion(ts=ts, valeur=_nombre(r["valeur"]),
                             n_capteurs=int(r["n_capteurs"] or 0),
                             poids=r["poids"] or {})
              for ts, r in table.iterrows()]
    n_valides = sum(1 for p in points if p.valeur is not None)
    vide = len(points) == 0
    return sc.SerieFusion(
        statut="periode_vide" if vide else "ok",
        message=message_periode_vide(f"la zone {zone} ({methode})", debut, fin)
        if vide else None,
        zone=zone, methode=methode, n_points=len(points), n_valides=n_valides,
        points=points)


# =====================================================================
# /forecast
# =====================================================================
@app.get("/forecast", response_model=sc.ReponsePrevisions, tags=["prévision"],
         responses=REPONSES_ERREUR, summary="Prévisions à 1, 2 et 3 h")
def forecast(
    zone: str = Query(default="los_angeles"),
    ts: Optional[datetime] = Query(
        default=None, description="Heure d'émission ; dernière heure connue si absent"),
    horizons: list[int] = Query(default=[1, 2, 3]),
    seuil: str = Query(default="relatif",
                       description="'relatif', 'absolu', ou un nombre en µg/m³"),
    conn=Depends(obtenir_connexion),
):
    """Prévisions de PM2.5 à 1, 2 et 3 heures.

    **À 1 heure, le modèle renvoyé est « Persistance ».** Ce n'est pas un défaut : sur
    la période de test, la persistance bat les modèles appris à cet horizon (RMSE
    1,128 contre 1,176, soit −4,3 %). Le gain des modèles n'apparaît qu'à 2 h (+5,6 %)
    et 3 h (+11,1 %). La colonne `modele` dit toujours ce qui a servi.

    Aucune prévision n'existe hors d'une zone calibrée : les modèles n'ont été
    entraînés que sur la série fusionnée de Los Angeles.
    """
    try:
        valeur_seuil = float(seuil)
    except (TypeError, ValueError):
        valeur_seuil = seuil
    try:
        if ts is None:
            serie = lire_fusion(conn, zone)["valeur"].dropna()
            ts = serie.index[-1] if len(serie) else None
        table = (prevoir(conn, zone=zone, horizons=horizons, ts=ts, seuil=valeur_seuil)
                 if ts is not None else None)
    except (CapteurInconnu, CapteurExclu, ErreurContrat) as e:
        raise traduire(e)

    if table is None or table.empty:
        return sc.ReponsePrevisions(
            statut="periode_vide", zone=zone, n=0, previsions=[],
            message=(f"Aucune prévision possible pour la zone {zone} : aucune mesure "
                     f"fusionnée disponible à cette heure. Les modèles n'existent que "
                     f"pour les zones calibrées."))
    previsions = [
        sc.Prevision(ts_emission=idx, horizon_h=int(r["horizon_h"]),
                     ts_cible=r["ts_cible"], valeur_prevue=_nombre(r["valeur_prevue"]),
                     modele=r["modele"], seuil_pic=float(r["seuil_pic"]),
                     pic_annonce=bool(r["pic_annonce"]))
        for idx, r in table.iterrows()]
    return sc.ReponsePrevisions(
        statut="ok", zone=zone, n=len(previsions),
        seuil_pic_utilise=previsions[0].seuil_pic, previsions=previsions)


@app.get("/forecast/quality", response_model=sc.ReponseQualite, tags=["prévision"],
         summary="Prévisions passées comparées aux mesures réelles")
def forecast_quality(zone: Optional[str] = Query(default=None),
                     horizon: Optional[int] = Query(default=None, ge=1),
                     conn=Depends(obtenir_connexion)):
    """Qualité mesurée des modèles, par horizon, face à la persistance.

    `gain_rmse_pct` positif signifie que le modèle fait mieux que la persistance.
    Le verdict `persistance_meilleure` à 1 h est le résultat réel du projet, pas une
    anomalie de calcul.
    """
    try:
        table = evaluer_previsions(conn, zone=zone, horizon=horizon)
    except ErreurContrat as e:
        raise traduire(e)
    lignes = [sc.QualitePrevision(**{k: _nombre(v) if k in (
        "mae", "rmse", "biais", "mae_persistance", "rmse_persistance",
        "gain_rmse_pct") else v for k, v in r.items()})
        for r in table.to_dict("records")]
    return sc.ReponseQualite(n=len(lignes), qualite=lignes)


@app.get("/forecast/thresholds", tags=["prévision"],
         summary="Seuils de pic disponibles")
def forecast_thresholds():
    """Les deux seuils de pic du projet, en µg/m³.

    Le seuil absolu de 35 n'est atteint aucune fois sur la période de test à Los
    Angeles : il ne permet donc pas d'évaluer la détection de pics. Le seuil relatif
    (p90 de la période d'entraînement) donne 11 événements et des F1 mesurables.
    """
    return seuils_pic()


# =====================================================================
# /anomalies
# =====================================================================
@app.get("/anomalies", response_model=sc.ReponseAnomalies, tags=["anomalies"],
         responses=REPONSES_ERREUR, summary="Anomalies d'un capteur ou d'une zone")
def anomalies(
    code: Optional[str] = Query(default=None, examples=["pm25_air_main"]),
    zone: Optional[str] = Query(
        default=None, examples=["los_angeles"],
        description="los_angeles par défaut si aucun code n'est donné"),
    debut: Optional[datetime] = Query(default=None),
    fin: Optional[datetime] = Query(default=None),
    seulement_anomalies: bool = Query(
        default=True, description="false : renvoyer toute la série évaluée"),
    conn=Depends(obtenir_connexion),
):
    """Heures anormales, avec le régime de seuil qui leur a été appliqué.

    **Lire `seuil_origine` avant la valeur** : `absolu_35` pour des données calibrées,
    `p99_site` pour un capteur sans référence. Les deux ne disent pas la même chose.
    Le seuil absolu hérité de Los Angeles signalait 11 à 18 % des heures au Maroc ;
    comparer chaque capteur non calibré à son propre p99 ramène le taux à environ 1 %.

    Un capteur de fiabilité `exclu` renvoie 409 : il ne doit alimenter aucune
    anomalie. Un résultat vide se lirait « aucune anomalie », ce qui serait faux.
    """
    # Sans cible, l'application répond pour sa zone. Avec les deux, elle refuse :
    # un capteur et une zone ne se moyennent pas.
    if code is None and zone is None:
        zone = ZONE_APPLICATION
    elif code is not None and zone is not None:
        raise HTTPException(status_code=422, detail={
            "erreur": "contrat_donnees",
            "detail": "Fournir soit code (un capteur), soit zone, pas les deux.",
            "aide": "Exemples : ?code=pm25_air_main ou ?zone=los_angeles"})
    verifier_periode(debut, fin)
    try:
        fiche = decrire_capteur(conn, code) if code else None
        table = detecter_anomalies(conn, code=code, zone=zone, debut=debut, fin=fin)
    except (CapteurInconnu, CapteurExclu, ErreurContrat) as e:
        raise traduire(e)

    calibrable = fiche["calibrable"] if fiche else True
    retenues = table[table["anomalie"]] if not table.empty else table
    a_rendre = retenues if seulement_anomalies else table
    mesurees = int(table["valeur"].notna().sum()) if not table.empty else 0
    vide = table.empty

    return sc.ReponseAnomalies(
        statut="periode_vide" if vide else "ok",
        message=message_periode_vide(code or f"la zone {zone}", debut, fin)
        if vide else None,
        cible=code or zone, calibrable=calibrable,
        donnees_non_calibrees=not calibrable,
        fiabilite=fiche["fiabilite"] if fiche else None,
        seuil=_nombre(table["seuil"].iloc[0]) if not vide else None,
        seuil_origine=table["seuil_origine"].iloc[0] if not vide else None,
        n_heures_mesurees=mesurees, n_anomalies=int(len(retenues)),
        taux_pct=round(100.0 * len(retenues) / mesurees, 2) if mesurees else 0.0,
        anomalies=[
            sc.Anomalie(ts=ts, valeur=_nombre(r["valeur"]), seuil=float(r["seuil"]),
                        seuil_origine=r["seuil_origine"],
                        depasse_seuil=bool(r["depasse_seuil"]),
                        score=_nombre(r["score"]),
                        anomalie_iforest=bool(r["anomalie_iforest"]))
            for ts, r in a_rendre.iterrows()])


# =====================================================================
# /alerts
# =====================================================================
@app.get("/alerts", response_model=sc.ListeAlertes, tags=["alertes"],
         summary="Alertes enregistrées, avec leur type et la mention « non calibré »")
def alerts(
    zone: Optional[str] = Query(
        default=None, examples=["los_angeles"],
        description="los_angeles par défaut ; « toutes » pour toutes les zones"),
    ville: Optional[str] = Query(default=None, examples=["Los Angeles"]),
    type: Optional[str] = Query(
        default=None, description="sanitaire, anomalie_locale, pic_prevu, panne_capteur"),
    depuis: Optional[datetime] = Query(default=None),
    limite: int = Query(default=100, ge=1, le=1000),
    conn=Depends(obtenir_connexion),
):
    """Alertes, les plus récentes d'abord.

    Quatre types, à ne pas confondre :
    `sanitaire` affirme un niveau de pollution et n'est possible que sur des données
    calibrées ; `anomalie_locale` dit seulement « inhabituel pour ce site » et porte
    toujours `donnees_non_calibrees = true` ainsi que la mention « non calibré » dans
    son message ; `pic_prevu` vient de la prévision ; `panne_capteur` est une
    information technique, au niveau `info`.

    Sans `zone` ni `ville`, la réponse porte sur **Los Angeles**. `?zone=toutes`
    rend les alertes de toutes les zones.
    """
    if _hors_perimetre(zone):
        zone = None
    elif zone is None and ville is None:
        zone = ZONE_APPLICATION
    table = lire_alertes(conn, zone=zone, ville=ville, type=type, depuis=depuis,
                         limite=limite)
    alertes = [
        sc.Alerte(id=int(r["id"]), ts_emission=r["ts_emission"], type=r["type"],
                  niveau=r["niveau"], zone=r["zone"], ville=r["ville"],
                  capteur=r["capteur"], message=r["message"],
                  recommandation=r["recommandation"], valeur=_nombre(r["valeur"]),
                  seuil=_nombre(r["seuil"]),
                  horizon_h=int(r["horizon_h"]) if pd.notna(r["horizon_h"]) else None,
                  statut=r["statut"],
                  donnees_non_calibrees=bool(r["donnees_non_calibrees"]))
        for r in table.to_dict("records")]
    return sc.ListeAlertes(n=len(alertes), alertes=alertes)


# =====================================================================
# /agents
# =====================================================================
@app.post("/agents/run", response_model=sc.ResultatRun, tags=["agents"],
          responses=REPONSES_ERREUR, summary="Lance le graphe d'agents")
def agents_run(demande: sc.DemandeRun, conn=Depends(obtenir_connexion)):
    """Exécute un cycle complet des quatre agents et renvoie l'état final.

    Le superviseur borne les reprises : 3 collectes au maximum avant une alerte de
    panne, et un seul retour au Calibrateur avant de poursuivre en signalant la
    dégradation.

    `publier` vaut **faux par défaut** : le cycle est calculé et entièrement tracé
    dans la mémoire des agents, mais aucune alerte n'est écrite. C'est le mode à
    utiliser pour une démonstration répétée.

    Le bulletin renvoyé respecte le contrat : sur un capteur non calibré, `conseils`
    est vide, `niveau_libelle` est nul, et le message porte la mention « non
    calibré ». L'API ne peut pas produire de consigne sanitaire sans référence.
    """
    try:
        resultat = executer(
            conn, zone=demande.zone, code_capteur=demande.code_capteur,
            ts=demande.ts, public=demande.public, referentiel=demande.referentiel,
            seuil_pic=demande.seuil_pic, horizons=tuple(demande.horizons),
            publier=demande.publier, graphe=_graphe_pour(conn))
    except (CapteurInconnu, CapteurExclu, ErreurContrat) as e:
        raise traduire(e)
    return _en_resultat(resultat, demande)


def _en_resultat(resultat, demande):
    """Traduit l'état final du graphe en réponse d'API (usage interne)."""
    brut = resultat.get("bulletin")
    bulletin = None
    if brut:
        niveau = brut.get("niveau_referentiel") or {}
        bulletin = sc.Bulletin(
            statut=brut["statut"], type_alerte=brut.get("type_alerte"),
            niveau_alerte=brut.get("niveau_alerte"),
            niveau_libelle=niveau.get("libelle"), indice_aqi=niveau.get("indice_aqi"),
            valeur=_nombre(brut.get("valeur")),
            methode_valeur=brut.get("methode_valeur"),
            seuil=_nombre(brut.get("seuil")), conseils=brut.get("conseils") or [],
            masque=brut.get("masque"), fenetres=brut.get("fenetres"),
            message=brut["message"], non_calibre=bool(brut["non_calibre"]),
            fiabilite=brut.get("fiabilite"),
            mention_fiabilite=brut.get("mention_fiabilite"), lieu=brut.get("lieu"),
            source=(f"{brut.get('source')} ({brut.get('version_bornes')})"
                    if brut.get("source") else None))

    return sc.ResultatRun(
        run_id=resultat["run_id"], statut_final=resultat.get("statut_final"),
        motif_final=resultat.get("motif_final"),
        cible=demande.code_capteur or f"zone {demande.zone}",
        donnees=resultat.get("donnees"), coherence=resultat.get("coherence"),
        degradation=resultat.get("degradation"),
        anomalies=resultat.get("anomalies"),
        previsions=[sc.Prevision(**p) for p in (resultat.get("previsions") or [])],
        qualite_prevision=[sc.QualitePrevision(**q)
                           for q in (resultat.get("qualite_prevision") or [])],
        bulletin=bulletin, alertes_ecrites=len(resultat.get("alertes") or []),
        essais_collecte=resultat.get("essais_collecte", 0),
        essais_calibration=resultat.get("essais_calibration", 0),
        journal=resultat.get("journal") or [])


@app.get("/agents/log/{run_id}", response_model=sc.JournalRun, tags=["agents"],
         responses=REPONSES_ERREUR, summary="Journal des décisions d'un run")
def agents_log(run_id: str = Path(description="Identifiant renvoyé par /agents/run"),
               conn=Depends(obtenir_connexion)):
    """Toutes les décisions d'un passage, dans l'ordre, chaînées par `parent_id`.

    C'est la mémoire des agents : entrée reçue, sortie produite et justification de
    chaque étape. Un cycle normal laisse dix lignes.
    """
    table = relire_run(conn, run_id)
    if table.empty:
        raise HTTPException(status_code=404, detail={
            "erreur": "run_inconnu",
            "detail": f"Aucune décision enregistrée pour le run « {run_id} ».",
            "aide": "Lister les derniers passages avec GET /agents/runs."})
    decisions = [
        sc.Decision(id=int(r["id"]),
                    parent_id=int(r["parent_id"]) if pd.notna(r["parent_id"]) else None,
                    ts=r["ts"], agent=r["agent"], action=r["action"],
                    outil=r["outil"], entree=r["entree"], sortie=r["sortie"],
                    justification=r["justification"], statut=r["statut"],
                    duree_ms=int(r["duree_ms"]) if pd.notna(r["duree_ms"]) else None,
                    zone=r["zone"], ville=r["ville"])
        for r in table.to_dict("records")]
    return sc.JournalRun(run_id=run_id, n=len(decisions), decisions=decisions)


@app.get("/agents/runs", response_model=sc.ListeRuns, tags=["agents"],
         summary="Derniers passages enregistrés")
def agents_runs(limite: int = Query(default=10, ge=1, le=200),
                conn=Depends(obtenir_connexion)):
    """Les derniers passages du graphe, le plus récent d'abord."""
    table = derniers_runs(conn, limite=limite)
    runs = [sc.ResumeRun(run_id=r["run_id"], debut=r["debut"], fin=r["fin"],
                         etapes=int(r["etapes"]), echecs=int(r["echecs"]))
            for r in table.to_dict("records")]
    return sc.ListeRuns(n=len(runs), runs=runs)


# =====================================================================
# /flux — pilotage du flux simulé (étape 11)
# =====================================================================
@app.post("/flux/start", response_model=sc.EtatFlux, tags=["flux simulé"],
          responses=REPONSES_ERREUR,
          summary="Démarre le rejeu de l'historique à travers les agents")
def flux_start(demande: sc.DemandeFlux):
    """Lance une simulation en arrière-plan et rend son état de départ.

    Le rejeu tourne dans un fil d'exécution à part, avec sa propre connexion : une
    simulation de 48 pas dure près de 3 minutes, bien plus qu'une requête HTTP. Le
    tableau de bord suit l'avancement avec GET /flux/state.

    Une seule simulation à la fois. Un deuxième démarrage reçoit **409** : deux
    rejeux simultanés se disputeraient le processeur et rendraient les durées par
    pas illisibles.

    `publier` vaut faux par défaut. Rejouer novembre en publiant écrirait des
    alertes datées de novembre comme si elles venaient d'être émises.
    """
    try:
        etat = SIMULATION.demarrer(
            zone=demande.zone, code=demande.code,
            debut=demande.debut, fin=demande.fin, pas_h=demande.pas_h,
            pas_max=demande.pas_max, vitesse=demande.vitesse,
            referentiel=demande.referentiel, public=demande.public,
            horizons=tuple(demande.horizons), publier=demande.publier)
    except ErreurContrat as e:
        raise HTTPException(status_code=409, detail={
            "erreur": "simulation_en_cours", "detail": str(e),
            "aide": "POST /flux/stop puis relancer."})
    return sc.EtatFlux(**etat)


@app.post("/flux/stop", response_model=sc.EtatFlux, tags=["flux simulé"],
          summary="Arrête le rejeu en cours")
def flux_stop():
    """Demande l'arrêt. Le pas en cours se termine, puis le fil s'arrête.

    POURQUOI ne pas interrompre immédiatement : un cycle d'agents coupé au milieu
    laisserait une trace incomplète dans decisions_agents. L'arrêt prend donc
    quelques secondes, le temps du pas courant. Le statut passe par
    `arret_demande` avant `arrete`.

    Arrêter alors que rien ne tourne n'est pas une erreur : la route rend l'état
    tel quel, pour qu'un bouton puisse être cliqué deux fois sans conséquence.
    """
    return sc.EtatFlux(**SIMULATION.arreter())


@app.get("/flux/state", response_model=sc.EtatFlux, tags=["flux simulé"],
         summary="État et pas de la simulation")
def flux_state(depuis: int = Query(
        default=0, ge=0,
        description="Ne renvoyer que les pas d'indice >= depuis, pour ne pas "
                    "retélécharger tout l'historique à chaque rafraîchissement")):
    """État de la simulation, et les pas depuis l'indice demandé.

    Renvoie toujours 200, y compris quand aucune simulation n'a jamais tourné
    (`statut = "inactif"`) : c'est un état, pas une ressource qui pourrait manquer.

    L'état vit en mémoire du serveur et disparaît avec lui. Les décisions des
    agents, elles, sont en base : une fois la simulation finie, elle reste
    relisible avec GET /agents/log/{run_id}.
    """
    return sc.EtatFlux(**SIMULATION.etat(depuis=depuis))
