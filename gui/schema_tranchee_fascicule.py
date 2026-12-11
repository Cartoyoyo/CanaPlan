# -*- coding: utf-8 -*-
"""Coupe type de tranchée des fascicules 70-I (EU/EP) et 71 (AEP).

Dessin de la fenêtre ⓘ de l'onglet Cubature : tranchée à parois verticales,
panneaux de blindage hachurés, lit de pose, tuyau, enrobage, remblai et cotes.
Aucune règle n'est recopiée ici : la largeur vient de
tools/calc_cubature.largeur_f71 (une seule source de vérité).
"""
from qgis.PyQt.QtCore import Qt, QRectF, QPointF
from qgis.PyQt.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QSpinBox, QDoubleSpinBox,
)
from qgis.PyQt.QtGui import QFont, QPainter, QColor, QPen, QBrush, QPolygonF

from ..tools import i18n
from ..tools import calc_cubature as cc

# Couleurs reprises de CubatureSchemaWidget / TrenchSchemaWidget
_TERRE = QColor(185, 155, 115)
_TRAIT_TERRE = QColor(110, 80, 50)
_SABLE = QColor(245, 235, 175)
_REMBLAI = QColor(175, 175, 175)
_BLINDAGE = QColor(120, 140, 165)


def _calcul(dext_mm, h, ep_blindage):
    """Retourne (blinde, entre_blindages_m, l_m, total_m) via le calcul du plugin.

    entre_blindages = Dext + L (ou Dext + L' sans blindage) ; total = largeur
    d'excavation (ajoute 2 x ep seulement quand la tranchée est blindée).
    """
    blinde = round(h, 6) >= cc.F71_PROF_BORNES[0]
    entre = cc.largeur_f71(dext_mm, h, None, 0.0)
    total = cc.largeur_f71(dext_mm, h, None, ep_blindage)
    l = round(entre - dext_mm / 1000.0, 3)
    return blinde, entre, l, total


