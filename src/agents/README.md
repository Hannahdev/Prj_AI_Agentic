# `src/agents/` — les quatre agents et leur superviseur (LangGraph)

Les agents n'appellent **que** des fonctions de [`src/tools/`](../tools/README.md) :
aucun SQL, aucun modèle chargé directement, aucun seuil recopié. C'est ce qui garantit
que le contrat de [`db/CONTRAT_DONNEES.md`](../../db/CONTRAT_DONNEES.md) s'applique
partout de la même façon.

## Forme du graphe

Une étoile autour du superviseur : chaque agent lui rend la main, et c'est lui qui
décide de la suite. C'est ce qui rend les reprises bornées possibles sans qu'un agent
ait à connaître les autres.

```
START → Superviseur ⇄ Collecteur | Calibrateur | Prévisionniste | Recommandeur
                    → Panne → END
                    → Fin   → END
```

| Agent | Outils appelés | Produit |
|---|---|---|
| **Collecteur-Capteurs** | `verifier_disponibilite`, `detecter_trous`, `lire_mesures` / `lire_fusion` | `donnees`, `disponibilite`, `trous` |
| **Calibrateur-Croisé** | `controler_coherence` | `coherence` : `valide` / `incoherent` / `indecidable` + raison |
| **Prévisionniste-Pics** | `detecter_anomalies`, `evaluer_previsions`, `prevoir`, `emettre_alerte` | `anomalies`, `previsions`, `qualite_prevision`, alertes `pic_prevu` |
| **Recommandeur-Citoyen** | `emettre_recommandation` | `bulletin` et l'alerte écrite |
| **Superviseur** | `decider`, `journaliser_decision`, `emettre_alerte` | le routage, la mémoire, l'alerte de panne |

## Décisions du superviseur

| Situation | Décision | Borne |
|---|---|---|
| Données absentes | nouvelle collecte | **3 essais**, puis alerte `panne_capteur` (niveau `info`) et fin |
| Données incohérentes | retour au Calibrateur | **1 fois**, puis on poursuit **en signalant la dégradation** au citoyen |
| Cohérence indécidable | on poursuit avec réserve | aucune reprise : elle ne créerait pas de voisin à comparer |
| Données validées | Prévisionniste, puis Recommandeur | — |

`decider(etat)` est une **fonction pure** : elle ne lit et n'écrit rien d'autre que
l'état. Chaque branche est donc testable sur un état fabriqué à la main, sans base.

**Poursuivre malgré une incohérence est un choix, pas un oubli.** S'arrêter priverait
le citoyen de toute information alors qu'une mesure existe ; publier sans réserve
serait trompeur. Le superviseur poursuit donc et impose au Recommandeur d'ajouter la
réserve au message lu par le citoyen, pas seulement à la trace technique.

## Mémoire

Chaque agent et chaque orientation écrit une ligne dans `decisions_agents`, avec son
entrée, sa sortie et sa justification, chaînée par `parent_id`. Un cycle normal laisse
dix lignes, relisibles avec `relire_run(run_id)` — c'est le support de la démonstration
à la soutenance.

Le Prévisionniste appelle `evaluer_previsions()` à chaque cycle : les prévisions
passées sont comparées aux mesures réelles **et à la persistance**, et le verdict est
consigné. C'est ainsi qu'on sait si les modèles servent encore à quelque chose.

## Utilisation

```python
from src.tools import connexion, relire_run
from src.agents import construire_graphe, executer, resume

with connexion() as conn:
    graphe = construire_graphe(conn)          # à réutiliser entre les cycles
    resultat = executer(conn, zone="los_angeles", graphe=graphe)
    print(resume(resultat))
    print(relire_run(conn, resultat["run_id"]))
```

`publier=False` fait tourner le cycle **à blanc** : tout est calculé et tracé, mais
aucune alerte n'est écrite. Pratique pour une démonstration répétée.

## Quatre scénarios, joués en test

| Scénario | Résultat observé |
|---|---|
| Cas normal (`zone="los_angeles"`) | 1 collecte, cohérence `valide`, 3 prévisions (persistance à 1 h), bulletin `sanitaire` |
| Panne (`ts="1990-06-01"`) | 3 collectes en échec, alerte `panne_capteur` niveau `info`, aucune prévision |
| Pic prévu (`seuil_pic=1.0`) | 3 pics annoncés, 3 alertes `pic_prevu` |
| Capteur marocain (`code_capteur="marrakech_mima"`) | `anomalie_locale`, aucun conseil, aucun niveau sanitaire, mention « non calibré », cohérence `indecidable` signalée |

Un cinquième scénario force une incohérence (les capteurs réels étant cohérents entre
eux) pour vérifier le retour unique au Calibrateur puis la poursuite dégradée.

## Deux boucles infinies trouvées en testant

Les deux venaient de la même erreur : **tester la présence d'un résultat au lieu de
l'avancement d'une étape.**

1. Un capteur marocain n'a aucune prévision possible, donc `previsions` vaut `[]`.
   `previsions is None` confondait « pas encore fait » et « fait, sans résultat ».
2. La branche « incohérence confirmée » renvoyait vers le Prévisionniste au seul vu du
   statut, sans regarder s'il avait déjà travaillé.

D'où les drapeaux `collecte_faite`, `coherence_faite`, `prevision_faite` et
`bulletin_fait`, qui disent l'avancement et non le contenu. Trois tests de régression
les couvrent, dont le cas d'un bulletin refusé par le contrat — qui relançait aussi le
Recommandeur sans fin, et clôt maintenant le parcours en statut `incomplet`.
