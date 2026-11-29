# tools/transfert_serveur.py
"""Serveur du transfert CanaPlan <-> CanaTopo (protocole 1).

Petit serveur HTTP sur le réseau local : la tablette télécharge UN fichier
``.bet`` puis le renvoie après le terrain. Tout contenu est chiffré
(voir ``transfert_crypto``) ; la clé ne circule que par le QR code.

Aucun import QGIS ni Qt. Les fils du serveur ne touchent à rien d'autre que
le dossier de réception ; ils préviennent l'appelant par
``sur_evenement(type, info)``, appelée depuis un fil secondaire :

    'ping'    {'client'}
    'envoye'  {'client', 'nom', 'taille'}
    'recu'    {'client', 'chemin', 'nom', 'taille'}
    'erreur'  {'client', 'code', 'message'}
    'expire'  {}

Une interface Qt doit relayer ces appels par un signal (connexion en file
d'attente, jamais bloquante).
"""

import base64
import hmac
import io
import ipaddress
import json
import os
import secrets
import selectors
import socket
import socketserver
import threading
import time
import unicodedata
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from . import transfert_crypto
except ImportError:                     # module chargé seul (essais)
    import transfert_crypto

TAILLE_MAX = 100 * 1024 * 1024          # corps du POST : 100 Mo
DELAI_SOCKET = 15.0                     # silence toléré, et durée des en-têtes
DELAI_TRANSFERT = 600.0                 # durée totale d'un envoi de contenu
CONNEXIONS_MAX = 16
_ENTETE_JSON_MAX = 64 * 1024
_MORCEAU = 64 * 1024
_PAS = 0.1                              # réactivité à l'arrêt, en secondes


class ErreurTransfert(Exception):
    """Transfert impossible (message en français, affichable)."""


class _Arret(Exception):
    """Le serveur s'arrête : abandonner la connexion sans rien répondre."""