class SchemaTrancheeFascicule(QWidget):
    """Dessin de la coupe : se redessine à chaque set_params()."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 330)
        self._dext = 0.20      # m
        self._h = 1.60         # m
        self._ep = 0.10        # m
        self._l = 0.70         # m (L ou L')
        self._entre = 0.90     # m
        self._blinde = True

    def set_params(self, dext_m, h, ep, l, entre, blinde):
        self._dext, self._h, self._ep = dext_m, h, ep
        self._l, self._entre, self._blinde = l, entre, blinde
        self.update()

    # -- petits outils de tracé -------------------------------------------
    @staticmethod
    def _fleche(p, a, b):
        """Cote : trait avec une flèche à chaque bout (a, b : QPointF)."""
        p.drawLine(a, b)
        dx, dy = b.x() - a.x(), b.y() - a.y()
        n = (dx * dx + dy * dy) ** 0.5 or 1.0
        ux, uy = dx / n, dy / n
        for pt, sg in ((a, 1), (b, -1)):
            bx, by = pt.x() + sg * ux * 7, pt.y() + sg * uy * 7
            poly = QPolygonF([pt, QPointF(bx - sg * uy * 2.5, by + sg * ux * 2.5),
                              QPointF(bx + sg * uy * 2.5, by - sg * ux * 2.5)])
            p.save()
            p.setBrush(QBrush(Qt.GlobalColor.black))
            p.drawPolygon(poly)
            p.restore()

    @staticmethod
    def _texte(p, x, y, w, texte, align=Qt.AlignmentFlag.AlignHCenter, h=16):
        """Texte posé sur la ligne y (bas du texte), centré sur x par défaut."""
        r = QRectF(x - w / 2.0, y - h, w, h)
        p.drawText(r, int(align | Qt.AlignmentFlag.AlignBottom), texte)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        nb = lambda v: i18n.nombre(v, 2)

        font = QFont(p.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1))
        p.setFont(font)

        # Zones : haut = TN, bas = trois lignes de cotes horizontales
        haut = 30
        bas_cotes = 62 if self._blinde else 46
        marge_g = 60                      # cote de profondeur à gauche
        marge_d = 20
        y_tn = haut
        y_fond = H - bas_cotes
        hauteur = y_fond - y_tn
        if hauteur < 60:
            return

        ep = self._ep if self._blinde else 0.0
        larg_exc = self._entre + 2 * ep
        # Échelle horizontale (px/m), limitée pour que le tuyau tienne en hauteur
        # (lit 0,10 + tuyau + 0,15 d'enrobage sous 30 % de remblai minimum)
        s = (W - marge_g - marge_d - 40) / larg_exc
        s = min(s, hauteur * 0.7 / (self._dext + 0.10 + 0.15))
        s = max(s, 20.0)
        cx = marge_g + (W - marge_g - marge_d) / 2.0
        x_g = cx - self._entre * s / 2.0       # paroi intérieure gauche
        x_d = cx + self._entre * s / 2.0
        x_g_ext = x_g - ep * s                 # bord de fouille gauche
        x_d_ext = x_d + ep * s
        x_min, x_max = marge_g - 10, W - marge_d

        # Terrain de part et d'autre de la fouille
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(_TERRE))
        p.drawRect(QRectF(x_min, y_tn, x_g_ext - x_min, hauteur))
        p.drawRect(QRectF(x_d_ext, y_tn, x_max - x_d_ext, hauteur))
        p.setPen(QPen(_TRAIT_TERRE, 2))
        p.drawLine(QPointF(x_min, y_tn), QPointF(x_g_ext, y_tn))
        p.drawLine(QPointF(x_d_ext, y_tn), QPointF(x_max, y_tn))

        # Remplissage de la fouille (de bas en haut) : lit, enrobage, remblai
        r = self._dext * s / 2.0
        lit = max(0.10 * s, 6.0)
        enr_haut = y_fond - lit - 2 * r - max(0.15 * s, 8.0)
        enr_haut = max(enr_haut, y_tn + 12)
        p.setPen(QPen(Qt.GlobalColor.black, 1))
        for (y0, y1, coul) in ((y_tn, enr_haut, _REMBLAI),
                               (enr_haut, y_fond - lit, _SABLE),
                               (y_fond - lit, y_fond, _SABLE)):
            p.setBrush(QBrush(coul))
            p.drawRect(QRectF(x_g, y0, x_d - x_g, y1 - y0))
        # Ligne de séparation lit / enrobage plus discrète
        p.setPen(QPen(QColor(150, 140, 90), 1, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(x_g, y_fond - lit), QPointF(x_d, y_fond - lit))

        # Panneaux de blindage : bande hachurée contre le terrain
        if self._blinde:
            brosse = QBrush(_BLINDAGE, Qt.BrushStyle.BDiagPattern)
            p.setPen(QPen(QColor(60, 75, 100), 1.5))
            p.setBrush(QBrush(QColor(210, 220, 232)))
            for xa in (x_g_ext, x_d):
                p.drawRect(QRectF(xa, y_tn - 6, ep * s, hauteur + 6))
                p.setBrush(brosse)
                p.drawRect(QRectF(xa, y_tn - 6, ep * s, hauteur + 6))
                p.setBrush(QBrush(QColor(210, 220, 232)))
        else:
            p.setPen(QPen(_TRAIT_TERRE, 2))
            p.drawLine(QPointF(x_g, y_tn), QPointF(x_g, y_fond))
            p.drawLine(QPointF(x_d, y_tn), QPointF(x_d, y_fond))
        p.setPen(QPen(_TRAIT_TERRE, 2))
        p.drawLine(QPointF(x_g_ext if self._blinde else x_g, y_fond),
                   QPointF(x_d_ext if self._blinde else x_d, y_fond))

        # Tuyau : posé sur le lit de pose
        cy = y_fond - lit - r
        p.setPen(QPen(Qt.GlobalColor.black, 2))
        p.setBrush(QBrush(QColor(240, 240, 240)))
        p.drawEllipse(QPointF(cx, cy), r, r)

        # Étiquettes des couches (petit texte, à droite hors fouille)
        p.setPen(QPen(Qt.GlobalColor.black, 1))
        p.drawText(QRectF(x_g + 4, y_tn + 2, x_d - x_g - 8, 16),
                   int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
                   i18n.tr('coupe_remblai'))
        if enr_haut + 16 < cy - r:
            p.drawText(QRectF(x_g + 4, enr_haut + 2, x_d - x_g - 8, 16),
                       int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop),
                       i18n.tr('coupe_enrobage'))
        # Lit de pose : repère à droite avec un petit trait
        p.drawText(QRectF(x_d_ext + 6, y_fond - lit - 8, x_max - x_d_ext - 6, 16),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   i18n.tr('coupe_lit'))
        p.drawLine(QPointF(x_d_ext, y_fond - lit / 2.0),
                   QPointF(x_d_ext + 5, y_fond - lit / 2.0 - 0))
        if self._blinde:
            p.drawText(QRectF(x_d_ext + 6, y_tn + 20, x_max - x_d_ext - 6, 16),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       i18n.tr('coupe_blindage'))
        # TN
        p.drawText(QRectF(x_max - 70, y_tn - 18, 70, 16),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom),
                   i18n.tr('coupe_tn'))

        # Cote de profondeur h (à gauche, du TN au fond de fouille)
        xh = x_min - 18
        p.setPen(QPen(Qt.GlobalColor.black, 1))
        p.drawLine(QPointF(xh - 4, y_tn), QPointF(x_min, y_tn))
        p.drawLine(QPointF(xh - 4, y_fond), QPointF(x_min, y_fond))
        self._fleche(p, QPointF(xh, y_tn), QPointF(xh, y_fond))
        p.save()
        p.translate(xh - 4, (y_tn + y_fond) / 2.0)
        p.rotate(-90)
        p.drawText(QRectF(-50, -16, 100, 14),
                   int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom),
                   f"h = {nb(self._h)} m")
        p.restore()

        # Cotes horizontales sous le fond : prolongations puis lignes de cote
        y1 = y_fond + 16
        y2 = y1 + 16
        y3 = y2 + 16
        p.setPen(QPen(Qt.GlobalColor.black, 1))
        # ligne 1 : L/2 | Dext | L/2
        x_t_g, x_t_d = cx - r, cx + r
        for xx in (x_g, x_t_g, x_t_d, x_d):
            p.drawLine(QPointF(xx, y_fond), QPointF(xx, y1 + 3))
        self._fleche(p, QPointF(x_g, y1), QPointF(x_t_g, y1))
        self._fleche(p, QPointF(x_t_g, y1), QPointF(x_t_d, y1))
        self._fleche(p, QPointF(x_t_d, y1), QPointF(x_d, y1))
        lp = "L/2" if self._blinde else "L'/2"
        self._texte(p, (x_g + x_t_g) / 2.0, y1 - 1, 40, lp)
        self._texte(p, cx, y1 - 1, 90, f"Dext {nb(self._dext)}")
        self._texte(p, (x_t_d + x_d) / 2.0, y1 - 1, 40, lp)
        # ligne 2 : entre blindages (ou largeur du fond sans blindage)
        p.drawLine(QPointF(x_g, y1 + 3), QPointF(x_g, y2 + 3))
        p.drawLine(QPointF(x_d, y1 + 3), QPointF(x_d, y2 + 3))
        self._fleche(p, QPointF(x_g, y2), QPointF(x_d, y2))
        lib = "Dext + L" if self._blinde else "Dext + L'"
        self._texte(p, cx, y2 - 1, 200, f"{lib} = {nb(self._entre)} m")
        # ligne 3 : largeur d'excavation (blindé seulement)
        if self._blinde:
            p.drawLine(QPointF(x_g_ext, y_fond), QPointF(x_g_ext, y3 + 3))
            p.drawLine(QPointF(x_d_ext, y_fond), QPointF(x_d_ext, y3 + 3))
            self._fleche(p, QPointF(x_g_ext, y3), QPointF(x_d_ext, y3))
            self._texte(p, cx, y3 - 1, 260,
                        f"+ 2 × {nb(self._ep)} = {nb(self._entre + 2 * self._ep)} m")


class CoupeTrancheePanel(QWidget):
    """Dessin + deux sélecteurs (Dext, h) + largeur calculée + note."""

    DEXT_DEFAUT = 200     # mm
    PROF_DEFAUT = 1.60    # m

    def __init__(self, aep, ep_blindage, parent=None):
        super().__init__(parent)
        self._ep = ep_blindage
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        titre = QLabel("<b>%s</b>" % i18n.tr('coupe_titre_71' if aep else 'coupe_titre_70'))
        lay.addWidget(titre)

        ligne = QHBoxLayout()
        self._dext = QSpinBox()
        self._dext.setRange(20, 2000)
        self._dext.setSingleStep(10)
        self._dext.setValue(self.DEXT_DEFAUT)
        self._prof = QDoubleSpinBox()
        self._prof.setRange(0.30, 8.00)
        self._prof.setDecimals(2)
        self._prof.setSingleStep(0.10)
        self._prof.setValue(self.PROF_DEFAUT)
        ligne.addWidget(QLabel(i18n.tr('coupe_dext')))
        ligne.addWidget(self._dext)
        ligne.addSpacing(12)
        ligne.addWidget(QLabel(i18n.tr('coupe_prof')))
        ligne.addWidget(self._prof)
        ligne.addStretch(1)
        lay.addLayout(ligne)

        self.schema = SchemaTrancheeFascicule()
        lay.addWidget(self.schema, 1)

        self._resultat = QLabel()
        self._resultat.setWordWrap(True)
        lay.addWidget(self._resultat)
        note = QLabel("<i>%s %s</i>" % (
            i18n.tr('coupe_note', h=i18n.nombre(cc.F71_PROF_BORNES[0], 2)),
            i18n.tr('coupe_schema_hint')))
        note.setWordWrap(True)
        lay.addWidget(note)

        self._dext.valueChanged.connect(self._maj)
        self._prof.valueChanged.connect(self._maj)
        self._maj()

    def _maj(self, *_):
        dext_mm = self._dext.value()
        h = self._prof.value()
        blinde, entre, l, total = _calcul(dext_mm, h, self._ep)
        nb = lambda v: i18n.nombre(v, 2)
        self.schema.set_params(dext_mm / 1000.0, h, self._ep, l, entre, blinde)
        if blinde:
            txt = i18n.tr('coupe_res_blinde', dext=nb(dext_mm / 1000.0), l=nb(l),
                          entre=nb(entre), ep=nb(self._ep), total=nb(total))
        else:
            txt = i18n.tr('coupe_res_non', dext=nb(dext_mm / 1000.0), l=nb(l),
                          total=nb(total))
        self._resultat.setText(txt)
