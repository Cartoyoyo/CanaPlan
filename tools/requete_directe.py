# -*- coding: utf-8 -*-
"""Petite requête GET qui aboutit même si le proxy réglé ne répond pas.

QGIS suit le proxy de Windows. Sur un portable de bureau emporté ailleurs, ce
proxy est injoignable : chaque requête reste bloquée jusqu'à « Connexion
expirée », alors qu'internet marche. La requête part donc d'abord par la pile
de QGIS ; sans réponse au bout de DELAI_DIRECT_MS, la même part aussi sans
proxy, et la première réponse gagne. Pour des services publics seulement.
"""

from qgis.PyQt.QtCore import QObject, QTimer, QUrl, pyqtSignal
from qgis.PyQt.QtNetwork import (
    QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest,
)
from qgis.core import QgsNetworkAccessManager

DELAI_DIRECT_MS = 2500
DELAI_TOTAL_MS = 10000


class RequeteDirecte(QObject):
    """Une requête à la fois ; lancer() abandonne la précédente en silence."""

    recu = pyqtSignal(bytes)
    echec = pyqtSignal(str)

    # Le direct a déjà gagné dans cette session : ne plus attendre.
    _direct_utile = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self._reponses = []
        self._requete = None
        self._erreur = ''
        self._direct = None         # créé au premier besoin
        self._relais = QTimer(self)
        self._relais.setSingleShot(True)
        self._relais.timeout.connect(self._partir_en_direct)
        self._limite = QTimer(self)
        self._limite.setSingleShot(True)
        self._limite.timeout.connect(self._trop_tard)

    def lancer(self, url, entetes=None):
        self.annuler()
        requete = QNetworkRequest(QUrl(url))
        requete.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        for nom, valeur in (entetes or {}).items():
            requete.setRawHeader(nom, valeur)
        self._requete = requete
        self._erreur = ''
        self._limite.start(DELAI_TOTAL_MS)
        self._relais.start(0 if RequeteDirecte._direct_utile
                           else DELAI_DIRECT_MS)
        self._suivre(QgsNetworkAccessManager.instance(), False)

    def annuler(self):
        self._relais.stop()
        self._limite.stop()
        self._requete = None
        reponses, self._reponses = self._reponses, []
        for reponse, suite in reponses:
            reponse.finished.disconnect(suite)
            reponse.abort()
            reponse.deleteLater()

    def _suivre(self, gestionnaire, direct):
        reponse = gestionnaire.get(QNetworkRequest(self._requete))

        def suite():
            self._finie(reponse, direct)
        self._reponses.append((reponse, suite))
        reponse.finished.connect(suite)

    def _partir_en_direct(self):
        if self._requete is None:
            return
        if self._direct is None:
            self._direct = QNetworkAccessManager(self)
            self._direct.setProxy(
                QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._suivre(self._direct, True)

    def _finie(self, reponse, direct):
        self._reponses = [r for r in self._reponses if r[0] is not reponse]
        if reponse.error() == QNetworkReply.NetworkError.NoError:
            donnees = bytes(reponse.readAll())
            reponse.deleteLater()
            RequeteDirecte._direct_utile = direct
            self.annuler()
            self.recu.emit(donnees)
            return
        self._erreur = reponse.errorString()
        reponse.deleteLater()
        if self._relais.isActive():     # refus immédiat : ne pas attendre
            self._relais.stop()
            self._partir_en_direct()
        elif not self._reponses:
            self._trop_tard()

    def _trop_tard(self):
        erreur = self._erreur or 'delai depasse'
        self.annuler()
        self.echec.emit(erreur)
