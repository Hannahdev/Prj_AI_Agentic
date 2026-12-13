# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Mise en mots de la carte citoyen — Gemini, en option
# BUT     : rendre la phrase d'accueil de Los Angeles plus naturelle, sans
#           jamais laisser le modèle inventer un chiffre, une catégorie EPA,
#           une prévision, ni faire passer une mesure ancienne pour de l'air
#           courant.
# MÉTHODE : « reformuler, pas inventer ». Le moteur de recommandation décide
#           TOUT (niveau, conseils, fenêtres d'aération, disponibilité d'une
#           prévision). Le modèle ne reçoit que ces faits déjà calculés et n'a
#           le droit que d'en changer les mots. Toute sortie qui s'écarte de
#           ces faits est rejetée, et le texte modèle est conservé.
# POURQUOI ce module existe à part : le repli doit être la voie NORMALE, pas
#           un rattrapage. Sans clé, sans réseau, sans SDK, ou si le modèle
#           dérape, la page affiche exactement ce qu'elle affichait avant.
#
# Variables d'environnement (aucune valeur en dur, aucun secret versionné) :
#   LLM_MESSAGE_PROVIDER = gemini | template   (défaut : template)
#   GEMINI_API_KEY       = la clé ; absente, le fournisseur retombe à template
#   GEMINI_MODEL         = défaut gemini-3.8-flash
#   GEMINI_TIMEOUT_S     = défaut 60 secondes ; l'API refuse en dessous
#                          de 10, toute valeur plus courte est relevée
#
# Ce module est le pendant anglais de `reformuler_message()` de
# `src/tools/recommandation.py`, qui tient la même discipline pour Ollama côté
# serveur : même contrat de retour (texte ou None, plus la raison).
#
# LANGUE : textes produits en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import json
import os
import re

MODELE_DEFAUT = "gemini-3.8-flash"
DELAI_DEFAUT = 60.0
# Deux bornes, toutes deux MESURÉES :
#   - l'API refuse par 400 INVALID_ARGUMENT tout délai sous dix secondes
#     (« Manually set deadline 8s is too short ») ;
#   - un appel trivial a pris 19 s puis 25 s depuis une connexion partagée, un
#     délai de 15 s puis de 30 s a échoué en 504 DEADLINE_EXCEEDED, et la vraie
#     mise en mots d'une carte a abouti en 32,6 s.
# Un délai trop court ne rend donc pas la page plus rapide : il fait échouer
# l'appel, et le repli passe pour une panne du modèle. D'où 30 s par défaut, et
# toute valeur trop courte relevée au lieu d'être transmise telle quelle.
# Ce délai ne retarde PAS l'affichage à chaque clic : la mise en mots est
# gardée en cache aussi longtemps que le cycle d'agents (voir commun.py).
DELAI_MINIMUM = 10.0
# Longueurs maximales : une carte citoyen se lit d'un coup d'œil.
MAX_TITRE = 70
MAX_GESTE = 150

# Mots qu'une zone NON CALIBRÉE ne peut pas porter : ils affirmeraient un
# niveau sanitaire que l'absence de station de référence interdit.
INTERDITS_NON_CALIBRE = (
    "healthy", "unhealthy", "safe", "good air", "air quality level",
    "aqi", "index", "forecast", "moderate", "hazardous", "pollution level",
    "doctor", "mask",
)
# Mots qui annonceraient une prévision là où il n'y en a pas.
INTERDITS_SANS_PREVISION = ("forecast", "next hour", "later today", "tonight")

# Mots qui feraient passer une mesure ancienne pour de l'air courant. La carte
# dit « Measured 6 days ago; nothing since » : une phrase au présent immédiat
# la contredirait, et c'est exactement ce qu'on ne veut pas publier.
INTERDITS_SI_ANCIEN = ("right now", "currently", "live", "at this moment",
                       "as we speak", "this minute")

# Les six catégories de l'AQI. Le modèle ne peut pas en nommer une autre que
# celle que le moteur a calculée : ce serait requalifier l'air.
CATEGORIES_EPA = ("good", "moderate", "unhealthy", "very unhealthy",
                  "hazardous", "sensitive groups")

CONSIGNE = (
    "You rewrite short air-quality notices for ordinary people.\n"
    "Rules you must follow exactly:\n"
    "1. Only rephrase the facts given. Never add a fact, a number, a level, "
    "a time or a place.\n"
    "2. Never write any digit.\n"
    "3. Keep the same meaning and the same number of action lines.\n"
    "4. Never name an air quality category other than the one given.\n"
    "5. If the reading is old, never write that it describes the air right "
    "now.\n"
    "6. If the data is marked not calibrated, never state an air quality "
    "level, never give health or medical advice, and never mention a "
    "forecast.\n"
    "7. Plain everyday English for a Los Angeles resident, warm but sober. "
    "No jargon, no emoji, no exclamation marks.\n"
    "8. Answer with JSON only: {\"headline\": \"...\", \"actions\": "
    "[\"...\"]}.\n"
)


# =====================================================================
# configuration
# =====================================================================
def fournisseur() -> str:
    """« gemini » seulement si demandé ET si une clé existe, sinon « template »."""
    choix = (os.environ.get("LLM_MESSAGE_PROVIDER") or "template").strip().lower()
    if choix == "gemini" and os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    return "template"


def modele() -> str:
    return os.environ.get("GEMINI_MODEL") or MODELE_DEFAUT


