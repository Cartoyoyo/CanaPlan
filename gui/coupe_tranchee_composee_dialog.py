# -*- coding: utf-8 -*-
import json
import copy
import datetime
import functools
import math
import re

from qgis.PyQt.QtCore import Qt, QTimer

from ..tools import i18n
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QSplitter,
    QListWidget, QListWidgetItem, QPushButton, QWidget,
    QScrollArea, QFormLayout, QGroupBox, QComboBox,
    QDoubleSpinBox, QCheckBox, QLabel, QRadioButton,
    QButtonGroup, QFileDialog, QMessageBox, QSizePolicy,
)
from qgis.core import QgsSettings, QgsMessageLog, QgsProject, Qgis

from ..tools.calc_cubature import (
    _largeur_tranchee, largeur_auto_actif, ep_blindage_reseau, dext_aep,
)

try:
    from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
    from matplotlib.figure import Figure
    import matplotlib.patches as mpatches
    import matplotlib.patheffects as _pe
    from matplotlib.collections import LineCollection
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import text_to_path as _text_to_path
    from matplotlib.backends.backend_agg import RendererAgg
    from ..tools import cartouche_mpl as cart
    HAS_MPL = True
except ImportError:
    HAS_MPL = False

# Couleurs de réseau communes (en-tête, pied, étiquettes, légende, conduites) :
# celles de tools/cartouche_mpl, donc de la coupe type.
_COUL_RESEAU = {'EU': '#E30613', 'EP': '#0033CC', 'AEP': '#00838F'}
if HAS_MPL:
    _COUL_RESEAU.update(cart.COUL_RESEAU)

# Motifs hachurés des couches (ReportLab requis par tools/_planche_motifs) :
# sans eux, aplats de couleur de secours.
try:
    from ..tools.coupe_motifs_mpl import dessiner_motif
except Exception:
    dessiner_motif = None

# ─── Constantes ───────────────────────────────────────────────────────────────

MATERIAUX_CONDUITE = ["PVC", "Fonte", "Béton", "PEHD", "Acier", "Grès", ""]
MATERIAUX_REMBLAI  = [
    "Sable", "2/6", "0/31.5", "Tout-venant", "Recyclé",
    "GB (Grave bitume)", "GC (Grave ciment)", "Enrobé", "",
]

SETTINGS_KEY = "CanaPlan/coupe_tranchee_composee"

DEFAULT_TRANCHE = {
    'reseau':          'EU',
    'dn':              300,
    'materiau':        'PVC',
    'profondeur':      1.80,
    'espace_gauche':   0.50,
    'ecart_gauche':    0.40,
    'ecart_droit':     0.40,
    'ep_lit_pose':     0.10,
    'mat_lit_pose':    'Sable',
    'ep_enrobage':     0.15,
    'mat_enrobage':    'Sable',
    'mat_remblai':     '0/31.5',
    'chaussee_inf':    False,
    'ep_chaussee_inf': 0.20,
    'mat_chaussee_inf':'GB (Grave bitume)',
    'chaussee_sup':    False,
    'ep_chaussee_sup': 0.08,
    'mat_chaussee_sup':'Enrobé',
}

# ─── Helpers couleur ──────────────────────────────────────────────────────────

def _layer_color(mat):
    m = (mat or '').lower()
    if 'sable' in m:                        return '#F5EBB0'
    if '2/6' in m:                          return '#D5D5D5'
    if '0/31' in m or 'tout-venant' in m:  return '#AFAFAF'
    if 'recycl' in m:                       return '#A8BBA3'
    if 'gb' in m or 'bitume' in m:         return '#646464'
    if 'gc' in m or 'ciment' in m:         return '#B4B4B9'
    if 'enrobé' in m or 'enrobe' in m:     return '#323232'
    return '#DCDCDC'

def _pipe_color(reseau):
    # Mêmes teintes que l'en-tête et la coupe type : EU rouge, EP bleu, AEP turquoise
    return _COUL_RESEAU.get(reseau, _COUL_RESEAU['EP'])

