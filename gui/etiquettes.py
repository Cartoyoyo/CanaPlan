# gui/etiquettes.py

from qgis.core import (
    Qgis,
    QgsPalLayerSettings,
    QgsTextFormat,
    QgsTextBackgroundSettings,
    QgsTextBufferSettings,
    QgsVectorLayerSimpleLabeling,
    QgsRuleBasedLabeling,
    QgsProperty,
    QgsPropertyCollection,
    QgsField,
    QgsSimpleLineCallout,
    QgsLineSymbol,
    QgsProject,
)

# QgsLabelEngineSettings : nom variable selon la version de QGIS
try:
    from qgis.core import QgsLabelEngineSettings as _LabelEngineSettings
except ImportError:
    try:
        from qgis.core import QgsLabelingEngineSettings as _LabelEngineSettings
    except ImportError:
        _LabelEngineSettings = None
from qgis.PyQt.QtGui import QFont, QColor
from qgis.PyQt.QtCore import QSizeF, QMetaType, QSettings

from ..tools import i18n
from ..tools import errlog

_DOUBLE = QMetaType.Type.Double
_INT = QMetaType.Type.Int

# Taille du texte en unités carte (mètres pour Lambert 93).
# À 1:500 → 4 mm, à 1:200 → 10 mm, à 1:1000 → 2 mm.
LABEL_SIZE_MAP_UNITS = 2.0
LABEL_PADDING_MAP_UNITS = 0.4

# Décalage de l'étiquette d'un ouvrage par rapport à son symbole, en unités
# carte (mètres). Le symbole de regard est un cercle de 1 m de diamètre et
# celui de tabouret un carré de 0,4 m (main._apply_style).
#
# 1,5 m depuis le centre dégage le plus gros des deux (rayon 0,5 m) avec 1 m
# de marge, ce qui laisse à la ligne de rappel la place d'être vue : à 1 m
# le pavé venait toucher le symbole et le connecteur se réduisait à rien.
# Sur papier cela fait 6 mm au 1:250, une longueur de renvoi classique.
#
# En unités carte comme les symboles eux-mêmes : le rapport visuel entre
# l'ouvrage et son étiquette ne bouge donc pas avec le zoom.
LABEL_OFFSET_MAP_UNITS = 1.5

# Longueur minimale d'une ligne de rappel, en MILLIMETRES : en deçà,
# l'étiquette est encore assez près de son objet pour se passer de rappel.
# En millimètres et non en unités carte, sinon le seuil dépend du zoom : à
# 1:1000 un seuil de 5 m ne se déclenche qu'après 5 mm sur papier, à 1:100
# après 50 mm — le rappel apparaîtrait et disparaîtrait selon l'échelle.
CALLOUT_MIN_LENGTH_MM = 1.5

# Plafond absolu de dézoom : quelle que soit la taille des étiquettes, elles
# sont masquées au-delà de 1:2000. Le plan sert alors à se repérer, pas à
# lire des valeurs. Sert aussi de seuil unique en mode « points », où le
# texte ne devient jamais illisible avec le zoom.
LABEL_MIN_SCALE = 2000

# Hauteur visée pour le texte sur le papier, en millimètres. C'est la
# constante qui relie l'échelle cible choisie par l'utilisateur à la taille
# des étiquettes en unités carte : au 1:E, un texte de 2,5 mm sur le papier
# mesure 2,5 × E / 1000 mètres sur le terrain.
# EtiquetteTailleDialog l'importe d'ici : les deux calculs, celui de la
# taille et celui du seuil de dézoom, doivent partir de la même valeur.
LABEL_TARGET_MM = 2.5

# Facteur de dézoom toléré au-delà de l'échelle cible avant de masquer les
# étiquettes. À 1, elles disparaîtraient dès qu'on s'éloigne de l'échelle
# d'impression — inutilisable pour se déplacer sur le plan. À 10, on garde
# de la marge pour naviguer, et le plafond ci-dessus prend vite le relais.
LABEL_ZOOM_FACTOR = 10

# Hauteur de texte en dessous de laquelle une étiquette n'est plus lisible,
# en millimètres papier. Sert à déduire le seuil de dézoom par défaut.
#
# Mesuré sur un réseau de 1200 regards, seuil désactivé, rendu 1200x800 :
#
#     échelle   texte    étiquettes   rendu
#     1/250     2.50 mm       292      155 ms
#     1/400     1.56 mm       524      252 ms
#     1/500     1.25 mm      1280      611 ms
#     1/700     0.89 mm      1744     1095 ms
#     1/1000    0.62 mm      5328     3268 ms
#     1/2000    0.31 mm       560     3272 ms
#
# Au-delà du 1:400 le texte passe sous 1,5 mm — illisible — et le moteur
# passe de 0,6 à 3,3 secondes par redessin à tenter de placer des milliers
# d'étiquettes que personne ne pourra lire, dont la plupart sont ensuite
# écartées pour cause de collision. Le coût est dans la tentative.
MIN_READABLE_MM = 1.5


def default_min_scale(size, unit):
    """Seuil de dézoom déduit de l'échelle cible (0 = aucun seuil).

    La taille des étiquettes n'est pas choisie en mètres : l'utilisateur
    choisit une échelle d'impression cible, et la taille en découle pour que
    le texte fasse LABEL_TARGET_MM sur le papier. On remonte donc d'abord à
    cette échelle cible, puis on autorise LABEL_ZOOM_FACTOR fois de dézoom
    avant de masquer :

        échelle cible = taille × 1000 / LABEL_TARGET_MM
        seuil         = échelle cible × LABEL_ZOOM_FACTOR   (plafond 1:2000)

        cible 1/150 → 1/1500
        cible 1/200 → 1/2000   (plafonné)
        cible 1/1000 → 1/2000  (plafonné)

    Le facteur de dézoom est indispensable : sans lui, les étiquettes
    disparaîtraient dès qu'on s'écarte de l'échelle d'impression, alors qu'on
    passe son temps à dézoomer pour se repérer sur le réseau.

    En mode « points », le texte garde sa taille à l'écran quel que soit le
    zoom : aucune échelle ne le rend illisible, seul le plafond s'applique.
    """
    if unit != Qgis.RenderUnit.MapUnits:
        return LABEL_MIN_SCALE
    try:
        size = float(size)
    except (TypeError, ValueError):
        return LABEL_MIN_SCALE
    if size <= 0:
        return LABEL_MIN_SCALE
    echelle_cible = size * 1000.0 / LABEL_TARGET_MM
    seuil = echelle_cible * LABEL_ZOOM_FACTOR
    # Arrondi au 50 le plus proche : un seuil « 1/1500 » se lit mieux
    # qu'un « 1/1487 » dans le dialogue.
    seuil = max(200, int(round(seuil / 50.0)) * 50)
    return min(LABEL_MIN_SCALE, seuil)

# Priorité de placement (0 = la plus faible, 10 = la plus forte). Un nom de
# regard est l'information qu'on cherche en premier sur un plan de réseau ;
# les caractéristiques d'un branchement se retrouvent au besoin dans la
# table. En cas de conflit, c'est donc le branchement qui cède.
_PRIORITY = {
    'regard':      10,
    'tabouret':    9,
    'conduite':    6,
    'branchement': 4,
    'piquage':     7,
}

# Champs de position et de visibilité stockés dans la couche
LBL_X       = 'lbl_x'
LBL_Y       = 'lbl_y'
LBL_VISIBLE = 'lbl_visible'   # 1 = affichée, 0 = masquée
LBL_ROT     = 'lbl_rot'       # rotation en degrés (étiquettes de ligne épinglées)

_POINT_ROLES = ('regard', 'tabouret')
_LINE_ROLES  = ('conduite', 'branchement')

# Piquage (EU/EP) : le point où le branchement part de sa conduite mère. Il
# n'a pas d'objet propre, c'est le 1er sommet du branchement ; son numéro vit
# dans ce champ texte du branchement et son étiquette est une règle de plus de
# l'étiquetage de la couche branchement (géométrie générée start_point).
CHAMP_PIQUAGE = 'piquage'
# Variable de projet (0 = masqué), une par réseau : la famille « Piquages »
# se masque sans toucher à l'étiquetage des branchements, et ne dépend pas des
# reconstructions de règles (taille, champs).
_VAR_PIQUAGES = 'canaplan_etiq_piquages_'


def _var_piquages(reseau):
    return _VAR_PIQUAGES + str(reseau)


def _a_piquages(reseau, role):
    """Vrai pour la couche branchement d'un réseau gravitaire. En AEP le
    piquage est le robinet de branchement, déjà étiqueté (famille Robinets)."""
    return role == 'branchement' and reseau in ('EU', 'EP')


def ensure_champ_piquage(layer):
    """Ajoute le champ texte `piquage` à une couche branchement qui ne l'a
    pas (projet antérieur à la fonction) sans toucher aux données."""
    if layer is None or layer.fields().indexFromName(CHAMP_PIQUAGE) >= 0:
        return
    from qgis.core import QgsField as _F
    from qgis.PyQt.QtCore import QMetaType as _M
    layer.dataProvider().addAttributes([_F(CHAMP_PIQUAGE, _M.Type.QString)])
    layer.updateFields()

