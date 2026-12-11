from qgis.core import NULL, Qgis, QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from . import layer_ok as _ok
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QFormLayout, QLineEdit,
    QSpinBox, QDialogButtonBox, QLabel, QMessageBox, QCheckBox,
)

from . import i18n
from . import reseaux as R

from .graph_utils import _to_float, build_graph, bfs
from .qt_exec import exec_dialog

# Piquage : « P » seul. Le réseau se lit déjà à la couleur de l'étiquette
# (rouge EU, bleu EP) et un préfixe court tient dans le pavé du plan.
_DEFAULTS = {
    'EU': {'regard': 'REU',  'tabouret': 'EU-BRCHT', 'piquage': 'P'},
    'EP': {'regard': 'REP',  'tabouret': 'EP-BRCHT', 'piquage': 'P'},
}


# ─────────────────────────────────────────────────────────────────────────────
#  Dialog de saisie des préfixes
# ─────────────────────────────────────────────────────────────────────────────

class _PrefixDialog(QDialog):

    def __init__(self, default_regard, default_tabouret, parent=None,
                 default_piquage='P'):
        super().__init__(parent)
        self.setWindowTitle(i18n.tr('ot_renum_titre'))
        layout = QVBoxLayout(self)

        def _spinbox(default=1):
            sb = QSpinBox()
            sb.setMinimum(0)
            sb.setMaximum(9999)
            sb.setValue(default)
            return sb

        form = QFormLayout()
        self.ed_regard      = QLineEdit(default_regard)
        self.sb_start_reg   = _spinbox(1)
        self.ed_tabouret    = QLineEdit(default_tabouret)
        self.sb_start_tab   = _spinbox(1)

        form.addRow(i18n.tr('ot_lbl_prefixe_regards'),   self.ed_regard)
        form.addRow(i18n.tr('ot_lbl_depart_regards'),   self.sb_start_reg)
        form.addRow(i18n.tr('ot_lbl_prefixe_tabourets'), self.ed_tabouret)
        form.addRow(i18n.tr('ot_lbl_depart_tabourets'), self.sb_start_tab)
        # Piquages : numérotés dans l'ordre des branchements, comme les
        # tabourets ; décochable pour ne renuméroter que les ouvrages.
        self.cb_piquage     = QCheckBox(i18n.tr('ot_lbl_piquages'))
        self.cb_piquage.setChecked(True)
        self.ed_piquage     = QLineEdit(default_piquage)
        self.sb_start_piq   = _spinbox(1)
        form.addRow(self.cb_piquage)
        form.addRow(i18n.tr('ot_lbl_prefixe_piquages'), self.ed_piquage)
        form.addRow(i18n.tr('ot_lbl_depart_piquages'), self.sb_start_piq)
        self.cb_piquage.toggled.connect(self.ed_piquage.setEnabled)
        self.cb_piquage.toggled.connect(self.sb_start_piq.setEnabled)
        layout.addLayout(form)

        note = QLabel(i18n.tr('ot_renum_exemple'))
        note.setWordWrap(True)
        layout.addWidget(note)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    @property
    def regard_prefix(self):
        return self.ed_regard.text().strip()

    @property
    def tabouret_prefix(self):
        return self.ed_tabouret.text().strip()

    @property
    def start_num_regard(self):
        return self.sb_start_reg.value()

    @property
    def start_num_tabouret(self):
        return self.sb_start_tab.value()

    @property
    def numeroter_piquages(self):
        return self.cb_piquage.isChecked()

    @property
    def piquage_prefix(self):
        return self.ed_piquage.text().strip()

    @property
    def start_num_piquage(self):
        return self.sb_start_piq.value()


# ─────────────────────────────────────────────────────────────────────────────
#  Outil carte
# ─────────────────────────────────────────────────────────────────────────────