def _luminance(hex_color):
    h = hex_color.lstrip('#')
    r, g, b = (int(h[i:i+2], 16) / 255.0 for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b

def _cfg_cubature():
    """Config de cubature courante ({} si illisible : écarts manuels alors)."""
    try:
        from .config_dialog import get_cubature_config
        return get_cubature_config()
    except Exception as err:
        QgsMessageLog.logMessage(
            f"Config de cubature illisible, écarts saisis conservés : {err}",
            "CanaPlan", Qgis.MessageLevel.Warning)
        return {}


def _ecarts_fascicule(t, cfg):
    """Si la largeur automatique est active pour le réseau de la tranche :
    (écart de chaque côté, largeur L, Dext en m, épaisseur de blindage, nom du
    fascicule) ; sinon None (écarts saisis).

    Même règle que le métré : L = _largeur_tranchee(...) avec la profondeur du
    FOND DE FOUILLE (fil d'eau + lit de pose, comme calc_cubature qui part de
    tn - fe_radier + lit). Matériau vide : Dext = DN, comme pour un PVC/PE."""
    reseau = t.get('reseau', 'EU')
    if not cfg or not largeur_auto_actif(cfg, reseau):
        return None
    dn = t.get('dn', 300)
    mat = t.get('materiau', '') or ''
    prof = t.get('profondeur', 1.80) + t.get('ep_lit_pose', 0.10)
    largeur = _largeur_tranchee(cfg, reseau, 'conduite', dn, prof, mat)
    dext = (dext_aep(dn, mat) or dn) / 1000.0
    ecart = max(0.05, (largeur - dext) / 2.0)
    return (ecart, largeur, dext, ep_blindage_reseau(cfg, reseau),
            '71' if reseau == 'AEP' else '70-I')


def _set_combo(combo, text):
    idx = combo.findText(text)
    if idx >= 0:
        combo.setCurrentIndex(idx)
    else:
        combo.setCurrentText(text)


# ─── Dialog principal ─────────────────────────────────────────────────────────

class CoupeTrancheeComposeeDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(i18n.tr('coupe_tranchee_composee'))
        self.setMinimumSize(1050, 680)
        self.resize(1300, 750)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        self._tranches = []
        self._current  = -1
        self._updating = False

        self._build_ui()
        self._load_settings()

        if not self._tranches:
            self._add_tranche()
        else:
            self._refresh_list()
            self._list.setCurrentRow(0)
            self._draw()

    # ── Construction UI ───────────────────────────────────────────────────────

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # ── Panneau gauche ───────────────────────────────────────────────────
        left = QWidget()
        left.setMinimumWidth(270)
        left.setMaximumWidth(360)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(2, 2, 2, 2)
        ll.setSpacing(4)

        lbl = QLabel(i18n.tr('dt_tranches'))
        lbl.setFont(QFont("", -1, QFont.Weight.Bold))
        ll.addWidget(lbl)

        self._list = QListWidget()
        self._list.setMaximumHeight(160)
        self._list.currentRowChanged.connect(self._on_selection_changed)
        ll.addWidget(self._list)

        btn_row = QHBoxLayout()
        self._btn_add = QPushButton(i18n.tr('dt_ajouter'))
        self._btn_del = QPushButton(i18n.tr('dt_supprimer'))
        self._btn_up  = QPushButton("↑")
        self._btn_dn  = QPushButton("↓")
        self._btn_up.setFixedWidth(28)
        self._btn_dn.setFixedWidth(28)
        self._btn_add.clicked.connect(self._add_tranche)
        self._btn_del.clicked.connect(self._remove_tranche)
        self._btn_up.clicked.connect(self._move_up)
        self._btn_dn.clicked.connect(self._move_down)
        for b in (self._btn_add, self._btn_del, self._btn_up, self._btn_dn):
            btn_row.addWidget(b)
        ll.addLayout(btn_row)

        # Formulaire scrollable
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._form_widget = QWidget()
        self._form_vbox   = QVBoxLayout(self._form_widget)
        self._form_vbox.setContentsMargins(2, 2, 2, 2)
        self._form_vbox.setSpacing(4)
        self._build_form()
        scroll.setWidget(self._form_widget)
        ll.addWidget(scroll, 1)

        # Boutons export / fermer
        exp_row = QHBoxLayout()
        self._btn_pdf   = QPushButton(i18n.tr('cb_export_pdf'))
        self._btn_png   = QPushButton(i18n.tr('ct_export_png').rstrip('…'))
        self._btn_close = QPushButton(i18n.tr('fermer'))
        self._btn_pdf.clicked.connect(lambda: self._export('pdf'))
        self._btn_png.clicked.connect(lambda: self._export('png'))
        self._btn_close.clicked.connect(self.close)
        for b in (self._btn_pdf, self._btn_png, self._btn_close):
            exp_row.addWidget(b)
        ll.addLayout(exp_row)

        splitter.addWidget(left)

        # ── Panneau droit : canvas matplotlib ───────────────────────────────
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(2, 2, 2, 2)

        if HAS_MPL:
            # Format de la page (aperçu = feuille entière) et échelle d'impression
            self._format_cle = _FORMAT_DEFAUT
            ligne = QHBoxLayout()
            ligne.addWidget(QLabel(_lib('format')))
            self._fmt_combo = QComboBox()
            for cle in _FORMATS:
                self._fmt_combo.addItem(_libelle_format(cle), cle)
            self._fmt_combo.currentIndexChanged.connect(self._on_format)
            ligne.addWidget(self._fmt_combo)
            self._lbl_info = QLabel('')
            ligne.addWidget(self._lbl_info)
            ligne.addStretch(1)
            rl.addLayout(ligne)
            self._fig    = Figure(facecolor='#dcdcdc')
            self._canvas = FigureCanvas(self._fig)
            self._canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            rl.addWidget(self._canvas)
            # Le dessin est calculé d'après la taille de la figure : on le refait
            # (après un court délai) quand la fenêtre est redimensionnée.
            self._derniere_taille = None
            self._timer_dessin = QTimer(self)
            self._timer_dessin.setSingleShot(True)
            self._timer_dessin.setInterval(120)
            self._timer_dessin.timeout.connect(self._redessiner)
            self._canvas.mpl_connect('resize_event', self._on_canvas_resize)
        else:
            rl.addWidget(QLabel(i18n.tr('dt_matplotlib')))

        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter)

    def _build_form(self):
        vb = self._form_vbox

        # ── Canalisation ─────────────────────────────────────────────────────
        grp1 = QGroupBox(i18n.tr('dt_canalisation'))
        f1   = QFormLayout(grp1)
        f1.setSpacing(4)

        rnet_row = QHBoxLayout()
        self._rb_eu  = QRadioButton("EU")
        self._rb_ep  = QRadioButton("EP")
        self._rb_aep = QRadioButton("AEP")
        self._rb_eu.setChecked(True)
        bg = QButtonGroup(self)
        bg.addButton(self._rb_eu)
        bg.addButton(self._rb_ep)
        bg.addButton(self._rb_aep)
        self._rb_eu.toggled.connect(self._on_field_changed)
        self._rb_aep.toggled.connect(self._on_field_changed)
        rnet_row.addWidget(self._rb_eu)
        rnet_row.addWidget(self._rb_ep)
        rnet_row.addWidget(self._rb_aep)
        rnet_row.addStretch()
        rw = QWidget(); rw.setLayout(rnet_row)
        f1.addRow(i18n.tr('dt_lbl_reseau'), rw)

        self._sp_dn = QDoubleSpinBox()
        self._sp_dn.setRange(60, 3000); self._sp_dn.setDecimals(0)
        self._sp_dn.setSuffix(" mm"); self._sp_dn.setSingleStep(50)
        self._sp_dn.valueChanged.connect(self._on_field_changed)
        f1.addRow(i18n.tr('dt_lbl_dn'), self._sp_dn)

        self._cb_mat = QComboBox(); self._cb_mat.setEditable(True)
        self._cb_mat.addItems(MATERIAUX_CONDUITE)
        self._cb_mat.currentTextChanged.connect(self._on_field_changed)
        f1.addRow(i18n.tr('dt_lbl_materiau'), self._cb_mat)

        self._sp_prof = QDoubleSpinBox()
        self._sp_prof.setRange(0.10, 10.0); self._sp_prof.setDecimals(2)
        self._sp_prof.setSuffix(" m"); self._sp_prof.setSingleStep(0.05)
        self._sp_prof.valueChanged.connect(self._on_field_changed)
        f1.addRow(i18n.tr('dt_lbl_prof_fe'), self._sp_prof)

        vb.addWidget(grp1)

        # ── Tranchée ─────────────────────────────────────────────────────────
        grp2 = QGroupBox(i18n.tr('dt_tranchee'))
        f2   = QFormLayout(grp2)
        f2.setSpacing(4)

        self._sp_esp_g = QDoubleSpinBox()
        self._sp_esp_g.setRange(0.0, 20.0); self._sp_esp_g.setDecimals(2)
        self._sp_esp_g.setSuffix(" m"); self._sp_esp_g.setSingleStep(0.10)
        self._sp_esp_g.valueChanged.connect(self._on_field_changed)
        f2.addRow(i18n.tr('dt_lbl_espace_gauche'), self._sp_esp_g)

        self._sp_ecg = QDoubleSpinBox()
        self._sp_ecg.setRange(0.05, 5.0); self._sp_ecg.setDecimals(2)
        self._sp_ecg.setSuffix(" m"); self._sp_ecg.setSingleStep(0.05)
        self._sp_ecg.valueChanged.connect(self._on_field_changed)
        f2.addRow(i18n.tr('dt_lbl_ecart_gauche'), self._sp_ecg)

        self._sp_ecd = QDoubleSpinBox()
        self._sp_ecd.setRange(0.05, 5.0); self._sp_ecd.setDecimals(2)
        self._sp_ecd.setSuffix(" m"); self._sp_ecd.setSingleStep(0.05)
        self._sp_ecd.valueChanged.connect(self._on_field_changed)
        f2.addRow(i18n.tr('dt_lbl_ecart_droit'), self._sp_ecd)

        # Visible seulement quand les écarts viennent du fascicule
        self._lbl_ecart_fasc = QLabel()
        self._lbl_ecart_fasc.setWordWrap(True)
        self._lbl_ecart_fasc.setVisible(False)
        f2.addRow(self._lbl_ecart_fasc)

        vb.addWidget(grp2)

        # ── Remblai ───────────────────────────────────────────────────────────
        grp3 = QGroupBox(i18n.tr('dt_remblai'))
        f3   = QFormLayout(grp3)
        f3.setSpacing(4)

        self._sp_ep_lit = QDoubleSpinBox()
        self._sp_ep_lit.setRange(0.05, 0.50); self._sp_ep_lit.setDecimals(2)
        self._sp_ep_lit.setSuffix(" m"); self._sp_ep_lit.setSingleStep(0.05)
        self._sp_ep_lit.valueChanged.connect(self._on_field_changed)
        self._cb_mat_lit = QComboBox(); self._cb_mat_lit.setEditable(True)
        self._cb_mat_lit.addItems(MATERIAUX_REMBLAI)
        self._cb_mat_lit.currentTextChanged.connect(self._on_field_changed)
        row_lit = _hrow(self._sp_ep_lit, self._cb_mat_lit)
        f3.addRow(i18n.tr('dt_lbl_lit_pose'), row_lit)

        self._sp_ep_enr = QDoubleSpinBox()
        self._sp_ep_enr.setRange(0.05, 1.0); self._sp_ep_enr.setDecimals(2)
        self._sp_ep_enr.setSuffix(" m"); self._sp_ep_enr.setSingleStep(0.05)
        self._sp_ep_enr.valueChanged.connect(self._on_field_changed)
        self._cb_mat_enr = QComboBox(); self._cb_mat_enr.setEditable(True)
        self._cb_mat_enr.addItems(MATERIAUX_REMBLAI)
        self._cb_mat_enr.currentTextChanged.connect(self._on_field_changed)
        row_enr = _hrow(self._sp_ep_enr, self._cb_mat_enr)
        f3.addRow(i18n.tr('dt_lbl_enrobage'), row_enr)

        self._cb_mat_rem = QComboBox(); self._cb_mat_rem.setEditable(True)
        self._cb_mat_rem.addItems(MATERIAUX_REMBLAI)
        self._cb_mat_rem.currentTextChanged.connect(self._on_field_changed)
        f3.addRow(i18n.tr('dt_lbl_remblai'), self._cb_mat_rem)

        vb.addWidget(grp3)

        # ── Chaussée ──────────────────────────────────────────────────────────
        grp4 = QGroupBox(i18n.tr('dt_chaussee'))
        f4   = QFormLayout(grp4)
        f4.setSpacing(4)

        self._chk_inf = QCheckBox(i18n.tr('dt_chaussee_inf'))
        self._chk_inf.toggled.connect(self._on_field_changed)
        self._chk_inf.toggled.connect(self._update_ch_enabled)
        f4.addRow(self._chk_inf)

        self._sp_ep_ci = QDoubleSpinBox()
        self._sp_ep_ci.setRange(0.05, 1.0); self._sp_ep_ci.setDecimals(2)
        self._sp_ep_ci.setSuffix(" m"); self._sp_ep_ci.setSingleStep(0.05)
        self._sp_ep_ci.setEnabled(False)
        self._sp_ep_ci.valueChanged.connect(self._on_field_changed)
        self._cb_mat_ci = QComboBox(); self._cb_mat_ci.setEditable(True)
        self._cb_mat_ci.addItems(MATERIAUX_REMBLAI)
        self._cb_mat_ci.setEnabled(False)
        self._cb_mat_ci.currentTextChanged.connect(self._on_field_changed)
        f4.addRow(i18n.tr('dt_lbl_ep_mat'), _hrow(self._sp_ep_ci, self._cb_mat_ci))

        self._chk_sup = QCheckBox(i18n.tr('dt_chaussee_sup'))
        self._chk_sup.toggled.connect(self._on_field_changed)
        self._chk_sup.toggled.connect(self._update_ch_enabled)
        f4.addRow(self._chk_sup)

        self._sp_ep_cs = QDoubleSpinBox()
        self._sp_ep_cs.setRange(0.02, 0.30); self._sp_ep_cs.setDecimals(2)
        self._sp_ep_cs.setSuffix(" m"); self._sp_ep_cs.setSingleStep(0.01)
        self._sp_ep_cs.setEnabled(False)
        self._sp_ep_cs.valueChanged.connect(self._on_field_changed)
        self._cb_mat_cs = QComboBox(); self._cb_mat_cs.setEditable(True)
        self._cb_mat_cs.addItems(MATERIAUX_REMBLAI)
        self._cb_mat_cs.setEnabled(False)
        self._cb_mat_cs.currentTextChanged.connect(self._on_field_changed)
        f4.addRow(i18n.tr('dt_lbl_ep_mat'), _hrow(self._sp_ep_cs, self._cb_mat_cs))

        vb.addWidget(grp4)
        vb.addStretch()

    def _update_ch_enabled(self):
        self._sp_ep_ci.setEnabled(self._chk_inf.isChecked())
        self._cb_mat_ci.setEnabled(self._chk_inf.isChecked())
        self._sp_ep_cs.setEnabled(self._chk_sup.isChecked())
        self._cb_mat_cs.setEnabled(self._chk_sup.isChecked())

    # ── Gestion de la liste ───────────────────────────────────────────────────

    def _add_tranche(self):
        t = copy.deepcopy(DEFAULT_TRANCHE)
        # Les tranches suivantes sont collées (espace terrain = 0)
        if self._tranches:
            t['espace_gauche'] = 0.0
        # Pre-remplissage depuis la config de cubature. `t` part deja de
        # DEFAULT_TRANCHE : si la config manque ou est illisible, ces valeurs
        # restent en place et c'est le comportement voulu. On journalise
        # quand meme, sinon une cle renommee dans config_dialog ferait
        # silencieusement retomber toutes les tranches sur les defauts.
        try:
            from .config_dialog import get_cubature_config
            cfg = get_cubature_config()
            t['ep_lit_pose']     = cfg.get('ep_lit_pose', 0.10)
            t['ep_enrobage']     = cfg.get('ep_enrobage', 0.15)
            t['mat_lit_pose']    = cfg.get('materiau_lit_pose', 'Sable')
            t['mat_enrobage']    = cfg.get('materiau_enrobage', 'Sable')
            t['mat_remblai']     = cfg.get('materiau_remblai', '0/31.5')
            t['chaussee_inf']    = cfg.get('chaussee_inf', False)
            t['ep_chaussee_inf'] = cfg.get('ep_chaussee_inf', 0.20)
            t['mat_chaussee_inf']= cfg.get('materiau_chaussee_inf', 'GB (Grave bitume)')
            t['chaussee_sup']    = cfg.get('chaussee_sup', False)
            t['ep_chaussee_sup'] = cfg.get('ep_chaussee_sup', 0.08)
            t['mat_chaussee_sup']= cfg.get('materiau_chaussee_sup', 'Enrobé')
        except Exception as err:
            QgsMessageLog.logMessage(
                "Config de cubature illisible, tranche créée avec les valeurs "
                f"par défaut : {err}", "CanaPlan", Qgis.MessageLevel.Warning)
        self._tranches.append(t)
        self._refresh_list()
        self._list.setCurrentRow(len(self._tranches) - 1)
        self._draw()

    def _remove_tranche(self):
        row = self._list.currentRow()
        if row < 0 or len(self._tranches) <= 1:
            return
        self._tranches.pop(row)
        self._refresh_list()
        self._list.setCurrentRow(min(row, len(self._tranches) - 1))
        self._draw()

    def _move_up(self):
        row = self._list.currentRow()
        if row <= 0:
            return
        self._tranches[row], self._tranches[row - 1] = (
            self._tranches[row - 1], self._tranches[row])
        self._refresh_list()
        self._list.setCurrentRow(row - 1)
        self._draw()

    def _move_down(self):
        row = self._list.currentRow()
        if row < 0 or row >= len(self._tranches) - 1:
            return
        self._tranches[row], self._tranches[row + 1] = (
            self._tranches[row + 1], self._tranches[row])
        self._refresh_list()
        self._list.setCurrentRow(row + 1)
        self._draw()

    def _refresh_list(self):
        self._list.blockSignals(True)
        cur = self._list.currentRow()
        self._list.clear()
        for i, t in enumerate(self._tranches):
            self._list.addItem(f"{i + 1} – {t['reseau']}  DN{int(t['dn'])}")
        self._list.blockSignals(False)
        if 0 <= cur < self._list.count():
            self._list.setCurrentRow(cur)

    def _on_selection_changed(self, row):
        if row < 0 or row >= len(self._tranches):
            self._current = -1
            return
        self._current = row
        self._populate_form(self._tranches[row])

    def _populate_form(self, t):
        self._updating = True
        try:
            self._rb_eu.setChecked(t.get('reseau', 'EU') == 'EU')
            self._rb_ep.setChecked(t.get('reseau', 'EU') == 'EP')
            self._rb_aep.setChecked(t.get('reseau', 'EU') == 'AEP')
            self._sp_dn.setValue(t.get('dn', 300))
            _set_combo(self._cb_mat, t.get('materiau', 'PVC'))
            self._sp_prof.setValue(t.get('profondeur', 1.80))
            self._sp_esp_g.setValue(t.get('espace_gauche', 0.50))
            self._sp_ecg.setValue(t.get('ecart_gauche', 0.40))
            self._sp_ecd.setValue(t.get('ecart_droit', 0.40))
            self._sp_ep_lit.setValue(t.get('ep_lit_pose', 0.10))
            _set_combo(self._cb_mat_lit, t.get('mat_lit_pose', 'Sable'))
            self._sp_ep_enr.setValue(t.get('ep_enrobage', 0.15))
            _set_combo(self._cb_mat_enr, t.get('mat_enrobage', 'Sable'))
            _set_combo(self._cb_mat_rem, t.get('mat_remblai', '0/31.5'))
            self._chk_inf.setChecked(t.get('chaussee_inf', False))
            self._sp_ep_ci.setValue(t.get('ep_chaussee_inf', 0.20))
            _set_combo(self._cb_mat_ci, t.get('mat_chaussee_inf', 'GB (Grave bitume)'))
            self._chk_sup.setChecked(t.get('chaussee_sup', False))
            self._sp_ep_cs.setValue(t.get('ep_chaussee_sup', 0.08))
            _set_combo(self._cb_mat_cs, t.get('mat_chaussee_sup', 'Enrobé'))
            self._update_ch_enabled()
            self._sync_ecarts(t)
        finally:
            self._updating = False

    def _sync_ecarts(self, t):
        """Affiche les écarts : dérivés du fascicule (grisés) ou saisis. Les
        écarts saisis de t ne sont jamais écrasés par la valeur dérivée, pour
        les retrouver en repassant en mode manuel. Appelé avec _updating vrai."""
        fa = _ecarts_fascicule(t, _cfg_cubature())
        for sp in (self._sp_ecg, self._sp_ecd):
            sp.setEnabled(fa is None)
            sp.setToolTip(i18n.tr('dt_ecart_fascicule_tip') if fa else "")
        if fa:
            self._sp_ecg.setValue(fa[0])
            self._sp_ecd.setValue(fa[0])
            self._lbl_ecart_fasc.setText(i18n.tr(
                'dt_ecart_fascicule', fasc=fa[4],
                larg=i18n.nombre(fa[1], 2), ep=i18n.nombre(fa[3], 2)))
        else:
            self._sp_ecg.setValue(t.get('ecart_gauche', 0.40))
            self._sp_ecd.setValue(t.get('ecart_droit', 0.40))
        self._lbl_ecart_fasc.setVisible(fa is not None)

    def _on_field_changed(self, *_):
        if self._updating or self._current < 0:
            return
        t = self._tranches[self._current]
        if self._rb_eu.isChecked():
            t['reseau'] = 'EU'
        elif self._rb_aep.isChecked():
            t['reseau'] = 'AEP'
        else:
            t['reseau'] = 'EP'
        t['dn']              = self._sp_dn.value()
        t['materiau']        = self._cb_mat.currentText()
        t['profondeur']      = self._sp_prof.value()
        t['espace_gauche']   = self._sp_esp_g.value()
        t['ep_lit_pose']     = self._sp_ep_lit.value()
        t['mat_lit_pose']    = self._cb_mat_lit.currentText()
        t['ep_enrobage']     = self._sp_ep_enr.value()
        t['mat_enrobage']    = self._cb_mat_enr.currentText()
        t['mat_remblai']     = self._cb_mat_rem.currentText()
        t['chaussee_inf']    = self._chk_inf.isChecked()
        t['ep_chaussee_inf'] = self._sp_ep_ci.value()
        t['mat_chaussee_inf']= self._cb_mat_ci.currentText()
        t['chaussee_sup']    = self._chk_sup.isChecked()
        t['ep_chaussee_sup'] = self._sp_ep_cs.value()
        t['mat_chaussee_sup']= self._cb_mat_cs.currentText()
        # Écarts saisis : relus seulement en mode manuel (en mode fascicule les
        # champs affichent une valeur dérivée et grisée)
        if self._sp_ecg.isEnabledTo(self):
            t['ecart_gauche'] = self._sp_ecg.value()
            t['ecart_droit']  = self._sp_ecd.value()
        # Réseau, DN, matériau, profondeur ou lit ont pu changer la largeur
        self._updating = True
        try:
            self._sync_ecarts(t)
        finally:
            self._updating = False
        self._refresh_list()
        self._draw()

    # ── Dessin ────────────────────────────────────────────────────────────────

    def _on_canvas_resize(self, _event=None):
        """Le dessin dépend de la taille de la figure (cotes, textes, légende) :
        on le refait quand la fenêtre change de taille, une fois la taille stable."""
        if not HAS_MPL:
            return
        taille = tuple(self._fig.get_size_inches())
        if getattr(self, '_derniere_taille', None) == taille:
            return
        self._derniere_taille = taille
        self._timer_dessin.start()

    def _on_format(self, *_):
        self._format_cle = self._fmt_combo.currentData() or _FORMAT_DEFAUT
        self._draw()

    def _redessiner(self):
        self._derniere_taille = tuple(self._fig.get_size_inches())
        self._draw()

    def _draw(self):
        if not HAS_MPL or not self._tranches:
            return
        try:
            S = _rendre_coupe(self._fig, self._tranches, _cfg_cubature(),
                              getattr(self, '_format_cle', _FORMAT_DEFAUT))
            if getattr(self, '_lbl_info', None) is not None:
                self._lbl_info.setText(i18n.tr('ct_echelle', valeur=S))
        except Exception:
            import traceback
            QgsMessageLog.logMessage(
                "Dessin de la coupe composée impossible :\n"
                + traceback.format_exc(), "CanaPlan", Qgis.MessageLevel.Warning)
            return
        self._canvas.draw()

    # ── Export ────────────────────────────────────────────────────────────────

    def _export(self, fmt):
        ext = fmt.lower()
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.tr('dt_exporter_en', format=fmt.upper()), "",
            f"{fmt.upper()} (*.{ext})"
        )
        if not path:
            return
        if not path.lower().endswith(f'.{ext}'):
            path += f'.{ext}'
        # Export à la taille du papier choisi (polices et traits à l'échelle 1), puis retour à l'écran.
        cle = getattr(self, '_format_cle', _FORMAT_DEFAUT)
        w_mm, h_mm = _FORMATS[cle]
        ancienne = tuple(self._fig.get_size_inches())
        erreur = None
        try:
            self._fig.set_size_inches(w_mm / 25.4, h_mm / 25.4, forward=False)
            _rendre_coupe(self._fig, self._tranches, _cfg_cubature(), cle, export=True)
            self._fig.savefig(path, format=ext, dpi=300 if ext == 'png' else 150,
                              bbox_inches=None, facecolor='white')
        except Exception as e:
            erreur = e
        finally:
            self._fig.set_size_inches(*ancienne, forward=False)
            self._draw()
        if erreur is not None:
            QMessageBox.warning(self, i18n.tr('dt_erreur_export'), str(erreur))
            return
        import os
        from ..tools.notification import export_termine
        export_termine(self.windowTitle(),
                       i18n.tr('msg_fichier_exporte',
                               fichier=os.path.basename(path)), path)

    # ── Persistance ───────────────────────────────────────────────────────────

    def _load_settings(self):
        s = QgsSettings()
        raw = s.value(SETTINGS_KEY, None)
        if raw:
            try:
                self._tranches = json.loads(raw)
            except Exception:
                self._tranches = []

    def _save_settings(self):
        QgsSettings().setValue(SETTINGS_KEY, json.dumps(self._tranches))

    def closeEvent(self, event):
        self._save_settings()
        super().closeEvent(event)