# Clé de projet du forçage d'affichage. Remplace le flag global UseAllLabels
# du moteur, qui forçait aussi les étiquettes des fonds BAN / noms de rue /
# PCI — ce que personne n'a jamais demandé en cochant « Forcer toutes les
# étiquettes visibles » dans un plugin de réseau d'assainissement.
_FORCE_SCOPE = 'CanaPlan'
_FORCE_KEY   = 'force_all_labels'


def _ensure_label_fields(layer, role):
    """Ajoute lbl_x / lbl_y / lbl_rot / lbl_visible selon le rôle.

    Lignes (conduite, branchement) : les quatre champs — lbl_rot fige
    l'orientation d'une étiquette épinglée sur l'angle de sa ligne.
    Points (regard, tabouret) : lbl_x + lbl_y + lbl_visible ; un symbole
    ponctuel n'a pas d'orientation à conserver.
    """
    fields = layer.fields()
    if role in _LINE_ROLES:
        needed = [
            (LBL_X,       _DOUBLE),
            (LBL_Y,       _DOUBLE),
            (LBL_ROT,     _DOUBLE),
            (LBL_VISIBLE, _INT),
        ]
    elif role in _POINT_ROLES:
        needed = [
            (LBL_X,       _DOUBLE),
            (LBL_Y,       _DOUBLE),
            (LBL_VISIBLE, _INT),
        ]
    else:
        needed = [
            (LBL_VISIBLE, _INT),
        ]
    missing = [(n, t) for n, t in needed if fields.indexFromName(n) < 0]
    if not missing:
        return
    if not layer.isEditable():
        layer.startEditing()
    for name, vtype in missing:
        layer.addAttribute(QgsField(name, vtype))
    layer.commitChanges()


def _reset_label_visibility(layer):
    """Remet lbl_visible à NULL pour toutes les features masquées (lbl_visible = 0)."""
    idx = layer.fields().indexFromName(LBL_VISIBLE)
    if idx < 0:
        return
    fids = [f.id() for f in layer.getFeatures()
            if f[LBL_VISIBLE] is not None and f[LBL_VISIBLE] == 0]
    if not fids:
        return
    if not layer.isEditable():
        layer.startEditing()
    for fid in fids:
        layer.changeAttributeValue(fid, idx, None)
    layer.commitChanges()


_TEXT_COLORS = {'EU': QColor(180, 0, 0), 'EP': QColor(0, 0, 180),
                'AEP': QColor(0, 110, 125)}


def _reseaux(plugin):
    """Réseaux présents dans le projet : EU, EP, et AEP s'il existe."""
    actifs = getattr(plugin, 'reseaux_actifs', None)
    return actifs() if callable(actifs) else ('EU', 'EP')


# Variable de projet : 0 = étiquettes des robinets de branchement masquées.
# Lue par le filtre d'affichage, donc sans reconstruire l'étiquetage.
VAR_ETIQ_ROBINETS = 'canaplan_etiq_robinets'


def _filtre_affichage(reseau, role):
    """Condition d'affichage ajoutée au champ lbl_visible.

    AEP : les nœuds muets (coudes, tés, réductions, bouchons) ne portent pas
    d'étiquette — il y en a un à chaque sommet de conduite, le plan en serait
    illisible. Les robinets de branchement suivent l'option « Robinets » de
    la gestion des étiquettes.
    """
    if reseau == 'AEP' and role == 'regard':
        from ..tools import reseaux as R
        muets = ", ".join(f"'{c}'" for c, (d, _p) in R.AEP_NOEUD_TYPES.items()
                          if not d)
        return (f' AND "type" IS NOT NULL AND "type" NOT IN ({muets})'
                f' AND ("type" <> \'{R.AEP_NOEUD_BRANCHEMENT}\''
                f' OR coalesce(@{VAR_ETIQ_ROBINETS}, 1) = 1)')
    if reseau == 'AEP' and role == 'tabouret':
        # Couche des compteurs AEP : les regards de comptage et les autres
        # compteurs ont chacun leur case dans la gestion des étiquettes.
        t = "coalesce(\"type\", 'regard_compteur')"
        return (f" AND (({t} = 'regard_compteur' AND coalesce(@{VAR_ETIQ_REGARDS_CPT}, 1) = 1)"
                f" OR ({t} <> 'regard_compteur' AND coalesce(@{VAR_ETIQ_COMPTEURS}, 1) = 1))")
    return ''


# Variables de projet (0 = masqué) des étiquettes de la couche des compteurs AEP :
# regards de comptage d'un côté, autres compteurs (extrémités libres) de l'autre.
VAR_ETIQ_REGARDS_CPT = 'canaplan_etiq_regards_compteur'
VAR_ETIQ_COMPTEURS = 'canaplan_etiq_compteurs'


def _variable_active(nom):
    from qgis.core import QgsExpressionContextUtils, QgsProject
    val = QgsExpressionContextUtils.projectScope(QgsProject.instance()).variable(nom)
    return val is None or str(val) not in ('0', 'False', 'false')


def get_etiquettes_regards_compteur():
    """True si les étiquettes des regards de comptage AEP sont affichées."""
    return _variable_active(VAR_ETIQ_REGARDS_CPT)


def reinitialiser_filtres_aep():
    """Remet à 1 les variables de projet qui filtrent les étiquettes AEP
    (compteurs, regards de comptage, robinets de branchement).

    À appeler quand tout est réaffiché d'un bloc : sans cela, une famille
    masquée auparavant dans la gestion d'affichage restait filtrée alors que
    la couche était rallumée — les compteurs AEP n'avaient plus d'étiquette.
    """
    from qgis.core import QgsExpressionContextUtils, QgsProject
    projet = QgsProject.instance()
    for nom in (VAR_ETIQ_COMPTEURS, VAR_ETIQ_REGARDS_CPT, VAR_ETIQ_ROBINETS,
                _var_piquages('EU'), _var_piquages('EP')):
        QgsExpressionContextUtils.setProjectVariable(projet, nom, 1)


def _maj_filtre(layer, reseau, role):
    """Remet à jour le filtre d'affichage d'une couche étiquetée avant qu'il ne
    lise les variables de projet (étiquetage simple seulement)."""
    labeling = layer.labeling() if layer is not None else None
    if labeling is None or isinstance(labeling, QgsRuleBasedLabeling):
        return
    pal = labeling.settings()
    pc = pal.dataDefinedProperties()
    pc.setProperty(QgsPalLayerSettings.Property.Show,
                   QgsProperty.fromExpression(f'coalesce("{LBL_VISIBLE}", 1)'
                                              + _filtre_affichage(reseau, role)))
    pal.setDataDefinedProperties(pc)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))


def get_etiquettes_robinets():
    """True si les étiquettes des robinets de branchement sont affichées."""
    from qgis.core import QgsExpressionContextUtils, QgsProject
    val = QgsExpressionContextUtils.projectScope(QgsProject.instance()) \
        .variable(VAR_ETIQ_ROBINETS)
    return val is None or str(val) not in ('0', 'False', 'false')


def set_etiquettes_robinets(plugin, visible):
    """Affiche/masque les étiquettes des robinets de branchement AEP."""
    from qgis.core import QgsExpressionContextUtils, QgsProject
    QgsExpressionContextUtils.setProjectVariable(
        QgsProject.instance(), VAR_ETIQ_ROBINETS, 1 if visible else 0)
    if 'AEP' not in _reseaux(plugin):
        return
    layer = plugin._get_couches('AEP').get('regard')
    labeling = layer.labeling() if layer is not None else None
    if labeling is None or isinstance(labeling, QgsRuleBasedLabeling):
        if layer is not None:
            layer.triggerRepaint()
        return
    # Couches étiquetées avant l'option : leur filtre ne lit pas encore la
    # variable, on le remet à jour.
    pal = labeling.settings()
    pc = pal.dataDefinedProperties()
    pc.setProperty(QgsPalLayerSettings.Property.Show,
                   QgsProperty.fromExpression(f'coalesce("{LBL_VISIBLE}", 1)'
                                              + _filtre_affichage('AEP', 'regard')))
    pal.setDataDefinedProperties(pc)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
    layer.triggerRepaint()

# Clés i18n, traduites au moment de nommer les règles
_ROLE_LABELS = {
    'regard': 'col_regard', 'tabouret': 'col_tabouret',
    'conduite': 'col_conduite', 'branchement': 'col_branchement',
}


def get_force_all_labels() -> bool:
    """Retourne l'état courant du forçage d'affichage (propriété de projet)."""
    try:
        return QgsProject.instance().readBoolEntry(
            _FORCE_SCOPE, _FORCE_KEY, False)[0]
    except Exception:
        return False


