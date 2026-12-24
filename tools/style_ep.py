# tools/style_ep.py
"""Symbologie des regards EP, pilotée par le champ `type`.

Regard sans type (ou type inconnu) : le cercle de 1 m d'avant, strictement
inchangé. Équipements (grille, avaloir, caniveau…) : symboles CanaTopo,
embarqués dans icon/ep_equipements/ (SVG paramétrables, teints à la couleur
du réseau). Tailles en unités carte, comme les regards : l'emprise au sol ne
dépend pas du zoom.

Le rendu passe par règles ; la règle du regard est une règle « par défaut »
(tout ce qui n'est pas un équipement connu), pour qu'un code inconnu ou un
champ vide n'efface jamais un ouvrage du plan.
"""
import os

from qgis.core import (
    Qgis, QgsProperty, QgsRuleBasedRenderer, QgsSymbol,
    QgsSimpleMarkerSymbolLayer, QgsSvgMarkerSymbolLayer, QgsSymbolLayer,
    QgsWkbTypes,
)

from . import reseaux as R

_DOSSIER_SVG = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            'icon', 'ep_equipements')
SOURCE_SYMBOLES = "Symboles CanaTopo (même auteur que CanaPlan)"


def chemin_svg(nom):
    return os.path.join(_DOSSIER_SVG, nom)


def symbole_regard(couleur):
    """Le symbole historique du regard : cercle plein de 1 m de diamètre."""
    symbol = QgsSymbol.defaultSymbol(QgsWkbTypes.GeometryType.PointGeometry)
    ml = QgsSimpleMarkerSymbolLayer(Qgis.MarkerShape.Circle, 1.0)
    ml.setColor(couleur)
    ml.setStrokeColor(couleur)
    ml.setSizeUnit(Qgis.RenderUnit.MapUnits)
    symbol.changeSymbolLayer(0, ml)
    return symbol


def _symbole_svg(nom, taille, couleur, angle=None):
    sl = QgsSvgMarkerSymbolLayer(chemin_svg(nom), taille)
    sl.setSizeUnit(Qgis.RenderUnit.MapUnits)
    sl.setFillColor(couleur)
    sl.setStrokeColor(couleur)
    sl.setStrokeWidth(0.05)
    sl.setStrokeWidthUnit(Qgis.RenderUnit.MapUnits)
    if angle:
        sl.setDataDefinedProperty(QgsSymbolLayer.Property.PropertyAngle,
                                  QgsProperty.fromExpression(angle))
    sym = QgsSymbol.defaultSymbol(QgsWkbTypes.GeometryType.PointGeometry)
    sym.changeSymbolLayer(0, sl)
    return sym


def appliquer_style_regard_ep(layer, couleur):
    """Rendu par règles des regards EP : équipements en SVG, reste en cercle."""
    racine = QgsRuleBasedRenderer.Rule(None)
    # Équipement levé sur CanaTopo : tourné comme sur le terrain.
    angle = ('coalesce("ct_a", 0)' if layer.fields().indexOf('ct_a') >= 0
             else None)
    for code, (nom, taille) in R.EP_EQUIPEMENT_TYPES.items():
        racine.appendChild(QgsRuleBasedRenderer.Rule(
            _symbole_svg(nom, taille, couleur, angle), 0, 0,
            f"\"type\" = '{code}'", R.libelle_type_ep(code)))
    codes = ", ".join(f"'{c}'" for c in R.EP_EQUIPEMENT_TYPES)
    racine.appendChild(QgsRuleBasedRenderer.Rule(
        symbole_regard(couleur), 0, 0,
        f"\"type\" IS NULL OR \"type\" NOT IN ({codes})",
        R.libelle_type_ep(R.EP_TYPE_REGARD)))
    layer.setRenderer(QgsRuleBasedRenderer(racine))
    layer.triggerRepaint()