# ─── Fonctions de dessin ──────────────────────────────────────────────────────

def _hrow(*widgets):
    """Retourne un QWidget contenant les widgets côte à côte."""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    h.setSpacing(4)
    for ww in widgets:
        h.addWidget(ww)
    return w


# ─── Dessin de la coupe composée (style « coupe type », légende allégée) ──────
#
# Le dessin est calculé en POINTS (taille réelle de la figure) : textes, traits,
# légendes gardent la même taille à l'écran et à l'export ; seuls les mètres de
# l'axe sont mis à l'échelle. Pas de blindage : les parois sont de simples traits.

_NOIR = '#1E1E1E'
_GRIS = '#666666'


def _choisir_police():
    """Arial (comme la planche PDF), sinon Liberation Sans, sinon DejaVu Sans : une
    seule famille, choisie sans message d'avertissement de matplotlib."""
    if not HAS_MPL:
        return ['sans-serif']
    from matplotlib import font_manager
    for fam in ('Arial', 'Liberation Sans'):
        try:
            font_manager.findfont(FontProperties(family=fam), fallback_to_default=False)
        except Exception:
            trouvee = False
        else:
            trouvee = True
        if trouvee:
            return [fam]
    return ['DejaVu Sans']


_FAM = _choisir_police()

# Coefficient central de taille des textes : il multiplie le facteur d'échelle `fs`
# utilisé à la fois pour mesurer les textes, les tracer et placer cotes, rangées,
# légende et échelle d'affichage (les épaisseurs de trait n'en dépendent pas).
_COEF_TEXTE = 1.25
_PT_PAR_M_ECHELLE = 72.0 / 25.4 * 1000.0   # echelle d'un axe gradué en points

# (motif, clé de traduction du nom, clé du matériau dans la tranche), de haut en bas
_COUCHES = (
    ('enrobe',   'ct_couche_chaussee_sup', 'mat_chaussee_sup'),
    ('gb',       'ct_couche_chaussee_inf', 'mat_chaussee_inf'),
    ('remblai',  'ct_couche_remblai',      'mat_remblai'),
    ('enrobage', 'ct_couche_enrobage',     'mat_enrobage'),
    ('lit',      'ct_couche_lit_pose',     'mat_lit_pose'),
)
_FOND_SECOURS = {'enrobe': '#3B3B3B', 'gb': '#B4B4B4', 'remblai': '#EBD3A0',
                 'enrobage': '#F4EBCB', 'lit': '#E2CC8E', 'tn': '#FFFFFF'}

