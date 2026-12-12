# ============================================================
# TITRE   : Lancement du flux simulé en ligne de commande
# BUT     : rejouer une période à travers les agents depuis un terminal, pour la
#           soutenance et pour vérifier la chaîne sans passer par le dashboard.
# MÉTHODE : argparse, puis affichage d'une ligne par pas et d'un compte rendu final.
# POURQUOI: la démonstration doit pouvoir se faire sans Streamlit, au cas où
#           l'affichage ne démarrerait pas le jour de la présentation.
# ============================================================
"""python -m src.flux --zone los_angeles --pas-max 24"""

from __future__ import annotations

import argparse
import sys

from ..tools.db import ErreurContrat, connexion
from .simulateur import PAS_MAX_DEFAUT, resumer, simuler, texte_resume


def main(argv=None) -> int:
    a = argparse.ArgumentParser(
        prog="python -m src.flux",
        description="Rejoue l'historique heure par heure à travers les quatre agents.")
    cible = a.add_mutually_exclusive_group(required=True)
    cible.add_argument("--zone", help="série fusionnée, par exemple los_angeles")
    cible.add_argument("--code", help="capteur, par exemple marrakech_mima")
    a.add_argument("--debut", help="borne de début, UTC")
    a.add_argument("--fin", help="borne de fin, UTC")
    a.add_argument("--pas-max", type=int, default=PAS_MAX_DEFAUT,
                   help=f"nombre maximal de pas (défaut {PAS_MAX_DEFAUT})")
    a.add_argument("--pas-h", type=int, default=1, help="heures livrées par pas")
    a.add_argument("--vitesse", type=float, default=0.0,
                   help="secondes d'attente entre deux pas, pour un affichage lisible")
    a.add_argument("--referentiel", default="epa", choices=["epa", "oms"])
    a.add_argument("--publier", action="store_true",
                   help="écrire réellement les alertes (désactivé par défaut : "
                        "le rejeu daterait des alertes du passé)")
    a.add_argument("--silencieux", action="store_true",
                   help="n'afficher que le compte rendu final")
    args = a.parse_args(argv)

    try:
        with connexion() as conn:
            pas_list = []
            for pas in simuler(conn, zone=args.zone, code=args.code,
                               debut=args.debut, fin=args.fin, pas_h=args.pas_h,
                               pas_max=args.pas_max, vitesse=args.vitesse,
                               referentiel=args.referentiel, publier=args.publier):
                pas_list.append(pas)
                if args.silencieux:
                    continue
                valeur = ("trou" if pas["valeur_reelle"] is None
                          else f"{pas['valeur_reelle']:6.2f}")
                prev = " ".join(f"+{p['horizon_h']}h={p['valeur_prevue']}"
                                for p in pas["previsions"]) or "-"
                verif = ""
                if pas["verifications"]:
                    verif = "  verif " + " ".join(
                        f"+{v['horizon_h']}h ecart={v['erreur']}"
                        for v in pas["verifications"] if v["erreur"] is not None)
                print(f"[{pas['indice']:4d}] {pas['ts']}  reel {valeur}  "
                      f"{pas['statut_final']:<9} prev {prev}{verif}")
            print()
            print(texte_resume(resumer(pas_list)))
    except ErreurContrat as e:
        print(f"Erreur de contrat : {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
