# `src/tools/` — boîte à outils des agents

Pont entre la base PostgreSQL/PostGIS et les agents LangGraph. **Un outil = une
fonction**, avec des entrées et une sortie explicites. Aucun agent n'écrit de SQL ni
ne charge un modèle lui-même.

Le schéma n'est pas modifié par ces modules : ils respectent
[../../db/CONTRAT_DONNEES.md](../../db/CONTRAT_DONNEES.md).

## Les outils

| Module | Fonction | Sortie |
|---|---|---|
| `mesures.py` | `lire_mesures(conn, code, debut, fin, source)` | DataFrame `valeur`, `hors_bornes`, `pic_isole` |
| | `lire_fusion(conn, zone, methode, debut, fin)` | DataFrame `valeur`, `n_capteurs`, `poids` |
| | `decrire_capteur(conn, code)` | dict (calibrable, fiabilite, seuil_local…) |
| | `capteurs_actifs(conn, ville, calibrable)` | liste de dict, sans les capteurs `exclu` |
| `collecte.py` | `verifier_disponibilite(conn, code, maintenant)` | dict `statut` (`actif`/`muet`/`exclu`/`sans_donnees`) + `raison` |
| | `detecter_trous(conn, code, bloc_min_h)` | dict + DataFrame des blocs, le plus long d'abord |
| | `collecter_mesures(code=…, sensor_id=…, essais=3)` | dict `statut`/`raison`/`mesures` — **jamais d'exception** |
| | `rejouer_flux(conn, code=…, zone=…, pas_h)` | générateur : `ts`, `valeur`, `fenetre` (tout le passé) |
| `coherence.py` | `controler_coherence(conn, code, voisins…)` | dict `statut` (`valide`/`incoherent`/`indecidable`) + `raison` + `motifs` |
| `fiabilite.py` | `evaluer_previsions(conn, zone, horizon)` | DataFrame `rmse`, `rmse_persistance`, `gain_rmse_pct`, `verdict` |
| | `mettre_a_jour_fiabilite(conn, code, appliquer)` | DataFrame des changements ; `appliquer=False` = simulation |
| | `resume_fiabilite(conn)` | DataFrame d'ensemble |
| `recommandation.py` | `recommander(conn, code=…, zone=…, public, reformuler)` | dict : niveau, conseils, `message_modele`, `message` |
| | `emettre_recommandation(conn, …)` | dict `bulletin`/`publiee`/`alerte` |
| | `niveau_pour(valeur, referentiel)` | dict : code, libellé, `indice_aqi`, source |
| | `nowcast(serie)` | dict `valeur`/`methode`/`heures_utilisees` |
| | `reformuler_message(texte)` | tuple (texte ou None, raison) |
| `calibration.py` | `calibrer_capteur(conn, code, debut, fin)` | DataFrame `brut`, `calibre` |
| | `fuser_zone(conn, zone, methode, debut, fin)` | DataFrame `valeur`, `n_capteurs`, `poids` |
| `anomalies.py` | `detecter_anomalies(conn, code=…, zone=…)` | DataFrame `valeur`, `seuil`, `seuil_origine`, `depasse_seuil`, `score`, `anomalie_iforest`, `anomalie` |
| `prevision.py` | `prevoir(conn, zone, horizons, ts)` | DataFrame `horizon_h`, `ts_cible`, `valeur_prevue`, `modele`, `seuil_pic`, `pic_annonce` |
| | `seuils_pic()` | dict `{absolu, relatif}` |
| `alertes.py` | `emettre_alerte(conn, type, message, …)` | dict de l'alerte écrite |
| | `lire_alertes(conn, zone, ville, type, depuis)` | DataFrame |
| `memoire.py` | `nouveau_run()` | str (UUID) |
| | `journaliser_decision(conn, run_id, agent, action, …)` | int (id) |
| | `relire_run(conn, run_id)` | DataFrame de la trace complète |
| | `derniers_runs(conn, limite)` | DataFrame |

## Trois règles qui traversent tous les outils

1. **Aucune imputation.** Une heure sans mesure reste `NaN`, partout, y compris dans
   les variables des modèles (`min_periods` complet). Conséquence voulue : aucune
   prévision ni correction n'est produite sur un trou.
2. **Calibré ou non calibré décide de tout.** Les capteurs marocains n'ont aucune
   station de référence. Ils sont comparés à leur propre p99, et ne peuvent produire
   que des alertes `anomalie_locale` portant la mention « non calibré ».
3. **En cas de doute, lever une exception.** `ErreurContrat`, `CapteurInconnu`,
   `CapteurExclu`. Un agent doit s'arrêter et expliquer, pas renvoyer une sortie
   trompeuse. Un résultat vide se lirait « aucune anomalie », ce qui serait faux.