# Libellés propres à ce dessin (tools/i18n.py n'est pas touché) ; repli : français
_LIB = {
    'fr': {
        'tn': 'TN', 'legende': 'Légende', 'conduite': 'Conduite', 'tranche': 'tranche',
        'profondeur': 'profondeur', 'prof_abr': 'Prof.', 'tr_abr': 'T',
        'terrain': 'Terrain naturel', 'terrain_q': 'TN en trait épais',
        'au_dessus': 'au-dessus de la conduite',
        'regle': 'Profondeur depuis le TN (m)', 'regle_c': 'Prof. / TN (m)',
        'note_prof': 'Profondeur = TN → fil d’eau.',
        'note_fasc': 'Largeur automatique ({fasc}) : écarts = (L − Dext) / 2.',
        'fasc': 'fascicule {n}',
    },
    'en': {
        'tn': 'GL', 'legende': 'Legend', 'conduite': 'Pipe', 'tranche': 'trench',
        'profondeur': 'depth', 'prof_abr': 'Depth', 'tr_abr': 'T',
        'terrain': 'Natural ground', 'terrain_q': 'GL as bold line',
        'au_dessus': 'above the pipe',
        'regle': 'Depth below GL (m)', 'regle_c': 'Depth / GL (m)',
        'note_prof': 'Depth = GL → invert level.',
        'note_fasc': 'Automatic width ({fasc}): clearance = (L − OD) / 2.',
        'fasc': 'fascicule {n}',
    },
    'es': {
        'tn': 'TN', 'legende': 'Leyenda', 'conduite': 'Tubería', 'tranche': 'zanja',
        'profondeur': 'profundidad', 'prof_abr': 'Prof.', 'tr_abr': 'T',
        'terrain': 'Terreno natural', 'terrain_q': 'TN en trazo grueso',
        'au_dessus': 'sobre la tubería',
        'regle': 'Profundidad desde el TN (m)', 'regle_c': 'Prof. / TN (m)',
        'note_prof': 'Profundidad = TN → cota de fondo.',
        'note_fasc': 'Ancho automático ({fasc}): holguras = (L − Dext) / 2.',
        'fasc': 'fascículo {n}',
    },
    'pt': {
        'tn': 'TN', 'legende': 'Legenda', 'conduite': 'Conduta', 'tranche': 'vala',
        'profondeur': 'profundidade', 'prof_abr': 'Prof.', 'tr_abr': 'T',
        'terrain': 'Terreno natural', 'terrain_q': 'TN em traço grosso',
        'au_dessus': 'acima da conduta',
        'regle': 'Profundidade desde o TN (m)', 'regle_c': 'Prof. / TN (m)',
        'note_prof': 'Profundidade = TN → fundo da conduta.',
        'note_fasc': 'Largura automática ({fasc}): folgas = (L − Dext) / 2.',
        'fasc': 'fascículo {n}',
    },
    'de': {
        'tn': 'GOK', 'legende': 'Legende', 'conduite': 'Leitung', 'tranche': 'Graben',
        'profondeur': 'Tiefe', 'prof_abr': 'Tiefe', 'tr_abr': 'G',
        'terrain': 'Gewachsener Boden', 'terrain_q': 'GOK als dicke Linie',
        'au_dessus': 'über der Leitung',
        'regle': 'Tiefe ab GOK (m)', 'regle_c': 'Tiefe / GOK (m)',
        'note_prof': 'Tiefe = GOK → Sohle.',
        'note_fasc': 'Automatische Breite ({fasc}): Abstände = (L − Da) / 2.',
        'fasc': 'Fascicule {n}',
    },
}


_LIB_PAGE = {
    'fr': {'titre': 'Coupe de tranchées composée — ', 'reseau_s': 'Réseau ', 'reseaux_p': 'Réseaux ',
           'tranchee_1': '{n} tranchée', 'tranchee_n': '{n} tranchées',
           'prof_max': 'profondeur max {v} m', 'format': 'Format :',
           'titre_court': 'Tranchées composées — '},
    'en': {'titre': 'Composite trench section — ', 'reseau_s': 'Network ', 'reseaux_p': 'Networks ',
           'tranchee_1': '{n} trench', 'tranchee_n': '{n} trenches',
           'prof_max': 'max depth {v} m', 'format': 'Format:',
           'titre_court': 'Composite trenches — '},
    'es': {'titre': 'Corte de zanjas compuesto — ', 'reseau_s': 'Red ', 'reseaux_p': 'Redes ',
           'tranchee_1': '{n} zanja', 'tranchee_n': '{n} zanjas',
           'prof_max': 'profundidad máx. {v} m', 'format': 'Formato:',
           'titre_court': 'Zanjas compuestas — '},
    'pt': {'titre': 'Corte de valas composto — ', 'reseau_s': 'Rede ', 'reseaux_p': 'Redes ',
           'tranchee_1': '{n} vala', 'tranchee_n': '{n} valas',
           'prof_max': 'profundidade máx. {v} m', 'format': 'Formato:',
           'titre_court': 'Valas compostas — '},
    'de': {'titre': 'Zusammengesetzter Grabenschnitt — ', 'reseau_s': 'Netz ', 'reseaux_p': 'Netze ',
           'tranchee_1': '{n} Graben', 'tranchee_n': '{n} Gräben',
           'prof_max': 'max. Tiefe {v} m', 'format': 'Format:',
           'titre_court': 'Grabenschnitt — '},
}
for _lg, _d in _LIB_PAGE.items():
    _LIB[_lg].update(_d)


def _langue():
    try:
        return i18n.langue()
    except Exception:       # hors QGIS : français
        return 'fr'


def _lib(cle, **kw):
    s = _LIB.get(_langue(), {}).get(cle) or _LIB['fr'].get(cle, cle)
    return s.format(**kw) if kw else s


def _nb(v, dec=2):
    return i18n.nombre(v, dec)


def _mat(s):
    """Matériau pour l'affichage : « 0/31.5 » suit le séparateur décimal de la langue."""
    s = (s or '').strip()
    sep = i18n.nombre(0.5, 1)[1:2]
    return re.sub(r'(\d)\.(\d)', r'\1' + sep + r'\2', s) if sep != '.' else s


@functools.lru_cache(maxsize=4096)
def _lt(s, size, gras=False, brut=False):
    """Largeur d'un texte en points, avec ~6 % de marge : à l'écran, l'arrondi des
    lettres (hinting) rend les petits textes plus larges que leur mesure linéaire."""
    prop = FontProperties(family=_FAM, weight='bold' if gras else 'normal', size=size)
    w, _h, _d = _text_to_path.get_text_width_height_descent(s, prop, False)
    return w if brut else w * _MARGE_TEXTE


_MARGE_TEXTE = 1.06
_CTX = {'rend': None, 'k': 1.0}     # moteur de rendu de la figure en cours (mesure des textes tracés)


def _largeur_rendue(t):
    """Largeur réellement rendue d'un texte déjà posé (points) ; 0 si inconnue."""
    rend = _CTX.get('rend')
    if rend is None:
        return 0.0
    try:
        return t.get_window_extent(rend).width * 72.0 / t.figure.dpi
    except Exception:
        return 0.0


def _txt(ax, x, y, s, size, gras=False, c=_NOIR, ha='center', va='baseline',
         z=12, halo=False, rot=0, fond=False):
    t = ax.text(x, y, s, fontsize=size, fontfamily=_FAM,
                fontweight='bold' if gras else 'normal', color=c, ha=ha, va=va,
                zorder=z, rotation=rot, clip_on=False)
    if halo:
        t.set_path_effects([_pe.withStroke(linewidth=1.1 * _CTX['k'], foreground='white')])
    if fond:
        t.set_bbox(dict(facecolor='white', edgecolor='none', alpha=0.92, pad=0.7))
    return t


def _runs(ax, x, y, runs, P=1.0, va='baseline', z=12):
    """Suite de textes de styles différents, alignée à gauche ; retourne la largeur (pt).
    runs : [(texte, taille, gras, couleur)] ; x, y en unités de l'axe, P = unités par point."""
    xx = x
    for (s, size, gras, c) in runs:
        w = 0.0
        if s:
            t = _txt(ax, xx, y, s, size, gras, c, ha='left', va=va, z=z)
            w = max(_lt(s, size, gras, True), _largeur_rendue(t))   # largeur rendue réelle
        xx += w * P
    return (xx - x) / P


def _tronquer(runs, maxw):
    """Raccourcit une suite de textes pour tenir dans maxw points (… final)."""
    tot = sum(_lt(s, sz, g) for s, sz, g, _c in runs)
    if tot <= maxw:
        return runs
    out, used = [], 0.0
    for (s, sz, g, c) in runs:
        w = _lt(s, sz, g)
        if used + w <= maxw:
            out.append((s, sz, g, c))
            used += w
            continue
        reste = maxw - used - _lt('…', sz, g)
        k = len(s)
        while k > 0 and _lt(s[:k], sz, g) > reste:
            k -= 1
        out.append(((s[:k].rstrip() + '…') if k > 0 else '…', sz, g, c))
        break
    return out


class _Traits:
    """Regroupe les traits par style (une collection par style : rapide)."""

    def __init__(self, ax):
        self.ax = ax
        self.g = {}

    def ligne(self, x1, y1, x2, y2, c=_NOIR, lw=0.5, z=6, ls='-'):
        self.g.setdefault((c, lw, z, ls), []).append([(x1, y1), (x2, y2)])

    def fin(self):
        for (c, lw, z, ls), segs in self.g.items():
            self.ax.add_collection(LineCollection(
                segs, colors=c, linewidths=lw * _CTX['k'], linestyles=ls, zorder=z))
        self.g = {}


def _motif(ax, x, y, w, h, nom, echelle, z, origine=None):
    if w <= 1e-9 or h <= 1e-9:
        return
    if dessiner_motif is not None:
        dessiner_motif(ax, x, y, w, h, nom, echelle, zorder=z, origine=origine)
    else:
        ax.add_patch(mpatches.Rectangle((x, y), w, h, facecolor=_FOND_SECOURS.get(nom, '#DDD'),
                                        edgecolor='none', zorder=z))


# ─── Géométrie ────────────────────────────────────────────────────────────────

