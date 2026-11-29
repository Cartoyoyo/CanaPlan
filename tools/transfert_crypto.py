# tools/transfert_crypto.py
"""Chiffrement AES-256-GCM du transfert CanaPlan <-> CanaTopo (protocole 1).

Aucun import QGIS ni Qt. Aucun algorithme écrit ici : le calcul est fait par
le paquet ``cryptography`` s'il s'importe, sinon par OpenSSL (``libcrypto``,
livré avec QGIS) appelé par ``ctypes``. Sans l'un des deux, toute opération
lève ``ErreurCrypto`` : il n'existe aucun repli en clair.

Enveloppe : b"CTT1" + nonce (12 octets) + chiffré + étiquette (16 octets).
"""

import ctypes
import ctypes.util
import glob
import os
import secrets
import sys
import threading

MAGIE = b"CTT1"
TAILLE_CLE = 32
TAILLE_NONCE = 12
TAILLE_ETIQUETTE = 16
SURCOUT = len(MAGIE) + TAILLE_NONCE + TAILLE_ETIQUETTE


class ErreurCrypto(Exception):
    """Chiffrement indisponible, enveloppe illisible ou clé incorrecte."""


# ── Moteur « cryptography » ──────────────────────────────────────────────────

class _MoteurCryptography:
    nom = "cryptography"

    def __init__(self):
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self._aesgcm = AESGCM
        self._invalide = InvalidTag

    def chiffrer(self, cle, nonce, clair, aad):
        return self._aesgcm(cle).encrypt(nonce, clair, aad)

    def dechiffrer(self, cle, nonce, chiffre, aad):
        try:
            return self._aesgcm(cle).decrypt(nonce, chiffre, aad)
        except self._invalide:
            raise ErreurCrypto("Données illisibles ou clé incorrecte.") from None


# ── Moteur OpenSSL par ctypes ────────────────────────────────────────────────

_CTRL_SET_IVLEN = 0x9
_CTRL_GET_TAG = 0x10
_CTRL_SET_TAG = 0x11
_BLOC = 16 * 1024 * 1024     # les longueurs EVP sont des « int » : par morceaux


def _candidats_libcrypto():
    """Chemins (ou noms) possibles de libcrypto, du plus sûr au moins sûr."""
    dossiers = []
    executable = os.path.dirname(sys.executable or "")

    if os.name == "nt":
        # Chemins complets uniquement : un nom nu laisserait Windows charger
        # n'importe quelle DLL homonyme trouvée dans le dossier courant.
        try:
            import _ssl
            dossiers.append(os.path.dirname(_ssl.__file__))
        except (ImportError, AttributeError):
            _ssl = None
        for base in (sys.base_prefix, sys.prefix):
            dossiers += [os.path.join(base, "DLLs"),
                         os.path.join(base, "Library", "bin"),
                         os.path.join(base, "..", "..", "bin")]
        if executable:
            dossiers.append(executable)
        racine = os.environ.get("OSGEO4W_ROOT")
        if racine:
            dossiers.append(os.path.join(racine, "bin"))
        noms = ("libcrypto-3-x64.dll", "libcrypto-3.dll",
                "libcrypto-3-arm64.dll", "libcrypto-1_1-x64.dll",
                "libcrypto-1_1.dll")
        vus = set()
        for dossier in dossiers:
            for nom in noms:
                chemin = os.path.normpath(os.path.join(dossier, nom))
                if (os.path.isabs(chemin) and chemin not in vus
                        and os.path.isfile(chemin)):
                    vus.add(chemin)
                    yield chemin
        return

    if sys.platform == "darwin":
        # Jamais « libcrypto.dylib » sans numéro de version : macOS arrête
        # brutalement le processus qui charge celle du système.
        if executable:
            for sous in ("../Frameworks", "lib", "../lib",
                         "../Resources/lib"):
                dossiers.append(os.path.join(executable, sous))
        dossiers += [os.path.join(sys.base_prefix, "lib"),
                     "/opt/homebrew/opt/openssl@3/lib",
                     "/usr/local/opt/openssl@3/lib"]
        for dossier in dossiers:
            for motif in ("libcrypto.3*.dylib", "libcrypto.1.1*.dylib"):
                yield from sorted(glob.glob(os.path.join(dossier, motif)))
        return

    yield "libcrypto.so.3"
    yield "libcrypto.so.1.1"
    trouve = ctypes.util.find_library("crypto")
    if trouve:
        yield trouve


