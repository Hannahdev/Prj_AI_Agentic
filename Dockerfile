# =====================================================================
# TITRE   : Image unique pour l'API, le tableau de bord et le chargeur
# BUT     : exécuter le projet sans installer Python ni les dépendances sur la
#           machine, et obtenir le même comportement que l'environnement validé.
# MÉTHODE : python:3.13-slim, les versions ÉPINGLÉES de requirements.lock.txt,
#           et le code copié. Les trois services de docker-compose.yml partagent
#           cette image et ne diffèrent que par leur commande.
# POURQUOI une seule image : l'API et le tableau de bord importent le même code
#           (src/tools, src/agents) et les mêmes bibliothèques. Deux images
#           doubleraient le temps de construction et la taille, pour rien.
# POURQUOI python:3.13-slim et non une image Anaconda : l'environnement validé
#           tourne sous Python 3.13.9, et toutes les dépendances ont des roues
#           précompilées pour cette version. L'image reste sous 1 Go.
# =====================================================================
FROM python:3.13-slim

# Fuseau UTC partout : tout le projet horodate en UTC, y compris la base.
ENV TZ=UTC \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# libpq5 est la bibliothèque cliente dont psycopg2-binary a besoin à l'exécution.
# curl sert aux healthchecks de docker-compose.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq5 curl \
 && rm -rf /var/lib/apt/lists/*

# Les dépendances d'abord, le code ensuite : une modification du code ne
# réinstalle pas les paquets.
COPY requirements.lock.txt ./
RUN pip install --no-cache-dir -r requirements.lock.txt

COPY src/ ./src/
COPY dashboard/ ./dashboard/
COPY db/ ./db/
COPY config/ ./config/
COPY etl_07_poids_fusion.py pytest.ini ./
# Le thème clair du tableau de bord : la palette des graphiques a été validée sur
# fond blanc. L'adresse d'écoute qu'il contient est écrasée par les options de la
# ligne de commande dans docker-compose.yml, qui ont la priorité sur ce fichier.
COPY .streamlit/ ./.streamlit/

# models/, data/ et results/ ne sont PAS copiés : ils sont montés par
# docker-compose.yml. Les modèles pèsent 150 Mo, les données sont régénérables,
# et la licence OpenAQ s'applique à leur redistribution.

# Utilisateur sans privilège : rien ici n'a besoin de root.
RUN useradd --create-home --uid 10001 airq \
 && chown -R airq:airq /app
USER airq

EXPOSE 8000 8501

# Commande par défaut : l'API. docker-compose.yml la remplace pour le tableau
# de bord et pour le chargeur.
CMD ["python", "-m", "uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
