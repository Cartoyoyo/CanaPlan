# gui/transfert_dialog.py
"""Fenêtre « Transfert CanaTopo » : la tablette lit un QR code, télécharge le
projet .bet par le Wi-Fi, puis le renvoie après le terrain.

Une tablette appairée (protocole 2) trouve ce PC sans QR code tant que la
fenêtre est ouverte ; ses fichiers sont proposés ici (Accepter / Refuser).

Sans projet CanaPlan ouvert, la fenêtre attend un levé né sur le terrain : il
arrive dans un dossier provisoire, l'utilisateur choisit où le ranger, puis il
s'ouvre. Si le pare-feu du PC refuse la tablette, c'est le PC qui l'appelle
(tools/transfert_appel).

La fenêtre est volontairement NON modale. Le serveur (tools/transfert_serveur)
travaille dans un fil secondaire : ses évènements passent par un signal Qt en
file d'attente, et ce fil ne touche à aucun objet QGIS ni à aucun widget.
"""
import json
import os
import re
import shutil
import tempfile
import time
import zipfile
from datetime import datetime

from qgis.core import Qgis, QgsApplication, QgsProject
from qgis.PyQt.QtCore import (
    QObject, QSettings, QStandardPaths, Qt, QTimer, pyqtSignal,
)
from qgis.PyQt.QtGui import QPixmap
from qgis.PyQt.QtNetwork import QAbstractSocket, QNetworkInterface
from qgis.PyQt.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFrame, QGridLayout, QLabel, QLineEdit, QMessageBox, QHBoxLayout, QPushButton, QScrollArea, QStackedWidget,
    QVBoxLayout, QWidget,
)

from ..tools import errlog
from ..tools import i18n
from ..tools import projet_bet
from ..tools.layer_keys import get_layer_id
from ..tools.qt_exec import exec_dialog

# Délai d'inactivité du serveur (secondes), celui du protocole.
DUREE = 600
# Côté visé pour le QR code, en pixels.
_COTE_QR = 320
_MARGE_QR = 4
# Les trois étapes, les mêmes que sur la tablette.
_ETAPES = ('tc_etape_scanner', 'tc_etape_terrain', 'tc_etape_retour')
# Pages après les trois étapes.
_PAGE_DEMANDE = 3
_PAGE_APPAREILS = 4
_PAGE_LEVE = 5
# Réglages du poste : dernier dossier choisi, dernière tablette jointe.
_CLE_DOSSIER = 'CanaPlan/transfert_dossier_leves'
_CLE_TABLETTE = 'CanaPlan/transfert_derniere_tablette'
_STYLE_PRINCIPAL = ("background: #14456B; color: white; font-weight: bold;"
                    "border-radius: 6px;")

# Cartes virtuelles et VPN : la tablette ne peut pas les joindre.
_NOMS_EXCLUS = re.compile(
    r"virtualbox|vmware|vmnet|vethernet|hyper-v|wsl|docker|virtual|loopback|"
    r"vpn|wireguard|openvpn|nordlynx|tailscale|zerotier|hamachi|fortinet|"
    r"anyconnect|\b(?:tap|tun)\d*\b", re.IGNORECASE)
# Préfixes MAC : VirtualBox, VMware, Hyper-V, adaptateurs TAP. Sous Windows, une
# carte VirtualBox peut s'appeler simplement « Ethernet 2 ».
_MAC_EXCLUES = ('0A:00:27', '08:00:27', '00:50:56', '00:0C:29', '00:05:69',
                '00:15:5D', '00:FF:')


# ─────────────────────────────────────────────────────────────────────────────
#  Réseau
# ─────────────────────────────────────────────────────────────────────────────

def adresses_reseau():
    """IPv4 des cartes réelles et actives : liste de (adresse, nom de carte)."""
    from ..tools.transfert_serveur import adresses_valides

    drapeaux = QNetworkInterface.InterfaceFlag
    types_exclus = (QNetworkInterface.InterfaceType.Loopback,
                    QNetworkInterface.InterfaceType.Virtual,
                    QNetworkInterface.InterfaceType.Ppp)
    noms = {}
    for carte in QNetworkInterface.allInterfaces():
        etat = carte.flags()
        if not (etat & drapeaux.IsUp) or not (etat & drapeaux.IsRunning):
            continue
        if etat & drapeaux.IsLoopBack or carte.type() in types_exclus:
            continue
        nom = carte.humanReadableName() or carte.name()
        if _NOMS_EXCLUS.search(nom):
            continue
        if str(carte.hardwareAddress()).upper().startswith(_MAC_EXCLUES):
            continue
        for entree in carte.addressEntries():
            ip = entree.ip()
            if ip.protocol() == QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
                noms.setdefault(ip.toString(), nom)
    # adresses_valides rend 3 adresses au plus (limite du QR code) : on la
    # rappelle sur le reste pour que la liste de choix soit complète.
    ordonnees, reste = [], list(noms)
    while reste:
        lot = adresses_valides(reste)
        if not lot:
            break
        ordonnees += lot
        reste = [a for a in reste if a not in lot]
    return [(a, noms[a]) for a in ordonnees]


def cartes_annonce(adresses):
    """(adresse, adresse de diffusion) des cartes retenues, pour l'annonce."""
    diffusions = {}
    for carte in QNetworkInterface.allInterfaces():
        for entree in carte.addressEntries():
            diffusion = entree.broadcast()
            diffusions[entree.ip().toString()] = (
                '' if diffusion.isNull() else diffusion.toString())
    return [(a, diffusions.get(a, '')) for a in adresses]