def _make_callout(dashed=False, min_length_mm=CALLOUT_MIN_LENGTH_MM):
    """Ligne de rappel entre l'étiquette et son objet.

    Le seuil de déclenchement est en millimètres papier (voir
    CALLOUT_MIN_LENGTH_MM) : le rappel apparaît à la même distance visuelle
    quelle que soit l'échelle d'affichage. Les ouvrages ponctuels passent
    min_length_mm=0 : leur étiquette étant toujours décalée du symbole, le
    connecteur doit toujours être tracé, y compris au petit zoom où le
    décalage de 1 m fait moins d'un millimètre sur le papier.
    """
    props = {
        'line_color': '100,100,100,200' if dashed else '120,120,120,255',
        'line_width': '0.3',
        'line_width_unit': 'MM',
    }
    if dashed:
        props['line_style'] = 'dash'
    callout = QgsSimpleLineCallout()
    callout.setEnabled(True)
    callout.setMinimumLength(min_length_mm)
    callout.setMinimumLengthUnit(Qgis.RenderUnit.Millimeters)
    callout.setLineSymbol(QgsLineSymbol.createSimple(props))
    return callout


def _apply_placement_policy(pal, role, min_scale=LABEL_MIN_SCALE):
    """Priorité, obstacles, forçage et seuil d'échelle — communs à tous les rôles.

    Les ouvrages ponctuels sont déclarés obstacles : sans cela une
    caractéristique de conduite peut se poser sur le symbole d'un regard,
    qui devient illisible alors que c'est le repère principal du plan.

    Les lignes le sont aussi : l'étiquette d'un regard ou d'un compteur se
    posait sur la conduite voisine (28/09/2026). Une conduite n'est pas un
    obstacle pour sa propre étiquette — QGIS l'exclut — qui continue donc de
    reposer sur elle. Quand ses étiquettes sont masquées, la couche reste un
    obstacle (voir definir_visibilite).
    """
    pal.priority = _PRIORITY.get(role, 5)

    is_obstacle = role in _POINT_ROLES or role in _LINE_ROLES
    try:
        obstacle = pal.obstacleSettings()
        obstacle.setIsObstacle(is_obstacle)
        if is_obstacle:
            # 1.5 : le moteur écarte franchement plutôt que de frôler.
            obstacle.setFactor(1.5)
        pal.setObstacleSettings(obstacle)
    except AttributeError:
        # QGIS < 3.12 : attributs directs sur QgsPalLayerSettings.
        pal.obstacle = is_obstacle
        if is_obstacle:
            pal.obstacleFactor = 1.5

    # Forçage limité aux couches du plugin (voir _FORCE_SCOPE).
    pal.displayAll = get_force_all_labels()

    if min_scale:
        pal.scaleVisibility = True
        pal.minimumScale = float(min_scale)   # dénominateur max (dézoom)
        pal.maximumScale = 0.0                # aucune limite au zoom
    else:
        pal.scaleVisibility = False


def _line_text_format(reseau, role, size=LABEL_SIZE_MAP_UNITS,
                      unit=Qgis.RenderUnit.MapUnits):
    """Format texte des conduites et branchements (halo blanc)."""
    # Conduites EP : gras + halo épais, hérité de la v1.0 pour les distinguer
    # sur un plan où EU et EP se superposent souvent.
    bold      = (role == 'conduite' and reseau == 'EP')
    buffer_mm = 1.4 if bold else 0.8

    fmt = QgsTextFormat()
    font = QFont('Arial', 9)
    font.setBold(bold)
    fmt.setFont(font)
    fmt.setSizeUnit(unit)
    fmt.setSize(size)
    fmt.setColor(_TEXT_COLORS.get(reseau, QColor(0, 0, 0)))
    buf = QgsTextBufferSettings()
    buf.setEnabled(True)
    buf.setSize(buffer_mm)
    buf.setSizeUnit(Qgis.RenderUnit.Millimeters)
    buf.setColor(QColor(255, 255, 255))
    buf.setOpacity(0.9)
    fmt.setBuffer(buf)
    return fmt


def _make_line_labeling(reseau, role, expression, size=LABEL_SIZE_MAP_UNITS,
                        unit=Qgis.RenderUnit.MapUnits,
                        min_scale=LABEL_MIN_SCALE, piquage_expression=None):
    """Rule-based labeling des lignes (conduites et branchements) :
      - règle 1 (lbl_x IS NULL)     : Curved auto, le texte suit la ligne.
      - règle 2 (lbl_x IS NOT NULL) : OverPoint épinglé à lbl_x/lbl_y avec
        l'orientation figée lbl_rot (conserve l'angle de la ligne) + rappel.

    Les branchements suivent le même schéma que les conduites : ce sont eux
    qui en ont le plus besoin, un texte « matériau | Ø | L | pente | cote »
    ne tenant pas sur une ligne de quelques mètres.
    """
    fmt  = _line_text_format(reseau, role, size, unit)
    show = QgsProperty.fromExpression(f'coalesce("{LBL_VISIBLE}", 1)')
    cle_nom = _ROLE_LABELS.get(role)
    nom  = i18n.tr(cle_nom) if cle_nom else role.capitalize()

    def _base():
        pal = QgsPalLayerSettings()
        pal.enabled = True
        pal.isExpression = True
        pal.fieldName = expression
        pal.setFormat(fmt)
        _apply_placement_policy(pal, role, min_scale)
        return pal

    # ── Règle 1 : curviligne automatique ─────────────────────────────────
    pal_auto = _base()
    pal_auto.placement = Qgis.LabelPlacement.Curved
    pal_auto.placementFlags = (Qgis.LabelLinePlacementFlag.BelowLine |
                               Qgis.LabelLinePlacementFlag.MapOrientation)
    pc1 = QgsPropertyCollection()
    pc1.setProperty(QgsPalLayerSettings.Property.Show, show)
    pal_auto.setDataDefinedProperties(pc1)
    rule_auto = QgsRuleBasedLabeling.Rule(pal_auto)
    rule_auto.setFilterExpression(f'"{LBL_X}" IS NULL')
    rule_auto.setDescription(i18n.tr('et_regle_auto', role=nom))

    # ── Règle 2 : épinglée, orientation conservée ────────────────────────
    pal_pin = _base()
    # OverPoint entre en collision avec un autre enum sous QgsPalLayerSettings
    # en QGIS 3.44 : on passe par Qgis.LabelPlacement.
    try:
        pal_pin.placement = Qgis.LabelPlacement.OverPoint
    except AttributeError:
        pal_pin.placement = Qgis.LabelPlacement.OverPoint
    pc2 = QgsPropertyCollection()
    pc2.setProperty(QgsPalLayerSettings.Property.Show, show)
    pc2.setProperty(QgsPalLayerSettings.Property.PositionX, QgsProperty.fromField(LBL_X))
    pc2.setProperty(QgsPalLayerSettings.Property.PositionY, QgsProperty.fromField(LBL_Y))
    pc2.setProperty(QgsPalLayerSettings.Property.Hali, QgsProperty.fromValue('Center'))
    pc2.setProperty(QgsPalLayerSettings.Property.Vali, QgsProperty.fromValue('Half'))
    pc2.setProperty(QgsPalLayerSettings.Property.LabelRotation,
                    QgsProperty.fromField(LBL_ROT))
    pal_pin.setDataDefinedProperties(pc2)
    try:
        pal_pin.setCallout(_make_callout(dashed=True))
    except Exception as _err:
        errlog.ignored(_err, "etiquettes._make_line_labeling:353")
    rule_pin = QgsRuleBasedLabeling.Rule(pal_pin)
    rule_pin.setFilterExpression(f'"{LBL_X}" IS NOT NULL')
    rule_pin.setDescription(i18n.tr('et_regle_epinglee', role=nom))

    root = QgsRuleBasedLabeling.Rule(None)
    root.appendChild(rule_auto)
    root.appendChild(rule_pin)
    if piquage_expression and _a_piquages(reseau, role):
        rule_piq = _regle_piquage(reseau, piquage_expression, size, unit,
                                  min_scale)
        if rule_piq is not None:
            root.appendChild(rule_piq)
    return QgsRuleBasedLabeling(root)


def _regle_piquage(reseau, expression, size, unit, min_scale):
    """Règle d'étiquette des piquages, ancrée sur le 1er sommet du branchement.

    Même habillage que les ouvrages ponctuels (fond blanc, cadre, ligne de
    rappel, décalage) : on part des réglages d'un étiquetage de point et on
    ne change que ce qui tient au support — géométrie générée, pas de
    position épinglée (lbl_x / lbl_y sont ceux de l'étiquette de LIGNE du
    branchement), affichage commandé par la variable de la famille.
    Pas de règle sur les branchements sans numéro : un projet qui n'a jamais
    été renuméroté n'affiche rien de plus.
    """
    padding = size * (LABEL_PADDING_MAP_UNITS / LABEL_SIZE_MAP_UNITS)
    base = _make_point_labeling(reseau, 'piquage', expression, size, unit,
                                padding, min_scale)
    pal = QgsPalLayerSettings(base.settings())
    pc = pal.dataDefinedProperties()
    pc.setProperty(QgsPalLayerSettings.Property.PositionX, QgsProperty())
    pc.setProperty(QgsPalLayerSettings.Property.PositionY, QgsProperty())
    pc.setProperty(QgsPalLayerSettings.Property.Show, QgsProperty.fromExpression(
        f'coalesce(@{_var_piquages(reseau)}, 1) = 1'))
    pal.setDataDefinedProperties(pc)
    pal.geometryGenerator = 'start_point($geometry)'
    pal.geometryGeneratorEnabled = True
    try:
        pal.geometryGeneratorType = Qgis.GeometryType.Point
    except AttributeError:
        from qgis.core import QgsWkbTypes
        pal.geometryGeneratorType = QgsWkbTypes.GeometryType.PointGeometry
    rule = QgsRuleBasedLabeling.Rule(pal)
    rule.setFilterExpression(f'"{CHAMP_PIQUAGE}" IS NOT NULL AND "{CHAMP_PIQUAGE}" <> \'\'')
    rule.setDescription(i18n.tr('et_regle_piquage'))
    return rule


