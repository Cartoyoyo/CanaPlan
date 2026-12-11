# -*- coding: utf-8 -*-
"""Widgets de configuration rapide (réseau par défaut / cubature / remblai).

Extraits de ConfigDialog pour être réutilisables tels quels dans l'assistant
de création de projet (project_wizard_dialog.py) sans dupliquer l'UI ni la
persistance QgsSettings. ConfigDialog les embarque en onglets ; l'assistant
les embarque en accordéons (QToolBox). Mêmes clés QgsSettings des deux côtés.
"""
from qgis.PyQt.QtCore import Qt, QRectF
from qgis.PyQt.QtWidgets import (
    QWidget, QVBoxLayout, QGroupBox, QFormLayout,
    QComboBox, QSpinBox, QDoubleSpinBox, QCheckBox, QHBoxLayout, QLabel,
    QToolButton, QStyle, QDialog, QTextBrowser, QDialogButtonBox,
)
from qgis.PyQt.QtGui import QFont, QPainter, QColor, QPen, QBrush
from qgis.core import QgsSettings, QgsProject

from ..tools import i18n

from ..tools.stareau_values import materiaux_labels as _materiaux_labels

SKETCHES_PREFIX = "CanaPlan/"
SETTINGS_KEY = SKETCHES_PREFIX + "default"

# Materiaux de conduite : liste partagee avec le Tableau de saisie et l'export
# StaR-Eau (tools/stareau_values.MATERIAUX_CONDUITE). Les materiaux de remblai
# ci-dessous en sont volontairement separes : ils ne sont pas des materiaux de
# canalisation et n'ont rien a faire dans une combo de conduite.
MATERIAUX = [""] + _materiaux_labels()

# Materiaux de remblai et de chaussee : lit de pose, enrobage, remblai,
# chaussees inferieure et superieure. Sans rapport avec les materiaux de
# canalisation ci-dessus, et hors du perimetre de l'export StaR-Eau.
MATERIAUX_REMBLAI = ["", "Sable", "2/6", "0/31.5", "Tout-venant", "Recyclé",
                     "GB (Grave bitume)", "GC (Grave ciment)", "Enrobé"]

# Couleurs des réseaux (mêmes valeurs que main.py:COLORS — EU rouge, EP bleu),
# reprises ici pour la visibilité dans les widgets de configuration/assistant.
NETWORK_COLORS = {'EU': '#E30613', 'EP': '#0033CC', 'AEP': '#00838F'}


def network_group_stylesheet(reseau):
    """Style de cadre coloré (bordure + titre) pour un QGroupBox EU/EP."""
    color = NETWORK_COLORS.get(reseau, '#888888')
    return (
        f"QGroupBox {{ border: 2px solid {color}; border-radius: 4px; "
        f"margin-top: 10px; font-weight: bold; }} "
        f"QGroupBox::title {{ subcontrol-origin: margin; left: 8px; "
        f"padding: 0 4px; color: {color}; }}"
    )


INITIAL_DEFAULTS = {
    "conduite_eu":      (200, "PVC"),
    "conduite_ep":      (315, "PVC"),
    "branchement_eu":   (160, "PVC"),
    "branchement_ep":   (160, "PVC"),
    "conduite_aep":     (110, "Fonte ductile"),
    "branchement_aep":  (32,  "PEHD"),
}


def get_default_params():
    """Retourne un dict {key: {'diametre': int, 'materiau': str}}."""
    s = QgsSettings()
    result = {}
    for key, (diam, mat) in INITIAL_DEFAULTS.items():
        result[key] = {
            "diametre":  s.value(f"{SETTINGS_KEY}/{key}_diametre", diam, int),
            "materiau":  s.value(f"{SETTINGS_KEY}/{key}_materiau", mat, str),
        }
    return result


def _lire_largeur_auto(s, prefixe, cle):
    """Case de largeur automatique d'un réseau. Compatibilité : l'ancienne clé
    unique 'largeur_auto' vaut « les deux à la fois » tant que la nouvelle
    clé n'a pas été enregistrée."""
    if s.contains(f"{prefixe}/{cle}"):
        return s.value(f"{prefixe}/{cle}", False, bool)
    return s.value(f"{prefixe}/largeur_auto", False, bool)


def _lire_ep_blindage(s, prefixe, cle):
    """Épaisseur de blindage d'un bloc (EU/EP ou AEP). Compatibilité :
    l'ancienne clé unique 'ep_blindage' vaut pour les deux blocs tant que la
    nouvelle clé n'a pas été enregistrée (même principe que la case auto)."""
    if s.contains(f"{prefixe}/{cle}"):
        return s.value(f"{prefixe}/{cle}", 0.10, float)
    return s.value(f"{prefixe}/ep_blindage", 0.10, float)


class _LecteurCubature:
    """Lecteur des réglages de cubature : le projet ouvert d'abord, puis les
    réglages du poste (QgsSettings) pour toute clé absente du projet.

    Même interface (value / contains) que QgsSettings, avec les mêmes chemins
    « CanaPlan/cubature/<clé> » : get_cubature_config et les widgets gardent
    leur code (et leurs migrations d'anciennes clés) tel quel. Sans entrée dans
    le projet, il se comporte exactement comme QgsSettings.
    """

    def __init__(self, projet=None, utiliser_projet=True):
        self._s = QgsSettings()
        self._p = cubature_projet(projet) if utiliser_projet else {}

    def contains(self, chemin):
        return chemin.rsplit('/', 1)[-1] in self._p or self._s.contains(chemin)

    def value(self, chemin, defaut=None, type=None):
        cle = chemin.rsplit('/', 1)[-1]
        if cle in self._p:
            return self._p[cle]
        return self._s.value(chemin, defaut, type)


def get_cubature_config():
    """Réglages de cubature : ceux du projet ouvert, complétés par ceux du
    poste (valeurs par défaut des nouveaux projets) pour toute clé absente."""
    s = _LecteurCubature()
    p = "CanaPlan/cubature"
    return {
        'ep_lit_pose': s.value(f"{p}/ep_lit_pose", 0.10, float),
        'largeur_conduite_eu': s.value(f"{p}/larg_cond_eu", 0.80, float),
        'largeur_conduite_ep': s.value(f"{p}/larg_cond_ep", 0.80, float),
        'largeur_branchement_eu': s.value(f"{p}/larg_branch_eu", 0.60, float),
        'largeur_branchement_ep': s.value(f"{p}/larg_branch_ep", 0.60, float),
        'largeur_conduite_aep': s.value(f"{p}/larg_cond_aep", 0.60, float),
        'largeur_branchement_aep': s.value(f"{p}/larg_branch_aep", 0.40, float),
        # Largeur calculée au lieu de la largeur saisie : une case par réseau
        # (fascicule 70-I en EU/EP, 71 en AEP). Désactivées par défaut : les
        # projets existants ne changent pas.
        'largeur_auto_eu_ep': _lire_largeur_auto(s, p, 'largeur_auto_eu_ep'),
        'largeur_auto_aep': _lire_largeur_auto(s, p, 'largeur_auto_aep'),
        # Épaisseur du blindage, par bloc : largeur d'excavation = largeur
        # entre blindages + 2 x cette épaisseur (tranchée blindée seulement)
        'ep_blindage_eu_ep': _lire_ep_blindage(s, p, 'ep_blindage_eu_ep'),
        'ep_blindage_aep': _lire_ep_blindage(s, p, 'ep_blindage_aep'),
        # remblai
        'ep_enrobage': s.value(f"{p}/ep_enrobage", 0.15, float),
        'materiau_lit_pose': s.value(f"{p}/materiau_lit_pose", "Sable", str),
        'materiau_enrobage': s.value(f"{p}/materiau_enrobage", "Sable", str),
        'materiau_remblai': s.value(f"{p}/materiau_remblai", "0/31.5", str),
        'chaussee_inf': s.value(f"{p}/chaussee_inf", False, bool),
        'ep_chaussee_inf': s.value(f"{p}/ep_chaussee_inf", 0.20, float),
        'materiau_chaussee_inf': s.value(f"{p}/materiau_chaussee_inf", "GB (Grave bitume)", str),
        'chaussee_sup': s.value(f"{p}/chaussee_sup", False, bool),
        'ep_chaussee_sup': s.value(f"{p}/ep_chaussee_sup", 0.08, float),
        'materiau_chaussee_sup': s.value(f"{p}/materiau_chaussee_sup", "Enrobé", str),
    }


