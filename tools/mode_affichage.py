# tools/mode_affichage.py
"""Mode d'affichage du projet : « projet » (ronds, rendu historique) ou « cao »
(symboles CanaTopo sur les regards, tabourets, équipements et appareils).

Le mode appartient au PROJET, pas au poste : il est écrit dans le fichier de
projet QGIS (writeEntry) et recopié dans le .bet (clé « mode_affichage »).
Un projet qui n'en a pas (tous les .bet d'avant) est en mode « projet ».
Seuls les points changent de dessin ; conduites et branchements restent tels
quels. Les couches « Terrain · » de CanaTopo suivent aussi (style_terrain) :
dessins à l'échelle en CAO, points de couleur en mode Projet. L'export PDF et DXF suit le rendu de la couche : il n'a pas de réglage
propre.
"""
from qgis.core import QgsProject

SCOPE = "CanaPlan"
CLE = "mode_affichage"
MODE_PROJET = "projet"
MODE_CAO = "cao"
MODES = (MODE_PROJET, MODE_CAO)
ROLES_POINT = ("regard", "tabouret")
RESEAUX = ("EU", "EP", "AEP")


def _valide(mode):
    return mode if mode in MODES else MODE_PROJET


def mode_courant(project=None):
    """Mode du projet ouvert (« projet » par défaut)."""
    project = project or QgsProject.instance()
    val, ok = project.readEntry(SCOPE, CLE)
    return _valide(val) if ok else MODE_PROJET


def est_cao(project=None):
    return mode_courant(project) == MODE_CAO


def definir_mode(mode, project=None):
    """Écrit le mode dans le projet ; ne redessine rien (voir reappliquer)."""
    project = project or QgsProject.instance()
    project.writeEntry(SCOPE, CLE, _valide(mode))


def reappliquer_styles(plugin, project=None):
    """Repose la symbologie des regards et tabourets de tous les réseaux, et
    celle des couches « Terrain · », selon le mode courant, puis rafraîchit la
    carte. Retourne le nombre de couches redessinées."""
    from .layer_keys import get_layer_id
    project = project or QgsProject.instance()
    n = 0
    for reseau in RESEAUX:
        for role in ROLES_POINT:
            lid = get_layer_id(role, reseau)
            layer = project.mapLayer(lid) if lid else None
            if layer is None:
                continue
            plugin._apply_style(layer, role, reseau)
            n += 1
    from . import errlog, style_terrain
    for layer in project.mapLayers().values():
        try:
            n += style_terrain.appliquer(layer, est_cao(project))
        except Exception as _err:
            errlog.ignored(_err, "mode_affichage.reappliquer_styles:terrain")
    try:
        from qgis.utils import iface
        if iface is not None:
            iface.mapCanvas().refresh()
    except Exception as _err:   # pas d'interface (tests hors QGIS)
        from . import errlog
        errlog.ignored(_err, "mode_affichage.reappliquer_styles:refresh")
    return n