def _est_regle_piquage(pal):
    """Reconnaît la règle des piquages à sa géométrie générée (et non à sa
    description, traduite)."""
    try:
        return bool(pal.geometryGeneratorEnabled) and \
            'start_point' in (pal.geometryGenerator or '')
    except AttributeError:
        return False


def _piquage_courant(labeling):
    """Expression de la règle des piquages d'un étiquetage de branchement, ou None."""
    if not isinstance(labeling, QgsRuleBasedLabeling):
        return None
    for rule in labeling.rootRule().children():
        s = rule.settings()
        if s is not None and _est_regle_piquage(s):
            return s.fieldName
    return None


def _line_current_settings(labeling):
    """Extrait (expression, size, unit, min_scale) de la 1re règle d'un labeling ligne."""
    try:
        rules = labeling.rootRule().children()
        if rules:
            s = rules[0].settings()
            min_scale = s.minimumScale if s.scaleVisibility else 0
            return s.fieldName, s.format().size(), s.format().sizeUnit(), min_scale
    except Exception as _err:
        errlog.ignored(_err, "etiquettes._line_current_settings:373")
    return None


def pal_settings(labeling):
    """Réglages représentatifs d'un étiquetage, rule-based compris.

    À n'utiliser QUE pour lire un étiquetage existant (taille, unité, seuil).

    QgsRuleBasedLabeling.settings() ne lève pas et ne renvoie pas None :
    appelé sans providerId il fait findRuleByKey('') , ne trouve aucune règle
    et retourne un QgsPalLayerSettings PAR DÉFAUT — 10 points, sans seuil
    d'échelle. Un appelant qui compte sur une AttributeError pour se rabattre
    sur rootRule() lit donc silencieusement le format par défaut de QGIS et
    croit que la couche est étiquetée en 10 pt, ce qui écrase le réglage du
    plan à la première réécriture.
    """
    if labeling is None:
        return None
    if isinstance(labeling, QgsRuleBasedLabeling):
        try:
            children = labeling.rootRule().children()
        except Exception:
            return None
        for rule in children:
            settings = rule.settings()
            if settings is not None:
                return settings
        return None
    try:
        return labeling.settings()
    except Exception:
        return None


# Compteurs AEP : ordre des positions d'étiquette, la première tournée à
# l'opposé de la conduite. sym_angle vaut l'azimut du dernier segment du
# branchement + 90 ; ce segment va de la conduite vers le compteur, donc
# « sym_angle - 90 » pointe de la conduite vers le compteur, c'est-à-dire
# vers le côté libre. Sur une planche tournée, la direction à l'écran est
# l'azimut plus la rotation de la carte. Huit secteurs de 45°, chacun avec
# sa position préférée et ses deux voisines seulement : une position de
# secours côté conduite reposait l'étiquette sur la conduite dès que le côté
# libre était encombré (28/09/2026).
_ORDRES_COTE_LIBRE = (
    'T,TR,TL',
    'TR,R,T',
    'R,TR,BR',
    'BR,R,B',
    'B,BR,BL',
    'BL,B,L',
    'L,BL,TL',
    'TL,L,T',
)


def _expr_ordre_cote_libre():
    direction = '("sym_angle" - 90 + coalesce(@map_rotation, 0))'
    secteur = f'floor(((({direction} % 360) + 360 + 22.5) % 360) / 45)'
    # Pas de « CASE valeur WHEN » dans les expressions QGIS : tableau indexé.
    ordres = ", ".join(f"'{o}'" for o in _ORDRES_COTE_LIBRE)
    return (f"if(\"sym_angle\" IS NULL, 'TR,TL,BR,BL,R,L,T,B', "
            f"array_get(array({ordres}), {secteur}))")


# ─────────────────────────────────────────────────────────────────────────────
#  Étiquette de tabouret EU/EP posée dans l'axe du branchement
# ─────────────────────────────────────────────────────────────────────────────
#
# Un tabouret est le bout d'un branchement : son étiquette se lit mieux au-delà
# du tabouret, dans le prolongement de l'axe culotte → tabouret, que de travers
# sur la voirie ou sur la conduite. À la création du branchement on écrit donc
# lbl_x / lbl_y sur l'axe, avec lbl_axe = 1.
#
# lbl_x / lbl_y sont alors le point d'ANCRAGE du cadre, pas son centre : le
# cadre s'y accroche par le coin ou le bord qui regarde le tabouret (Hali /
# Vali tirés de la direction). La ligne de rappel, qui va du point le plus
# proche du cadre au tabouret, tombe ainsi exactement sur l'axe. Sans le
# repère lbl_axe, l'ancrage garde son sens historique (centre, Center / Half) :
# les étiquettes déjà épinglées ou déplacées à la main ne bougent pas.
LBL_AXE = 'lbl_axe'

#: Écart entre le tabouret et le point d'ancrage du cadre, en unités carte.
AXE_ECART = 1.2
#: Pas de recul sur l'axe quand la place est prise.
AXE_PAS = 0.8
#: Recul maximal, en largeurs de cadre.
AXE_RECUL_MAX = 3.0
# En deçà de ce rapport entre les deux composantes de l'axe, il est
# considéré comme aligné sur l'autre (l'ancrage passe au milieu du bord).
_AXE_SEUIL = 0.38


def _direction_ecran():
    """(dx, dy) de l'axe tabouret → ancrage, tels qu'on les voit à l'écran.

    Une planche tournée fait tourner l'axe avec la carte alors que « gauche »
    et « bas » restent ceux de l'écran : on ajoute la rotation de la carte,
    comme le faisait déjà l'ordre des positions des compteurs AEP. Sans
    rotation (@map_rotation absent ou nul) c'est le repère de la carte."""
    rot = "radians(coalesce(@map_rotation, 0))"
    dx = f'("{LBL_X}" - x($geometry))'
    dy = f'("{LBL_Y}" - y($geometry))'
    return (f'({dx} * cos({rot}) + {dy} * sin({rot}))',
            f'(-{dx} * sin({rot}) + {dy} * cos({rot}))')


def _expr_hali_axe():
    dx, dy = _direction_ecran()
    return (f"if(coalesce(\"{LBL_AXE}\", 0) = 1, "
            f"if(abs({dx}) < {_AXE_SEUIL}*abs({dy}), 'Center', "
            f"if({dx} > 0, 'Left', 'Right')), 'Center')")


def _expr_vali_axe():
    dx, dy = _direction_ecran()
    return (f"if(coalesce(\"{LBL_AXE}\", 0) = 1, "
            f"if(abs({dy}) < {_AXE_SEUIL}*abs({dx}), 'Half', "
            f"if({dy} > 0, 'Bottom', 'Top')), 'Half')")


def _a_etiquette_axe(reseau, role):
    """EU, EP et AEP : le tabouret (compteur en AEP) est le bout d'un
    branchement. En AEP, l'ordre des positions du côté libre reste le repli
    des étiquettes qui n'ont pas de position posée dans l'axe."""
    return role == 'tabouret' and reseau in ('EU', 'EP', 'AEP')


def _poser_alignement_axe(pal):
    pc = pal.dataDefinedProperties()
    pc.setProperty(QgsPalLayerSettings.Property.Hali,
                   QgsProperty.fromExpression(_expr_hali_axe()))
    pc.setProperty(QgsPalLayerSettings.Property.Vali,
                   QgsProperty.fromExpression(_expr_vali_axe()))
    pal.setDataDefinedProperties(pc)


def ensure_champ_axe(layer):
    """Ajoute lbl_axe à une couche de tabourets qui ne l'a pas (projet
    antérieur). Sans toucher aux données, et sans enregistrer : dans une
    session d'édition (Magic Box) le champ part avec le reste des modifications,
    et on ne valide jamais ce que l'utilisateur n'a pas fini."""
    if layer is None or layer.fields().indexFromName(LBL_AXE) >= 0:
        return
    champ = QgsField(LBL_AXE, _INT)
    if layer.isEditable():
        layer.addAttribute(champ)
    else:
        layer.dataProvider().addAttributes([champ])
        layer.updateFields()


def ensure_etiquette_axe(layer):
    """Prépare une couche de tabourets EU/EP à recevoir des étiquettes dans
    l'axe : champ lbl_axe, puis alignement (Hali / Vali) tiré de la direction
    dans l'étiquetage existant. Idempotent ; la taille, le seuil d'échelle et
    les champs affichés de l'étiquetage en place sont conservés."""
    ensure_champ_axe(layer)
    labeling = layer.labeling()
    if labeling is None or isinstance(labeling, QgsRuleBasedLabeling):
        return
    pal = labeling.settings()
    dd = pal.dataDefinedProperties()
    prop = dd.property(QgsPalLayerSettings.Property.Hali)
    # « map_rotation » : version qui tient compte de la rotation de la carte
    # (la première version, sans, est mise à niveau au passage).
    expr = (prop.expressionString() or '') if prop is not None else ''
    if LBL_AXE in expr and 'map_rotation' in expr:
        return
    layer.setLabeling(_mutate_pal(labeling, _poser_alignement_axe))
    layer.triggerRepaint()