class _Refus(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# ── Adresses ─────────────────────────────────────────────────────────────────

_RESEAUX_PRIVES = tuple(ipaddress.ip_network(r) for r in
                        ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"))


def adresses_valides(candidates):
    """Garde les IPv4 privées (192.168 puis 10 puis 172.16-31), 3 au plus."""
    trouvees = []
    for candidate in candidates or []:
        if not isinstance(candidate, str):
            continue
        try:
            adresse = ipaddress.IPv4Address(candidate.strip())
        except ValueError:
            continue
        for rang, reseau in enumerate(_RESEAUX_PRIVES):
            if adresse in reseau:
                if all(str(adresse) != a for _, a in trouvees):
                    trouvees.append((rang, str(adresse)))
                break
    trouvees.sort(key=lambda couple: couple[0])     # tri stable
    return [adresse for _, adresse in trouvees[:3]]


# ── Noms et écriture des fichiers reçus ──────────────────────────────────────

_INTERDITS = frozenset('<>:"/\\|?*')
_RESERVES = frozenset(
    ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$"]
    + [p + c for p in ("COM", "LPT") for c in "0123456789¹²³"])
_NOM_DEFAUT = "retour_terrain"
_RADICAL_MAX_CAR = 120
_RADICAL_MAX_OCTETS = 200


def _nom_propre(nom):
    """Nom de fichier seul, sûr sous Windows et Unix, terminé par « .bet »."""
    nom = str(nom).replace("\\", "/").rsplit("/", 1)[-1]
    # Catégories « C » : contrôles, marques d'inversion de texte, surrogates.
    nom = "".join(c for c in nom
                  if c not in _INTERDITS
                  and not unicodedata.category(c).startswith("C"))
    nom = nom.strip().rstrip(". ")
    radical = nom[:-4] if nom.lower().endswith(".bet") else nom
    radical = radical.lstrip(". ")[:_RADICAL_MAX_CAR]
    while len(radical.encode("utf-8")) > _RADICAL_MAX_OCTETS:
        radical = radical[:-1]
    radical = radical.rstrip(". ")
    if not radical:
        radical = _NOM_DEFAUT
    if radical.split(".", 1)[0].rstrip(" ").upper() in _RESERVES:
        radical = "_" + radical
    return radical + ".bet"


def _enregistrer(dossier, nom, octets):
    """Écrit sans jamais écraser ; renvoie le chemin créé."""
    radical, extension = os.path.splitext(nom)
    for numero in range(1, 10000):
        final = nom if numero == 1 else "%s (%d)%s" % (radical, numero,
                                                       extension)
        chemin = os.path.join(dossier, final)
        try:
            fichier = open(chemin, "xb")
        except FileExistsError:
            continue
        except PermissionError:
            if os.path.isdir(chemin):   # un dossier porte déjà ce nom
                continue
            raise
        try:
            with fichier:
                fichier.write(octets)
        except BaseException:
            try:
                os.remove(chemin)       # pas de fichier à moitié écrit
            except OSError:
                pass
            raise
        return chemin
    raise OSError("Trop de fichiers portant ce nom.")


def _lire_retour(clair):
    """Découpe le corps déchiffré du POST : (nom demandé, octets du .bet)."""
    if len(clair) < 4:
        raise _Refus(400, "Contenu reçu incomplet.")
    longueur = int.from_bytes(clair[:4], "big")
    if longueur > _ENTETE_JSON_MAX or 4 + longueur > len(clair):
        raise _Refus(400, "Contenu reçu incohérent.")
    try:
        entete = json.loads(clair[4:4 + longueur].decode("utf-8"))
        nom = entete["nom"]
        if not isinstance(nom, str):
            raise TypeError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise _Refus(400, "Description du fichier reçu illisible.") from None
    return nom, clair[4 + longueur:]


def _controler_bet(octets):
    try:
        with zipfile.ZipFile(io.BytesIO(octets)) as archive:
            valide = "metadata.json" in archive.namelist()
    except Exception:       # zipfile lève des types variés sur un ZIP abîmé
        valide = False
    if not valide:
        raise _Refus(422, "Le fichier reçu n'est pas un projet .bet.")


# ── Entrées-sorties interruptibles ───────────────────────────────────────────

class _Canal(io.RawIOBase):
    """Socket non bloquante : délai de silence, échéance totale, arrêt rapide."""

    def __init__(self, prise, arret, silence):
        super().__init__()
        prise.setblocking(False)
        self._prise = prise
        self._arret = arret
        self.silence = silence
        self.echeance = time.monotonic() + silence
        self._selecteur = selectors.DefaultSelector()
        self._selecteur.register(prise, selectors.EVENT_READ)

    def readable(self):
        return True

    def writable(self):
        return True

    def _attendre(self, evenement):
        self._selecteur.modify(self._prise, evenement)
        limite = min(time.monotonic() + self.silence, self.echeance)
        while True:
            if self._arret.is_set():
                raise _Arret()
            reste = limite - time.monotonic()
            if reste <= 0:
                raise TimeoutError("délai dépassé")
            if self._selecteur.select(min(_PAS, reste)):
                return

    def readinto(self, tampon):
        while True:
            self._attendre(selectors.EVENT_READ)
            try:
                return self._prise.recv_into(tampon)
            except BlockingIOError:
                continue

    def write(self, donnees):
        vue = memoryview(donnees).cast("B")
        envoye = 0
        while envoye < len(vue):
            self._attendre(selectors.EVENT_WRITE)
            try:
                envoye += self._prise.send(vue[envoye:envoye + _MORCEAU])
            except BlockingIOError:
                continue
        return envoye

    def close(self):
        if not self.closed:
            self._selecteur.close()
        super().close()


# ── Requêtes ─────────────────────────────────────────────────────────────────

class _Requete(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    default_request_version = "HTTP/1.0"

    def setup(self):
        self.connection = self.request
        self.canal = _Canal(self.request, self.server.arret,
                            self.server.silence)
        self.rfile = io.BufferedReader(self.canal, _MORCEAU)
        self.wfile = self.canal
        self._a_vider = False

    def handle(self):
        self.close_connection = True
        try:
            self.handle_one_request()       # une requête par connexion
            if self._a_vider:
                self._vider()
        except (_Arret, OSError):
            pass

    def finish(self):
        self.rfile.close()

    # Aucun journal : ni stderr (absent sous pythonw), ni jeton dans un texte.
    def log_message(self, *_arguments):
        pass

    def __getattr__(self, nom):
        # Toute méthode, connue ou non, passe par le même contrôle : 404 si le
        # chemin ou le jeton est faux, sinon 405 si la méthode ne convient pas.
        if nom.startswith("do_"):
            return self._traiter
        raise AttributeError(nom)

    def handle_expect_100(self):
        return True         # « 100 Continue » seulement après les contrôles

    def send_error(self, code, message=None, explain=None):
        """Erreurs d'analyse de http.server : réponse vide, comme les autres."""
        self.request_version = "HTTP/1.1"
        self._repondre(int(code))

    def _repondre(self, code, corps=b""):
        lignes = ["HTTP/1.1 %d %s" % (code, self.responses.get(code, ("",))[0])]
        if code == 200:
            lignes.append("Content-Type: application/octet-stream")
        else:
            self._a_vider = True
        if code == 405:
            lignes.append("Allow: %s" % getattr(self, "_permise", "GET"))
        lignes += ["Content-Length: %d" % len(corps),
                   "Cache-Control: no-store",
                   "Connection: close", "", ""]
        self.close_connection = True
        self.canal.echeance = time.monotonic() + self.server.transfert
        self.canal.write("\r\n".join(lignes).encode("ascii"))
        if corps and self.command != "HEAD":
            self.canal.write(corps)

    def _vider(self):
        """Après un refus : lire le reste, sinon Windows coupe avant la lecture
        de la réponse par le client."""
        self.request.shutdown(socket.SHUT_WR)
        self.canal.silence = min(1.0, self.server.silence)
        self.canal.echeance = time.monotonic() + min(5.0, self.server.silence)
        while self.rfile.read1(_MORCEAU):
            pass

    def _route(self):
        morceaux = self.path.split("/")
        if len(morceaux) != 4 or morceaux[0] or morceaux[1] != "t":
            return None
        jeton_ok = hmac.compare_digest(
            morceaux[2].encode("utf-8", "replace"),
            self.server.jeton.encode("ascii"))
        if not jeton_ok or morceaux[3] not in ("ping", "bet", "retour"):
            return None
        return morceaux[3]

    def _traiter(self):
        action = self._route()
        if action is None:
            self._repondre(404)
            return
        self._permise = "POST" if action == "retour" else "GET"
        if self.command != self._permise:
            self._repondre(405)
            return

        serveur = self.server.proprietaire
        etat = self.server.etat
        client = self.client_address[0]
        etat.commencer()
        accepte = False
        evenement = None
        try:
            try:
                if action == "retour":
                    corps, info = self._recevoir()
                    # Le fichier est enregistré : prévenir même si la réponse
                    # ne part pas, mais seulement APRÈS l'avoir tentée (la
                    # fenêtre peut arrêter le serveur dès qu'elle est prévenue).
                    accepte = True
                    evenement = ("recu", info, True)
                    self._repondre(200, corps)
                else:
                    if action == "ping":
                        clair = etat.ping
                        evenement_ok = ("ping", {}, False)
                        usage = "ping"
                    else:
                        clair = etat.contenu
                        evenement_ok = ("envoye", {
                            "nom": etat.nom,
                            "taille": len(etat.contenu)}, False)
                        usage = "bet"
                    self._repondre(200, etat.sceller(clair, usage))
                    accepte = True
                    evenement = evenement_ok
            except _Refus as refus:
                evenement = ("erreur", {"code": refus.code,
                                        "message": refus.message}, False)
                self._repondre(refus.code)
            except _Arret:
                raise
            except OSError:
                if not accepte:
                    evenement = ("erreur", {
                        "code": 0,
                        "message": "Transfert interrompu "
                                   "(connexion perdue ou trop lente)."}, False)
                raise
            except Exception:       # imprévu (mémoire, chiffrement...)
                evenement = ("erreur", {
                    "code": 500,
                    "message": "Erreur interne pendant le transfert."}, False)
                self._repondre(500)
        finally:
            etat.terminer(accepte)
            if evenement is not None:
                genre, info, meme_arrete = evenement
                info["client"] = client
                serveur._signaler(genre, info, self.server.arret, meme_arrete)

    def _longueur(self):
        valeurs = self.headers.get_all("Content-Length") or []
        if not valeurs or self.headers.get("Transfer-Encoding"):
            raise _Refus(411, "Envoi sans longueur annoncée.")
        texte = valeurs[0].strip()
        if (len({v.strip() for v in valeurs}) != 1 or not texte.isascii()
                or not texte.isdigit()):
            raise _Refus(400, "Longueur annoncée invalide.")
        if len(texte) > 12 or int(texte) > TAILLE_MAX:
            raise _Refus(413, "Fichier trop gros (100 Mo au plus).")
        return int(texte)

    def _recevoir(self):
        """Valide et enregistre le POST ; renvoie (réponse scellée, info)."""
        etat = self.server.etat
        longueur = self._longueur()
        self.canal.echeance = time.monotonic() + self.server.transfert
        if (self.headers.get("Expect", "").lower() == "100-continue"
                and self.request_version >= "HTTP/1.1"):
            self.canal.write(b"HTTP/1.1 100 Continue\r\n\r\n")
        enveloppe = bytearray(longueur)
        vue = memoryview(enveloppe)
        recu = 0
        while recu < longueur:
            n = self.rfile.readinto1(vue[recu:])
            if not n:
                raise _Refus(400, "Envoi interrompu avant la fin.")
            recu += n
        try:
            nonce, clair = etat.ouvrir(enveloppe, "retour")
        except transfert_crypto.ErreurCrypto:
            raise _Refus(400, "Envoi illisible (ancien QR code ?).") from None
        del vue, enveloppe
        if not etat.reserver(nonce):
            raise _Refus(409, "Cet envoi a déjà été reçu.")
        garde = False
        try:
            demande, octets = _lire_retour(clair)
            _controler_bet(octets)
            if self.server.arret.is_set():
                raise _Arret()
            try:
                chemin = _enregistrer(etat.dossier, _nom_propre(demande),
                                      octets)
            except (OSError, ValueError):
                raise _Refus(500, "Impossible d'enregistrer le fichier dans "
                                  "le dossier de réception.") from None
            garde = True
        finally:
            if not garde:
                etat.liberer(nonce)
        nom = os.path.basename(chemin)
        reponse = json.dumps({"ok": True, "nom": nom},
                             ensure_ascii=False).encode("utf-8")
        info = {"chemin": chemin, "nom": nom, "taille": len(octets)}
        return etat.sceller(reponse, "recu"), info


# ── Serveur ──────────────────────────────────────────────────────────────────

class _Etat:
    """Données d'une session : secrets, fichier servi, activité."""

    def __init__(self, nom, contenu, dossier):
        self.nom = nom
        self.contenu = contenu
        self.dossier = dossier
        self.cle = secrets.token_bytes(32)
        self.jeton = _b64(secrets.token_bytes(16))
        self.ping = json.dumps(
            {"app": "CanaPlan", "v": 1, "nom": nom, "taille": len(contenu),
             "retour": True}, ensure_ascii=False).encode("utf-8")
        self._verrou = threading.Lock()
        self._nonces = set()
        self._en_cours = 0
        self._dernier = time.monotonic()

    def _aad(self, usage):
        return ("canatopo/1/%s/%s" % (self.jeton, usage)).encode("utf-8")

    def sceller(self, clair, usage):
        return transfert_crypto.sceller(self.cle, clair, self._aad(usage))

    def ouvrir(self, enveloppe, usage):
        return transfert_crypto.ouvrir(self.cle, enveloppe, self._aad(usage))

    def reserver(self, nonce):
        with self._verrou:
            if nonce in self._nonces:
                return False
            self._nonces.add(nonce)
            return True

    def liberer(self, nonce):
        with self._verrou:
            self._nonces.discard(nonce)

    def commencer(self):
        with self._verrou:
            self._en_cours += 1

    def terminer(self, accepte):
        with self._verrou:
            self._en_cours -= 1
            if accepte:
                self._dernier = time.monotonic()

    def inactif_depuis(self, duree):
        """Vrai si rien n'est en cours et rien d'accepté depuis « duree » s."""
        with self._verrou:
            return (not self._en_cours
                    and time.monotonic() - self._dernier >= duree)


class _Http(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False     # sous Windows, permettrait le vol du port

    def __init__(self, adresse, proprietaire, etat, silence, transfert,
                 commun=None):
        self.proprietaire = proprietaire
        self.etat = etat
        self.jeton = etat.jeton
        self.silence = silence
        self.transfert = transfert
        # « commun » : premier serveur de la session ; arrêt et fils partagés.
        self.arret = commun.arret if commun else threading.Event()
        self.fils = commun.fils if commun else set()
        self.verrou_fils = (commun.verrou_fils if commun
                            else threading.Lock())
        super().__init__(adresse, _Requete)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET,
                                   socket.SO_EXCLUSIVEADDRUSE, 1)
        # Sans le getfqdn() de HTTPServer, qui peut bloquer plusieurs secondes.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request, client_address):
        # Fils suivis ici pour pouvoir tous les attendre à l'arrêt.
        with self.verrou_fils:
            if len(self.fils) >= CONNEXIONS_MAX or self.arret.is_set():
                self.shutdown_request(request)
                return
            fil = threading.Thread(
                target=self._servir, args=(request, client_address),
                name="CanaPlan-transfert-client", daemon=True)
            self.fils.add(fil)
            try:
                fil.start()
            except RuntimeError:
                self.fils.discard(fil)
                self.shutdown_request(request)

    def _servir(self, request, client_address):
        try:
            self.process_request_thread(request, client_address)
        finally:
            with self.verrou_fils:
                self.fils.discard(threading.current_thread())

    def handle_error(self, request, client_address):
        pass                        # jamais de trace sur stderr


def _adresses_ecoute(hotes):
    """Adresses d'écoute : locales ou privées uniquement, jamais « toutes »."""
    if isinstance(hotes, str):
        hotes = [hotes]
    resultat = []
    for texte in hotes:
        try:
            adresse = ipaddress.IPv4Address(texte)
        except (ValueError, TypeError):
            raise ErreurTransfert("Adresse IPv4 invalide.") from None
        if adresse.is_unspecified or not (adresse.is_private
                                          or adresse.is_loopback):
            raise ErreurTransfert(
                "Adresse d'écoute refusée : réseau local uniquement.")
        if str(adresse) not in resultat:
            resultat.append(str(adresse))
    if not resultat:
        raise ErreurTransfert(
            "Aucune adresse de réseau local : le PC est-il connecté "
            "au Wi-Fi ?")
    return resultat


def _ouvrir_serveurs(hotes, *args):
    """Un serveur par adresse, tous sur le même port."""
    erreur = None
    for _essai in range(10):    # le port choisi peut être pris ailleurs
        serveurs = []
        try:
            for hote in hotes:
                port = serveurs[0].server_port if serveurs else 0
                serveurs.append(_Http(
                    (hote, port), *args,
                    commun=serveurs[0] if serveurs else None))
            return serveurs
        except OSError as exc:
            erreur = exc
            for serveur in serveurs:
                serveur.server_close()
    raise erreur


def _b64(octets):
    return base64.urlsafe_b64encode(octets).rstrip(b"=").decode("ascii")


class ServeurTransfert:
    """Sert un fichier .bet et reçoit le retour de la tablette.

    ``hote`` : adresse ou liste d'adresses du réseau local sur lesquelles
    écouter (par défaut, ce PC seul). ``delai_socket`` et ``delai_transfert``
    sont facultatifs (utiles aux essais) ; ``duree`` est le délai
    d'inactivité avant arrêt.
    """

    def __init__(self, chemin_bet, dossier_reception, sur_evenement=None,
                 duree=600, *, hote="127.0.0.1", delai_socket=DELAI_SOCKET,
                 delai_transfert=DELAI_TRANSFERT):
        self._chemin = os.path.abspath(chemin_bet)
        self._dossier = os.path.abspath(dossier_reception)
        self._sur_evenement = sur_evenement
        self._duree = duree
        self._hote = hote
        self._silence = delai_socket
        self._transfert = delai_transfert
        self._http = None
        self._fil = None
        self._infos = None
        self._verrou = threading.RLock()

    @property
    def actif(self):
        http = self._http
        return http is not None and not http.arret.is_set()

    def demarrer(self):
        """Démarre le serveur ; renvoie {'port', 'jeton', 'cle'}."""
        with self._verrou:
            if self.actif:
                raise ErreurTransfert("Le transfert est déjà démarré.")
            try:
                transfert_crypto.moteur()
            except transfert_crypto.ErreurCrypto as erreur:
                raise ErreurTransfert(str(erreur)) from None
            try:
                with open(self._chemin, "rb") as fichier:
                    contenu = fichier.read()
            except OSError as erreur:
                raise ErreurTransfert(
                    "Impossible de lire le projet : %s" % erreur) from None
            try:
                os.makedirs(self._dossier, exist_ok=True)
            except OSError as erreur:
                raise ErreurTransfert(
                    "Dossier de réception inutilisable : %s" % erreur
                ) from None
            etat = _Etat(os.path.basename(self._chemin), contenu,
                         self._dossier)
            hotes = _adresses_ecoute(self._hote)
            try:
                serveurs = _ouvrir_serveurs(hotes, self, etat, self._silence,
                                            self._transfert)
            except OSError as erreur:
                raise ErreurTransfert(
                    "Impossible d'ouvrir le serveur local : %s" % erreur
                ) from None
            http = serveurs[0]
            fils = []
            for rang, serveur in enumerate(serveurs):
                serveur.timeout = _PAS
                fils.append(threading.Thread(
                    target=self._boucle, args=(serveur, rang == 0),
                    name="CanaPlan-transfert", daemon=True))
            try:
                for fil in fils:
                    fil.start()
            except RuntimeError as erreur:
                http.arret.set()
                for serveur in serveurs:
                    serveur.server_close()
                raise ErreurTransfert(str(erreur)) from None
            self._http, self._fil = http, fils
            self._infos = {"port": http.server_port, "jeton": etat.jeton,
                           "cle": _b64(etat.cle)}
            return dict(self._infos)

    def uri(self, adresses):
        """Chaîne du QR code. Les adresses sont prises telles quelles (filtrer
        auparavant avec adresses_valides) ; les 3 premières sont gardées."""
        if not self.actif:
            raise ErreurTransfert("Le transfert n'est pas démarré.")
        if isinstance(adresses, str):
            adresses = [adresses]
        try:
            hotes = [str(ipaddress.IPv4Address(a)) for a in adresses][:3]
        except (ValueError, TypeError):
            raise ErreurTransfert("Adresse IPv4 invalide.") from None
        if not hotes:
            raise ErreurTransfert(
                "Aucune adresse de réseau local : le PC est-il connecté "
                "au Wi-Fi ?")
        return "canatopo://t?v=1&h=%s&p=%d&t=%s&k=%s" % (
            ",".join(hotes), self._infos["port"], self._infos["jeton"],
            self._infos["cle"])

    def arreter(self):
        """Arrête tout et attend les fils. Peut être appelée plusieurs fois,
        y compris depuis sur_evenement."""
        with self._verrou:
            http, fil = self._http, self._fil
        if http is None:
            return
        http.arret.set()
        moi = threading.current_thread()
        limite = time.monotonic() + 5.0
        for ecoute in fil or []:
            if ecoute is not moi:
                ecoute.join(max(0.0, limite - time.monotonic()))
        with http.verrou_fils:
            clients = list(http.fils)
        for client in clients:
            if client is not moi:
                client.join(max(0.0, limite - time.monotonic()))

    def _boucle(self, http, surveille):
        """Écoute une adresse ; seul le premier fil surveille l'inactivité."""
        expire = False
        try:
            while not http.arret.is_set():
                http.handle_request()       # rend la main au bout de _PAS
                if surveille and http.etat.inactif_depuis(self._duree):
                    expire = not http.arret.is_set()
                    break
        except (OSError, ValueError):
            pass
        finally:
            http.arret.set()        # une écoute qui s'arrête arrête les autres
            http.server_close()
        if expire:
            self._signaler("expire", {}, http.arret, True)

    def _signaler(self, genre, info, arret, meme_arrete):
        # Après l'arrêt, seuls « recu » (le fichier existe) et « expire »
        # sont encore signalés.
        if self._sur_evenement is None or (arret.is_set() and not meme_arrete):
            return
        try:
            self._sur_evenement(genre, info)
        except Exception:       # nosec B110 - l'interface ne doit pas
            pass                # faire tomber le transfert
