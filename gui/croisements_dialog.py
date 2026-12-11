# -*- coding: utf-8 -*-
"""Fenêtre des croisements entre réseaux : tableau trié par distance libre
croissante, zoom au double-clic, export CSV. Même allure que CubatureDialog."""
import csv
import os

from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QTableWidget,
    QTableWidgetItem, QHeaderView, QFileDialog, QMessageBox, QLabel,
    QCheckBox, QDoubleSpinBox,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.core import QgsRectangle

from ..tools import i18n
from ..tools import croisements as C

# Teinte claire du fond de la cellule Statut, dérivée de la couleur du repère carte.
_FOND_STATUT = {s: QColor(*rgb).lighter(170) for s, rgb in C.COULEURS_STATUT.items()}

# Demi-côté (m) de l'emprise de zoom autour du croisement : assez large pour
# voir les deux ouvrages et leurs regards voisins.
_DEMI_EMPRISE = 15.0


class CroisementsDialog(QDialog):
    """`calcul(seuil, meme_reseau, tiers, paroi)` rend la liste des croisements
    et met la couche carte à jour : le bouton Recalculer rejoue les deux."""

    def __init__(self, calcul, canvas, parent=None, seuil=C.SEUIL_DEFAUT):
        super().__init__(parent)
        self._calcul = calcul
        self._canvas = canvas
        self.resultats = []
        self.setWindowTitle(i18n.tr('crx_titre'))
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowSystemMenuHint)
        self.setMinimumSize(1000, 450)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self._build_ui(seuil)
        self.recalculer()

    # ------------------------------------------------------------------ UI

    def _colonnes(self):
        return [i18n.tr(c) for c in (
            'crx_col_n', 'crx_col_statut', 'crx_col_dz', 'crx_col_ecart_fe',
            'crx_col_dessus', 'crx_col_fe', 'crx_col_dn',
            'crx_col_dessous', 'crx_col_fe', 'crx_col_dn',
            'crx_col_x', 'crx_col_y', 'crx_col_raison')]

    def _build_ui(self, seuil):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        options = QHBoxLayout()
        options.addWidget(QLabel(i18n.tr('crx_seuil')))
        self.sp_seuil = QDoubleSpinBox()
        self.sp_seuil.setDecimals(2)
        self.sp_seuil.setRange(0.0, 10.0)
        self.sp_seuil.setSingleStep(0.05)
        self.sp_seuil.setValue(seuil)
        options.addWidget(self.sp_seuil)
        options.addSpacing(12)
        options.addWidget(QLabel(i18n.tr('crx_paroi')))
        self.sp_paroi = QDoubleSpinBox()
        self.sp_paroi.setDecimals(3)
        self.sp_paroi.setRange(0.0, 0.5)
        self.sp_paroi.setSingleStep(0.005)
        self.sp_paroi.setValue(0.0)
        options.addWidget(self.sp_paroi)
        options.addStretch()
        btn_calc = QPushButton(i18n.tr('crx_recalculer'))
        btn_calc.clicked.connect(self.recalculer)
        options.addWidget(btn_calc)
        layout.addLayout(options)

        self.cb_meme = QCheckBox(i18n.tr('crx_meme_reseau'))
        layout.addWidget(self.cb_meme)
        self.cb_tiers = QCheckBox(i18n.tr('crx_tiers'))
        # Sans couche DT-DICT dans le projet, la case n'aurait aucun effet.
        self.cb_tiers.setEnabled(bool(C.couches_tiers()))
        layout.addWidget(self.cb_tiers)

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color: #555; font-size: 10px; padding: 2px;")
        layout.addWidget(self.info)

        self.table = QTableWidget()
        etiquettes = self._colonnes()
        self.table.setColumnCount(len(etiquettes))
        self.table.setHorizontalHeaderLabels(etiquettes)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self._zoom)
        layout.addWidget(self.table, 1)

        note = QLabel(i18n.tr('crx_note_seuil'))
        note.setWordWrap(True)
        note.setStyleSheet("color: #8A5300; font-size: 10px; font-style: italic;"
                           " padding: 0 6px;")
        layout.addWidget(note)

        boutons = QHBoxLayout()
        boutons.addStretch()
        btn_csv = QPushButton(i18n.tr('crx_export_csv'))
        btn_csv.clicked.connect(self._export_csv)
        boutons.addWidget(btn_csv)
        layout.addLayout(boutons)

    # ------------------------------------------------------------------ données

    def recalculer(self, *_args):
        self.resultats = self._calcul(
            self.sp_seuil.value(), self.cb_meme.isChecked(),
            self.cb_tiers.isChecked(), self.sp_paroi.value())
        self._remplir()

    @staticmethod
    def _ouvrage(o):
        role = i18n.tr('crx_role_' + o['role']) if o['role'] in (
            'conduite', 'branchement', 'tiers') else o['role']
        return "%s %s%s" % (o['reseau'], role, (' ' + o['nom']) if o['nom'] else '')

    def _raison(self, c):
        return i18n.tr('crx_raison_' + c['raison']) if c['raison'] else ''

    def _lignes(self):
        """Lignes texte du tableau (et du CSV) : une liste de 13 cellules."""
        lignes = []
        for c in self.resultats:
            a, b = c['a'], c['b']
            lignes.append([
                c['numero'], i18n.tr('crx_statut_' + c['statut']),
                c['dz'], c['ecart_fe'],
                self._ouvrage(a), a['fe'], a['dn'],
                self._ouvrage(b), b['fe'], b['dn'],
                c['x'], c['y'], self._raison(c)])
        return lignes

    def _remplir(self):
        self.table.setRowCount(0)
        for r, ligne in enumerate(self._lignes()):
            self.table.insertRow(r)
            for col, v in enumerate(ligne):
                if v is None:
                    texte = '—'
                elif isinstance(v, float):
                    texte = i18n.nombre(v, 3 if col >= 10 else 2)
                else:
                    texte = str(v)
                item = QTableWidgetItem(texte)
                if col in (0, 2, 3, 5, 6, 8, 9, 10, 11):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                          | Qt.AlignmentFlag.AlignVCenter)
                if col == 1:
                    item.setBackground(_FOND_STATUT[self.resultats[r]['statut']])
                self.table.setItem(r, col, item)
        self.table.resizeColumnsToContents()
        compte = {s: 0 for s in C.STATUTS}
        for c in self.resultats:
            compte[c['statut']] += 1
        if self.resultats:
            self.info.setText(i18n.tr('crx_resume', n=len(self.resultats), **compte))
        else:
            self.info.setText(i18n.tr('crx_aucun'))

    # ------------------------------------------------------------------ actions

    def _zoom(self, row, _col=0):
        """Cadre la carte sur le croisement de la ligne (double-clic)."""
        if self._canvas is None or not (0 <= row < len(self.resultats)):
            return
        c = self.resultats[row]
        self._canvas.setExtent(QgsRectangle(
            c['x'] - _DEMI_EMPRISE, c['y'] - _DEMI_EMPRISE,
            c['x'] + _DEMI_EMPRISE, c['y'] + _DEMI_EMPRISE))
        self._canvas.refresh()

    def _export_csv(self, checked=False, path=None):
        interactif = path is None
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, i18n.tr('crx_enregistrer_csv'),
                "croisements_reseaux.csv", i18n.tr('fic_csv'))
        if not path:
            return
        try:
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                w = csv.writer(f)
                w.writerow(self._colonnes())
                for ligne in self._lignes():
                    ligne = ['' if v is None else v for v in ligne]
                    # Injection de formule : voir CubatureDialog._export_csv.
                    ligne = ["'" + v if isinstance(v, str) and v[:1] in ('=', '+', '-', '@')
                             else v for v in ligne]
                    w.writerow(ligne)
                w.writerow([])
                w.writerow([i18n.tr('crx_note_seuil')])
            if interactif:
                # Proposé, pas imposé : l'explorateur ne s'ouvre qu'au clic.
                from ..tools.notification import export_termine
                export_termine(i18n.tr('crx_titre'),
                               i18n.tr('msg_fichier_exporte',
                                       fichier=os.path.basename(path)), path)
        except Exception as e:
            QMessageBox.critical(self, i18n.tr('crx_err_csv'), str(e))