def _dimensions_cadre(layer):
    """(largeur, hauteur, marge) estimées du cadre d'une étiquette de tabouret,
    en unités carte : 4 lignes de ~18 caractères avec l'étiquetage par défaut.
    Estimation volontairement un peu large : mieux vaut un cadre qui s'écarte
    d'un mètre de trop qu'un cadre qui en recouvre un autre."""
    taille, nb_lignes, nb_car = LABEL_SIZE_MAP_UNITS, 4, 18
    pal = pal_settings(layer.labeling()) if layer is not None else None
    if pal is not None:
        try:
            if pal.format().sizeUnit() == Qgis.RenderUnit.MapUnits:
                taille = float(pal.format().size())
            expr = pal.fieldName or ''
            nb_lignes = max(1, expr.count('\n') + 1)
        except (AttributeError, TypeError, ValueError) as _err:
            errlog.ignored(_err, "etiquettes._dimensions_cadre")
    pad = taille * (LABEL_PADDING_MAP_UNITS / LABEL_SIZE_MAP_UNITS)
    largeur = nb_car * taille * 0.62 + 2 * pad
    hauteur = nb_lignes * taille * 1.35 + 2 * pad
    return largeur, hauteur, max(0.3, 0.5 * taille)


def _boite_axe(lx, ly, ux, uy, larg, haut):
    """Rectangle (x0, y0, x1, y1) d'un cadre ancré en (lx, ly), même règle
    que _expr_hali_axe / _expr_vali_axe."""
    if abs(ux) < _AXE_SEUIL * abs(uy):
        x0, x1 = lx - larg / 2, lx + larg / 2
    elif ux > 0:
        x0, x1 = lx, lx + larg
    else:
        x0, x1 = lx - larg, lx
    if abs(uy) < _AXE_SEUIL * abs(ux):
        y0, y1 = ly - haut / 2, ly + haut / 2
    elif uy > 0:
        y0, y1 = ly, ly + haut
    else:
        y0, y1 = ly - haut, ly
    return (x0, y0, x1, y1)


def _recouvrement(a, b, marge):
    w = min(a[2], b[2]) - max(a[0], b[0]) + marge
    h = min(a[3], b[3]) - max(a[1], b[1]) + marge
    return w * h if (w > 0 and h > 0) else 0.0


def position_etiquette_axe(layer_tabouret, layer_regard, culotte, tabouret):
    """Ancrage (x, y) de l'étiquette d'un tabouret dans l'axe culotte → tabouret.

    Part de AXE_ECART au-delà du tabouret et recule sur le même axe, par pas,
    tant que le cadre recouvrirait un cadre déjà posé (dans l'axe, ou épinglé à
    la main) ou un ouvrage. Si rien n'est libre dans la limite, garde la
    position la moins encombrée. None si culotte et tabouret sont confondus.
    """
    from qgis.core import QgsPointXY
    import math

    dx, dy = tabouret.x() - culotte.x(), tabouret.y() - culotte.y()
    n = math.hypot(dx, dy)
    if n < 1e-6:
        return None
    ux, uy = dx / n, dy / n
    larg, haut, marge = _dimensions_cadre(layer_tabouret)

    # Obstacles : cadres connus des autres tabourets, et symboles d'ouvrages.
    obstacles = []
    i_x = layer_tabouret.fields().indexFromName(LBL_X)
    i_y = layer_tabouret.fields().indexFromName(LBL_Y)
    i_a = layer_tabouret.fields().indexFromName(LBL_AXE)
    for f in layer_tabouret.getFeatures():
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        p = g.asPoint()
        obstacles.append((p.x() - 0.6, p.y() - 0.6, p.x() + 0.6, p.y() + 0.6))
        if i_x < 0 or i_y < 0:
            continue
        lx, ly = f.attribute(i_x), f.attribute(i_y)
        try:
            lx, ly = float(lx), float(ly)
        except (TypeError, ValueError):
            continue   # étiquette automatique : emplacement inconnu
        if i_a >= 0 and f.attribute(i_a) == 1:
            vx, vy = lx - p.x(), ly - p.y()
            nv = math.hypot(vx, vy) or 1.0
            obstacles.append(_boite_axe(lx, ly, vx / nv, vy / nv, larg, haut))
        else:
            obstacles.append((lx - larg / 2, ly - haut / 2,
                              lx + larg / 2, ly + haut / 2))
    if layer_regard is not None:
        for f in layer_regard.getFeatures():
            g = f.geometry()
            if g is None or g.isEmpty():
                continue
            p = g.asPoint()
            obstacles.append((p.x() - 0.6, p.y() - 0.6, p.x() + 0.6, p.y() + 0.6))

    meilleur = None
    pas = max(AXE_PAS, 0.5 * marge)
    reculs = int(AXE_RECUL_MAX * max(larg, haut) / pas) + 1
    for k in range(reculs):
        g = AXE_ECART + k * pas
        lx, ly = tabouret.x() + ux * g, tabouret.y() + uy * g
        boite = _boite_axe(lx, ly, ux, uy, larg, haut)
        # Le symbole du tabouret lui-même (au bord de l'axe) n'est pas un obstacle.
        pen = sum(_recouvrement(boite, o, marge) for o in obstacles
                  if not (abs((o[0] + o[2]) / 2 - tabouret.x()) < 0.7
                          and abs((o[1] + o[3]) / 2 - tabouret.y()) < 0.7))
        if meilleur is None or pen < meilleur[0] - 1e-9:
            meilleur = (pen, lx, ly)
        if pen == 0:
            break
    return QgsPointXY(meilleur[1], meilleur[2])


def _dans_l_axe(culotte, tabouret, ancrage):
    """L'ancrage est-il encore au-delà du tabouret, sur l'axe du branchement ?"""
    ux, uy = tabouret.x() - culotte.x(), tabouret.y() - culotte.y()
    n = (ux * ux + uy * uy) ** 0.5
    if n < 1e-6:
        return True   # pas d'axe : rien à recaler
    vx, vy = ancrage[0] - tabouret.x(), ancrage[1] - tabouret.y()
    ecart = abs(ux * vy - uy * vx) / n
    return ecart <= 0.05 and (ux * vx + uy * vy) / n >= AXE_ECART - 0.05


def recaler_etiquettes_axe(tabourets, branchements, regards, neufs=()):
    """Au retour du terrain (CanaTopo) : remet dans l'axe les étiquettes des
    tabourets que la tablette a déplacés, et y place celles des tabourets
    qu'elle a créés (`neufs` : leurs fid). Une étiquette placée à la main
    (lbl_axe vide) ou automatique d'un tabouret déjà connu ne bouge pas.
    Écrit dans la source (couches hors édition). Rend le nombre d'étiquettes
    posées."""
    from qgis.core import QgsPointXY
    if tabourets is None or branchements is None or tabourets.isEditable():
        return 0
    axes = []   # (culotte, tabouret) de chaque branchement
    for f in branchements.getFeatures():
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        sommets = [QgsPointXY(p) for p in g.vertices()]
        axes.append((sommets[0], sommets[-1]))

    def nombre(f, champ):
        try:
            return float(f[champ])
        except (KeyError, TypeError, ValueError):
            return None

    neufs, a_poser = set(neufs), []
    a_champ_axe = tabourets.fields().indexFromName(LBL_AXE) >= 0
    for f in tabourets.getFeatures():
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        pt = QgsPointXY(g.asPoint())
        culottes = [c for c, t in axes if t.distance(pt) <= 0.05]
        if not culottes:
            continue
        x, y = nombre(f, LBL_X), nombre(f, LBL_Y)
        if x is None or y is None:
            if f.id() in neufs:
                a_poser.append((f.id(), culottes[0], pt))
        elif a_champ_axe and nombre(f, LBL_AXE) == 1 and not any(
                _dans_l_axe(c, pt, (x, y)) for c in culottes):
            a_poser.append((f.id(), culottes[0], pt))
    if not a_poser:
        return 0

    ensure_etiquette_axe(tabourets)
    champs = tabourets.fields()
    ix, iy, ia = (champs.indexFromName(c) for c in (LBL_X, LBL_Y, LBL_AXE))
    if min(ix, iy, ia) < 0:
        return 0
    source = tabourets.dataProvider()
    # Anciennes places libérées d'abord : elles ne doivent gêner personne.
    source.changeAttributeValues({fid: {ix: None, iy: None, ia: None} for fid, _c, _t in a_poser})
    poses = 0
    for fid, culotte, pt in a_poser:
        pos = position_etiquette_axe(tabourets, regards, culotte, pt)
        if pos is not None and source.changeAttributeValues(
                {fid: {ix: pos.x(), iy: pos.y(), ia: 1}}):
            poses += 1
    tabourets.triggerRepaint()
    return poses


