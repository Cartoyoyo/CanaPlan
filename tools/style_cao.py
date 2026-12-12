# tools/style_cao.py
"""Rendu « mode CAO » des couches de points (regards et tabourets).

Deux modes d'affichage par projet :
  - MODE_PROJET : le rendu historique (cercle plein, carré, StaR-Eau...),
    posé par main._apply_style / style_ep / style_aep ;
  - MODE_CAO    : les mêmes ouvrages dessinés avec les symboles CanaTopo
    (même auteur que CanaPlan), embarqués dans icon/canatopo/ : SVG
    paramétrables, teints à la couleur du réseau, creux (la conduite se voit
    dessous).

Seuls les POINTS changent. Les conduites et les branchements ne sont jamais
touchés par ce module.

  EU  regard et tabouret : eu_01 (cercle sous cadre carré).
  EP  regard de visite et tabouret : eu_01 ; équipements : ep_xx.
  AEP nœuds : aep_xx, avec la même logique que style_aep (tailles terrain,
      orientation le long de la conduite, ancrage) ; robinet de branchement,
      nœuds muets, raccordement existant, BAC et extrémité libre : copie du
      rendu de style_aep.

Tailles en unités carte (mètres terrain), comme en mode projet : l'emprise au
sol ne dépend pas du zoom.

Regard : cadre de 1 m. Le cadre d'eu_01 occupe 30/40 du viewBox, donc le
symbole mesure 40/30 m. Tabouret : même symbole, cadre de 0,4 m, avec une taille
minimale d'affichage (QgsMapUnitScale) pour rester visible à l'échelle d'un
plan : cadre de 3 mm jusqu'au 1/200 (60 % du regard à 1/200). Au-delà du
1/200, ce minimum dépasserait le regard : le tabouret reprend alors la taille
terrain de 0,6 m (60 % du regard à toute échelle) ; les deux règles se
raccordent au 1/200.
"""
import os

from qgis.core import (
    Qgis, QgsRuleBasedRenderer, QgsSingleSymbolRenderer, QgsSymbol,
    QgsSvgMarkerSymbolLayer, QgsWkbTypes, QgsProperty, QgsSymbolLayer,
    QgsMapUnitScale,
)
from qgis.PyQt.QtCore import QPointF
from qgis.PyQt.QtGui import QColor

from . import reseaux as R
from . import style_aep as SA

MODE_PROJET = 'projet'
MODE_CAO = 'cao'

_DOSSIER_SVG = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            'icon', 'canatopo')
SOURCE_SYMBOLES = "Symboles CanaTopo (même auteur que CanaPlan)"

# Trait des symboles : épaisseur de plume fixe, en mm (lisible à toute échelle).
_TRAIT_MM = 0.3
_BOITE = 40.0                 # côté du viewBox des SVG CanaTopo

# --- EU / EP : regard et tabouret (eu_01) -----------------------------------
_CADRE_EU01 = 30.0            # côté du cadre carré d'eu_01 dans le viewBox
_REGARD_M = 1.0               # m terrain : emprise du cadre d'un regard
_TABOURET_M = 0.4             # m terrain : emprise du cadre d'un tabouret
_TABOURET_MIN_MM = 3.0        # mm : cadre minimal du tabouret à l'écran/PDF
_TABOURET_ZOOM_ARRIERE = 200     # dénominateur : au-delà, tabouret réduit
_TABOURET_ZOOM_ARRIERE_M = 0.6   # m terrain : cadre du tabouret zoom arrière

# --- EP : équipements -------------------------------------------------------
# type CanaPlan -> symbole CanaTopo. La taille (m terrain, côté du viewBox)
# est celle du mode projet : R.EP_EQUIPEMENT_TYPES.
_EP_SYMBOLES = {
    'grille_avaloir':    'ep_01',
    'grille_circulaire': 'ep_05',
    'avaloir':           'ep_06',
    'avaloir_selectif':  'ep_07',
    'caniveau_grille':   'ep_03',
}

# --- AEP : nœuds ------------------------------------------------------------
# Les symboles CanaTopo sont les dessins StaR-Eau recadrés dans un viewBox
# 40 x 40 et mis à l'échelle (rapport « echelle »). Pour garder l'emprise au
# sol du mode projet, la taille du viewBox en mètres vaut :
#     taille_projet(m) * 40 / (largeur_StaR-Eau * echelle)
# Les quatre premières lignes de _DESSIN_AEP donnent largeur * echelle.
_LARGEUR_36 = 36.0                    # 99.213 * 0.36286 (vanne, bouche...)
_LARGEUR_VENTOUSE = 70.687 * 0.4265   # ventouse
_LARGEUR_PURGE = 99.213 * 0.4557      # vidange (rond recadré, 136 u. de côté)
_LARGEUR_POTEAU = 120.0 * 0.30        # poteau incendie

