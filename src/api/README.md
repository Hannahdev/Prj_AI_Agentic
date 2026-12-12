# `src/api/` — backend FastAPI (étape 10)

**TITRE** — Couche HTTP du projet 31.
**BUT** — Exposer la base, les outils et les agents à un client extérieur
(le tableau de bord de l'étape 11, ou `curl`) sans jamais réécrire la logique.
**MÉTHODE** — Trois fichiers : les schémas Pydantic, les dépendances communes,
les routes. Aucune route ne contient de SQL : elles appellent `src/tools/` et
`src/agents/`.
**POURQUOI** — Si une route écrivait sa propre requête, le contrat de données
(`db/CONTRAT_DONNEES.md`) serait vérifié deux fois, à deux endroits, et finirait
par diverger. Les garde-fous vivent dans les outils ; l'API ne fait que traduire.

## Fichiers

| Fichier | Rôle |
|---|---|
| `schemas.py` | 25 modèles Pydantic : validation des entrées **et** des sorties |
| `deps.py` | connexion injectée, traduction des exceptions métier en codes HTTP, contrôle de période, état de la base |
| `main.py` | l'application et ses 13 routes |

## Lancer l'API

En local, avec la base dans son conteneur :

```bash
docker compose up -d db
python -m uvicorn src.api.main:app --reload --port 8000
```

Ou toute la pile en conteneurs (étape 13, voir [DOCKER.md](../../DOCKER.md)) :

```bash
docker compose up -d --build
```

Documentation automatique : <http://127.0.0.1:8000/docs> (vérifiée, HTTP 200),
schéma brut : `/openapi.json` (13 chemins, 25 schémas).

## Routes

| Méthode | Route | Ce qu'elle renvoie |
|---|---|---|
| GET | `/health` | état de l'API et de la base, nombre de capteurs / mesures / alertes. **Toujours 200** : c'est le champ `statut` (`ok` / `degrade`) qui porte le diagnostic, pour qu'un tableau de bord puisse afficher la cause au lieu d'une page d'erreur |
| GET | `/capteurs` | catalogue ; filtres `ville`, `calibrable`, `inclure_exclus` |
| GET | `/capteurs/{code}` | fiche complète : `calibrable`, `fiabilite`, `trous_pct`, `seuil_local`, licence |
| GET | `/measurements` | mesures d'un capteur ; `source` = `brutes` ou `nettoyees` |
| GET | `/fusion` | série fusionnée d'une zone et poids horaires |
| GET | `/forecast` | prévisions à 1, 2, 3 h, avec le nom du modèle réellement utilisé |
| GET | `/forecast/quality` | prévisions passées comparées aux mesures réelles, face à la persistance |
| GET | `/forecast/thresholds` | seuils de pic en vigueur |
| GET | `/anomalies` | heures anormales + `seuil_origine` (`absolu_35` ou `p99_site`) |
| GET | `/alerts` | alertes, avec `type` et la mention « non calibré » |
| POST | `/agents/run` | lance un cycle des quatre agents ; `publier=false` par défaut |
| GET | `/agents/log/{run_id}` | journal d'un run : chaque décision, dans l'ordre |
| GET | `/agents/runs` | derniers runs, avec nombre d'étapes et d'échecs |
| POST | `/flux/start` | démarre le rejeu de l'historique à travers les agents ; **409** si un rejeu tourne déjà |
| POST | `/flux/stop` | demande l'arrêt ; le pas en cours se termine d'abord |
| GET | `/flux/state` | état et pas du rejeu ; `depuis=` évite de retélécharger l'historique |

## Codes d'erreur

La traduction est faite une seule fois, dans `deps.traduire()` :

| Exception métier | HTTP | Corps |
|---|---|---|
| `CapteurInconnu` | **404** | `{"erreur": "capteur_inconnu", "detail": …, "aide": …}` |
| `CapteurExclu` | **409** | `{"erreur": "capteur_exclu", …}` |
| `ErreurContrat` | **422** | `{"erreur": "contrat_donnees", …}` |
| période inversée, deux cibles, horizon hors 1–3 | **422** | message Pydantic ou corps explicite |
| base injoignable | **503** | |

Un capteur exclu renvoie 409 et non une liste vide : une liste vide se lirait
« aucune anomalie », ce qui serait faux pour un capteur à 87 % de trous.

Une période sans donnée n'est **pas** une erreur : la réponse vaut 200 avec
`statut = "periode_vide"` et un message qui donne les bornes demandées. L'absence
de mesure est une information du jeu de données, pas une faute du client.

## Le contrat, côté API

- Aucune consigne sanitaire sur un capteur non calibré, **y compris dans la
  réponse JSON** : `conseils` est vide, `niveau_libelle` est nul, et le message
  porte la mention « non calibré ». Vérifié par test sur `marrakech_mima`.
- `/alerts` expose `type` (`sanitaire`, `anomalie_locale`, `pic_prevu`,
  `panne_capteur`) et `donnees_non_calibrees` : le client n'a jamais à deviner.
- Aucune imputation : un trou reste `null` dans la série renvoyée.
- Tous les horodatages sont en UTC.

## Points à connaître avant de lire les chiffres

- **À 1 h, `modele` vaut « Persistance ».** Sur la période de test la persistance
  bat les modèles appris à cet horizon (RMSE 1,128 contre 1,176, soit −4,3 %) ;
  le gain n'apparaît qu'à 2 h (+5,6 %) et 3 h (+11,2 %).
- **`/fusion` : les trois méthodes exposent des poids, pour 13 214 heures sur
  13 656.** Les 442 heures restantes n'ont aucun capteur : la valeur est nulle et
  les poids sont `{}`, parce que la fusion ne comble pas les trous. Les poids sont
  renormalisés sur les capteurs présents et somment donc à 1 (à 1e-6 près, arrondi
  de stockage). Ils viennent de `etl_07_poids_fusion.py` ; le notebook 06 n'avait
  exporté que les séries.
- `/forecast` ne renvoie rien hors d'une zone calibrée : les modèles n'ont été
  entraînés que sur la série fusionnée de Los Angeles.

## Le flux simulé, piloté par l'API

Les trois routes `/flux/*` servent le bouton « Start / Stop » du tableau de bord.
La simulation tourne dans un **fil d'exécution à part**, avec sa propre connexion :
48 pas durent près de trois minutes, bien plus qu'une requête HTTP.

- **Une seule simulation à la fois.** Un deuxième démarrage reçoit 409 : deux
  rejeux simultanés se disputeraient le processeur et rendraient les durées par
  pas illisibles.
- **L'arrêt n'est pas une interruption.** Le pas en cours se termine, puis le fil
  s'arrête — un cycle d'agents coupé au milieu laisserait une trace incomplète
  dans `decisions_agents`. Le statut passe par `arret_demande` avant `arrete`.
- **Arrêter alors que rien ne tourne n'est pas une erreur** : la route rend l'état
  tel quel, pour qu'un bouton puisse être cliqué deux fois sans conséquence.
- **L'état vit en mémoire du serveur** et disparaît avec lui. Les décisions des
  agents, elles, sont validées en base pas à pas : une fois la simulation finie,
  elle reste relisible avec `GET /agents/log/{run_id}`, tous les pas partageant un
  même `run_id`.

## Tests

```bash
python -m pytest tests/test_api.py -q
```

69 tests avec le client de test de FastAPI : une route par bloc, plus les quatre
cas imposés — capteur inconnu (404), capteur exclu (409), période vide (200 +
message), et tentative de consigne sanitaire sur données non calibrées (refusée).
La base doit tourner ; chaque test travaille dans une transaction annulée.

**Exception assumée pour `/flux/*`** : ces dix tests n'utilisent pas la connexion
annulée, parce que la simulation tourne dans son propre fil avec sa propre
connexion et valide ses écritures pas à pas — sinon un arrêt perdrait toute la
trace. Ils restent donc courts (1 à 2 pas) et ne publient aucune alerte.

Comme la transaction annulée ne les couvre pas, leur fixture **supprime la trace
de sa simulation** à la fin de chaque test. Sans ce nettoyage, chaque exécution
de la suite ajoutait une centaine de lignes à `decisions_agents` : le compteur
est passé de 27 à 823 avant que le problème soit vu. Vérifié : la suite laisse
maintenant la table à ses 7 lignes de référence.
