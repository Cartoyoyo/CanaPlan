# gui/transfert_dialog.py
"""Fenêtre « Transfert CanaTopo » : la tablette lit un QR code, télécharge le
projet .bet par le Wi-Fi, puis le renvoie après le terrain.

La fenêtre est volontairement NON modale. Le serveur (tools/transfert_serveur)
travaille dans un fil secondaire : ses évènements passent par un signal Qt en
file d'attente, et ce fil ne touche à aucun objet QGIS ni à aucun widget.
"""
import os
import re
import time
import zipfile
from datetime import datetime

from qgis.core import Qgis, QgsProject
from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QPixmap
from qgis.PyQt.QtNetwork import QAbstractSocket, QNetworkInterface
from qgis.PyQt.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFrame, QLabel, QMessageBox,
    QHBoxLayout, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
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


def ouvrir(plugin):
    """Prépare le projet, démarre le serveur et rend la fenêtre (ou None)."""
    parent = plugin.iface.mainWindow()
    chemin = preparer_fichier(plugin)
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
    serveur = None
    try:
        serveur = ServeurTransfert(chemin, os.path.dirname(chemin),
                                   sur_evenement=relais.signaler, duree=DUREE,
                                   hote=[a for a, _carte in adresses])
        infos = serveur.demarrer()
        dlg = TransfertDialog(plugin, serveur, relais, chemin, infos,
                              adresses, parent)
    except Exception as e:     # dont ErreurTransfert (pas de chiffrement…)
        if serveur is not None:
            serveur.arreter()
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
                 parent=None):
        super().__init__(parent)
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

    def _page_scanner(self):
        page = self._page()
        nom = self._libelle(page, os.path.basename(self._chemin),
                            selectionnable=True, gras=True)
        nom.setToolTip(self._chemin)
        self._libelle(page, i18n.tr('tc_version_enregistree',
                                    date=_date_fichier(self._chemin)))
        self._qr = QLabel()
        self._qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr.setMinimumHeight(_COTE_QR)
        page.addWidget(self._qr)
        self._libelle(page, i18n.tr('tc_invite'), gras=True)
        self._lbl_connexion = self._libelle(
            page, i18n.tr('tc_attente_tablette'))
        self._lbl_temps = self._libelle(page)
        self._bouton(page, i18n.tr('tc_aide_lien'), self._basculer_aide,
                     lien=True)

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
        self._btn_ouvrir.setStyleSheet(
            "background: #14456B; color: white; font-weight: bold;"
            "border-radius: 6px;")
        self._libelle(page, i18n.tr('tc_ouvrir_detail'))
        page.addStretch(1)

    def _montrer_etape(self, rang):
        """Affiche la page `rang` et coche les étapes précédentes."""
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
        self._aide.setVisible(not self._aide.isVisible())
        self.adjustSize()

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
        if genre in ('ping', 'envoye', 'recu'):
            # Toute requête acceptée relance le délai d'inactivité.
            self._fin = time.monotonic() + DUREE
            self._lbl_connexion.setText("✓ " + i18n.tr('tc_tablette_connectee'))
            self._lbl_erreur.hide()
        if genre == 'envoye':
            self._montrer_etape(1)
        elif genre == 'recu':
            chemin = info.get('chemin')
            if chemin:
                self._recu = str(chemin)
                self._lbl_reception.setText(os.path.basename(self._recu))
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
        if _norm(chemin_bet_courant()) != _norm(self._chemin):
            self._plugin.iface.messageBar().pushMessage(
                i18n.tr('transfert_canatopo'), i18n.tr('tc_autre_projet'),
                level=Qgis.MessageLevel.Info, duration=8)
            self.close()
            return
        if self._serveur is None or not self._serveur.actif:
            self._expirer()
            return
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
        self._qr.clear()
        self._qr.setText(i18n.tr('tc_expire'))
        self._lbl_temps.setText(i18n.tr('tc_expire'))
        if self._choix is not None:
            self._choix.setEnabled(False)

    # --- Relevé reçu ---

    def _ouvrir_releve(self):
        chemin = self._recu
        if not chemin:
            return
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
        if boite.clickedButton() != oui:
            return
        # La fenêtre se détruit en se fermant : garder ce qu'il faut avant.
        plugin = self._plugin
        self.close()
        projet_bet.load_projet(plugin, plugin.iface, chemin)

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

    def done(self, resultat):
        # Échap et le bouton « Fermer » passent ici sans closeEvent.
        self.arreter()
        super().done(resultat)

    def closeEvent(self, evenement):
        self.arreter()
        super().closeEvent(evenement)