# code AEP: (symbole, taille du viewBox en m, orienté sur la conduite, ancrage)
# Ancrage : point du viewBox (x, y) posé sur le nœud (table SYM_ANCRE de
# CanaTopo, app/model.js) ; None = centre (20, 20).
_AEP_NOEUDS = {
    'vanne':              ('aep_01', 0.9 * _BOITE / _LARGEUR_36,        True,  None),
    'ventouse':           ('aep_02', 1.0 * _BOITE / _LARGEUR_VENTOUSE,  False, (19.9, 38.0)),
    'vidange':            ('aep_03', 1.5 * _BOITE / _LARGEUR_PURGE,     True,  (20.0, 7.4)),
    'poteau_incendie':    ('aep_04', 1.2 * _BOITE / _LARGEUR_POTEAU,    False, None),
    'bouche_incendie':    ('aep_05', 1.0 * _BOITE / _LARGEUR_36,        False, None),
    'reducteur_pression': ('aep_06', 1.0 * _BOITE / _LARGEUR_36,        True,  None),
    'compteur':           ('aep_07', 1.0 * _BOITE / _LARGEUR_36,        False, None),
}
# Terminal « regard compteur » : rond de 1.05 m dans le mode projet.
_AEP_TERMINAL_COMPTEUR = ('aep_08', 1.05 * _BOITE / _LARGEUR_36)


def chemin_svg(nom):
    return os.path.join(_DOSSIER_SVG, nom + '.svg')


def _couleur(couleur):
    return couleur if isinstance(couleur, QColor) else QColor(couleur)


def _couche_svg(nom, taille_m, couleur, angle_expr=None, ancre=None,
                echelle_min_mm=None):
    """Couche de symbole SVG CanaTopo, taille en m terrain (côté du viewBox).

    ancre : point (x, y) du viewBox à poser sur le nœud ; le décalage tourne
    avec le symbole (QGIS fait pivoter le décalage avec l'angle), l'ancre
    reste donc sur le nœud.
    echelle_min_mm : taille minimale d'affichage (côté du viewBox, en mm).
    """
    sl = QgsSvgMarkerSymbolLayer(chemin_svg(nom), taille_m)
    sl.setSizeUnit(Qgis.RenderUnit.MapUnits)
    sl.setFillColor(couleur)
    sl.setStrokeColor(couleur)
    sl.setStrokeWidth(_TRAIT_MM)
    sl.setStrokeWidthUnit(Qgis.RenderUnit.Millimeters)
    if ancre:
        dx = (_BOITE / 2 - ancre[0]) / _BOITE * taille_m
        dy = (_BOITE / 2 - ancre[1]) / _BOITE * taille_m
        sl.setOffset(QPointF(dx, dy))
        sl.setOffsetUnit(Qgis.RenderUnit.MapUnits)
    if echelle_min_mm:
        ech = QgsMapUnitScale()
        ech.minSizeMMEnabled = True
        ech.minSizeMM = echelle_min_mm
        sl.setSizeMapUnitScale(ech)
    if angle_expr:
        sl.setDataDefinedProperty(QgsSymbolLayer.Property.PropertyAngle,
                                  QgsProperty.fromExpression(angle_expr))
    return sl


def _symbole_svg(nom, taille_m, couleur, **kw):
    sym = QgsSymbol.defaultSymbol(QgsWkbTypes.GeometryType.PointGeometry)
    sym.changeSymbolLayer(0, _couche_svg(nom, taille_m, couleur, **kw))
    return sym


# --- EU / EP ----------------------------------------------------------------

def _taille_eu01(cadre_m):
    return cadre_m * _BOITE / _CADRE_EU01


def _symbole_regard(couleur):
    return _symbole_svg('eu_01', _taille_eu01(_REGARD_M), couleur)


def _regles_tabouret(couleur):
    """Deux règles qui se raccordent au 1/200 (voir l'en-tête du module)."""
    petit = _symbole_svg('eu_01', _taille_eu01(_TABOURET_M), couleur,
                         echelle_min_mm=_TABOURET_MIN_MM * _BOITE / _CADRE_EU01)
    loin = _symbole_svg('eu_01', _taille_eu01(_TABOURET_ZOOM_ARRIERE_M), couleur)
    Rule = QgsRuleBasedRenderer.Rule
    return [Rule(petit, 0, _TABOURET_ZOOM_ARRIERE, '', 'Tabouret'),
            Rule(loin, _TABOURET_ZOOM_ARRIERE, 0, '', 'Tabouret (échelle réduite)')]


def _style_eu(layer, role, couleur):
    if role == 'regard':
        layer.setRenderer(QgsSingleSymbolRenderer(_symbole_regard(couleur)))
    else:
        racine = QgsRuleBasedRenderer.Rule(None)
        for regle in _regles_tabouret(couleur):
            racine.appendChild(regle)
        layer.setRenderer(QgsRuleBasedRenderer(racine))


