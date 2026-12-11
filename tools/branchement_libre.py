# tools/branchement_libre.py
"""Branchement « non raccordé » : tracé sans piquage sur une conduite.

Cas d'usage : le réseau existant est mal connu, mais on veut quand même
représenter un branchement ou une antenne.

Marque retenue : la valeur `LIBRE` du champ `sens`, déjà présent sur toutes les
couches de branchement (anciennes comprises). Pourquoi pas `id_conduite` NULL ?
Un branchement normal dont la conduite a disparu a lui aussi `id_conduite`
NULL, et `rattacher_branchements` doit continuer à le réattacher. Pourquoi pas
un champ neuf ? Il faudrait l'ajouter aux couches existantes, et `sens` ne sert
à aucun calcul : sa valeur ne peut donc rien casser ailleurs.

Limite documentée : rien ne raccorde un branchement libre automatiquement,
même si une conduite est tracée ou déplacée sous son départ. Pour le raccorder,
déplacer son piquage sur la conduite avec l'outil Déplacer (la marque est alors
retirée), ou remettre `sens` à « piquage -> ouvrage » et renseigner
`id_conduite` / `pk_debut`.
"""

from qgis.core import (
    Qgis, QgsProperty, QgsSimpleLineSymbolLayer, QgsMarkerLineSymbolLayer,
    QgsMarkerSymbol, QgsSingleSymbolRenderer, QgsSymbolLayer,
)

SENS_NORMAL = "piquage -> ouvrage"
LIBRE = "libre -> ouvrage"

_ID_MARQUE = "canaplan_libre"


def est_libre(feat):
    """Vrai si le branchement est marqué non raccordé (sans erreur si le champ
    `sens` manque ou vaut NULL)."""
    try:
        return str(feat['sens']) == LIBRE
    except (KeyError, IndexError, AttributeError):
        return False


def ids_libres(branchement_layer):
    """Ensemble des fid des branchements non raccordés d'une couche."""
    if branchement_layer is None or branchement_layer.fields().indexOf('sens') < 0:
        return set()
    return {f.id() for f in branchement_layer.getFeatures() if est_libre(f)}


def appliquer_marque(layer, color):
    """Ajoute au style du branchement un petit cercle creux au point de départ,
    visible seulement pour les branchements libres.

    Idempotent. Un second symbole du même rendu plutôt que des règles : le
    rendu normal (épaisseur au diamètre) reste strictement intact, et un
    ancien projet reçoit la marque à la pose du premier branchement libre.
    """
    renderer = layer.renderer()
    if not isinstance(renderer, QgsSingleSymbolRenderer):
        return False
    symbol = renderer.symbol()
    if symbol is None or not isinstance(symbol.symbolLayer(0), QgsSimpleLineSymbolLayer):
        return False
    for i in range(symbol.symbolLayerCount()):
        if symbol.symbolLayer(i).id() == _ID_MARQUE:
            return False

    marqueur = QgsMarkerSymbol.createSimple({
        'name': 'circle', 'color': '255,255,255,255',
        'outline_color': color.name(), 'outline_width': '0.35',
        'size': '1.0', 'size_unit': 'MapUnit',
    })
    ml = QgsMarkerLineSymbolLayer()
    ml.setId(_ID_MARQUE)
    ml.setSubSymbol(marqueur)
    ml.setPlacements(Qgis.MarkerLinePlacements(Qgis.MarkerLinePlacement.FirstVertex))
    ml.setDataDefinedProperty(
        QgsSymbolLayer.Property.PropertyLayerEnabled,
        QgsProperty.fromExpression("\"sens\" = '%s'" % LIBRE))
    symbol.appendSymbolLayer(ml)
    layer.triggerRepaint()
    return True