#: Écart maximal d'une étiquette de point à son ouvrage, en unités carte,
#: quand les positions proches sont occupées.
LABEL_DISTANCE_MAX_MAP_UNITS = 8.0


def _distance_max(pal):
    try:
        ps = pal.pointSettings()
        ps.setMaximumDistance(max(LABEL_DISTANCE_MAX_MAP_UNITS, pal.dist))
        ps.setMaximumDistanceUnit(pal.distUnits)
        pal.setPointSettings(ps)
        placement = pal.placementSettings()
        # L'ordre des positions prime (côté libre d'abord), la distance
        # départage ensuite.
        placement.setPrioritization(Qgis.LabelPrioritization.PreferPositionOrdering)
        pal.setPlacementSettings(placement)
    except AttributeError as _err:
        # QGIS < 3.38 : pas de distance maximale, placement à distance fixe.
        errlog.ignored(_err, "etiquettes._distance_max")


def _make_point_labeling(reseau, role, expression, size=LABEL_SIZE_MAP_UNITS,
                         unit=Qgis.RenderUnit.MapUnits,
                         padding=LABEL_PADDING_MAP_UNITS,
                         min_scale=LABEL_MIN_SCALE,
                         offset=None):
    """Étiquetage des ouvrages ponctuels : pavé blanc encadré, décalé du
    symbole et relié à lui par une ligne de rappel.

    Le pavé est écarté de LABEL_OFFSET_MAP_UNITS : posé sur le symbole, il
    masquerait l'ouvrage, qui est le repère principal du plan. Le décalage
    rend le connecteur indispensable pour savoir à quel ouvrage l'étiquette
    se rapporte quand plusieurs regards sont proches.
    """
    pal = QgsPalLayerSettings()
    pal.enabled = True
    pal.isExpression = True
    pal.fieldName = expression
    pal.placement = Qgis.LabelPlacement.AroundPoint
    # Lu à l'appel et non figé en valeur par défaut, pour que la constante
    # reste ajustable sans réimporter le module.
    pal.dist = LABEL_OFFSET_MAP_UNITS if offset is None else offset
    pal.distUnits = Qgis.RenderUnit.MapUnits

    pc = QgsPropertyCollection()
    pc.setProperty(QgsPalLayerSettings.Property.Show,
                   QgsProperty.fromExpression(f'coalesce("{LBL_VISIBLE}", 1)'
                                              + _filtre_affichage(reseau, role)))
    pc.setProperty(QgsPalLayerSettings.Property.PositionX, QgsProperty.fromField(LBL_X))
    pc.setProperty(QgsPalLayerSettings.Property.PositionY, QgsProperty.fromField(LBL_Y))
    pc.setProperty(QgsPalLayerSettings.Property.Hali, QgsProperty.fromValue('Center'))
    pc.setProperty(QgsPalLayerSettings.Property.Vali, QgsProperty.fromValue('Half'))
    # Positions ordonnées autour du point, et distance maximale : quand les
    # places proches sont prises, l'étiquette s'écarte et son connecteur
    # s'allonge, au lieu de disparaître (QGIS 3.38+).
    pal.placement = Qgis.LabelPlacement.OrderedPositionsAroundPoint
    if _a_etiquette_axe(reseau, role):
        # Étiquette posée dans l'axe du branchement : ancrage par le coin ou
        # le bord qui regarde le tabouret (lbl_axe = 1), centre sinon.
        pc.setProperty(QgsPalLayerSettings.Property.Hali,
                       QgsProperty.fromExpression(_expr_hali_axe()))
        pc.setProperty(QgsPalLayerSettings.Property.Vali,
                       QgsProperty.fromExpression(_expr_vali_axe()))
    if reseau == 'AEP' and role == 'tabouret':
        # Compteur : du côté opposé à la conduite, lu dans l'orientation
        # du branchement (28/09/2026).
        pc.setProperty(QgsPalLayerSettings.Property.PredefinedPositionOrder,
                       QgsProperty.fromExpression(_expr_ordre_cote_libre()))
    pal.setDataDefinedProperties(pc)
    _distance_max(pal)

    fmt = QgsTextFormat()
    fmt.setFont(QFont('Arial', 9))
    fmt.setSizeUnit(unit)
    fmt.setSize(size)
    fmt.setColor(_TEXT_COLORS.get(reseau, QColor(0, 0, 0)))

    bg = QgsTextBackgroundSettings()
    bg.setEnabled(True)
    bg.setType(QgsTextBackgroundSettings.ShapeType.ShapeRectangle)
    bg.setFillColor(QColor(255, 255, 255, 191))
    bg.setStrokeColor(QColor(80, 80, 80, 255))
    bg.setStrokeWidth(0.3)
    bg.setSizeType(QgsTextBackgroundSettings.SizeType.SizeBuffer)
    bg.setSizeUnit(unit)
    bg.setSize(QSizeF(padding, padding))
    fmt.setBackground(bg)
    pal.setFormat(fmt)

    try:
        # min_length_mm=0 : le connecteur est tracé quel que soit le zoom.
        pal.setCallout(_make_callout(dashed=False, min_length_mm=0.0))
    except Exception as _err:
        errlog.ignored(_err, "etiquettes._make_point_labeling:462")

    _apply_placement_policy(pal, role, min_scale)
    return QgsVectorLayerSimpleLabeling(pal)


def remembered_size():
    """Dernière taille d'étiquette choisie par l'utilisateur, en (valeur, unité).

    Lue dans QSettings, où la pose le dialogue « Taille des étiquettes ».
    Sans elle, reconstruire un étiquetage rebasculerait le plan sur la taille
    par défaut (2 m, soit un dimensionnement pour le 1:800) et ruinerait le
    réglage d'un plan monté au 1:200 ou au 1:250.
    """
    s = QSettings()
    mode = s.value("CanaPlan/label_size_mode", "map_units")
    raw  = s.value("CanaPlan/label_size_value", None)
    unit = (Qgis.RenderUnit.Points if mode == 'points'
            else Qgis.RenderUnit.MapUnits)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return LABEL_SIZE_MAP_UNITS, Qgis.RenderUnit.MapUnits
    if value <= 0:
        return LABEL_SIZE_MAP_UNITS, Qgis.RenderUnit.MapUnits
    return value, unit


def apply_etiquettes(layer, role, reseau=None, size=None, unit=None,
                     min_scale=None):
    """Active les étiquettes sur la couche selon son rôle (point ou ligne).

    reseau      : 'EU' → texte rouge, 'EP' → texte bleu (None = noir)
    size / unit : None → dernière taille choisie par l'utilisateur.
    min_scale   : None → seuil déduit de la taille (voir default_min_scale).
    """
    _ensure_label_fields(layer, role)
    if _a_etiquette_axe(reseau, role):
        ensure_champ_axe(layer)
    _reset_label_visibility(layer)

    if size is None or unit is None:
        size, unit = remembered_size()
    if min_scale is None:
        min_scale = default_min_scale(size, unit)
    padding = size * (LABEL_PADDING_MAP_UNITS / LABEL_SIZE_MAP_UNITS)

    if role in _LINE_ROLES:
        # Rule-based : auto curviligne tant que l'étiquette n'a pas été
        # déplacée, épinglée et orientée dès qu'elle l'a été.
        piq = None
        if _a_piquages(reseau, role):
            ensure_champ_piquage(layer)
            piq = _expression('piquage', reseau)
        labeling = _make_line_labeling(reseau, role, _expression(role, reseau),
                                       size, unit, min_scale, piq)
    else:
        labeling = _make_point_labeling(reseau, role, _expression(role, reseau),
                                        size, unit, padding, min_scale)

    layer.setLabeling(labeling)
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()


def remove_etiquettes(layer):
    """Désactive les étiquettes sur la couche."""
    layer.setLabelsEnabled(False)
    layer.triggerRepaint()


def _clear_legacy_engine_flag():
    """Retire le flag UseAllLabels posé par les versions <= 1.3 du plugin.

    C'était un réglage de projet : il forçait aussi les étiquettes des fonds
    BAN, noms de rue et PCI. Il est remplacé par displayAll, posé couche par
    couche. Sans ce nettoyage, un projet enregistré avant garderait ses fonds
    saturés d'étiquettes sans que rien dans l'interface ne l'explique.
    """
    if _LabelEngineSettings is None:
        return
    try:
        project  = QgsProject.instance()
        settings = project.labelingEngineSettings()
        if not settings.testFlag(_LabelEngineSettings.UseAllLabels):
            return
        settings.setFlag(_LabelEngineSettings.UseAllLabels, False)
        project.setLabelingEngineSettings(settings)
    except Exception as _err:
        errlog.ignored(_err, "etiquettes._clear_legacy_engine_flag:545")


