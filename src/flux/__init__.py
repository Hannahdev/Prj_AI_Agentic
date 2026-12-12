"""Flux simulé (étape 11) : rejeu de l'historique à travers les agents."""

from .simulateur import (PAS_MAX_DEFAUT, PUBLIER_PAR_DEFAUT, resumer, simuler,
                         texte_resume)

__all__ = ["simuler", "resumer", "texte_resume",
           "PAS_MAX_DEFAUT", "PUBLIER_PAR_DEFAUT"]
