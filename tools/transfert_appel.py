# tools/transfert_appel.py
"""Liaison inversée du transfert : c'est le PC qui appelle la tablette.

Le pare-feu de Windows refuse souvent les connexions entrantes, jamais les
sortantes. La tablette ouvre donc un port ; ce module y garde des connexions
en réserve et remet au serveur habituel (``transfert_serveur``) celles où une
requête arrive. Protocole, chiffrement et contrôles sont ceux du serveur.

Où appeler : la réponse de la tablette à nos annonces, le numéro qu'elle
affiche, ou sa dernière adresse connue. Aucun import QGIS ni Qt.
"""

import ipaddress
import json
import re
import select
import socket
import threading
import time

PORT_TABLETTE = 50743
RESERVE = 2             # connexions ouvertes d'avance vers une tablette
CIBLES_MAX = 6
_PAS = 0.1
_DELAI = 2.0            # établissement d'une connexion
_PAUSE = 1.0            # après un échec
_ESSAIS = 8             # échecs de suite avant d'abandonner une adresse


def lire_reponse(donnees, id_pc):
    """Port annoncé par une tablette qui répond à CE PC, sinon None."""
    try:
        r = json.loads(donnees.decode("utf-8"))
        if r["c"] == "CanaTopo" and r["v"] == 1 and r["p"] == id_pc:
            port = r["port"]
            if type(port) is int and 1024 <= port <= 65535:
                return port
    except (ValueError, KeyError, TypeError, RecursionError):
        pass
    return None


def adresses_du_numero(texte, adresses_pc):
    """« 4.250 » tapé sur le PC : liste de (adresse, port), vide si illisible.

    Les deux premiers nombres sont ceux des cartes du PC. L'adresse entière et
    « :port » sont acceptées, la virgule du pavé numérique aussi.
    """
    trouve = re.fullmatch(r"((?:\d{1,3}[.,]){1,3}\d{1,3})(?::(\d{4,5}))?",
                          str(texte).replace(" ", ""))
    if not trouve:
        return []
    nombres = trouve.group(1).replace(",", ".").split(".")
    port = int(trouve.group(2) or PORT_TABLETTE)
    if len(nombres) == 3 or not 1024 <= port <= 65535:
        return []
    debuts = ([] if len(nombres) == 2 else [""])
    if not debuts:
        for adresse in adresses_pc:
            debut = ".".join(str(adresse).split(".")[:2]) + "."
            if debut not in debuts:
                debuts.append(debut)
    resultat = []
    for debut in debuts:
        # « 04 » : ipaddress refuse les zéros de tête.
        adresse = debut + ".".join(str(int(n)) for n in nombres)
        if _locale(adresse) and adresse not in adresses_pc:
            resultat.append((adresse, port))
    return resultat


def _locale(adresse):
    try:
        ip = ipaddress.IPv4Address(adresse)
    except ValueError:
        return False
    return ip.is_loopback or any(ip in r for r in _RESEAUX)


_RESEAUX = tuple(ipaddress.ip_network(r) for r in
                 ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"))


class Appels:
    """Un fil par tablette appelée ; tous s'arrêtent avec le serveur."""

    def __init__(self, http, signaler):
        self._http = http
        self._signaler = signaler       # signaler(genre, info)
        self._verrou = threading.Lock()
        self._cibles = {}               # (adresse, port) -> sans relâche ?

    def ajouter(self, adresse, port, insister=False):
        """Appelle cette adresse. « insister » : tant que le serveur vit ;
        sinon on renonce après quelques échecs. Faux si l'adresse est refusée."""
        if not _locale(adresse):
            return False
        cible = (adresse, port)
        with self._verrou:
            if cible in self._cibles:
                self._cibles[cible] = self._cibles[cible] or insister
                return True
            if len(self._cibles) >= CIBLES_MAX or self._http.arret.is_set():
                return False
            self._cibles[cible] = insister
            fil = threading.Thread(target=self._tenir, args=cible,
                                   name="CanaPlan-appel", daemon=True)
            try:
                fil.start()
            except RuntimeError:
                del self._cibles[cible]
                return False
        return True

    def _tenir(self, adresse, port):
        arret, reserve, echecs, prochain = self._http.arret, [], 0, 0.0
        connue = False
        try:
            while not arret.is_set():
                if len(reserve) < RESERVE and time.monotonic() >= prochain:
                    try:
                        prise = socket.create_connection((adresse, port), _DELAI)
                        prise.setsockopt(socket.IPPROTO_TCP,
                                         socket.TCP_NODELAY, 1)
                    except OSError:
                        echecs += 1
                        prochain = time.monotonic() + _PAUSE
                        with self._verrou:
                            if (echecs >= _ESSAIS and not reserve
                                    and not self._cibles[(adresse, port)]):
                                del self._cibles[(adresse, port)]
                                return
                    else:
                        reserve.append(prise)
                        if len(reserve) < RESERVE:
                            continue
                if not reserve:
                    arret.wait(_PAS)
                    continue
                for prise in select.select(reserve, [], [], _PAS)[0]:
                    reserve.remove(prise)
                    try:
                        requete = prise.recv(1, socket.MSG_PEEK)
                    except OSError:
                        requete = b""
                    if not requete:             # la tablette a raccroché
                        prise.close()
                        prochain = time.monotonic() + _PAUSE
                        continue
                    echecs = 0
                    if not connue:
                        connue = True
                        self._signaler("appel", {"client": adresse})
                    # Le serveur prend la prise en charge comme si la
                    # tablette avait appelé, et la ferme.
                    self._http.process_request(prise, (adresse, port))
        finally:
            for prise in reserve:
                prise.close()
