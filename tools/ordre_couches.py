# -*- coding: utf-8 -*-
"""Ordre des couches CanaPlan dans la légende QGIS.

Dans chaque groupe réseau (EU, EP, AEP), de haut en bas :
regard, tabouret, branchement, conduite.
Les ouvrages ponctuels sont ainsi dessinés au-dessus des conduites.

Seules les couches CanaPlan du groupe sont déplacées, et seulement entre les
positions qu'elles occupent déjà : une couche étrangère rangée dans le même
groupe garde sa place.
"""
from qgis.core import QgsProject, QgsLayerTreeLayer, QgsLayerTreeGroup

from . import errlog
from .layer_keys import get_layer_id

# Du plus haut au plus bas dans la légende
ORDRE_ROLES = ('regard', 'tabouret', 'branchement', 'conduite')


def ranger_groupe(reseau, project=None):
    """Range les couches CanaPlan du groupe `reseau`. Idempotent ; retourne True si quelque chose a bougé."""
    project = project or QgsProject.instance()
    try:
        groupe = None
        for enfant in project.layerTreeRoot().children():
            if isinstance(enfant, QgsLayerTreeGroup) and enfant.name() == reseau:
                groupe = enfant
                break
        if groupe is None:
            return False

        rang = {}
        for i, role in enumerate(ORDRE_ROLES):
            lid = get_layer_id(role, reseau)
            if lid:
                rang[lid] = i

        enfants = list(groupe.children())
        places = [i for i, n in enumerate(enfants)
                  if isinstance(n, QgsLayerTreeLayer) and n.layerId() in rang]
        if len(places) < 2:
            return False
        voulu = sorted((enfants[i] for i in places), key=lambda n: rang[n.layerId()])
        if [enfants[i] for i in places] == voulu:
            return False

        # Copies dans le nouvel ordre (une copie garde visibilité, dépliage et
        # propriétés), retrait des originaux, puis réinsertion aux emplacements
        # d'origine, du plus haut au plus bas : les nœuds étrangers ne bougent pas.
        copies = [n.clone() for n in voulu]
        for i in reversed(places):
            groupe.removeChildNode(enfants[i])
        for pos, copie in zip(places, copies):
            groupe.insertChildNode(pos, copie)
        return True
    except Exception as err:
        errlog.ignored(err, "ordre_couches.ranger_groupe")
        return False


def ranger_tous(reseaux=('EU', 'EP', 'AEP'), project=None):
    """Range les groupes de tous les réseaux présents."""
    return [r for r in reseaux if ranger_groupe(r, project)]
