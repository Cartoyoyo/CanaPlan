# tools/transfert_annonce.py
"""Annonce du PC sur le réseau local (protocole 2) : diffusion UDP.

Une fois par seconde, sur chaque carte locale : {"c","v","p","port"}. Ni nom
de projet, ni nom du PC, ni clé. Une tablette qui attend notre appel y répond
(voir ``transfert_appel``). Aucun import QGIS ni Qt ; le fil s'arrête avec
l'évènement du serveur.
"""

import json
import select
import socket
import time

PORT_ANNONCE = 50737
PERIODE = 1.0


def message(id_pc, port_tcp):
    return json.dumps({"c": "CanaPlan", "v": 2, "p": id_pc, "port": port_tcp},
                      separators=(",", ":")).encode("ascii")


def _destinations(adresse, diffusion):
    """Diffusion dirigée de la carte, puis diffusion générale (hors essais)."""
    liste = [diffusion] if diffusion else []
    if not adresse.startswith("127.") and "255.255.255.255" not in liste:
        liste.append("255.255.255.255")
    return liste


def ouvrir_prises(cartes):
    """``cartes`` : liste de (adresse locale, adresse de diffusion)."""
    prises = []
    for adresse, diffusion in cartes or []:
        try:
            prise = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        except OSError:
            continue
        try:
            prise.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            prise.bind((adresse, 0))    # sort par CETTE carte
        except OSError:
            prise.close()
            continue
        prises.append((prise, _destinations(adresse, diffusion)))
    return prises


def _ecouter(prises, arret, duree, sur_reponse):
    """Attend ``duree`` secondes en transmettant les réponses reçues."""
    fin = time.monotonic() + duree
    while not arret.is_set():
        reste = fin - time.monotonic()
        if reste <= 0:
            return
        for prise in select.select(prises, [], [], min(0.1, reste))[0]:
            try:
                donnees, origine = prise.recvfrom(512)
            except OSError:         # Windows : « port injoignable », trop long
                continue
            sur_reponse(donnees, origine[0])


def emettre(prises, donnees, port, arret, periode=PERIODE, sur_reponse=None):
    """Corps du fil : annonce jusqu'à ``arret``, puis ferme les prises.
    ``sur_reponse(octets, adresse)`` reçoit les réponses des tablettes."""
    try:
        while not arret.is_set():
            for prise, destinations in prises:
                for destination in destinations:
                    try:
                        prise.sendto(donnees, (destination, port))
                    except OSError:
                        pass    # carte débranchée, diffusion refusée...
            if sur_reponse is None:
                arret.wait(periode)
            else:
                _ecouter([p for p, _d in prises], arret, periode, sur_reponse)
    finally:
        for prise, _destinations_ in prises:
            prise.close()
