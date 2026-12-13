# -*- coding: utf-8 -*-
"""
Tests de la conteneurisation (étape 13).

CE QUE CES TESTS FONT : ils lisent `docker-compose.yml`, le `Dockerfile` et
`.dockerignore` comme des fichiers texte, et vérifient les règles qu'on ne peut
pas se permettre de casser par inattention. Ils ne construisent ni ne lancent
aucun conteneur : Docker n'est pas une dépendance de la suite de tests.

POURQUOI ces tests existent : trois des réglages vérifiés ici provoquent des
pannes qui ne se voient pas tout de suite — un port interne repris de
l'environnement, une adresse d'écoute qui rend la redirection inopérante, un
service à usage unique qui redémarre en boucle. Un relecteur qui « simplifie »
l'un des trois casserait la pile sans qu'aucun autre test ne bronche.
"""

import io
import os

import pytest

yaml = pytest.importorskip("yaml", reason="pyyaml requis pour lire le compose")

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _lire(nom):
    return io.open(os.path.join(RACINE, nom), encoding="utf-8").read()


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(_lire("docker-compose.yml"))


# =====================================================================
# les services attendus
# =====================================================================
def test_les_six_services_sont_declares(compose):
    assert set(compose["services"]) == {"db", "api", "dashboard", "loader",
                                        "ollama", "pgadmin"}


def test_un_up_simple_lance_base_api_et_dashboard(compose):
    """La promesse de l'étape : un seul `docker compose up` suffit.

    Un service avec un profil ne démarre PAS sans son profil. Les trois services
    de la pile n'en ont donc aucun, et les deux services accessoires en ont un.
    """
    sans_profil = {n for n, s in compose["services"].items()
                   if not s.get("profiles")}
    assert sans_profil == {"db", "api", "dashboard"}


def test_le_chargeur_ne_demarre_pas_tout_seul(compose):
    """POURQUOI: il tourne une fois puis s'arrête. Sans profil, `up` le
    relancerait à chaque démarrage."""
    assert compose["services"]["loader"]["profiles"] == ["chargement"]


# =====================================================================
# les trois pièges
# =====================================================================
@pytest.mark.parametrize("service", ["api", "loader"])
def test_le_port_interne_de_la_base_est_fige(compose, service):
    """PIÈGE 1 : `POSTGRES_PORT` règle le port PUBLIÉ sur la machine.

    Dans le réseau de compose, PostgreSQL écoute toujours sur 5432. Reprendre
    ${POSTGRES_PORT} ici casserait la connexion dès que quelqu'un publie la base
    sur un autre port — une panne invisible jusqu'à ce changement.
    """
    env = compose["services"][service]["environment"]
    assert str(env["POSTGRES_PORT"]) == "5432"
    assert env["POSTGRES_HOST"] == "db"


def test_le_dashboard_ecoute_sur_toutes_les_interfaces_du_conteneur(compose):
    """PIÈGE 2 : 127.0.0.1 dans un conteneur rend la redirection de port morte.

    La boucle locale du conteneur n'est pas celle de la machine. L'exposition
    réelle reste décidée par `ports`, pas par cette adresse.
    """
    commande = " ".join(compose["services"]["dashboard"]["command"])
    assert "--server.address=0.0.0.0" in commande
    assert "dashboard/app.py" in commande


def test_le_fichier_de_config_streamlit_garde_lecoute_locale():
    """L'inverse pour l'usage local : sans cette ligne, Streamlit annonce une
    « External URL » joignable par tout le réseau."""
    config = _lire(os.path.join(".streamlit", "config.toml"))
    assert 'address = "127.0.0.1"' in config
    # Le thème est FIGÉ, pas laissé au système : la palette des graphiques a été
    # validée contre cette surface exacte. Suivre le thème de la machine
    # changerait le fond sans revalider les contrastes.
    assert 'base = "light"' in config, "la palette a été validée sur fond clair"
    assert "#ffffff" in config, "la surface validée doit être celle du thème"


