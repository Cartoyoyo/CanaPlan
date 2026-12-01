# -*- coding: utf-8 -*-
"""Fenêtre d'import DXF → couches SIG.

Deux colonnes : à gauche le fichier, les calques (pastille de couleur, nombre
d'objets, filtre), le système de coordonnées et la sortie ; à droite l'aperçu
du plan, qui suit les calques cochés. Seul le DXF est accepté (le DWG doit
être enregistré en DXF depuis le logiciel de dessin).
"""

import os, re, shutil, tempfile, traceback
from qgis.PyQt.QtWidgets import (QDialog, QFileDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QComboBox, QDoubleSpinBox, QCheckBox, QWidget, QTextBrowser, QTreeWidget, QTreeWidgetItem,
    QHeaderView, QAbstractItemView, QToolButton, QFrame, QApplication)
from qgis.PyQt.QtCore import Qt, QCoreApplication, QPointF, QRectF, QSize
from qgis.core import QgsProject
from qgis.PyQt.QtGui import (QTextCursor, QPainter, QPainterPath, QPen, QColor, QTransform, QIcon, QPixmap,
    QBrush)

from ...tools import i18n
from .. import errlog
from . import selection

# OGR fallback imports
try:
    from osgeo import ogr, gdal, osr
    try:
        ogr.UseExceptions()
    except Exception as _err:
        errlog.ignored(_err, "ui_dialog.<module>:ogr_exceptions")
    try:
        gdal.SetConfigOption("DXF_INLINE_BLOCKS", "YES")
        gdal.SetConfigOption("DXF_CLOSED_LINE_AS_POLYGON", "TRUE")
    except Exception as _err:
        errlog.ignored(_err, "ui_dialog.<module>:gdal_options")
except Exception:
    ogr = None
    gdal = None
    osr = None

# Aperçu : au-delà, le plan est jugé trop dense et le dessin s'arrête
_MAX_SEGMENTS = 600000
_COULEUR_DEFAUT = QColor(200, 200, 200)


def _cadre_utile(boites):
    """Étendue du plan sans les objets égarés très loin de lui.

    boites : liste de (xmin, xmax, ymin, ymax), une par objet dessiné.
    Un seul point resté en (0,0) dans un plan Lambert 93 suffit à réduire le
    dessin à un pixel et à fausser la détection du système : on écarte du
    cadrage (jamais du dessin) les objets situés à plus de 10 fois l'écart
    interquartile du cœur du plan, et jamais à moins de 50 km — une conduite
    qui part vers un exutoire à plusieurs kilomètres doit rester cadrée.
    Retourne ((xmin, xmax, ymin, ymax), nombre d'objets écartés).
    """
    gardes = boites
    if len(boites) >= 4:
        cx = sorted((b[0] + b[1]) / 2.0 for b in boites)
        cy = sorted((b[2] + b[3]) / 2.0 for b in boites)
        n = len(boites) - 1
        # rangs arrondis vers l'intérieur : un égaré ne définit pas un quartile
        i1, i3 = (n + 3) // 4, (3 * n) // 4
        x1, x3, y1, y3 = cx[i1], cx[i3], cy[i1], cy[i3]
        marge = max(10.0 * max(x3 - x1, y3 - y1), 50000.0)
        gardes = [b for b in boites
                  if x1 - marge <= (b[0] + b[1]) / 2.0 <= x3 + marge
                  and y1 - marge <= (b[2] + b[3]) / 2.0 <= y3 + marge] or boites
    cadre = (min(b[0] for b in gardes), max(b[1] for b in gardes),
             min(b[2] for b in gardes), max(b[3] for b in gardes))
    return cadre, len(boites) - len(gardes)


def _ogr_list_layers(dxf_path: str):
    names = []
    if ogr is None or not os.path.exists(dxf_path):
        return names
    ds = ogr.Open(dxf_path, 0)
    if ds is None:
        return names
    lyr = ds.GetLayerByName("entities") or (ds.GetLayer(0) if ds.GetLayerCount() else None)
    if lyr is None:
        ds = None; return names
    try:
        res = ds.ExecuteSQL("SELECT DISTINCT Layer FROM entities")
        if res:
            for f in res:
                v = f.GetField("Layer")
                if v:
                    names.append(str(v))
            ds.ReleaseResultSet(res)
    except Exception as _err:
        errlog.ignored(_err, "ui_dialog._ogr_list_layers:sql")
    if not names:
        seen = set()
        lyr.ResetReading()
        for f in lyr:
            try:
                v = f.GetField("Layer")
                if v and v not in seen:
                    seen.add(v); names.append(str(v))
            except Exception as _err:
                errlog.ignored(_err, "ui_dialog._ogr_list_layers:loop")
    ds = None
    return sorted(set(names))


def _layer_qcolor(layer):
    """Couleur d'affichage d'un calque DXF (vrai RVB, sinon index ACI)."""
    try:
        tc = layer.dxf.get("true_color", None)
        if tc:
            return QColor((tc >> 16) & 255, (tc >> 8) & 255, tc & 255)
    except Exception as _err:
        errlog.ignored(_err, "ui_dialog._layer_qcolor:true_color")
    try:
        from ezdxf.colors import aci2rgb
        aci = abs(int(layer.color))
        if 1 <= aci <= 255:
            r, g, b = aci2rgb(aci)
            return QColor(r, g, b)
    except Exception as _err:
        errlog.ignored(_err, "ui_dialog._layer_qcolor:aci")
    return QColor(_COULEUR_DEFAUT)


_COLONNES = ('calque', 'couleur', 'entite', 'nombre')
# ordre de tri des couleurs : arc-en-ciel, puis blanc, gris, noir
_COULEURS = ('rouge', 'orange', 'jaune', 'vert', 'cyan', 'bleu', 'violet',
             'magenta', 'blanc', 'gris', 'noir')


def _nom_couleur(couleur):
    """Nom courant d'une couleur (une des valeurs de _COULEURS)."""
    h, s, v = couleur.hsvHue(), couleur.hsvSaturation(), couleur.value()
    if v < 50:
        return 'noir'
    if h < 0 or s < 25:
        return 'blanc' if v > 200 else 'gris'
    for limite, nom in ((15, 'rouge'), (45, 'orange'), (70, 'jaune'), (165, 'vert'),
                        (200, 'cyan'), (260, 'bleu'), (290, 'violet'), (345, 'magenta')):
        if h < limite:
            return nom
    return 'rouge'


