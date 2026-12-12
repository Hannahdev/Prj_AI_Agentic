# Base de données du projet (PostgreSQL / PostGIS)

## Démarrage

```bash
# depuis la racine Prj_AI_Agentic/
docker compose up -d
docker compose logs -f db          # attendre « database system is ready to accept connections »

pip install psycopg2-binary        # si ce n'est pas déjà fait
python db/load_data.py             # charge toutes les données déjà préparées
```

Interface web facultative (pour la démonstration) :

```bash
docker compose --profile outils up -d     # pgAdmin sur http://localhost:5050
```

Le schéma `db/schema.sql` n'est exécuté qu'au **premier** démarrage (quand le volume
est vide). Après une modification du schéma :

```bash
docker compose down -v && docker compose up -d && python db/load_data.py
```

## Identifiants par défaut

Définis dans `docker-compose.yml`, surchargeables par un fichier `.env` :

| Variable | Défaut |
|---|---|
| `POSTGRES_DB` | `airquality` |
| `POSTGRES_USER` | `airq` |
| `POSTGRES_PASSWORD` | **aucun — obligatoire** |
| `POSTGRES_PORT` | `5432`, publié sur `127.0.0.1` seulement |

**`POSTGRES_PASSWORD` n'a aucune valeur par défaut**, ni dans
`docker-compose.yml`, ni dans `src/tools/db.py`, ni dans `db/load_data.py`.
`docker compose up` échoue avec un message qui dit quoi faire, et les deux
modules Python lèvent une `RuntimeError` explicite.

C'était un vrai défaut : jusqu'au 11 décembre 2026, un mot de passe de
développement figurait en dur dans ces quatre fichiers, donc dans le dépôt. Un
repli commode est un repli que personne ne change. La chaîne elle-même a été
retirée du dépôt, documentation comprise, et un test vérifie qu'elle ne revient
pas — y compris citée en exemple.

Copier `.env.example` vers `.env` et y mettre une valeur :

```bash
python -c "import secrets,string; print(''.join(secrets.choice(string.ascii_letters+string.digits) for _ in range(28)))"
```

## Les tables, dans l'ordre du pipeline

| Table | Contenu | Produite par |
|---|---|---|
| `capteurs` | catalogue des stations, position PostGIS, licence, `calibrable` | `fetch_la_metadata.py`, `etl_06_collect_maroc.py` |
| `mesures_brutes` | mesures horaires telles que renvoyées par OpenAQ | `etl_01`, `etl_04`, `etl_06` |
| `mesures_nettoyees` | après bornes physiques et retrait des pics isolés | `etl_02`, `etl_05`, `etl_06` |
| `mesures_fusionnees` | fusion pondérée des capteurs de Los Angeles | notebook 06 |
| `previsions` | prévisions h+1, h+2, h+3 et pics annoncés | notebook 07 |
| `anomalies` | Isolation Forest + dépassement de seuil | notebook 07, `etl_06` |
| `alertes` | messages destinés au citoyen | dérivées au chargement, puis agent Recommandeur |
| `decisions_agents` | **mémoire** : une ligne par action d'agent, chaînée par `parent_id` | agents LangGraph (trace de départ chargée) |

Deux vues sont prévues pour le dashboard : `v_dernieres_mesures` (carte) et
`v_qualite_capteurs` (bilan qualité).

## Requêtes d'exemple

```sql
-- Capteurs à moins de 2 km de la station de référence de Los Angeles
SELECT c.code, c.nom,
       round(ST_Distance(c.geom, r.geom)::numeric, 1) AS distance_m
FROM capteurs c, capteurs r
WHERE r.code = 'pm25_ref' AND c.code <> 'pm25_ref'
  AND ST_DWithin(c.geom, r.geom, 2000)
ORDER BY distance_m;

-- Qualité de chaque capteur (équivalent SQL des audits ETL)
SELECT * FROM v_qualite_capteurs ORDER BY ville, code;

-- Erreur réelle des prévisions, par horizon
SELECT horizon_h,
       count(*) AS n,
       round(avg(abs(valeur_prevue - valeur_observee))::numeric, 3) AS mae
FROM previsions
WHERE valeur_observee IS NOT NULL
GROUP BY horizon_h ORDER BY horizon_h;

-- Rejouer un run d'agents depuis la mémoire
SELECT ts, agent, action, justification
FROM decisions_agents
WHERE run_id = (SELECT run_id FROM decisions_agents ORDER BY ts DESC LIMIT 1)
ORDER BY ts;

-- Alertes reposant sur des capteurs NON calibrés (Maroc)
SELECT ts_emission, ville, niveau, message
FROM alertes WHERE donnees_non_calibrees
ORDER BY ts_emission DESC LIMIT 20;
```

## Remarque importante sur les données marocaines

Les capteurs de Benguerir et Marrakech sont tous des capteurs bas coût
(`capteurs.calibrable = FALSE`) : aucune station de référence n'existe au Maroc dans
OpenAQ, donc leurs mesures **ne sont pas calibrées**. Toute alerte qui en découle porte
`alertes.donnees_non_calibrees = TRUE` et doit rester prudente sur la valeur absolue.