# =====================================================================
# dépendances et ordre de démarrage
# =====================================================================
def test_lapi_attend_une_base_saine(compose):
    assert (compose["services"]["api"]["depends_on"]["db"]["condition"]
            == "service_healthy")


def test_le_dashboard_attend_une_api_saine(compose):
    """POURQUOI: le tableau de bord ne parle qu'à l'API. Démarrer avant elle
    afficherait une erreur de connexion au premier écran."""
    assert (compose["services"]["dashboard"]["depends_on"]["api"]["condition"]
            == "service_healthy")


def test_le_dashboard_pointe_vers_le_service_api(compose):
    """Nom de service, pas adresse de machine : les deux conteneurs se parlent
    par le réseau de compose."""
    assert (compose["services"]["dashboard"]["environment"]["API_URL"]
            == "http://api:8000")


@pytest.mark.parametrize("service", ["db", "api", "dashboard"])
def test_chaque_service_de_la_pile_a_un_healthcheck(compose, service):
    assert "healthcheck" in compose["services"][service]


# =====================================================================
# les montages
# =====================================================================
def test_les_modeles_sont_montes_en_lecture_seule(compose):
    """Les outils chargent models/*.pkl à l'exécution ; aucun n'y écrit."""
    for service in ("api", "loader"):
        montages = compose["services"][service]["volumes"]
        assert any(m.startswith("./models:") and m.endswith(":ro")
                   for m in montages), service


def test_le_chargeur_voit_les_donnees_et_les_resultats(compose):
    montages = " ".join(compose["services"]["loader"]["volumes"])
    assert "./data:/app/data:ro" in montages
    assert "./results:/app/results:ro" in montages


# =====================================================================
# l'image
# =====================================================================
def test_le_dockerfile_installe_les_versions_epinglees():
    """POURQUOI: les pickles de models/ n'ont été relus que sous scikit-learn
    1.9.0. « la dernière version >= 1.7 » serait un jour une autre."""
    dockerfile = _lire("Dockerfile")
    assert "requirements.lock.txt" in dockerfile
    assert "requirements.txt" not in dockerfile.replace("requirements.lock.txt", "")

    lock = _lire("requirements.lock.txt")
    for ligne in lock.splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith("#"):
            assert "==" in ligne, f"version non épinglée : {ligne}"
    assert "scikit-learn==1.9.0" in lock


def test_limage_ne_tourne_pas_en_root():
    dockerfile = _lire("Dockerfile")
    assert "USER airq" in dockerfile
    assert dockerfile.index("USER airq") > dockerfile.index("COPY src/")


def test_les_gros_dossiers_et_le_secret_restent_hors_de_limage():
    """Une image se partage, et `docker history` relit les couches."""
    ignore = [l.strip() for l in _lire(".dockerignore").splitlines()]
    for attendu in (".env", "models/", "data/", "results/", "__pycache__/"):
        assert attendu in ignore, attendu
    dockerfile = _lire("Dockerfile")
    assert "COPY models" not in dockerfile
    assert "COPY .env" not in dockerfile


def test_lapi_est_la_commande_par_defaut_de_limage():
    dockerfile = _lire("Dockerfile")
    assert "src.api.main:app" in dockerfile
    assert "0.0.0.0" in dockerfile, "une API sur 127.0.0.1 serait injoignable"


# =====================================================================
# exposition réseau et secrets
# =====================================================================
@pytest.mark.parametrize("service", ["db", "api", "dashboard", "pgadmin"])
def test_les_ports_sont_publies_sur_la_boucle_locale(compose, service):
    """Sans préfixe, Docker publie sur 0.0.0.0.

    POURQUOI c'est grave : la base, l'API et le tableau de bord deviennent
    joignables par tout le réseau local, et le pare-feu de Windows n'y change
    rien — Docker insère ses propres règles. Un `docker compose up` sur le réseau
    d'une université ouvrait PostgreSQL à tout le monde.
    """
    for publication in compose["services"][service]["ports"]:
        assert publication.startswith("127.0.0.1:"), publication