def chemin_registre():
    """Tablettes appairées : dans le profil QGIS, jamais dans le projet."""
    return os.path.join(QgsApplication.qgisSettingsDirPath(), 'CanaPlan',
                        'appareils_canatopo.json')


def _registre():
    """Le registre, ou None : le transfert par QR code marche sans lui."""
    try:
        from ..tools.transfert_appairage import Registre
        return Registre(chemin_registre())
    except Exception as e:
        errlog.ignored(e, "transfert_dialog._registre")
        return None


def _taille(octets):
    if octets < 1024:
        return "%d o" % octets
    if octets < 1048576:
        return "%d Ko" % round(octets / 1024)
    return "%s Mo" % i18n.nombre(octets / 1048576, 1)


# ─────────────────────────────────────────────────────────────────────────────
#  Préparation : projet ouvert, enregistrement
# ─────────────────────────────────────────────────────────────────────────────

def chemin_bet_courant():
    """Chemin du .bet courant, ou '' (la clé survit au redémarrage de QGIS)."""
    dossier = projet_bet.project_dir()
    nom = projet_bet.current_bet_name()
    if not dossier or not nom:
        return ""
    return os.path.join(dossier, nom + ".bet")


def _norm(chemin):
    return os.path.normcase(os.path.abspath(chemin)) if chemin else ""


def _projet_ouvert():
    """Vrai si au moins une conduite CanaPlan est présente dans le projet."""
    projet = QgsProject.instance()
    return any(projet.mapLayer(get_layer_id('conduite', r) or '') is not None
               for r in projet_bet._RESEAUX)


def _signature(chemin):
    try:
        etat = os.stat(chemin)
    except OSError:
        return None
    return etat.st_mtime_ns, etat.st_size


def _bet_lisible(chemin):
    """Un .bet transférable est une archive ZIP qui contient metadata.json."""
    try:
        with zipfile.ZipFile(chemin) as archive:
            return 'metadata.json' in archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def _date_fichier(chemin):
    try:
        quand = datetime.fromtimestamp(os.path.getmtime(chemin))
    except OSError:
        return "?"
    return quand.strftime("%d/%m/%Y %H:%M")


def _avertir(parent, texte):
    QMessageBox.warning(parent, i18n.tr('transfert_canatopo'), texte)


# Empreinte du projet juste après le dernier enregistrement fait pour un
# transfert : {chemin normalisé: (empreinte, projet « modifié » ?)}.
_APRES_ENREGISTREMENT = {}


def _empreinte(chemin):
    """Résumé de ce qui part dans le .bet, ou None si on ne peut pas le garantir.

    Couvre le fichier .bet, le GeoPackage de session (et son journal WAL, où
    atterrissent les modifications de données), la liste et la visibilité des
    couches, et le style + l'étiquetage de chaque couche CanaPlan. Une couche
    encore en mémoire ou en cours d'édition rend l'empreinte invalide : on
    enregistre alors, par prudence.
    """
    import hashlib
    from qgis.PyQt.QtXml import QDomDocument
    projet = QgsProject.instance()
    gpkg = projet_bet.gpkg_de_session()
    if not gpkg:
        return None
    h = hashlib.blake2b(digest_size=20)
    h.update(repr((_signature(chemin), _signature(gpkg),
                   _signature(gpkg + '-wal'))).encode())
    racine = projet.layerTreeRoot()
    h.update(repr(sorted((n.layerId(), bool(n.itemVisibilityChecked()))
                         for n in racine.findLayers())).encode())
    for reseau in projet_bet._RESEAUX:
        for role in projet_bet._ROLES:
            couche = projet.mapLayer(get_layer_id(role, reseau) or '')
            if couche is None:
                continue
            if couche.providerType() != 'ogr' or couche.isModified():
                return None
            doc = QDomDocument()
            couche.exportNamedStyle(doc)
            h.update(doc.toString().encode('utf-8', 'replace'))
    return h.hexdigest()


def _inchange(chemin):
    """Vrai si le projet n'a pas bougé depuis le dernier enregistrement fait ici."""
    memo = _APRES_ENREGISTREMENT.get(_norm(chemin))
    if not memo or not chemin or not os.path.exists(chemin):
        return False
    empreinte, etait_modifie = memo
    if QgsProject.instance().isDirty() and not etait_modifie:
        return False
    actuelle = _empreinte(chemin)
    return actuelle is not None and actuelle == empreinte


def _enregistrer(plugin):
    """Enregistre le projet, carte gelée : pendant la sauvegarde, la barre de
    progression fait tourner la boucle d'évènements, qui servirait aussi les
    rendus de fond de la carte (ortho, WMS) et rallongerait l'attente."""
    canevas = plugin.iface.mapCanvas()
    deja_gele = canevas.isFrozen()
    canevas.freeze(True)
    try:
        plugin.run_enregistrer_projet()
    finally:
        if not deja_gele:
            canevas.freeze(False)
            canevas.refresh()


