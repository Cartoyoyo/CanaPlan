# tools/transfert_appairage.py
"""Protocole 2 du transfert CanaPlan <-> CanaTopo : appairage « sans scanner ».

Voir docs/transfert.md (CanaTopo). Aucun import QGIS ni Qt.

* ``Registre``  : tablettes appairées, dans un fichier du profil utilisateur
  (jamais dans le projet ni le .bet) ;
* ``Appairage`` : sessions, demandes (appairer, recevoir un fichier) et
  décisions de l'utilisateur, pour UNE fenêtre de transfert. Appelée depuis
  les fils du serveur ; ``repondre`` et ``oublier`` depuis l'interface.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
import unicodedata

try:
    from . import transfert_crypto
except ImportError:                     # module chargé seul (essais)
    import transfert_crypto

MAGIE2 = b"CTT2"
ATTENTE_DECISION = 120.0        # temps laissé à l'utilisateur, en secondes
OFFRE_ACCEPTEE = 600.0          # temps pour envoyer un fichier accepté
SESSION_PENDANTE = 60.0         # session ouverte mais pas encore authentifiée
PENDANTES_MAX = 16
SESSIONS_MAX = 8
DEMANDES_APPAIRAGE_MAX = 3      # par fenêtre : pas de rafale de demandes
_NUMEROS_MAX = 20000
_B64 = re.compile(r"[A-Za-z0-9_-]+\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class Refus(Exception):
    """Requête refusée : code HTTP et message (pour la fenêtre du PC)."""

    def __init__(self, code, message=""):
        super().__init__(message)
        self.code = code
        self.message = message


# ── Encodage, dérivation, enveloppes ─────────────────────────────────────────

def b64(octets):
    return base64.urlsafe_b64encode(octets).rstrip(b"=").decode("ascii")


def deb64(texte, longueur):
    """Base64url sans « = » de la longueur voulue ; sinon ValueError."""
    if not isinstance(texte, str) or not _B64.match(texte):
        raise ValueError("base64url attendu")
    octets = base64.urlsafe_b64decode(texte + "=" * (-len(texte) % 4))
    if len(octets) != longueur:
        raise ValueError("longueur inattendue")
    return octets


def hkdf(ikm, sel, info, longueur):
    """HKDF-SHA256 (RFC 5869)."""
    prk = hmac.new(sel, ikm, hashlib.sha256).digest()
    sortie, bloc, rang = b"", b"", 1
    while len(sortie) < longueur:
        bloc = hmac.new(prk, bloc + info + bytes([rang]), hashlib.sha256).digest()
        sortie += bloc
        rang += 1
    return sortie[:longueur]


def deriver(cle, nt, np, id_pc, id_tablette, session):
    """(clé tablette → PC, clé PC → tablette)."""
    info = ("canatopo/2|%s|%s|%s" % (id_pc, id_tablette, session)).encode("ascii")
    okm = hkdf(cle, nt + np, info, 64)
    return okm[:32], okm[32:]


def _aad(session, sens, numero, action):
    return ("canatopo/2/%s/%s/%d/%s" % (session, sens, numero, action)).encode("ascii")


def sceller2(cle, session, sens, numero, action, clair, nonce=None):
    """Enveloppe CTT2 ; « nonce » n'est imposé que par les vecteurs d'essai."""
    nonce = nonce or secrets.token_bytes(transfert_crypto.TAILLE_NONCE)
    chiffre = transfert_crypto.chiffrer(cle, nonce, clair,
                                        _aad(session, sens, numero, action))
    return b"".join((MAGIE2, numero.to_bytes(4, "big"), nonce, chiffre))


def ouvrir2(cle, session, sens, action, enveloppe):
    """(numéro, clair) ; ErreurCrypto si illisible."""
    debut = 8 + transfert_crypto.TAILLE_NONCE
    if (len(enveloppe) < debut + transfert_crypto.TAILLE_ETIQUETTE
            or bytes(enveloppe[:4]) != MAGIE2):
        raise transfert_crypto.ErreurCrypto("Enveloppe illisible.")
    vue = memoryview(enveloppe)
    numero = int.from_bytes(vue[4:8], "big")
    return numero, transfert_crypto.dechiffrer(
        cle, bytes(vue[8:debut]), vue[debut:], _aad(session, sens, numero, action))


def nom_appareil(nom):
    """Nom d'appareil affichable : sans contrôles, 40 caractères au plus."""
    nom = "".join(c for c in str(nom or "")
                  if not unicodedata.category(c).startswith("C")).strip()
    return nom[:40] or "Tablette"