# Table d'écriture de la cubature : nom lu par get_cubature_config -> (clé de
# stockage sous CanaPlan/cubature/, type). Même correspondance que la lecture
# ci-dessus et que CubatureConfigWidget / RemblaiConfigWidget.save_settings :
# une seule source pour l'API, afin qu'elle écrive là où le plugin lit.
_CUBATURE_ECRITURE = {
    'ep_lit_pose': ('ep_lit_pose', float),
    'largeur_conduite_eu': ('larg_cond_eu', float),
    'largeur_conduite_ep': ('larg_cond_ep', float),
    'largeur_branchement_eu': ('larg_branch_eu', float),
    'largeur_branchement_ep': ('larg_branch_ep', float),
    'largeur_conduite_aep': ('larg_cond_aep', float),
    'largeur_branchement_aep': ('larg_branch_aep', float),
    'largeur_auto_eu_ep': ('largeur_auto_eu_ep', bool),
    'largeur_auto_aep': ('largeur_auto_aep', bool),
    'ep_blindage_eu_ep': ('ep_blindage_eu_ep', float),
    'ep_blindage_aep': ('ep_blindage_aep', float),
    'ep_enrobage': ('ep_enrobage', float),
    'materiau_lit_pose': ('materiau_lit_pose', str),
    'materiau_enrobage': ('materiau_enrobage', str),
    'materiau_remblai': ('materiau_remblai', str),
    'chaussee_inf': ('chaussee_inf', bool),
    'ep_chaussee_inf': ('ep_chaussee_inf', float),
    'materiau_chaussee_inf': ('materiau_chaussee_inf', str),
    'chaussee_sup': ('chaussee_sup', bool),
    'ep_chaussee_sup': ('ep_chaussee_sup', float),
    'materiau_chaussee_sup': ('materiau_chaussee_sup', str),
}
# Anciennes clés uniques : à la lecture, elles valent pour les deux blocs tant
# que la clé du bloc n'est pas enregistrée. À l'écriture, on pose donc les deux
# clés de bloc (même effet, visible dans get_cubature_config).
_CUBATURE_ANCIENNES = {
    'largeur_auto': ('largeur_auto_eu_ep', 'largeur_auto_aep'),
    'ep_blindage': ('ep_blindage_eu_ep', 'ep_blindage_aep'),
}


# ── Réglages de cubature PAR PROJET ─────────────────────────────────────────
# Le projet ouvert (QgsProject) est la source de vérité en cours de session ;
# les réglages du poste (QgsSettings) restent les valeurs par défaut des
# nouveaux projets. Les entrées du projet sont vidées par QgsProject.clear()
# (fermeture, nouveau projet) : rien ne fuit d'un projet à l'autre. Le .bet
# les emporte dans son bloc "cubature" (tools/projet_bet.py).
_SCOPE_CUBATURE = "CanaPlan_cubature"
_TYPES_STOCK = {stock: typ for stock, typ in _CUBATURE_ECRITURE.values()}


def cubature_projet(projet=None):
    """Réglages de cubature enregistrés dans le projet : {clé de stockage:
    valeur typée}. Vide si le projet n'a aucun réglage propre."""
    projet = projet or QgsProject.instance()
    presentes = set(projet.entryList(_SCOPE_CUBATURE, ""))
    sortie = {}
    for stock, typ in _TYPES_STOCK.items():
        if stock not in presentes:
            continue
        if typ is bool:
            val, ok = projet.readBoolEntry(_SCOPE_CUBATURE, stock, False)
        elif typ is float:
            val, ok = projet.readDoubleEntry(_SCOPE_CUBATURE, stock, 0.0)
        else:
            val, ok = projet.readEntry(_SCOPE_CUBATURE, stock, "")
        if ok:
            sortie[stock] = val
    return sortie


def cubature_source(projet=None):
    """'projet' si le projet ouvert a ses propres réglages de cubature,
    sinon 'poste' (réglages du poste, comme avant les réglages par projet)."""
    return 'projet' if cubature_projet(projet) else 'poste'


def ecrire_cubature_projet(valeurs, projet=None):
    """Écrit dans le projet des valeurs DÉJÀ typées, par clé de stockage.
    QgsProject.writeEntry marque le projet comme modifié."""
    projet = projet or QgsProject.instance()
    for stock, val in valeurs.items():
        typ = _TYPES_STOCK[stock]
        if typ is bool:
            projet.writeEntryBool(_SCOPE_CUBATURE, stock, bool(val))
        elif typ is float:
            projet.writeEntryDouble(_SCOPE_CUBATURE, stock, float(val))
        else:
            projet.writeEntry(_SCOPE_CUBATURE, stock, str(val))


def vider_cubature_projet(projet=None):
    """Retire les réglages de cubature du projet : les réglages du poste
    s'appliquent de nouveau."""
    projet = projet or QgsProject.instance()
    for stock in list(projet.entryList(_SCOPE_CUBATURE, "")):
        projet.removeEntry(_SCOPE_CUBATURE, stock)


def _ecrire_poste(valeurs):
    """Écrit des valeurs typées dans les réglages du poste (défauts)."""
    s = QgsSettings()
    for stock, val in valeurs.items():
        s.setValue(f"CanaPlan/cubature/{stock}", val)
    s.sync()


def bloc_cubature_projet(projet=None):
    """Bloc « cubature » du .bet : TOUTES les clés (valeurs effectives, projet
    complété par le poste) si le projet a des réglages propres, sinon None.
    Figer l'ensemble rend le projet reproductible sur un autre poste ; sans
    réglage propre, un projet reste « selon le poste » comme avant."""
    if not cubature_projet(projet):
        return None
    cfg = get_cubature_config()
    return {stock: cfg[nom] for nom, (stock, _typ) in _CUBATURE_ECRITURE.items()}


def charger_bloc_cubature(bloc, projet=None):
    """Remplace les réglages du projet par ceux du bloc « cubature » d'un .bet.

    Toujours vidés d'abord (l'ouverture d'un .bet ne passe pas par
    QgsProject.clear : sans cela, les réglages du projet précédent fuiraient
    dans un .bet sans bloc). Clé inconnue ou valeur invalide : ignorée.
    Retourne le nombre de réglages chargés."""
    vider_cubature_projet(projet)
    if not isinstance(bloc, dict):
        return 0
    valides = {}
    for stock, val in bloc.items():
        if stock not in _TYPES_STOCK:
            continue
        try:
            valides[stock] = _convertir_cubature(stock, val, _TYPES_STOCK[stock])
        except ValueError:
            continue
    ecrire_cubature_projet(valides, projet)
    return len(valides)


def ecrire_cubature_config(valeurs, defaut_poste=False):
    """Enregistre des réglages de cubature là où get_cubature_config les lit :
    dans le projet ouvert ; avec defaut_poste=True, aussi dans les réglages du
    poste (valeurs par défaut des nouveaux projets).

    Accepte les noms de get_cubature_config (largeur_conduite_eu...), les clés
    de stockage courtes (larg_cond_eu...) et les anciennes clés largeur_auto /
    ep_blindage. Valide tout avant d'écrire (rien n'est écrit si une clé ou une
    valeur est refusée) ; lève ValueError avec un message clair.
    """
    par_stockage = {stock: (nom, typ)
                    for nom, (stock, typ) in _CUBATURE_ECRITURE.items()}
    a_ecrire = {}
    for cle, val in valeurs.items():
        if cle in _CUBATURE_ECRITURE:
            stock, typ = _CUBATURE_ECRITURE[cle]
            cibles = [(stock, typ)]
        elif cle in par_stockage:
            cibles = [(cle, par_stockage[cle][1])]
        elif cle in _CUBATURE_ANCIENNES:
            cibles = [(_CUBATURE_ECRITURE[n][0], _CUBATURE_ECRITURE[n][1])
                      for n in _CUBATURE_ANCIENNES[cle]]
        else:
            raise ValueError(i18n.tr(
                'api_cubature_cle_inconnue', nom=cle,
                attendues=", ".join(list(_CUBATURE_ECRITURE)
                                    + list(_CUBATURE_ANCIENNES))))
        for stock, typ in cibles:
            a_ecrire[stock] = _convertir_cubature(cle, val, typ)
    ecrire_cubature_projet(a_ecrire)
    if defaut_poste:
        _ecrire_poste(a_ecrire)