def preparer_fichier(plugin):
    """Rend le chemin du .bet à servir, ou None.

    La tablette reçoit toujours le projet affiché : aucune question n'est posée.
    Si rien n'a changé depuis le dernier transfert, le .bet existant est servi
    tel quel ; sinon le projet est enregistré (la version précédente reste dans
    le fichier .bak1).
    """
    parent = plugin.iface.mainWindow()
    if not _projet_ouvert():
        _avertir(parent, i18n.tr('tc_aucun_projet'))
        return None

    debut = time.perf_counter()
    chemin = chemin_bet_courant()
    if chemin and _bet_lisible(chemin) and _inchange(chemin):
        plugin.iface.messageBar().pushMessage(
            i18n.tr('transfert_canatopo'), i18n.tr('tc_inchange'),
            level=Qgis.MessageLevel.Info, duration=6)
        return chemin

    avant = (_norm(chemin), _signature(chemin) if chemin else None)
    # L'action d'enregistrement ne rend rien, même en cas d'échec : on constate
    # le résultat sur le disque. Le chemin est relu, car elle a pu passer par
    # « Enregistrer sous ».
    _enregistrer(plugin)
    chemin = chemin_bet_courant()
    apres = (_norm(chemin), _signature(chemin) if chemin else None)
    if apres[1] is None or apres == avant:
        _avertir(parent, i18n.tr('tc_enregistrement_echec'))
        return None
    if not _bet_lisible(chemin):
        _avertir(parent, i18n.tr('tc_fichier_illisible', chemin=chemin))
        return None
    try:
        empreinte = _empreinte(chemin)
        if empreinte is not None:
            _APRES_ENREGISTREMENT[_norm(chemin)] = (
                empreinte, QgsProject.instance().isDirty())
        else:
            _APRES_ENREGISTREMENT.pop(_norm(chemin), None)
    except Exception as err:
        errlog.ignored(err, "transfert_dialog.preparer_fichier:empreinte")
    plugin.iface.messageBar().pushMessage(
        i18n.tr('transfert_canatopo'),
        i18n.tr('tc_enregistre_en', secondes='%.1f' % (time.perf_counter() - debut)),
        level=Qgis.MessageLevel.Info, duration=6)
    return chemin


def contenu_leve(chemin):
    """Ce qu'un .bet de la tablette contient, en une ligne lisible."""
    n = dict.fromkeys(('points', 'ouvrages', 'traits', 'textes', 'photos'), 0)
    fonds = {'Points levés': 'points', 'Points topo': 'points',
             'Traits': 'traits', 'Textes': 'textes',
             'Ouvrages divers': 'ouvrages', 'PTT': 'ouvrages'}
    with zipfile.ZipFile(chemin) as archive:
        noms = set(archive.namelist())
        meta = json.loads(archive.read('metadata.json'))
        for fond in meta.get('fonds') or []:
            quoi = fonds.get(str(fond.get('name', '')).replace('Terrain · ', ''))
            if quoi and fond.get('file') in noms:
                n[quoi] += len(json.loads(
                    archive.read(fond['file'])).get('features') or [])
        n['photos'] = sum(1 for x in noms if x.startswith('photos/')
                          and x.lower().endswith(('.jpg', '.jpeg', '.png')))
        if 'data.gpkg' in noms:
            n['ouvrages'] += _ouvrages_gpkg(archive.read('data.gpkg'))
    textes = [i18n.tr('tc_n_' + k, n=v) for k, v in n.items() if v]
    return ", ".join(textes) or i18n.tr('tc_leve_vide')


def _ouvrages_gpkg(octets):
    """Nombre de regards, tabourets, nœuds… d'un data.gpkg (sans les conduites)."""
    from osgeo import gdal, ogr
    nom, total = '/vsimem/canaplan_leve_%s.gpkg' % os.urandom(6).hex(), 0
    gdal.FileFromMemBuffer(nom, octets)
    try:
        source = ogr.Open(nom)
        if source is not None:
            for i in range(source.GetLayerCount()):
                couche = source.GetLayer(i)
                if couche.GetGeomType() in (ogr.wkbPoint, ogr.wkbPoint25D,
                                            ogr.wkbMultiPoint):
                    total += couche.GetFeatureCount()
            couche = source = None
    finally:
        gdal.Unlink(nom)
    return total


def dossier_leves():
    """Dernier dossier choisi pour un levé reçu, sinon Téléchargements."""
    garde = QSettings().value(_CLE_DOSSIER, '', type=str)
    if garde and os.path.isdir(garde):
        return garde
    lieu = QStandardPaths.StandardLocation
    for ou in (lieu.DownloadLocation, lieu.DocumentsLocation, lieu.HomeLocation):
        dossier = QStandardPaths.writableLocation(ou)
        if dossier and os.path.isdir(dossier):
            return os.path.normpath(dossier)
    return os.path.expanduser('~')


def ouvrir(plugin):
    """Démarre le serveur et rend la fenêtre (ou None).

    Projet CanaPlan ouvert : il est enregistré, puis servi à la tablette.
    Sinon : la fenêtre attend un levé (``chemin`` vaut alors '').
    """
    parent = plugin.iface.mainWindow()
    reception = not _projet_ouvert()
    chemin = '' if reception else preparer_fichier(plugin)
    if chemin is None:
        return None

    try:
        from ..tools.transfert_serveur import ServeurTransfert
        adresses = adresses_reseau()
    except Exception as e:
        errlog.ignored(e, "transfert_dialog.ouvrir:module")
        _avertir(parent, i18n.tr('tc_erreur_demarrage', erreur=e))
        return None
    if not adresses:
        _avertir(parent, i18n.tr('tc_aucune_adresse'))
        return None

    relais = _Relais()
    registre = _registre()
    serveur = provisoire = None
    try:
        hotes = [a for a, _carte in adresses]
        if reception:
            provisoire = tempfile.mkdtemp(prefix='canaplan_leve_')
        serveur = ServeurTransfert(chemin or None,
                                   provisoire or os.path.dirname(chemin),
                                   sur_evenement=relais.signaler, duree=DUREE,
                                   hote=hotes, registre=registre,
                                   annonce=cartes_annonce(hotes))
        infos = serveur.demarrer()
        dlg = TransfertDialog(plugin, serveur, relais, chemin, infos,
                              adresses, parent, registre, provisoire)
    except Exception as e:     # dont ErreurTransfert (pas de chiffrement…)
        if serveur is not None:
            serveur.arreter()
        if provisoire:
            shutil.rmtree(provisoire, ignore_errors=True)
        errlog.ignored(e, "transfert_dialog.ouvrir:serveur")
        _avertir(parent, i18n.tr('tc_erreur_demarrage', erreur=e))
        return None
    dlg.show()
    dlg.raise_()
    dlg.activateWindow()
    return dlg


