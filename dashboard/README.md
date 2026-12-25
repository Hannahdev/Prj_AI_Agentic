# `dashboard/` — tableau de bord Streamlit (étape 12)

**TITRE** — Interface de lecture et de démonstration du projet.
**BUT** — Rendre lisible, pour Los Angeles, tout ce que la chaîne produit :
capteurs, séries, fusion, prévisions, alertes, journal des agents, flux simulé.
**MÉTHODE** — Streamlit, six pages en navigation latérale, graphiques Plotly, et
un client HTTP qui ne parle qu'à l'API.
**POURQUOI** — L'étape 12 demande une interface *connectée à l'API*. Si le
tableau de bord ouvrait la base directement, il pourrait afficher un chiffre que
l'API refuserait de donner, et le contrat de données ne serait plus vérifiable en
un seul endroit. Aucun `import src.tools` ici, aucune requête SQL.

## Langue

**L'interface est en anglais**, comme demandé. Tout le reste du projet reste en
français : commentaires, docstrings, documentation, et le journal des agents, qui
vient de la base et s'affiche tel quel dans *Agents*. La page *Alerts*, elle,
écrit ses phrases en anglais depuis les champs structurés de chaque alerte.

## Périmètre : Los Angeles, et rien d'autre

L'application est **l'assistant local de qualité de l'air de Los Angeles**.
Les pages, les cartes, les alertes et les cycles d'agents ne portent que sur la
zone `los_angeles` et la ville `Los Angeles`.

Ce périmètre est une **borne d'affichage et de valeur par défaut**, pas une
amputation des données : les lignes marocaines restent en base, les scripts ETL
hors-ligne restent en place, et l'API sert toujours le catalogue entier à qui
le demande explicitement (`GET /capteurs?ville=toutes`). Ce qui change :

| Endroit | Défaut |
|---|---|
| `dashboard/commun.py` | `VILLE = "Los Angeles"`, `ZONE = "los_angeles"` — écrits **une seule fois**, un test l'exige |
| `GET /capteurs` | la ville servie, sauf `ville=toutes` |
| `GET /alerts`, `GET /anomalies` | la zone servie quand aucune cible n'est passée |
| `POST /agents/run` | `ZONE_APPLICATION` quand le corps ne nomme ni zone ni capteur |

Les deux valeurs de l'API se surchargent par variable d'environnement
(`ZONE_APPLICATION`, `VILLE_APPLICATION`) : servir une autre ville ne demande
aucune modification de code.

## Lancer

```bash
docker compose up -d db                                  # la base
python -m uvicorn src.api.main:app --port 8000           # l'API
streamlit run dashboard/app.py                           # le tableau de bord
```

Ou tout en conteneurs, en une commande (étape 13, voir [DOCKER.md](../DOCKER.md)) :

```bash
docker compose up -d --build
```

Dans ce cas l'adresse de l'API vient de la variable `API_URL`
(`http://api:8000`, le nom du service), et non de la valeur locale par défaut.

Puis <http://localhost:8501>. L'URL de l'API est modifiable dans la barre
latérale, sans relancer quoi que ce soit.

L'URL accepte un paramètre de page : `http://localhost:8501/?page=Alerts` ouvre
directement les alertes.