def _convertir_cubature(cle, val, typ):
    """Valeur typée pour la clé, ou ValueError (un texte ne devient pas un
    booléen par bool('False') ; une épaisseur ou une largeur n'est pas < 0)."""
    attendu = {float: "float >= 0", bool: "True/False",
               str: "str"}[typ]
    try:
        if typ is bool:
            if not isinstance(val, (bool, int)) or val not in (0, 1):
                raise ValueError(val)
            return bool(val)
        if typ is str:
            if not isinstance(val, str) or not val.strip():
                raise ValueError(val)
            return val
        if isinstance(val, bool):
            raise ValueError(val)
        val = float(val)
        if val != val or val < 0:
            raise ValueError(val)
        return val
    except (TypeError, ValueError):
        raise ValueError(i18n.tr('api_cubature_valeur_invalide', nom=cle,
                                 val=val, attendu=attendu)) from None


class TrenchSchemaWidget(QWidget):
    """Widget de dessin dynamique pour la coupe de la tranchée."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(250)
        self.setMinimumWidth(350)
        self.data = {
            'mat_lit': '', 'mat_enr': '', 'mat_rem': '',
            'mat_ci': '', 'mat_cs': '',
            'show_inf': False, 'show_sup': False,
            'ep_enr': ''
        }

    def update_schema(self, data):
        self.data = data
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()

        margin_x = 20
        margin_y = 10
        draw_w = w - 2 * margin_x
        draw_h = h - 2 * margin_y

        weights = []
        if self.data.get('show_sup'):
            weights.append(('cs', 1.2, i18n.tr('ct_couche_chaussee_sup'),
                            self.data.get('ep_cs', ''), self.data.get('mat_cs', '')))
        if self.data.get('show_inf'):
            weights.append(('ci', 1.5, i18n.tr('ct_couche_chaussee_inf'),
                            self.data.get('ep_ci', ''), self.data.get('mat_ci', '')))

        weights.append(('rem', 2.5, i18n.tr('ct_couche_remblai'),
                        i18n.tr('qc_variable'), self.data.get('mat_rem', '')))
        weights.append(('enr', 3, i18n.tr('qc_zone_enrobage'),
                        self.data.get('ep_enr', ''), self.data.get('mat_enr', '')))
        weights.append(('lit', 1.2, i18n.tr('ct_couche_lit_pose'),
                        self.data.get('ep_lit', ''), self.data.get('mat_lit', '')))

        total_weight = sum(weight for _, weight, _, _, _ in weights)
        if total_weight == 0:
            return

        current_y = margin_y

        def get_color(mat):
            mat_lower = mat.lower() if mat else ""
            if 'sable' in mat_lower: return QColor(245, 235, 175)
            if '2/6' in mat_lower: return QColor(210, 210, 210)
            if '0/31.5' in mat_lower or 'tout-venant' in mat_lower: return QColor(175, 175, 175)
            if 'recycl' in mat_lower: return QColor(168, 187, 163)
            if 'gb' in mat_lower or 'bitume' in mat_lower: return QColor(100, 100, 100)
            if 'gc' in mat_lower or 'ciment' in mat_lower: return QColor(180, 180, 185)
            if 'enrobé' in mat_lower: return QColor(50, 50, 50)
            return QColor(220, 220, 220)

        original_font = painter.font()

        for layer_id, weight, label, ep_str, mat in weights:
            layer_h = (weight / total_weight) * draw_h
            rect = QRectF(margin_x, current_y, draw_w, layer_h)

            color = get_color(mat)
            painter.setBrush(QBrush(color))
            painter.setPen(QPen(Qt.GlobalColor.black, 1))
            painter.drawRect(rect)

            lum = color.red() * 0.299 + color.green() * 0.587 + color.blue() * 0.114
            text_color = Qt.GlobalColor.black if lum > 128 else Qt.GlobalColor.white

            if layer_id == 'enr':
                diam = min(layer_h * 0.55, draw_w * 0.3)
                radius = diam / 2
                cx = margin_x + draw_w / 2
                cy = current_y + layer_h - radius

                painter.setBrush(QBrush(QColor(255, 255, 255)))
                painter.setPen(QPen(Qt.GlobalColor.black, 2))
                painter.drawEllipse(int(cx - radius), int(cy - radius), int(radius * 2), int(radius * 2))

                dim_x = cx
                painter.setPen(QPen(text_color, 1, Qt.PenStyle.DashLine))
                painter.drawLine(int(dim_x), int(cy - radius), int(margin_x + draw_w - 10), int(cy - radius))

                arrow_x = margin_x + draw_w - 25
                painter.setPen(QPen(text_color, 1, Qt.PenStyle.SolidLine))
                painter.drawLine(int(arrow_x), int(current_y), int(arrow_x), int(cy - radius))
                painter.drawLine(int(arrow_x - 3), int(current_y), int(arrow_x + 3), int(current_y))
                painter.drawLine(int(arrow_x - 3), int(cy - radius), int(arrow_x + 3), int(cy - radius))

            painter.setPen(text_color)
            font = QFont(original_font)

            font.setBold(True)
            painter.setFont(font)
            text_rect_left = QRectF(margin_x + 10, current_y, 110, layer_h)
            painter.drawText(text_rect_left, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), label)

            font.setBold(False)
            painter.setFont(font)

            if ep_str:
                if layer_id == 'enr':
                    text_rect_ep = QRectF(margin_x + 125, current_y, 60, (cy - radius) - current_y)
                else:
                    text_rect_ep = QRectF(margin_x + 125, current_y, 60, layer_h)
                painter.drawText(text_rect_ep, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), ep_str)

            if layer_id == 'enr':
                text_rect_right = QRectF(margin_x + draw_w / 2 + 10, cy - radius, draw_w / 2 - 20, 2 * radius)
            else:
                text_rect_right = QRectF(margin_x + draw_w / 2 + 10, current_y, draw_w / 2 - 20, layer_h)
            painter.drawText(text_rect_right, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), mat)

            current_y += layer_h


class CubatureSchemaWidget(QWidget):
    """Widget de dessin dynamique pour la largeur de la tranchée."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(180)
        self.setMinimumWidth(350)
        self.val = 0.8
        self.label = i18n.tr('qc_conduite_eu')
        self.texte_cote = None

    def update_schema(self, val, label, texte_cote=None):
        """texte_cote : en mode fascicule, texte « selon fascicule … » affiché
        à la place de la cote (la largeur saisie ne sert pas, elle serait fausse)."""
        self.val = val
        self.label = label
        self.texte_cote = texte_cote
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()

        margin_x = 20
        margin_y = 30
        draw_w = w - 2 * margin_x
        draw_h = h - margin_y - 20

        trench_w = min(draw_w * 0.85, max(draw_w * 0.2, self.val * (draw_w / 2.0)))

        cx = w / 2
        trench_left = cx - trench_w / 2
        trench_right = cx + trench_w / 2
        trench_top = margin_y + 20
        trench_bottom = h - 20

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(185, 155, 115)))

        painter.drawRect(QRectF(margin_x, trench_top, trench_left - margin_x, trench_bottom - trench_top))
        painter.drawRect(QRectF(trench_right, trench_top, margin_x + draw_w - trench_right, trench_bottom - trench_top))

        painter.setPen(QPen(QColor(110, 80, 50), 2))
        painter.drawLine(int(margin_x), int(trench_top), int(trench_left), int(trench_top))
        painter.drawLine(int(trench_right), int(trench_top), int(margin_x + draw_w), int(trench_top))
        painter.drawLine(int(trench_left), int(trench_top), int(trench_left), int(trench_bottom))
        painter.drawLine(int(trench_right), int(trench_top), int(trench_right), int(trench_bottom))
        painter.drawLine(int(trench_left), int(trench_bottom), int(trench_right), int(trench_bottom))

        radius = min(trench_w * 0.3, (trench_bottom - trench_top) * 0.25)
        painter.setBrush(QBrush(QColor(240, 240, 240)))
        painter.setPen(QPen(Qt.GlobalColor.black, 1))
        painter.drawEllipse(int(cx - radius), int(trench_bottom - radius * 2 - 5), int(radius * 2), int(radius * 2))

        font = painter.font()
        font.setBold(True)
        painter.setFont(font)

        if self.texte_cote:
            # Mode fascicule : pas de cote chiffrée (la largeur dépend du DN et
            # de la profondeur), seulement le texte, sur 2 lignes si l'espace
            # est étroit (récapitulatif de l'assistant).
            painter.setPen(Qt.GlobalColor.black)
            painter.drawText(QRectF(2, 0, w - 4, trench_top - 4),
                             int(Qt.AlignmentFlag.AlignCenter)
                             | int(Qt.TextFlag.TextWordWrap), self.texte_cote)
            return

        cote_y = margin_y
        painter.setPen(QPen(Qt.GlobalColor.black, 1))
        painter.drawLine(int(trench_left), int(cote_y), int(trench_right), int(cote_y))
        painter.drawLine(int(trench_left), int(cote_y - 5), int(trench_left), int(trench_top))
        painter.drawLine(int(trench_right), int(cote_y - 5), int(trench_right), int(trench_top))

        # Virgule décimale selon la langue, comme le reste de l'interface
        text = f"{i18n.nombre(self.val, 2)} m"
        fm = painter.fontMetrics()
        tw = fm.horizontalAdvance(text)

        text_bg = QRectF(cx - tw / 2 - 5, cote_y - 10, tw + 10, 20)
        painter.fillRect(text_bg, self.palette().window())

        painter.setPen(Qt.GlobalColor.black)
        painter.drawText(text_bg, int(Qt.AlignmentFlag.AlignCenter), text)


