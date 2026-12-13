# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Vérification des deux LLM du projet, de bout en bout
# BUT     : répondre à une seule question — « le modèle répond-il, et ce qu'il
#           renvoie passe-t-il les garde-fous ? » — sans lancer le tableau de
#           bord ni toucher à la base.
# MÉTHODE : deux chemins indépendants, chacun jusqu'à son texte final :
#             1. Gemini, côté interface (dashboard/formulation.py) ;
#             2. Ollama, côté serveur (src/tools/recommandation.py).
#           Chaque chemin affiche le fournisseur retenu, la réponse brute
#           acceptée, ou la RAISON exacte du repli.
# POURQUOI un script et pas un test : un test ne doit dépendre ni d'une clé ni
#           d'un réseau — la suite tourne donc sur de faux clients. Ce script
#           est l'inverse : il appelle les vrais services, à la demande, et ne
#           fait partie d'aucune exécution automatique.
#
# AUCUN SECRET ICI : la clé vient de .env ou de l'environnement, et le script
# n'en affiche jamais la valeur, seulement sa présence.
#
#   python verifier_llm.py
# ============================================================

import os
import sys

FAITS = {
    "zone": "Los Angeles", "calibre": True, "non_calibre": False,
    "niveau": "Good", "indice_aqi": 15, "valeur": 3.6,
    "prevision_disponible": True,
    "age": "Measured 6 days ago; nothing since",
    "titre": "Clean air in Los Angeles",
    "gestes": ["No particular precaution: any outdoor activity is fine.",
               "You can air out your home freely."],
}


def _charger_env():
    try:
        from dotenv import load_dotenv
    except ImportError:
        return "python-dotenv absent : seules les variables du shell comptent."
    load_dotenv(".env")
    return "variables lues depuis .env"


def _titre(texte):
    print("\n" + texte)
    print("-" * len(texte))


def verifier_gemini():
    """Chemin interface : la mise en mots des cartes de la page d'accueil."""
    _titre("1. Gemini — mise en mots des cartes (dashboard/formulation.py)")
    from dashboard import formulation as f

    print(f"  fournisseur actif : {f.fournisseur()}")
    print(f"  modèle demandé    : {f.modele()}")
    print(f"  clé présente      : {'oui' if os.environ.get('GEMINI_API_KEY') else 'NON'}")

    try:
        import google.genai  # noqa: F401
        print("  SDK google-genai  : installé")
    except ImportError:
        print("  SDK google-genai  : ABSENT  (pip install google-genai)")

    if f.fournisseur() != "gemini":
        print("\n  -> Repli texte modèle, et c'est la voie normale.")
        print("     Pour essayer le modèle : LLM_MESSAGE_PROVIDER=gemini et")
        print("     GEMINI_API_KEY dans .env.")
        return False

    resultat, raison = f.formuler(FAITS)
    print(f"\n  raison rendue : {raison}")
    if not resultat:
        print("  -> Le texte modèle est conservé. Rien n'est publié à tort.")
        return False
    print(f"  titre  : {resultat['titre']}")
    for geste in resultat["gestes"]:
        print(f"  geste  : {geste}")
    print("  -> Le modèle répond ET passe les garde-fous.")
    return True


def verifier_ollama():
    """Chemin serveur : la reformulation des bulletins citoyens, en français."""
    _titre("2. Ollama — reformulation des bulletins (src/tools/recommandation.py)")
    from src.tools.recommandation import charger_regles, reformuler_message

    regles = charger_regles()
    config = regles.get("reformulation_llm", {})
    url = os.environ.get("OLLAMA_URL") or config.get("url", "")
    print(f"  actif dans les règles : {bool(config.get('actif'))}")
    print(f"  adresse               : {url}")
    print(f"  modèle                : "
          f"{os.environ.get('OLLAMA_MODELE') or config.get('modele')}")

    texte = ("Qualité de l'air bonne à Los Angeles. Aucune précaution "
             "particulière : toute activité extérieure est possible.")
    propose, raison = reformuler_message(texte, regles=regles)
    print(f"\n  raison rendue : {raison}")
    if not propose:
        print("  -> Le texte modèle est conservé.")
        return False
    print(f"  texte  : {propose}")
    print("  -> Le modèle répond ET passe les garde-fous.")
    return True


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    print(f"Environnement : {_charger_env()}")
    gemini = verifier_gemini()
    ollama = verifier_ollama()

    _titre("Bilan")
    print(f"  Gemini (interface) : {'répond' if gemini else 'repli texte modèle'}")
    print(f"  Ollama (serveur)   : {'répond' if ollama else 'repli texte modèle'}")
    print("\n  Un repli n'est pas une panne : l'application affiche alors ses")
    print("  textes modèles, qui sont ceux du moteur de recommandation.")