# ── Registre des tablettes appairées ─────────────────────────────────────────

class Registre:
    """Fichier JSON du profil : identité du PC et tablettes appairées.

    Relu à chaque opération (une autre fenêtre ou un autre QGIS peut l'avoir
    changé) ; écrit par remplacement atomique.
    """

    def __init__(self, chemin, nom=None):
        self.chemin = os.path.abspath(chemin)
        self._verrou = threading.RLock()
        self._nom = nom_appareil(nom or socket.gethostname() or "PC")
        with self._verrou:
            donnees = self._lire()
            self._id = donnees["id"]

    @property
    def id_pc(self):
        return self._id

    @property
    def nom_pc(self):
        return self._nom

    def _vierge(self):
        return {"id": getattr(self, "_id", None) or b64(secrets.token_bytes(16)),
                "appareils": {}}

    def _lire(self):
        try:
            with open(self.chemin, "r", encoding="utf-8") as fichier:
                donnees = json.load(fichier)
            deb64(donnees["id"], 16)
            if not isinstance(donnees["appareils"], dict):
                raise ValueError("appareils")
            return donnees
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            try:    # fichier abîmé : gardé de côté, jamais écrasé sans trace
                os.replace(self.chemin, self.chemin + ".abime")
            except OSError:
                pass
        donnees = self._vierge()
        self._ecrire(donnees)
        return donnees

    def _ecrire(self, donnees):
        os.makedirs(os.path.dirname(self.chemin), exist_ok=True)
        temporaire = "%s.%s.tmp" % (self.chemin, secrets.token_hex(4))
        descripteur = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                              0o600)
        try:
            with os.fdopen(descripteur, "w", encoding="utf-8") as fichier:
                json.dump(donnees, fichier, ensure_ascii=False, indent=1)
            os.replace(temporaire, self.chemin)
        finally:
            if os.path.exists(temporaire):
                os.remove(temporaire)

    def appareils(self):
        """Liste sans les clés, la plus récemment vue d'abord."""
        with self._verrou:
            fiches = self._lire()["appareils"]
        liste = [{"id": i, "nom": f.get("nom", "Tablette"),
                  "toujours": bool(f.get("toujours")),
                  "date": f.get("date", ""), "vu": f.get("vu", "")}
                 for i, f in fiches.items()]
        return sorted(liste, key=lambda a: a["vu"], reverse=True)

    def _fiche(self, identifiant):
        with self._verrou:
            return self._lire()["appareils"].get(identifiant)

    def cle(self, identifiant):
        fiche = self._fiche(identifiant)
        try:
            return deb64(fiche["cle"], 32) if fiche else None
        except (ValueError, KeyError, TypeError):
            return None

    def nom(self, identifiant):
        fiche = self._fiche(identifiant)
        return fiche.get("nom", "Tablette") if fiche else "Tablette"

    def toujours(self, identifiant):
        fiche = self._fiche(identifiant)
        return bool(fiche and fiche.get("toujours") is True)

    def _modifier(self, identifiant, **champs):
        with self._verrou:
            donnees = self._lire()
            fiche = donnees["appareils"].get(identifiant)
            if fiche is None:
                return False
            fiche.update(champs)
            self._ecrire(donnees)
            return True

    def ajouter(self, identifiant, nom, cle):
        maintenant = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._verrou:
            donnees = self._lire()
            donnees["appareils"][identifiant] = {
                "nom": nom_appareil(nom), "cle": b64(cle), "toujours": False,
                "date": maintenant, "vu": maintenant}
            self._ecrire(donnees)

    def mettre_toujours(self, identifiant, valeur):
        return self._modifier(identifiant, toujours=bool(valeur))

    def vu(self, identifiant):
        try:
            self._modifier(identifiant, vu=time.strftime("%Y-%m-%d %H:%M:%S"))
        except OSError:
            pass    # simple date d'information

    def oublier(self, identifiant):
        with self._verrou:
            donnees = self._lire()
            if donnees["appareils"].pop(identifiant, None) is None:
                return False
            self._ecrire(donnees)
            return True