def _mutate_pal(labeling, func, sauf_piquage=False):
    """Renvoie un nouveau labeling où func(pal) a été appliqué à chaque règle.

    sauf_piquage : laisse intacte la règle des piquages (voir _regle_piquage).

    Rien n'est modifié en place : Rule.settings() rend le pointeur interne de
    la règle, donc le muter puis le réinjecter par setSettings() ferait
    détruire l'objet qu'on vient de passer. On repart d'une copie et on
    reconstruit les règles.
    """
    if isinstance(labeling, QgsRuleBasedLabeling):
        root = QgsRuleBasedLabeling.Rule(None)
        for rule in labeling.rootRule().children():
            src = rule.settings()
            if src is None:
                continue
            pal = QgsPalLayerSettings(src)
            # Les piquages ont leur propre famille d'affichage : masquer les
            # branchements ne doit pas les éteindre (ni l'inverse).
            if not (sauf_piquage and _est_regle_piquage(pal)):
                func(pal)
            new_rule = QgsRuleBasedLabeling.Rule(pal)
            new_rule.setFilterExpression(rule.filterExpression())
            new_rule.setDescription(rule.description())
            root.appendChild(new_rule)
        return QgsRuleBasedLabeling(root)

    pal = QgsPalLayerSettings(labeling.settings())
    func(pal)
    return QgsVectorLayerSimpleLabeling(pal)


def set_force_all_labels(enabled: bool, canvas=None, plugin=None):
    """Active ou désactive l'affichage forcé des étiquettes DU PLUGIN.

    Quand activé : aucune étiquette EU/EP n'est supprimée par le moteur —
    elle est décalée pour minimiser les chevauchements.

    Contrairement aux versions précédentes, les fonds de plan (BAN, noms de
    rue, PCI) ne sont pas concernés : le réglage est posé couche par couche
    via displayAll, et non sur le moteur de rendu du projet.
    """
    try:
        QgsProject.instance().writeEntry(_FORCE_SCOPE, _FORCE_KEY, bool(enabled))
    except Exception as _err:
        errlog.ignored(_err, "etiquettes.set_force_all_labels:588")
    _clear_legacy_engine_flag()

    if plugin is not None:
        def _set(pal):
            pal.displayAll = bool(enabled)
        for reseau in _reseaux(plugin):
            for layer in plugin._get_couches(reseau).values():
                labeling = layer.labeling()
                if labeling is None:
                    continue
                layer.setLabeling(_mutate_pal(labeling, _set))
                layer.triggerRepaint()

    if canvas is not None:
        canvas.refresh()


def get_label_min_scale(plugin):
    """Seuil d'échelle courant, lu sur la première couche étiquetée (0 = aucun)."""
    for reseau in _reseaux(plugin):
        for layer in plugin._get_couches(reseau).values():
            pal = pal_settings(layer.labeling())
            if pal is None:
                continue
            return int(pal.minimumScale) if pal.scaleVisibility else 0
    # Aucune couche étiquetée : proposer le seuil déduit de la taille
    # mémorisée plutôt qu'un plafond arbitraire.
    return default_min_scale(*remembered_size())


def definir_visibilite(layer, role, visible):
    """Affiche ou masque les étiquettes d'une couche du réseau.

    Points : l'étiquetage est simplement activé ou coupé.
    Lignes : l'étiquetage reste actif, seul le texte est masqué
    (drawLabels) — la couche garde son rôle d'obstacle et les étiquettes
    des ouvrages continuent d'éviter les conduites. Une couche dont
    l'étiquetage est coupé n'est plus un obstacle pour QGIS.
    """
    if layer is None:
        return
    if role in _LINE_ROLES and layer.labeling() is not None:
        def _texte(pal, v=bool(visible)):
            pal.drawLabels = v
        layer.setLabeling(_mutate_pal(layer.labeling(), _texte,
                                      sauf_piquage=True))
        layer.setLabelsEnabled(True)
    else:
        layer.setLabelsEnabled(bool(visible))
    layer.triggerRepaint()


def etiquettes_visibles(layer):
    """Vrai si les étiquettes de la couche sont affichées (pas seulement
    actives : une ligne masquée garde un étiquetage « obstacle seul »)."""
    if layer is None or not layer.labelsEnabled():
        return False
    pal = pal_settings(layer.labeling())
    return pal is None or bool(pal.drawLabels)


def definir_visibilite_piquages(reseau, visible):
    """Affiche ou masque la famille « Piquages » d'un réseau gravitaire.
    Variable de projet lue par le filtre d'affichage de la règle : rien à
    reconstruire, donc rien que les rebâtissages d'étiquetage puissent défaire."""
    from qgis.core import QgsExpressionContextUtils, QgsProject
    QgsExpressionContextUtils.setProjectVariable(
        QgsProject.instance(), _var_piquages(reseau), 1 if visible else 0)


def apply_label_display_prefs(plugin, visibility, robinets=None, regards_compteur=None):
    """Applique la visibilité des étiquettes par réseau et par rôle.

    visibility : {reseau: {role: bool}}  — True = étiquettes activées ;
                 en AEP, 'tabouret' = toute la couche des compteurs
                 (regards compteurs et extrémités libres)
    robinets   : étiquettes des robinets de branchement AEP (None = inchangé)
    regards_compteur : ignoré, gardé pour les .bet et scripts existants.
                 Les regards de comptage avaient leur propre case, et la case
                 « Compteurs » ne visait que les extrémités libres : décocher
                 « Compteurs » laissait les compteurs RC affichés. Une seule
                 case commande désormais toute la couche.
    """
    from qgis.core import QgsExpressionContextUtils, QgsProject
    if robinets is not None:
        set_etiquettes_robinets(plugin, robinets)
    reseaux = _reseaux(plugin)
    if 'AEP' in reseaux:
        cpt = visibility.get('AEP', {}).get('tabouret', True)
        projet = QgsProject.instance()
        # Les deux filtres suivent la case unique : un .bet ancien qui avait
        # masqué un seul des deux types retrouve un état cohérent.
        QgsExpressionContextUtils.setProjectVariable(projet, VAR_ETIQ_COMPTEURS, 1 if cpt else 0)
        QgsExpressionContextUtils.setProjectVariable(projet, VAR_ETIQ_REGARDS_CPT, 1 if cpt else 0)
        _maj_filtre(plugin._get_couches('AEP').get('tabouret'), 'AEP', 'tabouret')
    for reseau in reseaux:
        couches = plugin._get_couches(reseau)
        for role, layer in couches.items():
            enabled = visibility.get(reseau, {}).get(role, True)
            definir_visibilite(layer, role, enabled)
        # Clé absente (script, .bet ancien) : l'état courant est conservé.
        if reseau in ('EU', 'EP') and 'piquage' in visibility.get(reseau, {}):
            definir_visibilite_piquages(reseau, visibility[reseau]['piquage'])
        layer_br = couches.get('branchement')
        if layer_br is not None and reseau in ('EU', 'EP'):
            layer_br.triggerRepaint()


def get_label_display_prefs(plugin):
    """Lit l'état courant des étiquettes, retourne {reseau: {role: bool}}."""
    prefs = {}
    for reseau in _reseaux(plugin):
        couches = plugin._get_couches(reseau)
        prefs[reseau] = {role: etiquettes_visibles(layer)
                         for role, layer in couches.items()}
        if reseau == 'AEP' and 'tabouret' in prefs[reseau]:
            prefs[reseau]['tabouret'] = prefs[reseau]['tabouret'] and _variable_active(VAR_ETIQ_COMPTEURS)
        if reseau in ('EU', 'EP'):
            prefs[reseau]['piquage'] = _variable_active(_var_piquages(reseau))
    return prefs


def apply_label_size_all(plugin, mode, value, min_scale=None):
    """Applique la taille d'étiquette à toutes les couches EU et EP.

    mode      : 'points'    → taille fixe écran (Qgis.RenderUnit.Points)
                'map_units' → taille en mètres  (Qgis.RenderUnit.MapUnits)
    value     : float — taille dans l'unité correspondante
    min_scale : dénominateur du seuil de dézoom, 0 pour aucun seuil.
                None → conserve le seuil déjà en place sur la couche.
    """
    unit = (Qgis.RenderUnit.Points
            if mode == 'points'
            else Qgis.RenderUnit.MapUnits)

    # Padding proportionnel (ratio identique à l'original)
    ratio_padding = LABEL_PADDING_MAP_UNITS / LABEL_SIZE_MAP_UNITS
    padding = value * ratio_padding

    for reseau in _reseaux(plugin):
        couches = plugin._get_couches(reseau)
        for role, layer in couches.items():
            labeling = layer.labeling()
            if labeling is None:
                continue

            # Lignes : rule-based → reconstruire avec la nouvelle taille
            if role in _LINE_ROLES or isinstance(labeling, QgsRuleBasedLabeling):
                # Les règles filtrent sur lbl_x : sur une couche étiquetée par
                # une version antérieure du plugin (branchements sans champs
                # de position), le filtre ne trouverait aucun objet.
                _ensure_label_fields(layer, role)
                cur = _line_current_settings(labeling)
                expression = cur[0] if cur else _expression(role, reseau)
                scale = min_scale if min_scale is not None else (
                    cur[3] if cur else LABEL_MIN_SCALE)
                # La reconstruction repart de règles visibles : sans relever
                # l'état avant, changer la taille réaffichait les étiquettes
                # masquées (branchements EU/EP après `habiller`).
                visibles = etiquettes_visibles(layer)
                piq = None
                if _a_piquages(reseau, role):
                    ensure_champ_piquage(layer)
                    piq = _piquage_courant(labeling) or _expression('piquage', reseau)
                layer.setLabeling(
                    _make_line_labeling(reseau, role, expression, value, unit,
                                        scale, piq))
                if not visibles:
                    definir_visibilite(layer, role, False)
                layer.triggerRepaint()
                continue

            pal = labeling.settings()
            fmt = pal.format()
            fmt.setSize(value)
            fmt.setSizeUnit(unit)

            if role in _POINT_ROLES:
                bg = fmt.background()
                bg.setSize(QSizeF(padding, padding))
                bg.setSizeUnit(unit)
                fmt.setBackground(bg)

            pal.setFormat(fmt)
            if min_scale is not None:
                if min_scale:
                    pal.scaleVisibility = True
                    pal.minimumScale = float(min_scale)
                    pal.maximumScale = 0.0
                else:
                    pal.scaleVisibility = False
            layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
            layer.triggerRepaint()