class _MoteurOpenSSL:
    nom = "openssl"

    def __init__(self, chemin):
        lib = ctypes.CDLL(chemin)
        p, i = ctypes.c_void_p, ctypes.c_int
        pi = ctypes.POINTER(ctypes.c_int)
        # Sans restype/argtypes, ctypes tronquerait les pointeurs à 32 bits.
        signatures = {
            "EVP_CIPHER_CTX_new": (p, []),
            "EVP_CIPHER_CTX_free": (None, [p]),
            "EVP_aes_256_gcm": (p, []),
            "EVP_CIPHER_CTX_ctrl": (i, [p, i, i, p]),
            "EVP_EncryptInit_ex": (i, [p, p, p, p, p]),
            "EVP_EncryptUpdate": (i, [p, p, pi, p, i]),
            "EVP_EncryptFinal_ex": (i, [p, p, pi]),
            "EVP_DecryptInit_ex": (i, [p, p, p, p, p]),
            "EVP_DecryptUpdate": (i, [p, p, pi, p, i]),
            "EVP_DecryptFinal_ex": (i, [p, p, pi]),
            "ERR_clear_error": (None, []),
        }
        for nom, (retour, arguments) in signatures.items():
            fonction = getattr(lib, nom)
            fonction.restype = retour
            fonction.argtypes = arguments
        self._lib = lib
        self.chemin = chemin

    @staticmethod
    def _verifier(code):
        if code != 1:
            raise ErreurCrypto("Échec d'OpenSSL.")

    def _traiter(self, chiffrement, cle, nonce, donnees, aad, etiquette):
        lib = self._lib
        sens = "Encrypt" if chiffrement else "Decrypt"
        init = getattr(lib, "EVP_%sInit_ex" % sens)
        update = getattr(lib, "EVP_%sUpdate" % sens)
        final = getattr(lib, "EVP_%sFinal_ex" % sens)

        ctx = lib.EVP_CIPHER_CTX_new()
        if not ctx:
            raise ErreurCrypto("Échec d'OpenSSL.")
        try:
            self._verifier(init(ctx, lib.EVP_aes_256_gcm(), None, None, None))
            self._verifier(lib.EVP_CIPHER_CTX_ctrl(
                ctx, _CTRL_SET_IVLEN, len(nonce), None))
            self._verifier(init(ctx, None, None, cle, nonce))
            ecrit = ctypes.c_int(0)
            if aad:
                self._verifier(update(
                    ctx, None, ctypes.byref(ecrit), aad, len(aad)))

            total = len(donnees)
            sortie = ctypes.create_string_buffer(total + TAILLE_ETIQUETTE)
            adresse_sortie = ctypes.addressof(sortie)
            # Adresse des octets d'entrée, sans copie (« donnees » reste
            # référencé pendant tout l'appel).
            adresse_entree = ctypes.cast(
                ctypes.c_char_p(donnees), ctypes.c_void_p).value
            produit = 0
            for debut in range(0, total, _BLOC):
                taille = min(_BLOC, total - debut)
                self._verifier(update(
                    ctx, adresse_sortie + produit, ctypes.byref(ecrit),
                    adresse_entree + debut, taille))
                produit += ecrit.value

            if not chiffrement:
                tampon = ctypes.create_string_buffer(etiquette,
                                                     TAILLE_ETIQUETTE)
                self._verifier(lib.EVP_CIPHER_CTX_ctrl(
                    ctx, _CTRL_SET_TAG, TAILLE_ETIQUETTE, tampon))
            if final(ctx, adresse_sortie + produit,
                     ctypes.byref(ecrit)) != 1:
                # Étiquette fausse : le clair déjà calculé n'est pas rendu.
                lib.ERR_clear_error()
                raise ErreurCrypto("Données illisibles ou clé incorrecte.")
            produit += ecrit.value

            if chiffrement:
                tampon = ctypes.create_string_buffer(TAILLE_ETIQUETTE)
                self._verifier(lib.EVP_CIPHER_CTX_ctrl(
                    ctx, _CTRL_GET_TAG, TAILLE_ETIQUETTE, tampon))
                ctypes.memmove(adresse_sortie + produit, tampon,
                               TAILLE_ETIQUETTE)
                produit += TAILLE_ETIQUETTE
            return ctypes.string_at(adresse_sortie, produit)
        finally:
            lib.EVP_CIPHER_CTX_free(ctx)

    def chiffrer(self, cle, nonce, clair, aad):
        return self._traiter(True, cle, nonce, clair, aad, None)

    def dechiffrer(self, cle, nonce, chiffre, aad):
        coupe = len(chiffre) - TAILLE_ETIQUETTE
        return self._traiter(False, cle, nonce, chiffre[:coupe], aad,
                             chiffre[coupe:])


