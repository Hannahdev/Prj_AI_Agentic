# -*- coding: utf-8 -*-
"""
Outil « contrôle de cohérence entre capteurs », pour l'agent Calibrateur-Croisé.

BUT : répondre « validé » ou « incohérent », avec la RAISON. C'est cette sortie qui
déclenche, ou non, la boucle de re-vérification du Superviseur.

POURQUOI un contrôle croisé : un capteur bas coût peut dériver sans jamais sortir des
bornes physiques [0, 500] ni produire de pic isolé. Le nettoyage ne le verra pas. En
revanche, s'il affiche 80 µg/m³ quand ses deux voisins à moins de 1,5 km en affichent
10, quelque chose ne va pas. Comparer les capteurs entre eux est le seul moyen de
détecter cela sans station de référence — c'est donc aussi la seule vérification
disponible au Maroc.

Un désaccord ne dit pas QUEL capteur a tort. La sortie reste donc une alerte
technique, pas une correction : l'outil ne modifie aucune mesure.
"""

import pandas as pd

from .db import ErreurContrat, _lignes
from .mesures import capteurs_actifs, lire_mesures

# Seuils de décision, volontairement explicites pour être discutables en binôme.
ECART_MAX_ABSOLU = 20.0   # µg/m³ : écart médian toléré avec les autres capteurs
ECART_MAX_RATIO = 2.5     # rapport médian toléré (capteur / voisins)
CORRELATION_MIN = 0.3     # en dessous : les capteurs ne décrivent plus le même air
HEURES_MIN = 24           # sous ce nombre d'heures communes, on ne conclut pas
RAYON_KM = 50.0           # au-delà, deux capteurs ne mesurent pas le même épisode


