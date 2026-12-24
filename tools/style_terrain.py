# tools/style_terrain.py
"""Couches « Terrain · » de CanaTopo (grille avaloir, chambre télécom, bac,
tampon, points topo...) selon le mode d'affichage du projet.

  - mode CAO    : le style embarqué par CanaTopo (dessins à l'échelle) ;
  - mode Projet : chaque dessin réduit au point de la couleur de sa catégorie ;
    tampon et chambre télécom en rond plein de la taille d'un regard ; grille
    et avaloir avec le dessin CanaPlan de l'équipement EP, à l'angle levé ;
    contours levés des ouvrages ponctuels masqués.

Le style CanaTopo est mis de côté dans une propriété de la couche : on le
repose en repassant en CAO, et c'est lui qui repart dans le .bet, quel que soit
le mode au moment d'enregistrer. La géométrie n'est jamais touchée.
"""
import base64
import re

from qgis.core import (
    Qgis, QgsCategorizedSymbolRenderer, QgsFeatureRenderer, QgsMarkerSymbol,
    QgsPalLayerSettings, QgsReadWriteContext, QgsSimpleMarkerSymbolLayer, QgsSvgMarkerSymbolLayer,
    QgsSymbolLayer, QgsVectorLayer, QgsVectorLayerSimpleLabeling, QgsWkbTypes,
)
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtXml import QDomDocument

from . import errlog, style_ep
from . import reseaux as R

PREFIXE = 'Terrain · '
PROPRIETE = 'canaplan/rendu_canatopo'
_TAILLE_POINT_MM = '3.2'        # taille des points des styles CanaTopo
_VIOLET_POINT = '#9b59b6'       # points GPS et points topo, avant la croix
_NOIR_CROIX = '#141414'
_EN_ROND = ('tampon', 'telecom')
# symbole CanaTopo levé -> équipement EP de CanaPlan ; autre ou absent : grille
EQUIPEMENT_EP = {
    'ep_03': 'caniveau_grille', 'ep_04': 'caniveau_grille',
    'ep_05': 'grille_circulaire', 'ep_06': 'avaloir', 'ep_09': 'avaloir',
    'ep_07': 'avaloir_selectif', 'ep_08': 'avaloir_selectif',
    'ep_10': 'avaloir_selectif',
}
_DIAMETRE_REGARD_M = 1.0        # rond des regards en mode Projet (main._apply_style)
_OUVRAGES = ('regard', 'tabouret', 'tampon', 'avaloir', 'telecom', 'bac')


def _est_points_terrain(layer):
    return (isinstance(layer, QgsVectorLayer)
            and layer.name().startswith(PREFIXE)
            and layer.geometryType() == QgsWkbTypes.GeometryType.PointGeometry)


def _est_contours_terrain(layer):
    return (isinstance(layer, QgsVectorLayer)
            and layer.name() == PREFIXE + 'Contours'
            and layer.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry)


def _xml(renderer):
    doc = QDomDocument()
    doc.appendChild(renderer.save(doc, QgsReadWriteContext()))
    return doc.toString()


def _depuis_xml(texte):
    doc = QDomDocument()
    doc.setContent(texte)
    return QgsFeatureRenderer.load(doc.documentElement(), QgsReadWriteContext())


def _svg(symbole):
    """Première couche SVG du symbole, ou None."""
    for i in range(symbole.symbolLayerCount()):
        if isinstance(symbole.symbolLayer(i), QgsSvgMarkerSymbolLayer):
            return symbole.symbolLayer(i)
    return None


def _couleur_dessin(couche):
    """Couleur inscrite dans le SVG embarqué (catégorie sans point modèle)."""
    chemin = couche.path()
    if chemin.startswith('base64:'):
        try:
            texte = base64.b64decode(chemin[7:]).decode('utf-8', 'replace')
            trouve = re.search(r'stroke="(#[0-9a-fA-F]{3,8})"', texte)
            if trouve:
                return trouve.group(1)
        except ValueError as _err:
            errlog.ignored(_err, "style_terrain._couleur_dessin")
    return couche.fillColor().name()