def _delai() -> float:
    try:
        demande = float(os.environ.get("GEMINI_TIMEOUT_S") or DELAI_DEFAUT)
    except ValueError:
        demande = DELAI_DEFAUT
    return max(DELAI_MINIMUM, demande)


def _client():  # pragma: no cover - remplacé par un faux dans les tests
    """Client officiel google-genai. Importé ici : la dépendance est optionnelle."""
    from google import genai
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"])


# =====================================================================
# mise en mots
# =====================================================================
def formuler(faits: dict, client=None):
    """Reformule (titre, gestes) d'une carte. Renvoie (resultat | None, raison).

    `None` veut dire « garder le texte modèle », et la raison dit pourquoi.
    Le texte modèle reste la référence : il est passé dans `faits` et sert
    aussi de borne de vérification.
    """
    if fournisseur() != "gemini":
        return None, "Provider set to template: built-in wording kept."

    gestes = list(faits.get("gestes") or [])
    try:
        cli = client or _client()
    except Exception as e:                      # SDK absent, clé invalide…
        return None, (f"Gemini client unavailable ({type(e).__name__}): "
                      f"built-in wording kept.")

    invite = CONSIGNE + "\nFacts:\n" + json.dumps(
        {"zone": faits.get("zone"),
         "is_calibrated": bool(faits.get("calibre")),
         "non_calibre": bool(faits.get("non_calibre")),
         "level": faits.get("niveau"),
         "indice_aqi": faits.get("indice_aqi"),
         "reading_ug_m3": faits.get("valeur"),
         "forecast_available": bool(faits.get("prevision_disponible")),
         "stale_notice": faits.get("age"),
         "headline": faits.get("titre"),
         "actions": gestes}, ensure_ascii=False)

    try:
        reponse = cli.models.generate_content(
            model=modele(), contents=invite,
            config={"temperature": 0.2,
                    "http_options": {"timeout": int(_delai() * 1000)}})
        brut = (getattr(reponse, "text", "") or "").strip()
    except Exception as e:
        return None, f"Gemini call failed ({type(e).__name__}): built-in wording kept."

    propose = _lire_json(brut)
    if propose is None:
        return None, "Gemini returned no usable JSON: built-in wording kept."

    titre = (propose.get("headline") or "").strip()
    actions = [str(a).strip() for a in (propose.get("actions") or []) if str(a).strip()]
    raison = _refuser(titre, actions, gestes, faits)
    if raison:
        return None, raison
    return {"titre": titre, "gestes": actions}, f"Rephrased by {modele()}."


def _lire_json(brut: str):
    """Lit le JSON de la réponse, même entouré d'une clôture Markdown."""
    texte = brut.strip()
    if texte.startswith("```"):
        texte = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", texte).strip()
    try:
        charge = json.loads(texte)
    except (ValueError, TypeError):
        return None
    return charge if isinstance(charge, dict) else None


def _refuser(titre: str, actions: list[str], gestes: list[str],
             faits: dict) -> str:
    """Renvoie la raison du rejet, ou "" si la proposition est acceptable.

    GARDE-FOUS, dans cet ordre :
      1. structure (titre présent, autant de gestes qu'à l'entrée) ;
      2. longueur ;
      3. AUCUN chiffre : le modèle n'a pas à toucher aux nombres ;
      4. pas de français résiduel ;
      5. zone non calibrée : aucun mot de niveau sanitaire, et la réserve doit
         rester lisible ;
      6. pas de prévision annoncée là où il n'y en a pas ;
      7. pas d'autre catégorie EPA que celle calculée ;
      8. pas de présent immédiat sur une mesure ancienne.
    """
    if not titre or len(actions) != len(gestes):
        return "Gemini changed the shape of the card: built-in wording kept."
    if len(titre) > MAX_TITRE or any(len(a) > MAX_GESTE for a in actions):
        return "Gemini wording too long: built-in wording kept."

    tout = " ".join([titre] + actions)
    if any(c.isdigit() for c in tout):
        return "Gemini wrote a number: built-in wording kept."
    if re.search(r"[àâçéèêëîïôùûœ]", tout, flags=re.IGNORECASE):
        return "Gemini answered in French: built-in wording kept."

    bas = tout.lower()
    if faits.get("non_calibre"):
        for mot in INTERDITS_NON_CALIBRE:
            if mot in bas:
                return (f"Gemini implied a health level on an uncalibrated "
                        f"zone (« {mot} »): built-in wording kept.")
        if not any(m in bas for m in ("not calibrated", "no official",
                                      "rough", "indicative", "cannot be "
                                      "confirmed")):
            return ("Gemini dropped the uncalibrated reservation: built-in "
                    "wording kept.")
    else:
        if not faits.get("prevision_disponible"):
            for mot in INTERDITS_SANS_PREVISION:
                if mot in bas:
                    return (f"Gemini announced a forecast that does not exist "
                            f"(« {mot} »): built-in wording kept.")
        niveau = (faits.get("niveau") or "").lower()
        for categorie in CATEGORIES_EPA:
            if categorie in bas and categorie not in niveau:
                return (f"Gemini named another air quality category "
                        f"(« {categorie} » instead of « {niveau} »): built-in "
                        f"wording kept.")

    # Mesure ancienne : la carte écrit son âge, la phrase ne peut pas dire le
    # contraire. « ago » est le mot que produit `_age_en_mots`.
    if "ago" in (faits.get("age") or "").lower():
        for mot in INTERDITS_SI_ANCIEN:
            if mot in bas:
                return (f"Gemini presented a stored reading as live air "
                        f"(« {mot} »): built-in wording kept.")
    return ""
