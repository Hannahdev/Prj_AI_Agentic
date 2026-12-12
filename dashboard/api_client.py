# -*- coding: utf-8 -*-
"""
Client HTTP du tableau de bord : le seul endroit qui connaît l'API.

POURQUOI un client séparé : le tableau de bord ne doit jamais ouvrir la base ni
importer src/tools. Toute donnée affichée passe par une route HTTP, comme le
demande l'étape 12. Si une route change, un seul fichier est touché.

POURQUOI les erreurs sont renvoyées et non levées : une page de tableau de bord
qui plante n'explique rien. Chaque appel renvoie (donnees, erreur) et l'affichage
décide quoi montrer — y compris le corps d'erreur normalisé de l'API, qui porte
déjà un message lisible et une aide.

NOTE DE LANGUE : les messages de ce module sont en anglais, comme toute
l'interface du tableau de bord. Les commentaires restent en français, comme le
reste du projet.
"""

from __future__ import annotations

import os

import requests

# En local, l'API écoute sur la machine. Dans docker compose, le tableau de bord
# et l'API sont deux conteneurs : l'adresse devient le nom du service, et elle
# est fournie par la variable API_URL.
API_PAR_DEFAUT = os.environ.get("API_URL", "http://127.0.0.1:8000")
# 60 s, et non 20 : MESURÉ. Depuis la machine, /forecast répond en 0,2 s ;
# depuis le conteneur du tableau de bord, par le réseau de compose, le même
# appel a pris 13 s puis 36 s avant de retomber à 1,5 s. Un délai de 20 s
# affichait donc un bloc « timeout » sur une API parfaitement saine.
DELAI = 60.0
DELAI_RUN = 180.0     # s ; POST /agents/run calcule vraiment quelque chose


class ClientAPI:
    """Appelle l'API du projet et rend des dictionnaires, jamais des exceptions."""

    def __init__(self, base_url: str = API_PAR_DEFAUT):
        self.base_url = base_url.rstrip("/")
        self._session = requests.Session()

    # ---------------------------------------------------------------
    def _appel(self, methode: str, chemin: str, *, params=None, json=None,
               delai: float = DELAI):
        """Exécute un appel et normalise le résultat.

        Sortie : (donnees, erreur) — l'un des deux est toujours None.
                 `erreur` est un dict {erreur, detail, aide, code_http}.
        """
        url = f"{self.base_url}{chemin}"
        try:
            r = self._session.request(methode, url, params=params, json=json,
                                      timeout=delai)
        except requests.exceptions.ConnectionError:
            return None, {"erreur": "unreachable",
                          "detail": f"No API at {self.base_url}.",
                          "aide": "Start it: python -m uvicorn src.api.main:app "
                                  "--port 8000",
                          "code_http": None}
        except requests.exceptions.Timeout:
            return None, {"erreur": "timeout",
                          "detail": f"The API did not answer within {delai:.0f} s.",
                          "aide": "A full agent cycle takes about 3.5 s; a long "
                                  "replay should use the simulation tab instead.",
                          "code_http": None}

        if r.status_code >= 400:
            corps = {}
            try:
                corps = r.json().get("detail") or {}
            except ValueError:
                pass
            if isinstance(corps, str):
                corps = {"detail": corps}
            if not isinstance(corps, dict):
                corps = {"detail": str(corps)}
            return None, {"erreur": corps.get("erreur", f"http_{r.status_code}"),
                          "detail": corps.get("detail", r.text[:400]),
                          "aide": corps.get("aide"),
                          "code_http": r.status_code}
        try:
            return r.json(), None
        except ValueError:
            return None, {"erreur": "invalid_json",
                          "detail": "The API answered something that is not JSON.",
                          "aide": None, "code_http": r.status_code}

    # --- lectures ---------------------------------------------------
    def sante(self):
        return self._appel("GET", "/health")

    def capteurs(self, **params):
        return self._appel("GET", "/capteurs", params=params)

    def capteur(self, code: str):
        return self._appel("GET", f"/capteurs/{code}")

    def mesures(self, **params):
        return self._appel("GET", "/measurements", params=params)

    def fusion(self, **params):
        return self._appel("GET", "/fusion", params=params)

    def previsions(self, **params):
        return self._appel("GET", "/forecast", params=params)

    def qualite_previsions(self, **params):
        return self._appel("GET", "/forecast/quality", params=params)

    def anomalies(self, **params):
        return self._appel("GET", "/anomalies", params=params)

    def alertes(self, **params):
        return self._appel("GET", "/alerts", params=params)

    def runs(self, limite: int = 10):
        return self._appel("GET", "/agents/runs", params={"limite": limite})

    def journal(self, run_id: str):
        return self._appel("GET", f"/agents/log/{run_id}")

    # --- écritures --------------------------------------------------
    def lancer_agents(self, corps: dict):
        return self._appel("POST", "/agents/run", json=corps, delai=DELAI_RUN)

    # --- flux simulé ------------------------------------------------
    def flux_demarrer(self, corps: dict):
        return self._appel("POST", "/flux/start", json=corps)

    def flux_arreter(self):
        return self._appel("POST", "/flux/stop")

    def flux_etat(self, depuis: int = 0):
        return self._appel("GET", "/flux/state", params={"depuis": depuis})