class NetworkSchemaWidget(QWidget):
    """Widget pour visualiser les conduites et branchements par défaut."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(130)
        self.setMinimumWidth(200)
        self.data = {
            'diam_cond': 200, 'mat_cond': 'PVC',
            'diam_branch': 160, 'mat_branch': 'PVC',
            'reseau_name': 'EU'
        }

    def update_schema(self, data):
        self.data = data
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()

        margin_x = 20
        margin_y = 10
        draw_w = w - 2 * margin_x
        draw_h = h - margin_y - 35

        def get_pipe_color(mat):
            mat_low = mat.lower() if mat else ""
            if 'pvc' in mat_low: return QColor(225, 120, 50)
            if 'fonte' in mat_low: return QColor(60, 60, 60)
            if 'beton' in mat_low or 'béton' in mat_low: return QColor(190, 190, 190)
            if 'pehd' in mat_low: return QColor(30, 30, 30)
            if 'acier' in mat_low: return QColor(110, 140, 160)
            if 'gres' in mat_low or 'grès' in mat_low: return QColor(160, 70, 40)
            return QColor(150, 150, 150)

        diam_c = self.data.get('diam_cond', 200)
        diam_b = self.data.get('diam_branch', 160)

        max_diam_val = max(diam_c, diam_b, 100)
        scale = (draw_h * 0.8) / max_diam_val

        r_c = diam_c * scale / 2
        r_b = diam_b * scale / 2

        cx_c = margin_x + draw_w * 0.3
        cy_c = margin_y + draw_h / 2

        cx_b = margin_x + draw_w * 0.7
        cy_b = margin_y + draw_h / 2

        painter.setPen(QPen(QColor(200, 200, 200), 1, Qt.PenStyle.DashLine))
        painter.drawLine(int(margin_x), int(cy_c + r_c + 5), int(margin_x + draw_w), int(cy_c + r_c + 5))

        painter.setBrush(QBrush(get_pipe_color(self.data.get('mat_cond', ''))))
        painter.setPen(QPen(Qt.GlobalColor.black, 2))
        painter.drawEllipse(int(cx_c - r_c), int(cy_c - r_c), int(r_c * 2), int(r_c * 2))

        inner_r_c = max(2, r_c * 0.85)
        painter.setBrush(QBrush(QColor(255, 255, 255)))
        painter.setPen(QPen(Qt.GlobalColor.black, 1))
        painter.drawEllipse(int(cx_c - inner_r_c), int(cy_c - inner_r_c), int(inner_r_c * 2), int(inner_r_c * 2))

        painter.setBrush(QBrush(get_pipe_color(self.data.get('mat_branch', ''))))
        painter.setPen(QPen(Qt.GlobalColor.black, 2))
        painter.drawEllipse(int(cx_b - r_b), int(cy_b - r_b), int(r_b * 2), int(r_b * 2))

        inner_r_b = max(2, r_b * 0.85)
        painter.setBrush(QBrush(QColor(255, 255, 255)))
        painter.setPen(QPen(Qt.GlobalColor.black, 1))
        painter.drawEllipse(int(cx_b - inner_r_b), int(cy_b - inner_r_b), int(inner_r_b * 2), int(inner_r_b * 2))

        font = painter.font()
        painter.setPen(Qt.GlobalColor.black)

        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(cx_c - 100, cy_c + r_c + 10, 200, 20), int(Qt.AlignmentFlag.AlignCenter),
                         i18n.tr('qc_schema_conduite', diam=diam_c))
        font.setBold(False)
        painter.setFont(font)
        painter.drawText(QRectF(cx_c - 100, cy_c + r_c + 25, 200, 20), int(Qt.AlignmentFlag.AlignCenter), self.data.get('mat_cond', ''))

        font.setBold(True)
        painter.setFont(font)
        painter.drawText(QRectF(cx_b - 100, cy_b + r_b + 10, 200, 20), int(Qt.AlignmentFlag.AlignCenter),
                         i18n.tr('qc_schema_branchement', diam=diam_b))
        font.setBold(False)
        painter.setFont(font)
        painter.drawText(QRectF(cx_b - 100, cy_b + r_b + 25, 200, 20), int(Qt.AlignmentFlag.AlignCenter), self.data.get('mat_branch', ''))


class ReseauDefautWidget(QWidget):
    """Onglet 'Réseau par défaut' : diamètre/matériau conduite et
    branchement pour EU et EP, avec aperçu schématique. Utilisé par
    ConfigDialog et par l'assistant de création de projet."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._def_widgets = {}
        self._network_schemas = {}
        self._build_ui()
        self.load_settings()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        for reseau in ("EU", "EP", "AEP"):
            group = QGroupBox(i18n.tr('qc_reseau', code=reseau))
            group.setStyleSheet(network_group_stylesheet(reseau))
            group_layout = QVBoxLayout()

            form = QFormLayout()
            for role, label in (("conduite", i18n.tr('qc_conduites')),
                                ("branchement", i18n.tr('qc_branchements'))):
                key = f"{role}_{reseau.lower()}"
                spin = QSpinBox()
                spin.setRange(0, 3000)
                spin.setSuffix(" mm")
                mat_combo = QComboBox()
                mat_combo.setEditable(True)
                mat_combo.addItems(MATERIAUX)
                self._def_widgets[key] = (spin, mat_combo)

                spin.valueChanged.connect(self._refresh_network_schemas)
                mat_combo.currentTextChanged.connect(self._refresh_network_schemas)

                form.addRow(i18n.tr('qc_role_diametre', role=label), spin)
                form.addRow(i18n.tr('qc_role_materiau', role=label), mat_combo)

            if reseau == "AEP":
                self._ajouter_options_aep(form)
            group_layout.addLayout(form)

            schema = NetworkSchemaWidget()
            self._network_schemas[reseau] = schema
            group_layout.addWidget(schema)

            group.setLayout(group_layout)
            layout.addWidget(group)

        layout.addStretch()
        self._refresh_network_schemas()

    def _ajouter_options_aep(self, form):
        """Réglages propres à l'AEP : couverture, terminal, affleurants."""
        from ..tools import reseaux as R
        self._couverture = QDoubleSpinBox()
        self._couverture.setRange(0.0, 5.0)
        self._couverture.setDecimals(2)
        self._couverture.setSingleStep(0.10)
        self._couverture.setSuffix(" m")
        form.addRow(i18n.tr('qc_couverture_aep'), self._couverture)
        self._terminal = QComboBox()
        for code in R.AEP_TERMINAL_TYPES:
            self._terminal.addItem(R.libelle_type(code), code)
        form.addRow(i18n.tr('qc_terminal_aep'), self._terminal)
        self._affleurants = QCheckBox(i18n.tr('qc_affleurants_aep'))
        self._affleurants.setToolTip(i18n.tr('qc_affleurants_aep_tip'))
        form.addRow("", self._affleurants)

    def _refresh_network_schemas(self):
        for reseau in ("EU", "EP", "AEP"):
            self._network_schemas[reseau].update_schema(self.get_network_data(reseau))

    def get_network_data(self, reseau):
        """Retourne les données courantes (diamètre/matériau) pour un
        NetworkSchemaWidget, sans dépendre du widget d'aperçu affiché ici."""
        key_c = f"conduite_{reseau.lower()}"
        key_b = f"branchement_{reseau.lower()}"

        spin_c, mat_c = self._def_widgets.get(key_c, (None, None))
        spin_b, mat_b = self._def_widgets.get(key_b, (None, None))

        return {
            'diam_cond': spin_c.value() if spin_c else 200,
            'mat_cond': mat_c.currentText() if mat_c else "PVC",
            'diam_branch': spin_b.value() if spin_b else 160,
            'mat_branch': mat_b.currentText() if mat_b else "PVC",
            'reseau_name': reseau,
        }

    def load_settings(self):
        gs = QgsSettings()
        for key, (spin, mat_combo) in self._def_widgets.items():
            init_diam, init_mat = INITIAL_DEFAULTS.get(key, (0, ""))
            diam = gs.value(f"{SETTINGS_KEY}/{key}_diametre", init_diam, int)
            mat  = gs.value(f"{SETTINGS_KEY}/{key}_materiau", init_mat, str)
            spin.setValue(diam)
            if mat:
                idx = mat_combo.findText(mat)
                if idx >= 0:
                    mat_combo.setCurrentIndex(idx)
                else:
                    mat_combo.setCurrentText(mat)
        from ..tools import reseaux as R
        from ..tools import style_aep
        self._couverture.setValue(R.couverture_aep())
        self._terminal.setCurrentIndex(
            max(0, self._terminal.findData(R.terminal_aep_defaut())))
        self._affleurants.setChecked(style_aep.affleurants_actifs())

    def save_settings(self):
        gs = QgsSettings()
        for key, (spin, mat_combo) in self._def_widgets.items():
            gs.setValue(f"{SETTINGS_KEY}/{key}_diametre", spin.value())
            gs.setValue(f"{SETTINGS_KEY}/{key}_materiau", mat_combo.currentText())
        from ..tools import reseaux as R
        from ..tools import style_aep
        R.set_couverture_aep(self._couverture.value())
        R.set_terminal_aep_defaut(self._terminal.currentData())
        # Option de rendu : variable du projet ouvert, pas une préférence.
        if style_aep.affleurants_actifs() != self._affleurants.isChecked():
            style_aep.set_affleurants(self._affleurants.isChecked())
            from qgis.utils import iface
            if iface is not None:
                iface.mapCanvas().refresh()

    def summary(self):
        parts = []
        for reseau in ("EU", "EP", "AEP"):
            spin_c, mat_c = self._def_widgets[f"conduite_{reseau.lower()}"]
            spin_b, mat_b = self._def_widgets[f"branchement_{reseau.lower()}"]
            parts.append(i18n.tr(
                'qc_resume_reseau', code=reseau,
                diam_c=spin_c.value(), mat_c=mat_c.currentText(),
                diam_b=spin_b.value(), mat_b=mat_b.currentText()))
        return "\n".join(parts)