def _style_ep(layer, role, couleur):
    if role != 'regard':
        _style_eu(layer, role, couleur)
        return
    racine = QgsRuleBasedRenderer.Rule(None)
    codes = []
    for code, (_ancien, taille) in R.EP_EQUIPEMENT_TYPES.items():
        sym = _EP_SYMBOLES.get(code)
        if not sym:
            continue            # type inconnu de la table : tombe en regard
        codes.append(code)
        racine.appendChild(QgsRuleBasedRenderer.Rule(
            _symbole_svg(sym, taille, couleur), 0, 0,
            f"\"type\" = '{code}'", R.libelle_type_ep(code)))
    liste = ", ".join(f"'{c}'" for c in codes)
    racine.appendChild(QgsRuleBasedRenderer.Rule(
        _symbole_regard(couleur), 0, 0,
        f"\"type\" IS NULL OR \"type\" NOT IN ({liste})",
        R.libelle_type_ep(R.EP_TYPE_REGARD)))
    layer.setRenderer(QgsRuleBasedRenderer(racine))


# --- AEP --------------------------------------------------------------------

def _style_aep(layer, role, couleur):
    racine = QgsRuleBasedRenderer.Rule(None)
    M = Qgis.MarkerShape

    if role == 'regard':
        for code, (nom, taille, oriente, ancre) in _AEP_NOEUDS.items():
            angle = SA._expr_axe_conduite() if oriente else None
            SA._regle(racine,
                      SA._symbole(_couche_svg(nom, taille, couleur, angle,
                                              ancre)),
                      f"\"type\" = '{code}'", R.libelle_type(code))
        # Identiques au mode projet : robinet (rond plein décalé vers son
        # branchement), raccordement existant (croix), nœuds muets, BAC.
        robinet = SA._marker(M.Circle, SA._TAILLE_ROBINET, couleur)
        robinet.setOffsetUnit(Qgis.RenderUnit.MapUnits)
        robinet.setDataDefinedProperty(
            QgsSymbolLayer.Property.PropertyOffset,
            QgsProperty.fromExpression(SA._expr_decalage_robinet()))
        SA._regle(racine, SA._symbole(robinet),
                  "\"type\" = 'robinet_branchement'",
                  R.libelle_type('robinet_branchement'))
        SA._regle(racine,
                  SA._symbole(SA._marker(M.Cross2, 1.0, couleur, trait=0.12)),
                  "\"type\" = 'raccordement_existant'",
                  R.libelle_type('raccordement_existant'))
        muets = ", ".join(f"'{c}'" for c, (d, _p) in R.AEP_NOEUD_TYPES.items()
                          if not d)
        SA._regle(racine, SA._symbole(SA._marker(M.Circle, 0.15, couleur)),
                  f"\"type\" IS NULL OR \"type\" IN ({muets})",
                  R.libelle_type(R.AEP_NOEUD_TYPE_DEFAUT),
                  echelle_max=SA._ECHELLE_MUETS)
        bac = SA._marker(M.Circle, 0.9, couleur, fond=QColor(0, 0, 0, 0),
                         trait=0.06)
        bac.setOffsetUnit(Qgis.RenderUnit.MapUnits)
        bac.setDataDefinedProperty(
            QgsSymbolLayer.Property.PropertyOffset,
            QgsProperty.fromExpression(
                "if(\"type\" = 'robinet_branchement', "
                f"{SA._expr_decalage_robinet()}, '0,0')"))
        SA._regle(racine, SA._symbole(bac),
                  f"coalesce(@{SA.VAR_AFFLEURANTS}, 0) = 1 AND "
                  "\"type\" IN ('vanne', 'robinet_branchement')",
                  "BAC")
    else:   # terminaux
        nom, taille = _AEP_TERMINAL_COMPTEUR
        SA._regle(racine,
                  SA._symbole(_couche_svg(nom, taille, couleur,
                                          SA._expr_angle_compteur())),
                  "coalesce(\"type\", 'regard_compteur') = 'regard_compteur'",
                  R.libelle_type('regard_compteur'))
        SA._regle(racine,
                  SA._symbole(SA._marker(M.Line, 0.6, couleur, trait=0.1,
                                         angle_expr=SA._expr_angle_branchement())),
                  "\"type\" = 'extremite_libre'",
                  R.libelle_type('extremite_libre'))
    layer.setRenderer(QgsRuleBasedRenderer(racine))


# --- Point d'entrée ---------------------------------------------------------

def appliquer_style_cao(layer, role, reseau, couleur):
    """Pose le rendu CAO sur une couche 'regard' ou 'tabouret' d'un réseau
    'EU', 'EP' ou 'AEP'. Rend True si la couche est gérée, False sinon (la
    couche n'est alors pas modifiée). Ne traite ni conduite ni branchement.

    Pour EP, la migration du champ `type` des anciennes couches regard est
    à faire avant l'appel (main._apply_style).
    """
    if layer is None or role not in ('regard', 'tabouret'):
        return False
    traitement = {'EU': _style_eu, 'EP': _style_ep,
                  'AEP': _style_aep}.get(reseau)
    if traitement is None:
        return False
    traitement(layer, role, _couleur(couleur))
    layer.triggerRepaint()
    return True