class RenommerTool(QgsMapTool):
    """
    1er clic = regard départ (vert), 2e clic = regard arrivée.
    BFS pour trouver le chemin, puis dialogue préfixes → renommage.
    """

    _SNAP_TOL_PX = 20
    _SNAP_TOL_M  = 0.05

    def __init__(self, canvas, iface, reseau, couches):
        super().__init__(canvas)
        self.canvas  = canvas
        self.iface   = iface
        self.reseau  = reseau
        self.couches = couches

        self._start      = None
        self._start_band = None
        self._hover_band = None

    # ------------------------------------------------------------------ cycle

    def activate(self):
        super().activate()
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self.iface.messageBar().pushMessage(
            i18n.tr('ot_titre_renum', reseau=self.reseau),
            i18n.tr('ot_aide_renum'),
            level=Qgis.MessageLevel.Info, duration=0,
        )

    def deactivate(self):
        self.iface.messageBar().clearWidgets()
        self._reset()
        super().deactivate()

    # ------------------------------------------------------------------ events

    def canvasMoveEvent(self, event):
        feat = self._nearest_regard(self.toMapCoordinates(event.pos()))
        if feat:
            if self._hover_band is None:
                self._hover_band = self._make_pt_band(QColor(255, 165, 0))
            self._hover_band.setToGeometry(feat.geometry(), self.couches['regard'])
        else:
            self._clear_band('_hover_band')

    def canvasReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        feat = self._nearest_regard(self.toMapCoordinates(event.pos()))
        if feat is None:
            return

        if self._start is None:
            self._start = feat
            self._start_band = self._make_pt_band(QColor(0, 200, 0))
            self._start_band.setToGeometry(feat.geometry(), self.couches['regard'])
        else:
            if feat.id() != self._start.id():
                self._rename_path(self._start, feat)
            self._reset()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._reset()

    # ------------------------------------------------------------------ renommage

    def _rename_path(self, start, end):
        graph, regards = build_graph(self.couches['conduite'], self.couches['regard'],
                                     tol=self._SNAP_TOL_M)
        r_ids, c_feats = bfs(graph, start.id(), end.id())

        if r_ids is None:
            QMessageBox.warning(
                None, i18n.tr('ot_renumerotation'),
                i18n.tr('po_aucun_chemin'))
            return

        if R.est_aep(self.reseau):
            self._renommer_aep(r_ids, c_feats, regards)
            return

        defaults = _DEFAULTS.get(self.reseau, _DEFAULTS['EU'])
        dlg = _PrefixDialog(defaults['regard'], defaults['tabouret'],
                            self.iface.mainWindow(),
                            default_piquage=defaults.get('piquage', 'P'))
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            return

        reg_prefix  = dlg.regard_prefix
        tab_prefix  = dlg.tabouret_prefix
        n_reg       = dlg.start_num_regard
        n_tab_start = dlg.start_num_tabouret
        # Dialogue de substitution (API, recettes) sans les trois attributs :
        # piquages numérotés par défaut.
        piq_on     = getattr(dlg, 'numeroter_piquages', True)
        piq_prefix = getattr(dlg, 'piquage_prefix', defaults.get('piquage', 'P'))
        n_piq      = getattr(dlg, 'start_num_piquage', 1)

        # ── Renommer les regards ─────────────────────────────────────────────
        regard_layer = self.couches['regard']
        nom_reg_idx  = regard_layer.fields().indexOf('nom')
        regard_layer.startEditing()
        for i, rid in enumerate(r_ids):
            regard_layer.changeAttributeValue(
                rid, nom_reg_idx, f"{reg_prefix}{n_reg + i:02d}")
        regard_layer.commitChanges()

        # ── Tabourets rattachés, ordonnés par abscisse depuis le départ ──────
        # `pk_debut` se mesure depuis le premier sommet de la conduite, qui
        # n'est pas son extrémité amont : la numérisation ne dit rien du sens
        # d'écoulement. Trier dessus numérotait les tabourets de l'aval vers
        # l'amont sur tout tronçon numérisé à rebours — invisible quand la rue
        # descend dans le sens où elle a été saisie, systématique sinon.
        #
        # Le sens, c'est `start` qui le donne : le regard de départ, choisi par
        # l'opérateur ou passé par la recette. On le suit. `c_feats[i]` relie
        # `r_ids[i]` à `r_ids[i+1]`, donc la conduite est parcourue à l'endroit
        # si son premier sommet touche `r_ids[i]`. De quoi convertir chaque
        # `pk_debut` en une **abscisse unique mesurée depuis le départ** : un
        # seul nombre à trier, et qui se lit — « ce branchement est à 137 m de
        # l'amont ».
        abscisses = {}          # {id_conduite: (origine, sens, longueur)}
        cumul = 0.0
        for i, c in enumerate(c_feats):
            line   = c.geometry().asPolyline()
            length = c.geometry().length()
            amont  = regards.get(r_ids[i])
            sens   = 1.0
            if line and amont is not None and not amont.geometry().isEmpty():
                pt = QgsPointXY(amont.geometry().asPoint())
                if pt.distance(QgsPointXY(line[0])) \
                        > pt.distance(QgsPointXY(line[-1])):
                    sens = -1.0
            abscisses[c.id()] = (cumul, sens, length)
            cumul += length

        br_on_path = []
        for br in self.couches['branchement'].getFeatures():
            repere = abscisses.get(br['id_conduite'])
            if repere is None:
                continue
            origine, sens, length = repere
            pk = _to_float(br['pk_debut']) or 0.0
            br_on_path.append(
                (origine + (pk if sens > 0 else length - pk), br))
        br_on_path.sort(key=lambda x: x[0])

        tabouret_layer = self.couches['tabouret']
        nom_tab_idx    = tabouret_layer.fields().indexOf('nom')

        tab_pts = {
            feat.id(): QgsPointXY(feat.geometry().asPoint())
            for feat in tabouret_layer.getFeatures()
            if not feat.geometry().isEmpty()
        }

        tabouret_layer.startEditing()
        tab_num = n_tab_start
        for _s, br in br_on_path:
            geom = br.geometry()
            if geom.isEmpty():
                continue
            line = geom.asPolyline()
            if not line:
                continue
            end_pt = QgsPointXY(line[-1])
            # Un tabouret déjà nommé sort du jeu : deux branchements arrivant au
            # même point rebaptisaient sinon le même tabouret deux fois, et son
            # voisin restait sans nom.
            proche = [fid for fid, rpt in tab_pts.items()
                      if end_pt.distance(rpt) <= self._SNAP_TOL_M]
            if not proche:
                continue
            fid = min(proche, key=lambda i: end_pt.distance(tab_pts[i]))
            tabouret_layer.changeAttributeValue(
                fid, nom_tab_idx, f"{tab_prefix}{tab_num:02d}")
            del tab_pts[fid]
            tab_num += 1
        tabouret_layer.commitChanges()

        # ── Piquages : même parcours que les tabourets ───────────────────────
        # Un piquage = le départ d'un branchement. Il suit donc le même ordre
        # (abscisse depuis le départ choisi) : P05 est le départ du même
        # branchement que le 5e tabouret. Tous les branchements du chemin en
        # reçoivent un, tabouret ou non à leur arrivée ; ceux dont id_conduite
        # est vide (non raccordés) ne sont pas sur le chemin et sont laissés.
        nb_piq = 0
        if piq_on:
            from ..gui.etiquettes import ensure_champ_piquage, CHAMP_PIQUAGE
            br_layer_piq = self.couches['branchement']
            ensure_champ_piquage(br_layer_piq)
            idx_piq = br_layer_piq.fields().indexOf(CHAMP_PIQUAGE)
            br_layer_piq.startEditing()
            for _s, br in br_on_path:
                if br.geometry().isEmpty():
                    continue
                br_layer_piq.changeAttributeValue(
                    br.id(), idx_piq, f"{piq_prefix}{n_piq + nb_piq:02d}")
                nb_piq += 1
            br_layer_piq.commitChanges()

        from ..gui.etiquettes import sync_labels_after_rename
        sync_labels_after_rename(regard_layer,   'regard',   self.reseau)
        sync_labels_after_rename(tabouret_layer, 'tabouret', self.reseau)
        br_layer = self.couches.get('branchement')
        if br_layer and _ok(br_layer):
            sync_labels_after_rename(br_layer, 'branchement', self.reseau)

        self.iface.mapCanvas().refresh()

        nb_reg = len(r_ids)
        nb_tab = tab_num - n_tab_start
        msg = i18n.tr(
            'ot_renum_regards', nb=nb_reg,
            debut=f"{reg_prefix}{n_reg:02d}",
            fin=f"{reg_prefix}{n_reg + nb_reg - 1:02d}")
        if nb_tab:
            msg += "\n" + i18n.tr(
                'ot_renum_tabourets', nb=nb_tab,
                debut=f"{tab_prefix}{n_tab_start:02d}",
                fin=f"{tab_prefix}{tab_num - 1:02d}")
        else:
            msg += "\n" + i18n.tr('ot_renum_sans_tabouret')
        if nb_piq:
            msg += "\n" + i18n.tr(
                'ot_renum_piquages', nb=nb_piq,
                debut=f"{piq_prefix}{n_piq:02d}",
                fin=f"{piq_prefix}{n_piq + nb_piq - 1:02d}")
        QMessageBox.information(None, i18n.tr('ot_renumerotation'), msg)

    # ------------------------------------------------------------------ AEP

    def _renommer_aep(self, r_ids, c_feats, regards):
        """Numérote les appareils AEP du chemin, un compteur par type.

        Préfixes du registre (V, RB, VT, VD, PI, BI, RP, CPT, PU), deux chiffres
        au moins, dans l'ordre du chemin depuis le nœud de départ. Les
        robinets de branchement, posés au milieu des tronçons, prennent
        l'abscisse de leur piquage : leur ordre suit celui des branchements
        le long de la conduite, donc celui des lots. Nœuds muets et
        raccordements sur existant ne sont pas touchés.
        """
        depart = self._demander_depart()
        if depart is None:
            return

        # Abscisse cumulée de chaque nœud du chemin, et repère de chaque
        # conduite pour y situer les piquages (même calcul que les tabourets).
        noeuds = self.couches['regard']
        abscisse = {}
        reperes = {}
        cumul = 0.0
        for i, c in enumerate(c_feats):
            abscisse.setdefault(r_ids[i], cumul)
            line = c.geometry().asPolyline()
            length = c.geometry().length()
            amont = regards.get(r_ids[i])
            sens = 1.0
            if line and amont is not None and not amont.geometry().isEmpty():
                pt = QgsPointXY(amont.geometry().asPoint())
                if pt.distance(QgsPointXY(line[0])) > pt.distance(QgsPointXY(line[-1])):
                    sens = -1.0
            reperes[c.id()] = (cumul, sens, length)
            cumul += length
        if r_ids:
            abscisse.setdefault(r_ids[-1], cumul)

        # Robinets : abscisse du piquage de leur branchement. On garde aussi
        # l'arrivée de chaque branchement, pour nommer son regard compteur.
        from .spatial_utils import nearest_point_feature
        arrivees = []       # [(fid du robinet, extrémité du branchement)]
        for br in self.couches['branchement'].getFeatures():
            repere = reperes.get(br['id_conduite'])
            if repere is None or br.geometry().isEmpty():
                continue
            origine, sens, length = repere
            pk = _to_float(br['pk_debut']) or 0.0
            line = br.geometry().asPolyline()
            depart_br = QgsPointXY(line[0])
            rob, _ = nearest_point_feature(noeuds, depart_br, self._SNAP_TOL_M)
            if rob is not None and rob.id() not in abscisse:
                abscisse[rob.id()] = origine + (pk if sens > 0 else length - pk)
            if rob is not None and rob['type'] == R.AEP_NOEUD_BRANCHEMENT:
                arrivees.append((rob.id(), QgsPointXY(line[-1])))

        par_type = {}
        for f in noeuds.getFeatures():
            if f.id() not in abscisse:
                continue
            prefixe = R.aep_prefixe(f['type'])
            if prefixe:
                par_type.setdefault(f['type'], []).append((abscisse[f.id()], f.id()))

        idx_nom = noeuds.fields().indexOf('nom')
        noeuds.startEditing()
        lignes = []
        numeros = {}        # {fid: numéro « 05 »} des robinets renommés
        for code in R.aep_numerotes():
            items = sorted(par_type.get(code, []))
            if not items:
                continue
            prefixe = R.aep_prefixe(code)
            for n, (_s, fid) in enumerate(items):
                noeuds.changeAttributeValue(fid, idx_nom, f"{prefixe}{depart + n:02d}")
                if code == R.AEP_NOEUD_BRANCHEMENT:
                    numeros[fid] = f"{depart + n:02d}"
            lignes.append(i18n.tr(
                'ot_renum_aep_ligne', type=R.libelle_type(code), nb=len(items),
                debut=f"{prefixe}{depart:02d}",
                fin=f"{prefixe}{depart + len(items) - 1:02d}"))
        noeuds.commitChanges()

        nb_rc = self._nommer_regards_compteurs(arrivees, numeros)
        if nb_rc:
            lignes.append(i18n.tr('ot_renum_aep_rc',
                                  type=R.libelle_type('regard_compteur'), nb=nb_rc))

        from ..gui.etiquettes import sync_labels_after_rename
        sync_labels_after_rename(noeuds, 'regard', self.reseau)
        self.iface.mapCanvas().refresh()
        QMessageBox.information(
            None, i18n.tr('ot_renumerotation'),
            "\n".join(lignes) if lignes else i18n.tr('ot_renum_aep_aucun'))

    def _nommer_regards_compteurs(self, arrivees, numeros):
        """Donne à chaque regard compteur le numéro du robinet de son
        branchement (RB05 → RC05). Extrémités libres non nommées. Rend le
        nombre de regards compteurs renommés."""
        terminaux = self.couches.get('tabouret')
        if terminaux is None or not _ok(terminaux):
            return 0
        idx_nom = terminaux.fields().indexOf('nom')
        a_type = terminaux.fields().indexOf('type') >= 0
        from .spatial_utils import nearest_point_feature
        changes = {}
        for fid_rob, fin in arrivees:
            num = numeros.get(fid_rob)
            if num is None:
                continue
            t, _ = nearest_point_feature(terminaux, fin, self._SNAP_TOL_M)
            if t is None:
                continue
            code = (t['type'] if a_type else None) or R.AEP_TERMINAL_TYPE_DEFAUT
            if code == NULL:
                code = R.AEP_TERMINAL_TYPE_DEFAUT
            if code != 'regard_compteur':
                continue
            changes[t.id()] = f"{R.AEP_PREFIXE_REGARD_COMPTEUR}{num}"
        if not changes:
            return 0
        terminaux.startEditing()
        for fid, nom in changes.items():
            terminaux.changeAttributeValue(fid, idx_nom, nom)
        terminaux.commitChanges()
        from ..gui.etiquettes import sync_labels_after_rename
        sync_labels_after_rename(terminaux, 'tabouret', self.reseau)
        return len(changes)

    def _demander_depart(self):
        dlg = QDialog(self.iface.mainWindow())
        dlg.setWindowTitle(i18n.tr('ot_renum_titre'))
        lay = QVBoxLayout(dlg)
        form = QFormLayout()
        sb = QSpinBox()
        sb.setRange(0, 9999)
        sb.setValue(1)
        form.addRow(i18n.tr('ot_lbl_depart_aep'), sb)
        lay.addLayout(form)
        prefixes = ", ".join(f"{R.aep_prefixe(c)} = {R.libelle_type(c)}"
                             for c in R.aep_numerotes())
        note = QLabel(i18n.tr('ot_renum_aep_note', prefixes=prefixes))
        note.setWordWrap(True)
        lay.addWidget(note)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            return None
        return sb.value()

    # ------------------------------------------------------------------ helpers

    def _nearest_regard(self, point):
        tol = self._SNAP_TOL_PX * self.canvas.mapUnitsPerPixel()
        layer = self.couches.get('regard')
        if not _ok(layer):
            return None
        from .spatial_utils import nearest_point_feature
        best, _ = nearest_point_feature(layer, point, tol)
        return best

    def _make_pt_band(self, color):
        rb = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PointGeometry)
        rb.setColor(color)
        rb.setIconSize(14)
        rb.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
        return rb

    def _clear_band(self, attr):
        band = getattr(self, attr, None)
        if band is not None:
            self.canvas.scene().removeItem(band)
            setattr(self, attr, None)

    def _reset(self):
        self._start = None
        self._clear_band('_start_band')
        self._clear_band('_hover_band')