def test_le_mot_de_passe_de_la_base_na_aucune_valeur_par_defaut(compose):
    """`:?` au lieu de `:-` : compose échoue avec un message au lieu de prendre
    une valeur commode que personne ne change."""
    brut = _lire("docker-compose.yml")
    assert "POSTGRES_PASSWORD:-" not in brut, "une valeur par défaut est revenue"
    assert "PGADMIN_PASSWORD:-" not in brut
    assert brut.count("${POSTGRES_PASSWORD:?") == 3, "les trois services concernés"


def test_aucun_mot_de_passe_en_dur_dans_le_depot():
    """RÉGRESSION : un mot de passe de développement figurait en dur dans quatre
    fichiers du dépôt.

    La documentation est vérifiée comme le code : on ne cite pas la chaîne, même
    pour expliquer qu'elle a été retirée. Quelqu'un qui cherche un mot de passe
    dans le dépôt ne doit rien trouver, pas un exemple.
    """
    chaine = "airq" + "_dev_" + "password"   # découpée pour ne pas la réécrire ici
    for nom in ("docker-compose.yml", "DOCKER.md", ".env.example",
                os.path.join("src", "tools", "db.py"),
                os.path.join("db", "load_data.py"),
                os.path.join("db", "README.md")):
        assert chaine not in _lire(nom), nom


@pytest.mark.parametrize("module", [os.path.join("src", "tools", "db.py"),
                                    os.path.join("db", "load_data.py")])
def test_les_modules_exigent_le_mot_de_passe(module):
    source = _lire(module)
    assert "_mot_de_passe()" in source
    assert 'os.environ.get("POSTGRES_PASSWORD", ' not in source


def test_env_example_documente_les_cles_sans_les_remplir():
    """POURQUOI ce fichier : il dit quoi définir sans jamais porter de secret."""
    exemple = _lire(".env.example")
    for cle in ("OPENAQ_API_KEY", "POSTGRES_PASSWORD", "PGADMIN_PASSWORD"):
        assert cle in exemple, cle
    assert "POSTGRES_PASSWORD=\n" in exemple, "la valeur doit rester vide"


# =====================================================================
# Ollama (étape 15)
# =====================================================================
def test_ollama_est_optionnel(compose):
    """Le projet doit tourner sans LLM.

    POURQUOI: le texte modèle est toujours produit ; le LLM ne fait que le
    reformuler. En faire une dépendance du démarrage imposerait 1,5 Go d'image
    plus le modèle pour une fonction accessoire.
    """
    assert compose["services"]["ollama"]["profiles"] == ["llm"]
    for service in ("api", "dashboard"):
        assert "ollama" not in (compose["services"][service].get("depends_on") or {})


def test_ollama_ne_publie_aucun_port(compose):
    """Seule l'API le joint, par le réseau interne. Rien d'extérieur n'en a besoin."""
    assert "ports" not in compose["services"]["ollama"]


def test_les_modeles_ollama_survivent_au_redemarrage(compose):
    """Sans volume, il faudrait retélécharger plus d'un gigaoctet à chaque fois."""
    montages = compose["services"]["ollama"]["volumes"]
    assert any(m.startswith("ollama_models:") for m in montages)
    assert "ollama_models" in compose["volumes"]


def test_lapi_sait_joindre_ollama_par_le_reseau_de_compose(compose):
    env = compose["services"]["api"]["environment"]
    assert "ollama:11434" in env["OLLAMA_URL"]
    assert env["OLLAMA_MODELE"]


def test_ladresse_dollama_est_surchargeable_par_lenvironnement():
    """POURQUOI: en local Ollama écoute sur la machine, en conteneur c'est un
    service. Figer l'adresse dans un fichier versionné obligerait à le modifier
    pour changer de déploiement."""
    source = _lire(os.path.join("src", "tools", "recommandation.py"))
    assert 'os.environ.get("OLLAMA_URL")' in source
    assert 'os.environ.get("OLLAMA_MODELE")' in source