# ─────────────────────────────────────────────────────────────────────────────
#  Fenêtre
# ─────────────────────────────────────────────────────────────────────────────

class _Relais(QObject):
    """Passe les évènements du fil du serveur au fil de l'interface."""
    evenement = pyqtSignal(str, object)

    def signaler(self, genre, info=None):
        """Appelée depuis le fil secondaire : émet, et rien d'autre."""
        try:
            self.evenement.emit(str(genre), dict(info or {}))
        except RuntimeError:
            pass    # interface déjà détruite


class TransfertDialog(QDialog):
    """QR code, adresses, état du transfert et temps restant."""

    def __init__(self, plugin, serveur, relais, chemin, infos, adresses,
                 parent=None, registre=None, provisoire=None):
        super().__init__(parent)
        self._reception = not chemin        # aucun projet : on attend un levé
        self._provisoire = provisoire       # dossier d'arrivée, jeté à la fin
        self._projet_au_depart = chemin_bet_courant()
        self._registre = registre
        self._demandes = []         # en attente d'affichage
        self._courante = None       # demande affichée
        self._rang = 0
        self._plugin = plugin
        self._serveur = serveur
        self._relais = relais
        self._chemin = chemin
        self._port = infos.get('port')
        self._adresses = adresses
        self._recu = None
        self._expire = False
        self._fin = time.monotonic() + DUREE

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setModal(False)
        self.setWindowTitle(i18n.tr('transfert_canatopo'))
        self.setMinimumWidth(460)
        self._construire()
        self._dessiner_qr()
        derniere = QSettings().value(_CLE_TABLETTE, '', type=str)
        if derniere:                # essai discret, tant que la fenêtre vit
            serveur.appeler(derniere, insister=True)

        relais.evenement.connect(self._sur_evenement,
                                 Qt.ConnectionType.QueuedConnection)
        self._minuterie = QTimer(self)
        self._minuterie.setInterval(1000)
        self._minuterie.timeout.connect(self._tic)
        self._minuterie.start()
        self._afficher_temps()

    # --- Construction ---

    def _libelle(self, page, texte="", centre=True, selectionnable=False,
                 gras=False):
        etiquette = QLabel(texte)
        etiquette.setTextFormat(Qt.TextFormat.PlainText)
        etiquette.setWordWrap(True)
        if centre:
            etiquette.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if selectionnable:
            etiquette.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse)
        if gras:
            police = etiquette.font()
            police.setBold(True)
            etiquette.setFont(police)
        page.addWidget(etiquette)
        return etiquette

    def _bouton(self, page, texte, action, lien=False):
        bouton = QPushButton(texte)
        bouton.setAutoDefault(False)
        if lien:
            bouton.setFlat(True)
            bouton.setCursor(Qt.CursorShape.PointingHandCursor)
            bouton.setStyleSheet(
                "color: #14456B; text-decoration: underline; border: none;")
        bouton.clicked.connect(action)
        page.addWidget(bouton)
        return bouton

    def _page(self):
        widget = QWidget()
        disposition = QVBoxLayout(widget)
        disposition.setContentsMargins(0, 0, 0, 0)
        self._pages.addWidget(widget)
        return disposition

    def _construire(self):
        racine = QVBoxLayout(self)

        bandeau = QHBoxLayout()
        self._etapes = []
        for _ in _ETAPES:
            etiquette = QLabel()
            etiquette.setAlignment(Qt.AlignmentFlag.AlignCenter)
            bandeau.addWidget(etiquette, 1)
            self._etapes.append(etiquette)
        racine.addLayout(bandeau)

        self._pages = QStackedWidget()
        racine.addWidget(self._pages)
        self._page_scanner()
        self._page_terrain()
        self._page_retour()
        self._page_demande()
        self._page_appareils()
        self._page_leve()

        self._lbl_erreur = self._libelle(racine, selectionnable=True)
        self._lbl_erreur.setStyleSheet("color: #C62828;")
        self._lbl_erreur.hide()

        boutons = QDialogButtonBox()
        self._btn_fermer = boutons.addButton(
            QDialogButtonBox.StandardButton.Close)
        self._btn_fermer.setText(i18n.tr('fermer'))
        boutons.rejected.connect(self.reject)
        racine.addWidget(boutons)
        self._montrer_etape(0)
        if self._reception:         # pas d'aller-retour : pas d'étapes
            for etiquette in self._etapes:
                etiquette.hide()

    def _titre(self, page, texte=""):
        etiquette = self._libelle(page, texte, gras=True)
        police = etiquette.font()
        police.setPointSizeF(police.pointSizeF() * 1.3)
        etiquette.setFont(police)
        return etiquette

    def _page_scanner(self):
        page = self._page()
        if self._reception:
            self._titre(page, i18n.tr('tc_leve_titre'))
        else:
            nom = self._libelle(page, os.path.basename(self._chemin),
                                selectionnable=True, gras=True)
            nom.setToolTip(self._chemin)
            self._libelle(page, i18n.tr('tc_version_enregistree',
                                        date=_date_fichier(self._chemin)))
        self._qr = QLabel()
        self._qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr.setMinimumHeight(_COTE_QR)
        page.addWidget(self._qr)
        self._invite = self._libelle(page, i18n.tr(
            'tc_leve_invite' if self._reception else 'tc_invite'), gras=True)
        # Sur deux lignes, Qt lui en réservait une : elle couvrait le QR code.
        self._invite.setMinimumHeight(
            self._invite.heightForWidth(self.minimumWidth() - 40))
        if self._reception and self._registre is not None:
            self._libelle(page, i18n.tr('tc_leve_une_fois'))
        self._lbl_connexion = self._libelle(
            page, i18n.tr('tc_attente_tablette'))
        self._lbl_temps = self._libelle(page)
        ligne = QHBoxLayout()
        page.addLayout(ligne)
        self._libelle(ligne, i18n.tr('tc_numero'), centre=False)
        self._numero = QLineEdit()
        self._numero.setPlaceholderText('4.250')
        self._numero.setToolTip(i18n.tr('tc_numero_aide'))
        self._numero.setMaxLength(21)
        self._numero.setMaximumWidth(130)
        self._numero.returnPressed.connect(self._appeler_numero)
        ligne.addWidget(self._numero)
        self._bouton(ligne, i18n.tr('tc_numero_chercher'),
                     self._appeler_numero)
        liens = QHBoxLayout()
        page.addLayout(liens)
        self._bouton(liens, i18n.tr('tc_aide_lien'), self._basculer_aide,
                     lien=True)
        self._lien_appareils = self._bouton(
            liens, "", self._montrer_appareils, lien=True)
        self._maj_lien_appareils()

        # Aide réseau, repliée : utile seulement si la connexion échoue.
        self._aide = QWidget()
        aide = QVBoxLayout(self._aide)
        aide.setContentsMargins(0, 0, 0, 0)
        self._libelle(aide, i18n.tr('tc_aide'), centre=False)
        self._choix = None
        if len(self._adresses) > 1:
            self._libelle(aide, i18n.tr('tc_interface'), centre=False)
            self._choix = QComboBox()
            self._choix.addItem(i18n.tr('tc_toutes'), None)
            for adresse, carte in self._adresses:
                self._choix.addItem(f"{carte} — {adresse}", adresse)
            self._choix.currentIndexChanged.connect(self._dessiner_qr)
            aide.addWidget(self._choix)
        self._lbl_adresses = self._libelle(aide, selectionnable=True)
        self._aide.hide()
        page.addWidget(self._aide)
        page.addStretch(1)

    def _coche(self, page):
        coche = self._libelle(page, "✓")
        coche.setStyleSheet("color: #2E7D32; font-size: 48px;")

    def _page_terrain(self):
        page = self._page()
        page.addStretch(1)
        self._coche(page)
        self._libelle(page, i18n.tr('tc_recu_tablette',
                                    nom=os.path.basename(self._chemin)),
                      gras=True)
        self._libelle(page, i18n.tr('tc_consigne_terrain'))
        self._bouton(page, i18n.tr('tc_revoir_code'),
                     lambda: self._montrer_etape(0), lien=True)
        page.addStretch(1)

    def _page_retour(self):
        page = self._page()
        page.addStretch(1)
        self._coche(page)
        self._libelle(page, i18n.tr('tc_releve_recu'), gras=True)
        self._lbl_reception = self._libelle(page, selectionnable=True)
        self._btn_ouvrir = self._bouton(
            page, i18n.tr('tc_ouvrir_releve'), self._ouvrir_releve)
        self._btn_ouvrir.setMinimumHeight(44)
        self._btn_ouvrir.setStyleSheet(_STYLE_PRINCIPAL)
        self._libelle(page, i18n.tr('tc_ouvrir_detail'))
        page.addStretch(1)

    def _page_demande(self):
        """Appairer une tablette, ou recevoir un fichier : jamais modale."""
        page = self._page()
        page.addStretch(1)
        self._lbl_dem_titre = self._libelle(page, gras=True)
        police = self._lbl_dem_titre.font()
        police.setPointSizeF(police.pointSizeF() * 1.3)
        self._lbl_dem_titre.setFont(police)
        self._lbl_dem_detail = self._libelle(page, selectionnable=True)
        self._coche_toujours = QCheckBox(i18n.tr('tc_toujours'))
        page.addWidget(self._coche_toujours,
                       0, Qt.AlignmentFlag.AlignHCenter)
        boutons = QHBoxLayout()
        page.addLayout(boutons)
        self._btn_non = self._bouton(boutons, i18n.tr('tc_refuser'),
                                     lambda: self._decider(False))
        self._btn_oui = self._bouton(boutons, i18n.tr('tc_accepter'),
                                     lambda: self._decider(True))
        self._btn_non.setMinimumHeight(44)
        self._btn_oui.setMinimumHeight(44)
        self._btn_oui.setStyleSheet(_STYLE_PRINCIPAL)
        page.addStretch(1)

    def _page_appareils(self):
        page = self._page()
        self._libelle(page, i18n.tr('tc_appareils_titre'), gras=True)
        self._zone_appareils = QScrollArea()
        self._zone_appareils.setWidgetResizable(True)
        self._zone_appareils.setFrameShape(QFrame.Shape.NoFrame)
        page.addWidget(self._zone_appareils, 1)
        self._bouton(page, i18n.tr('tc_retour'),
                     lambda: self._pages.setCurrentIndex(self._rang))

    def _page_leve(self):
        """Levé reçu sans projet ouvert : où le ranger, puis l'ouvrir."""
        page = self._page()
        page.addStretch(1)
        self._lbl_leve = self._titre(page)
        grille = QGridLayout()
        page.addLayout(grille)
        self._lbl_contenu = QLabel()
        self._lbl_contenu.setWordWrap(True)
        self._champ_dossier = QLineEdit(dossier_leves())
        self._champ_dossier.setReadOnly(True)
        changer = QPushButton(i18n.tr('tc_leve_changer'))
        changer.setAutoDefault(False)
        changer.clicked.connect(self._changer_dossier)
        grille.addWidget(QLabel(i18n.tr('tc_leve_contenu')), 0, 0)
        grille.addWidget(self._lbl_contenu, 0, 1, 1, 2)
        grille.addWidget(QLabel(i18n.tr('tc_leve_ranger')), 1, 0)
        grille.addWidget(self._champ_dossier, 1, 1)
        grille.addWidget(changer, 1, 2)
        grille.setColumnStretch(1, 1)
        boutons = QHBoxLayout()
        page.addLayout(boutons)
        non = self._bouton(boutons, i18n.tr('annuler'), self.reject)
        self._btn_leve = self._bouton(boutons, i18n.tr('tc_leve_ouvrir'),
                                      self._recevoir_et_ouvrir)
        non.setMinimumHeight(44)
        self._btn_leve.setMinimumHeight(44)
        self._btn_leve.setStyleSheet(_STYLE_PRINCIPAL)
        self._libelle(page, i18n.tr('tc_leve_reste'))
        page.addStretch(1)

    def _montrer_etape(self, rang):
        """Affiche la page `rang` et coche les étapes précédentes."""
        self._rang = rang
        if self._courante is None:      # une question reste à l'écran
            self._pages.setCurrentIndex(rang)
        for i, (etiquette, cle) in enumerate(zip(self._etapes, _ETAPES)):
            texte = i18n.tr(cle)
            if i < rang:
                etiquette.setText("✓ " + texte)
                style = "color: #2E7D32; border-style: solid; border-width: 0 0 4px 0; border-color: #2E7D32;"
            elif i == rang:
                etiquette.setText(f"{i + 1}  {texte}")
                style = ("color: #14456B; font-weight: bold;"
                         "border-style: solid; border-width: 0 0 4px 0; border-color: #14456B;")
            else:
                etiquette.setText(f"{i + 1}  {texte}")
                style = "color: #7A8795; border-style: solid; border-width: 0 0 4px 0; border-color: #D5DDE4;"
            etiquette.setStyleSheet(style + " padding: 6px 2px;")
        self._btn_fermer.setText(
            i18n.tr('tc_plus_tard' if rang == 2 else 'fermer'))

    def _basculer_aide(self):
        montrer = self._aide.isHidden()
        self._qr.setVisible(not montrer)    # écran de 720 px : l'aide prend sa place
        self._aide.setVisible(montrer)
        self.adjustSize()

    def _appeler_numero(self):
        """Numéro lu sur la tablette : c'est ce PC qui l'appelle."""
        if self._serveur is None:
            return
        from ..tools.transfert_appel import adresses_du_numero
        texte = self._numero.text().strip()
        cibles = adresses_du_numero(texte, [a for a, _c in self._adresses])
        lancees = [self._serveur.appeler(a, port) for a, port in cibles]
        self._lbl_connexion.setText(i18n.tr(
            'tc_numero_recherche' if any(lancees) else 'tc_numero_faux',
            numero=texte))

    # --- Tablettes appairées ---

    def _maj_lien_appareils(self):
        nombre = 0
        if self._registre is not None:
            try:
                nombre = len(self._registre.appareils())
            except OSError as e:
                errlog.ignored(e, "transfert_dialog._maj_lien_appareils")
        self._lien_appareils.setText(i18n.tr('tc_appareils_lien', n=nombre))
        self._lien_appareils.setVisible(nombre > 0)

    def _montrer_appareils(self):
        if self._courante is None:
            self._remplir_appareils()
            self._pages.setCurrentIndex(_PAGE_APPAREILS)

    def _remplir_appareils(self):
        contenu = QWidget()
        liste = QVBoxLayout(contenu)
        liste.setContentsMargins(0, 0, 0, 0)
        try:
            appareils = self._registre.appareils() if self._registre else []
        except OSError as e:
            errlog.ignored(e, "transfert_dialog._remplir_appareils")
            appareils = []
        if not appareils:
            self._libelle(liste, i18n.tr('tc_appareils_aucune'))
        for appareil in appareils:
            cadre = QFrame()
            cadre.setFrameShape(QFrame.Shape.StyledPanel)
            colonne = QVBoxLayout(cadre)
            self._libelle(colonne, appareil['nom'], centre=False, gras=True)
            ligne = QHBoxLayout()
            colonne.addLayout(ligne)
            coche = QCheckBox(i18n.tr('tc_sans_demander'))
            coche.setChecked(appareil['toujours'])
            coche.toggled.connect(
                lambda valeur, i=appareil['id']: self._sans_demander(i, valeur))
            ligne.addWidget(coche, 1)
            oublier = self._bouton(ligne, i18n.tr('tc_oublier'), lambda: None)
            oublier.clicked.connect(
                lambda _=False, i=appareil['id'], b=oublier: self._oublier(i, b))
            liste.addWidget(cadre)
        liste.addStretch(1)
        ancien = self._zone_appareils.takeWidget()
        if ancien is not None:      # on est peut-être dans le clic d'un bouton
            ancien.deleteLater()
        self._zone_appareils.setWidget(contenu)

    def _sans_demander(self, identifiant, valeur):
        try:
            self._registre.mettre_toujours(identifiant, valeur)
        except OSError as e:
            errlog.ignored(e, "transfert_dialog._sans_demander")

    def _oublier(self, identifiant, bouton):
        """Deux clics : pas de boîte modale dans une fenêtre qui peut se fermer."""
        if not bouton.property('confirmer'):
            bouton.setProperty('confirmer', True)
            bouton.setText(i18n.tr('tc_confirmer_oubli'))
            return
        try:
            if self._serveur is not None:
                self._serveur.oublier(identifiant)     # coupe aussi ses sessions
            else:
                self._registre.oublier(identifiant)
        except OSError as e:
            errlog.ignored(e, "transfert_dialog._oublier")
        self._maj_lien_appareils()
        self._remplir_appareils()

    # --- Questions posées par la tablette ---

    def _proposer(self):
        """Affiche la demande suivante, s'il n'y en a pas déjà une à l'écran."""
        if self._courante is not None or not self._demandes:
            return
        demande = self._courante = self._demandes.pop(0)
        appairage = demande.get('genre') == 'appairage'
        appareil = demande.get('appareil', '')
        if appairage:
            self._lbl_dem_titre.setText(
                i18n.tr('tc_appairer_titre', appareil=appareil))
            self._lbl_dem_detail.setText(i18n.tr('tc_appairer_detail'))
        else:
            self._lbl_dem_titre.setText(i18n.tr('tc_recevoir_titre'))
            self._lbl_dem_detail.setText(i18n.tr(
                'tc_recevoir_detail', appareil=appareil,
                nom=demande.get('nom', ''),
                taille=_taille(demande.get('taille', 0))))
        self._coche_toujours.setChecked(False)
        self._coche_toujours.setVisible(not appairage)
        self._btn_oui.setText(
            i18n.tr('tc_appairer' if appairage else 'tc_accepter'))
        self._pages.setCurrentIndex(_PAGE_DEMANDE)
        self.showNormal()
        self.raise_()
        self.activateWindow()
        QApplication.alert(self)

    def _clore_demande(self):
        self._courante = None
        self._pages.setCurrentIndex(self._rang)
        self._proposer()

    def _decider(self, accepte):
        demande = self._courante
        if demande is None or self._serveur is None:
            return
        toujours = accepte and self._coche_toujours.isChecked()
        if not self._serveur.repondre(demande.get('ident'), accepte, toujours):
            self._lbl_connexion.setText(i18n.tr('tc_demande_expiree'))
        elif not accepte:
            self._lbl_connexion.setText(i18n.tr(
                'tc_refuse', appareil=demande.get('appareil', '')))
        self._clore_demande()
        if toujours:
            self._maj_lien_appareils()

    # --- QR code ---

    def _adresses_choisies(self):
        choisie = self._choix.currentData() if self._choix else None
        if choisie:
            return [choisie]
        return [adresse for adresse, _carte in self._adresses][:3]

    def _dessiner_qr(self, *_args):
        """(Re)dessine le QR code ; le serveur n'est pas redémarré."""
        if self._serveur is None or not self._serveur.actif:
            return
        adresses = self._adresses_choisies()
        cartes = dict(self._adresses)
        self._lbl_adresses.setText("\n".join(
            f"{a}:{self._port}  ({cartes.get(a, '')})" for a in adresses))
        try:
            from ..tools import transfert_qr
            texte = self._serveur.uri(adresses)
            cote = len(transfert_qr.matrice(texte)) + 2 * _MARGE_QR
            image = transfert_qr.image(
                texte, module_px=max(3, _COTE_QR // cote), marge=_MARGE_QR)
            self._qr.setPixmap(QPixmap.fromImage(image))
        except Exception as e:
            errlog.ignored(e, "transfert_dialog._dessiner_qr")
            self._qr.clear()
            self._qr.setText(i18n.tr('tc_erreur_qr', erreur=e))

    # --- Évènements et temps restant ---

    def _sur_evenement(self, genre, info):
        """Reçoit, dans le fil de l'interface, les évènements du serveur."""
        if self._serveur is None:
            return
        if genre in ('ping', 'recu') and info.get('client'):
            # Tablette authentifiée : la prochaine fois, l'appeler d'office.
            QSettings().setValue(_CLE_TABLETTE, str(info['client']))
        if genre in ('ping', 'envoye', 'recu', 'demande', 'appaire'):
            # Toute requête acceptée relance le délai d'inactivité.
            self._fin = time.monotonic() + DUREE
            self._lbl_connexion.setText("✓ " + i18n.tr('tc_tablette_connectee'))
            self._lbl_erreur.hide()
        if (genre == 'demande' and self._reception
                and info.get('genre') == 'fichier'):
            # Fenêtre ouverte pour cela : la question vient après, avec le
            # contenu et le dossier de rangement.
            self._serveur.repondre(info.get('ident'), True)
        elif genre == 'demande':
            self._demandes.append(dict(info))
            self._proposer()
        elif genre == 'appaire':
            self._lbl_connexion.setText(i18n.tr(
                'tc_appairee', appareil=info.get('appareil', '')))
            self._maj_lien_appareils()
        elif genre == 'envoye':
            self._montrer_etape(1)
        elif genre == 'recu':
            chemin = info.get('chemin')
            if chemin and self._reception:
                self._montrer_leve(str(chemin))
            elif chemin:
                self._recu = str(chemin)
                nom = os.path.basename(self._recu)
                if info.get('appareil'):
                    nom += "\n" + i18n.tr('tc_de_appareil',
                                           appareil=info['appareil'])
                self._lbl_reception.setText(nom)
                self._lbl_reception.setToolTip(self._recu)
                self._montrer_etape(2)
        elif genre == 'erreur':
            detail = info.get('message') or info.get('erreur') or ", ".join(
                f"{k} : {v}" for k, v in info.items())
            self._lbl_erreur.setText(
                i18n.tr('tc_erreur_transfert', erreur=detail))
            self._lbl_erreur.show()
        elif genre == 'expire':
            self._expirer()
            return
        self._afficher_temps()

    def _tic(self):
        # Un autre .bet a été ouvert (ou « Enregistrer sous ») : ce chargement
        # n'émet aucun signal du projet QGIS, on le constate ici.
        if (_norm(chemin_bet_courant()) != _norm(self._projet_au_depart)
                and not (self._reception and self._recu)):
            self._plugin.iface.messageBar().pushMessage(
                i18n.tr('transfert_canatopo'), i18n.tr('tc_autre_projet'),
                level=Qgis.MessageLevel.Info, duration=8)
            self.close()
            return
        if self._serveur is None or not self._serveur.actif:
            self._expirer()
            return
        if (self._courante is not None and self._serveur.etat_demande(
                self._courante.get('ident')) != 'attente'):
            self._lbl_connexion.setText(i18n.tr('tc_demande_expiree'))
            self._clore_demande()
        self._afficher_temps()

    def _afficher_temps(self):
        if self._expire:
            return
        reste = max(0, int(round(self._fin - time.monotonic())))
        self._lbl_temps.setText(i18n.tr(
            'tc_temps_restant', temps="%d:%02d" % divmod(reste, 60)))

    def _expirer(self):
        """Serveur arrêté de lui-même : le QR code ne sert plus."""
        if self._expire:
            return
        self._expire = True
        if self._serveur is not None:
            self._serveur.arreter()
        self._demandes = []
        if self._courante is not None:
            self._clore_demande()
        self._qr.clear()
        self._qr.setText(i18n.tr('tc_expire'))
        self._lbl_temps.setText(i18n.tr('tc_expire'))
        if self._choix is not None:
            self._choix.setEnabled(False)

    # --- Levé reçu sans projet ouvert ---

    def _montrer_leve(self, chemin):
        self._recu = chemin
        self._lbl_leve.setText(i18n.tr(
            'tc_leve_recu', nom=os.path.splitext(os.path.basename(chemin))[0]))
        try:
            contenu = contenu_leve(chemin)
        except Exception as e:      # le .bet s'ouvrira peut-être quand même
            errlog.ignored(e, "transfert_dialog._montrer_leve")
            contenu = "?"
        self._lbl_contenu.setText(contenu)
        self._rang = _PAGE_LEVE
        if self._courante is None:
            self._pages.setCurrentIndex(_PAGE_LEVE)
        self._btn_fermer.hide()     # « Annuler » suffit
        self.showNormal()
        self.raise_()
        self.activateWindow()
        QApplication.alert(self)

    def _changer_dossier(self):
        dossier = QFileDialog.getExistingDirectory(
            self, i18n.tr('tc_leve_ranger'), self._champ_dossier.text())
        if dossier:
            self._champ_dossier.setText(os.path.normpath(dossier))

    def _recevoir_et_ouvrir(self):
        if not self._recu or not self._confirmer_remplacement(self._recu):
            return
        from ..tools.transfert_serveur import _enregistrer as ranger
        dossier = self._champ_dossier.text()
        try:
            with open(self._recu, 'rb') as fichier:
                chemin = ranger(dossier, os.path.basename(self._recu),
                                fichier.read())     # n'écrase jamais
        except OSError as e:
            self._lbl_erreur.setText(i18n.tr('tc_leve_echec', erreur=e))
            self._lbl_erreur.show()
            return
        QSettings().setValue(_CLE_DOSSIER, dossier)
        plugin = self._plugin       # la fenêtre se détruit en se fermant
        self.close()
        projet_bet.load_projet(plugin, plugin.iface, chemin)

    def _confirmer_remplacement(self, chemin):
        """Un projet CanaPlan a pu être ouvert entre-temps : demander."""
        if not _projet_ouvert():
            return True
        return self._confirmer_ouverture(chemin)

    # --- Relevé reçu ---

    def _ouvrir_releve(self):
        chemin = self._recu
        if not chemin or not self._confirmer_ouverture(chemin):
            return
        # La fenêtre se détruit en se fermant : garder ce qu'il faut avant.
        plugin = self._plugin
        self.close()
        projet_bet.load_projet(plugin, plugin.iface, chemin)

    def _confirmer_ouverture(self, chemin):
        boite = QMessageBox(self)
        boite.setIcon(QMessageBox.Icon.Warning)
        boite.setWindowTitle(i18n.tr('tc_ouvrir_releve'))
        boite.setTextFormat(Qt.TextFormat.PlainText)
        boite.setText(i18n.tr('tc_confirmer_ouverture',
                              nom=os.path.basename(chemin)))
        oui = boite.addButton(i18n.tr('ouvrir'),
                              QMessageBox.ButtonRole.AcceptRole)
        annuler = boite.addButton(QMessageBox.StandardButton.Cancel)
        annuler.setText(i18n.tr('annuler'))
        boite.setDefaultButton(annuler)
        boite.setEscapeButton(annuler)
        exec_dialog(boite)
        return boite.clickedButton() == oui

    # --- Arrêt ---

    def arreter(self):
        """Arrête la minuterie et le serveur. Peut être appelée plusieurs fois."""
        minuterie = getattr(self, '_minuterie', None)
        if minuterie is not None:
            minuterie.stop()
        serveur, self._serveur = self._serveur, None
        if serveur is not None:
            try:
                serveur.arreter()
            except Exception as e:
                errlog.ignored(e, "transfert_dialog.arreter")
        provisoire, self._provisoire = self._provisoire, None
        if provisoire:
            shutil.rmtree(provisoire, ignore_errors=True)

    def done(self, resultat):
        # Échap et le bouton « Fermer » passent ici sans closeEvent.
        self.arreter()
        super().done(resultat)

    def closeEvent(self, evenement):
        self.arreter()
        super().closeEvent(evenement)