## Deux décisions à connaître avant de brancher les agents

**À 1 heure, `prevoir()` renvoie la persistance**, pas un modèle appris : la
persistance est meilleure à cet horizon (RMSE 1,128 contre 1,176, soit −4,3 %). Le
gain des modèles n'apparaît qu'à 2 h (+5,6 %) et 3 h (+11,1 %). La colonne `modele`
dit toujours ce qui a servi.

**Hors de Los Angeles, Isolation Forest ne décide pas.** Entraîné là-bas, il signalait
11 à 18 % des heures au Maroc. Ses colonnes `score` et `anomalie_iforest` sont
conservées comme information, mais la colonne `anomalie` ne retient que le
dépassement du seuil du site.

## Référentiels de niveaux et rôle du LLM

`recommandation.py` classe les concentrations avec deux référentiels, définis dans
[../../config/regles_recommandation.json](../../config/regles_recommandation.json) —
seuils, conseils, sources et numéros de version, à citer dans le rapport :

- **EPA, indice AQI pour le PM2.5, révision de 2024** (par défaut). Attention : cette
  révision a abaissé la borne bon/modéré à 9,0 µg/m³ et déplacé les bornes hautes de
  150,4 et 250,4 vers 125,4 et 225,4. Un test vérifie que l'ancienne table de 2012
  n'est pas réintroduite par erreur.
- **OMS, lignes directrices de 2021** : valeur guide de 15 µg/m³ sur 24 h, paliers
  supérieurs reprenant les cibles intermédiaires.

Ces bornes portent sur des **moyennes sur 24 h**, alors que nos mesures sont horaires.
Le module applique donc le **NowCast de l'EPA** (moyenne pondérée des 12 dernières
heures, qui privilégie les heures récentes), comme le fait AirNow pour publier un
niveau à partir de données horaires. Sans historique suffisant, la valeur horaire
brute sert de repli et `methode_valeur` le signale.

**Le LLM reformule, il ne décide rien.** Ollama reçoit le texte modèle et ne doit en
changer que les mots. Cinq garde-fous, chacun testé : reformulation désactivée dans
les règles, Ollama injoignable ou trop lent, réponse vide ou démesurée, **chiffre
absent du texte d'origine**, mention d'absence de calibration disparue. Dans chaque
cas, le texte modèle est conservé et `raison_reformulation` dit pourquoi. Le message
modèle est donc toujours disponible, même sans LLM.

## Utilisation

```python
from src.tools import (connexion, capteurs_actifs, detecter_anomalies,
                       emettre_alerte, nouveau_run, journaliser_decision)

run = nouveau_run()
with connexion() as conn:
    for capteur in capteurs_actifs(conn, ville="Marrakech"):
        a = detecter_anomalies(conn, code=capteur["code"])
        retenues = a[a["anomalie"]]
        journaliser_decision(
            conn, run, "Prévisionniste-Pics", "Détection d'anomalies",
            outil="detecter_anomalies",
            entree={"capteur": capteur["code"]},
            sortie={"anomalies": int(len(retenues)),
                    "seuil_origine": "p99_site"},
            justification="Seuil du site : capteur non calibré.")
        for ts, ligne in retenues.tail(1).iterrows():
            emettre_alerte(conn, type="anomalie_locale", code=capteur["code"],
                           message=f"Valeur inhabituelle pour ce site : {ligne['valeur']:.1f} µg/m³.",
                           valeur=float(ligne["valeur"]), seuil=float(ligne["seuil"]),
                           ts_emission=ts)
```

`connexion()` valide la transaction à la sortie, ou l'annule si une exception est
levée. Pour un agent en lecture seule : `connexion(lecture_seule=True)`.

## Tests

```bash
docker compose up -d
python db/load_data.py        # une seule fois
python -m pytest              # 193 tests
```

Ce sont des **tests d'intégration**, exécutés contre la vraie base : des objets
simulés ne diraient rien des contraintes du schéma ni des types ENUM, qui sont
justement ce que l'on veut vérifier. Chaque test travaille dans une transaction
annulée à la fin, donc les données du projet ne sont jamais modifiées.

Chaque fonction est couverte pour le cas normal, les données vides, le capteur
`exclu`, et le refus d'une alerte `sanitaire` sur des données non calibrées — ce
dernier est vérifié deux fois : côté Python (message utile à l'agent) et côté base
(contrainte `chk_sanitaire_calibree`, qui rend l'erreur impossible même si ce code
était contourné).

Aucun test ne touche au réseau : `collecter_mesures` et `reformuler_message`
reçoivent une fausse session. C'est ce qui permet de vérifier le plafond d'essais de
l'API sans consommer le quota, et le repli du LLM sans installer Ollama.