def _geometrie(tranches, cfg):
    """Géométrie de chaque tranche (mètres, y vers le haut, TN = 0) et noms des
    fascicules actifs. Mêmes règles que le métré (_ecarts_fascicule)."""
    td, fascs, x_cur = [], [], 0.0
    for t in tranches:
        dn_m = t.get('dn', 300) / 1000.0
        ecg = t.get('ecart_gauche', 0.40)
        ecd = t.get('ecart_droit', 0.40)
        fa = _ecarts_fascicule(t, cfg)
        if fa:
            # Largeur = L du métré : tuyau dessiné à son Dext réel
            ecg = ecd = fa[0]
            dn_m = fa[2]
            if fa[4] not in fascs:
                fascs.append(fa[4])
        r = dn_m / 2.0
        esp = max(0.0, t.get('espace_gauche', 0.0))
        h = t.get('profondeur', 1.80)
        ep_lit = t.get('ep_lit_pose', 0.10)
        ep_enr = t.get('ep_enrobage', 0.15)
        ep_cs = t.get('ep_chaussee_sup', 0.0) if t.get('chaussee_sup') else 0.0
        ep_ci = t.get('ep_chaussee_inf', 0.0) if t.get('chaussee_inf') else 0.0

        x_cur += esp
        xl = x_cur
        xpl = xl + ecg
        xpr = xpl + dn_m
        xr = xpr + ecd
        x_cur = xr

        y_fe = -h
        y_lit_bot = y_fe - ep_lit
        y_enr_top = y_fe + dn_m + ep_enr
        y_rem_top = -(ep_cs + ep_ci)
        rem_h = max(0.0, y_rem_top - y_enr_top)
        y_enr_eff = min(y_enr_top, y_rem_top)

        couches, eps = {}, {}
        if ep_cs > 1e-4:
            couches['enrobe'] = (-ep_cs, ep_cs)
            eps['enrobe'] = ep_cs
        if ep_ci > 1e-4:
            couches['gb'] = (-(ep_cs + ep_ci), ep_ci)
            eps['gb'] = ep_ci
        if rem_h > 1e-4:
            couches['remblai'] = (y_enr_top, rem_h)
            eps['remblai'] = rem_h
        if y_enr_eff - y_fe > 1e-4:
            couches['enrobage'] = (y_fe, y_enr_eff - y_fe)
            eps['enrobage'] = ep_enr
        if ep_lit > 1e-4:
            couches['lit'] = (y_lit_bot, ep_lit)
            eps['lit'] = ep_lit

        td.append(dict(
            t=t, xl=xl, xr=xr, xpl=xpl, xpr=xpr, xpc=xpl + r, w=xr - xl,
            dn_m=dn_m, r=r, ecg=ecg, ecd=ecd, esp=esp, h=h, ep_lit=ep_lit,
            ep_enr=ep_enr, ep_cs=ep_cs, ep_ci=ep_ci, y_fe=y_fe, y_pc=y_fe + r,
            y_lit_bot=y_lit_bot, y_enr_top=y_enr_top, rem_h=rem_h,
            couches=couches, eps=eps))
    return td, fascs


def _segments_profondeur(d):
    """Chaîne de cotes depuis le TN : [(prof_haut, prof_bas)] (chaussées, remblai,
    enrobage au-dessus de la conduite, Ø, lit de pose), sans segment vide."""
    h, dn = d['h'], d['dn_m']
    bornes = [d['ep_cs'], d['ep_cs'] + d['ep_ci'], h - dn - d['ep_enr'], h - dn,
              h, h + d['ep_lit']]
    out, prec = [], 0.0
    for v in bornes:
        v = max(v, prec)
        if v - prec > 1e-4:
            out.append((prec, v))
        prec = v
    return out


# ─── Mise en page en points ───────────────────────────────────────────────────
# Tailles (points, avant facteur fs) ; fs suit la taille de la figure.
_CH_FULL = 44.0     # place à gauche d'une tranche pour la chaîne complète
_RANG_HAUT = 10.0   # écart entre deux rangées d'étiquettes de conduites


def _structure(td, P, fs):
    """Décisions dépendant de la place disponible : chaîne de cotes de chaque
    tranche, rangées des libellés de conduites et des largeurs L."""
    # Chaîne d'épaisseurs de couches sur CHAQUE tranche. À l'extérieur (à gauche) si
    # toutes les tranches ont la place ; sinon à l'INTÉRIEUR pour toutes, le long de la
    # paroi gauche (pas de mélange). 'int' : épaisseurs + « Prof. », 'int_l' : épaisseurs.
    exterieur = all(i == 0 or d['esp'] / P >= (_CH_FULL + 5) * fs for i, d in enumerate(td))
    if exterieur:
        modes = ['full'] * len(td)
    else:
        modes = []
        wl = _lt('0,00', 5.6 * fs)
        for d in td:
            w = d['w'] / P
            need_l = 8.5 * fs + wl + 3 * fs
            modes.append('int' if w >= need_l + 6 * fs + 0.55 * 6.8 * fs + 2 + 0.5 * 6.8 * fs + 2
                         else 'int_l' if w >= need_l else None)

    # libellés de conduites au-dessus du TN : décalés en hauteur s'ils se touchent
    rows_top, ends = [], [-1e9, -1e9, -1e9]
    for d in td:
        t = d['t']
        xm = (d['xl'] + d['xr']) / 2.0 / P
        placed = None
        for txt in (f"{t.get('reseau', 'EU')} Ø{int(t.get('dn', 300))}",
                    f"Ø{int(t.get('dn', 300))}"):
            w = _lt(txt, 7.0 * fs, True)
            for r in range(3):
                if xm - w / 2 >= ends[r] + 6:
                    placed = (r, txt)
                    ends[r] = xm + w / 2
                    break
            if placed:
                break
        rows_top.append(placed)

    # libellés « L = … m » sous la cote de largeur
    rows_l, ends_l = [], [-1e9, -1e9, -1e9]
    for d in td:
        xm = (d['xl'] + d['xr']) / 2.0 / P
        choix = None
        for txt in (f"L = {_nb(d['w'])} m", _nb(d['w'])):
            w = _lt(txt, 7.0 * fs, True)
            for r in range(3):
                if xm - w / 2.0 >= ends_l[r] + 3:
                    choix = (r, txt)
                    ends_l[r] = xm + w / 2.0
                    break
            if choix:
                break
        rows_l.append(choix)
    return dict(modes=modes, rows_top=rows_top, rows_l=rows_l,
                n_top=1 + max([c[0] for c in rows_top if c] or [0]),
                n_l=1 + max([c[0] for c in rows_l if c] or [0]))


def _etendues(td, P, fs, st, ruler_end, max_below):
    xl0, esp0 = td[0]['xl'], td[0]['esp']
    marge_g = (_CH_FULL + 6) if st['modes'][0] == 'full' else 8
    # le repère « TN 0,00 » (à gauche) ne doit pas toucher le libellé de la 1re tranche
    # quand celui-ci est sur la rangée du bas
    dist_tn = 0.0
    r0 = st['rows_top'][0]
    if r0 and r0[0] == 0:
        w0 = _lt(r0[1], 7.0 * fs, True)
        wtn = _lt(_lib('tn') + ' ', 6.6 * fs) + _lt(_nb(0.0), 6.6 * fs, True)
        dist_tn = (18 * fs + wtn + 5 + w0 / 2.0) * P - (td[0]['xr'] - xl0) / 2.0
    xg_a = xl0 - max(esp0, marge_g * fs * P, dist_tn)
    xg_b = td[-1]['xr'] + 12 * fs * P
    x_ruler = xg_a - 14 * fs * P
    wlab = _lt('0,00', 5.6 * fs)
    x_titre = x_ruler - (5 * fs + wlab + 6 * fs) * P
    y_hb = -max(max_below + 11 * fs * P, ruler_end)
    return dict(
        xg_a=xg_a, xg_b=xg_b, x_ruler=x_ruler, x_titre=x_titre, y_hb=y_hb,
        yc1=y_hb - 12 * fs * P, yc2=y_hb - 27 * fs * P,
        x_min=x_titre - 6 * fs * P, x_max=xg_b + 3 * fs * P,
        y_max=(5 * fs + _RANG_HAUT * fs * (st['n_top'] - 1) + 9 * fs) * P,
        y_min=y_hb - (27 + 14 + 10 * (st['n_l'] - 1)) * fs * P)


# ─── Légende compacte (variante B, sans numéros) ──────────────────────────────

def _entrees_legende(td, fascs):
    n = len(td)
    gauche, droite = [], []
    for motif, cle, ckey in _COUCHES:
        idx = [i for i, d in enumerate(td) if motif in d['eps']]
        if not idx:
            continue
        mats = [_mat(td[i]['t'].get(ckey, '')) for i in idx]
        q = ' / '.join(m for m in dict.fromkeys(mats) if m)
        vals = [_nb(td[i]['eps'][motif]) for i in idx]
        sub = 'e = ' + (vals[0] if len(set(vals)) == 1 else ' / '.join(vals)) + ' m'
        if n > 1 and (len(set(vals)) > 1 or len(idx) < n):
            ab = _lib('tr_abr')
            sub += ' (' + ' / '.join(f'{ab}{i + 1}' for i in idx) + ')'
        if motif == 'enrobage':
            sub += ' ' + _lib('au_dessus')
        gauche.append(dict(vign=motif, coul=_NOIR, nom=i18n.tr(cle), q=q, sub=sub))
    for i, d in enumerate(td):
        t = d['t']
        res = t.get('reseau', 'EU')
        mat = _mat(t.get('materiau', ''))
        q = (mat + ' ' if mat else '') + f"Ø{int(t.get('dn', 300))}"
        droite.append(dict(
            vign='pipe', coul=_COUL_RESEAU.get(res, _COUL_RESEAU['EP']),
            nom=f"{_lib('conduite')} {res}", q=q,
            sub=f"{_lib('tranche')} {i + 1} · {_lib('profondeur')} {_nb(d['h'])} m"))
    droite.append(dict(vign='tn', coul=_NOIR, nom=_lib('terrain'),
                       q=_lib('terrain_q'), sub=''))
    note = _lib('note_prof')
    if fascs:
        note += ' ' + _lib('note_fasc', fasc=' / '.join(_lib('fasc', n=f) for f in fascs))
    return gauche, droite, note


def _runs_entree(e, fs):
    """Une seule ligne : nom en gras · matériau · épaisseur."""
    runs = [(e['nom'] + ' ', 6.8 * fs, True, _NOIR)]
    if e['q']:
        runs.append(('· ' + e['q'] + ' ', 6.8 * fs, False, _GRIS))
    if e['sub']:
        runs.append(('· ' + e['sub'], 6.3 * fs, False, '#333333'))
    return runs


def _lignes_entree(e, fs):
    """Deux lignes : nom · matériau, puis épaisseur / détail."""
    l1 = [(e['nom'] + ' ', 6.8 * fs, True, _NOIR)]
    if e['q']:
        l1.append(('· ' + e['q'], 6.8 * fs, False, _GRIS))
    l2 = [(e['sub'], 6.3 * fs, False, '#333333')] if e['sub'] else []
    return l1, l2


def _largeur_runs(runs):
    return sum(_lt(s, z, g) for s, z, g, _c in runs)


