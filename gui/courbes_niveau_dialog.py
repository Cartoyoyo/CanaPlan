# gui/courbes_niveau_dialog.py
"""Fenêtre des courbes de niveau : choix de l'équidistance, rien d'autre.

Automatique par défaut (choix de l'utilisateur, 07/11/2026) : l'équidistance
suit le dénivelé de la carte affichée. Le dernier choix est retenu.
"""
from qgis.core import QgsSettings
from qgis.PyQt.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                                 QLabel, QVBoxLayout)

from ..tools import i18n
from ..tools import courbes_niveau as CN

_CLE = "CanaPlan/courbes_niveau_equidistance"


class CourbesNiveauDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(i18n.tr('cn_titre'))
        self.setModal(True)
        self.setMinimumWidth(420)
        sep = "." if i18n.langue() == "en" else ","

        mise = QVBoxLayout(self)
        aide = QLabel(i18n.tr('cn_aide', m=CN.MAITRESSE_TOUTES))
        aide.setWordWrap(True)
        mise.addWidget(aide)

        form = QFormLayout()
        self._equidistance = QComboBox()
        self._equidistance.addItem(i18n.tr('cn_auto'), None)
        for eq in CN.EQUIDISTANCES:
            self._equidistance.addItem("%s m" % CN.nombre_decimal(eq, sep), eq)
        memo = QgsSettings().value(_CLE, "auto")
        for i in range(self._equidistance.count()):
            if str(self._equidistance.itemData(i) or "auto") == str(memo):
                self._equidistance.setCurrentIndex(i)
                break
        form.addRow(i18n.tr('cn_equidistance'), self._equidistance)
        mise.addLayout(form)

        boutons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        boutons.accepted.connect(self._valider)
        boutons.rejected.connect(self.reject)
        mise.addWidget(boutons)

    def _valider(self):
        QgsSettings().setValue(_CLE, str(self.equidistance() or "auto"))
        self.accept()

    def equidistance(self):
        """Équidistance en m, ou None pour l'automatique."""
        return self._equidistance.currentData()
