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

Ouvrages levés sur CanaTopo (colonnes écrites par la tablette) : ils gardent le
symbole choisi sur place, à la taille (`ct_w` x `ct_h`, en mètres) et avec
l'orientation (`ct_a`, degrés horaires) du levé. Le dessin vient de la colonne
`ct_svg` : c'est celui de la tablette, coordonnées déjà étirées aux proportions
levées (traits non déformés), teint ici à la couleur du réseau. Sans taille
levée (eau potable, notamment) : le symbole choisi à l'emprise CAO habituelle.
Une couche sans ces colonnes, ou un ouvrage sans `ct_svg`, garde le rendu
décrit ci-dessous.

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


# --- Ouvrages levés sur CanaTopo --------------------------------------------
CHAMPS_LEVE = ('symbole', 'ct_w', 'ct_h', 'ct_a', 'ct_svg')
# SVG en base64 seulement : une valeur de la colonne ne peut désigner ni un
# fichier du poste ni une adresse à télécharger.
_EXPR_DESSIN = "'base64:' || \"ct_svg\""
# Point du dessin posé sur le nœud quand ce n'est pas le centre (SYM_ANCRE de
# CanaTopo), pour les symboles d'eau potable.
_ANCRE_LEVE = {'aep_02': (19.9, 38.0), 'aep_03': (20.0, 7.4)}
_DIAMETRE_AEP12 = 24.0        # rond du robinet de branchement dans le viewBox
_AEP_AUTRE = 1.0 * _BOITE / _LARGEUR_36     # symbole choisi sur une pièce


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


def _regles_tabouret(couleur, fabrique=None, filtre='', libelle='Tabouret'):
    """Deux règles qui se raccordent au 1/200 (voir l'en-tête du module).
    fabrique(taille_m, echelle_min_mm) : symbole à la taille demandée."""
    if fabrique is None:
        def fabrique(taille, echelle_min_mm):
            return _symbole_svg('eu_01', taille, couleur,
                                echelle_min_mm=echelle_min_mm)
    petit = fabrique(_taille_eu01(_TABOURET_M),
                     _TABOURET_MIN_MM * _BOITE / _CADRE_EU01)
    loin = fabrique(_taille_eu01(_TABOURET_ZOOM_ARRIERE_M), None)
    Rule = QgsRuleBasedRenderer.Rule
    return [Rule(petit, 0, _TABOURET_ZOOM_ARRIERE, filtre, libelle),
            Rule(loin, _TABOURET_ZOOM_ARRIERE, 0, filtre,
                 libelle + ' (échelle réduite)')]


# --- Ouvrages levés sur CanaTopo --------------------------------------------

def _liste(valeurs):
    return ", ".join(f"'{v}'" for v in valeurs)


def _cond_leve(layer):
    """Filtre des ouvrages levés sur CanaTopo, ou None si la couche n'a pas les
    colonnes (projet sans levé : rendu inchangé). Un ouvrage dont le type a été
    changé dans CanaPlan depuis le levé (`ct_type`) reprend le symbole de son
    nouveau type."""
    champs = set(layer.fields().names())
    if not champs.issuperset(CHAMPS_LEVE):
        return None
    cond = "coalesce(\"ct_svg\", '') != '' AND coalesce(\"symbole\", '') != ''"
    if champs.issuperset(('type', 'ct_type')):
        cond += (" AND coalesce(if(\"type\" = 'regard', NULL, \"type\"), '') = "
                 "coalesce(if(\"ct_type\" = 'regard', NULL, \"ct_type\"), '')")
    return cond


def _expr_dimensions(layer):
    """(largeur, hauteur) en mètres. Un diamètre corrigé dans CanaPlan après le
    levé (différent de `ct_d`) redimensionne le symbole, comme sur CanaTopo."""
    w, h = '"ct_w"', '"ct_h"'
    champs = set(layer.fields().names())
    if champs.issuperset(('ct_d', 'diametre')):
        change = ('coalesce("ct_d", 0) > 0 AND coalesce("diametre", 0) > 0 '
                  'AND abs("diametre" - "ct_d") >= 0.5')
        # En proportion : sur un bord rond, le dessin est plus grand que le
        # diamètre (son rond principal est posé sur le bord, le carré dépasse).
        w = f'if({change}, "ct_w" * "diametre" / "ct_d", "ct_w")'
        h = f'if({change}, "ct_h" * "diametre" / "ct_d", "ct_h")'
    return w, h