def _colonnes(lst, k):
    """Répartit lst en k colonnes de même hauteur (remplies de haut en bas)."""
    r = -(-len(lst) // max(k, 1))
    return [lst[i * r:(i + 1) * r] for i in range(k) if lst[i * r:(i + 1) * r]], r


def _legende_bas(gauche, droite, note, W72, fs):
    """Légende sur toute la largeur sous le dessin, le plus bas (peu de rangées) possible."""
    mrg, fixe, ecart = 10.0, 28 * fs, 16 * fs
    libre_tot = W72 - 2 * mrg

    def larg(col):
        return max(_largeur_runs(_runs_entree(e, fs)) for e in col)

    meilleur = None
    for c1 in range(1, len(gauche) + 1):
        cg, r1 = _colonnes(gauche, c1)
        for c2 in range(1, len(droite) + 1):
            cd, r2 = _colonnes(droite, c2)
            for empile in (False, True):
                if empile:
                    bandes, rows = [cg, cd], r1 + r2
                else:
                    bandes, rows = [cg + cd], max(r1, r2)
                if all(sum(larg(c) + fixe for c in b) + (len(b) - 1) * ecart
                       + (ecart if (not empile and len(b) > 1) else 0) <= libre_tot
                       for b in bandes):
                    cle = (rows, len(cg) + len(cd), empile)
                    if meilleur is None or cle < meilleur[0]:
                        meilleur = (cle, bandes, cg, cd, empile)
    if meilleur is None:
        cg, _r = _colonnes(gauche, 1)
        cd, _r = _colonnes(droite, 1)
        meilleur = (None, [cg, cd], cg, cd, True)
    _cle, bandes, cg, cd, empile = meilleur
    items, row0 = [], 0
    row_h = 13.0 * fs
    haut0 = 4 + 12 * fs
    for bande in bandes:
        nat = [larg(c) for c in bande]
        libre = libre_tot - len(bande) * fixe - (len(bande) - 1) * ecart
        if sum(nat) > libre:
            nat = [w * max(libre, 40.0 * len(bande)) / sum(nat) for w in nat]
        total = sum(nat) + len(bande) * fixe + (len(bande) - 1) * ecart
        if not empile and len(bande) > 1:
            total += ecart
        x = max(mrg, (W72 - total) / 2.0)
        for ci, (c, wt) in enumerate(zip(bande, nat)):
            if not empile and ci == len(cg):
                x += ecart          # espace entre couches et conduites
            for k, e in enumerate(c):
                items.append((x, haut0 + (row0 + k + 0.5) * row_h, e, wt, False))
            x += fixe + wt + ecart
        row0 += max(len(c) for c in bande)
    nl = [note] if _lt(note, 6.0 * fs) <= libre_tot else \
        [_tronquer([(note, 6.0 * fs, False, '#555555')], libre_tot)[0][0]]
    hauteur = haut0 + row0 * row_h + 8 * fs * len(nl) + 6
    return dict(W=W72, hauteur=hauteur, items=items, note=nl, mrg=mrg, mode='bas')


def _legende_droite(gauche, droite, note, W72, H72, fs):
    """Légende en colonne à droite du dessin (None si elle prendrait trop de place)."""
    entrees = gauche + droite
    row_h = 22.0 * fs
    mrg = 6.0
    wtxt = 0.0
    for e in entrees:
        l1, l2 = _lignes_entree(e, fs)
        wtxt = max(wtxt, _largeur_runs(l1), _largeur_runs(l2))
    wp = 28 * fs + wtxt + 2 * mrg
    if wp > 0.40 * W72:
        return None
    lignes_note, cur = [], ''
    for mot in note.split(' '):
        essai = (cur + ' ' + mot).strip()
        if _lt(essai, 6.0 * fs) <= wp - 2 * mrg:
            cur = essai
        else:
            lignes_note.append(cur)
            cur = mot
    lignes_note.append(cur)
    haut0 = 4 + 12 * fs
    items = []
    y = haut0
    for k, e in enumerate(entrees):
        if k == len(gauche):
            y += 6 * fs
        items.append((mrg, y + row_h / 2.0, e, wtxt, True))
        y += row_h
    hauteur = y + 8 * fs * len(lignes_note) + 6
    if hauteur > H72 - 12:
        return None
    return dict(W=wp, hauteur=hauteur, items=items, note=lignes_note, mrg=mrg, mode='droite')


def _dessiner_legende(axl, lg, fs):
    hl, W = lg['hauteur'], lg['W']
    kk = _CTX['k']
    axl.plot([lg['mrg'], W - lg['mrg']], [hl - 3, hl - 3], color='#999999',
             linewidth=0.6 * kk, zorder=3)
    _txt(axl, lg['mrg'], hl - 3 - 9 * fs, _lib('legende'), 8.0 * fs, True, ha='left')
    for (x0, yoff, e, wt, deux) in lg['items']:
        yc = hl - yoff
        vw, vh = 22 * fs, (14 if deux else 10.5) * fs
        if e['vign'] == 'pipe':
            axl.add_patch(mpatches.Rectangle((x0, yc - vh / 2), vw, vh, facecolor='white',
                                             edgecolor='#444444', linewidth=0.6 * kk, zorder=3))
            axl.add_patch(mpatches.Circle((x0 + vw / 2, yc), vh * 0.33, facecolor='white',
                                          edgecolor=e['coul'], linewidth=1.4 * kk, zorder=4))
        else:
            _motif(axl, x0, yc - vh / 2, vw, vh, e['vign'], _PT_PAR_M_ECHELLE * kk, 3)
            axl.add_patch(mpatches.Rectangle((x0, yc - vh / 2), vw, vh, facecolor='none',
                                             edgecolor='#444444', linewidth=0.6 * kk, zorder=6))
        tx = x0 + 28 * fs
        if deux:
            l1, l2 = _lignes_entree(e, fs)
            _runs(axl, tx, yc + 2.7 * fs, _tronquer(l1, wt))
            if l2:
                _runs(axl, tx, yc - 7.0 * fs, _tronquer(l2, wt))
        else:
            _runs(axl, tx, yc - 2.3 * fs, _tronquer(_runs_entree(e, fs), wt))
    n = len(lg['note'])
    for k, ligne in enumerate(lg['note']):
        _txt(axl, lg['mrg'], 4 + (n - 1 - k) * 8 * fs, ligne, 6.0 * fs, c='#555555',
             ha='left', va='baseline')


# ─── Dessin principal ─────────────────────────────────────────────────────────

def _resoudre(td, fs, avail_w, avail_h, ruler_end, max_below):
    """Plus grande échelle (points par mètre) qui fait tenir tout le dessin dans la zone."""
    P, st = 0.01, None
    for k in range(18):
        if k < 8:
            st = _structure(td, P, fs)
        ext = _etendues(td, P, fs, st, ruler_end, max_below)
        ppm = min(avail_w / (ext['x_max'] - ext['x_min']),
                  avail_h / (ext['y_max'] - ext['y_min']))
        Pn = 1.0 / max(ppm, 4.0)
        conv = abs(Pn - P) < 1e-5 * P
        P = Pn
        if conv and k >= 8:
            break
    ext = _etendues(td, P, fs, st, ruler_end, max_below)
    ppm = 1.0 / P
    w_pt = min((ext['x_max'] - ext['x_min']) * ppm, avail_w)
    h_pt = min((ext['y_max'] - ext['y_min']) * ppm, avail_h)
    return dict(P=P, st=st, ext=ext, w_pt=w_pt, h_pt=h_pt)


# Formats de page (mm) : clés identiques à celles de la coupe transversale.
_FORMATS = {
    'a4_paysage':  (297.0, 210.0),
    'a3_paysage':  (420.0, 297.0),
    'a4_portrait': (210.0, 297.0),
    'a3_portrait': (297.0, 420.0),
}
_FORMAT_DEFAUT = 'a4_paysage'
_FS_PAGE = 1.55          # taille de texte du dessin à l'échelle papier (écran A4 : ≈ 1,32 comme validé)
_MARGE_PAGE_MM = 8.0     # marge latérale de la page
_HAUT_MM = 6.0           # haut de la page -> en-tête
_BAS_PAGE_MM = 6.0       # bas du pied -> bas de la page
_ECART_CORPS_MM = 3.0    # entre l'en-tête / le pied et le corps du dessin
_BANDE_MM = 6.0          # bande de l'échelle graphique, au-dessus du pied
_ECHELLES = (5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 150, 200, 250, 500, 1000, 2000, 5000)


def _libelle_format(cle):
    """« A4 paysage » dans la langue courante (clés i18n de la coupe transversale)."""
    format_court, orientation = cle.split('_')
    return i18n.tr('ct_format_paysage' if orientation == 'paysage' else 'ct_format_portrait',
                   format=format_court.upper())


def _nom_projet():
    """Titre QGIS ; à défaut le nom du .bet ouvert (un projet CanaPlan est un .bet)."""
    nom = QgsProject.instance().title()
    if not nom:
        try:
            from ..tools.projet_bet import current_bet_name
            nom = current_bet_name()
        except Exception as err:
            from ..tools import errlog
            errlog.ignored(err, "coupe_tranchee_composee_dialog._nom_projet")
    return nom or "—"


def _titre_segments(reseaux, langue, w_mm, nom_projet):
    """Titre de l'en-tête. L'en-tête réduit le titre jusqu'à 11 pt puis le TRONQUE : sur une page
    étroite (portrait) on essaie donc trois formulations, de la plus complète à la plus courte,
    et on garde la première dont la largeur estimée tient à 11 pt."""
    if not reseaux:
        return [(_lib('titre').rstrip(' —'), 'b', cart.NOIR)]
    res = cart.segments_reseaux(reseaux, langue=langue)
    mot = _lib('reseau_s' if len(reseaux) == 1 else 'reseaux_p')
    variantes = [[(_lib('titre'), 'b', cart.NOIR), (mot, 'b', cart.NOIR)] + res,
                 [(_lib('titre'), 'b', cart.NOIR)] + res,
                 [(_lib('titre_court'), 'b', cart.NOIR)] + res]
    return cart.titre_qui_tient(variantes, w_mm, projet=nom_projet,
                                date=datetime.date.today().strftime('%d/%m/%Y'),
                                reseaux=reseaux, mx=_MARGE_PAGE_MM, langue=langue)


def _params_cartouche(tranches, nom_projet, w_mm):
    """Arguments de l'en-tête et du pied (tools/cartouche_mpl).

    Titre : « Coupe de tranchées composée — Réseaux EU · EP · AEP » (réseaux présents seulement) ;
    sous-titre : projet, nombre de tranchées, profondeur maximale."""
    langue = _langue()
    ordre = ('EU', 'EP', 'AEP')
    codes = []
    for t in tranches:
        c = t.get('reseau')
        if c and c not in codes:
            codes.append(c)
    codes.sort(key=lambda c: ordre.index(c) if c in ordre else len(ordre))
    reseaux = [{'code': c} for c in codes]
    titre = _titre_segments(reseaux, langue, w_mm, nom_projet)
    gris = '#333333'
    n = len(tranches)
    sous = [(cart.texte('projet', langue) + ' ', 'n', gris), (nom_projet, 'b', gris)]
    sous.append((' · ' + _lib('tranchee_1' if n == 1 else 'tranchee_n', n=n), 'n', gris))
    pmax = max([float(t.get('profondeur', 0.0)) for t in tranches] or [0.0])
    sous.append((' · ' + _lib('prof_max', v=_nb(pmax)), 'n', gris))
    date = datetime.date.today().strftime('%d/%m/%Y')
    entete = dict(titre_segments=titre, sous_titre_segments=sous, projet=nom_projet, date=date,
                  reseaux=reseaux, mx=_MARGE_PAGE_MM, langue=langue)
    pied = dict(projet=nom_projet, objet_segments=titre, date=date, mx=_MARGE_PAGE_MM,
                langue=langue, projet_court=nom_projet)
    return entete, pied


def _caler(td, fs, k, aw, ah, ruler_end, max_below, res):
    """Échelle d'impression normalisée : la première de _ECHELLES au moins égale à l'échelle
    maximale qui tient, pourvu que le dessin tienne vraiment (la structure dépend de l'échelle)."""
    s_fit = res['P'] * k * _PT_PAR_M_ECHELLE
    for S in _ECHELLES:
        if S < s_fit * (1.0 - 1e-6):
            continue
        P = S / (k * _PT_PAR_M_ECHELLE)
        st = _structure(td, P, fs)
        ext = _etendues(td, P, fs, st, ruler_end, max_below)
        w_pt = (ext['x_max'] - ext['x_min']) / P
        h_pt = (ext['y_max'] - ext['y_min']) / P
        if w_pt <= aw + 0.5 and h_pt <= ah + 0.5:
            return dict(P=P, st=st, ext=ext, w_pt=w_pt, h_pt=h_pt, S=S)
    out = dict(res)
    out['S'] = int(math.ceil(s_fit))       # hors liste : échelle affichée arrondie
    return out


def _echelle_graphique(ax, W, H, k, y_haut, S, mx):
    """Échelle graphique alternée noir/blanc (≤ 30 mm) en haut de la bande y_haut (mm depuis le haut)."""
    total = 0.1
    for total in (50, 20, 10, 5, 2, 1, .5, .2, .1):
        if total * 1000.0 / S <= 30.0:
            break
    long_mm = total * 1000.0 / S
    gx = W - mx - 4.0 - long_mm
    sg = long_mm / 5.0
    yb = y_haut + 3.6
    for i in range(5):
        ax.add_patch(mpatches.Rectangle(
            (gx + i * sg, H - (yb + 1.4)), sg, 1.4, facecolor=_NOIR if i % 2 == 0 else '#FFFFFF',
            edgecolor=_NOIR, linewidth=0.43 * k, zorder=3))
    fsz = 6.5 * k
    ax.text(gx, H - (y_haut + 3.0), '0', fontsize=fsz, fontfamily=_FAM, color='#333333',
            ha='center', va='baseline', zorder=4)
    lab = (_nb(total, 1) if total < 1 else '%d' % total) + ' m'
    ax.text(gx + long_mm, H - (y_haut + 3.0), lab, fontsize=fsz, fontfamily=_FAM, color='#333333',
            ha='center', va='baseline', zorder=4)


def _rendre_coupe(fig, tranches, cfg, cle_format=_FORMAT_DEFAUT, export=False):
    """Dessine la page : en-tête, coupe + légende, échelle graphique, pied.

    Écran : la page papier est affichée en entier, rétrécie d'un facteur k pour tenir dans la
    figure (fond gris autour) ; export : la figure a la taille du papier (k = 1). Même code,
    donc l'écran est un aperçu fidèle de l'export. Retourne l'échelle d'impression (dénominateur)."""
    fig.clear()
    w_mm, h_mm = _FORMATS.get(cle_format, _FORMATS[_FORMAT_DEFAUT])
    Wi, Hi = fig.get_size_inches()
    W72, H72 = Wi * 72.0, Hi * 72.0
    k = 1.0 if export else max(0.2, min(Wi / (w_mm / 25.4), Hi / (h_mm / 25.4)))
    _CTX['k'] = k
    s_mm = 72.0 / 25.4 * k                       # points de la figure par mm papier
    pw, ph = w_mm * s_mm, h_mm * s_mm
    px, py = (W72 - pw) / 2.0, (H72 - ph) / 2.0
    fig.set_facecolor('#ffffff' if export else '#dcdcdc')
    fs = _FS_PAGE * k
    cart.HINTING = not export          # export : largeurs exactes, pas de correction de hinting
    try:
        _CTX['rend'] = (None if export else RendererAgg(int(Wi * fig.dpi) + 1, int(Hi * fig.dpi) + 1, fig.dpi))
    except Exception:
        _CTX['rend'] = None

    # page (fond blanc, en mm papier, y vers le haut) ; ajoutée la première : dessous
    axp = fig.add_axes([px / W72, py / H72, pw / W72, ph / H72])
    axp.set_xlim(0, w_mm)
    axp.set_ylim(0, h_mm)
    axp.axis('off')
    axp.add_patch(mpatches.Rectangle((0, 0), w_mm, h_mm, facecolor='white',
                                     edgecolor='none' if export else '#b0b0b0',
                                     linewidth=0.5 * k, zorder=0))

    fmt_court = cle_format.split('_')[0].upper()
    ent_kw, pied_kw = _params_cartouche(tranches, _nom_projet(), w_mm)
    h_ent = cart.hauteur_entete(w_mm, **ent_kw)
    h_pied = cart.hauteur_pied(w_mm, echelle_txt=cart.echelle_segments(20, fmt_court), **pied_kw)
    top_mm = _HAUT_MM + h_ent + _ECART_CORPS_MM
    bot_mm = h_mm - _BAS_PAGE_MM - h_pied - _ECART_CORPS_MM - _BANDE_MM
    # corps de la page (entre en-tête et bande d'échelle), en points de la figure
    bx, bw = px + _MARGE_PAGE_MM * s_mm, (w_mm - 2 * _MARGE_PAGE_MM) * s_mm
    bh = max((bot_mm - top_mm) * s_mm, 80.0)
    by = py + (h_mm - bot_mm) * s_mm
    marge = 2.0 * k

    td, fascs = _geometrie(tranches, cfg)
    gauche, droite, note = _entrees_legende(td, fascs)
    max_below = max(d['h'] + d['ep_lit'] for d in td)
    ruler_end = math.ceil(max_below / 0.1 - 1e-9) * 0.1

    # A : légende compacte sous le dessin ; B : légende en colonne à droite.
    # On garde la disposition qui donne le plus grand dessin.
    lg = _legende_bas(gauche, droite, note, bw, fs)
    aw, ah = max(bw - 2 * marge, 60.0), max(bh - lg['hauteur'] - 2 * marge - 4.0 * k, 60.0)
    res = _resoudre(td, fs, aw, ah, ruler_end, max_below)
    lgd = _legende_droite(gauche, droite, note, bw, bh, fs)
    if lgd is not None:
        awd, ahd = max(bw - 2 * marge - lgd['W'] - 10.0 * k, 60.0), max(bh - 2 * marge, 60.0)
        resd = _resoudre(td, fs, awd, ahd, ruler_end, max_below)
        if resd['P'] < res['P'] * 0.97:       # plus grand de plus de 3 %
            lg, res, aw, ah = lgd, resd, awd, ahd
    res = _caler(td, fs, k, aw, ah, ruler_end, max_below, res)
    P, st, ext, S = res['P'], res['st'], res['ext'], res['S']
    w_pt, h_pt = res['w_pt'], res['h_pt']
    hl = lg['hauteur']

    if lg['mode'] == 'bas':
        gauche_ax = bx + (bw - w_pt) / 2.0
        bloc = h_pt + 4.0 * k + hl
        leg_bas = by + max(0.0, (bh - bloc) / 2.0)
        bas_ax = leg_bas + hl + 4.0 * k
        pos_leg = [bx / W72, leg_bas / H72, bw / W72, hl / H72]
    else:
        bloc = w_pt + 10.0 * k + lg['W']
        gauche_ax = bx + max(0.0, (bw - bloc) / 2.0)
        bas_ax = by + (bh - h_pt) / 2.0
        pos_leg = [(gauche_ax + w_pt + 10.0 * k) / W72, (by + max(0.0, (bh - hl) / 2.0)) / H72,
                   lg['W'] / W72, hl / H72]

    ax = fig.add_axes([gauche_ax / W72, bas_ax / H72, w_pt / W72, h_pt / H72])
    ax.set_aspect('equal', adjustable='box')
    ax.axis('off')
    ax.set_xlim(ext['x_min'], ext['x_max'])
    ax.set_ylim(ext['y_min'], ext['y_max'])
    # échelle d'impression effective : 1 m de l'axe = 1000/S mm sur le papier
    echelle = _PT_PAR_M_ECHELLE * P * k
    _dessiner_coupe(ax, td, P, fs, st, ext, echelle)

    axl = fig.add_axes(pos_leg)
    axl.set_xlim(0, lg['W'])
    axl.set_ylim(0, hl)
    axl.axis('off')
    _dessiner_legende(axl, lg, fs)

    # en-tête, échelle graphique et pied (axes de la page, en mm papier)
    cart.dessiner_entete(axp, w_mm, _HAUT_MM, k, h_page=h_mm, **ent_kw)
    _echelle_graphique(axp, w_mm, h_mm, k, bot_mm + 0.5, S, _MARGE_PAGE_MM)
    cart.dessiner_pied(axp, w_mm, h_mm - _BAS_PAGE_MM, k, h_page=h_mm,
                       echelle_txt=cart.echelle_segments(S, fmt_court), **pied_kw)
    return S


def _rect_cercle(x0, x1, y0, y1, cx, cy, r):
    """Vrai si le rectangle touche le cercle (mêmes unités)."""
    px, py = min(max(cx, x0), x1), min(max(cy, y0), y1)
    return (px - cx) ** 2 + (py - cy) ** 2 < r * r


def _chaine_epaisseurs(ax, tr, d, P, fs, interieur):
    """Trait de cote vertical avec ticks obliques et l'épaisseur de chaque couche
    réellement dessinée, centrée dans sa hauteur (décalée avec un petit trait de rappel
    si la couche est trop fine, sans chevaucher sa voisine). Retourne la largeur
    maximale des valeurs (pt)."""
    m = lambda v: v * fs * P
    segs = _segments_profondeur(d)
    if not segs:
        return 0.0
    size = 5.6 * fs
    xl = d['xl']
    xc = xl + m(5) if interieur else xl - m(8)
    deps = [0.0] + [b for _a, b in segs]
    for dp in deps:
        if not interieur:
            tr.ligne(xl, -dp, xc, -dp, '#888888', 0.4, 4, ls=(0, (2, 1.6)))
        _tick(tr, xc, -dp, P, fs)
    tr.ligne(xc, 0.0, xc, -deps[-1], _NOIR, 0.5, 6)
    vals = [_nb(b0 - a0) for a0, b0 in segs]
    wmax = max(_lt(v, size) for v in vals)
    bas = deps[-1] / P
    sep = 1.1 * size
    want = [(a0 + b0) / 2.0 / P for a0, b0 in segs]
    pos = list(want)
    for _ in range(3):                      # écarte les valeurs trop proches
        for i in range(len(pos)):
            pos[i] = max(pos[i], pos[i - 1] + sep if i else sep / 2.0)
        for i in range(len(pos) - 1, -1, -1):
            pos[i] = min(pos[i], (pos[i + 1] - sep) if i < len(pos) - 1 else bas - sep / 2.0)
    sgn = 1 if interieur else -1
    xtxt = xc + sgn * m(3.5)
    rp, ccx, ccy = d['r'] / P, (d['xpc'] - xl) / P, (d['h'] - d['r']) / P
    for v, w0, p in zip(vals, want, pos):
        if p < 0 or p > bas:
            continue
        if interieur:
            x0 = (xtxt - xl) / P
            if _rect_cercle(x0, x0 + _lt(v, size), p - 0.5 * size, p + 0.5 * size,
                            ccx, ccy, rp + 3):
                continue                    # la valeur toucherait la conduite
        if abs(p - w0) > 0.3 * size:
            tr.ligne(xc, -w0 * P, xtxt - sgn * m(0.5), -p * P, '#888888', 0.4, 10)
        _txt(ax, xtxt, -p * P, v, size, c='#222222', ha='left' if interieur else 'right',
             va='center', halo=True, z=10)
    return wmax


def _tick(tr, x, y, P, fs, c=_NOIR, lw=0.5, z=6):
    a = 2.3 * fs * P
    tr.ligne(x - a, y - a, x + a, y + a, c, lw, z)


def _cote_h(tr, x1, x2, y, P, fs, c=_NOIR, lw=0.5):
    tr.ligne(x1, y, x2, y, c, lw, 6)
    _tick(tr, x1, y, P, fs, c, lw)
    _tick(tr, x2, y, P, fs, c, lw)


def _libre(occ, a, b, marge=2.0):
    return all(b + marge <= o1 or a - marge >= o2 for (o1, o2) in occ)


def _dessiner_coupe(ax, td, P, fs, st, ext, echelle):
    tr = _Traits(ax)
    m = lambda v: v * fs * P            # points mis à l'échelle de la figure -> mètres
    xg_a, xg_b, y_hb = ext['xg_a'], ext['xg_b'], ext['y_hb']
    n = len(td)

    # terrain naturel hachuré d'un seul tenant (les tranches sont dessinées par-dessus)
    _motif(ax, xg_a, y_hb, xg_b - xg_a, -y_hb, 'tn', echelle, 1, (xg_a, 0.0))

    # ── tranches : couches, conduite, parois ─────────────────────────────────
    for d in td:
        t = d['t']
        xl, xr = d['xl'], d['xr']
        coul = _COUL_RESEAU.get(t.get('reseau'), _COUL_RESEAU['EP'])
        for motif, (yb, hh) in d['couches'].items():
            _motif(ax, xl, yb, d['w'], hh, motif, echelle, 2, (xl, 0.0))
        bornes = {0.0}
        for (yb, hh) in d['couches'].values():
            bornes.update((yb, yb + hh))
        for yy in sorted(bornes):
            if d['y_lit_bot'] + 1e-6 < yy < -1e-6:
                tr.ligne(xl, yy, xr, yy, '#555555', 0.45, 3)
        if 'enrobage' in d['couches']:
            yg = d['y_fe'] + d['dn_m']
            tr.ligne(xl + m(4), yg, xr - m(4), yg, '#7A6230', 0.45, 3, ls=(0, (2.5, 2)))
        rp = d['r'] / P
        lw = (2.0 if rp >= 8.5 else (1.3 if rp >= 4.5 else 1.0)) * _CTX['k']
        ax.add_patch(mpatches.Circle((d['xpc'], d['y_pc']), max(d['r'] - 0.5 * lw * P, 0.8 * P),
                                     facecolor='white', edgecolor=coul, linewidth=lw, zorder=5))
        if rp >= 8.5:
            s = f"Ø{int(t.get('dn', 300))}"
            sz = min(6.6 * fs, rp * 0.5)
            if _lt(s, sz, True) + 2 * lw + 5 * _CTX['k'] <= 2 * rp:
                _txt(ax, d['xpc'], d['y_pc'] - 0.3 * P, s, sz, True, coul, va='center', z=6)
        ax.plot([xl, xl, xr, xr], [0.0, d['y_lit_bot'], d['y_lit_bot'], 0.0],
                color=_NOIR, linewidth=0.9 * _CTX['k'], zorder=6, solid_joinstyle='miter')

    # ── TN épais + repère ────────────────────────────────────────────────────
    ax.plot([xg_a, xg_b], [0.0, 0.0], color=_NOIR, linewidth=1.5 * _CTX['k'], zorder=7,
            solid_capstyle='butt')
    xt = xg_a + m(11)
    ax.add_patch(mpatches.Polygon([(xt - m(3.1), m(5.4)), (xt + m(3.1), m(5.4)), (xt, 0.0)],
                                  closed=True, facecolor=_NOIR, edgecolor='none', zorder=8))
    _runs(ax, xg_a + m(18), m(2.2), [(_lib('tn') + ' ', 6.6 * fs, False, _NOIR),
                                     (_nb(0.0), 6.6 * fs, True, _NOIR)], P, va='baseline')

    # ── règle de profondeur depuis le TN ─────────────────────────────────────
    xr_ = ext['x_ruler']
    prof_max = max(d['h'] + d['ep_lit'] for d in td)
    fin = math.ceil(prof_max / 0.1 - 1e-9) * 0.1
    tr.ligne(xr_, 0.0, xr_, -fin, _NOIR, 0.8, 6)
    for k in range(int(round(fin / 0.1)) + 1):
        dep = k * 0.1
        maj = k % 5 == 0
        tr.ligne(xr_, -dep, xr_ + m(8 if maj else 4), -dep, _NOIR, 0.8 if maj else 0.5, 6)
        if maj:
            _txt(ax, xr_ - m(3), -dep - m(2), _nb(dep), 5.6 * fs, c='#333333', ha='right')
    tr.ligne(xr_, 0.0, xg_a, 0.0, '#555555', 0.5, 6, ls=(0, (3, 2)))
    lon = fin / P
    for cle in ('regle', 'regle_c'):
        s = _lib(cle)
        if _lt(s, 6.6 * fs) + 8 <= lon:
            _txt(ax, ext['x_titre'], -fin / 2.0, s, 6.6 * fs, c='#444444', va='center', rot=90)
            break

    # ── cotes de profondeur : épaisseurs de couches + « Prof. X m » ─────────────
    for d, mode in zip(td, st['modes']):
        if not mode:
            continue
        coul = _COUL_RESEAU.get(d['t'].get('reseau'), _COUL_RESEAU['EP'])
        xl, y_fe = d['xl'], d['y_fe']
        interieur = mode != 'full'
        wmax = _chaine_epaisseurs(ax, tr, d, P, fs, interieur)
        if mode == 'int_l':
            continue
        size = 6.8 * fs
        xt = xl + m(8.5) + wmax * P + m(6) if interieur else xl - m(33)
        tr.ligne(xt, 0.0, xt, y_fe, _NOIR, 0.5, 6)
        _tick(tr, xt, 0.0, P, fs)
        _tick(tr, xt, y_fe, P, fs)
        tr.ligne(xt, y_fe, d['xpc'], y_fe, coul, 0.7, 6, ls=(0, (3, 2)))
        a = m(3.1)
        ax.add_patch(mpatches.Polygon([(xt - a, y_fe + m(5.4)), (xt + a, y_fe + m(5.4)),
                                       (xt, y_fe)], closed=True, facecolor=coul,
                                      edgecolor='none', zorder=7))
        hpt = d['h'] / P
        cx = (xt - xl) / P + 0.55 * size + 2          # axe du texte vertical (pt depuis xl)
        for s_ in (f"{_lib('prof_abr')} {_nb(d['h'])} m", f"{_nb(d['h'])} m"):
            long_ = _lt(s_, size, True)
            if long_ + 10 > hpt or (interieur and cx + 0.5 * size > d['w'] / P - 2):
                continue
            ok = None
            for yc in ((hpt / 2.0, long_ / 2.0 + 8, hpt - long_ / 2.0 - 8) if interieur
                       else (hpt / 2.0,)):
                if interieur and _rect_cercle(
                        cx - 0.5 * size, cx + 0.5 * size, yc - long_ / 2.0, yc + long_ / 2.0,
                        (d['xpc'] - xl) / P, (d['h'] - d['r']) / P, d['r'] / P + 3):
                    continue
                ok = yc
                break
            if ok is not None:
                _txt(ax, xl + cx * P if interieur else xt - m(4.5), -ok * P, s_, size, True,
                     '#000000', va='center', rot=90, halo=True, z=10)
                break

    # ── cotes de largeur (bas) ───────────────────────────────────────────────
    yc1, yc2 = ext['yc1'], ext['yc2']
    occ_haut, occ_bas = [], []          # intervalles x (points) déjà occupés
    for d, rl in zip(td, st['rows_l']):
        t = d['t']
        coul = _COUL_RESEAU.get(t.get('reseau'), _COUL_RESEAU['EP'])
        xl, xr, xpl, xpr = d['xl'], d['xr'], d['xpl'], d['xpr']
        yF = d['y_lit_bot']
        for x in (xl, xpl, xpr, xr):
            haut = yc2 + m(2.5) if x in (xl, xr) else yc1 + m(2.5)
            tr.ligne(x, yF - m(2), x, haut, '#777777', 0.4, 2, ls=(0, (1.2, 1.2)))
        _cote_h(tr, xl, xr, yc1, P, fs)
        _cote_h(tr, xl, xr, yc2, P, fs)
        sz = 6.0 * fs
        segs = [(xl, xpl, _nb(d['ecg']), False, 'g'), (xpl, xpr, 'Ø ' + _nb(d['dn_m']), True, 'm'),
                (xpr, xr, _nb(d['ecd']), False, 'd')]
        for (a, b, s, est_d, pos) in sorted(segs, key=lambda z: z[4] != 'm'):
            w = _lt(s, sz, est_d)
            xm = (a + b) / 2.0 / P
            c = coul if est_d else '#000000'
            if w + 3 <= (b - a) / P and _libre(occ_haut, xm - w / 2, xm + w / 2, 1.0):
                _txt(ax, (a + b) / 2.0, yc1 + m(2), s, sz, est_d, c, va='baseline', z=9)
                occ_haut.append((xm - w / 2, xm + w / 2))
                continue
            cands = []
            if pos == 'g':
                cands.append(('h', xl - m(2), 'right', xl / P - 2 - w, xl / P - 2))
            if pos == 'd':
                cands.append(('h', xr + m(2), 'left', xr / P + 2, xr / P + 2 + w))
            cands.append(('b', (a + b) / 2.0, 'center', xm - w / 2, xm + w / 2))
            for (zone, xx, ha, a1, b1) in cands:
                occ = occ_haut if zone == 'h' else occ_bas
                if _libre(occ, a1, b1, 1.0):
                    if zone == 'h':
                        _txt(ax, xx, yc1 + m(2), s, sz, est_d, c, ha=ha, va='baseline', z=9)
                    else:
                        _txt(ax, xx, yc1 - m(3.5), s, sz, est_d, c, ha=ha, va='top', z=9,
                             fond=True)
                    occ.append((a1, b1))
                    break
        if rl:
            r, s = rl
            _txt(ax, (xl + xr) / 2.0, yc2 - m(3.5 + 10 * r), s, 7.0 * fs, True, '#000000',
                 va='top', z=9)
    for i in range(1, n):
        a, b = td[i - 1]['xr'], td[i]['xl']
        if b - a < 0.004:
            continue
        for x in (a, b):
            tr.ligne(x, yc1 - m(3), x, yc2 + m(2.5), '#AAAAAA', 0.4, 2, ls=(0, (1.2, 1.2)))
        tr.ligne(a, yc2, b, yc2, '#888888', 0.5, 6)
        _tick(tr, a, yc2, P, fs, '#888888')
        _tick(tr, b, yc2, P, fs, '#888888')
        s = _nb(td[i]['esp']) + ' m'
        if _lt(s, 6.0 * fs) + 4 <= (b - a) / P:
            _txt(ax, (a + b) / 2.0, yc2 + m(2), s, 6.0 * fs, c=_GRIS, va='baseline', z=9)

    # ── libellés de conduites au-dessus du TN (couleur du réseau, sans pastille) ──
    for d, rl in zip(td, st['rows_top']):
        if not rl:
            continue
        row, txt = rl
        coul = _COUL_RESEAU.get(d['t'].get('reseau'), _COUL_RESEAU['EP'])
        _txt(ax, (d['xl'] + d['xr']) / 2.0, m(5 + _RANG_HAUT * row), txt, 7.0 * fs, True, coul,
             va='baseline')
    tr.fin()