def largeur_tableau_html(aep, ep_blindage):
    """Tableau théorique des largeurs minimales de tranchée, en HTML.

    Généré à partir des constantes de tools/calc_cubature (F71_TABLEAU_2,
    F71_PROF_BORNES) : une seule source de vérité, jamais recopié à la main.
    aep=False : fascicule 70-I tableau 11 ; aep=True : fascicule 71 tableau 2
    (mêmes valeurs). Une cellule de données = un <td> (5 lignes x 5 colonnes).
    """
    from html import escape
    from ..tools import calc_cubature as cc

    def _mm(v):
        return f"{int(v):,}".replace(",", " ")

    b1, b2, b3 = cc.F71_PROF_BORNES
    nb = lambda v: i18n.nombre(v, 2)
    # escape() : les libellés contiennent « < » et « > », à ne pas laisser
    # lire comme des balises par le moteur de texte riche
    classes_prof = [escape(t) for t in (
        i18n.tr('qc_tab_prof_lt', a=nb(b1)),
        i18n.tr('qc_tab_prof_entre', a=nb(b1), b=nb(b2)),
        i18n.tr('qc_tab_prof_entre', a=nb(b2), b=nb(b3)),
        i18n.tr('qc_tab_prof_ge', a=nb(b3)))]
    gris = 'bgcolor="#e0e0e0" style="color:#888888"'
    lignes = []
    precedent = None
    for borne, l_blinde, l_non_blinde in cc.F71_TABLEAU_2:
        if precedent is None:
            etiquette = i18n.tr('qc_tab_dext_max', b=_mm(borne))
        elif borne is None:
            etiquette = i18n.tr('qc_tab_dext_min', a=_mm(precedent))
        else:
            etiquette = i18n.tr('qc_tab_dext_entre', a=_mm(precedent), b=_mm(borne))
        precedent = borne
        etiquette = escape(etiquette)
        cellules = []
        for l in list(l_blinde) + [l_non_blinde]:
            if l is None:
                cellules.append(f'<td align="center" {gris}>{i18n.tr("qc_tab_sans_objet")}</td>')
            else:
                cellules.append('<td align="center">%s</td>'
                                % i18n.tr('qc_tab_cell', l=_mm(l)))
        lignes.append(f'<tr><th align="left">{etiquette}</th>{"".join(cellules)}</tr>')

    titre = i18n.tr('qc_tab_titre_71' if aep else 'qc_tab_titre_70')
    entete = (
        '<tr><th rowspan="2">%s</th><th colspan="4">%s</th><th rowspan="2">%s</th></tr>'
        % (i18n.tr('qc_tab_col_dext'), i18n.tr('qc_tab_col_blinde'),
           i18n.tr('qc_tab_non_blinde'))
        + '<tr>' + ''.join(f'<th>{c}</th>' for c in classes_prof) + '</tr>')
    notes = ''.join(f'<li>{n}</li>' for n in (
        i18n.tr('qc_tab_note1'),
        i18n.tr('qc_tab_note2'),
        i18n.tr('qc_tab_note3', h=nb(b1), ep=nb(ep_blindage))))
    return (
        f'<h3>{titre}</h3><p>{i18n.tr("qc_tab_version")}</p>'
        f'<table border="1" cellspacing="0" cellpadding="4">{entete}{"".join(lignes)}</table>'
        f'<ul>{notes}</ul>')