`.streamlit/config.toml` impose un **thème clair** et une écoute **sur 127.0.0.1
seulement**. Les deux sont des choix, pas des réglages par défaut : la palette a
été validée contre la surface claire exacte (#ffffff), et sans la seconde ligne
Streamlit annonce une « External URL » joignable par tout le réseau local.

## Fichiers

| Fichier | Rôle |
|---|---|
| `app.py` | la coquille : barre latérale, navigation, périmètre |
| `theme.py` | la palette validée, la feuille de style, les cartes et pastilles |
| `charts.py` | les constructeurs de figures Plotly |
| `commun.py` | client mémorisé, affichage d'erreur, mise en cadre des séries |
| `api_client.py` | le seul fichier qui connaît les routes de l'API |
| `vues/*.py` | une page par sujet |

## Deux publics, deux groupes de pages

Un habitant veut une réponse en cinq secondes. Un jury veut voir le système
fonctionner. Les plateformes du domaine séparent les deux ; le tableau de bord
fait pareil.

### Vue citoyen — 2 pages

| Page | Ce qu'on y voit |
|---|---|
| **Home** | une carte de situation — phrase du moteur de recommandation, **deux gestes concrets**, pied discret portant l'âge exact de la mesure, la valeur et la tendance —, la liste des stations du bassin avec leur âge, l'expander replié « How the 4 AI agents checked this », les trois prochaines heures en petites cartes, deux nouvelles en anglais clair, la carte des capteurs |
| **Alerts** | alertes sanitaires et anomalies locales, dans des onglets **séparés** |

### Vue experte — 4 pages

| Page | Ce qu'on y voit |
|---|---|
| **Fusion** | référence, capteurs bruts et valeur fusionnée **sur un seul graphique**, écart moyen de chacun à la référence, poids horaires et couverture |
| **Quality** | heures manquantes et fiabilité, ce que la calibration change, prévision **contre persistance** |
| **Agents** | le **graphe LangGraph dessiné**, un bouton pour lancer un cycle, le journal des décisions, et le diagnostic technique replié |
| **Simulation** | le rejeu heure par heure, sous un bandeau **SIMULATION** permanent |

## Les quatre règles d'affichage qui ne se négocient pas

1. **Aucune échelle de couleur sanitaire sans station de référence.** Les
   capteurs de Los Angeles sont confirmés par un moniteur de référence
   co-localisé, donc la carte porte un niveau EPA. Si l'API renvoyait
   `non_calibre: true`, la carte sortirait en **gris**, avec la mention *NOT
   CALIBRATED* et sans conseil : lui peindre un bandeau vert ou rouge
   publierait un avis de santé que les données ne permettent pas de tenir. La
   branche reste testée — `test_vue_citoyen_garde_son_rendu_sans_reference` —
   même si elle ne se déclenche pas aujourd'hui.
2. **Jamais une valeur ancienne présentée comme actuelle.** Chaque carte écrit
   l'heure de sa dernière mesure et son âge — « measured 5 days ago; nothing
   since ». Le jeu de données est historique et toutes les zones ne s'arrêtent
   pas le même jour.
3. **Les capteurs exclus ne paraissent pas dans les vues de lecture.** Au-delà
   de 80 % d'heures manquantes, un capteur ne nourrit ni anomalie ni alerte : il
   est documenté dans *Quality*, et nulle part ailleurs. Test :
   `test_vue_citoyen_cache_les_capteurs_exclus`.
4. **Une prévision est toujours accompagnée de sa réserve**, et une prévision
   absente est annoncée en toutes lettres plutôt que laissée vide. Test :
   `test_prevision_jamais_laissee_muette`.

Et la règle qui les tient toutes : **aucun chiffre sans sa mention de
fiabilité**. C'est ce qui rend le projet défendable.

### Ce qui n'est PAS affiché par défaut

Identifiants de run, charges JSON, variables d'état internes, tableaux bruts.
Rien n'est supprimé — un projet qui trace chaque décision doit pouvoir la
montrer — mais tout cela est replié dans *Agents*, ou derrière un dépliant
« Show the data as a table » sous chaque graphique, qui reste la contrepartie
d'accessibilité exigée par les règles de visualisation.

## L'accueil est branché sur les agents, pas sur un calcul local

Chaque carte de la page `Home` est la fin d'un cycle du graphe LangGraph, lu par
`POST /agents/run` avec **`publier: false`** : la vue citoyen lit l'état du
système, elle n'écrit aucune alerte parce qu'une page a été ouverte.

| Ce qui est affiché | D'où ça vient |
|---|---|
| le niveau et l'indice AQI | `bulletin.indice_aqi`, produit par `src/tools/recommandation.py` (NowCast EPA, bornes de la révision 2024) |
| les deux gestes de la carte | `bulletin.conseils` et `bulletin.fenetres`, c'est-à-dire les phrases de `config/regles_recommandation.json` choisies par l'agent Recommandeur-Citoyen |
| le refus de conseiller sans référence | si `bulletin.non_calibre` vaut `true`, `conseils` est **vide** : l'API refuse de produire une consigne sanitaire sans station de référence, et la page rend ce refus visible au lieu de le combler |
| les trois prochaines heures | `previsions`, produites par l'agent Prévisionniste-Pics, pour la seule zone servie |
| l'expander des quatre agents | `donnees`, `coherence`, `previsions`, `bulletin` du même cycle, rendus en anglais simple depuis les champs **structurés** |

La seule chose que l'interface ajoute est la **traduction** : une table qui met
en regard chaque phrase du fichier de règles et son équivalent anglais. Un test
vérifie qu'aucune phrase du moteur n'est sans traduction, et surtout qu'aucune
phrase n'a été inventée côté interface.

### Mise en mots par Gemini — facultative, et sous garde-fous

`dashboard/formulation.py` peut faire **redire** ces phrases par Gemini (SDK
officiel `google-genai`). Rien n'est actif par défaut : sans
`LLM_MESSAGE_PROVIDER=gemini` **et** `GEMINI_API_KEY`, la page écrit ses textes
modèles, et c'est la voie normale — pas un rattrapage.

Le modèle ne reçoit que des **faits déjà calculés** (calibration, indice,
valeur, conseils, disponibilité d'une prévision, mention d'âge exacte) et n'a le
droit que d'en changer les mots. La proposition est rejetée, et le texte modèle
conservé, dès que l'une de ces conditions tombe :

| Garde-fou | Rejet si… |
|---|---|
| forme | titre vide, ou nombre de gestes différent de l'entrée |
| longueur | titre > 70 caractères, geste > 150 |
| chiffres | **un seul chiffre** apparaît : le modèle reformule des mots, pas des nombres |
| langue | un caractère accenté français traîne dans la sortie |
| non calibré | un mot de niveau sanitaire (`healthy`, `safe`, `aqi`, `forecast`…) apparaît, ou la réserve « not calibrated » disparaît |
| prévision | une prévision est annoncée là où l'API n'en produit aucune |
| catégorie EPA | le texte nomme une autre catégorie que celle calculée (`Good` devient `Moderate`) |
| temps | « right now », « currently », « today »… ou un titre au présent, alors que la mention d'âge dit « ago » |
| panne | SDK absent, clé invalide, erreur, quota, ou plus de **5 s** d'attente |

C'est la même discipline que `reformuler_message()` dans
`src/tools/recommandation.py`, qui tient ce rôle côté serveur pour Ollama. Des
tests rejouent chaque cas avec un **faux client** : la suite n'a besoin ni de
clé, ni de réseau.

Le modèle est `gemini-3.5-flash-lite` (réglable par `GEMINI_MODEL`). **Mesuré**
le 25 décembre 2026 : `gemini-3.8-flash` échouait en 503 ou 504, le modèle léger
répondait en 1 à 3 s une fois le SDK chargé. La page n'attend **jamais plus de
5 secondes**, limite tenue dans l'interface car l'API refuse un délai inférieur à
dix secondes. Une phrase réussie est gardée six heures, un échec dix minutes.

Pour vérifier qu'un vrai modèle répond — ce qu'un test ne doit justement pas
faire —, `python verifier_llm.py` appelle les deux chemins (Gemini côté
interface, Ollama côté serveur) et affiche soit le texte accepté, soit la
**raison exacte** du repli. Il n'affiche jamais la clé, seulement sa présence.


## Deux délais, et pourquoi ils valent ce qu'ils valent

`/forecast` relit toute la série fusionnée à chaque appel. **Mesuré** : 0,2 s
depuis la machine, mais 6 s, 13 s puis 36 s depuis le conteneur du tableau de
bord, par le réseau de compose. Deux conséquences, toutes deux dans
`dashboard/` :

- le délai du client est passé de 20 s à **60 s** (`DELAI`, dans
  `api_client.py`) : à 20 s, une API parfaitement saine affichait un bloc
  « timeout » ;
- la page d'accueil **réutilise** le dernier cycle d'agents connu pendant six
  heures (`run_agents_cache`, dans `commun.py`), au lieu d'en relancer un à
  chaque ouverture. **Mesuré** : un cycle prend 5 à 8 s (7,5 s pour
  `los_angeles`) et laisse dix décisions dans la mémoire des agents. Sans réutilisation, le journal de la page *Agents* se
  remplirait de passages déclenchés par un simple coup d'œil, et on n'y lirait
  plus les vraies évaluations. Le bouton **« Refresh now »**, dans l'expander
  de la page d'accueil, relance un cycle à la demande.

## Le client HTTP ne lève jamais

Chaque appel rend `(donnees, erreur)`. L'erreur est le corps normalisé de l'API —
`erreur`, `detail`, `aide` — plus le code HTTP. Une API éteinte produit donc à
l'écran la commande pour la lancer, et non une trace Python. Un tableau de bord
qui plante n'explique rien.

## Le garde-fou de calibration est un élément d'interface

Partout où une valeur de capteur non calibré apparaît, le bandeau **NOT
CALIBRATED** l'accompagne, et il dit pourquoi : pas de station de référence, donc
aucune confirmation possible, seuil d'anomalie pris sur le p99 du site, et
**aucune consigne sanitaire**. Un capteur `exclu` porte son propre bandeau.

L'API garantit déjà qu'aucun conseil ne sort sur ces capteurs. Le rôle du tableau
de bord est de rendre cette limite visible, pas de la masquer derrière un joli
graphique. Un test vérifie à l'écran que la page dit d'où vient cette garantie
(`test_appli_annonce_la_verification_des_mesures`).

## Parti pris visuel : une page de journal

Le tableau de bord est **clair**, pas sombre. Un fond sombre convient à une
console d'exploitation regardée toute la journée ; cette page est lue quelques
secondes par quelqu'un qui veut savoir s'il peut sortir. Le modèle est donc
celui d'un quotidien : un papier chaud (#faf8f5), des cartes blanches posées
dessus, un titre sérif, et la couleur réservée à ce qui porte une information.

| Décision | Pourquoi |
|---|---|
| fond chaud, cartes blanches | sur un écran, du blanc pur en pleine page éblouit et aplatit les cartes, qui sont blanches elles aussi |
| titres en **sérif système** (`Iowan Old Style`, `Palatino`, `Georgia`) | aucune police distante : une page qui dépend d'un CDN change de typographie dès que le réseau manque, et le projet tourne aussi hors ligne |
| statut porté par la **pastille**, pas par un liseré de couleur | une carte cerclée de rouge crie avant d'être lue ; la pastille dit la même chose, avec son mot |
| stations en **lignes séparées par un filet**, dans une seule carte | trois cartes empilées donnaient trois objets à regarder là où il n'y a qu'une liste |
| l'âge de la mesure **dans l'en-tête** | la première question devant un chiffre est « de quand ? » ; la poser au niveau du titre évite de la répéter sous chaque valeur |
| deux jeux de couleurs AQI : remplissage et **encre** | le jaune officiel plafonne à 2,3:1 sur blanc — reconnaissable comme fond, illisible comme texte. L'encre assombrie dépasse 4,5:1 (mesuré) |

La carte géographique suit : `carto-positron` au lieu de `carto-darkmatter`,
sans quoi elle ferait un trou noir dans la feuille.

## Règles de visualisation appliquées

- **Palette à ordre fixe, jamais cyclée.** L'ordre des huit teintes est le
  mécanisme de sécurité pour les daltonismes, pas une question de goût : la
  séparation minimale entre teintes adjacentes a été mesurée par
  `validate_palette.js` contre la surface claire #ffffff : bande de clarté,
  plancher de chroma, séparation daltonisme (pire paire 10,2 en deutéranopie),
  plancher en vision normale (16,7) et contraste — **tout passe**. Le même jeu
  de huit teintes rangé autrement retombait à 6,1 : l'ordre EST le résultat, et
  un test le fige.
- **Une couleur suit l'entité, jamais son rang.** Masquer un capteur ne repeint
  pas les autres. Test : `test_courbes_series_une_couleur_par_entite_pas_par_rang`.
- **Jamais deux axes y.** Prévision et mesure sont des µg/m³ : une seule échelle.
  Les erreurs moyennes vont dans leur propre graphique.
- **Couleurs d'état réservées.** Les niveaux `info` / `vigilance` / `alerte`
  utilisent la palette d'état, jamais une couleur de série, et viennent toujours
  avec une icône et un libellé.
- **Compensation.** Chaque courbe porte une **étiquette directe** en bout quand
  les séries sont peu nombreuses, et chaque graphique garde une **vue tableau**
  dépliable.
- **L'échelle AQI est une exception assumée.** Les six teintes de l'EPA (vert,
  jaune, orange, rouge, violet, marron) échouent au contrôle « rampe ordinale » :
  leur clarté n'est pas monotone, le jaune étant plus clair que le vert. On garde
  quand même l'échelle officielle, parce qu'un public habitué la reconnaît, et on
  applique la compensation prévue : **icône + libellé + valeur chiffrée toujours
  affichés**, jamais la couleur seule. Test :
  `test_niveau_aqi_sort_toujours_une_icone_et_un_libelle`.
- **Les trous restent des trous.** Aucune courbe n'est interpolée ; une série sans
  aucune mesure sur la période est annoncée en clair au lieu d'être supprimée en
  silence.
- **Le titre dit ce qui est montré, pas ce qu'il faut en conclure**, et la réserve
  voyage avec le graphique — par exemple : « un rejeu court mesure un épisode, pas
  un modèle ».

## La carte

La carte est un `Scattermap` Plotly, avec le fond `carto-positron`. Les tuiles
sont servies en ligne : **sans réseau, les marqueurs s'affichent quand même**, sur
un fond vide. Un interrupteur *Base map* bascule vers un nuage longitude /
latitude sans tuiles, qui reste lisible dans tous les cas.

La couleur du statut est toujours doublée : **forme** du marqueur (cercle =
calibré, carré = non calibré, croix = exclu) et **étiquette** au survol.

Une remarque qui compte pour la soutenance : les capteurs servis sont à moins
d'un kilomètre les uns des autres. Le zoom se **déduit de l'étendue des
points** au lieu d'être écrit en dur, si bien que la carte s'ouvre serrée sur
le bassin de Los Angeles et resterait juste pour un autre jeu de stations.

## Tests

```bash
python -m pytest tests/test_dashboard.py -q      # 64 tests
```

Deux familles, et c'est voulu :

- **47 tests sans dépendance** sur `theme.py`, `charts.py` et `api_client.py` :
  palette, ordre fixe, séparation des couleurs d'état, bornes AQI 2024,
  échappement du HTML, trous jamais reliés, une seule échelle de valeur, erreurs
  réseau. S'y ajoutent les garde-fous de la vue citoyen : deux gestes au plus
  par bande AQI, aucune formule de santé dans la réserve des zones non
  calibrées, âge de la mesure écrit en toutes lettres, nouvelles réécrites en
  anglais depuis les champs structurés, traduction complète — et non inventée —
  des règles du moteur, bande déduite de l'indice AQI rendu par l'API, et
  résumé des quatre agents tenu sur des champs structurés. Ils tournent toujours.
- **17 tests sur `app.py`** avec `AppTest`, le banc d'essai de Streamlit, qui
  exécute vraiment le script, **page par page** : aucune exception nulle part,
  six entrées de navigation, interface en anglais, bandeau de non-calibration
  présent, alertes sanitaires séparées des anomalies, graphiques et tableaux
  rendus, technique rangé dans *Agents*, bandeau *SIMULATION* toujours là,
  graphe LangGraph dessiné, capteur exclu absent de la vue citoyen, aucun
  jargon technique sur *Home* (ni seuil, ni p99, ni code de capteur), et
  **aucune autre ville** nommée sur aucune des six pages.
  Comme le tableau de bord ne parle qu'à l'API, **ils sont ignorés avec un message
  explicite si aucun serveur n'écoute** sur le port 8000, au lieu de faire échouer
  la suite sur une dépendance externe.