def _lib_entite(fam):
    """Libellé d'une famille d'entités ; type inconnu = nom DXF."""
    if fam is None:
        return "—"
    return i18n.tr('dx_ent_' + fam) if fam.islower() else fam


def _cle_tri(mode, entree):
    """Valeur de tri d'une ligne (calque, famille, QColor, nombre d'objets)."""
    nom, fam, couleur, n = entree
    if mode == 'couleur':
        return _COULEURS.index(_nom_couleur(couleur))
    if mode == 'entite':
        return _lib_entite(fam).lower()
    if mode == 'nombre':
        return -n
    return nom.lower()


def _swatch(color, size=12):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QBrush(color))
    p.setPen(QPen(QColor(0, 0, 0, 130)))
    p.drawRoundedRect(0, 0, size - 1, size - 1, 3, 3)
    p.end()
    return QIcon(pm)


class DxfPreview(QWidget):
    """Aperçu du plan : un chemin par ligne (calque, entité), en traits fins.

    Les coordonnées sont stockées relativement à une origine (Lambert 93
    tient mal dans des flottants de rendu), le zoom se fait à la molette, le
    déplacement en glissant, « ajuster » au double-clic.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 220)
        self.setMouseTracking(True)
        self._paths = {}      # (calque, famille) -> QPainterPath (traits)
        self._points = {}     # (calque, famille) -> [QPointF] (points, textes)
        self._colors = {}     # (calque, famille) -> QColor
        self._visible = set()
        self._origin = (0.0, 0.0)
        self._bounds = None   # QRectF relatif à l'origine
        self._scale = 1.0
        self._offset = QPointF(0, 0)   # position écran de l'origine monde
        self._drag = None
        self._message = i18n.tr('dx_apercu_vide')
        self.partial = False
        self.hors_cadre = 0   # objets écartés du cadrage

    # --- données -----------------------------------------------------------
    def clear(self, message=None):
        self._paths, self._points, self._colors = {}, {}, {}
        self._visible = set()
        self._bounds = None
        self.partial = False
        self.hors_cadre = 0
        self._message = message if message is not None else i18n.tr('dx_apercu_vide')
        self.update()

    def set_data(self, paths, points, colors, origin, bounds):
        self._paths, self._points, self._colors = paths, points, colors
        self._visible = set(colors.keys())
        self._origin = origin
        self._bounds = bounds
        self._message = ""
        self.fit()

    def set_visible_layers(self, cles):
        self._visible = set(cles)
        self.update()

    def bounds_world(self):
        """(xmin, xmax, ymin, ymax) en coordonnées du dessin, ou None."""
        if self._bounds is None:
            return None
        ox, oy = self._origin
        b = self._bounds
        return (b.left() + ox, b.right() + ox, b.top() + oy, b.bottom() + oy)

    # --- vue ---------------------------------------------------------------
    def fit(self):
        if self._bounds is None or self._bounds.isEmpty():
            self.update(); return
        m = 14
        w = max(1, self.width() - 2 * m)
        h = max(1, self.height() - 2 * m)
        b = self._bounds
        bw = max(b.width(), 1e-9); bh = max(b.height(), 1e-9)
        self._scale = min(w / bw, h / bh)
        cx = b.center().x(); cy = b.center().y()
        # l'axe Y du dessin monte, celui de l'écran descend
        self._offset = QPointF(self.width() / 2.0 - cx * self._scale,
                               self.height() / 2.0 + cy * self._scale)
        self.update()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self._bounds is not None and self._drag is None:
            self.fit()

    def _transform(self):
        t = QTransform()
        t.translate(self._offset.x(), self._offset.y())
        t.scale(self._scale, -self._scale)
        return t

    def wheelEvent(self, ev):
        if self._bounds is None:
            return
        try:
            pos = ev.position()
        except AttributeError:
            pos = QPointF(ev.pos())
        f = 1.25 if ev.angleDelta().y() > 0 else 0.8
        # le point sous le curseur reste fixe
        self._offset = QPointF(pos.x() - (pos.x() - self._offset.x()) * f,
                               pos.y() - (pos.y() - self._offset.y()) * f)
        self._scale *= f
        self.update()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.MouseButton.LeftButton:
            self._drag = (ev.pos(), QPointF(self._offset))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, ev):
        if self._drag is not None:
            d = ev.pos() - self._drag[0]
            self._offset = QPointF(self._drag[1].x() + d.x(), self._drag[1].y() + d.y())
            self.update()

    def mouseReleaseEvent(self, ev):
        self._drag = None
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, ev):
        self.fit()

    # --- dessin ------------------------------------------------------------
    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(29, 34, 41))
        if self._bounds is None:
            p.setPen(QColor(150, 160, 172))
            p.drawText(self.rect().adjusted(20, 0, -20, 0),
                       int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap),
                       self._message)
            p.end(); return
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        tr = self._transform()
        p.setTransform(tr)
        for name, path in self._paths.items():
            if name not in self._visible:
                continue
            pen = QPen(self._colors.get(name, _COULEUR_DEFAUT))
            pen.setCosmetic(True)
            pen.setWidth(1)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        p.resetTransform()
        for name, pts in self._points.items():
            if name not in self._visible:
                continue
            col = self._colors.get(name, _COULEUR_DEFAUT)
            pen = QPen(col); pen.setWidth(2)
            p.setPen(pen)
            for q in pts:
                s = tr.map(q)
                p.drawPoint(s)
        p.end()


class CadToGisDialog(QDialog):
    # EPSG presets: (display label, code passed to pyproj/geopandas)
    _EPSG_PRESETS = [
        ("RGF93 CC46  —  EPSG:3946",  "3946"),
        ("RGF93 CC45  —  EPSG:3945",  "3945"),
        ("RGF93 CC47  —  EPSG:3947",  "3947"),
        ("RGF93 CC44  —  EPSG:3944",  "3944"),
        ("RGF93 CC48  —  EPSG:3948",  "3948"),
        ("Lambert-93  —  EPSG:2154",  "2154"),
        ("WGS84       —  EPSG:4326",  "4326"),
    ]

    # code AutoCAD ($ACADVER) -> libellé lisible
    _ACAD = {
        "AC1032": "DXF 2018", "AC1027": "DXF 2013", "AC1024": "DXF 2010",
        "AC1021": "DXF 2007", "AC1018": "DXF 2004", "AC1015": "DXF 2000",
        "AC1014": "DXF R14", "AC1012": "DXF R13",
    }

    _CSS = """
    QLabel#badge { background:#e3f3ea; color:#2e8b57; border:1px solid #bfe0cd;
                   border-radius:8px; padding:1px 7px; font-size:11px; }
    QLabel#badge_w { background:#fff3dc; color:#a86800; border:1px solid #f0d9a6;
                     border-radius:8px; padding:1px 7px; font-size:11px; }
    QLabel#champ { color:#6b7684; font-size:11px; }
    QLabel#aide { color:#6b7684; font-size:11px; }
    QPushButton#importer { background:#1f6fb2; color:white; border:1px solid #175487;
                           border-radius:5px; padding:6px 18px; font-weight:bold; }
    QPushButton#importer:disabled { background:#9db8d0; border-color:#9db8d0; }
    QPushButton#pill { border:1px solid #cfd5dd; border-radius:11px; padding:2px 10px; background:white; }
    QPushButton#pill:hover { background:#eaf1f8; }
    QToolButton#avance { border:none; font-weight:bold; text-align:left; }
    """

    def _fill_epsg_combo(self, combo):
        for label, code in self._EPSG_PRESETS:
            combo.addItem(label, code)

    def _apply_epsg_to_combo(self, combo, code: str):
        """Select the matching preset if found, otherwise write the raw code."""
        for i in range(combo.count()):
            if combo.itemData(i) == code:
                combo.setCurrentIndex(i)
                return
        combo.setEditText(code)

    def _parse_epsg(self, widget, default=None):
        try:
            data = widget.currentData()
            txt = str(data).strip() if data is not None else widget.currentText().strip()
        except AttributeError:
            try:
                txt = widget.text().strip()
            except Exception:
                return default
        if not txt:
            return default
        try:
            return int(txt)
        except ValueError:
            return txt  # CRS string like "IGNF:RGF93CC46" (typed manually)

    # ------------------------------------------------------------------ UI
    def __init__(self, parent_or_iface):
        # Accept either QgisInterface or a QWidget (e.g., QMainWindow)
        try:
            from qgis.utils import iface as _global_iface
        except Exception:
            _global_iface = None
        parent = None
        self.iface = None
        if hasattr(parent_or_iface, 'mainWindow') and callable(getattr(parent_or_iface, 'mainWindow')):
            self.iface = parent_or_iface
            try:
                parent = parent_or_iface.mainWindow()
            except Exception:
                parent = None
        else:
            parent = parent_or_iface
            self.iface = _global_iface
        super().__init__(parent)

        self.setWindowTitle(i18n.tr('dx_titre'))
        self.setAcceptDrops(True)
        self.setStyleSheet(self._CSS)
        self.resize(1060, 640)
        self.setMinimumSize(900, 540)

        self._item_by_key = {}     # (calque, famille) -> ligne du tableau
        self._entrees = {}         # (calque, famille) -> (calque, famille, couleur, nb)
        self._hors_tableau = False  # espace papier ou points de cotes à écarter
        self._tri = ['couleur', 'entite']
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        cols = QHBoxLayout()
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(0)
        root.addLayout(cols, 1)

        # ---------------- colonne gauche ----------------
        left = QWidget(); left.setFixedWidth(470)
        lv = QVBoxLayout(left); lv.setContentsMargins(12, 10, 12, 8); lv.setSpacing(4)

        lv.addWidget(self._champ(i18n.tr('dx_entree')))
        row = QHBoxLayout()
        self.in_edit = QLineEdit()
        self.in_edit.setPlaceholderText(i18n.tr('dx_deposer'))
        self.in_edit.editingFinished.connect(self._on_path_edited)
        btn_in = QPushButton(i18n.tr('dx_parcourir')); btn_in.clicked.connect(self.browse_input)
        row.addWidget(self.in_edit, 1); row.addWidget(btn_in)
        lv.addLayout(row)

        self.badges = QHBoxLayout(); self.badges.setSpacing(5)
        self._badge_ver = QLabel(); self._badge_ver.setObjectName("badge"); self._badge_ver.hide()
        self._badge_crs = QLabel(); self._badge_crs.setObjectName("badge"); self._badge_crs.hide()
        self._lbl_resume = QLabel(); self._lbl_resume.setObjectName("aide")
        self.badges.addWidget(self._badge_ver); self.badges.addWidget(self._badge_crs)
        self.badges.addWidget(self._lbl_resume, 1)
        lv.addLayout(self.badges)

        hl = QHBoxLayout()
        hl.addWidget(self._champ(i18n.tr('dx_calques')))
        self._lbl_sel = QLabel(); self._lbl_sel.setObjectName("aide")
        hl.addStretch(1); hl.addWidget(self._lbl_sel)
        lv.addSpacing(4); lv.addLayout(hl)

        tools = QHBoxLayout()
        self.filter_edit = QLineEdit(); self.filter_edit.setPlaceholderText(i18n.tr('dx_filtrer'))
        self.filter_edit.textChanged.connect(self._apply_filter)
        tools.addWidget(self.filter_edit, 1)
        for key, fn in (('dx_tous', self.select_all_layers), ('dx_aucun', self.clear_layers_selection),
                        ('dx_inverser', self.invert_layers_selection)):
            b = QPushButton(i18n.tr(key)); b.setObjectName("pill"); b.clicked.connect(fn)
            tools.addWidget(b)
        lv.addLayout(tools)

        self.table = QTreeWidget()
        self.table.setColumnCount(len(_COLONNES))
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setIconSize(QSize(12, 12))
        self.table.setMinimumHeight(110)
        entete = self.table.header()
        entete.setStretchLastSection(False)
        entete.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, largeur in ((1, 95), (2, 110), (3, 55)):
            entete.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(col, largeur)
        entete.setSectionsClickable(True)
        entete.sectionClicked.connect(self._sur_entete)
        self._titrer_colonnes()
        self.table.itemChanged.connect(self._on_layer_changed)
        lv.addWidget(self.table, 1)

        lv.addSpacing(4)
        lv.addWidget(self._champ(i18n.tr('dx_systeme')))
        self.src_epsg = QComboBox(); self.src_epsg.setEditable(True)
        self._fill_epsg_combo(self.src_epsg)
        self.src_epsg.setCurrentIndex(-1); self.src_epsg.setEditText("")
        lv.addWidget(self.src_epsg)

        lv.addSpacing(4)
        lv.addWidget(self._champ(i18n.tr('dx_sortie')))
        row2 = QHBoxLayout()
        self.driver = QComboBox(); self.driver.addItems(["GPKG", "ESRI Shapefile"])
        self.driver.setFixedWidth(120)
        self.out_edit = QLineEdit()
        self.out_edit.textChanged.connect(self._update_output_hint)
        self.btn_out = QPushButton("…"); self.btn_out.setFixedWidth(34); self.btn_out.clicked.connect(self.browse_output)
        row2.addWidget(self.driver); row2.addWidget(self.out_edit, 1); row2.addWidget(self.btn_out)
        lv.addLayout(row2)
        self._lbl_cree = QLabel(""); self._lbl_cree.setObjectName("aide")
        self._lbl_cree.setWordWrap(True)
        lv.addWidget(self._lbl_cree)

        self.btn_avance = QToolButton(); self.btn_avance.setObjectName("avance")
        self.btn_avance.setText(i18n.tr('dx_avancees'))
        self.btn_avance.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_avance.setArrowType(Qt.ArrowType.RightArrow)
        self.btn_avance.setCheckable(True)
        self.btn_avance.toggled.connect(self._toggle_avance)
        lv.addSpacing(4); lv.addWidget(self.btn_avance)

        self.adv = QWidget(); av = QVBoxLayout(self.adv); av.setContentsMargins(4, 0, 0, 0); av.setSpacing(2)
        self.chk_colors = QCheckBox(i18n.tr('dx_couleurs')); self.chk_colors.setChecked(True)
        self.chk_text_attrs = QCheckBox(i18n.tr('dx_format_texte')); self.chk_text_attrs.setChecked(True)
        self.chk_3d = QCheckBox(i18n.tr('dx_3d')); self.chk_3d.setChecked(False)
        self.chk_overwrite = QCheckBox(i18n.tr('dx_ecraser')); self.chk_overwrite.setChecked(False)
        self.chk_overwrite.toggled.connect(self._update_output_hint)
        for c in (self.chk_colors, self.chk_text_attrs, self.chk_3d, self.chk_overwrite):
            av.addWidget(c)
        r3 = QHBoxLayout()
        r3.addWidget(QLabel(i18n.tr('dx_echelle_texte')))
        self.txt_scale = QDoubleSpinBox(); self.txt_scale.setDecimals(2)
        self.txt_scale.setRange(0.01, 100.0); self.txt_scale.setValue(1.0); self.txt_scale.setFixedWidth(70)
        r3.addWidget(self.txt_scale); r3.addSpacing(12)
        r3.addWidget(QLabel(i18n.tr('dx_jeu_caracteres')))
        self.charset = QComboBox(); self.charset.addItems(["utf-8", "cp1252", "latin-1", "cp850", "ascii", "System"])
        r3.addWidget(self.charset); r3.addStretch(1)
        av.addLayout(r3)
        self.adv.hide()
        lv.addWidget(self.adv)

        cols.addWidget(left)
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.VLine); sep.setStyleSheet("color:#cfd5dd;")
        cols.addWidget(sep)

        # ---------------- colonne droite ----------------
        right = QWidget()
        rv = QVBoxLayout(right); rv.setContentsMargins(12, 10, 12, 8); rv.setSpacing(4)
        top = QHBoxLayout()
        t = QLabel("<b>%s</b>" % i18n.tr('dx_apercu')); top.addWidget(t)
        a = QLabel(i18n.tr('dx_apercu_aide')); a.setObjectName("aide"); top.addWidget(a)
        top.addStretch(1)
        rv.addLayout(top)
        self.preview = DxfPreview()
        rv.addWidget(self.preview, 1)
        self._lbl_extent = QLabel(""); self._lbl_extent.setObjectName("aide")
        rv.addWidget(self._lbl_extent)
        self.out_html = QTextBrowser(); self.out_html.setOpenExternalLinks(True)
        self.out_html.setFixedHeight(120); self.out_html.hide()
        rv.addWidget(self.out_html)
        cols.addWidget(right, 1)

        # ---------------- pied ----------------
        line = QFrame(); line.setFrameShape(QFrame.Shape.HLine); line.setStyleSheet("color:#cfd5dd;")
        root.addWidget(line)
        foot = QHBoxLayout(); foot.setContentsMargins(12, 8, 12, 8)
        self.btn_log = QToolButton(); self.btn_log.setText(i18n.tr('dx_journal'))
        self.btn_log.setCheckable(True); self.btn_log.setAutoRaise(True)
        self.btn_log.toggled.connect(self.out_html.setVisible)
        self._lbl_status = QLabel(i18n.tr('dx_pret')); self._lbl_status.setObjectName("aide")
        foot.addWidget(self.btn_log); foot.addWidget(self._lbl_status, 1)
        self.btn_close = QPushButton(i18n.tr('dx_fermer')); self.btn_close.clicked.connect(self.reject)
        self.btn_run = QPushButton(i18n.tr('dx_importer')); self.btn_run.setObjectName("importer")
        self.btn_run.setDefault(True); self.btn_run.clicked.connect(self.run_convert)
        foot.addWidget(self.btn_close); foot.addWidget(self.btn_run)
        root.addLayout(foot)

        self.driver.currentIndexChanged.connect(self.on_driver_changed)
        self.on_driver_changed()
        self._refresh_selection_ui()

    def _champ(self, text):
        l = QLabel(text.upper()); l.setObjectName("champ")
        return l

    def _toggle_avance(self, on):
        self.adv.setVisible(on)
        self.btn_avance.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)

    # ------------------------------------------------------------- dépôt
    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        for u in ev.mimeData().urls():
            p = u.toLocalFile()
            if p:
                self._set_input(p)
                break

    # -------------------------------------------------------- entrée fichier
    def browse_input(self):
        p, _ = QFileDialog.getOpenFileName(self, i18n.tr('dx_choisir_fichier'), "", "DXF (*.dxf)")
        if p:
            self._set_input(p)

    def _on_path_edited(self):
        p = self.in_edit.text().strip()
        if p and p != getattr(self, "_loaded_path", None):
            self._set_input(p)

    def _set_input(self, path):
        self.in_edit.setText(path)
        self._auto_suggest_output(path, force=True)
        self.scan_layers()
        # même dossier que le précédent : le champ ne signale aucun changement
        self._update_output_hint()

    def _auto_suggest_output(self, cad_path: str, force=False):
        """Propose le dossier du DXF comme sortie (champ vide, ou nouveau fichier choisi)."""
        if self.out_edit.text().strip() and not force:
            return
        self.out_edit.setText(os.path.dirname(os.path.abspath(cad_path)))

    def _update_output_hint(self, *_):
        """Le moteur impose le nom du GPKG : on l'affiche au lieu de le laisser deviner."""
        src = self.in_edit.text().strip()
        if self.driver.currentText() == "GPKG" and src:
            from .services.adxf.wrapper import suffixe_libre
            kern = os.path.basename(src) + "_GPKG(byLay)"
            ecraser = hasattr(self, "chk_overwrite") and self.chk_overwrite.isChecked()
            nom = kern + suffixe_libre(self.out_edit.text().strip(), kern, ecraser) + ".gpkg"
            self._lbl_cree.setText(i18n.tr('dx_fichier_cree', f=nom))
        else:
            self._lbl_cree.setText("")

    # ------------------------------------------------------------ détection
    def _detect_acadver(self, cad_path: str):
        try:
            with open(cad_path, "rb") as f:
                chunk = f.read(16384)
            idx = chunk.find(b"$ACADVER")
            if idx >= 0:
                m = re.search(rb"AC10\d{2}", chunk[idx:idx + 200])
                if m:
                    return m.group(0).decode("ascii")
        except Exception as _err:
            errlog.ignored(_err, "ui_dialog._detect_acadver")
        return None

    def _detect_source_crs(self, dxf_path: str, bounds=None):
        """
        Detect source CRS from the DXF.
        1. Try OGR embedded SRS metadata.
        2. Heuristic from coordinate extent (French projections + WGS84).
        Returns a CRS string (e.g. "2154", "IGNF:RGF93CC46", "4326") or None.
        `bounds` (xmin, xmax, ymin, ymax) évite de relire le fichier avec OGR.
        """
        if ogr is not None:
            ds = None
            try:
                ds = ogr.Open(dxf_path, 0)
                lyr = None
                if ds is not None:
                    lyr = ds.GetLayerByName("entities") or (ds.GetLayer(0) if ds.GetLayerCount() else None)
                if lyr is not None:
                    srs = lyr.GetSpatialRef()
                    if srs and not srs.IsEmpty():
                        code = srs.GetAuthorityCode(None)
                        auth = srs.GetAuthorityName(None)
                        if code and auth:
                            return f"{auth}:{code}"
                    if bounds is None:
                        ext = lyr.GetExtent()  # (minX, maxX, minY, maxY)
                        if ext:
                            bounds = ext
            except Exception as _err:
                errlog.ignored(_err, "ui_dialog._detect_source_crs:ogr")
            finally:
                ds = None
        if not bounds:
            return None
        minX, maxX, minY, maxY = bounds
        cx = (minX + maxX) / 2
        cy = (minY + maxY) / 2
        # WGS84 geographic
        if -180 <= cx <= 180 and -90 <= cy <= 90 and (maxX - minX) < 20:
            return "4326"
        # Lambert-93 EPSG:2154 — false_easting=700000 false_northing=6600000
        if 90_000 <= cx <= 1_300_000 and 5_800_000 <= cy <= 7_300_000:
            return "2154"
        # RGF93 CC zones EPSG:3942-3950 — false_easting=1700000
        if 1_300_000 <= cx <= 2_100_000:
            for zone in range(42, 51):
                y0 = (zone - 40) * 1_000_000 + 200_000
                if y0 - 700_000 <= cy <= y0 + 700_000:
                    return str(3900 + zone)  # EPSG:3942-3950
        return None

    # ------------------------------------------------------- sortie / pilote
    def browse_output(self):
        p = QFileDialog.getExistingDirectory(self, i18n.tr('dx_dossier_sortie'), self.out_edit.text())
        if p:
            self.out_edit.setText(p)

    def on_driver_changed(self):
        self.out_edit.setToolTip(i18n.tr('dx_dossier_sortie'))
        self._update_output_hint()

    # --------------------------------------------------------------- journal
    def log(self, msg):
        if msg:
            self.out_html.append(msg.replace("\n", "<br>"))
            try:
                self.out_html.moveCursor(QTextCursor.MoveOperation.End)
            except Exception as _err:
                errlog.ignored(_err, "ui_dialog.log:cursor")
            txt = re.sub(r"<[^>]+>", "", msg).strip().split("\n")[0]
            if txt:
                self._lbl_status.setText(txt[:140])
            # laisse l'interface se redessiner pendant le traitement
            QCoreApplication.processEvents()

    # ------------------------------------------------------- tableau des calques
    def _checked_keys(self):
        return [k for k, it in self._item_by_key.items()
                if it.checkState(0) == Qt.CheckState.Checked]

    def _on_layer_changed(self, _item=None, _col=0):
        self._refresh_selection_ui()

    def _refresh_selection_ui(self):
        cles = self._checked_keys()
        total = len(self._item_by_key)
        self.preview.set_visible_layers(cles)
        self._lbl_sel.setText(i18n.tr('dx_selection', n=len(cles), total=total) if total else "")
        n = sum(self._entrees[k][3] for k in cles)
        if n:
            self.btn_run.setText(i18n.tr('dx_importer_objets', n=f"{n:,}".replace(",", " ")))
        elif cles:     # sans ezdxf : les objets ne sont pas comptés
            self.btn_run.setText(i18n.tr('dx_importer_n', n=len(cles)))
        else:
            self.btn_run.setText(i18n.tr('dx_importer'))
        self.btn_run.setEnabled(bool(cles) and not self._busy)

    def _set_all(self, state_fn):
        self.table.blockSignals(True)
        for it in self._item_by_key.values():
            if it.isHidden():
                continue
            it.setCheckState(0, state_fn(it))
        self.table.blockSignals(False)
        self._refresh_selection_ui()

    def select_all_layers(self):
        self._set_all(lambda it: Qt.CheckState.Checked)

    def clear_layers_selection(self):
        self._set_all(lambda it: Qt.CheckState.Unchecked)

    def invert_layers_selection(self):
        self._set_all(lambda it: Qt.CheckState.Unchecked
                      if it.checkState(0) == Qt.CheckState.Checked else Qt.CheckState.Checked)

    def _apply_filter(self, text):
        """Filtre sur le calque, la couleur ou l'entité."""
        q = text.strip().lower()
        for it in self._item_by_key.values():
            it.setHidden(bool(q) and not any(q in it.text(c).lower() for c in (0, 1, 2)))

    def _fill_layers(self, entries):
        """entries : liste de (calque, famille, QColor, nombre d'objets)."""
        self.table.blockSignals(True)
        self.table.clear()
        self._item_by_key = {}
        self._entrees = {}
        for entree in entries:
            name, fam, color, n = entree
            it = QTreeWidgetItem([name, i18n.tr('dx_coul_' + _nom_couleur(color)),
                                  _lib_entite(fam),
                                  f"{n:,}".replace(",", " ") if n else ""])
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(0, Qt.CheckState.Checked)
            it.setIcon(1, _swatch(color))
            it.setToolTip(0, name)
            it.setTextAlignment(3, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._item_by_key[(name, fam)] = it
            self._entrees[(name, fam)] = entree
        self.table.addTopLevelItems(list(self._item_by_key.values()))
        self.table.blockSignals(False)
        self._trier_calques()
        self._refresh_selection_ui()

    def _titrer_colonnes(self):
        titres = []
        for mode in _COLONNES:
            rang = self._tri.index(mode) if mode in self._tri else None
            marque = "" if rang is None else " ▲" + "¹²"[rang]
            titres.append(i18n.tr('dx_col_' + mode) + marque)
        self.table.setHeaderLabels(titres)

    def _sur_entete(self, colonne):
        """La colonne cliquée trie d'abord, l'ancien premier critère ensuite."""
        mode = _COLONNES[colonne]
        if self._tri[0] != mode:
            self._tri = [mode, self._tri[0]]
        self._titrer_colonnes()
        self._trier_calques()

    def _trier_calques(self):
        """Réordonne le tableau sans toucher aux cases cochées ni au filtre."""
        def valeur(k):
            e = self._entrees[k]
            return (_cle_tri(self._tri[0], e), _cle_tri(self._tri[1], e),
                    e[0].lower(), _lib_entite(e[1]))
        ordre = sorted(self._item_by_key, key=valeur)
        self.table.blockSignals(True)
        self.table.invisibleRootItem().takeChildren()
        self.table.addTopLevelItems([self._item_by_key[k] for k in ordre])
        self.table.blockSignals(False)
        # le masquage dû au filtre est perdu au déplacement : on le réapplique
        self._apply_filter(self.filter_edit.text())
        self.table.scrollToTop()

    # ------------------------------------------------------------- lecture DXF
    def scan_layers(self):
        cad_path = self.in_edit.text().strip()
        self._loaded_path = cad_path
        self._hors_tableau = False
        self._fill_layers([])
        self._badge_ver.hide(); self._badge_crs.hide()
        self._lbl_resume.setText(""); self._lbl_extent.setText("")
        self.preview.clear()

        if not cad_path or not os.path.isfile(cad_path):
            if cad_path:
                self.log("<span style='color:#b00'>%s</span>" % i18n.tr('dx_fichier_introuvable', p=cad_path))
            return
        if not cad_path.lower().endswith(".dxf"):
            self.log("<span style='color:#b00'>%s</span>" % i18n.tr('dx_pas_dxf'))
            return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self.preview.clear(i18n.tr('dx_lecture'))
        self._lbl_status.setText(i18n.tr('dx_lecture'))
        QCoreApplication.processEvents()
        bounds = None
        try:
            ver = self._detect_acadver(cad_path)
            if ver:
                self._badge_ver.setText(self._ACAD.get(ver, ver)); self._badge_ver.show()

            entries, bounds = self._read_with_ezdxf(cad_path)
            if entries is None:
                # sans ezdxf : liste des calques par GDAL, sans aperçu
                self.log("<i>%s</i>" % i18n.tr('dx_sans_ezdxf'))
                names = _ogr_list_layers(cad_path)
                entries = [(n, None, QColor(_COULEUR_DEFAUT), 0) for n in names]
                self.preview.clear(i18n.tr('dx_sans_ezdxf'))
            self._fill_layers(entries)
            total = sum(e[3] for e in entries)
            self._lbl_resume.setText(i18n.tr('dx_resume', nc=len({e[0] for e in entries}),
                                             no=f"{total:,}".replace(",", " ")))

            wb = self.preview.bounds_world()
            if wb:
                f = lambda v: f"{v:,.0f}".replace(",", " ")
                self._lbl_extent.setText(i18n.tr('dx_etendue', x0=f(wb[0]), x1=f(wb[1]), y0=f(wb[2]), y1=f(wb[3])))
                bounds = wb
            if self.preview.partial:
                self.log("<i>%s</i>" % i18n.tr('dx_apercu_partiel'))
            if self.preview.hors_cadre:
                self.log("<i>%s</i>" % i18n.tr('dx_hors_cadre', n=self.preview.hors_cadre))

            detected = self._detect_source_crs(cad_path, bounds)
            if detected:
                self._apply_epsg_to_combo(self.src_epsg, detected)
                label = next((lbl for lbl, code in self._EPSG_PRESETS if code == detected), detected)
                self._badge_crs.setObjectName("badge")
                self._badge_crs.setText("%s · %s" % (label.split("—")[-1].strip(), i18n.tr('dx_detecte')))
                self._badge_crs.show()
            else:
                self._badge_crs.setObjectName("badge_w")
                self._badge_crs.setText(i18n.tr('dx_non_detecte'))
                self._badge_crs.show()
            self._badge_crs.style().unpolish(self._badge_crs); self._badge_crs.style().polish(self._badge_crs)
            self._lbl_status.setText(i18n.tr('dx_pret'))
        except Exception as e:
            self.preview.clear()
            self.log("<div style='color:#b00'><b>%s</b></div>" % i18n.tr('dx_lecture_echec', e=e))
            self.log("<pre>%s</pre>" % traceback.format_exc())
            self.btn_log.setChecked(True)
        finally:
            QApplication.restoreOverrideCursor()

    def _read_with_ezdxf(self, path):
        """Lit le DXF avec ezdxf : (lignes du tableau, étendue), alimente l'aperçu.

        Retourne (None, None) si ezdxf est absent.
        """
        try:
            import ezdxf
            from ezdxf import path as ezpath
        except ImportError as _err:
            errlog.ignored(_err, "ui_dialog._read_with_ezdxf:import")
            return None, None

        doc = ezdxf.readfile(path)
        colors = {}
        for lay in doc.layers:
            colors[str(lay.dxf.name)] = _layer_qcolor(lay)

        # contenu absent du tableau : même « tout coché » passe par la copie
        self._hors_tableau = len(doc.paperspace()) > 0 or any(
            str(sous.dxf.get("layer", "0")).lower() == "defpoints"
            for blk in doc.blocks for sous in blk if sous.is_alive)

        counts = {}       # (calque, famille) -> nombre d'objets
        raw_paths = {}    # (calque, famille) -> liste de listes de (x, y)
        raw_points = {}
        boites = []       # (xmin, xmax, ymin, ymax) de chaque tracé ou point
        n_seg = 0
        partial = False

        def add_line(layer, pts):
            nonlocal n_seg
            if len(pts) < 2:
                return
            raw_paths.setdefault(layer, []).append(pts)
            n_seg += len(pts) - 1
            xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
            boites.append((min(xs), max(xs), min(ys), max(ys)))

        def add_point(layer, x, y):
            raw_points.setdefault(layer, []).append((x, y))
            boites.append((x, x, y, y))

        def add_path(layer, pth):
            # finesse proportionnelle à la taille de l'objet : celle tirée de
            # l'étendue totale déformait les cercles dès qu'un objet s'égarait
            ctrl = list(pth.control_vertices())
            if not ctrl:
                return
            taille = max(max(v.x for v in ctrl) - min(v.x for v in ctrl),
                         max(v.y for v in ctrl) - min(v.y for v in ctrl))
            flat = max(taille / 100.0, 1e-6)
            add_line(layer, [(v.x, v.y) for v in pth.flattening(flat)])

        def draw(e, layer, depth=0):
            t = e.dxftype()
            if t == "LINE":
                s, en = e.dxf.start, e.dxf.end
                add_line(layer, [(s.x, s.y), (en.x, en.y)])
            elif t in ("LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE",
                       "SOLID", "TRACE", "3DFACE"):
                # raccourci réservé au repère général : en « miroir »
                # (extrusion 0,0,-1) les sommets bruts ont X inversé
                if t == "LWPOLYLINE" and e.dxf.extrusion.isclose((0, 0, 1)):
                    sommets = e.get_points("xyb")
                    if not any(abs(p[2]) > 1e-12 for p in sommets):
                        pts = [(p[0], p[1]) for p in sommets]
                        if e.closed and pts:
                            pts.append(pts[0])
                        add_line(layer, pts); return
                add_path(layer, ezpath.make_path(e))
            elif t == "HATCH":
                for pth in ezpath.from_hatch(e):
                    add_path(layer, pth)
            elif t in ("POINT", "TEXT", "MTEXT", "ATTRIB", "ATTDEF"):
                try:
                    loc = e.dxf.location if t == "POINT" else e.dxf.insert
                    if t in ("TEXT", "ATTRIB", "ATTDEF"):
                        loc = e.ocs().to_wcs(loc)
                    add_point(layer, loc.x, loc.y)
                except Exception as _err:
                    errlog.ignored(_err, "ui_dialog._read_with_ezdxf:point")
            elif t in ("INSERT", "DIMENSION", "LEADER", "MULTILEADER", "MLEADER",
                       "MLINE") and depth < 3:
                try:
                    for sub in e.virtual_entities():
                        draw(sub, layer, depth + 1)
                except Exception as _err:
                    errlog.ignored(_err, "ui_dialog._read_with_ezdxf:insert")

        for e in doc.modelspace():
            try:
                ligne = selection.cle(e)
            except Exception as _err:
                errlog.ignored(_err, "ui_dialog._read_with_ezdxf:cle")
                continue
            counts[ligne] = counts.get(ligne, 0) + 1
            if n_seg > _MAX_SEGMENTS:
                partial = True
                continue
            try:
                draw(e, ligne)
            except Exception as _err:
                errlog.ignored(_err, "ui_dialog._read_with_ezdxf:draw")

        teintes = {k: colors.get(k[0], QColor(_COULEUR_DEFAUT)) for k in counts}
        entries = [(k[0], k[1], teintes[k], n) for k, n in counts.items()]

        if not boites:     # rien de dessinable
            self.preview.clear()
            return entries, None

        (xs0, xs1, ys0, ys1), hors_cadre = _cadre_utile(boites)
        ox, oy = (xs0 + xs1) / 2.0, (ys0 + ys1) / 2.0
        paths, points = {}, {}
        for layer, lines in raw_paths.items():
            pp = QPainterPath()
            for pts in lines:
                pp.moveTo(pts[0][0] - ox, pts[0][1] - oy)
                for x, y in pts[1:]:
                    pp.lineTo(x - ox, y - oy)
            paths[layer] = pp
        for layer, pts in raw_points.items():
            points[layer] = [QPointF(x - ox, y - oy) for x, y in pts]
        rect = QRectF(xs0 - ox, ys0 - oy, xs1 - xs0, ys1 - ys0)
        self.preview.set_data(paths, points, teintes, (ox, oy), rect)
        self.preview.partial = partial
        self.preview.hors_cadre = hors_cadre
        return entries, (xs0, xs1, ys0, ys1)

    # ------------------------------------------------------------------- import
    def _setup_qgis_labels(self, layer, text_color=None):
        """
        Enable QGIS labeling on a layer that has a 'text' field (TEXT/MTEXT from DXF).
        Uses the 'rotation' field if present. text_color is a QColor or None.
        """
        try:
            from qgis.core import (Qgis, QgsPalLayerSettings, QgsVectorLayerSimpleLabeling,
                                   QgsTextFormat, QgsProperty)
            from qgis.PyQt.QtGui import QFont

            field_names = [f.name() for f in layer.fields()]
            field_lower = {f.lower(): f for f in field_names}

            if "text" not in field_lower:
                return

            settings = QgsPalLayerSettings()
            settings.fieldName = field_lower["text"]
            settings.enabled = True
            settings.placement = Qgis.LabelPlacement.OverPoint

            fmt = QgsTextFormat()
            fmt.setFont(QFont("Arial", 7))
            fmt.setSize(7)
            fmt.setColor(text_color if text_color else QColor(30, 30, 30))
            settings.setFormat(fmt)

            if "rotation" in field_lower:
                dp = settings.dataDefinedProperties()
                dp.setProperty(QgsPalLayerSettings.Property.LabelRotation,
                               QgsProperty.fromField(field_lower["rotation"]))
                settings.setDataDefinedProperties(dp)

            settings.displayAll = True
            layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
            layer.setLabelsEnabled(True)
        except Exception as _err:
            errlog.ignored(_err, "ui_dialog._setup_qgis_labels")

    def _preparer_selection(self, cad_path):
        """(DXF à lire, calques pour le moteur, dossier temporaire à effacer).

        Tout coché et rien hors tableau : le fichier d'origine. Sinon une copie
        réduite aux lignes cochées. La liste de calques ne sert au moteur que
        sans ezdxf.
        """
        coches = set(self._checked_keys())
        if not coches:
            raise RuntimeError(i18n.tr('dx_importer'))
        tout = len(coches) == len(self._item_by_key)
        if any(fam is None for _c, fam in coches):     # sans ezdxf : par calque
            return cad_path, None if tout else sorted(c for c, _f in coches), None
        if tout and not self._hors_tableau:
            return cad_path, None, None
        self.log(i18n.tr('dx_filtrage'))
        decoches = {c for c, _f in self._item_by_key} - {c for c, _f in coches}
        if decoches and any(fam == 'bloc' for _c, fam in coches):
            self.log("<i>%s</i>" % i18n.tr('dx_blocs_calques'))
        dossier = tempfile.mkdtemp(prefix="canaplan_dxf_")
        try:
            source = selection.ecrire_filtre(cad_path, coches, self._item_by_key, dossier)
        except Exception:
            shutil.rmtree(dossier, ignore_errors=True)
            raise
        return source, None, dossier

    def run_convert(self):
        self._busy = True
        self.btn_run.setEnabled(False)
        self.btn_close.setEnabled(False)
        ok = False
        dossier_tmp = None
        try:
            from .services.adxf.wrapper import run_adxf_import

            cad_path = self.in_edit.text().strip()
            if not cad_path or not os.path.isfile(cad_path):
                raise RuntimeError(i18n.tr('dx_fichier_introuvable', p=cad_path))
            if not cad_path.lower().endswith(".dxf"):
                raise RuntimeError(i18n.tr('dx_pas_dxf'))

            src_epsg = self._parse_epsg(self.src_epsg) or 4326
            out_form = "GPKG" if self.driver.currentText() == "GPKG" else "SHP"
            out_path = self.out_edit.text().strip()
            if not out_path:
                raise RuntimeError(i18n.tr('dx_sortie_manquante'))
            if out_form == "GPKG":
                # le moteur ne retient que le dossier et nomme lui-même le GPKG
                out_path = os.path.join(out_path, "sortie.gpkg")
            use_colors = self.chk_colors.isChecked()

            self.btn_log.setChecked(True)
            self.out_html.clear()
            self.log("<b>%s</b>" % i18n.tr('dx_lecture'))
            source, target_layers, dossier_tmp = self._preparer_selection(cad_path)
            avant = set(QgsProject.instance().mapLayers().keys())
            run_adxf_import(
                dxf_path        = source,
                out_path        = out_path,
                src_epsg        = src_epsg,
                out_form        = out_form,
                log_fn          = lambda s: self.log(s or ""),
                target_layers   = target_layers,
                overwrite       = self.chk_overwrite.isChecked(),
                by_layer        = True,
                format_text     = self.chk_text_attrs.isChecked(),
                use_color_line  = use_colors,
                use_color_poly  = use_colors,
                use_color_point = use_colors,
                txt_factor      = float(self.txt_scale.value()),
                charset         = self.charset.currentText(),
                gen_3d          = self.chk_3d.isChecked(),
                raw_code        = False,
            )
            ok = True
        except Exception as e:
            tb = traceback.format_exc()
            self.btn_log.setChecked(True)
            self.out_html.append(f"<div style='color:#b00'><b>ERROR:</b> {e}</div><pre>{tb}</pre>")
            self._lbl_status.setText(str(e)[:140])
        finally:
            if dossier_tmp:
                shutil.rmtree(dossier_tmp, ignore_errors=True)
            self._busy = False
            self._update_output_hint()
            self.btn_close.setEnabled(True)
            self._refresh_selection_ui()
        if ok:
            self._lbl_status.setText(i18n.tr('dx_termine'))
            nouvelles = [l for i, l in QgsProject.instance().mapLayers().items() if i not in avant]
            self._fin_import(nouvelles)

    def _emprise_couches(self, couches):
        """Emprise cumulée des couches, exprimée dans le SCR du canevas (ou None)."""
        from qgis.core import QgsRectangle, QgsCoordinateTransform
        canvas = self.iface.mapCanvas() if self.iface else None
        if canvas is None:
            return None
        dest = canvas.mapSettings().destinationCrs()
        total = None
        for lay in couches:
            try:
                if lay.featureCount() == 0:
                    continue
                ext = lay.extent()
                if ext.isNull():
                    continue
                if lay.crs().isValid() and dest.isValid() and lay.crs() != dest:
                    ext = QgsCoordinateTransform(lay.crs(), dest, QgsProject.instance()).transformBoundingBox(ext)
                if total is None:
                    total = QgsRectangle(ext)
                else:
                    total.combineExtentWith(ext)
            except Exception as _err:
                errlog.ignored(_err, "ui_dialog._emprise_couches")
        return total

    def _fin_import(self, couches):
        """Fenêtre « Import terminé » avec un bouton pour zoomer sur l'emprise importée."""
        from qgis.PyQt.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(i18n.tr('dx_fin_titre'))
        if not couches:
            box.setText(i18n.tr('dx_fin_vide'))
            box.addButton(i18n.tr('dx_fermer'), QMessageBox.ButtonRole.AcceptRole)
            box.exec() if hasattr(box, 'exec') else box.exec_()
            return
        box.setText(i18n.tr('dx_fin_texte', n=len(couches)))
        b_zoom = box.addButton(i18n.tr('dx_zoomer'), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(i18n.tr('dx_fermer'), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_zoom)
        box.exec() if hasattr(box, 'exec') else box.exec_()
        if box.clickedButton() is b_zoom:
            emprise = self._emprise_couches(couches)
            if emprise is not None and not emprise.isNull():
                emprise.scale(1.1)          # petite marge autour des objets
                canvas = self.iface.mapCanvas()
                canvas.setExtent(emprise)
                canvas.refresh()
                self.accept()               # rend la main à la carte