def bouton_info_largeur(parent, aep, get_ep_blindage):
    """Petit bouton ⓘ plat : infobulle au survol, tableau théorique au clic
    (fenêtre non bloquante). get_ep_blindage : fonction sans argument qui
    donne l'épaisseur de blindage réglée au moment du clic."""
    btn = QToolButton(parent)
    btn.setIcon(btn.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation))
    btn.setAutoRaise(True)
    btn.setToolTip(i18n.tr('qc_tab_info_tip'))
    btn.setCursor(Qt.CursorShape.PointingHandCursor)

    def _ouvrir():
        dlg = QDialog(parent)
        dlg.setWindowTitle(i18n.tr('qc_tab_titre_71' if aep else 'qc_tab_titre_70'))
        lay = QVBoxLayout(dlg)
        # Coupe type dessinée au-dessus du tableau (module dédié)
        from .schema_tranchee_fascicule import CoupeTrancheePanel
        lay.addWidget(CoupeTrancheePanel(aep, get_ep_blindage()))
        vue = QTextBrowser()
        vue.setHtml(largeur_tableau_html(aep, get_ep_blindage()))
        lay.addWidget(vue)
        boutons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        boutons.rejected.connect(dlg.close)
        lay.addWidget(boutons)
        dlg.resize(680, 820)
        dlg.setModal(False)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.show()
        btn._fenetre = dlg   # garde une référence : sans elle la fenêtre disparaît

    btn.clicked.connect(_ouvrir)
    return btn


class CubatureConfigWidget(QWidget):
    """Onglet 'Cubature' : épaisseurs et largeurs de tranchée, avec aperçu."""

    def __init__(self, parent=None, depuis_projet=True):
        """depuis_projet=False : part des seuls réglages du poste (assistant de
        nouveau projet, qui ne doit pas hériter du projet précédemment ouvert)."""
        super().__init__(parent)
        self._depuis_projet = depuis_projet
        self._cub_widgets = {}
        self._build_ui()
        self.load_settings()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        group_tranchee = QGroupBox(i18n.tr('qc_params_cubature'))
        groupe_layout = QVBoxLayout()

        # Le lit de pose reste commun à tous les réseaux, au-dessus des blocs
        form_lit = QFormLayout()
        ep_lit = QDoubleSpinBox()
        ep_lit.setRange(0.0, 2.0)
        ep_lit.setDecimals(3)
        ep_lit.setSuffix(" m")
        ep_lit.setSingleStep(0.05)
        ep_lit.setValue(0.10)
        self._cub_widgets['ep_lit_pose'] = ep_lit
        form_lit.addRow(i18n.tr('qc_ep_lit_pose'), ep_lit)
        groupe_layout.addLayout(form_lit)

        # Deux blocs identiques, l'un sous l'autre : chacun a sa case « largeur
        # selon le fascicule » (qui grise ses largeurs saisies et active son
        # épaisseur de blindage), ses largeurs et son blindage.
        self._chk_auto_eu_ep = QCheckBox(i18n.tr('qc_largeur_auto_eu_ep'))
        self._chk_auto_aep = QCheckBox(i18n.tr('qc_largeur_auto_aep'))
        groupe_layout.addWidget(self._creer_bloc_largeurs(
            'EU', i18n.tr('qc_bloc_eu_ep'), self._chk_auto_eu_ep, False,
            [('larg_cond_eu', 0.80), ('larg_cond_ep', 0.80),
             ('larg_branch_eu', 0.60), ('larg_branch_ep', 0.60)],
            'ep_blindage_eu_ep'))
        groupe_layout.addWidget(self._creer_bloc_largeurs(
            'AEP', i18n.tr('qc_bloc_aep'), self._chk_auto_aep, True,
            [('larg_cond_aep', 0.60), ('larg_branch_aep', 0.40)],
            'ep_blindage_aep'))

        group_tranchee.setLayout(groupe_layout)
        layout.addWidget(group_tranchee)

        schema_group = QGroupBox(i18n.tr('qc_apercu_largeur'))
        schema_layout = QVBoxLayout()

        schema_top_layout = QHBoxLayout()
        schema_top_layout.addWidget(QLabel(i18n.tr('qc_visualiser_pour')))
        self._cubature_combo = QComboBox()
        self._cubature_combo.addItems([
            i18n.tr('qc_conduite_eu'), i18n.tr('qc_conduite_ep'),
            i18n.tr('qc_branchement_eu'), i18n.tr('qc_branchement_ep'),
            i18n.tr('qc_conduite_aep'), i18n.tr('qc_branchement_aep'),
        ])
        self._cubature_combo.currentIndexChanged.connect(self._refresh_cubature_schema)
        schema_top_layout.addWidget(self._cubature_combo)
        schema_top_layout.addStretch()
        schema_layout.addLayout(schema_top_layout)

        self._cubature_schema_widget = CubatureSchemaWidget()
        schema_layout.addWidget(self._cubature_schema_widget)
        schema_group.setLayout(schema_layout)
        layout.addWidget(schema_group)

        self._cubature_mapping = {
            0: ('larg_cond_eu', 'qc_conduite_eu'),
            1: ('larg_cond_ep', 'qc_conduite_ep'),
            2: ('larg_branch_eu', 'qc_branchement_eu'),
            3: ('larg_branch_ep', 'qc_branchement_ep'),
            4: ('larg_cond_aep', 'qc_conduite_aep'),
            5: ('larg_branch_aep', 'qc_branchement_aep'),
        }

        layout.addStretch()
        self._refresh_cubature_schema()

    def _creer_bloc_largeurs(self, reseau, titre, case, aep, largeurs,
                             cle_blindage):
        """Bloc d'un groupe de réseaux : case « selon le fascicule » + ⓘ,
        largeurs saisies, épaisseur du blindage. Coloré comme les cadres par
        réseau du plugin (network_group_stylesheet)."""
        bloc = QGroupBox(titre)
        bloc.setStyleSheet(network_group_stylesheet(reseau))
        form = QFormLayout()

        case.setToolTip(i18n.tr('qc_largeur_auto_tip'))
        case.toggled.connect(self._maj_largeur_auto)
        # Le bouton ⓘ lit l'épaisseur du blindage DE CE BLOC au moment du clic
        ligne = QHBoxLayout()
        ligne.addWidget(case)
        ligne.addWidget(bouton_info_largeur(
            self, aep, lambda: self._cub_widgets[cle_blindage].value()))
        ligne.addStretch()
        form.addRow(ligne)

        for key, default in largeurs:
            spin = QDoubleSpinBox()
            spin.setRange(0.1, 5.0)
            spin.setDecimals(2)
            spin.setSuffix(" m")
            spin.setSingleStep(0.10)
            spin.setValue(default)
            self._cub_widgets[key] = spin
            spin.valueChanged.connect(self._refresh_cubature_schema)
            form.addRow(i18n.tr('qc_' + key), spin)

        # Épaisseur du blindage : les fascicules donnent la largeur ENTRE
        # blindages ; l'excavation ajoute 2 x cette épaisseur (tranchée blindée).
        ep_blind = QDoubleSpinBox()
        ep_blind.setRange(0.0, 1.0)
        ep_blind.setDecimals(2)
        ep_blind.setSuffix(" m")
        ep_blind.setSingleStep(0.01)
        ep_blind.setValue(0.10)
        ep_blind.setToolTip(i18n.tr('qc_largeur_auto_tip'))
        self._cub_widgets[cle_blindage] = ep_blind
        ep_blind.valueChanged.connect(self._refresh_cubature_schema)
        form.addRow(i18n.tr('qc_ep_blindage'), ep_blind)

        bloc.setLayout(form)
        return bloc

    # Largeurs saisies rendues inutiles par chaque case automatique
    _CLES_LARGEUR_EU_EP = ('larg_cond_eu', 'larg_cond_ep',
                           'larg_branch_eu', 'larg_branch_ep')
    _CLES_LARGEUR_AEP = ('larg_cond_aep', 'larg_branch_aep')

    def _maj_largeur_auto(self, _actif=None):
        eu_ep = self._chk_auto_eu_ep.isChecked()
        aep = self._chk_auto_aep.isChecked()
        for cle in self._CLES_LARGEUR_EU_EP:
            self._cub_widgets[cle].setEnabled(not eu_ep)
        for cle in self._CLES_LARGEUR_AEP:
            self._cub_widgets[cle].setEnabled(not aep)
        # L'épaisseur du blindage de chaque bloc ne sert que si la largeur de
        # CE bloc est calculée
        self._cub_widgets['ep_blindage_eu_ep'].setEnabled(eu_ep)
        self._cub_widgets['ep_blindage_aep'].setEnabled(aep)
        # L'aperçu change de mode (largeur saisie / selon fascicule) avec la case
        if hasattr(self, '_cubature_mapping'):
            self._refresh_cubature_schema()

    def _refresh_cubature_schema(self, *_):
        idx = self._cubature_combo.currentIndex()
        key, cle_label = self._cubature_mapping.get(
            idx, ('larg_cond_eu', 'qc_conduite_eu'))
        self._cubature_schema_widget.update_schema(
            self.get_width(key), i18n.tr(cle_label), self.get_cote_texte(key))

    def get_cote_texte(self, key, avec_blindage=False):
        """Texte « selon fascicule … » à afficher à la place de la largeur
        saisie quand le bloc de cette clé est en mode fascicule, sinon None
        (largeur saisie). avec_blindage : ajoute l'épaisseur de blindage."""
        aep = key.endswith('_aep')
        if not (self._chk_auto_aep if aep else self._chk_auto_eu_ep).isChecked():
            return None
        fasc = '71' if aep else '70-I'
        if not avec_blindage:
            return i18n.tr('qc_selon_fascicule', fasc=fasc)
        ep = self._cub_widgets['ep_blindage_aep' if aep else 'ep_blindage_eu_ep']
        return i18n.tr('qc_selon_fascicule_blindage', fasc=fasc,
                       ep=i18n.nombre(ep.value(), 2))

    def get_width(self, key):
        """Largeur de tranchée courante (m) pour une clé
        larg_cond_eu / larg_cond_ep / larg_branch_eu / larg_branch_ep."""
        spin = self._cub_widgets.get(key)
        return spin.value() if spin else 0.8

    def load_settings(self):
        gs = _LecteurCubature(utiliser_projet=self._depuis_projet)
        defaults = {
            'ep_lit_pose': 0.10, 'larg_cond_eu': 0.80, 'larg_cond_ep': 0.80,
            'larg_branch_eu': 0.60, 'larg_branch_ep': 0.60,
            'larg_cond_aep': 0.60, 'larg_branch_aep': 0.40,
            'ep_blindage_eu_ep': 0.10, 'ep_blindage_aep': 0.10,
        }
        for key, widget in self._cub_widgets.items():
            if key.startswith('ep_blindage'):
                # Migration : l'ancienne clé unique vaut pour les deux blocs
                val = _lire_ep_blindage(gs, "CanaPlan/cubature", key)
            else:
                val = gs.value(f"CanaPlan/cubature/{key}", defaults.get(key, 0), float)
            widget.setValue(val)
        self._chk_auto_eu_ep.setChecked(
            _lire_largeur_auto(gs, "CanaPlan/cubature", 'largeur_auto_eu_ep'))
        self._chk_auto_aep.setChecked(
            _lire_largeur_auto(gs, "CanaPlan/cubature", 'largeur_auto_aep'))
        self._maj_largeur_auto()
        # Valeurs telles qu'affichées après le chargement : référence pour ne
        # réécrire dans le projet que ce que l'utilisateur a changé.
        self._valeurs_chargees = self.valeurs()

    def valeurs(self):
        """Valeurs affichées, par clé de stockage (types de get_cubature_config)."""
        v = {key: widget.value() for key, widget in self._cub_widgets.items()}
        v['largeur_auto_eu_ep'] = self._chk_auto_eu_ep.isChecked()
        v['largeur_auto_aep'] = self._chk_auto_aep.isChecked()
        return v

    def save_settings(self, projet=True, poste=False, seulement_modifie=False):
        """Enregistre dans le projet ouvert (projet) et/ou dans les réglages du
        poste (poste = valeurs par défaut des nouveaux projets).
        seulement_modifie : n'écrit dans le projet que les valeurs changées
        depuis le chargement, pour qu'un simple « OK » ne fige pas le projet."""
        v = self.valeurs()
        if projet:
            ecrire_cubature_projet(
                {k: x for k, x in v.items()
                 if not seulement_modifie
                 or self._valeurs_chargees.get(k) != x})
        if poste:
            _ecrire_poste(v)

    def summary(self):
        w = self._cub_widgets
        # Virgule décimale selon la langue (i18n.nombre), pas de :.2f en dur
        def nb(cle):
            return i18n.nombre(w[cle].value(), 2)
        lit = nb('ep_lit_pose')
        auto_eu_ep = self._chk_auto_eu_ep.isChecked()
        auto_aep = self._chk_auto_aep.isChecked()
        manuel = dict(
            ceu=nb('larg_cond_eu'), cep=nb('larg_cond_ep'),
            beu=nb('larg_branch_eu'), bep=nb('larg_branch_ep'),
            cae=nb('larg_cond_aep'), bae=nb('larg_branch_aep'))
        if not (auto_eu_ep or auto_aep):
            return i18n.tr('qc_resume_cubature', lit=lit, **manuel)
        # Au moins un bloc en mode fascicule : chaque bloc dit son mode (auto
        # avec son blindage, ou largeurs saisies) pour que le résumé reste complet.
        if auto_eu_ep:
            ep = i18n.nombre(w['ep_blindage_eu_ep'].value(), 2)
            partie_eu_ep = i18n.tr('rap_par_larg_auto', ep=ep)
        else:
            partie_eu_ep = i18n.tr('qc_resume_larg_eu_ep', **manuel)
        if auto_aep:
            ep = i18n.nombre(w['ep_blindage_aep'].value(), 2)
            partie_aep = i18n.tr('rap_par_larg_auto_aep', ep=ep)
        else:
            partie_aep = i18n.tr('qc_resume_larg_aep', **manuel)
        return i18n.tr('qc_resume_cubature_auto', lit=lit,
                       details=f"{partie_eu_ep}, {partie_aep}")