# ── Sessions et demandes d'une fenêtre ───────────────────────────────────────

class _Session:
    def __init__(self, identifiant, appareil, cle, connu, nt, np, id_pc):
        self.id = identifiant
        self.appareil = appareil
        self.connu = connu
        self.cle_appairage = cle
        self.k_tp, self.k_pt = deriver(cle, nt, np, id_pc, appareil, identifiant)
        self.cree = time.monotonic()
        self.authentifiee = False
        self.numeros = set()


class Appairage:
    """``signaler(genre, info)`` est appelée depuis un fil du serveur."""

    def __init__(self, registre, signaler):
        self.registre = registre
        self._signaler = signaler
        self._verrou = threading.RLock()
        self._sessions = {}
        self._demandes = {}
        self._appairage = None          # demande d'appairage de cette fenêtre
        self._nb_appairages = 0
        self._appaire = False           # une clé a déjà été remise

    # ── Demandes ─────────────────────────────────────────────────────────

    def _vivante(self, demande):
        if (demande["etat"] in ("attente", "accepte")
                and time.monotonic() > demande["expire"]):
            demande["etat"] = "expire"
        return demande

    def etat_demande(self, ident):
        with self._verrou:
            demande = self._demandes.get(ident)
            return self._vivante(demande)["etat"] if demande else "expire"

    def _nouvelle(self, genre, appareil, **champs):
        ident = b64(secrets.token_bytes(12))
        champs.update(ident=ident, genre=genre, appareil=appareil, etat="attente",
                      expire=time.monotonic() + ATTENTE_DECISION)
        self._demandes[ident] = champs
        return champs

    def repondre(self, ident, accepte, toujours=False):
        """Décision de l'utilisateur ; rend faux si la demande n'attend plus."""
        with self._verrou:
            demande = self._demandes.get(ident)
            if demande is None or self._vivante(demande)["etat"] != "attente":
                return False
            if demande["genre"] == "fichier" and accepte:
                demande["expire"] = time.monotonic() + OFFRE_ACCEPTEE
                if toujours:
                    self.registre.mettre_toujours(demande["appareil"], True)
            elif accepte:       # la tablette doit venir chercher la clé
                demande["expire"] = time.monotonic() + ATTENTE_DECISION
            demande["etat"] = "accepte" if accepte else "refuse"
            return True

    # ── Appairage (dans la session du QR code) ───────────────────────────

    def appairer(self, clair):
        """Corps déchiffré de /appairer ; rend le dictionnaire à sceller."""
        try:
            demande = json.loads(clair.decode("utf-8"))
            appareil = demande["id"]
            deb64(appareil, 16)
            nom = nom_appareil(demande.get("nom"))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise Refus(400, "Demande d'appairage illisible.") from None
        evenement = None
        with self._verrou:
            courante = self._demandes.get(self._appairage)
            if courante is not None and self._vivante(courante)["appareil"] != appareil:
                if courante["etat"] in ("attente", "accepte"):
                    raise Refus(409, "Un autre appareil est en cours d'appairage.")
                courante = None
            if courante is None:
                if self._appaire or self._nb_appairages >= DEMANDES_APPAIRAGE_MAX:
                    raise Refus(409, "Cette fenêtre n'accepte plus d'appairage : "
                                     "rouvrez-la.")
                courante = self._nouvelle("appairage", appareil, nom=nom, remise=False)
                self._appairage = courante["ident"]
                self._nb_appairages += 1
                evenement = ("demande", {"ident": courante["ident"],
                                         "genre": "appairage", "appareil": nom,
                                         "nom": "", "taille": 0})
            etat = courante["etat"]
            reponse = {"etat": etat}
            if etat == "accepte":
                if courante["remise"]:
                    raise Refus(409, "La clé d'appairage a déjà été remise.")
                cle = secrets.token_bytes(32)
                # Enregistrée au moment où la tablette vient la chercher : si
                # elle a renoncé, le PC ne garde rien.
                self.registre.ajouter(appareil, courante["nom"], cle)
                courante["remise"] = self._appaire = True
                reponse = {"etat": "accepte", "pc": self.registre.id_pc,
                           "nom": self.registre.nom_pc, "cle": b64(cle)}
                evenement = ("appaire", {"appareil": courante["nom"]})
        if evenement:
            self._signaler(*evenement)
        return reponse

    # ── Sessions appairées ───────────────────────────────────────────────

    def ouvrir_session(self, clair):
        """Corps en clair de /a/ouvrir ; un inconnu reçoit la même réponse."""
        try:
            demande = json.loads(clair.decode("utf-8"))
            if demande["v"] != 2:
                raise ValueError("version")
            appareil = demande["t"]
            deb64(appareil, 16)
            nt = deb64(demande["nt"], 16)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise Refus(400) from None
        cle = self.registre.cle(appareil)
        connu = cle is not None
        identifiant = b64(secrets.token_bytes(16))
        np = secrets.token_bytes(16)
        session = _Session(identifiant, appareil,
                           cle if connu else secrets.token_bytes(32), connu,
                           nt, np, self.registre.id_pc)
        with self._verrou:
            self._purger()
            self._sessions[identifiant] = session
        return {"v": 2, "s": identifiant, "np": b64(np)}

    def _purger(self):
        limite = time.monotonic() - SESSION_PENDANTE
        for i, s in list(self._sessions.items()):
            if not s.authentifiee and s.cree < limite:
                del self._sessions[i]
        pendantes = sorted((s for s in self._sessions.values()
                            if not s.authentifiee), key=lambda s: s.cree)
        for s in pendantes[:max(0, len(pendantes) - PENDANTES_MAX + 1)]:
            del self._sessions[s.id]

    def requete(self, identifiant, action, enveloppe):
        """Authentifie une requête : rend (session, numéro, clair) ou Refus."""
        with self._verrou:
            self._purger()
            session = self._sessions.get(identifiant)
        if session is None:
            raise Refus(403)
        try:
            numero, clair = ouvrir2(session.k_tp, identifiant, "tp", action, enveloppe)
        except transfert_crypto.ErreurCrypto:
            raise Refus(403) from None
        courante = self.registre.cle(session.appareil)
        if (not session.connu or courante is None
                or not hmac.compare_digest(courante, session.cle_appairage)):
            with self._verrou:      # appareil oublié ou appairé de nouveau
                self._sessions.pop(identifiant, None)
            raise Refus(403)
        premiere = False
        with self._verrou:
            if numero in session.numeros:
                raise Refus(409, "Requête rejouée.")
            if len(session.numeros) >= _NUMEROS_MAX:
                raise Refus(403)
            session.numeros.add(numero)
            if not session.authentifiee:
                session.authentifiee = premiere = True
                ouvertes = sorted((s for s in self._sessions.values()
                                   if s.authentifiee), key=lambda s: s.cree)
                for s in ouvertes[:max(0, len(ouvertes) - SESSIONS_MAX)]:
                    self._sessions.pop(s.id, None)
        if premiere:
            self.registre.vu(session.appareil)
        return session, numero, clair

    def sceller(self, session, numero, action, clair):
        return sceller2(session.k_pt, session.id, "pt", numero, action, clair)

    # ── Réception d'un fichier ───────────────────────────────────────────

    def offre(self, session, nom, taille, empreinte, affiche, maximum):
        """La tablette annonce un fichier : accepté d'office ou à décider."""
        if (not isinstance(nom, str) or not nom or len(nom) > 255
                or type(taille) is not int or not isinstance(empreinte, str)
                or not _SHA256.match(empreinte)):
            raise Refus(400, "Annonce de fichier illisible.")
        if not 0 < taille <= maximum:
            raise Refus(413, "Fichier trop gros (100 Mo au plus).")
        appareil = session.appareil
        nom_tablette = self.registre.nom(appareil)
        evenement = None
        with self._verrou:
            for i, d in list(self._demandes.items()):
                if d["genre"] == "fichier" and d["appareil"] == appareil:
                    del self._demandes[i]
            demande = self._nouvelle("fichier", appareil, nom=nom, taille=taille,
                                     empreinte=empreinte, utilisee=False)
            if self.registre.toujours(appareil):
                demande["etat"] = "accepte"
                demande["expire"] = time.monotonic() + OFFRE_ACCEPTEE
            else:
                evenement = ("demande", {"ident": demande["ident"],
                                         "genre": "fichier",
                                         "appareil": nom_tablette,
                                         "nom": affiche, "taille": taille})
        if evenement:
            self._signaler(*evenement)
        return {"ident": demande["ident"], "etat": demande["etat"]}

    def _offre_de(self, session, ident):
        demande = self._demandes.get(ident) if isinstance(ident, str) else None
        if (demande is None or demande["genre"] != "fichier"
                or demande["appareil"] != session.appareil):
            return None
        return self._vivante(demande)

    def taille_attendue(self, identifiant):
        """Taille du fichier accepté pour cette session authentifiée, ou None.
        Vérifiée AVANT de lire le corps : sans accord, rien n'est chargé."""
        with self._verrou:
            session = self._sessions.get(identifiant)
            if session is None or not session.authentifiee:
                return None
            for demande in self._demandes.values():
                if (demande["genre"] == "fichier"
                        and demande["appareil"] == session.appareil
                        and self._vivante(demande)["etat"] == "accepte"
                        and not demande["utilisee"]):
                    return demande["taille"]
        return None

    def decision(self, session, ident, annule=False):
        """« annule » : la tablette renonce, la question est retirée."""
        with self._verrou:
            demande = self._offre_de(session, ident)
            if demande and annule and not demande["utilisee"]:
                demande["etat"] = "expire"
            return {"etat": demande["etat"] if demande else "expire"}

    def consommer(self, session, ident, nom, octets):
        """Le fichier doit être celui qui a été accepté, une seule fois."""
        empreinte = hashlib.sha256(octets).hexdigest()
        with self._verrou:
            demande = self._offre_de(session, ident)
            if (demande is None or demande["etat"] != "accepte"
                    or demande["utilisee"]):
                raise Refus(403, "Fichier reçu sans accord.")
            if (nom != demande["nom"] or len(octets) != demande["taille"]
                    or empreinte != demande["empreinte"]):
                raise Refus(422, "Le fichier reçu n'est pas celui qui a été accepté.")
            demande["utilisee"] = True

    def liberer(self, ident):
        with self._verrou:
            if ident in self._demandes:
                self._demandes[ident]["utilisee"] = False

    # ── Oubli ────────────────────────────────────────────────────────────

    def oublier(self, appareil):
        """Efface la clé et coupe les sessions et demandes de l'appareil."""
        fait = self.registre.oublier(appareil)
        with self._verrou:
            for i, s in list(self._sessions.items()):
                if s.appareil == appareil:
                    del self._sessions[i]
            for i, d in list(self._demandes.items()):
                if d["appareil"] == appareil:
                    del self._demandes[i]
        return fait
