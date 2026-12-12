# Conteneurisation (étape 13)

**TITRE** — La pile complète en une commande.
**BUT** — Lancer la base, l'API et le tableau de bord sans installer Python ni
aucune dépendance sur la machine.
**MÉTHODE** — Une image unique (`Dockerfile`) partagée par trois services de
`docker-compose.yml`, qui ne diffèrent que par leur commande.
**POURQUOI** — C'est la garantie que le projet tourne ailleurs que sur la machine
où il a été écrit : le jour de la soutenance, ou chez le binôme.

## Démarrer

```bash
docker compose up -d --build
docker compose run --rm loader      # une seule fois : charge les données
```

| Service | Adresse | Rôle |
|---|---|---|
| `dashboard` | <http://localhost:8501> | l'interface, en anglais |
| `api` | <http://localhost:8000/docs> | les 16 routes et leur documentation |
| `db` | `localhost:5432` | PostgreSQL 16 + PostGIS 3.4 |
| `loader` | — | service à usage unique, chargement des données |
| `pgadmin` | <http://localhost:5050> | facultatif : `docker compose --profile outils up -d` |

Arrêter : `docker compose down`. Tout remettre à zéro, schéma compris :
`docker compose down -v && docker compose up -d --build`.

Ports modifiables sans toucher au fichier : `API_PORT`, `DASHBOARD_PORT`,
`POSTGRES_PORT`, `PGADMIN_PORT`.

## Une seule image pour trois services

L'API et le tableau de bord importent le même code (`src/tools`, `src/agents`) et
les mêmes bibliothèques. Deux images doubleraient le temps de construction et la
taille pour rien. Les services se distinguent par leur `command`.

## Ce qui est monté et non copié

| Dossier | Pourquoi |
|---|---|
| `models/` | 150 Mo de modèles entraînés, nécessaires **à l'exécution** : sans eux, pas de calibration, pas d'anomalie, pas de prévision |
| `data/`, `results/` | utiles au seul chargeur ; régénérables par les ETL, et la licence OpenAQ s'applique à leur redistribution |

Les trois sont montés **en lecture seule** : aucun conteneur n'a de raison de les
modifier. Conséquence à connaître : l'image ne suffit pas à elle seule, il faut
le dépôt à côté. C'est le bon compromis ici — une image de 1,2 Go qu'on
reconstruit à chaque réentraînement serait pire.

## Trois pièges évités, qui méritent d'être connus

**1. `POSTGRES_PORT` est codé à 5432 pour l'API, pas repris de l'environnement.**
Cette variable règle le port *publié sur la machine*. À l'intérieur du réseau de
compose, PostgreSQL écoute toujours sur 5432. Reprendre `${POSTGRES_PORT}` dans
le service `api` aurait cassé la connexion dès que quelqu'un publie la base sur
un autre port — une panne qui ne se voit qu'en changeant le port.

**2. Le tableau de bord écoute sur `0.0.0.0`, mais seulement dans le conteneur.**
`.streamlit/config.toml` impose `127.0.0.1` pour l'usage local, afin que
Streamlit n'annonce pas une « External URL » ouverte au réseau. Dans un
conteneur, cette même valeur rendrait la redirection de port inopérante : la
boucle locale du conteneur n'est pas celle de la machine. Les options de la ligne
de commande de `docker-compose.yml` écrasent le fichier, et l'exposition réelle
reste décidée par `ports`.

**3. Le chargeur a un profil, pour ne pas démarrer avec les autres.**
Il tourne une fois, écrit en base, et s'arrête. Sans profil, `docker compose up`
le relancerait à chaque démarrage. Le chargement est idempotent — deux passages
donnent les mêmes comptes — mais le relancer sans le vouloir reste inutile et
long.

## Versions épinglées

Le `Dockerfile` installe `requirements.lock.txt`, qui fige les versions exactes
avec lesquelles tout a été validé, et non les bornes souples de
`requirements.txt`.

**Ce n'est pas du zèle.** Les modèles de `models/*.pkl` ont été entraînés sous
scikit-learn 1.7.2, et leur relecture n'a été vérifiée que sous 1.9.0 (écart de
reproduction mesuré : 5,7·10⁻¹⁴ µg/m³). Laisser pip choisir « la dernière version
≥ 1.7 » ferait un jour charger ces pickles sous une version non testée — sans
erreur visible, mais avec des prédictions possiblement différentes.

`matplotlib` n'entre pas dans l'image : il ne sert qu'aux notebooks.

## Sécurité

- `.dockerignore` exclut `.env`. Une image se partage, et `docker history` relit
  les couches : une clé d'API qui y entre est publiée.
- Les conteneurs tournent sous un utilisateur sans privilège (`airq`, uid 10001).
  Rien ici n'a besoin de root.
- **Le mot de passe de la base n'a aucune valeur par défaut.** Il est lu depuis
  `.env`, qui est hors du dépôt et hors de l'image. `docker compose up` échoue
  avec un message qui dit quoi faire si la variable manque — c'est voulu : un
  repli commode est un repli que personne ne change. Jusqu'au 11 décembre 2026,
  un mot de passe de développement figurait en dur dans quatre fichiers du
  dépôt ; il a été retiré, et un test vérifie qu'il ne revient pas.
- **Les quatre ports sont publiés sur `127.0.0.1` seulement.** Sans ce préfixe,
  Docker publie sur `0.0.0.0` : la base, l'API, le tableau de bord et pgAdmin
  deviennent joignables par tout le réseau local, et le pare-feu de Windows n'y
  change rien puisque Docker insère ses propres règles. Un `docker compose up`
  sur le réseau d'une université ouvrait donc PostgreSQL à tout le monde.

## Les tests ne tournent pas dans les conteneurs

`pytest` n'est pas installé dans l'image, et c'est volontaire : la suite a besoin
de la base chargée, et plusieurs tests écrivent dans une transaction annulée. On
la lance depuis la machine, contre la base du conteneur :

```bash
docker compose up -d
python -m pytest
```

Les six tests qui exécutent vraiment `dashboard/app.py` ont besoin d'une API en
écoute. Avec la pile en marche, l'API du conteneur répond sur le port 8000 et ils
s'exécutent ; sinon ils sont ignorés avec le message qui dit comment la lancer.