class RemblaiConfigWidget(QWidget):
    """Onglet 'Remblai' : matériaux et épaisseurs de remblai/chaussée."""

    def __init__(self, parent=None, depuis_projet=True):
        """depuis_projet=False : part des seuls réglages du poste (voir
        CubatureConfigWidget)."""
        super().__init__(parent)
        self._depuis_projet = depuis_projet
        self._remblai_widgets = {}
        self._remblai_mat = {}
        self._remblai_cb = {}
        self._build_ui()
        self.load_settings()

    def _build_ui(self):
        layout = QVBoxLayout(self)

        self._schema_widget = TrenchSchemaWidget()
        layout.addWidget(self._schema_widget)

        group_remblai = QGroupBox(i18n.tr('qc_params_remblai'))
        form_remblai = QFormLayout()

        mat_lit = QComboBox()
        mat_lit.setEditable(True)
        mat_lit.addItems(MATERIAUX_REMBLAI)
        self._remblai_mat['materiau_lit_pose'] = mat_lit
        form_remblai.addRow(i18n.tr('qc_mat_lit_pose'), mat_lit)

        ep_enrobage = QDoubleSpinBox()
        ep_enrobage.setRange(0.0, 1.0)
        ep_enrobage.setDecimals(2)
        ep_enrobage.setSuffix(" m")
        ep_enrobage.setSingleStep(0.05)
        ep_enrobage.setValue(0.15)
        self._remblai_widgets['ep_enrobage'] = ep_enrobage
        mat_enrobage = QComboBox()
        mat_enrobage.setEditable(True)
        mat_enrobage.addItems(MATERIAUX_REMBLAI)
        self._remblai_mat['materiau_enrobage'] = mat_enrobage
        row_enr = QHBoxLayout()
        row_enr.addWidget(ep_enrobage)
        row_enr.addWidget(mat_enrobage)
        form_remblai.addRow(i18n.tr('qc_enrobage_ep_mat'), row_enr)

        mat_remblai = QComboBox()
        mat_remblai.setEditable(True)
        mat_remblai.addItems(MATERIAUX_REMBLAI)
        self._remblai_mat['materiau_remblai'] = mat_remblai
        form_remblai.addRow(i18n.tr('qc_mat_remblai'), mat_remblai)

        cb_inf = QCheckBox(i18n.tr('qc_partie_inf'))
        self._remblai_cb['chaussee_inf'] = cb_inf
        ep_inf = QDoubleSpinBox()
        ep_inf.setRange(0.0, 1.0)
        ep_inf.setDecimals(2)
        ep_inf.setSuffix(" m")
        ep_inf.setSingleStep(0.05)
        ep_inf.setValue(0.20)
        ep_inf.setEnabled(False)
        self._remblai_widgets['ep_chaussee_inf'] = ep_inf
        mat_inf = QComboBox()
        mat_inf.setEditable(True)
        mat_inf.addItems(MATERIAUX_REMBLAI)
        mat_inf.setEnabled(False)
        self._remblai_mat['materiau_chaussee_inf'] = mat_inf
        cb_inf.toggled.connect(ep_inf.setEnabled)
        cb_inf.toggled.connect(mat_inf.setEnabled)
        form_remblai.addRow(cb_inf)
        row_inf = QHBoxLayout()
        row_inf.addWidget(ep_inf)
        row_inf.addWidget(mat_inf)
        form_remblai.addRow(i18n.tr('qc_ep_materiau'), row_inf)

        cb_sup = QCheckBox(i18n.tr('qc_partie_sup'))
        self._remblai_cb['chaussee_sup'] = cb_sup
        ep_sup = QDoubleSpinBox()
        ep_sup.setRange(0.0, 0.50)
        ep_sup.setDecimals(2)
        ep_sup.setSuffix(" m")
        ep_sup.setSingleStep(0.01)
        ep_sup.setValue(0.08)
        ep_sup.setEnabled(False)
        self._remblai_widgets['ep_chaussee_sup'] = ep_sup
        mat_sup = QComboBox()
        mat_sup.setEditable(True)
        mat_sup.addItems(MATERIAUX_REMBLAI)
        mat_sup.setEnabled(False)
        self._remblai_mat['materiau_chaussee_sup'] = mat_sup
        cb_sup.toggled.connect(ep_sup.setEnabled)
        cb_sup.toggled.connect(mat_sup.setEnabled)
        form_remblai.addRow(cb_sup)
        row_sup = QHBoxLayout()
        row_sup.addWidget(ep_sup)
        row_sup.addWidget(mat_sup)
        form_remblai.addRow(i18n.tr('qc_ep_materiau'), row_sup)

        group_remblai.setLayout(form_remblai)
        layout.addWidget(group_remblai)
        layout.addStretch()

        for w in list(self._remblai_mat.values()) + list(self._remblai_widgets.values()) + list(self._remblai_cb.values()):
            if hasattr(w, 'currentTextChanged'):
                w.currentTextChanged.connect(self._refresh_schema)
            elif hasattr(w, 'valueChanged'):
                w.valueChanged.connect(self._refresh_schema)
            elif hasattr(w, 'toggled'):
                w.toggled.connect(self._refresh_schema)

        self._refresh_schema()

    def set_ep_lit_pose(self, value):
        """Reçoit l'épaisseur de lit de pose depuis CubatureConfigWidget
        (partagée entre les deux onglets, affichée uniquement dans le
        schéma remblai)."""
        self._ep_lit_pose = value
        self._refresh_schema()

    def _refresh_schema(self):
        self._schema_widget.update_schema(self.get_schema_data())

    def get_schema_data(self):
        """Données courantes du schéma de remblai, sans dépendre du
        TrenchSchemaWidget affiché ici."""
        lit = self._remblai_mat.get('materiau_lit_pose')
        enr = self._remblai_mat.get('materiau_enrobage')
        rem = self._remblai_mat.get('materiau_remblai')
        ch_inf = self._remblai_mat.get('materiau_chaussee_inf')
        ch_sup = self._remblai_mat.get('materiau_chaussee_sup')
        cb_inf = self._remblai_cb.get('chaussee_inf')
        cb_sup = self._remblai_cb.get('chaussee_sup')

        def _txt(combo, fallback):
            if combo is None:
                return fallback
            t = combo.currentText().strip()
            return t if t else fallback

        show_inf = cb_inf.isChecked() if cb_inf else False
        show_sup = cb_sup.isChecked() if cb_sup else False

        ep_enr = self._remblai_widgets.get('ep_enrobage')
        ep_val = f"{ep_enr.value():.2f} m" if ep_enr else "0.15 m"

        ep_ci = self._remblai_widgets.get('ep_chaussee_inf')
        ep_ci_val = f"{ep_ci.value():.2f} m" if ep_ci else "0.20 m"

        ep_cs = self._remblai_widgets.get('ep_chaussee_sup')
        ep_cs_val = f"{ep_cs.value():.2f} m" if ep_cs else "0.08 m"

        ep_lit_val = f"{getattr(self, '_ep_lit_pose', 0.10):.2f} m"

        data = {
            'mat_lit': _txt(lit, "Sable"),
            'mat_enr': _txt(enr, "Sable"),
            'mat_rem': _txt(rem, "0/31.5"),
            'mat_ci': _txt(ch_inf, "GB/GC"),
            'mat_cs': _txt(ch_sup, "Enrobé"),
            'show_inf': show_inf,
            'show_sup': show_sup,
            'ep_enr': ep_val,
            'ep_ci': ep_ci_val,
            'ep_cs': ep_cs_val,
            'ep_lit': ep_lit_val
        }
        return data

    def load_settings(self):
        gs = _LecteurCubature(utiliser_projet=self._depuis_projet)
        p = "CanaPlan/cubature"
        for key, widget in self._remblai_widgets.items():
            defaults = {
                'ep_enrobage': 0.15, 'ep_chaussee_inf': 0.20, 'ep_chaussee_sup': 0.08,
            }
            val = gs.value(f"{p}/{key}", defaults.get(key, 0), float)
            widget.setValue(val)
        mat_defaults = {
            'materiau_lit_pose': "Sable",
            'materiau_enrobage': "Sable",
            'materiau_remblai': "0/31.5",
            'materiau_chaussee_inf': "GB (Grave bitume)",
            'materiau_chaussee_sup': "Enrobé",
        }
        for key, widget in self._remblai_mat.items():
            mat = gs.value(f"{p}/{key}", mat_defaults.get(key, ""), str)
            if mat:
                idx = widget.findText(mat)
                if idx >= 0:
                    widget.setCurrentIndex(idx)
                else:
                    widget.setCurrentText(mat)
        for key, widget in self._remblai_cb.items():
            defaults = {'chaussee_inf': False, 'chaussee_sup': False}
            widget.setChecked(gs.value(f"{p}/{key}", defaults.get(key, False), bool))
        self._ep_lit_pose = gs.value(f"{p}/ep_lit_pose", 0.10, float)
        self._refresh_schema()
        # Référence pour « seulement_modifie » (voir save_settings)
        self._valeurs_chargees = self.valeurs()

    def valeurs(self):
        """Valeurs affichées, par clé de stockage (types de get_cubature_config)."""
        v = {key: w.value() for key, w in self._remblai_widgets.items()}
        v.update({key: w.currentText() for key, w in self._remblai_mat.items()})
        v.update({key: w.isChecked() for key, w in self._remblai_cb.items()})
        return v

    def save_settings(self, projet=True, poste=False, seulement_modifie=False):
        """Voir CubatureConfigWidget.save_settings."""
        v = self.valeurs()
        if projet:
            ecrire_cubature_projet(
                {k: x for k, x in v.items()
                 if not seulement_modifie
                 or self._valeurs_chargees.get(k) != x})
        if poste:
            _ecrire_poste(v)

    def summary(self):
        cb = self._remblai_cb
        extra = []
        if cb['chaussee_inf'].isChecked():
            extra.append(i18n.tr('ct_couche_chaussee_inf'))
        if cb['chaussee_sup'].isChecked():
            extra.append(i18n.tr('ct_couche_chaussee_sup'))
        extra_txt = f" + {', '.join(extra)}" if extra else ""
        return i18n.tr(
            'qc_resume_remblai',
            lit=self._remblai_mat['materiau_lit_pose'].currentText(),
            enr=self._remblai_mat['materiau_enrobage'].currentText(),
            ep_enr=f"{self._remblai_widgets['ep_enrobage'].value():.2f}",
            rem=self._remblai_mat['materiau_remblai'].currentText(),
            extra=extra_txt)
