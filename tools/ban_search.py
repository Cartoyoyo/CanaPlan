# -*- coding: utf-8 -*-
"""Recherche d'adresses via l'API BAN, pour l'étape 1 de l'assistant de
création de projet. Calqué sur magic_search/providers/ban_provider.py (pas
de dépendance à ce plugin — CanaPlan doit fonctionner sans lui)."""

import json
import urllib.parse
from qgis.PyQt.QtCore import QObject, QTimer, pyqtSignal
from qgis.core import QgsMessageLog, Qgis

from .requete_directe import RequeteDirecte

BAN_URL = 'https://data.geopf.fr/geocodage/search/?q={query}&limit=5'
DEBOUNCE_MS = 600
TAG = 'CanaPlan'


class BanSearchProvider(QObject):
    """Recherche BAN avec debounce. Émet results_ready(list[dict]) avec
    pour chaque résultat : label, city, postcode, type, score, lon, lat."""

    results_ready = pyqtSignal(list)
    failed = pyqtSignal()       # service injoignable ou réponse illisible

    def __init__(self, parent=None):
        super().__init__(parent)
        self._requete = RequeteDirecte(self)
        self._requete.recu.connect(self._on_recu)
        self._requete.echec.connect(self._on_echec)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._do_request)
        self._pending_query = ''

    def search(self, query):
        if not query or len(query) < 3:
            self._timer.stop()
            return
        self._pending_query = query
        self._timer.start(DEBOUNCE_MS)

    def cancel(self):
        self._timer.stop()
        self._requete.annuler()

    def _do_request(self):
        self._requete.lancer(BAN_URL.format(
            query=urllib.parse.quote(self._pending_query, safe='')))

    def _on_echec(self, erreur):
        QgsMessageLog.logMessage(f"BAN error: {erreur}", TAG,
                                 Qgis.MessageLevel.Warning)
        self.failed.emit()

    def _on_recu(self, contenu):
        try:
            data = json.loads(contenu.decode('utf-8'))

            results = []
            for feat in data.get('features', []):
                props = feat.get('properties', {})
                coords = feat.get('geometry', {}).get('coordinates', [0, 0])
                results.append({
                    'label': props.get('label', ''),
                    'city': props.get('city', ''),
                    'postcode': props.get('postcode', ''),
                    'type': props.get('type', ''),
                    'score': props.get('score', 0),
                    'lon': coords[0],
                    'lat': coords[1],
                })

        except Exception as e:
            QgsMessageLog.logMessage(f"BAN parse error: {e}", TAG, Qgis.MessageLevel.Warning)
            self.failed.emit()
            return
        self.results_ready.emit(results)