# Fragments d'expression par champ — (clé, fragment QGIS)
_FRAGMENTS = {
    'nom':         "coalesce(\"nom\", '-')",
    'tn':          "'TN   : ' || coalesce(format_number(\"tn\", 3), '-') || ' m'",
    'fe_radier':   "'FE rad.: ' || coalesce(format_number(\"fe_radier\", 3), '-') || ' m'",
    'fe_entree':   "'FE ent.: ' || coalesce(format_number(\"fe_entree\", 3), '-') || ' m'",
    'profondeur':  "'P      : ' || coalesce(format_number(\"profondeur\", 2), '-') || ' m'",
    'materiau':    "coalesce(\"materiau\", '-')",
    'diametre':    "coalesce(format_number(\"diametre\", 0), '-') || ' mm'",
    'longueur':    "coalesce(format_number(\"longueur\", 1), '-') || ' m'",
    'pente':       "coalesce(format_number(\"pente\", 1), '-') || '%'",
    'cote_piquage':"'Cote piq.: ' || coalesce(format_number(\"cote_piquage\", 3), '-') || ' m'",
}

# Ordre canonique des champs par rôle
_ROLE_FIELD_ORDER = {
    'regard':      ['nom', 'tn', 'fe_radier', 'profondeur'],
    'tabouret':    ['nom', 'tn', 'fe_entree', 'profondeur'],
    'conduite':    ['materiau', 'diametre', 'longueur', 'pente'],
    'branchement': ['materiau', 'diametre', 'longueur', 'pente', 'cote_piquage'],
}

# Séparateur entre champs selon le type
_SEP = {
    'regard':      "'\n'",
    'tabouret':    "'\n'",
    'conduite':    "' | '",
    'branchement': "' | '",
}


def _fragment_type_aep(role):
    """Libellé traduit de la classe AEP (« Vanne », « Regard compteur »…).

    Les codes sont normatifs et stockés tels quels : l'expression les traduit
    au rendu par une table de correspondance construite dans la langue
    courante (le CASE de QGIS n'a pas de forme « CASE champ WHEN valeur »).
    Un code inconnu s'affiche brut plutôt que de disparaître.
    """
    from ..tools import reseaux as R
    if role == 'regard':
        codes, defaut = list(R.AEP_NOEUD_TYPES), R.AEP_NOEUD_TYPE_DEFAUT
    else:
        codes, defaut = list(R.AEP_TERMINAL_TYPES), R.AEP_TERMINAL_TYPE_DEFAUT
    quote = lambda s: "'" + str(s).replace("'", "''") + "'"   # noqa: E731
    table = ", ".join(f"{quote(c)}, {quote(R.libelle_type(c))}" for c in codes)
    code = f"coalesce(\"type\", {quote(defaut)})"
    return f"coalesce(map_get(map({table}), {code}), {code})"


def build_expression(role, active_fields=None, reseau=None):
    """Construit l'expression QGIS pour les étiquettes du rôle donné.

    active_fields : dict {field: bool} ou None (→ tous actifs)
    reseau        : 'AEP' ajoute en tête la classe de l'ouvrage (nœud ou
                    compteur), sauf si le champ 'type' est décoché.
    """
    if role == 'piquage':
        return _expression_piquage(active_fields)
    order = _ROLE_FIELD_ORDER.get(role, [])
    parts = []
    if (reseau == 'AEP' and role in ('regard', 'tabouret')
            and (active_fields is None or active_fields.get('type', True))):
        # Classe et nom sur la même ligne : « Vanne V01 ».
        if active_fields is None or active_fields.get('nom', True):
            parts.append(f"trim(concat({_fragment_type_aep(role)}, ' ', "
                         "coalesce(\"nom\", '')))")
            order = [f for f in order if f != 'nom']
        else:
            parts.append(_fragment_type_aep(role))
    if reseau == 'AEP' and role in ('conduite', 'branchement'):
        # Réseau sous pression : ni pente ni cote de piquage (toujours NULL,
        # l'étiquette affichait « -% »).
        order = [f for f in order if f not in ('pente', 'cote_piquage')]
    for f in order:
        if active_fields is None or active_fields.get(f, True):
            frag = _FRAGMENTS.get(f)
            if frag:
                parts.append(frag)

    if not parts:
        return "''"

    sep = _SEP.get(role, "' | '")
    joined = (', ' + sep + ', ').join(parts)
    return f"concat({joined})"


def _expression_piquage(active_fields=None):
    """« P01 » et, en option, « P01 — Z 98,45 ». Par défaut le numéro seul :
    la cote figure déjà sur l'étiquette du branchement."""
    avec_num = True if active_fields is None else active_fields.get('numero', True)
    avec_cote = False if active_fields is None else active_fields.get('cote_piquage', False)
    cote = 'format_number("cote_piquage", 2)'
    if avec_num and avec_cote:
        return (f'concat("{CHAMP_PIQUAGE}", if("cote_piquage" IS NULL, \'\', '
                f'concat(\' — Z \', {cote})))')
    if avec_num:
        return f'coalesce("{CHAMP_PIQUAGE}", \'\')'
    if avec_cote:
        return f'if("cote_piquage" IS NULL, \'\', concat(\'Z \', {cote}))'
    return "''"


def _expression(role, reseau=None):
    """Expression par défaut (tous champs actifs)."""
    return build_expression(role, None, reseau)


def sync_labels_after_rename(layer, role, reseau=None):
    """Après un renommage : s'assure que le moteur d'étiquettes est configuré.

    - Crée les champs lbl_* si absents (nouvelles features)
    - Configure apply_etiquettes UNIQUEMENT si la couche n'a jamais été
      labellisée
    - Sinon déclenche un simple repaint : l'expression lit le champ nom, donc
      les nouveaux numéros apparaissent sans rien reconstruire.

    Les positions lbl_x / lbl_y ne sont PAS modifiées. Une couche dont
    l'étiquetage existe déjà n'est jamais reconstruite : le faire
    réappliquerait la taille par défaut et casserait un plan dimensionné
    pour le 1:200 ou le 1:250.

    Les étiquettes sont en revanche rallumées : on renumérote pour lire les
    nouveaux numéros, donc les laisser masquées viderait l'opération de son
    sens. C'est le rallumage qui est voulu, pas la reconstruction — les deux
    étaient auparavant liés dans la même branche.
    """
    _ensure_label_fields(layer, role)
    if layer.labeling() is None:
        apply_etiquettes(layer, role, reseau)   # couche jamais étiquetée
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()


def apply_label_fields(plugin, fields_prefs):
    """Reconstruit les expressions d'étiquettes selon les champs sélectionnés."""
    for reseau in _reseaux(plugin):
        couches = plugin._get_couches(reseau)
        for role, layer in couches.items():
            labeling = layer.labeling()
            if labeling is None:
                continue
            expression = build_expression(role, fields_prefs.get(role), reseau)

            # Lignes : rule-based → reconstruire avec la taille courante
            if role in _LINE_ROLES or isinstance(labeling, QgsRuleBasedLabeling):
                _ensure_label_fields(layer, role)
                cur = _line_current_settings(labeling)
                size  = cur[1] if cur else LABEL_SIZE_MAP_UNITS
                unit  = cur[2] if cur else Qgis.RenderUnit.MapUnits
                scale = cur[3] if cur else LABEL_MIN_SCALE
                # La reconstruction repart de règles visibles : sans relever
                # l'état avant, valider la gestion d'affichage réaffichait
                # les conduites et branchements que l'utilisateur venait de
                # masquer (apply_label_display_prefs passe juste avant).
                visibles = etiquettes_visibles(layer)
                piq = None
                if _a_piquages(reseau, role):
                    ensure_champ_piquage(layer)
                    piq = (build_expression('piquage', fields_prefs.get('piquage'),
                                            reseau)
                           if fields_prefs.get('piquage') is not None
                           else _piquage_courant(labeling)
                           or _expression('piquage', reseau))
                layer.setLabeling(
                    _make_line_labeling(reseau, role, expression, size, unit,
                                        scale, piq))
                if not visibles:
                    definir_visibilite(layer, role, False)
                layer.triggerRepaint()
                continue

            pal = labeling.settings()
            pal.fieldName   = expression
            pal.isExpression = True
            layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
            layer.triggerRepaint()