## Contrat de données

Le schéma est figé : voir **[CONTRAT_DONNEES.md](CONTRAT_DONNEES.md)** pour les colonnes,
les statuts, les types d'alerte et la règle calibré / non calibré. Toute évolution du
schéma passe par ce document.

## Validation exécutée (11 décembre 2026)

Base créée de zéro (`docker compose down -v && docker compose up -d`) puis chargée
deux fois de suite, avec PostgreSQL 16 / PostGIS 3.4 :

| Table | Passe 1 | Passe 2 |
|---|---|---|
| capteurs | 8 | 8 |
| mesures_brutes | 99 441 | 99 441 |
| mesures_nettoyees | 149 088 | 149 088 |
| mesures_fusionnees | 40 968 | 40 968 |
| previsions | 8 631 | 8 631 |
| anomalies | 495 | 495 |
| alertes | 495 | 495 |
| decisions_agents | 7 | 7 |

Les comptes identiques confirment l'idempotence. `schema.sql` est joué sans erreur à
l'initialisation, et les deux vues comme les requêtes PostGIS (distance capteur ↔
référence : 0,01 / 0,26 / 1,18 km à Los Angeles) retournent les valeurs attendues.

### Seuils par site : effet mesuré

Le seuil absolu de 35 µg/m³ hérité de Los Angeles produisait 3 597 alertes, dont
3 475 sur des capteurs marocains non calibrés — un agent qui alerte en permanence.
En comparant chaque capteur non calibré à son propre p99, on obtient :

| Alerte | Nombre | Données |
|---|---|---|
| `sanitaire` | 97 | calibrées (Los Angeles) |
| `anomalie_locale` | 373 | **non calibrées**, toutes marquées |
| `pic_prevu` | 25 | calibrées |

Taux d'anomalies obtenu : 1,01 % (Marrakech), 1,00 % (um6p2), 0,99 % (arc) de leurs
heures valides — l'ordre de grandeur visé. `benguerir_um6p1` (87,4 % de trous) est
écarté par la règle de fiabilité ; ses mesures restent en base.

Garde-fou vérifié : une alerte `sanitaire` posée sur des données non calibrées est
refusée par la base (`chk_sanitaire_calibree`), et les 373 alertes marocaines portent
toutes la mention « NON CALIBRÉ » dans leur message, au niveau `vigilance` au maximum.

## Poids de fusion horaires (ajout du 11 décembre 2026)

`mesures_fusionnees.poids` était NULL pour `moyenne_simple` et `poids_adaptatifs` :
le notebook 06 n'exportait que les séries fusionnées, pas les poids heure par heure.

`etl_07_poids_fusion.py` comble ce manque. Il relit les modèles de calibration déjà
sauvegardés (`models/fusion_calibrateur.pkl`, le même fichier que `src/tools/`
charge à l'exécution), recalcule les poids des trois méthodes, les masque sur les
capteurs absents, les renormalise, et écrit `results/fusion_poids.csv`
(98 304 lignes, format long : heure, méthode, capteur, poids).

Le script refuse d'écrire si la fusion recalculée ne reproduit pas
`results/fusion_series.csv` : c'est le garde-fou qui évite de publier des poids
incohérents avec les valeurs déjà en base. Écart mesuré le 11 décembre 2026 :
**5,7·10⁻¹⁴ µg/m³** pour les trois méthodes, soit la précision machine.

```bash
python etl_07_poids_fusion.py     # -> results/fusion_poids.csv
python db/load_data.py            # recharge, poids compris
```

Après rechargement :

| Méthode | Lignes | Avec poids | Somme des poids par heure |
|---|---|---|---|
| `moyenne_simple` | 13 656 | 13 214 | 0,999999 – 1,000000 |
| `poids_fixes` | 13 656 | 13 214 | 1,000000 – 1,000000 |
| `poids_adaptatifs` | 13 656 | 13 214 | 0,999999 – 1,000001 |

Les 442 heures sans poids sont celles où aucun capteur ne mesure : leur valeur
fusionnée est NULL. La fusion réduit la fréquence des trous, elle ne les comble pas.

`moyenne_simple` est écrite comme une fusion à poids égaux (1/n sur les capteurs
présents), ce qui est mathématiquement sa définition et permet de comparer les
trois méthodes sur un même graphique.

Deux corrections au passage dans `charger_fusion` :
`ON CONFLICT ... DO UPDATE` ne mettait pas `poids` à jour, donc un rechargement
n'aurait jamais corrigé les NULL ; et `n_capteurs` est maintenant le nombre de
capteurs réellement pondérés, et non plus un comptage séparé.

## Chargement depuis un conteneur (étape 13)

Le chargeur est aussi un service de `docker-compose.yml`, à usage unique :

```bash
docker compose up -d --build
docker compose run --rm loader
```

Il a besoin de `data/`, `results/` et `models/`, qui lui sont montés en lecture
seule. Le chargement reste idempotent : deux passages donnent les mêmes comptes.
Voir [../DOCKER.md](../DOCKER.md).