def controler_coherence(conn, code, debut=None, fin=None, voisins=None,
                        rayon_km=RAYON_KM, ecart_max=ECART_MAX_ABSOLU,
                        ratio_max=ECART_MAX_RATIO, correlation_min=CORRELATION_MIN,
                        heures_min=HEURES_MIN):
    """Compare un capteur à ses voisins et conclut « valide » ou « incoherent ».

    Entrée  : conn — connexion.
              code (str) — capteur à contrôler.
              debut, fin (optionnels) — période de comparaison, en UTC.
              voisins (liste de str, optionnel) — capteurs de comparaison ; sinon,
                   tous les capteurs actifs de la même ville situés dans `rayon_km`.
              rayon_km (float) — rayon de recherche des voisins (PostGIS).
              ecart_max (float) — écart médian toléré, en µg/m³.
              ratio_max (float) — rapport médian toléré.
              correlation_min (float) — corrélation horaire minimale acceptée.
              heures_min (int) — nombre d'heures communes minimal pour conclure.
    Sortie  : dict
                code, statut ('valide' | 'incoherent' | 'indecidable'),
                raison (str, toujours renseignée et lisible),
                motifs (liste de str : les règles effectivement enfreintes),
                voisins (liste de str réellement utilisés),
                heures_communes (int),
                ecart_median (float ou None), ratio_median (float ou None),
                correlation (float ou None),
                detail (DataFrame : une ligne par voisin, avec son écart, son
                        rapport, sa corrélation et le nombre d'heures communes).
    Erreur  : CapteurInconnu si le code est inconnu ;
              ErreurContrat si l'un des seuils est absurde (négatif ou nul).

    MÉTHODE : sur les heures où le capteur ET un voisin mesurent tous les deux, on
    calcule l'écart médian, le rapport médian et la corrélation. Le statut est
    'incoherent' dès qu'une règle est enfreinte, et la raison nomme la règle et les
    valeurs observées. Aucune imputation : seules les heures réellement communes
    comptent, et s'il y en a moins que `heures_min`, le statut est 'indecidable'.

    POURQUOI 'indecidable' plutôt que 'valide' quand les données manquent : valider
    par défaut reviendrait à déclarer sain un capteur qu'on n'a pas pu vérifier.

    >>> with connexion(lecture_seule=True) as conn:                  # doctest: +SKIP
    ...     r = controler_coherence(conn, "benguerir_arc")
    ...     print(r["statut"], "-", r["raison"])
    """
    for nom, valeur in (("ecart_max", ecart_max), ("ratio_max", ratio_max),
                        ("heures_min", heures_min)):
        if valeur is None or valeur <= 0:
            raise ErreurContrat(f"{nom} doit être strictement positif.")

    serie = lire_mesures(conn, code, debut, fin)["valeur"]
    colonnes_detail = ["voisin", "heures_communes", "ecart_median", "ratio_median",
                       "correlation"]

    if voisins is None:
        voisins = _voisins_proches(conn, code, rayon_km)
    else:
        voisins = [v for v in voisins if v != code]

    base = {"code": code, "voisins": list(voisins), "heures_communes": 0,
            "ecart_median": None, "ratio_median": None, "correlation": None,
            "motifs": [], "detail": pd.DataFrame(columns=colonnes_detail)}

    if not voisins:
        return dict(base, statut="indecidable",
                    raison=(f"Aucun capteur voisin actif dans un rayon de "
                            f"{rayon_km:g} km : la cohérence ne peut pas être "
                            f"contrôlée par comparaison."))
    if serie.dropna().empty:
        return dict(base, statut="indecidable",
                    raison=f"Aucune mesure valide pour « {code} » sur la période.")

    lignes = []
    for voisin in voisins:
        autre = lire_mesures(conn, voisin, debut, fin)["valeur"]
        paire = pd.concat([serie.rename("a"), autre.rename("b")], axis=1).dropna()
        if paire.empty:
            lignes.append({"voisin": voisin, "heures_communes": 0,
                           "ecart_median": None, "ratio_median": None,
                           "correlation": None})
            continue
        ecart = float((paire["a"] - paire["b"]).median())
        # Le rapport n'a de sens que là où le voisin mesure quelque chose.
        non_nul = paire[paire["b"] > 0]
        ratio = float((non_nul["a"] / non_nul["b"]).median()) if not non_nul.empty else None
        correlation = (float(paire["a"].corr(paire["b"]))
                       if len(paire) >= 3 and paire["a"].std() > 0 and paire["b"].std() > 0
                       else None)
        lignes.append({"voisin": voisin, "heures_communes": int(len(paire)),
                       "ecart_median": round(ecart, 2),
                       "ratio_median": round(ratio, 3) if ratio is not None else None,
                       "correlation": round(correlation, 3) if correlation is not None else None})

    detail = pd.DataFrame(lignes, columns=colonnes_detail)
    exploitables = detail[detail["heures_communes"] >= heures_min]

    if exploitables.empty:
        dispo = int(detail["heures_communes"].max()) if not detail.empty else 0
        return dict(base, detail=detail, statut="indecidable",
                    raison=(f"Trop peu d'heures communes avec les voisins "
                            f"({dispo} au mieux, minimum {heures_min}) : "
                            f"conclusion impossible."))

    # Synthèse : on retient la médiane des voisins exploitables.
    ecart_median = float(exploitables["ecart_median"].median())
    ratios = exploitables["ratio_median"].dropna()
    ratio_median = float(ratios.median()) if not ratios.empty else None
    correlations = exploitables["correlation"].dropna()
    correlation = float(correlations.median()) if not correlations.empty else None
    heures = int(exploitables["heures_communes"].sum())

    motifs = []
    if abs(ecart_median) > ecart_max:
        sens = "au-dessus" if ecart_median > 0 else "en dessous"
        motifs.append(f"écart médian de {ecart_median:+.1f} µg/m³ {sens} des voisins "
                      f"(tolérance ±{ecart_max:g})")
    if ratio_median is not None and (ratio_median > ratio_max or ratio_median < 1 / ratio_max):
        motifs.append(f"rapport médian de {ratio_median:.2f} avec les voisins "
                      f"(tolérance {1 / ratio_max:.2f} à {ratio_max:g})")
    if correlation is not None and correlation < correlation_min:
        motifs.append(f"corrélation horaire de {correlation:.2f} seulement "
                      f"(minimum {correlation_min:g}) : les capteurs ne suivent pas "
                      f"les mêmes épisodes")

    resultat = dict(base, voisins=list(exploitables["voisin"]), heures_communes=heures,
                    ecart_median=round(ecart_median, 2),
                    ratio_median=round(ratio_median, 3) if ratio_median is not None else None,
                    correlation=round(correlation, 3) if correlation is not None else None,
                    motifs=motifs, detail=detail)

    if motifs:
        return dict(resultat, statut="incoherent",
                    raison=(f"Capteur « {code} » incohérent avec "
                            f"{len(exploitables)} voisin(s) sur {heures} h communes : "
                            + " ; ".join(motifs) + "."))
    return dict(resultat, statut="valide",
                raison=(f"Capteur « {code} » cohérent avec {len(exploitables)} "
                        f"voisin(s) sur {heures} h communes : écart médian "
                        f"{ecart_median:+.1f} µg/m³"
                        + (f", corrélation {correlation:.2f}" if correlation is not None else "")
                        + "."))


def _voisins_proches(conn, code, rayon_km):
    """Capteurs actifs situés dans un rayon donné, via PostGIS (usage interne).

    POURQUOI limiter la distance : au-delà de quelques dizaines de kilomètres, deux
    capteurs ne mesurent plus le même épisode de pollution, et un désaccord entre eux
    ne signifie plus rien.
    """
    actifs = {c["code"] for c in capteurs_actifs(conn)}
    lignes = _lignes(conn, """
        SELECT v.code,
               round((ST_Distance(v.geom, c.geom) / 1000)::numeric, 2) AS km
          FROM capteurs c, capteurs v
         WHERE c.code = %(code)s AND v.code <> %(code)s
           AND v.geom IS NOT NULL AND c.geom IS NOT NULL
           AND ST_DWithin(v.geom, c.geom, %(rayon_m)s)
         ORDER BY km
    """, {"code": code, "rayon_m": float(rayon_km) * 1000.0})
    return [r["code"] for r in lignes if r["code"] in actifs]
