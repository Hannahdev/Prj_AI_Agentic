# -*- coding: utf-8 -*-
"""
API HTTP du projet (FastAPI).

Aucune route n'écrit de SQL ni ne charge un modèle : tout passe par src/tools/ et
src/agents/. Le contrat de db/CONTRAT_DONNEES.md s'applique donc aussi par HTTP.

    uvicorn src.api.main:app --reload
    http://127.0.0.1:8000/docs
"""

from .main import app

__all__ = ["app"]