def _definir(couche, propriete, expression):
    couche.setDataDefinedProperty(propriete,
                                  QgsProperty.fromExpression(expression))


def _symbole_leve(taille_m, couleur, echelle_min_mm=None, **proprietes):
    """Symbole dont le dessin est lu dans la colonne `ct_svg`."""
    couche = _couche_svg('eu_01', taille_m, couleur,
                         echelle_min_mm=echelle_min_mm)
    _definir(couche, QgsSymbolLayer.Property.PropertyName, _EXPR_DESSIN)
    Prop = QgsSymbolLayer.Property
    cles = {'taille': Prop.PropertySize, 'largeur': Prop.PropertyWidth,
            'hauteur': Prop.PropertyHeight, 'angle': Prop.PropertyAngle,
            'decalage': Prop.PropertyOffset}
    for cle, expression in proprietes.items():
        _definir(couche, cles[cle], expression)
    if 'decalage' in proprietes:
        couche.setOffsetUnit(Qgis.RenderUnit.MapUnits)
    sym = QgsSymbol.defaultSymbol(QgsWkbTypes.GeometryType.PointGeometry)
    sym.changeSymbolLayer(0, couche)
    return sym


def _regles_leve(layer, role, couleur, cond):
    """Règles EU / EP des ouvrages levés : à la taille du levé, sinon à
    l'emprise CAO habituelle."""
    Rule = QgsRuleBasedRenderer.Rule
    largeur, hauteur = _expr_dimensions(layer)
    dimensions = 'coalesce("ct_w", 0) > 0 AND coalesce("ct_h", 0) > 0'
    # La taille double la largeur : l'export DXF ne crée des blocs de tailles
    # différentes que d'après elle.
    reel = _symbole_leve(1.0, couleur, taille=largeur, largeur=largeur,
                         hauteur=hauteur, angle='coalesce("ct_a", 0)')
    regles = [Rule(reel, 0, 0, f"{cond} AND {dimensions}", 'CanaTopo')]
    sans = f"{cond} AND NOT ({dimensions})"

    def fixe(taille, echelle_min_mm=None):
        return _symbole_leve(taille, couleur, echelle_min_mm=echelle_min_mm)

    if role == 'regard':
        regles.append(Rule(fixe(_taille_eu01(_REGARD_M)), 0, 0, sans,
                           'CanaTopo (sans dimensions)'))
    else:
        regles.extend(_regles_tabouret(couleur, fixe, sans,
                                       'CanaTopo (sans dimensions)'))
    return regles


def _poser(layer, anciennes, cond=None, leve=(), apres=()):
    """Rendu à règles : les règles `anciennes` pour les ouvrages sans levé, les
    règles `leve` pour les autres, puis les surimpressions `apres`."""
    Rule = QgsRuleBasedRenderer.Rule
    racine = Rule(None)
    autres = racine
    if leve:
        autres = Rule(None, 0, 0, f"NOT ({cond})")
        racine.appendChild(autres)
    for regle in anciennes:
        autres.appendChild(regle)
    for regle in list(leve) + list(apres):
        racine.appendChild(regle)
    layer.setRenderer(QgsRuleBasedRenderer(racine))


def _style_eu(layer, role, couleur):
    cond = _cond_leve(layer)
    leve = _regles_leve(layer, role, couleur, cond) if cond else []
    if role == 'regard':
        if not leve:
            layer.setRenderer(QgsSingleSymbolRenderer(_symbole_regard(couleur)))
            return
        anciennes = [QgsRuleBasedRenderer.Rule(_symbole_regard(couleur), 0, 0,
                                               '', 'Regard')]
    else:
        anciennes = _regles_tabouret(couleur)
    _poser(layer, anciennes, cond, leve)


