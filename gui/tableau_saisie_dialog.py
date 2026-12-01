# gui/tableau_saisie_dialog.py

import re
from collections import deque
from contextlib import contextmanager

from qgis.core import NULL, Qgis, QgsMessageLog, QgsPointXY, QgsRectangle
from qgis.gui import QgsMapCanvas
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QTabWidget, QTableWidget,
    QTableWidgetItem, QPushButton, QComboBox, QLabel, QLineEdit,
    QWidget, QAbstractItemView, QApplication, QGroupBox, QSplitter,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QKeySequence

from ..tools import i18n, layer_ok as _layer_ok
from ..tools import reseaux as R
from ..tools.spatial_utils import nearest_point_feature, rect_request
from ..tools.stareau_values import materiaux_labels as _materiaux_labels
from .chain_profile_widget import ChainProfileWidget

# Liste partagee avec la Configuration rapide et l'export StaR-Eau
# (tools/stareau_values.MATERIAUX_CONDUITE) : un materiau saisi ici doit
# donner le meme libelle qu'ailleurs, sinon la synthese de cubature groupee
# par materiau se scinde en deux lignes pour un meme materiau.
_MATERIAUX = _materiaux_labels()
_SNAP_TOL = 0.5  # m : tolérance de proximité regard/tabouret <-> extrémité conduite

_NUM_TOKEN_RE = re.compile(r'[+-]?\d*\.?\d+')

_COLOR_MISSING = QColor(181, 50, 42)
_COLOR_DERIVED = QColor(128, 128, 128)

_TAG = 'CanaPlan'
_UNDO_MAX = 200   # opérations conservées dans la pile d'annulation


def _fnum(val):
    """Extrait un float depuis une valeur QGIS (gère NULL)."""
    if val is None or val == NULL:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _parse_num(text):
    """Parse un texte de cellule en float (accepte virgule, sommes type '1-0.25')."""
    if text is None:
        return None
    txt = text.replace(',', '.').replace(' ', '').strip()
    if not txt:
        return None
    tokens = _NUM_TOKEN_RE.findall(txt)
    if not tokens:
        return None
    try:
        return sum(float(t) for t in tokens)
    except ValueError:
        return None


def _fmt(val, decimals=2):
    return '' if val is None else f'{val:.{decimals}f}'


def _sval(val, default='—'):
    if val is None or val == NULL:
        return default
    s = str(val).strip()
    return s if s else default


# ── Définition des colonnes par rôle ────────────────────────────────────────
# (nom_champ, libellé, decimales_ou_None)  ; nom_champ commençant par '__' = colonne calculée/non liée
REGARD_COLS = [
    ('nom',        i18n.tr('col_nom'),        None),
    ('tn',         i18n.tr('col_tn'),         3),
    ('profondeur', i18n.tr('col_profondeur'),     2),
    ('fe_radier',  i18n.tr('col_fe_radier'),  3),
    ('diametre',   i18n.tr('col_diametre'),      0),
]
TABOURET_COLS = [
    ('nom',        i18n.tr('col_nom'),        None),
    ('tn',         i18n.tr('col_tn'),         3),
    ('profondeur', i18n.tr('col_profondeur'),     2),
    ('fe_entree',  i18n.tr('col_fe_entree'),  3),
    ('diametre',   i18n.tr('col_diametre'),      0),
]
_FE_FIELD = {'regard': 'fe_radier', 'tabouret': 'fe_entree'}
# AEP : colonne Type en plus, sur les nœuds comme sur les terminaux.
_TYPE_COL = ('type', i18n.tr('col_type'), None)