def _rond_regard(couleur):
    """Rond plein identique à celui d'un regard en mode Projet."""
    rond = QgsSimpleMarkerSymbolLayer(Qgis.MarkerShape.Circle, _DIAMETRE_REGARD_M)
    rond.setColor(couleur)
    rond.setStrokeColor(couleur)
    rond.setSizeUnit(Qgis.RenderUnit.MapUnits)
    return QgsMarkerSymbol([rond])


def _equipement(symbole, couleur, dessin):
    """Dessin CanaPlan de la grille ou de l'avaloir, tourné comme le levé."""
    nom, taille = R.EP_EQUIPEMENT_TYPES[EQUIPEMENT_EP.get(symbole, 'grille_avaloir')]
    marque = QgsSvgMarkerSymbolLayer(style_ep.chemin_svg(nom), taille)
    marque.setSizeUnit(Qgis.RenderUnit.MapUnits)
    marque.setFillColor(couleur)
    marque.setStrokeColor(couleur)
    marque.setStrokeWidth(0.05)
    marque.setStrokeWidthUnit(Qgis.RenderUnit.MapUnits)
    if dessin is not None:
        angle = QgsSymbolLayer.Property.PropertyAngle
        marque.setDataDefinedProperty(angle, dessin.dataDefinedProperties().property(angle))
    return QgsMarkerSymbol([marque])


def _simplifie(renderer):
    """Copie du rendu CanaTopo où chaque catégorie dessinée (« symbole:kind »)
    reprend le point de la catégorie « kind » (rond de regard pour les kinds de
    _EN_ROND) ; None s'il n'y a rien à faire."""
    if not isinstance(renderer, QgsCategorizedSymbolRenderer):
        return None
    categories = renderer.categories()      # à garder : porte les symboles
    points = {str(c.value()): c.symbol() for c in categories
              if _svg(c.symbol()) is None}
    copie, change = renderer.clone(), False
    for i, categorie in enumerate(categories):
        dessin = _svg(categorie.symbol())
        morceaux = str(categorie.value()).split(':')
        kind = morceaux[1] if len(morceaux) > 1 else morceaux[0]
        if dessin is None and kind not in _EN_ROND and kind != 'avaloir':
            continue
        modele = points.get(kind)
        if kind in _EN_ROND or kind == 'avaloir':
            couleur = (modele.color() if modele is not None else
                       categorie.symbol().color() if dessin is None else
                       QColor(_couleur_dessin(dessin)))
            point = (_equipement(morceaux[0], couleur, dessin) if kind == 'avaloir'
                     else _rond_regard(couleur))
        elif modele is not None:
            point = modele.clone()
        else:
            point = QgsMarkerSymbol.createSimple({
                'name': 'circle', 'color': _couleur_dessin(dessin),
                'size': _TAILLE_POINT_MM, 'size_unit': 'MM'})
        copie.updateCategorySymbol(i, point)
        change = True
    return copie if change else None


def _sans_contours(renderer):
    """Copie du rendu des contours levés où ceux des ouvrages ponctuels
    (« regard_EU », « tampon »...) sont décochés ; None s'il n'y en a pas.
    Les entités restent dans la couche."""
    if not isinstance(renderer, QgsCategorizedSymbolRenderer):
        return None
    copie, change = renderer.clone(), False
    for i, categorie in enumerate(renderer.categories()):
        if str(categorie.value()).split('_')[0] in _OUVRAGES:
            copie.updateCategoryRenderState(i, False)
            change = True
    return copie if change else None