def _style_ep(layer, role, couleur):
    if role != 'regard':
        _style_eu(layer, role, couleur)
        return
    anciennes = []
    codes = []
    for code, (_ancien, taille) in R.EP_EQUIPEMENT_TYPES.items():
        sym = _EP_SYMBOLES.get(code)
        if not sym:
            continue            # type inconnu de la table : tombe en regard
        codes.append(code)
        anciennes.append(QgsRuleBasedRenderer.Rule(
            _symbole_svg(sym, taille, couleur), 0, 0,
            f"\"type\" = '{code}'", R.libelle_type_ep(code)))
    liste = ", ".join(f"'{c}'" for c in codes)
    anciennes.append(QgsRuleBasedRenderer.Rule(
        _symbole_regard(couleur), 0, 0,
        f"\"type\" IS NULL OR \"type\" NOT IN ({liste})",
        R.libelle_type_ep(R.EP_TYPE_REGARD)))
    cond = _cond_leve(layer)
    _poser(layer, anciennes, cond,
           _regles_leve(layer, role, couleur, cond) if cond else [])


# --- AEP --------------------------------------------------------------------

def _leve_aep(layer, role, couleur, cond):
    """(filtre, règle) des nœuds et compteurs AEP dont le symbole choisi sur
    CanaTopo n'est pas celui que le mode CAO dessine déjà pour leur type
    (robinet de branchement en tête). CanaTopo n'a pas de taille terrain en eau
    potable : l'emprise CAO du type est gardée, ainsi que son orientation."""
    if role == 'regard':
        defauts = {code: v[0] for code, v in _AEP_NOEUDS.items()}
        tailles = {code: v[1] for code, v in _AEP_NOEUDS.items()}
        tailles['robinet_branchement'] = (SA._TAILLE_ROBINET * _BOITE
                                          / _DIAMETRE_AEP12)
        type_ = 'coalesce("type", \'\')'
    else:
        defauts = {'regard_compteur': _AEP_TERMINAL_COMPTEUR[0]}
        tailles = {'regard_compteur': _AEP_TERMINAL_COMPTEUR[1]}
        type_ = 'coalesce("type", \'regard_compteur\')'
    cas = " ".join(f"WHEN {type_} = '{c}' THEN '{s}'" for c, s in defauts.items())
    cond = f"{cond} AND coalesce(\"symbole\", '') != CASE {cas} ELSE '' END"
    cas = " ".join(f"WHEN {type_} = '{c}' THEN {t:.4f}" for c, t in tailles.items())
    taille = f"CASE {cas} ELSE {_AEP_AUTRE:.4f} END"
    proprietes = {'taille': taille}
    cas = " ".join(
        f"WHEN \"symbole\" = '{s}' THEN "
        f"concat(to_string({(_BOITE / 2 - x) / _BOITE:.4f} * ({taille})), ',', "
        f"to_string({(_BOITE / 2 - y) / _BOITE:.4f} * ({taille})))"
        for s, (x, y) in _ANCRE_LEVE.items())
    proprietes['decalage'] = f"CASE {cas} ELSE '0,0' END"
    orientes = [c for c, v in _AEP_NOEUDS.items() if v[2]]
    if role == 'regard' and layer.fields().indexOf('sym_angle') >= 0:
        proprietes['angle'] = (f"if({type_} IN ({_liste(orientes)}), "
                               'coalesce("sym_angle", 0), 0)')
    sym = _symbole_leve(_AEP_AUTRE, couleur, **proprietes)
    return cond, QgsRuleBasedRenderer.Rule(sym, 0, 0, cond, 'CanaTopo')


def _style_aep(layer, role, couleur):
    racine = QgsRuleBasedRenderer.Rule(None)
    surimpressions = []
    M = Qgis.MarkerShape
    cond, leve = _cond_leve(layer), []
    if cond:
        cond, regle = _leve_aep(layer, role, couleur, cond)
        leve = [regle]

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
        # Un robinet levé est dessiné sur son point : sa BAC aussi.
        leve_non = f" AND NOT ({cond})" if cond else ""
        bac.setDataDefinedProperty(
            QgsSymbolLayer.Property.PropertyOffset,
            QgsProperty.fromExpression(
                f"if(\"type\" = 'robinet_branchement'{leve_non}, "
                f"{SA._expr_decalage_robinet()}, '0,0')"))
        surimpressions.append(QgsRuleBasedRenderer.Rule(
            SA._symbole(bac), 0, 0,
            f"coalesce(@{SA.VAR_AFFLEURANTS}, 0) = 1 AND "
            "\"type\" IN ('vanne', 'robinet_branchement')",
            "BAC"))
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
    _poser(layer, [r.clone() for r in racine.children()], cond, leve,
           surimpressions)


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