class TableauSaisieDialog(QDialog):
    """
    Tableau de saisie groupée : tous les regards, tabourets, conduites et
    branchements d'un réseau (EU ou EP) dans une seule fenêtre, éditables
    cellule par cellule. Onglets par type d'ouvrage.
    """

    # Clés i18n, traduites à l'affichage
    ROLE_LABELS = {
        'regard': 'qc_regards', 'tabouret': 'qc_tabourets',
        'conduite': 'qc_conduites', 'branchement': 'qc_branchements',
    }

    def __init__(self, couches_eu, couches_ep, iface=None, parent=None,
                 couches_aep=None):
        super().__init__(parent)
        self.iface = iface
        self.couches = {'EU': couches_eu, 'EP': couches_ep}
        if couches_aep:
            self.couches['AEP'] = couches_aep
        self.reseau = 'EU'
        self._updating = False
        self._undoing = False
        self._item_registry = {}   # (role, fid, fname) -> QTableWidgetItem
        self._combo_registry = {}  # (role, fid) -> QComboBox (matériau)
        self._col_index = {}       # role -> {fname: col}
        self._cond_state = {}      # fid conduite -> état (mode, amont, aval, items...)
        self._branch_state = {}    # fid branchement -> état (mode, tab, cond_fid, items...)
        self._branch_by_cond = {}  # fid conduite -> [fid branchement piqués dessus]
        self._in_piquage = False   # garde anti-récursion des cascades de piquage
        self._sort_state = {}      # role -> (col, ascendant)
        self._ref_courante = None  # (role, fid) visé par le panneau d'aperçu
        self._undo_stack = []      # [[{'layer','role','fid','fname','old'}, ...]]
        self._op_depth = 0         # imbrication des opérations groupées
        self._op_layers = []       # couches mises en édition par l'opération
        self._op_undo = {}         # (layer_id, fid, fname) -> entrée d'annulation
        self._op_record = True
        self._batch_items = []
        self._batch_table = None
        self._chain_nodes = None      # [(role, fid), ...] regard1 -> ... -> regard2
        self._chain_segments = []     # longueurs des tronçons entre noeuds consécutifs
        self._chain_conduites = []    # fid de la conduite de chaque tronçon
        self._chain_branchements = []  # fid des branchements (compteurs AEP)

        self.setWindowTitle(i18n.tr('ts_titre'))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setWindowFlags(self.windowFlags()
                             | Qt.WindowType.WindowMaximizeButtonHint
                             | Qt.WindowType.WindowMinimizeButtonHint)
        self.resize(1350, 600)
        self._build_ui()
        self._set_mini_map_layers()
        self._reload_all()

    def set_couches(self, couches_eu, couches_ep, couches_aep=None):
        """Raccroche le tableau a de nouvelles couches et le recharge.

        Appele apres l'enregistrement du projet : les couches memoire
        affichees ici ont ete detruites et remplacees par les couches GPKG,
        toute ecriture ulterieure partirait sur des objets morts.
        """
        self.couches = {'EU': couches_eu, 'EP': couches_ep}
        if couches_aep:
            self.couches['AEP'] = couches_aep
        elif self.reseau == 'AEP':
            self.reseau = 'EU'
        self.btn_aep.setVisible('AEP' in self.couches)
        self._undo_stack = []
        self._batch_items = []
        self._batch_table = None
        self._set_mini_map_layers()
        self._reload_all()

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_widget = QWidget()
        layout = QVBoxLayout(left_widget)
        layout.setContentsMargins(0, 0, 0, 0)

        top = QHBoxLayout()
        top.addWidget(QLabel(i18n.tr('ts_reseau_label')))
        self.btn_eu = QPushButton("EU")
        self.btn_ep = QPushButton("EP")
        self.btn_aep = QPushButton("AEP")
        for btn, r in ((self.btn_eu, 'EU'), (self.btn_ep, 'EP'),
                       (self.btn_aep, 'AEP')):
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c, rr=r: self._set_reseau(rr))
            top.addWidget(btn)
        self.btn_eu.setChecked(True)
        self.btn_aep.setVisible('AEP' in self.couches)
        top.addStretch()

        self.search = QLineEdit()
        self.search.setPlaceholderText(i18n.tr('ts_filtrer'))
        self.search.setFixedWidth(180)
        self.search.textChanged.connect(self._apply_filter)
        top.addWidget(self.search)

        btn_next_missing = QPushButton(i18n.tr('ts_next_missing'))
        btn_next_missing.setToolTip(i18n.tr('ts_next_missing_tip'))
        btn_next_missing.clicked.connect(self._goto_next_missing)
        top.addWidget(btn_next_missing)

        btn_tn_auto = QPushButton(i18n.tr('tn_bouton'))
        btn_tn_auto.setToolTip(i18n.tr('tn_bouton_tip'))
        btn_tn_auto.clicked.connect(self._remplir_tn_auto)
        # MNT LiDAR HD et RGE ALTI : France seulement. Ailleurs, les MNT
        # mondiaux (maille 30 m, erreur de plusieurs mètres) ne permettent
        # pas de caler un fil d'eau : pas de TN automatique plutôt qu'un faux.
        from ..tools import territoire
        btn_tn_auto.setVisible(territoire.est_france())
        top.addWidget(btn_tn_auto)

        # AEP : réseau sous pression, la profondeur se déduit de la couverture.
        self.btn_couverture = QPushButton(i18n.tr('ts_couverture_btn'))
        self.btn_couverture.setToolTip(i18n.tr('ts_couverture_tip'))
        self.btn_couverture.clicked.connect(self._appliquer_couverture)
        self.btn_couverture.setVisible(False)
        top.addWidget(self.btn_couverture)
        layout.addLayout(top)

        self.tabs = QTabWidget()
        self.tables = {}
        for role in ('regard', 'tabouret', 'conduite', 'branchement'):
            table = QTableWidget()
            table.setAlternatingRowColors(True)
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
            table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
            if role == 'conduite':
                table.itemChanged.connect(self._handle_conduite_edit)
            elif role == 'branchement':
                table.itemChanged.connect(self._handle_branchement_edit)
            else:
                table.itemChanged.connect(
                    lambda item, r=role: self._handle_cell_edit(r, item))
            table.itemSelectionChanged.connect(
                lambda t=table: self._on_selection_changed(t))
            table.itemDoubleClicked.connect(
                lambda item, r=role: self._zoom_to_item(r, item))
            header = table.horizontalHeader()
            header.setSectionsClickable(True)
            header.sectionClicked.connect(
                lambda col, r=role: self._sort_by_column(r, col))
            self.tables[role] = table
            self.tabs.addTab(table, i18n.tr(self.ROLE_LABELS[role]))

        self._build_chain_tab()
        layout.addWidget(self.tabs)

        # Barre d'édition groupée (Ctrl+clic)
        self.batch_bar = QWidget()
        bl = QHBoxLayout(self.batch_bar)
        bl.setContentsMargins(0, 4, 0, 0)
        self.batch_label = QLabel()
        self.batch_input = QLineEdit()
        self.batch_input.setFixedWidth(120)
        self.batch_input.setPlaceholderText(i18n.tr('ts_valeur_ph'))
        self.batch_input.returnPressed.connect(self._apply_batch)
        btn_apply = QPushButton(i18n.tr('ts_appliquer_toutes'))
        btn_apply.clicked.connect(self._apply_batch)
        btn_cancel = QPushButton(i18n.tr('annuler'))
        btn_cancel.clicked.connect(self._clear_selection)
        bl.addWidget(self.batch_label)
        bl.addWidget(self.batch_input)
        bl.addWidget(btn_apply)
        bl.addWidget(btn_cancel)
        bl.addStretch()
        self.batch_bar.setVisible(False)
        layout.addWidget(self.batch_bar)

        bottom = QHBoxLayout()
        self.lbl_status = QLabel()
        bottom.addWidget(self.lbl_status)
        bottom.addStretch()
        btn_undo = QPushButton(i18n.tr('ts_undo'))
        btn_undo.clicked.connect(self._undo)
        bottom.addWidget(btn_undo)
        btn_close = QPushButton(i18n.tr('fermer'))
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        layout.addLayout(bottom)

        self.finished.connect(self._deselect_all)

        splitter.addWidget(left_widget)

        right_widget = QWidget()
        right = QVBoxLayout(right_widget)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(QLabel(i18n.tr('ts_apercu')))
        self.mini_canvas = QgsMapCanvas()
        self.mini_canvas.setCanvasColor(QColor(255, 255, 255))
        self.mini_canvas.setMinimumWidth(150)
        right.addWidget(self.mini_canvas)

        self.btn_zoom_entite = QPushButton(i18n.tr('ts_zoom_entite'))
        self.btn_zoom_entite.setToolTip(i18n.tr('ts_zoom_entite_tip'))
        self.btn_zoom_entite.setEnabled(False)
        self.btn_zoom_entite.clicked.connect(self._zoom_ref_courante)
        right.addWidget(self.btn_zoom_entite)

        splitter.addWidget(right_widget)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([1050, 300])
        outer.addWidget(splitter)

    # ------------------------------------------------------------------ chargement

    def _set_reseau(self, reseau):
        self.reseau = reseau
        self.btn_eu.setChecked(reseau == 'EU')
        self.btn_ep.setChecked(reseau == 'EP')
        self.btn_aep.setChecked(reseau == 'AEP')
        self.btn_couverture.setVisible(R.est_aep(reseau))
        # Onglets : « Nœuds » et « Compteurs » en AEP.
        for i, role in enumerate(('regard', 'tabouret', 'conduite', 'branchement')):
            self.tabs.setTabText(
                i, i18n.tr(R.cle_role(self.ROLE_LABELS[role], reseau)))
        self.setWindowTitle(i18n.tr('ts_titre_reseau', reseau=reseau))
        self._clear_selection()
        self._chain_nodes = None
        self._chain_segments = []
        self._chain_conduites = []
        self._chain_branchements = []
        if hasattr(self, 'chain_table'):
            self.chain_table.setRowCount(0)
        if hasattr(self, 'chain_profile'):
            self.chain_profile.set_data([])
        if hasattr(self, 'chain_status'):
            self._chain_set_status(
                i18n.tr('ts_selectionnez_2'), 'info')
            self._chain_set_actions_enabled(False)
        self._set_mini_map_layers()
        self._reload_all()

    def _reload_all(self):
        self._item_registry = {}
        self._cond_state = {}
        self._branch_state = {}
        self._branch_by_cond = {}
        self._set_ref_courante(None)   # les fid affichés vont être reconstruits
        # Les chargeurs recalent en base les longueurs manquantes : réparation
        # de chargement, groupée et hors pile d'annulation.
        with self._operation(record_undo=False):
            self._load_regard_tabouret('regard')
            self._load_regard_tabouret('tabouret')
            self._load_conduites()
            self._load_branchements()
        self._apply_filter(self.search.text())
        self._populate_chain_combos()

    def _load_regard_tabouret(self, role):
        cols = REGARD_COLS if role == 'regard' else TABOURET_COLS
        if R.est_aep(self.reseau):
            cols = cols + [_TYPE_COL]
        layer = self.couches[self.reseau][role]
        table = self.tables[role]

        self._col_index[role] = {name: i for i, (name, _l, _d) in enumerate(cols)}

        table.blockSignals(True)
        table.clear()
        table.setColumnCount(len(cols))
        table.setHorizontalHeaderLabels([c[1] for c in cols])

        feats = list(layer.getFeatures())
        sort = self._sort_state.get(role)
        if sort:
            col, ascending = sort
            sfname, _slabel, sdecimals = cols[col]
            if sdecimals is None:
                feats.sort(key=lambda f: _sval(f[sfname], '').lower(), reverse=not ascending)
            else:
                feats.sort(key=lambda f: (_fnum(f[sfname]) is None, _fnum(f[sfname]) or 0.0),
                           reverse=not ascending)
        else:
            feats.sort(key=lambda f: _sval(f['nom'], ''))
        table.setRowCount(len(feats))

        for row, feat in enumerate(feats):
            fid = feat.id()
            for col, (fname, _label, decimals) in enumerate(cols):
                raw = feat[fname] if layer.fields().indexOf(fname) >= 0 else None
                if fname == 'type':
                    raw = R.libelle_type(raw if raw not in (None, NULL) else
                                         (R.AEP_NOEUD_TYPE_DEFAUT if role == 'regard'
                                          else R.AEP_TERMINAL_TYPE_DEFAUT))
                item = self._make_item(raw, decimals, fid, fname)
                if fname == 'type':
                    item.setToolTip(i18n.tr('ts_type_tip'))
                table.setItem(row, col, item)
                self._item_registry[(role, fid, fname)] = item

        table.blockSignals(False)
        table.resizeColumnsToContents()

    def _load_conduites(self):
        layer = self.couches[self.reseau]['conduite']
        regard_layer = self.couches[self.reseau]['regard']
        tabouret_layer = self.couches[self.reseau]['tabouret']
        table = self.tables['conduite']

        headers = [i18n.tr('col_troncon'), i18n.tr('col_longueur'), i18n.tr('col_diametre'), i18n.tr('col_materiau'),
                   i18n.tr('col_fe_amont'), i18n.tr('col_pente'), i18n.tr('col_fe_aval'), i18n.tr('col_sens_calcul')]

        table.blockSignals(True)
        table.clear()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)

        feats = self._sort_feats('conduite', list(layer.getFeatures()),
                                  {1: 'longueur', 2: 'diametre',
                                   3: ('materiau', True), 5: 'pente'})
        table.setRowCount(len(feats))

        for row, feat in enumerate(feats):
            fid = feat.id()
            geom = feat.geometry()
            amont_ref = aval_ref = None
            nom_amont = nom_aval = '—'

            if geom and not geom.isEmpty():
                line = geom.asPolyline()
                if len(line) >= 2:
                    amont_ref = self._find_ouvrage(
                        regard_layer, tabouret_layer, QgsPointXY(line[0]))
                    aval_ref = self._find_ouvrage(
                        regard_layer, tabouret_layer, QgsPointXY(line[-1]))
                    if amont_ref:
                        nom_amont = amont_ref[3]
                    if aval_ref:
                        nom_aval = aval_ref[3]

            item0 = QTableWidgetItem(f"{nom_amont} → {nom_aval}")
            item0.setFlags(item0.flags() & ~Qt.ItemFlag.ItemIsEditable)
            item0.setData(Qt.ItemDataRole.UserRole, fid)
            table.setItem(row, 0, item0)

            longueur = _fnum(feat['longueur'])
            if longueur is None and geom and not geom.isEmpty():
                longueur = geom.length()
                self._write_attr(layer, fid, 'longueur', round(longueur, 2),
                                  role='conduite', record_undo=False)
            it_long = self._make_item(longueur, 2, fid, 'longueur')
            it_long.setFlags(it_long.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_long.setForeground(_COLOR_DERIVED)
            it_long.setToolTip(i18n.tr('ts_longueur_tip'))
            table.setItem(row, 1, it_long)
            self._item_registry[('conduite', fid, 'longueur')] = it_long

            it_diam = self._make_item(_fnum(feat['diametre']), 0, fid, 'diametre')
            table.setItem(row, 2, it_diam)
            self._item_registry[('conduite', fid, 'diametre')] = it_diam

            combo = QComboBox()
            combo.setEditable(True)
            combo.addItems(_MATERIAUX)
            cur = _sval(feat['materiau'], '')
            idx = combo.findText(cur)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            else:
                combo.setEditText(cur)
            combo.currentTextChanged.connect(
                lambda text, f=fid: self._write_attr(
                    self.couches[self.reseau]['conduite'], f, 'materiau',
                    text or None, role='conduite'))
            table.setCellWidget(row, 3, combo)
            self._combo_registry[('conduite', fid)] = combo

            fe_amont_val = _fnum(amont_ref[2]) if amont_ref else None
            it_fea = self._make_item(fe_amont_val, 3, fid, '__fe_amont')
            if amont_ref is None:
                it_fea.setFlags(it_fea.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_fea.setForeground(_COLOR_DERIVED)
            table.setItem(row, 4, it_fea)

            fe_aval_val = _fnum(aval_ref[2]) if aval_ref else None
            pente_val = None
            if fe_amont_val is not None and fe_aval_val is not None and longueur:
                pente_val = (fe_amont_val - fe_aval_val) / longueur * 100
            else:
                pente_val = _fnum(feat['pente'])
            it_pente = self._make_item(pente_val, 2, fid, 'pente')
            table.setItem(row, 5, it_pente)
            self._item_registry[('conduite', fid, 'pente')] = it_pente

            it_feav = self._make_item(fe_aval_val, 3, fid, '__fe_aval')
            if aval_ref is None:
                it_feav.setFlags(it_feav.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_feav.setForeground(_COLOR_DERIVED)
            table.setItem(row, 6, it_feav)

            btn = QPushButton()
            btn.clicked.connect(lambda _c, f=fid: self._toggle_cond_mode(f))
            table.setCellWidget(row, 7, btn)

            self._cond_state[fid] = {
                'mode': 'fe',
                'amont': amont_ref, 'aval': aval_ref,
                'longueur_item': it_long, 'pente_item': it_pente,
                'fe_amont_item': it_fea, 'fe_aval_item': it_feav,
                'sens_btn': btn,
            }
            self._apply_cond_mode_style(fid)

        table.blockSignals(False)
        table.resizeColumnsToContents()

    def _load_branchements(self):
        layer = self.couches[self.reseau]['branchement']
        regard_layer = self.couches[self.reseau]['regard']
        tabouret_layer = self.couches[self.reseau]['tabouret']
        table = self.tables['branchement']

        # Colonnes : Branchement | Longueur | Diamètre | Matériau |
        # Cote piquage | Pente | FE tabouret | Sens calcul
        headers = [i18n.tr('col_branchement'), i18n.tr('col_longueur'), i18n.tr('col_diametre'), i18n.tr('col_materiau'),
                   i18n.tr('col_cote_piquage'), i18n.tr('col_pente'), i18n.tr('col_fe_tabouret'),
                   i18n.tr('col_sens_calcul')]

        table.blockSignals(True)
        table.clear()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)

        feats = self._sort_feats('branchement', list(layer.getFeatures()),
                                  {1: 'longueur', 2: 'diametre',
                                   3: ('materiau', True), 5: 'pente'})
        table.setRowCount(len(feats))

        conduite_layer = self.couches[self.reseau]['conduite']

        for row, feat in enumerate(feats):
            fid = feat.id()
            geom = feat.geometry()
            # Géométrie d'un branchement : line[0] = point de piquage sur la
            # conduite mère, line[-1] = tabouret (ou regard) desservi.
            tab_ref = None
            nom_dep, nom_arr = '—', '—'
            if geom and not geom.isEmpty():
                line = geom.asPolyline()
                if line:
                    dep_ref = self._find_ouvrage(
                        regard_layer, tabouret_layer, QgsPointXY(line[0]))
                    tab_ref = self._find_ouvrage(
                        regard_layer, tabouret_layer, QgsPointXY(line[-1]))
                    if dep_ref:
                        nom_dep = dep_ref[3]
                    if tab_ref:
                        nom_arr = tab_ref[3]

            # Conduite piquée + abscisse du piquage : permettent de recalculer la
            # cote de piquage par interpolation dès que les FE de la conduite bougent.
            cond_fid = feat['id_conduite']
            cond_fid = int(cond_fid) if cond_fid not in (None, NULL) else None
            pk = _fnum(feat['pk_debut'])
            cond_len = None
            if cond_fid is not None:
                cond_feat = conduite_layer.getFeature(cond_fid)
                if cond_feat.isValid():
                    cgeom = cond_feat.geometry()
                    if cgeom and not cgeom.isEmpty():
                        cond_len = cgeom.length()
                    if nom_dep == '—':
                        cst = self._cond_state.get(cond_fid)
                        if cst:
                            am = cst['amont'][3] if cst['amont'] else '?'
                            av = cst['aval'][3] if cst['aval'] else '?'
                            nom_dep = f"piquage {am}-{av}"
                self._branch_by_cond.setdefault(cond_fid, []).append(fid)

            item0 = QTableWidgetItem(f"{nom_dep} → {nom_arr}")
            item0.setFlags(item0.flags() & ~Qt.ItemFlag.ItemIsEditable)
            item0.setData(Qt.ItemDataRole.UserRole, fid)
            table.setItem(row, 0, item0)

            longueur = _fnum(feat['longueur'])
            if longueur is None and geom and not geom.isEmpty():
                longueur = geom.length()
                self._write_attr(layer, fid, 'longueur', round(longueur, 2),
                                  role='branchement', record_undo=False)
            it_long = self._make_item(longueur, 2, fid, 'longueur')
            it_long.setFlags(it_long.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_long.setForeground(_COLOR_DERIVED)
            it_long.setToolTip(i18n.tr('ts_longueur_tip'))
            table.setItem(row, 1, it_long)
            self._item_registry[('branchement', fid, 'longueur')] = it_long

            it_diam = self._make_item(_fnum(feat['diametre']), 0, fid, 'diametre')
            table.setItem(row, 2, it_diam)
            self._item_registry[('branchement', fid, 'diametre')] = it_diam

            combo = QComboBox()
            combo.setEditable(True)
            combo.addItems(_MATERIAUX)
            cur = _sval(feat['materiau'], '')
            idx = combo.findText(cur)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            else:
                combo.setEditText(cur)
            combo.currentTextChanged.connect(
                lambda text, f=fid: self._write_attr(
                    self.couches[self.reseau]['branchement'], f, 'materiau',
                    text or None, role='branchement'))
            table.setCellWidget(row, 3, combo)
            self._combo_registry[('branchement', fid)] = combo

            fe_tab_val = _fnum(tab_ref[2]) if tab_ref else None

            cote_val = _fnum(feat['cote_piquage'])
            it_cote = self._make_item(cote_val, 3, fid, 'cote_piquage')
            if cond_len:
                it_cote.setForeground(_COLOR_DERIVED)
                it_cote.setToolTip(
                    i18n.tr('ts_piquage_tip'))
            table.setItem(row, 4, it_cote)
            self._item_registry[('branchement', fid, 'cote_piquage')] = it_cote

            pente_val = None
            if fe_tab_val is not None and cote_val is not None and longueur:
                pente_val = (cote_val - fe_tab_val) / longueur * 100
            else:
                pente_val = _fnum(feat['pente'])
            it_pente = self._make_item(pente_val, 2, fid, 'pente')
            table.setItem(row, 5, it_pente)
            self._item_registry[('branchement', fid, 'pente')] = it_pente

            it_fe = self._make_item(fe_tab_val, 3, fid, '__fe_tabouret')
            if tab_ref is None:
                it_fe.setFlags(it_fe.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_fe.setForeground(_COLOR_DERIVED)
            table.setItem(row, 6, it_fe)

            btn = QPushButton()
            btn.clicked.connect(lambda _c, f=fid: self._toggle_branch_mode(f))
            table.setCellWidget(row, 7, btn)

            self._branch_state[fid] = {
                'mode': 'fe',
                'tab': tab_ref,
                'cond_fid': cond_fid, 'pk': pk, 'cond_len': cond_len,
                'longueur_item': it_long, 'pente_item': it_pente,
                'fe_item': it_fe, 'cote_item': it_cote,
                'sens_btn': btn,
            }
            self._apply_branch_mode_style(fid)

        table.blockSignals(False)
        table.resizeColumnsToContents()

    # ------------------------------------------------------------------ helpers cellules

    def _make_item(self, raw_val, decimals, fid, fname):
        if decimals is None:
            item = QTableWidgetItem('' if raw_val in (None, NULL) else str(raw_val))
        else:
            val = raw_val if isinstance(raw_val, (int, float)) else _fnum(raw_val)
            item = QTableWidgetItem(_fmt(val, decimals))
            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if val is None:
                item.setForeground(_COLOR_MISSING)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        item.setData(Qt.ItemDataRole.UserRole, fid)
        item.setData(Qt.ItemDataRole.UserRole + 1, fname)
        item.setData(Qt.ItemDataRole.UserRole + 2, decimals)
        return item

    def _find_ouvrage(self, regard_layer, tabouret_layer, point):
        """Retourne (role, fid, fe_value, nom, fe_field) de l'ouvrage le plus
        proche du point (regard prioritaire), ou None."""
        feat, _dist = nearest_point_feature(regard_layer, point, _SNAP_TOL)
        if feat is not None:
            return ('regard', feat.id(), feat['fe_radier'],
                    _sval(feat['nom'], f"#{feat.id()}"), 'fe_radier')
        feat, _dist = nearest_point_feature(tabouret_layer, point, _SNAP_TOL)
        if feat is not None:
            return ('tabouret', feat.id(), feat['fe_entree'],
                    _sval(feat['nom'], f"#{feat.id()}"), 'fe_entree')
        return None

    def _role_for_layer(self, layer):
        for role, l in self.couches[self.reseau].items():
            if l is layer:
                return role
        return None

    @contextmanager
    def _operation(self, record_undo=True):
        """Regroupe toutes les écritures d'une action utilisateur.

        Sans ce regroupement, chaque cellule ouvrait puis validait sa propre
        transaction (startEditing/commitChanges), soit deux accès disque par
        valeur — une cascade de chaîne sur 40 regards en déclenchait 160 — et
        poussait sa propre entrée d'annulation, si bien que Ctrl+Z ne défaisait
        qu'un fragment de l'opération.

        Ici : une validation par couche et une seule entrée d'annulation, qui
        rassemble toutes les valeurs touchées, dérivées comprises. Les appels
        imbriqués se greffent sur l'opération en cours ; seul l'appel le plus
        externe valide et empile.

        Seules les couches que l'opération a elle-même mises en édition sont
        validées : si l'utilisateur avait déjà ouvert une session d'édition
        sur une couche, on ne valide pas ses modifications à sa place.
        """
        if self._op_depth:
            self._op_depth += 1
            try:
                yield
            finally:
                self._op_depth -= 1
            return

        self._op_depth = 1
        self._op_layers = []
        self._op_undo = {}
        self._op_record = record_undo and not self._undoing
        try:
            yield
        finally:
            self._op_depth = 0
            layers, undo = self._op_layers, self._op_undo
            self._op_layers, self._op_undo = [], {}
            for layer in layers:
                if not layer.commitChanges():
                    QgsMessageLog.logMessage(
                        "Ecriture refusee sur {} : {}".format(
                            layer.name(), ' ; '.join(layer.commitErrors())),
                        _TAG, Qgis.MessageLevel.Warning)
                    layer.rollBack()
            if undo:
                self._undo_stack.append(list(undo.values()))
                if len(self._undo_stack) > _UNDO_MAX:
                    self._undo_stack.pop(0)
            self._update_status()

    def _write_attr(self, layer, fid, fname, value, role=None, record_undo=True):
        idx = layer.fields().indexOf(fname)
        if idx < 0:
            return

        if not self._op_depth:
            # Écriture isolée (combo matériau, appel direct) : on lui ouvre
            # sa propre opération pour qu'elle soit validée malgré tout.
            with self._operation():
                self._write_attr(layer, fid, fname, value, role, record_undo)
            return

        if record_undo and self._op_record:
            cle = (layer.id(), fid, fname)
            if cle not in self._op_undo:
                # Première écriture de cette valeur dans l'opération : c'est
                # celle-là qui porte l'état à restaurer.
                feat = layer.getFeature(fid)
                old = feat[fname] if feat.isValid() else None
                self._op_undo[cle] = {
                    'layer': layer, 'role': role or self._role_for_layer(layer),
                    'fid': fid, 'fname': fname,
                    'old': None if old == NULL else old,
                }

        if not layer.isEditable():
            layer.startEditing()
            self._op_layers.append(layer)
        layer.changeAttributeValue(fid, idx, value)

    def _sort_feats(self, role, feats, attr_map):
        """Trie `feats` (liste de QgsFeature) selon self._sort_state[role].

        `attr_map` associe col -> nom_champ (tri numérique) ou
        col -> (nom_champ, True) pour un tri alphabétique."""
        sort = self._sort_state.get(role)
        if not sort:
            return feats
        col, ascending = sort
        spec = attr_map.get(col)
        if not spec:
            return feats
        attr, is_text = spec if isinstance(spec, tuple) else (spec, False)
        if is_text:
            feats.sort(key=lambda f: _sval(f[attr], '').lower(), reverse=not ascending)
        else:
            feats.sort(key=lambda f: (_fnum(f[attr]) is None, _fnum(f[attr]) or 0.0),
                       reverse=not ascending)
        return feats

    # ------------------------------------------------------------------ édition regard/tabouret/branchement

    def _handle_cell_edit(self, role, item):
        if self._updating:
            return
        fid = item.data(Qt.ItemDataRole.UserRole)
        fname = item.data(Qt.ItemDataRole.UserRole + 1)
        decimals = item.data(Qt.ItemDataRole.UserRole + 2)
        if fid is None or fname is None:
            return

        layer = self.couches[self.reseau][role]

        if fname == 'type':
            self._editer_type(role, item, layer, fid)
            return

        if decimals is None:
            value = item.text().strip() or None
        else:
            value = _parse_num(item.text())
            self._updating = True
            item.setText(_fmt(value, decimals))
            item.setForeground(_COLOR_MISSING if value is None else QColor(0, 0, 0))
            self._updating = False

        with self._operation():
            self._write_attr(layer, fid, fname, value)

            if role in ('regard', 'tabouret') and fname in ('tn', 'profondeur', _FE_FIELD[role]):
                table = self.tables[role]
                self._autofill_row(role, table, item.row(), edite=fname)
                self._propagate_ouvrage(role, fid)

    def _editer_type(self, role, item, layer, fid):
        """Type AEP saisi au clavier : code ou libellé, dans la langue courante.

        Un texte qui ne correspond à aucun type est refusé et la cellule
        reprend l'ancienne valeur : les codes sont normatifs (StaR-Eau), une
        faute de frappe ne doit pas finir en base.
        """
        codes = (R.AEP_NOEUD_TYPES if role == 'regard' else R.AEP_TERMINAL_TYPES)
        saisie = item.text().strip().lower()
        code = None
        for c in codes:
            if saisie in (c.lower(), R.libelle_type(c).lower(),
                          (R.aep_prefixe(c) or '\0').lower()):
                code = c
                break
        feat = layer.getFeature(fid)
        ancien = feat['type'] if feat.isValid() else None
        self._updating = True
        try:
            if code is None:
                item.setText(R.libelle_type(ancien) if ancien not in (None, NULL) else '')
                self.lbl_status.setText(i18n.tr(
                    'ts_type_inconnu', saisie=item.text() or saisie,
                    types=", ".join(R.libelle_type(c) for c in codes)))
                return
            item.setText(R.libelle_type(code))
        finally:
            self._updating = False
        with self._operation():
            self._write_attr(layer, fid, 'type', code, role=role)
        layer.triggerRepaint()

    def _appliquer_couverture(self):
        """AEP : fil d'eau = TN − couverture − DN, profondeur = TN − fil d'eau.

        DN d'un nœud : le plus gros des tronçons qui y aboutissent (le plus
        profond l'emporte, une réduction de diamètre ne remonte pas la
        conduite amont). DN d'un terminal : celui de son branchement. Les
        ouvrages sans TN sont laissés tels quels et comptés à part. Une seule
        opération : Ctrl+Z annule tout le lot.
        """
        if not R.est_aep(self.reseau):
            return
        from qgis.PyQt.QtWidgets import QInputDialog
        cv, ok = QInputDialog.getDouble(
            self, i18n.tr('ts_couverture_btn'), i18n.tr('ts_couverture_q'),
            R.couverture_aep(), 0.0, 10.0, 2)
        if not ok:
            return
        R.set_couverture_aep(cv)

        couches = self.couches['AEP']
        dn_noeud = {}
        for role_ligne, role_pt, bout in (('conduite', 'regard', (0, -1)),
                                          ('branchement', 'tabouret', (-1,))):
            pts = couches[role_pt]
            for f in couches[role_ligne].getFeatures():
                g = f.geometry()
                if g.isEmpty():
                    continue
                line = g.asPolyline()
                dn = _fnum(f['diametre']) or 0.0
                for i in bout:
                    n, _d = nearest_point_feature(pts, QgsPointXY(line[i]), _SNAP_TOL)
                    if n is not None:
                        cle = (role_pt, n.id())
                        dn_noeud[cle] = max(dn_noeud.get(cle, 0.0), dn)

        nb, sans_tn = 0, 0
        with self._operation():
            for role in ('regard', 'tabouret'):
                layer = couches[role]
                fe_field = _FE_FIELD[role]
                for f in layer.getFeatures():
                    tn = _fnum(f['tn'])
                    if tn is None:
                        sans_tn += 1
                        continue
                    dn = dn_noeud.get((role, f.id()))
                    if dn is None and role == 'regard':
                        # Robinet de branchement : au milieu d'un tronçon,
                        # il prend le DN de la conduite qui le porte.
                        from ..tools.spatial_utils import nearest_line_feature
                        cf, _p, _d = nearest_line_feature(
                            couches['conduite'], f.geometry().asPoint(), 0.05)
                        if cf is not None:
                            dn = _fnum(cf['diametre'])
                    if dn is None:
                        dn = _fnum(f['diametre']) or 0.0
                    fe = R.fe_depuis_couverture(tn, dn, cv)
                    prof = round(tn - fe, 2)
                    self._write_attr(layer, f.id(), fe_field, fe, role=role)
                    self._write_attr(layer, f.id(), 'profondeur', prof, role=role)
                    nb += 1
        self._reload_all()
        if self._chain_nodes:
            self._refresh_chain_table()
        self.lbl_status.setText(i18n.tr(
            'ts_couverture_ok', nb=nb, cv=i18n.nombre(cv, 2), sans_tn=sans_tn))

    def _handle_conduite_edit(self, item):
        """Cellule éditée dans le tableau des conduites : Longueur, Pente,
        ou directement FE amont / FE aval (Diamètre passe aussi par ici ;
        Matériau est un combo à part)."""
        if self._updating:
            return
        fid = item.data(Qt.ItemDataRole.UserRole)
        fname = item.data(Qt.ItemDataRole.UserRole + 1)
        decimals = item.data(Qt.ItemDataRole.UserRole + 2)
        if fid is None or fname is None:
            return

        value = _parse_num(item.text())

        self._updating = True
        item.setText(_fmt(value, decimals))
        self._updating = False

        st = self._cond_state.get(fid)

        with self._operation():
            if fname in ('__fe_amont', '__fe_aval'):
                # Édition directe du FE amont/aval : on écrit sur l'ouvrage lié,
                # puis on propage (rafraîchit son onglet + recalcule les conduites
                # connectées, dont potentiellement celle-ci selon le sens actif).
                if not st:
                    return
                ref = st['amont'] if fname == '__fe_amont' else st['aval']
                if ref is None:
                    return
                role, ouvrage_fid, _old_fe, _nom, fe_field = ref
                self._write_attr(self.couches[self.reseau][role], ouvrage_fid,
                                  fe_field, value)
                self._refresh_ouvrage_item(role, ouvrage_fid, fe_field, value)
                self._propagate_ouvrage(role, ouvrage_fid)
                return

            layer = self.couches[self.reseau]['conduite']

            if fname == 'pente':
                # La pente n'est écrite directement en base que si elle pilote le
                # calcul (mode 'pente_aval' ou 'pente_amont') ; en mode 'fe' elle
                # reste une valeur dérivée réécrite par _recalc_cond_row.
                if st and st['mode'] in ('pente_aval', 'pente_amont'):
                    self._write_attr(layer, fid, fname, value)
            else:
                self._write_attr(layer, fid, fname, value)

            if st:
                self._recalc_cond_row(fid)

    def _autofill_row(self, role, table, row, edite=None):
        """Rétablit TN = profondeur + FE sur une ligne Regards / Tabourets.

        Une valeur vide est déduite des deux autres. Quand les trois sont
        renseignées, `edite` (champ que l'utilisateur vient de saisir) dit
        laquelle recalculer : profondeur saisie → FE, FE saisi → profondeur,
        TN saisi → FE (profondeur conservée, comme le TN automatique). Sans
        `edite` (rafraîchissement par programme), rien n'est touché.
        """
        fe_field = _FE_FIELD[role]
        idx = self._col_index[role]
        tn_it = table.item(row, idx['tn'])
        p_it = table.item(row, idx['profondeur'])
        fe_it = table.item(row, idx[fe_field])
        if tn_it is None or p_it is None or fe_it is None:
            return

        tn = _parse_num(tn_it.text())
        p = _parse_num(p_it.text())
        fe = _parse_num(fe_it.text())
        n_none = sum(v is None for v in (tn, p, fe))
        if n_none == 0 and edite in ('tn', 'profondeur', fe_field):
            # Les trois sont connues : on écarte la valeur à recalculer, la
            # branche « une seule manquante » ci-dessous la redéduit.
            if edite == fe_field:
                p = None
            else:
                fe = None
            n_none = 1
        if n_none != 1:
            return

        layer = self.couches[self.reseau][role]
        fid = tn_it.data(Qt.ItemDataRole.UserRole)

        self._updating = True
        try:
            if tn is None:
                tn = fe + p
                tn_it.setText(_fmt(tn, 3))
                tn_it.setForeground(QColor(0, 0, 0))
                self._write_attr(layer, fid, 'tn', round(tn, 3))
            elif p is None:
                p = tn - fe
                p_it.setText(_fmt(p, 2))
                p_it.setForeground(QColor(0, 0, 0))
                self._write_attr(layer, fid, 'profondeur', round(p, 2))
            else:
                fe = tn - p
                fe_it.setText(_fmt(fe, 3))
                fe_it.setForeground(QColor(0, 0, 0))
                self._write_attr(layer, fid, fe_field, round(fe, 3))
        finally:
            self._updating = False

    # ------------------------------------------------------------------ conduites : sens de calcul

    _COND_MODES = ('fe', 'pente_aval', 'pente_amont')
    _COND_MODE_LABELS = {
        'fe':          i18n.tr('ts_mode_fe'),
        'pente_aval':  i18n.tr('ts_mode_pente_aval'),
        'pente_amont': i18n.tr('ts_mode_pente_amont'),
    }
    _COND_MODE_TOOLTIPS = {
        'fe':          i18n.tr('ts_mode_fe_aide'),
        'pente_aval':  i18n.tr('ts_mode_pente_aval_aide'),
        'pente_amont': i18n.tr('ts_mode_pente_amont_aide'),
    }

    def _apply_cond_mode_style(self, fid):
        st = self._cond_state[fid]
        pente_item = st['pente_item']
        flags = pente_item.flags()
        mode = st['mode']
        if mode == 'fe':
            pente_item.setFlags(flags & ~Qt.ItemFlag.ItemIsEditable)
            pente_item.setBackground(QColor(240, 240, 240))
            pente_item.setForeground(_COLOR_DERIVED)
        else:
            pente_item.setFlags(flags | Qt.ItemFlag.ItemIsEditable)
            pente_item.setBackground(QColor(255, 247, 205))
            pente_item.setForeground(QColor(0, 0, 0))
        st['sens_btn'].setText(self._COND_MODE_LABELS[mode])
        st['sens_btn'].setToolTip(self._COND_MODE_TOOLTIPS[mode])

    def _toggle_cond_mode(self, fid):
        st = self._cond_state.get(fid)
        if not st:
            return
        i = self._COND_MODES.index(st['mode'])
        st['mode'] = self._COND_MODES[(i + 1) % len(self._COND_MODES)]
        self._apply_cond_mode_style(fid)
        with self._operation():
            self._recalc_cond_row(fid)

    def _current_ouvrage_fe(self, role, fid):
        fe_field = _FE_FIELD[role]
        item = self._item_registry.get((role, fid, fe_field))
        if item is None:
            return None
        return _parse_num(item.text())

    def _recalc_cond_row(self, fid):
        st = self._cond_state.get(fid)
        if not st:
            return
        amont, aval = st['amont'], st['aval']
        longueur = _parse_num(st['longueur_item'].text())
        mode = st['mode']

        if amont is None or aval is None or not longueur:
            return

        if mode == 'pente_aval':
            # FE amont + pente connus -> FE aval calculé et appliqué au regard aval
            pente = _parse_num(st['pente_item'].text())
            fe_amont_val = self._current_ouvrage_fe(amont[0], amont[1])
            if pente is None or fe_amont_val is None:
                return
            fe_aval_new = fe_amont_val - (pente / 100.0) * longueur

            aval_role, aval_fid, _fe, nom_aval, fe_field = aval
            self._write_attr(self.couches[self.reseau][aval_role],
                              aval_fid, fe_field, round(fe_aval_new, 3))

            self._updating = True
            st['fe_amont_item'].setText(_fmt(fe_amont_val, 3))
            st['fe_aval_item'].setText(_fmt(fe_aval_new, 3))
            self._updating = False
            st['aval'] = (aval_role, aval_fid, fe_aval_new, nom_aval, fe_field)

            self._refresh_ouvrage_item(aval_role, aval_fid, fe_field, fe_aval_new)

        elif mode == 'pente_amont':
            # FE aval + pente connus -> FE amont calculé et appliqué au regard amont
            pente = _parse_num(st['pente_item'].text())
            fe_aval_val = self._current_ouvrage_fe(aval[0], aval[1])
            if pente is None or fe_aval_val is None:
                return
            fe_amont_new = fe_aval_val + (pente / 100.0) * longueur

            amont_role, amont_fid, _fe, nom_amont, fe_field = amont
            self._write_attr(self.couches[self.reseau][amont_role],
                              amont_fid, fe_field, round(fe_amont_new, 3))

            self._updating = True
            st['fe_amont_item'].setText(_fmt(fe_amont_new, 3))
            st['fe_aval_item'].setText(_fmt(fe_aval_val, 3))
            self._updating = False
            st['amont'] = (amont_role, amont_fid, fe_amont_new, nom_amont, fe_field)

            self._refresh_ouvrage_item(amont_role, amont_fid, fe_field, fe_amont_new)

        else:
            # mode 'fe' : FE amont et FE aval connus -> pente dérivée
            fe_amont_val = self._current_ouvrage_fe(amont[0], amont[1])
            fe_aval_val = self._current_ouvrage_fe(aval[0], aval[1])
            if fe_amont_val is None or fe_aval_val is None:
                return
            pente = (fe_amont_val - fe_aval_val) / longueur * 100

            self._updating = True
            st['pente_item'].setText(_fmt(pente, 2))
            st['fe_amont_item'].setText(_fmt(fe_amont_val, 3))
            st['fe_aval_item'].setText(_fmt(fe_aval_val, 3))
            self._updating = False
            self._write_attr(self.couches[self.reseau]['conduite'],
                              fid, 'pente', round(pente, 3))

        # Les FE de la conduite viennent (potentiellement) de changer : les cotes
        # de piquage des branchements portés par cette conduite suivent.
        self._refresh_branch_piquages(fid)

    def _refresh_ouvrage_item(self, role, fid, fname, value):
        """Met à jour l'affichage de l'onglet Regards/Tabourets si la ligne est chargée,
        et relance le calcul TN/Profondeur/FE de cette ligne."""
        item = self._item_registry.get((role, fid, fname))
        if item is None:
            return
        # Décimales de la colonne, et non 3 en dur : cette méthode sert aussi
        # à la profondeur, qui s'affiche à 2 décimales.
        decimals = item.data(Qt.ItemDataRole.UserRole + 2)
        self._updating = True
        item.setText(_fmt(value, 3 if decimals is None else decimals))
        item.setForeground(QColor(0, 0, 0))
        self._updating = False
        table = item.tableWidget()
        if table is not None:
            self._autofill_row(role, table, item.row())

    def _refresh_conduite_refs(self, role, fid):
        """Quand un TN/P/FE d'ouvrage change, met à jour les conduites qui le référencent."""
        for cfid, st in list(self._cond_state.items()):
            amont, aval = st['amont'], st['aval']
            touched = False
            if amont and amont[0] == role and amont[1] == fid:
                new_val = self._current_ouvrage_fe(role, fid)
                st['amont'] = (amont[0], amont[1], new_val, amont[3], amont[4])
                touched = True
            if aval and aval[0] == role and aval[1] == fid:
                new_val = self._current_ouvrage_fe(role, fid)
                st['aval'] = (aval[0], aval[1], new_val, aval[3], aval[4])
                touched = True
            if touched:
                self._recalc_cond_row(cfid)

    # ------------------------------------------------------------------ branchements : édition + sens de calcul

    def _handle_branchement_edit(self, item):
        """Cellule éditée dans le tableau des branchements : Diamètre, Pente,
        Cote piquage, ou directement FE tabouret."""
        if self._updating:
            return
        fid = item.data(Qt.ItemDataRole.UserRole)
        fname = item.data(Qt.ItemDataRole.UserRole + 1)
        decimals = item.data(Qt.ItemDataRole.UserRole + 2)
        if fid is None or fname is None:
            return

        value = _parse_num(item.text())

        self._updating = True
        item.setText(_fmt(value, decimals))
        self._updating = False

        st = self._branch_state.get(fid)

        with self._operation():
            if fname == '__fe_tabouret':
                # Édition directe de la FE tabouret : on écrit sur l'ouvrage lié,
                # puis on propage (rafraîchit son onglet + recalcule les branchements
                # et les conduites connectés).
                if not st or st['tab'] is None:
                    return
                role, ouvrage_fid, _old_fe, _nom, fe_field = st['tab']
                self._write_attr(self.couches[self.reseau][role], ouvrage_fid,
                                  fe_field, value)
                self._refresh_ouvrage_item(role, ouvrage_fid, fe_field, value)
                self._propagate_ouvrage(role, ouvrage_fid)
                return

            layer = self.couches[self.reseau]['branchement']

            if fname == 'pente':
                # La pente n'est écrite directement en base que si elle pilote le
                # calcul (mode 'pente_fe' ou 'pente_cote') ; en mode 'fe' elle
                # reste une valeur dérivée réécrite par _recalc_branch_row.
                if st and st['mode'] in ('pente_fe', 'pente_cote'):
                    self._write_attr(layer, fid, fname, value)
            else:
                self._write_attr(layer, fid, fname, value)

            if st:
                self._recalc_branch_row(fid)

    _BRANCH_MODES = ('fe', 'pente_fe', 'pente_cote')
    _BRANCH_MODE_LABELS = {
        'fe':         i18n.tr('ts_bmode_fe'),
        'pente_fe':   i18n.tr('ts_bmode_pente_fe'),
        'pente_cote': i18n.tr('ts_bmode_pente_cote'),
    }
    _BRANCH_MODE_TOOLTIPS = {
        'fe':         i18n.tr('ts_bmode_fe_aide'),
        'pente_fe':   i18n.tr('ts_bmode_pente_fe_aide'),
        'pente_cote': i18n.tr('ts_bmode_pente_cote_aide'),
    }

    def _apply_branch_mode_style(self, fid):
        st = self._branch_state[fid]
        pente_item = st['pente_item']
        flags = pente_item.flags()
        mode = st['mode']
        if mode == 'fe':
            pente_item.setFlags(flags & ~Qt.ItemFlag.ItemIsEditable)
            pente_item.setBackground(QColor(240, 240, 240))
            pente_item.setForeground(_COLOR_DERIVED)
        else:
            pente_item.setFlags(flags | Qt.ItemFlag.ItemIsEditable)
            pente_item.setBackground(QColor(255, 247, 205))
            pente_item.setForeground(QColor(0, 0, 0))
        st['sens_btn'].setText(self._BRANCH_MODE_LABELS[mode])
        st['sens_btn'].setToolTip(self._BRANCH_MODE_TOOLTIPS[mode])

    def _toggle_branch_mode(self, fid):
        st = self._branch_state.get(fid)
        if not st:
            return
        i = self._BRANCH_MODES.index(st['mode'])
        st['mode'] = self._BRANCH_MODES[(i + 1) % len(self._BRANCH_MODES)]
        self._apply_branch_mode_style(fid)
        with self._operation():
            self._recalc_branch_row(fid)

    def _recalc_branch_row(self, fid):
        """Recalcule la ligne d'un branchement.

        Convention de signe alignée sur calc_pentes / calc_cubature /
        RenseignementDialog : pente = (cote piquage − FE tabouret) / longueur × 100,
        le branchement étant tracé du piquage vers le tabouret."""
        st = self._branch_state.get(fid)
        if not st:
            return
        tab = st['tab']
        longueur = _parse_num(st['longueur_item'].text())
        mode = st['mode']

        if tab is None or not longueur:
            return

        if mode == 'pente_cote':
            # FE tabouret + pente connus -> cote piquage calculée
            pente = _parse_num(st['pente_item'].text())
            fe_val = self._current_ouvrage_fe(tab[0], tab[1])
            if pente is None or fe_val is None:
                return
            cote_new = fe_val + (pente / 100.0) * longueur

            layer = self.couches[self.reseau]['branchement']
            self._write_attr(layer, fid, 'cote_piquage', round(cote_new, 3))

            self._updating = True
            st['fe_item'].setText(_fmt(fe_val, 3))
            st['cote_item'].setText(_fmt(cote_new, 3))
            self._updating = False

        elif mode == 'pente_fe':
            # Cote piquage + pente connus -> FE tabouret calculé et appliqué au tabouret/regard
            pente = _parse_num(st['pente_item'].text())
            cote_val = _parse_num(st['cote_item'].text())
            if pente is None or cote_val is None:
                return
            fe_new = cote_val - (pente / 100.0) * longueur

            role, ouvrage_fid, _fe, nom, fe_field = tab
            self._write_attr(self.couches[self.reseau][role], ouvrage_fid,
                              fe_field, round(fe_new, 3))

            self._updating = True
            st['fe_item'].setText(_fmt(fe_new, 3))
            st['cote_item'].setText(_fmt(cote_val, 3))
            self._updating = False
            st['tab'] = (role, ouvrage_fid, fe_new, nom, fe_field)

            self._refresh_ouvrage_item(role, ouvrage_fid, fe_field, fe_new)

        else:
            # mode 'fe' : cote piquage + FE tabouret connus -> pente dérivée
            fe_val = self._current_ouvrage_fe(tab[0], tab[1])
            cote_val = _parse_num(st['cote_item'].text())
            if fe_val is None or cote_val is None:
                return
            pente = (cote_val - fe_val) / longueur * 100

            self._updating = True
            st['pente_item'].setText(_fmt(pente, 2))
            st['fe_item'].setText(_fmt(fe_val, 3))
            self._updating = False
            self._write_attr(self.couches[self.reseau]['branchement'],
                              fid, 'pente', round(pente, 3))

    def _recalc_branch_cote(self, bfid):
        """Réinterpole la cote de piquage d'un branchement sur sa conduite mère
        (cote = FE amont + (FE aval − FE amont) × pk / longueur_conduite), puis
        recalcule la ligne. Même formule que calc_pentes et DrawBranchementTool.

        Sans effet en mode 'pente_cote', où l'utilisateur a explicitement demandé
        que ce soit la pente qui pilote la cote."""
        st = self._branch_state.get(bfid)
        if not st or st['mode'] == 'pente_cote':
            return
        cond_fid, pk, cond_len = st['cond_fid'], st['pk'], st['cond_len']
        if cond_fid is None or pk is None or not cond_len:
            return
        cst = self._cond_state.get(cond_fid)
        if not cst or cst['amont'] is None or cst['aval'] is None:
            return

        fe_am = self._current_ouvrage_fe(cst['amont'][0], cst['amont'][1])
        fe_av = self._current_ouvrage_fe(cst['aval'][0], cst['aval'][1])
        if fe_am is None or fe_av is None:
            return

        cote = round(fe_am + (fe_av - fe_am) * (pk / cond_len), 3)
        # Valeur dérivée, mais consignée dans l'opération en cours : l'annulation
        # doit restaurer la cote telle qu'elle était, pas la recalculer.
        self._write_attr(self.couches[self.reseau]['branchement'], bfid,
                          'cote_piquage', cote, role='branchement')
        self._updating = True
        st['cote_item'].setText(_fmt(cote, 3))
        st['cote_item'].setForeground(_COLOR_DERIVED)
        self._updating = False

        self._recalc_branch_row(bfid)

    def _refresh_branch_piquages(self, cond_fid):
        """Les FE d'une conduite ont changé : réinterpole la cote de piquage de
        tous les branchements piqués dessus."""
        if self._in_piquage:
            return
        self._in_piquage = True
        try:
            for bfid in self._branch_by_cond.get(cond_fid, []):
                self._recalc_branch_cote(bfid)
        finally:
            self._in_piquage = False

    def _refresh_branchement_refs(self, role, fid):
        """Quand un TN/P/FE d'ouvrage change, met à jour les branchements qui le référencent."""
        for bfid, st in list(self._branch_state.items()):
            tab = st['tab']
            if tab and tab[0] == role and tab[1] == fid:
                new_val = self._current_ouvrage_fe(role, fid)
                st['tab'] = (tab[0], tab[1], new_val, tab[3], tab[4])
                self._recalc_branch_row(bfid)

    def _propagate_ouvrage(self, role, fid):
        """Répercute le changement de FE d'un regard/tabouret sur tout le reste :
        conduites qui s'y raccordent (FE amont/aval + pente), cotes de piquage des
        branchements portés par ces conduites, et branchements desservant l'ouvrage."""
        self._refresh_conduite_refs(role, fid)
        self._refresh_branchement_refs(role, fid)

    def _recalc_all_derived(self):
        """Réécrit toutes les valeurs dérivées du réseau actif à partir des FE des
        ouvrages : pente des conduites, cote de piquage puis pente des branchements.
        Appelé après une action globale de l'onglet « Chaîne regards PENTE »."""
        with self._operation(record_undo=False):
            for cfid in list(self._cond_state):
                self._recalc_cond_row(cfid)
            for bfid in list(self._branch_state):
                self._recalc_branch_row(bfid)

    # ------------------------------------------------------------------ sélection multiple / édition groupée

    def _on_selection_changed(self, table):
        items = [it for it in table.selectedItems() if it.flags() & Qt.ItemFlag.ItemIsEditable]
        if len(items) > 1:
            self._batch_items = items
            self._batch_table = table
            self.batch_label.setText(i18n.tr('ts_cellules_sel', n=len(items)))
            self.batch_bar.setVisible(True)
        else:
            self.batch_bar.setVisible(False)
            self._batch_items = []
            self._batch_table = None
        self._update_mini_map(table)

    def _apply_batch(self):
        val = self.batch_input.text().strip()
        if not val or not self._batch_items:
            return
        table = self._batch_table
        items = list(self._batch_items)
        table.blockSignals(True)
        for item in items:
            item.setText(val)
        table.blockSignals(False)

        role = self._role_of_table(table)
        with self._operation():
            for item in items:
                self._dispatch_cell_edit(role, item)

        self.batch_input.clear()
        self._clear_selection()

    def _dispatch_cell_edit(self, role, item):
        if role == 'conduite':
            self._handle_conduite_edit(item)
        elif role == 'branchement':
            self._handle_branchement_edit(item)
        else:
            self._handle_cell_edit(role, item)

    def _clear_selection(self):
        if self._batch_table is not None:
            self._batch_table.clearSelection()
        self.batch_bar.setVisible(False)
        self._batch_items = []
        self._batch_table = None

    def _role_of_table(self, table):
        for role, t in self.tables.items():
            if t is table:
                return role
        return None

    # ------------------------------------------------------------------ filtre / status

    def _apply_filter(self, text):
        text = text.strip().lower()
        for table in self.tables.values():
            for row in range(table.rowCount()):
                item0 = table.item(row, 0)
                match = (not text) or (item0 is not None and text in item0.text().lower())
                table.setRowHidden(row, not match)

    def _update_status(self):
        # Balayage complet de tous les onglets : une seule passe en fin
        # d'opération, pas une par cellule écrite.
        if self._op_depth:
            return
        counts = {role: self.tables[role].rowCount() for role in self.tables}
        n_missing = 0
        for table in self.tables.values():
            for row in range(table.rowCount()):
                for col in range(table.columnCount()):
                    it = table.item(row, col)
                    if it is not None and it.foreground().color() == _COLOR_MISSING:
                        n_missing += 1
        self.lbl_status.setText(
            i18n.tr(R.cle_role('ts_resume', self.reseau),
                    regards=counts['regard'], tabourets=counts['tabouret'],
                    conduites=counts['conduite'],
                    branchements=counts['branchement'],
                    reseau=self.reseau, manquantes=n_missing))

    # ------------------------------------------------------------------ lien carte

    def _deselect_all(self, *_args):
        """Vide la sélection carte laissée par le tableau (EU et EP) à la
        fermeture de la fenêtre, quel que soit le réseau affiché au moment
        de la fermeture."""
        for couches_reseau in self.couches.values():
            for layer in couches_reseau.values():
                # L'enregistrement du projet detruit les couches memoire et les
                # remplace par des couches GPKG : celles qu'on tient encore ici
                # peuvent avoir ete supprimees cote C++.
                if _layer_ok(layer):
                    layer.removeSelection()

    def _select_feature(self, role, fid):
        layer = self.couches[self.reseau][role]
        layer.removeSelection()
        layer.select(fid)

    def _feature_bbox(self, role, fid):
        layer = self.couches[self.reseau][role]
        feat = layer.getFeature(fid)
        if not feat.isValid():
            return None
        geom = feat.geometry()
        if geom is None or geom.isEmpty():
            return None
        return QgsRectangle(geom.boundingBox())

    def _zoom_to_item(self, role, item):
        fid = item.data(Qt.ItemDataRole.UserRole)
        if fid is None:
            return
        self._zoom_entite(role, fid)

    def _zoom_entite(self, role, fid):
        """Sélectionne l'entité et centre dessus l'aperçu ET la carte
        principale de QGIS."""
        self._select_feature(role, fid)
        self._mini_map_zoom(role, fid)

        if self.iface is None:
            return
        bbox = self._feature_bbox(role, fid)
        if bbox is None:
            return
        if bbox.width() == 0 and bbox.height() == 0:
            bbox.grow(5.0)
        else:
            bbox.scale(1.3)
        canvas = self.iface.mapCanvas()
        canvas.setExtent(bbox)
        canvas.refresh()

    def _zoom_ref_courante(self):
        """Bouton « Zoom sur l'entité » du panneau d'aperçu."""
        if self._ref_courante is None:
            return
        self._zoom_entite(*self._ref_courante)

    # ------------------------------------------------------------------ mini-carte d'aperçu

    def _set_mini_map_layers(self):
        c = self.couches[self.reseau]
        network_layers = [c['regard'], c['tabouret'], c['conduite'], c['branchement']]

        fond_layers = []
        if self.iface is not None:
            main_canvas = self.iface.mapCanvas()
            fond_layers = [l for l in main_canvas.layers() if l not in network_layers]
            self.mini_canvas.setDestinationCrs(main_canvas.mapSettings().destinationCrs())
        else:
            self.mini_canvas.setDestinationCrs(network_layers[0].crs())

        self.mini_canvas.setLayers(network_layers + fond_layers)

        ext = None
        for l in network_layers:
            e = l.extent()
            if e.isNull():
                continue
            if ext is None:
                ext = QgsRectangle(e)
            else:
                ext.combineExtentWith(e)
        if ext is not None:
            if ext.width() == 0 and ext.height() == 0:
                ext.grow(15.0)
            else:
                ext.scale(1.1)
            self.mini_canvas.setExtent(ext)
        self.mini_canvas.refresh()

    def _set_ref_courante(self, ref):
        """Entité visée par le panneau d'aperçu ; pilote le bouton de zoom."""
        self._ref_courante = ref
        if hasattr(self, 'btn_zoom_entite'):
            self.btn_zoom_entite.setEnabled(ref is not None)

    def _update_mini_map(self, table):
        items = table.selectedItems()
        if not items:
            self._set_ref_courante(None)
            return
        fid = items[0].data(Qt.ItemDataRole.UserRole)
        if table is getattr(self, 'chain_table', None):
            row = items[0].row()
            if not self._chain_nodes or row >= len(self._chain_nodes):
                self._set_ref_courante(None)
                return
            role = self._chain_nodes[row][0]
        else:
            role = self._role_of_table(table)
        if fid is None or role is None:
            self._set_ref_courante(None)
            return
        self._set_ref_courante((role, fid))
        self._select_feature(role, fid)
        self._mini_map_zoom(role, fid)

    def _mini_map_zoom(self, role, fid):
        bbox = self._feature_bbox(role, fid)
        if bbox is None:
            return
        if bbox.width() == 0 and bbox.height() == 0:
            bbox.grow(15.0)
        else:
            bbox.scale(2.5)
        self.mini_canvas.setExtent(bbox)
        self.mini_canvas.refresh()

    # ------------------------------------------------------------------ tri

    def _sort_by_column(self, role, col):
        prev = self._sort_state.get(role)
        ascending = not (prev and prev[0] == col and prev[1])
        self._sort_state[role] = (col, ascending)
        with self._operation(record_undo=False):
            if role in ('regard', 'tabouret'):
                self._load_regard_tabouret(role)
            elif role == 'conduite':
                self._load_conduites()
            else:
                self._load_branchements()
        self._apply_filter(self.search.text())

    # ------------------------------------------------------------------ TN automatique (MNT IGN)

    # Ce qui suit le TN quand on le change : TN = profondeur + FE, donc en
    # fixer un impose de recalculer l'une des deux autres valeurs.
    TN_DERIVE_FE = 'fe'                  # profondeur conservée, FE recalculé
    TN_DERIVE_PROFONDEUR = 'profondeur'  # fil d'eau conservé, profondeur recalculée

    def _appliquer_tn(self, role, fid, tn, derive=TN_DERIVE_FE):
        """Écrit le TN d'un ouvrage et rétablit TN = profondeur + FE.

        `_autofill_row` ne dérive que s'il manque exactement une des trois
        valeurs : quand les trois sont déjà renseignées, un nouveau TN les
        laisserait incohérentes. On tranche donc explicitement ici.

        `derive` dit laquelle des deux autres suit le TN : le FE (la
        profondeur de tranchée est conservée, cas d'une profondeur imposée)
        ou la profondeur (le fil d'eau est conservé, cas d'un calage
        hydraulique déjà fait). Quand la valeur à conserver est inconnue, on
        bascule sur l'autre plutôt que de ne rien faire.
        """
        layer = self.couches[self.reseau][role]
        fe_field = _FE_FIELD[role]
        feat = layer.getFeature(fid)
        prof = _fnum(feat['profondeur']) if feat.isValid() else None
        fe = _fnum(feat[fe_field]) if feat.isValid() else None

        tn = round(tn, 3)
        self._write_attr(layer, fid, 'tn', tn, role=role)
        self._refresh_ouvrage_item(role, fid, 'tn', tn)

        vers_fe = (derive == self.TN_DERIVE_FE and prof is not None) \
            or (derive != self.TN_DERIVE_FE and fe is None and prof is not None)

        if vers_fe:
            val = round(tn - prof, 3)
            self._write_attr(layer, fid, fe_field, val, role=role)
            self._refresh_ouvrage_item(role, fid, fe_field, val)
        elif fe is not None:
            val = round(tn - fe, 2)
            self._write_attr(layer, fid, 'profondeur', val, role=role)
            self._refresh_ouvrage_item(role, fid, 'profondeur', val)

        self._propagate_ouvrage(role, fid)

    def _remplir_tn_auto(self):
        """Renseigne le TN des regards et tabourets depuis les MNT de l'IGN.

        L'écriture entière tient dans une seule opération : un Ctrl+Z annule
        tout le lot, et le rapport CSV garde la trace de la source retenue pour
        chaque ouvrage — le schéma des couches n'ayant pas de champ de
        provenance."""
        from .tn_auto_dialog import TnAutoDialog
        from ..tools import altimetrie_qgis as aq
        from ..tools.qt_exec import exec_dialog

        dlg = TnAutoDialog(self.couches[self.reseau], self.reseau, parent=self)
        if not exec_dialog(dlg):
            return

        retenues = dlg.lignes_retenues
        if retenues:
            with self._operation():
                for ligne in retenues:
                    self._appliquer_tn(ligne['role'], ligne['fid'], ligne['z'],
                                        derive=dlg.derive)
            # L'onglet « Chaîne regards PENTE » lit les couches à la
            # construction de son tableau : sans ce rafraîchissement il
            # continuerait d'afficher les anciens TN, FE et pentes.
            if self._chain_nodes:
                self._refresh_chain_table()

        chemin = aq.ecrire_rapport(dlg.lignes_rapport, self.reseau)

        msg = i18n.tr('tn_applique', nb=len(retenues))
        if chemin:
            msg += "  " + i18n.tr('tn_rapport', chemin=chemin)
        self.lbl_status.setText(msg)

    # ------------------------------------------------------------------ navigation valeurs manquantes

    def _goto_next_missing(self):
        role = self._role_of_table(self.tabs.currentWidget())
        order = ['regard', 'tabouret', 'conduite', 'branchement']
        start_idx = order.index(role) if role in order else 0
        current_table = self.tabs.currentWidget()
        cur_row, cur_col = current_table.currentRow(), current_table.currentColumn()

        for offset in range(len(order) + 1):
            r = order[(start_idx + offset) % len(order)]
            table = self.tables[r]
            for row in range(table.rowCount()):
                for col in range(table.columnCount()):
                    if offset == 0 and (row, col) <= (cur_row, cur_col):
                        continue
                    it = table.item(row, col)
                    if it is not None and it.foreground().color() == _COLOR_MISSING \
                            and not table.isRowHidden(row):
                        self.tabs.setCurrentWidget(table)
                        table.setCurrentCell(row, col)
                        table.scrollToItem(it)
                        return

    # ------------------------------------------------------------------ copier / coller

    def _copy_selection(self):
        table = self.tabs.currentWidget()
        if not isinstance(table, QTableWidget):
            return
        ranges = table.selectedRanges()
        if not ranges:
            return
        rng = ranges[0]
        rows = range(rng.topRow(), rng.bottomRow() + 1)
        cols = range(rng.leftColumn(), rng.rightColumn() + 1)
        lines = []
        for row in rows:
            cells = []
            for col in cols:
                it = table.item(row, col)
                cells.append(it.text() if it is not None else '')
            lines.append('\t'.join(cells))
        QApplication.clipboard().setText('\n'.join(lines))

    def _paste_selection(self):
        table = self.tabs.currentWidget()
        if not isinstance(table, QTableWidget):
            return
        text = QApplication.clipboard().text()
        if not text:
            return
        role = self._role_of_table(table)
        start_row = max(table.currentRow(), 0)
        start_col = max(table.currentColumn(), 0)

        grid = [line.split('\t') for line in text.splitlines() if line != '']
        touched = []
        table.blockSignals(True)
        for dr, cells in enumerate(grid):
            row = start_row + dr
            if row >= table.rowCount():
                break
            for dc, value in enumerate(cells):
                col = start_col + dc
                if col >= table.columnCount():
                    continue
                it = table.item(row, col)
                if it is None or not (it.flags() & Qt.ItemFlag.ItemIsEditable):
                    continue
                it.setText(value.strip())
                touched.append(it)
        table.blockSignals(False)

        with self._operation():
            for it in touched:
                self._dispatch_cell_edit(role, it)

    # ------------------------------------------------------------------ annuler (Ctrl+Z)

    def _undo(self):
        """Annule la dernière opération, d'un bloc.

        Une entrée de la pile = une action utilisateur = toutes les valeurs
        qu'elle avait touchées, y compris les valeurs dérivées en cascade."""
        if not self._undo_stack:
            return
        groupe = self._undo_stack.pop()
        self._undoing = True
        try:
            with self._operation(record_undo=False):
                for entry in reversed(groupe):
                    self._write_attr(entry['layer'], entry['fid'], entry['fname'],
                                      entry['old'], role=entry['role'],
                                      record_undo=False)
                for entry in reversed(groupe):
                    self._refresh_after_write(entry['role'], entry['fid'],
                                               entry['fname'], entry['old'])
        finally:
            self._undoing = False

    def _refresh_after_write(self, role, fid, fname, value):
        """Répercute dans l'UI une écriture faite hors édition directe de cellule
        (utilisé par l'annulation)."""
        if fname == 'materiau':
            combo = self._combo_registry.get((role, fid))
            if combo is not None:
                self._updating = True
                idx = combo.findText(value or '')
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                else:
                    combo.setEditText(value or '')
                self._updating = False
        else:
            item = self._item_registry.get((role, fid, fname))
            if item is not None:
                decimals = item.data(Qt.ItemDataRole.UserRole + 2)
                self._updating = True
                if decimals is None:
                    item.setText('' if value in (None, NULL) else str(value))
                else:
                    fval = _fnum(value)
                    item.setText(_fmt(fval, decimals))
                    item.setForeground(_COLOR_MISSING if fval is None else QColor(0, 0, 0))
                self._updating = False

        if role in ('regard', 'tabouret'):
            item = self._item_registry.get((role, fid, fname))
            if item is not None:
                table = item.tableWidget()
                if table is not None:
                    self._autofill_row(role, table, item.row())
            self._propagate_ouvrage(role, fid)
        elif role == 'conduite':
            self._recalc_cond_row(fid)
        elif role == 'branchement':
            self._recalc_branch_row(fid)

        self._update_status()

    # ------------------------------------------------------------------ chaîne entre 2 regards

    def _build_chain_tab(self):
        tab = QWidget()
        v = QVBoxLayout(tab)

        sel_row = QHBoxLayout()
        sel_row.addWidget(QLabel(i18n.tr('ts_regard_depart')))
        self.combo_regard1 = QComboBox()
        self.combo_regard1.setToolTip(i18n.tr('ts_regard_depart_tip'))
        self.combo_regard1.setMinimumWidth(140)
        sel_row.addWidget(self.combo_regard1)

        btn_swap = QPushButton("⇄")
        btn_swap.setToolTip(i18n.tr('ts_swap_tip'))
        btn_swap.setFixedWidth(32)
        btn_swap.clicked.connect(self._chain_swap_regards)
        sel_row.addWidget(btn_swap)

        sel_row.addWidget(QLabel(i18n.tr('ts_regard_arrivee')))
        self.combo_regard2 = QComboBox()
        self.combo_regard2.setToolTip(i18n.tr('ts_regard_arrivee_tip'))
        self.combo_regard2.setMinimumWidth(140)
        sel_row.addWidget(self.combo_regard2)

        btn_detect = QPushButton(i18n.tr('ts_rechercher'))
        btn_detect.setToolTip(
            i18n.tr('ts_rechercher_tip'))
        btn_detect.clicked.connect(self._detect_chain)
        sel_row.addWidget(btn_detect)
        sel_row.addStretch()
        v.addLayout(sel_row)

        self.chain_status = QLabel(
            i18n.tr('ts_selectionnez_2'))
        self.chain_status.setWordWrap(True)
        self._chain_set_status(self.chain_status.text(), 'info')
        v.addWidget(self.chain_status)

        self.chain_profile = ChainProfileWidget()
        v.addWidget(self.chain_profile)

        self.chain_table = QTableWidget()
        self.chain_table.setColumnCount(7)
        self.chain_table.setHorizontalHeaderLabels([
            i18n.tr('col_ouvrage'), i18n.tr('col_type'),
            i18n.tr('col_tn'), i18n.tr('col_profondeur'),
            i18n.tr('col_fe'), i18n.tr('col_long_cumulee'), i18n.tr('col_pente_suivant')])
        self.chain_table.setToolTip(
            i18n.tr('ts_aide_tableau'))
        self.chain_table.setAlternatingRowColors(True)
        self.chain_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.chain_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                          | QAbstractItemView.EditTrigger.EditKeyPressed
                                          | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.chain_table.itemChanged.connect(self._handle_chain_edit)
        self.chain_table.itemSelectionChanged.connect(
            lambda: self._update_mini_map(self.chain_table))
        self.chain_table.itemDoubleClicked.connect(self._chain_zoom_to_item)
        v.addWidget(self.chain_table)

        actions_row = QHBoxLayout()

        grp1 = QGroupBox(i18n.tr('ts_grp1'))
        grp1.setToolTip(
            i18n.tr('ts_grp1_aide'))
        l1 = QHBoxLayout(grp1)
        self.chain_pente_input = QLineEdit()
        self.chain_pente_input.setPlaceholderText(i18n.tr('ts_ex_pente'))
        self.chain_pente_input.setFixedWidth(70)
        self.chain_pente_input.returnPressed.connect(self._chain_apply_pente_imposee)
        l1.addWidget(self.chain_pente_input)
        l1.addWidget(QLabel("%"))
        self.btn_chain_action1 = QPushButton(i18n.tr('appliquer'))
        self.btn_chain_action1.clicked.connect(self._chain_apply_pente_imposee)
        l1.addWidget(self.btn_chain_action1)
        actions_row.addWidget(grp1)

        grp2 = QGroupBox(i18n.tr('ts_grp2'))
        grp2.setToolTip(
            i18n.tr('ts_grp2_aide'))
        l2 = QHBoxLayout(grp2)
        self.btn_chain_action2 = QPushButton(i18n.tr('ts_calculer_appliquer'))
        self.btn_chain_action2.clicked.connect(self._chain_apply_pente_calculee)
        l2.addWidget(self.btn_chain_action2)
        actions_row.addWidget(grp2)

        grp3 = QGroupBox(i18n.tr('ts_grp3'))
        grp3.setToolTip(
            i18n.tr('ts_grp3_aide'))
        l3 = QHBoxLayout(grp3)
        self.chain_prof_input = QLineEdit("1.00")
        self.chain_prof_input.setFixedWidth(70)
        self.chain_prof_input.returnPressed.connect(self._chain_apply_profondeur_fixe)
        l3.addWidget(self.chain_prof_input)
        l3.addWidget(QLabel("m"))
        self.btn_chain_action3 = QPushButton(i18n.tr('appliquer'))
        self.btn_chain_action3.clicked.connect(self._chain_apply_profondeur_fixe)
        l3.addWidget(self.btn_chain_action3)
        actions_row.addWidget(grp3)

        v.addLayout(actions_row)

        self._chain_set_actions_enabled(False)

        self.tabs.addTab(tab, i18n.tr('ts_onglet_chaine'))

    def _chain_set_actions_enabled(self, enabled):
        for btn in (self.btn_chain_action1, self.btn_chain_action2, self.btn_chain_action3):
            btn.setEnabled(enabled)

    def _chain_set_status(self, text, kind='info'):
        colors = {
            'info':    '#555',
            'success': '#1a7a1a',
            'error':   '#b5322a',
        }
        self.chain_status.setStyleSheet(
            f"color: {colors.get(kind, '#555')}; font-weight: {'bold' if kind != 'info' else 'normal'};")
        self.chain_status.setText(text)

    def _chain_swap_regards(self):
        i1, i2 = self.combo_regard1.currentIndex(), self.combo_regard2.currentIndex()
        self.combo_regard1.setCurrentIndex(i2)
        self.combo_regard2.setCurrentIndex(i1)

    def _chain_ouvrages(self):
        """[(libellé, (rôle, fid))] proposés en départ / arrivée de chaîne : les
        regards (nœuds), et en AEP les compteurs, au bout des branchements."""
        out = [(_sval(f['nom'], f"#{f.id()}"), ('regard', f.id()))
               for f in self.couches[self.reseau]['regard'].getFeatures()]
        if R.est_aep(self.reseau):
            suffixe = i18n.tr(R.cle_role('col_tabouret', self.reseau))
            for f in self.couches[self.reseau]['tabouret'].getFeatures():
                out.append((f"{_sval(f['nom'], f'#{f.id()}')} ({suffixe})", ('tabouret', f.id())))
        # tri naturel : #2 avant #10, V2 avant V10
        return sorted(out, key=lambda e: [int(t) if t.isdigit() else t.lower()
                                          for t in re.split(r'(\d+)', e[0])])

    def _populate_chain_combos(self):
        if not hasattr(self, 'combo_regard1'):
            return
        ouvrages = self._chain_ouvrages()
        for combo in (self.combo_regard1, self.combo_regard2):
            cur = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for libelle, cle in ouvrages:
                combo.addItem(libelle, cle)
            idx = next((i for i in range(combo.count()) if combo.itemData(i) == cur), -1)
            if idx >= 0:
                combo.setCurrentIndex(idx)
            combo.blockSignals(False)

    def _find_regard_by_nom(self, nom):
        layer = self.couches[self.reseau]['regard']
        for f in layer.getFeatures():
            if _sval(f['nom'], f"#{f.id()}") == nom:
                return f
        return None

    def _build_graph(self):
        """Graphe non orienté des ouvrages du réseau actif :
        {(role, fid): [((role, fid), (couche, fid du tronçon), longueur), ...]}

        Tronçons : les conduites, coupées au droit des regards posés dessus
        sans les couper (robinet de branchement AEP), au prorata de leur
        longueur ; en AEP, aussi les branchements, pour atteindre les compteurs."""
        regard_layer = self.couches[self.reseau]['regard']
        tabouret_layer = self.couches[self.reseau]['tabouret']
        conduite_layer = self.couches[self.reseau]['conduite']
        adj = {}

        def lien(ka, kb, troncon, longueur):
            adj.setdefault(ka, []).append((kb, troncon, longueur))
            adj.setdefault(kb, []).append((ka, troncon, longueur))

        for feat in conduite_layer.getFeatures():
            geom = feat.geometry()
            if geom is None or geom.isEmpty():
                continue
            line = geom.asPolyline()
            if len(line) < 2:
                continue
            a = self._find_ouvrage(regard_layer, tabouret_layer, QgsPointXY(line[0]))
            b = self._find_ouvrage(regard_layer, tabouret_layer, QgsPointXY(line[-1]))
            if a is None or b is None:
                continue
            longueur = _fnum(feat['longueur']) or geom.length()
            ka, kb = (a[0], a[1]), (b[0], b[1])
            arrets = []
            for r in regard_layer.getFeatures(rect_request(geom.boundingBox().center(),
                                                           geom.boundingBox().width() / 2
                                                           + geom.boundingBox().height() / 2 + _SNAP_TOL)):
                if r.id() in (ka[1] if ka[0] == 'regard' else None, kb[1] if kb[0] == 'regard' else None):
                    continue
                rg = r.geometry()
                if rg is None or rg.isEmpty() or geom.distance(rg) > _SNAP_TOL:
                    continue
                arrets.append((geom.lineLocatePoint(rg), ('regard', r.id())))
            lg = geom.length() or 1.0
            points = [(0.0, ka)] + sorted(arrets) + [(lg, kb)]
            for (p0, k0), (p1, k1) in zip(points, points[1:]):
                lien(k0, k1, ('conduite', feat.id()), longueur * (p1 - p0) / lg)

        if R.est_aep(self.reseau):
            for feat in self.couches[self.reseau]['branchement'].getFeatures():
                geom = feat.geometry()
                if geom is None or geom.isEmpty():
                    continue
                line = geom.asPolyline()
                if len(line) < 2:
                    continue
                a = self._find_ouvrage(regard_layer, tabouret_layer, QgsPointXY(line[0]))
                b = self._find_ouvrage(regard_layer, tabouret_layer, QgsPointXY(line[-1]))
                if a is None or b is None:
                    continue
                lien((a[0], a[1]), (b[0], b[1]), ('branchement', feat.id()),
                     _fnum(feat['longueur']) or geom.length())
        return adj

    def _find_chain(self, key1, key2):
        """Plus court chemin (en nb de tronçons) entre 2 noeuds. Retourne une liste
        [(depuis, vers, conduite_fid, longueur), ...] ou None si pas de chemin."""
        adj = self._build_graph()
        visited = {key1: None}
        queue = deque([key1])
        while queue:
            cur = queue.popleft()
            if cur == key2:
                break
            for neigh, cfid, longueur in adj.get(cur, []):
                if neigh not in visited:
                    visited[neigh] = (cur, cfid, longueur)
                    queue.append(neigh)
        if key2 not in visited:
            return None
        path = []
        node = key2
        while node != key1:
            prev, cfid, longueur = visited[node]
            path.append((prev, node, cfid, longueur))
            node = prev
        path.reverse()
        return path

    def _detect_chain(self):
        nom1 = self.combo_regard1.currentText()
        nom2 = self.combo_regard2.currentText()
        key1, key2 = self.combo_regard1.currentData(), self.combo_regard2.currentData()
        if not key1 or not key2 or key1 == key2:
            self._chain_set_status(i18n.tr('ts_err_deux_regards'), 'error')
            self._chain_set_actions_enabled(False)
            return
        key1, key2 = tuple(key1), tuple(key2)
        if not all(self.couches[self.reseau][k[0]].getFeature(k[1]).isValid() for k in (key1, key2)):
            self._chain_set_status(i18n.tr('ts_err_regard_introuvable'), 'error')
            self._chain_set_actions_enabled(False)
            return
        path = self._find_chain(key1, key2)
        if path is None:
            self._chain_nodes = None
            self._chain_conduites = []
            self._chain_branchements = []
            self.chain_table.setRowCount(0)
            self.chain_profile.set_data([])
            self._chain_set_status(
                i18n.tr('ts_chaine_absente', debut=nom1, fin=nom2), 'error')
            self._chain_set_actions_enabled(False)
            return
        self._chain_nodes = [key1] + [step[1] for step in path]
        self._chain_segments = [step[3] for step in path]
        # tronçon = ('conduite', fid) ou ('branchement', fid) ; une conduite coupée
        # au droit d'un robinet de branchement apparaît deux fois
        self._chain_conduites = list(dict.fromkeys(t[1] for _a, _b, t, _l in path if t[0] == 'conduite'))
        self._chain_branchements = list(dict.fromkeys(t[1] for _a, _b, t, _l in path if t[0] == 'branchement'))
        self._chain_force_fe_mode()
        self._chain_set_status(
            i18n.tr('ts_chaine_trouvee', nb=len(self._chain_nodes),
                    longueur=f"{sum(self._chain_segments):.1f}"), 'success')
        self._chain_set_actions_enabled(True)
        self._refresh_chain_table()
        self._chain_zoom_whole()

    def _chain_zoom_to_item(self, item):
        row = item.row()
        if not self._chain_nodes or row >= len(self._chain_nodes):
            return
        role, _fid = self._chain_nodes[row]
        self._zoom_to_item(role, item)

    def _chain_zoom_whole(self):
        """Zoome la carte principale et la mini-carte sur l'ensemble de la chaîne
        (ouvrages + conduites), et sélectionne ces entités."""
        if not self._chain_nodes:
            return
        ext = None
        for role, fid in self._chain_nodes:
            bbox = self._feature_bbox(role, fid)
            if bbox is None:
                continue
            if ext is None:
                ext = QgsRectangle(bbox)
            else:
                ext.combineExtentWith(bbox)

        conduite_layer = self.couches[self.reseau]['conduite']
        branchement_layer = self.couches[self.reseau]['branchement']
        troncons = ([(conduite_layer, f) for f in self._chain_conduites]
                    + [(branchement_layer, f) for f in getattr(self, '_chain_branchements', [])])
        for layer_t, tfid in troncons:
            feat = layer_t.getFeature(tfid)
            if not feat.isValid():
                continue
            geom = feat.geometry()
            if geom is None or geom.isEmpty():
                continue
            bbox = geom.boundingBox()
            if ext is None:
                ext = QgsRectangle(bbox)
            else:
                ext.combineExtentWith(bbox)

        if ext is None:
            return
        if ext.width() == 0 and ext.height() == 0:
            ext.grow(15.0)
        else:
            ext.scale(1.3)

        self.mini_canvas.setExtent(ext)
        self.mini_canvas.refresh()
        if self.iface is not None:
            canvas = self.iface.mapCanvas()
            canvas.setExtent(ext)
            canvas.refresh()

        regard_layer = self.couches[self.reseau]['regard']
        tabouret_layer = self.couches[self.reseau]['tabouret']
        regard_layer.removeSelection()
        tabouret_layer.removeSelection()
        conduite_layer.removeSelection()
        branchement_layer.removeSelection()
        for role, fid in self._chain_nodes:
            self.couches[self.reseau][role].select(fid)
        for layer_t, tfid in troncons:
            layer_t.select(tfid)

    def _chain_force_fe_mode(self):
        """Force le mode 'FE amont + aval' (dérive la pente) sur les conduites de la
        chaîne, pour que la cascade FE se propage de façon cohérente avec l'onglet
        Conduites après une modification depuis cet onglet."""
        for cfid in getattr(self, '_chain_conduites', []):
            st = self._cond_state.get(cfid)
            if st and st['mode'] != 'fe':
                st['mode'] = 'fe'
                self._apply_cond_mode_style(cfid)
        for bfid in getattr(self, '_chain_branchements', []):
            st = self._branch_state.get(bfid)
            if st and st['mode'] != 'fe':
                st['mode'] = 'fe'
                self._apply_branch_mode_style(bfid)

    def _refresh_chain_table(self):
        if not self._chain_nodes:
            return
        table = self.chain_table
        table.blockSignals(True)
        table.setRowCount(len(self._chain_nodes))
        cum = 0.0
        fe_values = []
        profile_data = []
        for i, (role, fid) in enumerate(self._chain_nodes):
            layer = self.couches[self.reseau][role]
            feat = layer.getFeature(fid)
            if i > 0:
                cum += self._chain_segments[i - 1]
            fe_field = _FE_FIELD[role]
            tn = _fnum(feat['tn'])
            profondeur = _fnum(feat['profondeur'])
            fe = _fnum(feat[fe_field])
            fe_values.append(fe)
            profile_data.append({
                'nom': _sval(feat['nom'], f"#{fid}"),
                'cum': cum, 'tn': tn, 'profondeur': profondeur, 'fe': fe,
            })

            it0 = QTableWidgetItem(_sval(feat['nom'], f"#{fid}"))
            it0.setFlags(it0.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it0.setData(Qt.ItemDataRole.UserRole, fid)
            table.setItem(i, 0, it0)

            it1 = QTableWidgetItem(i18n.tr(R.cle_role(
                'col_regard' if role == 'regard' else 'col_tabouret', self.reseau)))
            it1.setFlags(it1.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it1.setData(Qt.ItemDataRole.UserRole, fid)
            table.setItem(i, 1, it1)

            table.setItem(i, 2, self._make_item(tn, 3, fid, 'tn'))
            table.setItem(i, 3, self._make_item(profondeur, 2, fid, 'profondeur'))
            table.setItem(i, 4, self._make_item(fe, 3, fid, fe_field))

            it_cum = QTableWidgetItem(_fmt(cum, 2))
            it_cum.setFlags(it_cum.flags() & ~Qt.ItemFlag.ItemIsEditable)
            it_cum.setForeground(_COLOR_DERIVED)
            it_cum.setData(Qt.ItemDataRole.UserRole, fid)
            table.setItem(i, 5, it_cum)

        n = len(self._chain_nodes)
        for i in range(n - 1):
            longueur = self._chain_segments[i]
            fe_a, fe_b = fe_values[i], fe_values[i + 1]
            pente = None
            if fe_a is not None and fe_b is not None and longueur:
                pente = (fe_a - fe_b) / longueur * 100
            it_pente = QTableWidgetItem(_fmt(pente, 3))
            it_pente.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            it_pente.setFlags(it_pente.flags() | Qt.ItemFlag.ItemIsEditable)
            it_pente.setForeground(_COLOR_MISSING if pente is None else QColor(0, 0, 0))
            table.setItem(i, 6, it_pente)

        it_last = QTableWidgetItem('')
        it_last.setFlags(it_last.flags() & ~Qt.ItemFlag.ItemIsEditable)
        table.setItem(n - 1, 6, it_last)

        table.blockSignals(False)
        table.resizeColumnsToContents()

        self.chain_profile.set_data(profile_data)

    def _handle_chain_edit(self, item):
        if self._updating or not self._chain_nodes:
            return
        row, col = item.row(), item.column()
        if row >= len(self._chain_nodes):
            return

        if col == 6:
            self._chain_edit_pente(row, item)
            return
        if col not in (2, 3, 4):
            return

        role, fid = self._chain_nodes[row]
        fname = item.data(Qt.ItemDataRole.UserRole + 1)
        decimals = item.data(Qt.ItemDataRole.UserRole + 2)
        value = _parse_num(item.text())
        self._updating = True
        item.setText(_fmt(value, decimals))
        item.setForeground(_COLOR_MISSING if value is None else QColor(0, 0, 0))
        self._updating = False

        layer = self.couches[self.reseau][role]
        with self._operation():
            self._write_attr(layer, fid, fname, value, role=role)
            self._refresh_after_write(role, fid, fname, value)
            self._chain_derive_third(role, fid, fname, value)
            self._chain_cascade_from(row)
        self._refresh_chain_table()

    def _chain_derive_third(self, role, fid, fname, value):
        """TN, Profondeur et FE sont liés par TN = Profondeur + FE : modifier l'un
        des trois recalcule toujours un des deux autres (Profondeur = valeur
        dérivée par défaut, sauf si c'est elle qu'on vient d'éditer)."""
        fe_field = _FE_FIELD[role]
        layer = self.couches[self.reseau][role]
        feat = layer.getFeature(fid)
        tn = _fnum(feat['tn'])
        fe = _fnum(feat[fe_field])

        if fname == fe_field:
            if tn is None:
                return
            new_prof = round(tn - value, 2) if value is not None else None
            self._write_attr(layer, fid, 'profondeur', new_prof, role=role)
            self._refresh_after_write(role, fid, 'profondeur', new_prof)
        elif fname == 'profondeur':
            if tn is None:
                return
            new_fe = round(tn - value, 3) if value is not None else None
            self._write_attr(layer, fid, fe_field, new_fe, role=role)
            self._refresh_after_write(role, fid, fe_field, new_fe)
        elif fname == 'tn':
            if fe is None:
                return
            new_prof = round(value - fe, 2) if value is not None else None
            self._write_attr(layer, fid, 'profondeur', new_prof, role=role)
            self._refresh_after_write(role, fid, 'profondeur', new_prof)

    def _chain_edit_pente(self, row, item):
        if row >= len(self._chain_nodes) - 1:
            self._updating = True
            item.setText('')
            self._updating = False
            return
        pente = _parse_num(item.text())
        self._updating = True
        item.setText(_fmt(pente, 3))
        self._updating = False
        if pente is None:
            return
        with self._operation():
            self._chain_cascade_from(row)
        self._refresh_chain_table()

    def _chain_cascade_from(self, start_row):
        """Recalcule le FE (et la profondeur si TN connu) des noeuds situés après
        `start_row`, tronçon par tronçon, à partir de la pente actuellement affichée
        pour chaque tronçon. S'arrête au premier tronçon dont la pente est inconnue."""
        if not self._chain_nodes:
            return
        self._chain_force_fe_mode()

        role0, fid0 = self._chain_nodes[start_row]
        fe_prev = self._get_fe(role0, fid0)
        if fe_prev is None:
            return

        for i in range(start_row, len(self._chain_nodes) - 1):
            pente_item = self.chain_table.item(i, 6)
            pente = _parse_num(pente_item.text()) if pente_item is not None else None
            if pente is None:
                break
            longueur = self._chain_segments[i]
            fe_next = fe_prev - (pente / 100.0) * longueur

            role_n, fid_n = self._chain_nodes[i + 1]
            layer_n = self.couches[self.reseau][role_n]
            fe_field_n = _FE_FIELD[role_n]
            fe_next_r = round(fe_next, 3)
            self._write_attr(layer_n, fid_n, fe_field_n, fe_next_r, role=role_n)
            self._refresh_after_write(role_n, fid_n, fe_field_n, fe_next_r)

            feat_n = layer_n.getFeature(fid_n)
            tn_n = _fnum(feat_n['tn'])
            if tn_n is not None:
                prof_n = round(tn_n - fe_next, 2)
                self._write_attr(layer_n, fid_n, 'profondeur', prof_n, role=role_n)
                self._refresh_after_write(role_n, fid_n, 'profondeur', prof_n)

            # _refresh_after_write() a déjà répercuté le nouveau FE sur les onglets
            # Conduites (FE amont/aval + pente) et Branchements (cote de piquage
            # + pente) via _propagate_ouvrage().
            fe_prev = fe_next

    def _get_fe(self, role, fid):
        layer = self.couches[self.reseau][role]
        feat = layer.getFeature(fid)
        if not feat.isValid():
            return None
        return _fnum(feat[_FE_FIELD[role]])

    def _chain_cascade_pente(self, pente):
        """Applique `pente` (%) depuis le 1er noeud de la chaîne vers le dernier,
        en recalculant le FE (et la profondeur si TN connu) de chaque noeud suivant."""
        role0, fid0 = self._chain_nodes[0]
        layer0 = self.couches[self.reseau][role0]
        fe_prev = _fnum(layer0.getFeature(fid0)[_FE_FIELD[role0]])
        if fe_prev is None:
            self._chain_set_status(
                i18n.tr('ts_fe_inconnu',
                        ouvrage=self.combo_regard1.currentText()), 'error')
            return False

        with self._operation():
            for i in range(1, len(self._chain_nodes)):
                role, fid = self._chain_nodes[i]
                longueur = self._chain_segments[i - 1]
                fe_new = fe_prev - (pente / 100.0) * longueur
                layer = self.couches[self.reseau][role]
                fe_field = _FE_FIELD[role]
                self._write_attr(layer, fid, fe_field, round(fe_new, 3), role=role)

                feat = layer.getFeature(fid)
                tn = _fnum(feat['tn'])
                if tn is not None:
                    self._write_attr(layer, fid, 'profondeur', round(tn - fe_new, 2), role=role)

                fe_prev = fe_new

        self._reload_all()
        self._recalc_all_derived()
        self._refresh_chain_table()
        return True

    def _chain_apply_pente_imposee(self):
        if not self._chain_nodes:
            self._chain_set_status(i18n.tr('ts_err_chaine_dabord'), 'error')
            return
        pente = _parse_num(self.chain_pente_input.text())
        if pente is None:
            self._chain_set_status(
                i18n.tr('ts_err_pente_invalide'), 'error')
            return
        if self._chain_cascade_pente(pente):
            self._chain_set_status(
                i18n.tr('ts_pente_appliquee', pente=f"{pente:.3f}",
                        ouvrage=self.combo_regard1.currentText()), 'success')

    def _chain_apply_pente_calculee(self):
        if not self._chain_nodes or len(self._chain_nodes) < 2:
            self._chain_set_status(i18n.tr('ts_err_chaine_dabord'), 'error')
            return
        role0, fid0 = self._chain_nodes[0]
        role1, fid1 = self._chain_nodes[-1]
        fe0 = _fnum(self.couches[self.reseau][role0].getFeature(fid0)[_FE_FIELD[role0]])
        fe1 = _fnum(self.couches[self.reseau][role1].getFeature(fid1)[_FE_FIELD[role1]])
        total = sum(self._chain_segments)
        if fe0 is None or fe1 is None or not total:
            self._chain_set_status(
                i18n.tr('ts_fe_extremites_manquants'), 'error')
            return
        pente = (fe0 - fe1) / total * 100
        if self._chain_cascade_pente(pente):
            self._chain_set_status(
                i18n.tr('ts_pente_calculee', pente=f"{pente:.3f}",
                        longueur=f"{total:.1f}"), 'success')

    def _chain_apply_profondeur_fixe(self):
        if not self._chain_nodes:
            self._chain_set_status(i18n.tr('ts_err_chaine_dabord'), 'error')
            return
        prof = _parse_num(self.chain_prof_input.text())
        if prof is None:
            self._chain_set_status(
                i18n.tr('ts_err_prof_invalide'), 'error')
            return

        n_skipped = 0
        with self._operation():
            for role, fid in self._chain_nodes:
                layer = self.couches[self.reseau][role]
                feat = layer.getFeature(fid)
                self._write_attr(layer, fid, 'profondeur', round(prof, 2), role=role)
                tn = _fnum(feat['tn'])
                if tn is not None:
                    fe_field = _FE_FIELD[role]
                    self._write_attr(layer, fid, fe_field, round(tn - prof, 3), role=role)
                else:
                    n_skipped += 1

        self._reload_all()
        self._recalc_all_derived()
        self._refresh_chain_table()
        msg = i18n.tr('ts_profondeur_appliquee', prof=f"{prof:.2f}",
                      nb=len(self._chain_nodes))
        if n_skipped:
            msg += i18n.tr('ts_sans_tn', nb=n_skipped)
        self._chain_set_status(msg, 'success')

    # ------------------------------------------------------------------ raccourcis clavier

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Undo):
            self._undo()
            return
        if event.matches(QKeySequence.StandardKey.Copy):
            self._copy_selection()
            return
        if event.matches(QKeySequence.StandardKey.Paste):
            self._paste_selection()
            return
        super().keyPressEvent(event)