# ── Choix du moteur ──────────────────────────────────────────────────────────

_verrou = threading.Lock()
_moteur = None


def _essayer(moteur):
    """Aller-retour de contrôle : un moteur à moitié chargé est écarté."""
    cle = bytes(TAILLE_CLE)
    nonce = bytes(TAILLE_NONCE)
    chiffre = moteur.chiffrer(cle, nonce, b"essai", b"aad")
    if moteur.dechiffrer(cle, nonce, chiffre, b"aad") != b"essai":
        raise ErreurCrypto("Moteur de chiffrement défaillant.")
    return moteur


def _creer_moteur(nom=None):
    """nom : None (automatique), 'cryptography' ou 'openssl' (pour les essais)."""
    if nom in (None, "cryptography"):
        try:
            return _essayer(_MoteurCryptography())
        except (KeyboardInterrupt, SystemExit):
            raise
        except BaseException:   # une extension Rust cassée lève hors Exception
            pass
    if nom in (None, "openssl"):
        for chemin in _candidats_libcrypto():
            try:
                return _essayer(_MoteurOpenSSL(chemin))
            except (OSError, AttributeError, ErreurCrypto):
                continue
    raise ErreurCrypto(
        "Chiffrement indisponible : ni le paquet « cryptography » ni "
        "OpenSSL (libcrypto) n'ont pu être chargés. Le transfert est refusé.")


def _obtenir():
    global _moteur
    with _verrou:
        if _moteur is None:
            _moteur = _creer_moteur()
        return _moteur


def forcer_moteur(nom=None):
    """Réservé aux essais : impose un moteur, ou revient au choix automatique."""
    global _moteur
    with _verrou:
        _moteur = None if nom is None else _creer_moteur(nom)


def moteur():
    """Nom du moteur utilisé ; lève ErreurCrypto s'il n'y en a aucun."""
    return _obtenir().nom


# ── Interface ────────────────────────────────────────────────────────────────

def _controler(cle, nonce):
    if len(cle) != TAILLE_CLE or len(nonce) != TAILLE_NONCE:
        raise ErreurCrypto("Clé ou nonce de longueur incorrecte.")


def chiffrer(cle, nonce, clair, aad):
    """AES-256-GCM : renvoie chiffré + étiquette. Le nonce doit être neuf."""
    cle, nonce = bytes(cle), bytes(nonce)
    _controler(cle, nonce)
    return _obtenir().chiffrer(cle, nonce, bytes(clair), bytes(aad))


def dechiffrer(cle, nonce, chiffre, aad):
    """Inverse de chiffrer() ; lève ErreurCrypto si l'étiquette est fausse."""
    cle, nonce = bytes(cle), bytes(nonce)
    _controler(cle, nonce)
    chiffre = bytes(chiffre)
    if len(chiffre) < TAILLE_ETIQUETTE:
        raise ErreurCrypto("Données tronquées.")
    return _obtenir().dechiffrer(cle, nonce, chiffre, bytes(aad))


def sceller(cle, clair, aad):
    """Construit une enveloppe avec un nonce aléatoire neuf."""
    nonce = secrets.token_bytes(TAILLE_NONCE)
    return b"".join((MAGIE, nonce, chiffrer(cle, nonce, clair, aad)))


def ouvrir(cle, enveloppe, aad):
    """Ouvre une enveloppe ; renvoie (nonce, clair)."""
    if len(enveloppe) < SURCOUT or bytes(enveloppe[:4]) != MAGIE:
        raise ErreurCrypto("Enveloppe illisible.")
    vue = memoryview(enveloppe)
    debut = len(MAGIE) + TAILLE_NONCE
    nonce = bytes(vue[len(MAGIE):debut])
    return nonce, dechiffrer(cle, nonce, vue[debut:], aad)