def _ecriture_fine(layer):
    """Altitude des points levés : l'écriture grasse d'origine devient fine,
    plus petite et écartée du symbole. Une écriture changée à la main n'est
    pas touchée."""
    etiquettes = layer.labeling()
    if not isinstance(etiquettes, QgsVectorLayerSimpleLabeling):
        return False
    reglages = QgsPalLayerSettings(etiquettes.settings())
    ecrit = reglages.format()
    police = ecrit.font()
    if (police.family() != 'Segoe UI' or abs(ecrit.size() - 0.4) > 0.001
            or ecrit.namedStyle() != 'Bold'
            or ecrit.sizeUnit() != Qgis.RenderUnit.MapUnits):
        return False
    police.setStyleName('')                 # sinon « Bold » l'emporte
    police.setWeight(QFont.Weight.Normal)
    ecrit.setFont(police)
    ecrit.setNamedStyle('Regular')
    ecrit.setSize(0.28)
    ecrit.setColor(QColor(50, 50, 50))
    halo = ecrit.buffer()
    halo.setSize(0.2)
    ecrit.setBuffer(halo)
    reglages.setFormat(ecrit)
    reglages.xOffset, reglages.yOffset = 0.58, -0.22
    reglages.offsetUnits = Qgis.RenderUnit.MapUnits
    layer.setLabeling(QgsVectorLayerSimpleLabeling(reglages))
    return True


def points_en_croix(layer):
    """Levés CanaTopo d'avant le 23/12/2026 : le rond violet des points GPS et
    points topo (catégorie « pt ») devient la petite croix fine des nouveaux,
    et leur altitude s'écrit plus fin. Un symbole changé à la main n'est pas touché. Rend True si c'est fait."""
    if not _est_points_terrain(layer):
        return False
    fin = _ecriture_fine(layer)
    ancien = layer.renderer()
    if not isinstance(ancien, QgsCategorizedSymbolRenderer):
        return fin
    rang = ancien.categoryIndexForValue('pt')
    if rang < 0:
        return fin
    categories = ancien.categories()        # à garder : porte les symboles
    symbole = categories[rang].symbol().clone()
    marque = symbole.symbolLayer(0)
    if (symbole.symbolLayerCount() != 1
            or not isinstance(marque, QgsSimpleMarkerSymbolLayer)
            or marque.color().name() != _VIOLET_POINT
            or marque.shape() not in (Qgis.MarkerShape.Circle,
                                      Qgis.MarkerShape.Cross)
            or not 2.99 <= marque.size() <= 3.21):
        return fin
    marque.setShape(Qgis.MarkerShape.Cross)
    marque.setColor(QColor(_NOIR_CROIX))
    marque.setStrokeColor(QColor(_NOIR_CROIX))
    marque.setStrokeWidth(0.25)
    marque.setSize(3.0)
    rendu = ancien.clone()
    rendu.updateCategorySymbol(rang, symbole.clone())
    layer.setRenderer(rendu)
    return True


def appliquer(layer, cao):
    """Met une couche « Terrain · » (points ou contours levés) dans le rendu du
    mode. Sans effet sur les autres couches. Rend True si le rendu a changé."""
    if _est_points_terrain(layer):
        projet = _simplifie
    elif _est_contours_terrain(layer):
        projet = _sans_contours
    else:
        return False
    garde = layer.customProperty(PROPRIETE)
    if cao:
        if not garde:
            return False
        rendu = _depuis_xml(garde)
        if rendu is None:
            return False
        layer.setRenderer(rendu)
        layer.removeCustomProperty(PROPRIETE)
    else:
        if garde:
            return False                    # déjà simplifiée
        rendu = projet(layer.renderer())
        if rendu is None:
            return False
        layer.setCustomProperty(PROPRIETE, _xml(layer.renderer()))
        layer.setRenderer(rendu)
    layer.triggerRepaint()
    return True


def couche_a_enregistrer(layer):
    """La couche dont il faut capturer le style pour le .bet : elle-même, ou,
    si elle est simplifiée, une copie au style CanaTopo d'origine."""
    if not isinstance(layer, QgsVectorLayer):
        return layer
    garde = layer.customProperty(PROPRIETE)
    rendu = _depuis_xml(garde) if garde else None
    if rendu is None:
        return layer
    copie = layer.clone()
    copie.removeCustomProperty(PROPRIETE)
    copie.setRenderer(rendu)
    return copie
