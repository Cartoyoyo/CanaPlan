# -*- coding: utf-8 -*-
"""Façade de pilotage de CanaPlan par script (console Python, MCP, agent).

**CanaPlan n'est pas un outil de saisie manuelle.** Ce module le pilote
entièrement : un chantier complet — projet, fonds, tracé sur l'axe OSM de la
voie, un branchement par habitation, terrain naturel sur le MNT IGN, cotes,
plan PDF — se joue sans un seul clic. Commencer par `api.aide()`, qui rend le
sommaire des verbes et des recettes livrées.

Pourquoi ce module
------------------
Les outils de CanaPlan ont d'abord été écrits pour une souris — ce sont des
`QgsMapTool` nourris par des clics, et des `QDialog` qui rendent des
dictionnaires. C'est leur origine, pas leur limite. Pilotés depuis l'extérieur,
ils posent trois problèmes qui n'existent pas sous la main d'un opérateur :

1. **Les fenêtres modales bloquent.** Un `QMessageBox` ouvert depuis un appel
   distant fige QGIS : plus rien ne répond, la session est perdue.
2. **Les tolérances de snap sont en pixels**, donc dépendantes du zoom. Ce qui
   est juste sous la souris devient un paramètre caché quand personne ne
   regarde l'écran : à l'échelle de la rue, la tolérance des regards vaut
   plusieurs mètres et fusionne des ouvrages distincts.
3. **Chaque aller-retour coûte.** Reconstruire l'état (imports, couches,
   cadrage) à chaque appel domine le temps total.

Ce module répond aux trois : il n'instancie **aucun widget**, il impose les
tolérances **en mètres**, et il expose des **verbes métier** qui font une
opération complète en un appel, en rendant un résultat sérialisable.

Il n'y a pas de logique métier ici : tout est délégué aux outils existants,
pour que le résultat soit identique au geste manuel — snapping, topologie,
valeurs par défaut comprises.

Usage
-----
    from CanaPlan.tools import api

    api.etat()
    api.nouveau_projet(adresse="Rue Julien Charpentier, 03250 Châtel-Montagne",
                       dossier="~/Documents/CanaPlan")
    api.tracer_conduite("EU", axe=api.axe_de_rue("Rue Julien Charpentier",
                                                 "Châtel-Montagne"))
    api.creer_branchements("EU", distance_max=10)
    api.renumeroter("EU")
    api.caler_cotes("EU", tn=100, ancrage=("REU07", 2.50), pente=1.0,
                    tabourets={"tn": 100, "profondeur": 0.50})
    t = api.exporter_async(echelle=200, format="A4", orientation="portrait")
    api.tache(t)          # à interroger jusqu'à etat == "fini"
"""

import json
import math
import os
import re
import time
import urllib.parse
import urllib.request
import uuid

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeatureRequest,
    QgsGeometry, QgsPointXY, QgsProject, QgsRectangle, QgsSpatialIndex,
)
from qgis.PyQt.QtCore import QTimer, QVariant
from qgis.PyQt.QtWidgets import QDialog, QMessageBox

from . import i18n

L93 = "EPSG:2154"
WGS84 = "EPSG:4326"

#: Tolérance de snap imposée aux outils quand on les pilote (mètres). Assez
#: large pour rattraper un point calculé, assez fine pour ne jamais confondre
#: deux ouvrages : le minimum réglementaire entre deux regards est de 0,50 m.
TOL_SNAP_M = 0.20

_UA = {"User-Agent": "QGIS-CanaPlan/1.8 (assainissement)"}

_taches = {}

#: Axes de rue deja rapatries d'Overpass, par (voie, commune, insee, rayon).
#: Une requete coute quelques secondes et l'axe ne bouge pas d'un appel a
#: l'autre. Le cache est double : en memoire pour la session, sur disque pour
#: les suivantes — Overpass est un service public qui limite le debit, et une
#: mise au point qui rejoue dix fois la meme recette finit par se voir servir
#: des reponses vides. Une voie deja vue ne doit plus jamais etre redemandee.
_axes = {}
_CACHE_AXES = None


def _fichier_cache_axes():
    from qgis.core import QgsApplication
    dossier = os.path.join(QgsApplication.qgisSettingsDirPath(), "CanaPlan")
    os.makedirs(dossier, exist_ok=True)
    return os.path.join(dossier, "cache_axes.json")


def _cache_axes():
    """Le cache disque des axes, charge une fois par session."""
    global _CACHE_AXES
    if _CACHE_AXES is None:
        try:
            with open(_fichier_cache_axes(), encoding="utf-8") as flux:
                _CACHE_AXES = json.load(flux)
        except Exception:
            _CACHE_AXES = {}
    return _CACHE_AXES


def _cache_axes_ecrire(cle, geom, complet, info):
    cache = _cache_axes()
    cache["|".join(str(m) for m in cle)] = {
        "axe": geom.asWkt(), "complet": complet.asWkt(),
        "info": {k: v for k, v in info.items() if k != "complet"}}
    try:
        with open(_fichier_cache_axes(), "w", encoding="utf-8") as flux:
            json.dump(cache, flux, ensure_ascii=False)
    except (OSError, TypeError, ValueError):
        pass                      # un cache qui ne s'ecrit pas n'est pas une panne


def _cache_axes_lire(cle):
    fiche = _cache_axes().get("|".join(str(m) for m in cle))
    if not fiche:
        return None
    geom = QgsGeometry.fromWkt(fiche["axe"])
    if geom.isEmpty():
        return None
    info = dict(fiche["info"], complet=QgsGeometry.fromWkt(fiche["complet"]))
    return geom, info


# ───────────────────────────────────────────────────────────── infrastructure

def _plugin():
    import qgis.utils
    p = qgis.utils.plugins.get("CanaPlan")
    if p is None:
        raise RuntimeError("Le plugin CanaPlan n'est pas chargé.")
    return p


def _iface():
    from qgis.utils import iface
    return iface


class sans_fenetre:
    """Empêche toute boîte de dialogue de s'ouvrir pendant le bloc.

    Une modale ouverte depuis un appel distant fige QGIS sans retour possible.
    Plutôt que de risquer l'interblocage, on remplace les quatre entrées de
    `QMessageBox` : les messages sont collectés dans `.messages` et remontés
    dans le résultat, et les questions reçoivent la réponse affirmative — un
    script qui appelle l'API a déjà décidé.

    `QDialog.exec` est également neutralisé : certains chemins du plugin
    ouvrent une fenêtre de réglages en cours de route.

    Les **modales ouvertes sur une instance** le sont tout autant. Neutraliser
    les seules fonctions statiques de `QMessageBox` et `QDialog.exec` laissait
    passer `exec_dialog(box)` — la voie que prend le plugin pour rester
    compatible PyQt5/PyQt6 : elle appelle `box.exec_()`, lié à `QMessageBox`,
    et non `QDialog.exec`. Le compte rendu de fin d'export s'ouvrait donc
    réellement et bloquait la tâche asynchrone, qui restait « en cours »
    jusqu'à ce qu'un humain clique — exactement l'interblocage que cette classe
    existe pour éviter. `exec` et `exec_` sont donc remplacés sur `QDialog`
    **et** sur `QMessageBox`, dont le texte part dans `.messages`.
    """

    _NIVEAUX = ("information", "warning", "critical")

    def __init__(self):
        self.messages = []

    def __enter__(self):
        collecteur = self
        self._orig = {n: getattr(QMessageBox, n)
                      for n in self._NIVEAUX + ("question",)}
        self._orig_exec = {}
        for classe in (QDialog, QMessageBox):
            for nom in ("exec", "exec_"):
                if nom in vars(classe):
                    self._orig_exec[(classe, nom)] = vars(classe)[nom]

        def _capte(niveau):
            def _f(*a, **k):
                collecteur.messages.append(
                    {"niveau": niveau,
                     "texte": a[2] if len(a) > 2 else " ".join(map(str, a))})
                return None
            return _f

        for n in self._NIVEAUX:
            setattr(QMessageBox, n, staticmethod(_capte(n)))
        QMessageBox.question = staticmethod(
            lambda *a, **k: (collecteur.messages.append(
                {"niveau": "question", "texte": a[2] if len(a) > 2 else ""}),
                QMessageBox.StandardButton.Yes)[1])

        def _exec_boite(boite, *a, **k):
            """Recueille le texte de la boîte au lieu de l'afficher."""
            try:
                texte = " ".join(t for t in (boite.text(),
                                             boite.informativeText(),
                                             boite.detailedText()) if t)
                titre = boite.windowTitle()
            except Exception:
                texte, titre = "", ""
            collecteur.messages.append({"niveau": "rapport", "titre": titre,
                                        "texte": texte})
            return QMessageBox.StandardButton.Ok

        def _exec_dialogue(dialogue, *a, **k):
            return QDialog.DialogCode.Accepted

        for nom in ("exec", "exec_"):
            if hasattr(QDialog, nom):
                setattr(QDialog, nom, _exec_dialogue)
            if hasattr(QMessageBox, nom):
                setattr(QMessageBox, nom, _exec_boite)
        return self

    def __exit__(self, *_exc):
        for n, f in self._orig.items():
            setattr(QMessageBox, n, f)
        for nom in ("exec", "exec_"):
            for classe in (QDialog, QMessageBox):
                origine = self._orig_exec.get((classe, nom))
                if origine is not None:
                    setattr(classe, nom, origine)
                elif nom in vars(classe):
                    # Entrée héritée : la retirer rend la méthode de la classe mère.
                    delattr(classe, nom)
        return False


def _couches(reseau):
    return _plugin()._get_couches(reseau)


def _cadrer(geom_ou_points, marge=20.0):
    """Cadre le canevas sur l'objet de travail.

    Utile pour les captures et pour le confort visuel, jamais pour la
    précision : les tolérances sont fixées en mètres par `TOL_SNAP_M`.
    """
    if isinstance(geom_ou_points, QgsGeometry):
        bb = geom_ou_points.boundingBox()
    else:
        xs = [p.x() for p in geom_ou_points]
        ys = [p.y() for p in geom_ou_points]
        bb = QgsRectangle(min(xs), min(ys), max(xs), max(ys))
    bb.grow(marge)
    canvas = _iface().mapCanvas()
    canvas.setExtent(bb)
    canvas.refresh()


def _to_projet(lon, lat):
    """Point WGS 84 exprimé dans le système du projet.

    Lambert 93 en France ; ailleurs, le système choisi pour le chantier. Tout
    ce qui vient d'un service en longitude / latitude (adresse, axe OSM) passe
    par ici : le convertir en Lambert 93 hors de France posait l'axe à des
    milliers de kilomètres des couches du projet.
    """
    from . import territoire as terr
    return terr.vers_projet(lon, lat)


def _france_seulement(verbe):
    """Refuse un verbe qui repose sur un service ou une norme français."""
    from . import territoire as terr
    if not terr.est_france():
        raise RuntimeError(
            "%s : réservé au territoire France (projet en territoire %s)."
            % (verbe, terr.courant()))


def _get_json(url, data=None, delai_ms=None):
    """Requête JSON par la pile réseau de QGIS.

    Passer par `QgsBlockingNetworkRequest` plutôt que par `urllib` n'est pas
    qu'une affaire de scanner : le plugin hérite ainsi du proxy, des
    certificats et des délais configurés dans QGIS — ce qu'`urllib` ignore,
    alors que la plupart des collectivités sortent par un proxy.

    `delai_ms` raccourcit le délai de QGIS (60 s par défaut) pour cette seule
    requête. Une requête abandonnée au délai est rendue par
    `QgsBlockingNetworkRequest` comme réussie, corps vide : l'erreur se lit
    sur la réponse elle-même.
    """
    from qgis.core import QgsBlockingNetworkRequest
    from qgis.PyQt.QtCore import QByteArray, QUrl
    from qgis.PyQt.QtNetwork import QNetworkRequest

    if not url.lower().startswith("https://"):
        raise RuntimeError("URL refusée (https attendu) : %s" % url)
    requete = QNetworkRequest(QUrl(url))
    requete.setRawHeader(b"User-Agent", _UA["User-Agent"].encode("utf-8"))
    if delai_ms:
        requete.setTransferTimeout(int(delai_ms))
    bloquante = QgsBlockingNetworkRequest()
    if data is None:
        code = bloquante.get(requete)
    else:
        requete.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader,
                          "application/x-www-form-urlencoded")
        code = bloquante.post(requete, QByteArray(data))
    if code != QgsBlockingNetworkRequest.ErrorCode.NoError:
        raise RuntimeError("Requête réseau échouée : %s"
                           % (bloquante.errorMessage() or code))
    from qgis.core import QgsNetworkAccessManager
    from qgis.PyQt.QtNetwork import QNetworkReply
    if bloquante.reply().error() == QNetworkReply.NetworkError.OperationCanceledError:
        raise RuntimeError("pas de réponse en %d s"
                           % ((delai_ms or QgsNetworkAccessManager.timeout()) // 1000))
    return json.loads(bytes(bloquante.reply().content()).decode("utf-8"))


def _nb(valeur):
    """Attribut numerique en float, ou None si le champ est vide.

    Un champ NULL ne remonte pas `None` depuis le provider OGR mais un
    `QVariant` nul, qui passe sans bruit le test `is None` et fait planter le
    `float()` suivant. Toute lecture de cote passe donc par ici : une cote
    absente doit se rendre compte, pas lever.
    """
    if isinstance(valeur, QVariant):
        valeur = None if valeur.isNull() else valeur.value()
    if valeur is None or valeur == "":
        return None
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return None


def _chemin(p):
    """Chemin absolu, ~ developpe et separateurs homogenes.

    os.path.expanduser recolle le HOME Windows avec des antislashs sur un
    argument ecrit avec des slashs : le chemin rendu melange les deux
    separateurs et n'est pas comparable d'un appel a l'autre.
    """
    return os.path.normpath(os.path.expanduser(p)) if p else p


def _bet_courant():
    """Chemin du projet .bet courant, tel que le plugin le retient."""
    from qgis.PyQt.QtCore import QSettings
    from .projet_bet import _KEY_BET_PATH
    return _chemin(QSettings().value(_KEY_BET_PATH, "") or "")


# ─────────────────────────────────────────────────────────────────── lecture

def etat():
    """Inventaire du projet : couches métier, fonds, fenêtres ouvertes."""
    projet = QgsProject.instance()
    res = {"reseaux": {}, "fonds": [], "fenetres": _fenetres_ouvertes()}
    actifs = _plugin().reseaux_actifs()
    for reseau in actifs:
        jeu = _couches(reseau)
        res["reseaux"][reseau] = {
            role: {"nom": c.name(), "entites": c.featureCount(),
                   "source": c.dataProvider().name()}
            for role, c in jeu.items()
        }
    metier = {c.id() for r in actifs for c in _couches(r).values()}
    for c in projet.mapLayers().values():
        if c.id() not in metier:
            res["fonds"].append(c.name())
    # Un projet CanaPlan est un .bet, pas un .qgs : `QgsProject.fileName()`
    # est vide juste apres `nouveau_projet()` et rendait "projet": null.
    res["projet"] = _bet_courant() or projet.fileName() or None
    res["qgs"] = projet.fileName() or None
    # Le système de coordonnées et son diagnostic au chantier : un système
    # inadapté ne se voit pas à l'écran, il fausse longueurs et pentes.
    from . import territoire as terr
    diag = terr.diagnostic_projet(projet)
    res["territoire"] = terr.courant(projet)
    res["crs"] = {"authid": projet.crs().authid() or None,
                  "deformation_pct": diag["deformation_pct"],
                  "ok": diag["ok"], "message": diag["message"] or None}
    return res


def _fenetres_ouvertes():
    from qgis.PyQt.QtWidgets import QApplication
    return [type(w).__name__ for w in QApplication.topLevelWidgets()
            if isinstance(w, QDialog) and "CanaPlan" in type(w).__module__]


def fermer(detruire=True):
    """Ferme et détruit les fenêtres CanaPlan, désactive l'outil carte actif.

    À appeler en fin de séance scriptée : instancier un dialogue pour lire ses
    réglages laisse un widget vivant, invisible mais bien présent, et ils
    s'accumulent d'une opération à l'autre.
    """
    from qgis.PyQt.QtWidgets import QApplication
    plugin = _plugin()
    fermees = []
    for w in list(QApplication.topLevelWidgets()):
        if isinstance(w, QDialog) and "CanaPlan" in type(w).__module__:
            fermees.append(type(w).__name__)
            w.close()
            if detruire:
                w.setParent(None)
                w.deleteLater()
    plugin._tableau_saisie_dialog = None
    plugin._cubature_dialog = None
    try:
        plugin._cleanup_tools()
    except (AttributeError, RuntimeError):
        # AttributeError : un plugin partiellement chargé n'a pas la méthode.
        # RuntimeError : un outil dont l'objet C++ a déjà été détruit. Dans
        # les deux cas il n'y a plus rien à nettoyer.
        pass
    outil = _iface().mapCanvas().mapTool()
    if outil is not None:
        _iface().mapCanvas().unsetMapTool(outil)
    # deleteLater ne prend effet qu'au tour de boucle suivant, et un widget
    # qui vient d'etre ferme peut survivre plusieurs tours. Sans cette
    # attente, `restantes` listerait des fenetres deja condamnees.
    # Piege : QApplication.processEvents() ne traite PAS les suppressions
    # differees. Sans sendPostedEvents(DeferredDelete), les fenetres fermees
    # restent vivantes indefiniment et `restantes` les liste a tort.
    from qgis.PyQt.QtCore import QEvent
    t0 = time.time()
    while _fenetres_ouvertes() and time.time() - t0 < 1.0:
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        time.sleep(0.02)
    return {"fermees": fermees, "restantes": _fenetres_ouvertes()}


# ─────────────────────────────────────────────────────────── données externes

def adresse(recherche):
    """Géocode une adresse, dans le système du projet (`x`, `y`).

    France : Base Adresse Nationale. International : OpenStreetMap, par
    Photon puis Nominatim en repli ; `score` et `insee` y valent None.
    """
    from . import territoire as terr
    if not terr.est_france():
        from .osm_services import geocoder
        r = geocoder(recherche, _get_json)
        p = _to_projet(r["lon"], r["lat"])
        return {"label": r["label"], "score": None, "insee": None,
                "ville": r.get("city"), "type": r.get("type"),
                "nom_voie": r.get("nom_voie"), "pays": r.get("pays"),
                "service": r.get("service"),
                "lon": r["lon"], "lat": r["lat"], "x": p.x(), "y": p.y()}

    url = ("https://api-adresse.data.gouv.fr/search/?limit=1&q="
           + urllib.parse.quote(recherche))
    feats = _get_json(url).get("features") or []
    if not feats:
        raise RuntimeError("Adresse introuvable : %s" % recherche)
    f = feats[0]
    lon, lat = f["geometry"]["coordinates"]
    p = _to_projet(lon, lat)
    return {"label": f["properties"]["label"], "score": f["properties"]["score"],
            "insee": f["properties"].get("citycode"),
            "ville": f["properties"].get("city"),
            "type": f["properties"].get("type"),
            "lon": lon, "lat": lat, "x": p.x(), "y": p.y()}


_TYPES_VOIE = (
    "impasse", "chemin", "rue", "allee", "route", "avenue", "boulevard",
    "place", "square", "voie", "passage", "sentier", "quai", "cours",
    "lotissement", "montee", "traverse", "venelle", "esplanade", "rond point",
    "faubourg", "promenade", "residence", "clos", "hameau", "lieu dit",
)
_LIAISONS = ("de la", "de l", "des", "du", "de", "d", "le", "la", "les", "l")


def _sans_accents(texte):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", texte or "")
                   if unicodedata.category(c) != "Mn")


def _noyau(nom):
    """Le nom d'une voie reduit a ce qui l'identifie vraiment.

    « Impasse Danton », « Allee Danton » et « allee danton » ont le meme
    noyau : *danton*. Le type de voie est precisement ce que l'usager confond,
    et l'article qui le suit n'apporte rien — les comparer reviendrait a
    declarer differentes deux facons de nommer la meme rue.
    """
    t = re.sub(r"[^a-z0-9 ]+", " ", _sans_accents(nom or "").lower())
    t = " ".join(t.split())
    for type_voie in _TYPES_VOIE:
        if t == type_voie:
            return t
        if t.startswith(type_voie + " "):
            t = t[len(type_voie) + 1:]
            break
    for liaison in _LIAISONS:
        if t.startswith(liaison + " "):
            t = t[len(liaison) + 1:]
            break
    return t.strip()


def _similitude(demande, trouve):
    """Proximite de deux noms de voie, entre 0 et 1, types de voie ignores."""
    from difflib import SequenceMatcher
    a, b = _noyau(demande), _noyau(trouve)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _nom_de_label(label):
    """Le nom de voie seul, extrait d'un label BAN « Nom 03300 Commune »."""
    coupe = re.split(r"\s\d{5}\s", label or "", maxsplit=1)
    return coupe[0].strip()


def voie(recherche, commune=None, insee=None, seuil=0.55):
    """Resout un nom de voie approximatif en son nom officiel, avec un score.

    L'usager dit « chemin de Champcourt » ou « impasse Danton » ; le cadastre
    dit « Rue de Champcourt » et « Allee Danton ». **Le type de voie est ce
    qui se confond le plus souvent**, et c'est ce qui compte le moins : le nom
    propre suffit a designer la voie. Refuser la demande sur ce mot-la serait
    refuser une demande juste.

    La resolution est donc probabiliste. Deux mesures s'ajoutent :

    * `score_ban`   — la confiance de la Base Adresse Nationale sur la requete
                      complete, type de voie compris. Elle chute des que
                      l'usager se trompe de type : 0,53 pour « impasse
                      Danton » alors que la voie existe bel et bien.
    * `similitude`  — la ressemblance des deux noyaux, type de voie et article
                      retires. Elle vaut 1,0 sur ce meme exemple.

    `confiance` est leur moyenne, et c'est elle qui decide : sous `seuil`, la
    demande ne designe rien de connu et la fonction leve, plutot que de tracer
    un reseau dans la mauvaise rue. Au-dessus, `corrige` dit si le nom a du
    etre redresse — l'information remonte dans le compte rendu de la recette,
    pour que la correction soit lue et non subie.

    Sans `commune`, la recherche porte sur la France entiere : « Chemin de
    Champcourt » seul rend alors une voie du Tampon, a La Reunion.
    """
    requete = recherche if not commune else "%s, %s" % (recherche, commune)
    info = adresse(requete)
    nom = info.get("nom_voie") or _nom_de_label(info["label"])
    sim = _similitude(recherche, nom)
    # OpenStreetMap ne note pas ses réponses : hors de France, la
    # ressemblance des noms est la seule mesure, et elle compte double.
    score = info["score"] if info.get("score") is not None else sim
    confiance = round((float(score) + sim) / 2.0, 3)
    verdict = ("sure" if confiance >= 0.80 else
               "probable" if confiance >= 0.65 else
               "douteuse" if confiance >= seuil else "rejetee")
    res = {"demande": recherche, "nom": nom, "noyau": _noyau(nom),
           "ville": info.get("ville"), "insee": insee or info["insee"],
           "score_ban": round(float(score), 3),
           "similitude": round(sim, 3), "confiance": confiance,
           "verdict": verdict,
           "corrige": (_sans_accents(nom).lower().split()
                       != _sans_accents(recherche or "").lower().split()),
           "label": info["label"], "x": info["x"], "y": info["y"],
           "lon": info["lon"], "lat": info["lat"]}
    if confiance < seuil:
        raise RuntimeError(
            "Voie non reconnue : « %s » -> « %s » (confiance %.2f < %.2f). "
            "Preciser la commune ou le nom exact."
            % (recherche, nom, confiance, seuil))
    return res


#: Miroirs Overpass a couverture MONDIALE. `overpass.osm.ch` en a ete retire :
#: il ne sert que la Suisse, et rendait vide — sans erreur — toute requete
#: sur la France ou l'Afrique (mesure le 15/09/2026 sur Dakar : 0 batiment la
#: ou le serveur principal et mail.ru en rendent 36, en 5 s).
_MIROIRS_OVERPASS = (
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)

#: Attente maximale par miroir. La requete demande `[timeout:25]` au serveur :
#: au-dela de 35 s, il ne repondra plus. Le delai QGIS (60 s) faisait perdre
#: une minute par tour sur un miroir muet — mesure le 27/09/2026 : kumi.systems
#: ne repondait plus du tout, 3 tours = 3 minutes pour rien.
DELAI_OVERPASS_MS = 35000

#: Echecs consecutifs par miroir, pour la session : un miroir qui vient de
#: flancher passe en fin de tour, celui qui repond revient en tete.
_echecs_miroirs = {}


def _miroirs_ordonnes():
    """Miroirs du plus fiable au moins fiable ces derniers temps (tri stable :
    a egalite, l'ordre de `_MIROIRS_OVERPASS` est garde)."""
    return sorted(_MIROIRS_OVERPASS, key=lambda u: _echecs_miroirs.get(u, 0))


def _overpass(requete, tours=2, pause=5.0):
    """Interroge Overpass, en refaisant le tour des miroirs s'ils flanchent tous.

    Mesuré le 15/09/2026 : les serveurs publics rendent des 504 au hasard de
    leur charge, et les trois miroirs peuvent échouer ensemble puis répondre
    en 5 s quelques secondes plus tard (Via Margutta, Rome). Un second tour,
    après une courte pause, évite de faire échouer toute une recette pour un
    creux de disponibilité. Un résultat vide n'est pas un échec : il n'est
    pas redemandé.
    """
    for tour in range(max(1, tours)):
        try:
            return _overpass_tour(requete)
        except RuntimeError:
            if tour >= tours - 1:
                raise
            time.sleep(pause)


def _overpass_tour(requete):
    """Un tour des miroirs Overpass, en repliant sur le suivant si l'un flanche.

    Le serveur public rend regulierement un 504 aux heures chargees, et une
    recette de quinze etapes qui echoue a la quatrieme pour cette raison est
    une recette qui n'aboutit jamais : les miroirs ne sont pas un luxe.

    **Un miroir vide n'est pas une reponse.** Mesure sur `overpass.osm.ch` :
    la meme requete rend 0 element, sans erreur, la ou le serveur principal en
    rend un. Un repli qui prendrait ce vide pour argent comptant declarerait
    « voie introuvable » sur une voie qui existe — l'echec le plus couteux
    possible, puisqu'il est silencieux et credible. Un resultat vide fait donc
    passer au miroir suivant ; « introuvable » n'est prononce qu'apres les
    avoir tous vus vides.
    """
    erreurs, vide, brides = [], None, []
    for url in _miroirs_ordonnes():
        hote = url.split("/")[2]
        try:
            reponse = _get_json(url, urllib.parse.urlencode({"data": requete}).encode(),
                                delai_ms=DELAI_OVERPASS_MS)
        except Exception as err:
            erreurs.append("%s : %s" % (hote, err))
            _echecs_miroirs[url] = _echecs_miroirs.get(url, 0) + 1
            continue
        _echecs_miroirs[url] = 0
        if reponse.get("elements"):
            return reponse
        # Overpass annonce un bridage dans `remark`, avec un corps par ailleurs
        # valide et vide. Le prendre pour une reponse ferait dire « voie
        # introuvable » a un serveur qui n'a simplement pas voulu chercher.
        if reponse.get("remark"):
            brides.append("%s : %s" % (hote, reponse["remark"]))
            continue
        vide = reponse
    if brides:
        raise RuntimeError("Overpass a refuse de repondre (debit limite) — "
                           "reessayer dans quelques minutes. %s"
                           % " | ".join(brides))
    if vide is not None:
        return vide
    raise RuntimeError("Overpass injoignable sur %d miroirs : %s"
                       % (len(_MIROIRS_OVERPASS), " | ".join(erreurs)))


def _ligne_fusionnee(lignes):
    """Une seule polyligne continue a partir des troncons OSM d'une voie.

    OSM ne decrit presque jamais une rue par une ligne unique : elle est
    coupee a chaque carrefour, a chaque changement de revetement, et les
    troncons remontent dans un ordre quelconque. Enchainer leurs points bout a
    bout — ce que faisait la version precedente — fabrique une ligne en
    zigzag qui traverse le quartier, et les regards implantes dessus tombent
    hors de la chaussee.

    `mergeLines` recoud ce qui se touche ; ce qui reste separe est un homonyme
    ou un troncon detache, et c'est le plus long qui fait l'axe.
    """
    collection = QgsGeometry.collectGeometry(lignes)
    fusion = collection.mergeLines()
    if fusion.isEmpty():
        fusion = collection
    parties = (fusion.asGeometryCollection() if fusion.isMultipart()
               else [fusion])
    parties = sorted((QgsGeometry(p) for p in parties),
                     key=lambda g: -g.length())
    return parties[0], parties[1:]


def axe_de_rue(nom_voie, commune=None, insee=None, rafraichir=False,
               rayon=1500.0, detail=False):
    """Axe de chaussee d'une voie, dans le systeme du projet, depuis OpenStreetMap.

    L'axe OSM est l'axe de la voie : une conduite posee dessus est centree
    dans la rue par construction. Retourne une `QgsGeometry` de type ligne, ou
    le detail complet de la resolution avec `detail=True`.

    **Le nom est resolu avec tolerance.** Si OSM ne connait pas le nom demande,
    la recherche reprend sur le nom officiel rendu par `voie()`, puis sur le
    seul noyau du nom, type de voie retire. « Impasse Danton » trouve donc
    l'allee Danton — et l'inverse joue aussi : OSM connait « Chemin de
    Champcourt » la ou la BAN ne connait que « Rue de Champcourt ». Aucune des
    deux sources n'a raison seule, d'ou les trois essais.

    **La recherche porte sur un rayon, non sur la commune.** L'ancienne
    version filtrait par `area["ref:INSEE"]`, ce qui coutait deux fois : le
    troncon d'une voie passe en limite communale sortait du filtre, et les
    miroirs Overpass dont l'index de zones est incomplet rendaient un resultat
    vide sans erreur. Le rayon est centre sur le geocodage BAN de la voie.

    **Les trois graphies partent dans la meme requete.** Les essayer l'une
    apres l'autre coutait jusqu'a neuf allers-retours — trois graphies, et
    chacune repliee sur trois miroirs quand la premiere rend vide, a 25 s
    piece. Overpass sait filtrer sur une alternative : une seule requete
    ramene les voies portant l'une quelconque des trois, et le tri se fait
    ici, sur des donnees deja recues.

    Le resultat est mis en cache pour la session : rappeler la fonction avec
    les memes arguments ne refait pas la requete Overpass. Passer
    `rafraichir=True` pour forcer un nouvel appel.
    """
    from . import territoire as terr
    cle = (nom_voie.strip().lower(), (commune or "").strip().lower(),
           insee or "", round(float(rayon)))
    # L'axe est garde en coordonnees du projet : la cle porte donc le systeme.
    # Sauf en Lambert 93, pour relire le cache deja constitue en France.
    systeme = terr.crs_projet().authid()
    if systeme != L93:
        cle = cle + (systeme,)
    if not rafraichir:
        garde = _axes.get(cle) or _cache_axes_lire(cle)
        if garde:
            geom, info = garde
            _axes[cle] = garde
            return (dict(info, axe=QgsGeometry(geom)) if detail
                    else QgsGeometry(geom))

    fiche = voie(nom_voie, commune, insee)

    graphies = []
    for motif in (nom_voie, fiche["nom"], fiche["noyau"]):
        if motif and motif not in graphies:
            graphies.append(motif)
    alternative = "|".join(m.replace('"', "").replace("|", " ") for m in graphies)
    requete = ('[out:json][timeout:25];\n'
               'way[highway][name~"%s",i](around:%.0f,%.6f,%.6f);\n'
               'out geom;' % (alternative, rayon, fiche["lat"], fiche["lon"]))
    elements = _overpass(requete).get("elements") or []
    if not elements:
        raise RuntimeError(
            "Aucune voie nommee %s dans un rayon de %.0f m autour de %s. "
            "Si la voie existe, c'est qu'Overpass n'a rien voulu rendre : "
            "reessayer plus tard, ou elargir `rayon`."
            % (" / ".join(graphies), rayon, fiche["label"]))

    # Une seule voie a la fois : les homonymes du rayon sont ecartes ici.
    par_nom = {}
    for e in elements:
        nom_osm = (e.get("tags") or {}).get("name") or ""
        par_nom.setdefault(nom_osm, []).append(QgsGeometry.fromPolylineXY(
            [_to_projet(p["lon"], p["lat"]) for p in e["geometry"]]))

    def _rang(nom_osm):
        """La graphie OSM la plus proche de la demande gagne, la BAN ensuite."""
        plat = _sans_accents(nom_osm).lower()
        if plat == _sans_accents(nom_voie).lower():
            return (0, 0.0)
        if plat == _sans_accents(fiche["nom"]).lower():
            return (1, 0.0)
        return (2, -_similitude(nom_voie, nom_osm))

    retenu = sorted(par_nom, key=_rang)[0]
    lignes = par_nom[retenu]
    geom, ecartees = _ligne_fusionnee(lignes)
    complet = QgsGeometry.collectGeometry(lignes)

    info = {"demande": nom_voie, "nom_osm": retenu, "graphies": graphies,
            "nom_ban": fiche["nom"], "confiance": fiche["confiance"],
            "homonymes": {n: len(v) for n, v in par_nom.items() if n != retenu},
            "troncons_osm": len(lignes),
            "longueur": round(geom.length(), 1),
            "longueur_totale": round(complet.length(), 1),
            "ecartees": [round(g.length(), 1) for g in ecartees],
            "complet": complet}
    _axes[cle] = (QgsGeometry(geom), info)
    _cache_axes_ecrire(cle, geom, complet, info)
    return dict(info, axe=geom) if detail else geom


# ────────────────────────────────────────────────────────────────── projet

def nouveau_projet(adresse=None, dossier=None, nom=None, fonds=None,
                   demi_emprise=200.0, territoire=None, crs=None):
    """Crée un projet CanaPlan, sans passer par l'assistant.

    Reproduit exactement ce que fait la dernière page de l'assistant, mais
    sans construire la fenêtre. `fonds` accepte les clés de `run_fond_projet`
    ('osm', 'ortho', 'ban', 'noms_voie', 'pci_bati', 'pci_parcelles') ; par
    défaut tout est chargé — dont le bâti, que l'assistant laisse décoché en
    France alors qu'il est indispensable aux branchements.

    `territoire` : 'france' ou 'international'. Sans valeur, le dernier
    territoire choisi (assistant ou `territoire()`), France à défaut. À
    l'international : adresses et bâti OpenStreetMap, photo aérienne Esri ;
    'ban', 'noms_voie' et 'pci_parcelles' n'y ont pas d'équivalent.

    `crs` : système de coordonnées du projet (« EPSG:32628 »). Par défaut
    Lambert 93 en France, et à l'international la zone UTM de l'adresse — il
    faut alors `adresse` ou `crs`. Un système en degrés est refusé : longueurs,
    pentes et cubatures y seraient fausses. Un système qui déforme les
    longueurs de plus de 1 % au chantier est accepté mais signalé dans
    `avertissements`.
    """
    from .projet_bet import _do_save
    from . import territoire as terr
    plugin, iface = _plugin(), _iface()
    projet = QgsProject.instance()

    dossier = _chemin(dossier or os.path.join("~", "Documents", "CanaPlan"))
    os.makedirs(dossier, exist_ok=True)
    nom = nom or "CanaPlan"
    bet = os.path.join(dossier, nom + ".bet")

    # Le territoire d'abord : il décide du service qui géocode l'adresse.
    t = terr.definir(territoire or terr.defaut(), projet)
    from . import mode_affichage
    mode_affichage.definir_mode(mode_affichage.MODE_PROJET, projet)
    infos = {}
    if adresse:
        infos = globals()["adresse"](adresse)
    lon, lat = infos.get("lon"), infos.get("lat")

    if crs:
        systeme = (crs if isinstance(crs, QgsCoordinateReferenceSystem)
                   else QgsCoordinateReferenceSystem(str(crs)))
    else:
        systeme = terr.crs_propose(lon, lat, t)
    if systeme is None:
        raise RuntimeError("Territoire international : passer `adresse` (la zone "
                           "UTM en est déduite) ou `crs`.")
    diag = terr.diagnostic_crs(systeme, lon, lat)
    if diag["motif"] in terr.MOTIFS_BLOQUANTS:
        raise RuntimeError(terr.message_diagnostic(diag, lon, lat))

    canvas = iface.mapCanvas()
    # Le CRS du PROJET, pas seulement celui du canevas : _create_layer en
    # herite pour les couches metier, et un projet neuf reste sinon en 4326.
    projet.setCrs(systeme)
    canvas.setDestinationCrs(systeme)
    plugin.appliquer_territoire()
    if infos:
        # Géocodé avant que le système du projet ne soit fixé : x, y sont
        # recalculés dans le système retenu.
        p = terr.vers_projet(lon, lat, systeme)
        infos["x"], infos["y"] = p.x(), p.y()
        canvas.setExtent(QgsRectangle(infos["x"] - demi_emprise, infos["y"] - demi_emprise,
                                      infos["x"] + demi_emprise, infos["y"] + demi_emprise))
    canvas.refresh()

    with sans_fenetre() as sf:
        plugin.run_fond_projet(fonds if fonds is not None else {})
        _couches("EU")
        _couches("EP")
        erreurs = _do_save(plugin, iface, os.path.join(dossier, nom + "_tmp.gpkg"),
                           bet, silencieux=True)
    return {"bet": bet, "adresse": infos, "erreurs": erreurs or [],
            "territoire": t, "crs": systeme.authid(),
            "deformation_pct": diag["deformation_pct"],
            "avertissements": ([] if diag["ok"]
                               else [terr.message_diagnostic(diag, lon, lat)]),
            "messages": sf.messages,
            "note": "Les fonds WFS (bâti, parcelles) se chargent en tâche de "
                    "fond : interroger etat() jusqu'à leur apparition."}


def territoire(nom=None):
    """Lit ou fixe le territoire : 'france' ou 'international'.

    Sans argument, rend le territoire du projet ouvert, son système de
    coordonnées et le diagnostic de ce système au chantier. Avec un nom, fixe
    le territoire du projet ouvert **et** celui que prendra le prochain
    `nouveau_projet()` — c'est ce qui permet de jouer à l'international une
    recette écrite pour la France :

        api.territoire("international")
        api.recette("projet_sur_voie", adresse="Avenue Cheikh Anta Diop, Dakar", ...)

    Changer le territoire ne change pas le système de coordonnées d'un projet
    existant : le diagnostic rendu dit s'il convient.
    """
    from . import territoire as terr
    projet = QgsProject.instance()
    if nom is not None:
        terr.definir(nom, projet)
        try:
            _plugin().appliquer_territoire()
        except RuntimeError:
            pass
    diag = terr.diagnostic_projet(projet)
    return {"territoire": terr.courant(projet), "defaut": terr.defaut(),
            "crs": projet.crs().authid() or None,
            "deformation_pct": diag["deformation_pct"],
            "crs_ok": diag["ok"], "message": diag["message"] or None,
            "couche_bati": terr.couche_bati(),
            "couche_parcelles": terr.couche_parcelles(),
            # Pour les recettes : `si_non: @terr.hors_france` saute un verbe
            # reserve a la France (tn_mnt) au lieu d'echouer.
            "hors_france": not terr.est_france(projet)}


def enregistrer(chemin=None):
    """Enregistre le projet .bet sans barre de progression ni fenêtre."""
    from qgis.PyQt.QtCore import QSettings
    from .projet_bet import _do_save, _KEY_BET_PATH, _set_current
    plugin, iface = _plugin(), _iface()
    bet = _chemin(chemin or QSettings().value(_KEY_BET_PATH, ""))
    if not bet:
        raise RuntimeError("Aucun projet courant : passer `chemin`.")
    base = os.path.splitext(bet)[0]
    t = time.perf_counter()
    with sans_fenetre() as sf:
        erreurs = _do_save(plugin, iface, base + "_tmp.gpkg", bet, silencieux=True)
    return {"bet": bet, "secondes": round(time.perf_counter() - t, 2),
            "erreurs": erreurs or [], "messages": sf.messages}


def charger(chemin):
    """Charge un projet .bet, sans compte rendu modal."""
    from .projet_bet import load_projet
    with sans_fenetre() as sf:
        load_projet(_plugin(), _iface(), os.path.expanduser(chemin))
    return {"bet": chemin, "messages": sf.messages, "etat": etat()}


# ───────────────────────────────────────────────────────────────── dessin

def implanter_regards(axe, entraxe_max=50.0, tol_axe=0.5):
    """Abscisses des regards le long d'un axe, sans rien dessiner.

    Deux règles, dans cet ordre :

    1. **Un regard à chaque coude** dont l'omission écarterait la conduite de
       plus de `tol_axe` mètres de l'axe réel. Sans cela, la corde d'un long
       tronçon coupe les virages et la conduite sort de la chaussée.
    2. **Puis subdivision** de tout intervalle restant plus long que
       `entraxe_max`, en parts égales.

    `entraxe_max` est bien un maximum, pas un pas fixe : c'est la lecture
    métier de « un regard tous les 50 m ».
    """
    pts = axe.asPolyline()
    longueur = axe.length()
    cumul, pk_sommets = 0.0, [0.0]
    for i in range(1, len(pts)):
        cumul += pts[i - 1].distance(pts[i])
        pk_sommets.append(cumul)

    pk = [0.0, longueur]
    coudes = []
    while True:
        pire = (0.0, None, None)
        for a, b in zip(pk, pk[1:]):
            corde = QgsGeometry.fromPolylineXY(
                [axe.interpolate(a).asPoint(), axe.interpolate(b).asPoint()])
            for p, v in zip(pts, pk_sommets):
                if a + 0.1 < v < b - 0.1:
                    d = corde.distance(QgsGeometry.fromPointXY(p))
                    if d > pire[0]:
                        pire = (d, v, b)
        if pire[0] <= tol_axe:
            break
        pk.insert(pk.index(pire[2]), pire[1])
        coudes.append(pire[1])
        pk.sort()

    final = [pk[0]]
    for a, b in zip(pk, pk[1:]):
        n = max(1, math.ceil((b - a) / entraxe_max))
        final += [a + (b - a) * k / n for k in range(1, n + 1)]
    return {"pk": final, "coudes": sorted(coudes), "longueur": longueur,
            "entraxe_max": max(b - a for a, b in zip(final, final[1:]))}


def tracer_conduite(reseau, axe=None, points=None, entraxe_max=50.0,
                    tol_axe=0.5, vider=False, diametre=None, materiau=None):
    """Trace une conduite et ses regards en un appel.

    Passe par `DrawConduiteTool._add_point`, le point d'entrée d'un clic : le
    snapping, la topologie et les valeurs par défaut (diamètre, matériau) sont
    donc ceux du dessin manuel. La tolérance est imposée en mètres, le zoom
    n'entre pas en jeu.

    Fournir soit `axe` (géométrie ligne, échantillonnée par
    `implanter_regards`), soit `points` (liste de QgsPointXY déjà choisis).

    `diametre` et `materiau` s'appliquent aux conduites tracées par cet appel.
    Ils sont posés dans les valeurs par défaut du plugin le temps du tracé,
    puis rendus à leur état antérieur : pas besoin d'un `config()` préalable
    qui, lui, change le réglage global de la session.
    """
    from .draw_conduite_tool import DrawConduiteTool
    jeu = _couches(reseau)
    if vider:
        for role in ("conduite", "regard"):
            _vider(jeu[role])

    if axe is not None:
        plan = implanter_regards(axe, entraxe_max, tol_axe)
        points = [axe.interpolate(v).asPoint() for v in plan["pk"]]
    else:
        plan = {"pk": None, "coudes": [], "longueur": None}
    if not points or len(points) < 2:
        raise RuntimeError("Il faut au moins deux points.")

    _cadrer(points)
    with _defauts_temporaires("conduite_%s" % reseau.lower(),
                              diametre=diametre, materiau=materiau) as pose:
        with sans_fenetre() as sf, _edition_groupee(jeu["regard"],
                                                    jeu["conduite"]) as ed:
            outil = DrawConduiteTool(_iface().mapCanvas(), reseau, jeu,
                                     tol_m=TOL_SNAP_M, differer_ecriture=True)
            for p in points:
                outil._add_point(p)

    # Le commit a lieu en sortant du `with` : les relectures qui suivent portent
    # donc sur des entites ecrites, pas sur le tampon d'edition.
    if ed.erreurs:
        raise RuntimeError("Trace non enregistre : %s" % " | ".join(ed.erreurs))

    longueurs = [f.geometry().length() for f in jeu["conduite"].getFeatures()]
    return {"regards": jeu["regard"].featureCount(),
            "troncons": len(longueurs),
            "lineaire": round(sum(longueurs), 2),
            "longueur_axe": round(plan["longueur"], 2) if plan["longueur"] else None,
            "entraxes": [round(v, 2) for v in longueurs],
            "coudes_ajoutes": [round(v, 1) for v in plan["coudes"]],
            "diametre": pose.get("diametre"), "materiau": pose.get("materiau"),
            "messages": sf.messages}


def _axes_continus(reseau_geom):
    """Le reseau decoupe en polylignes continues, support des abscisses."""
    fusion = reseau_geom.mergeLines()
    if fusion.isEmpty():
        fusion = reseau_geom
    if fusion.isMultipart():
        parts = [QgsGeometry.fromPolylineXY([QgsPointXY(p) for p in ligne])
                 for ligne in fusion.asMultiPolyline()]
    else:
        parts = [fusion]
    return [a for a in parts if a.length() > 0]


def _index_parcelles(nom_couche):
    """(index, {fid: geometrie}) de la couche parcellaire, ou None si absente."""
    if not nom_couche:
        return None
    for c in QgsProject.instance().mapLayers().values():
        if c.name() == nom_couche and hasattr(c, "getFeatures"):
            geoms = {f.id(): QgsGeometry(f.geometry()) for f in c.getFeatures()
                     if not f.geometry().isEmpty()}
            return QgsSpatialIndex(c.getFeatures()), geoms
    return None


def _vrai(feature, champ):
    """Vrai si `champ` existe sur l'entite et vaut vrai — absent, c'est faux."""
    if champ not in feature.fields().names():
        return False
    v = feature[champ]
    if _vide(v):
        return False
    return v in (True, 1, "true", "True", "t", "1", "oui")


def _tangente(axe, s, pas=0.5):
    """Vecteur unitaire de l'axe en s, lu sur un petit arc de part et d'autre."""
    long_axe = axe.length()
    a = axe.interpolate(max(0.0, s - pas)).asPoint()
    b = axe.interpolate(min(long_axe, s + pas)).asPoint()
    dx, dy = b.x() - a.x(), b.y() - a.y()
    norme = math.hypot(dx, dy)
    if norme == 0:
        return 1.0, 0.0
    return dx / norme, dy / norme


def _espacer_piquages(cibles, axes, couche_regard, ecart_min, garde_regard,
                      autres_reseaux=(), ecart_reseau=0.0, portee=None):
    """Ecarte les piquages entre eux et des chambres, sur place.

    Une seule passe en avancant : les cibles sont triees par abscisse, et
    chaque piquage est repousse juste au-dela de ce que le precedent et les
    chambres interdisent. Repousser vers l'aval plutot que de choisir le cote
    le plus proche garde l'ordre des branchements identique a l'ordre des
    maisons — c'est lui que la renumerotation suit ensuite.

    `autres_reseaux` : arrivees des branchements des autres reseaux, tenues a
    `ecart_reseau` quand elles sont a moins de `portee` de l'axe. Sur des
    conduites paralleles, deux branchements de la meme maison seraient sinon
    confondus. Le decalage va vers l'aval s'il reste dans le front de rue de
    la cible (`c["front"]`), vers l'amont sinon.
    """
    if not (ecart_min or garde_regard or (ecart_reseau and autres_reseaux)):
        return
    # (abscisse interdite, garde, repli possible vers l'amont)
    interdits = {i: [] for i in range(len(axes))}
    if garde_regard:
        for f in couche_regard.getFeatures():
            if f.geometry().isEmpty():
                continue
            g = f.geometry()
            i = min(range(len(axes)), key=lambda k: axes[k].distance(g))
            if axes[i].distance(g) <= garde_regard:
                interdits[i].append((axes[i].lineLocatePoint(g), garde_regard, False))
    if ecart_reseau:
        for p in autres_reseaux:
            g = QgsGeometry.fromPointXY(p)
            i = min(range(len(axes)), key=lambda k: axes[k].distance(g))
            if portee is None or axes[i].distance(g) <= portee:
                interdits[i].append((axes[i].lineLocatePoint(g), ecart_reseau, True))
    for i in interdits:
        interdits[i].sort()

    cibles.sort(key=lambda c: (c["axe"], c["s"]))
    precedent = {}
    for c in cibles:
        i, s = c["axe"], c["s"]
        plancher = precedent[i] + ecart_min if i in precedent else 0.0
        s = max(s, plancher)
        front = c.get("front")
        for sr, garde, repli in interdits[i]:
            if abs(s - sr) >= garde:
                continue
            s_aval, s_amont = sr + garde, sr - garde
            if (repli and front is not None and s_amont >= plancher
                    and not front[0] <= s_aval <= front[1]
                    and front[0] <= s_amont <= front[1]):
                s = s_amont
            else:
                s = s_aval
        s = min(max(s, 0.0), axes[i].length())
        c["s"] = s
        precedent[i] = s


def _arrivee_branchement(pa, axe, s, bati, parcelles, distance_max):
    """Point d'arrivee du branchement : limite de parcelle, sinon façade.

    Le rayon part du piquage perpendiculairement a l'axe, vers le bâtiment, et
    s'arrete a la **premiere** limite rencontree : c'est celle qui donne sur la
    rue. Le tabouret se pose en limite de propriete, pas contre le mur.

    La parcelle est ecartee quand elle contient deja le piquage — elle borde
    alors l'axe, et la premiere limite trouvee serait celle du fond, derriere
    la maison. Le repli est la façade, qui reste dans le bon sens.

    Rend `(point, sur_parcelle)`, ou `(None, False)` si rien n'est atteint dans
    `distance_max`.
    """
    tx, ty = _tangente(axe, s)
    nx, ny = -ty, tx
    centre = bati.centroid().asPoint()
    if (centre.x() - pa.x()) * nx + (centre.y() - pa.y()) * ny < 0:
        nx, ny = -nx, -ny
    portee = distance_max + 1.0
    rayon = QgsGeometry.fromPolylineXY(
        [pa, QgsPointXY(pa.x() + nx * portee, pa.y() + ny * portee)])

    def premier_croisement(surface):
        bord = QgsGeometry(surface.constGet().boundary())
        touche = rayon.intersection(bord)
        if touche.isEmpty():
            return None
        pts = [QgsPointXY(v) for v in touche.vertices()]
        return min(pts, key=pa.distance) if pts else None

    if parcelles is not None:
        index, geoms = parcelles
        centre_geom = bati.centroid()
        pa_geom = QgsGeometry.fromPointXY(pa)
        for pid in index.intersects(centre_geom.boundingBox().buffered(1.0)):
            if not geoms[pid].contains(centre_geom):
                continue
            if geoms[pid].contains(pa_geom):
                break
            pt = premier_croisement(geoms[pid])
            if pt is not None and pa.distance(pt) <= distance_max:
                return pt, True
            break

    pt = premier_croisement(bati)
    if pt is None:
        ligne = bati.shortestLine(QgsGeometry.fromPointXY(pa)).asPolyline()
        pt = QgsPointXY(ligne[0]) if ligne else None
    if pt is None or pa.distance(pt) > distance_max:
        return None, False
    return pt, False


def tracer_branchement_libre(reseau, points, cote_piquage=None, diametre=None,
                             materiau=None):
    """Trace un branchement NON RACCORDÉ : sans piquage sur une conduite.

    Pour représenter un branchement ou une antenne quand on ne connaît pas
    fiablement le réseau existant. `points` : au moins deux points (QgsPointXY
    ou [x, y]) ; le premier est le départ, le dernier reçoit le tabouret
    (EU/EP) ou le terminal (AEP). Comme au tracé à la main : `id_conduite` et
    `pk_debut` restent NULL, `sens` porte la marque « libre -> ouvrage », aucun
    robinet n'est posé en AEP.

    `cote_piquage` : cote de fil d'eau au départ (m NGF), facultative ; sans
    elle la cubature retient la profondeur du tabouret sur toute la longueur.
    `diametre` et `materiau` ne valent que pour ce tracé, comme ailleurs.

    Rien ne le raccorde ensuite, même si une conduite passe sous son départ.
    Pour le raccorder : outil Déplacer, piquage glissé sur la conduite.
    """
    from .draw_branchement_tool import DrawBranchementTool
    pts = [p if isinstance(p, QgsPointXY) else QgsPointXY(p[0], p[1])
           for p in (points or [])]
    if len(pts) < 2:
        raise RuntimeError("Il faut au moins deux points.")
    jeu = _couches(reseau)
    _cadrer(pts)
    avant = jeu["branchement"].featureCount()
    with _defauts_temporaires("branchement_%s" % reseau.lower(),
                              diametre=diametre, materiau=materiau) as pose:
        with sans_fenetre() as sf, _edition_groupee(jeu["tabouret"],
                                                    jeu["branchement"]) as ed:
            outil = DrawBranchementTool(_iface().mapCanvas(), reseau, jeu,
                                        tol_m=TOL_SNAP_M, differer_ecriture=True)
            outil.libre_depart = True
            outil.cote_libre = None if cote_piquage is None else float(cote_piquage)
            outil.snapped_points = list(pts)
            outil.points = list(pts)
            outil._finish()
    if ed.erreurs:
        raise RuntimeError("Trace non enregistre : %s" % " | ".join(ed.erreurs))
    if jeu["branchement"].featureCount() <= avant:
        raise RuntimeError("Branchement non créé (refus topologique).")
    f = max(jeu["branchement"].getFeatures(), key=lambda x: x.id())
    return {"id": f.id(), "longueur": round(f.geometry().length(), 2),
            "cote_piquage": cote_piquage, "diametre": pose.get("diametre"),
            "materiau": pose.get("materiau"), "messages": sf.messages}


def creer_branchements(reseau, distance_max=10.0, couche_bati="PCI - Bati",
                       vider=False, diametre=None, materiau=None,
                       couche_parcelles="PCI - Parcelles", front_min=1.0,
                       ecart_min=1.0, garde_regard=0.5, ecart_reseau=1.0,
                       branchement_min=0.1):
    """Un branchement centré par bâtiment riverain, jusqu'à la limite de parcelle.

    Chaque bâtiment à moins de `distance_max` du réseau reçoit un branchement
    perpendiculaire à la conduite, piqué **au milieu de son front de rue** et
    arrêté sur la **limite de sa parcelle** côté voie, où le tabouret est posé.
    L'écriture passe par `DrawBranchementTool._finish` : tabouret, contrôle
    topologique, cote de piquage et attributs restent ceux du tracé manuel.

    `diametre` et `materiau`, comme pour `tracer_conduite`, ne valent que pour
    les branchements créés par cet appel.

    **Le front de rue remplace le point le plus proche.** Piquer au point le
    plus proche du bâti donnait le bon branchement pour une maison isolée et un
    faux pour deux mitoyens : leur point le plus proche est le *coin qu'ils
    partagent*, donc un piquage commun, deux branchements superposés et un
    tabouret sans nom. Projeter l'emprise du bâtiment sur l'axe donne son front
    de rue `[s_min, s_max]` ; piquer en son milieu sépare les mitoyens par
    construction, puisque leurs fronts diffèrent, et pose le branchement
    perpendiculairement, comme sur le terrain.

    **Un bâtiment sans front de rue n'est pas riverain.** Ceux de la voie
    transversale, au carrefour où s'arrête le chantier, sont proches du réseau
    mais pas le long : leur emprise entière se projette sur le nœud terminal,
    et leur front vaut zéro. Le seuil `front_min` lit cet effondrement — ce
    n'est pas une marge de distance, mais la différence entre border la rue et
    se trouver après son bout. `front_min=0` rend le comportement d'avant, où
    la rue voisine se faisait raccorder au chantier.

    Deux garde-fous ferment ce que le centrage laisse ouvert : `ecart_min`
    écarte deux piquages trop voisins (des mitoyens de même largeur peuvent
    tomber à quelques décimètres), `garde_regard` interdit de piquer sur une
    chambre. Ils déplacent le piquage le long de la conduite, jamais le
    tabouret, qui reste en face du bâtiment.

    `ecart_reseau` tient chaque piquage à cette distance (1 m) d'un
    branchement d'un AUTRE réseau qui dessert la même façade : sans lui, un
    réseau EU tracé après l'AEP sur une conduite parallèle superpose ses
    branchements aux siens. `ecart_reseau=0` rend le comportement d'avant.
    Même règle que la Magic Box (`branchements_auto`).

    `branchement_min` (0,10 m, seuil de la Magic Box) écarte un branchement
    plus court : conduite tracée contre la façade ou la limite de parcelle,
    le tabouret tomberait sur le piquage (0,29 m mesuré à 0,30 m d'une
    façade). La cause et la longueur sont rendues dans `batis_ecartes`.
    `branchement_min=0` rend le comportement d'avant.

    `couche_parcelles` absente ou introuvable, le branchement s'arrête sur la
    façade : c'est le repli, pas le défaut — le tabouret se pose en limite de
    propriété, et c'est la parcelle qui la porte.
    """
    from .draw_branchement_tool import DrawBranchementTool
    from . import territoire as terr
    # Noms français traduits vers le territoire du projet : « PCI - Bati »
    # devient « OSM - Bati » à l'international, où il n'y a pas de parcelles
    # — le tabouret s'arrête alors sur la façade, le repli prévu ci-dessus.
    couche_bati = terr.nom_couche(couche_bati)
    couche_parcelles = terr.nom_couche(couche_parcelles) if couche_parcelles else None
    jeu = _couches(reseau)
    if vider:
        for role in ("branchement", "tabouret"):
            _vider(jeu[role])
        if reseau == "AEP":
            # Les robinets de branchement sont des noeuds de la conduite : vider
            # les branchements les laissait orphelins, ils s'accumulaient a
            # chaque relance et bloquaient les piquages suivants (garde_regard).
            from .aep_topo import synchroniser_robinets
            synchroniser_robinets(jeu)

    bati = None
    for c in QgsProject.instance().mapLayers().values():
        if c.name() == couche_bati:
            bati = c
            break
    if bati is None:
        raise RuntimeError("Couche « %s » absente : charger le bâti "
                           "(fonds('pci_bati')) et attendre la fin du "
                           "téléchargement (attendre_fonds)." % couche_bati)
    if bati.crs() != jeu["conduite"].crs():
        raise RuntimeError("Couche « %s » en %s, réseau en %s : les distances "
                           "seraient fausses. Recharger le bâti dans le système "
                           "du projet." % (couche_bati, bati.crs().authid(),
                                          jeu["conduite"].crs().authid()))

    reseau_geom = QgsGeometry.unaryUnion(
        [f.geometry() for f in jeu["conduite"].getFeatures()])
    if reseau_geom.isEmpty():
        raise RuntimeError("Aucune conduite %s : tracer le réseau d'abord." % reseau)

    # Le reseau se lit en axes continus : un chantier lineaire en donne un,
    # un reseau ramifie un par branche. L'abscisse curviligne n'a de sens que
    # sur une branche, d'ou le decoupage plutot qu'une geometrie unique.
    axes = _axes_continus(reseau_geom)
    parcelles = _index_parcelles(couche_parcelles)

    cibles, ecartes = [], []
    for f in bati.getFeatures(QgsFeatureRequest(
            reseau_geom.buffer(distance_max, 8).boundingBox())):
        g = f.geometry()
        if g.distance(reseau_geom) > distance_max:
            continue
        if _vrai(f, "construction_legere"):
            ecartes.append({"bati": f.id(), "cause": "construction legere"})
            continue

        i_axe = min(range(len(axes)), key=lambda k: axes[k].distance(g))
        axe = axes[i_axe]
        bornes = [axe.lineLocatePoint(QgsGeometry.fromPointXY(QgsPointXY(v)))
                  for v in g.vertices()]
        if not bornes:
            continue
        s_min, s_max = min(bornes), max(bornes)
        if s_max - s_min < front_min:
            ecartes.append({"bati": f.id(),
                            "cause": "sans front de rue (%.1f m) : bati hors "
                                     "de l'emprise du chantier"
                                     % (s_max - s_min)})
            continue
        cibles.append({"bati": f.id(), "geom": QgsGeometry(g),
                       "axe": i_axe, "s": 0.5 * (s_min + s_max),
                       "s0": 0.5 * (s_min + s_max),
                       "front": (s_min, s_max)})

    # Piquages : d'abord ecartes les uns des autres, des chambres et des
    # branchements des autres reseaux, ensuite seulement projetes. Deplacer le
    # piquage ne deplace pas le tabouret : le branchement s'incline un peu, il
    # ne change pas de maison.
    from .magic_branchements import _arrivees_autres_reseaux
    _espacer_piquages(cibles, axes, jeu["regard"], ecart_min, garde_regard,
                      _arrivees_autres_reseaux(jeu["branchement"]),
                      ecart_reseau, portee=distance_max + 2.0)

    ecart_non_tenu = []
    trop_courts = {}        # bâtiment -> longueur du branchement écarté
    for c in cibles:
        axe = axes[c["axe"]]
        c["pa"] = QgsPointXY(axe.interpolate(c["s"]).asPoint())
        c["pb"], c["sur_parcelle"] = _arrivee_branchement(
            c["pa"], axe, c["s"], c["geom"], parcelles, distance_max)
        if c["pb"] is not None and c["pa"].distance(c["pb"]) < branchement_min:
            trop_courts[c["bati"]] = c["pa"].distance(c["pb"])
            c["pb"] = None
        if c["pb"] is None and abs(c["s"] - c["s0"]) > 1e-6:
            # Le decalage (ecart entre piquages, chambre, autre reseau) a pousse
            # le rayon hors de la parcelle : mieux vaut un piquage proche d'un
            # autre que pas de branchement du tout. On revient au centre du
            # front de rue, et on le dit.
            pa0 = QgsPointXY(axe.interpolate(c["s0"]).asPoint())
            pb0, sur0 = _arrivee_branchement(pa0, axe, c["s0"], c["geom"],
                                             parcelles, distance_max)
            if pb0 is not None and pa0.distance(pb0) < branchement_min:
                trop_courts[c["bati"]] = pa0.distance(pb0)
            elif pb0 is not None:
                c["s"], c["pa"], c["pb"], c["sur_parcelle"] = c["s0"], pa0, pb0, sur0
                trop_courts.pop(c["bati"], None)
                ecart_non_tenu.append(c["bati"])
    # Le repli ne doit pas recreer ce que l'espacement interdit : deux piquages
    # du reseau a moins de `ecart_min`, ou un piquage sur une chambre.
    if ecart_non_tenu:
        chambres = [f.geometry() for f in jeu["regard"].getFeatures()
                    if not f.geometry().isEmpty()]
        for c in cibles:
            if c["bati"] not in ecart_non_tenu or c["pb"] is None:
                continue
            voisins = [o["s"] for o in cibles if o is not c
                       and o["pb"] is not None and o["axe"] == c["axe"]]
            pa_geom = QgsGeometry.fromPointXY(c["pa"])
            if (ecart_min and any(abs(c["s"] - s) < ecart_min - 1e-6 for s in voisins))                     or (garde_regard and any(pa_geom.distance(g) < garde_regard - 1e-6
                                             for g in chambres)):
                c["pb"] = None
                c["cause_repli"] = True
                ecart_non_tenu.remove(c["bati"])
    retenus = [c for c in cibles if c["pb"] is not None]
    for c in cibles:
        if c["pb"] is None and c.get("cause_repli"):
            ecartes.append({"bati": c["bati"],
                            "cause": "piquage impossible sans empieter sur un "
                                     "autre branchement (ecart_min) ou une "
                                     "chambre (garde_regard)"})
            continue
        if c["pb"] is None and c["bati"] in trop_courts:
            ecartes.append({"bati": c["bati"],
                            "cause": "branchement de %.2f m, sous le minimum "
                                     "de %.2f m (branchement_min) : conduite "
                                     "contre la façade ou la limite de parcelle"
                                     % (trop_courts[c["bati"]], branchement_min)})
            continue
        if c["pb"] is None:
            facade = c["geom"].distance(QgsGeometry.fromPointXY(c["pa"]))
            ecartes.append({"bati": c["bati"],
                            "cause": "ni limite de parcelle ni façade dans "
                                     "l'axe du piquage a moins de %.1f m "
                                     "(façade la plus proche a %.1f m)"
                                     % (distance_max, facade)})

    faits, echecs = 0, []
    with _defauts_temporaires("branchement_%s" % reseau.lower(),
                              diametre=diametre, materiau=materiau) as pose,             sans_fenetre() as sf, _edition_groupee(jeu["tabouret"],
                                                     jeu["branchement"]) as ed:
        for c in retenus:
            fid, pa, pb = c["bati"], c["pa"], c["pb"]
            _cadrer([pa, pb], marge=5.0)
            outil = DrawBranchementTool(_iface().mapCanvas(), reseau, jeu,
                                        tol_m=TOL_SNAP_M, differer_ecriture=True)
            res = outil._snap_to_conduite(pa)
            if not res:
                echecs.append({"bati": fid, "cause": "piquage impossible"})
                continue
            outil.snapped_points = [res[0], pb]
            outil.points = [pa, pb]
            outil.id_conduite, outil.pk_debut = res[1], res[2]
            avant = jeu["branchement"].featureCount()
            outil._finish()
            if jeu["branchement"].featureCount() > avant:
                faits += 1
            else:
                echecs.append({"bati": fid, "cause": "refus topologique"})

    # Un echec de commit groupe perdrait la pose entiere en silence : il rejoint
    # `echecs`, que l'`attendu` des recettes controle deja.
    for err in ed.erreurs:
        echecs.append({"bati": None, "cause": "commit refuse : %s" % err})

    # Zéro bâtiment à portée n'est pas un résultat, c'est presque toujours un
    # bâti chargé ailleurs que le réseau : le fond se télécharge sur l'emprise
    # de la carte à la création du projet, autour de l'adresse, alors que
    # `axe_de_rue` peut retenir un autre tronçon d'une voie longue (Pearl
    # Street à Boulder : bâti autour du Mall, axe 2 km plus à l'est, zéro
    # branchement et aucun message). On le dit.
    # Même silence quand les façades sont juste au-delà du seuil : les rues
    # larges le sont souvent hors de France (Oderberger Straße à Berlin :
    # 52 bâtiments entre 15 et 20 m de l'axe, zéro branchement à 15 m, 53 à 25 m).
    avertissements = []
    if faits == 0:
        emprise_reseau = reseau_geom.boundingBox()
        emprise_reseau.grow(distance_max)
        bati_extent = bati.extent()
        bati_extent.combineExtentWith(bati.dataProvider().extent())
        if not bati_extent.intersects(emprise_reseau):
            avertissements.append(
                "Aucun bâtiment de « %s » à moins de %.0f m du réseau : la couche "
                "ne couvre pas le réseau. Cadrer la carte sur le réseau, "
                "recharger le bâti (fonds('pci_bati') puis attendre_fonds) et "
                "relancer." % (couche_bati, distance_max))
        elif trop_courts:
            # Les bâtiments sont à portée : le conseil « rue large » serait faux.
            avertissements.append(
                "Aucun branchement : %d bâtiment(s) écarté(s), branchement plus "
                "court que %.2f m (branchement_min) — la conduite longe la "
                "façade ou la limite de parcelle. Détail dans batis_ecartes."
                % (len(trop_courts), branchement_min))
        else:
            portee = 2.0 * distance_max
            au_dela = sorted(
                d for d in (f.geometry().distance(reseau_geom)
                            for f in bati.getFeatures(QgsFeatureRequest(
                                reseau_geom.buffer(portee, 8).boundingBox())))
                if distance_max < d <= portee)
            if au_dela:
                # Le seuil conseillé couvre les trois quarts des façades vues
                # au-delà, arrondi au mètre supérieur, plus une marge de 1 m.
                conseil = math.ceil(au_dela[min(len(au_dela) - 1,
                                                int(0.75 * len(au_dela)))]) + 1
                avertissements.append(
                    "Aucun branchement : %d bâtiment(s) de « %s » entre %.0f et "
                    "%.0f m du réseau, façades en retrait (rue large). Relancer "
                    "avec distance_max=%d." % (len(au_dela), couche_bati,
                                               distance_max, portee, conseil))
            else:
                avertissements.append(
                    "Aucun branchement : aucun bâtiment de « %s » à moins de "
                    "%.0f m du réseau." % (couche_bati, portee))

    lb = [f.geometry().length() for f in jeu["branchement"].getFeatures()]
    return {"batis_retenus": len(retenus), "batis_ecartes": ecartes,
            "avertissements": avertissements,
            "sur_limite_parcelle": sum(1 for c in retenus if c["sur_parcelle"]),
            "branchements": faits,
            "tabourets": jeu["tabouret"].featureCount(),
            "lineaire": round(sum(lb), 2),
            "longueur_min": round(min(lb), 2) if lb else None,
            "longueur_max": round(max(lb), 2) if lb else None,
            "diametre": pose.get("diametre"), "materiau": pose.get("materiau"),
            "ecart_non_tenu": ecart_non_tenu,
            "echecs": echecs, "messages": sf.messages}


class _edition_groupee:
    """Tient une session d'édition ouverte sur plusieurs couches, le temps d'une pose.

    Les outils de dessin sont écrits pour la souris : chaque entité ouvre sa
    session, l'écrit et la referme, ce qui est le bon geste pour un branchement
    isolé. Répété en pose de masse, ce couple domine tout le reste — profilé sur
    22 branchements, `startEditing` et `commitChanges` valent 46 appels et 5,0 s
    des 7,1 s de `creer_branchements`, quand le calcul géométrique en coûte
    0,004. Une session par couche au lieu d'une par entité ramène 46 couples à 2.

    Ce que le regroupement ne change pas : `getFeatures` et `featureCount` sur
    une couche en édition voient le tampon, entités non commitées comprises.
    Le contrôle topologique de `_finish` (qui cherche le tabouret qu'il vient de
    poser) et le compteur avant/après de `creer_branchements` gardent donc le
    même comportement.

    Le commit a lieu dans `__exit__`, donc aussi quand le bloc sort sur
    exception : ce qui a été posé avant l'échec est conservé, comme avec les
    commits unitaires. Un `rollBack` serait plus propre en apparence, mais
    changerait la sémantique sans qu'on l'ait demandé.

    Les couches déjà en édition à l'entrée sont laissées telles quelles et ne
    sont pas commitées en sortie : la session appartient alors à quelqu'un
    d'autre — un utilisateur qui édite à la main, par exemple — et ce n'est pas
    à une pose scriptée de valider son travail en cours.
    """

    def __init__(self, *couches):
        self.couches = couches
        self.ouvertes = []
        self.erreurs = []

    def __enter__(self):
        for c in self.couches:
            if not c.isEditable():
                c.startEditing()
                self.ouvertes.append(c)
        return self

    def __exit__(self, exc_type, exc, tb):
        for c in self.ouvertes:
            if not c.commitChanges():
                self.erreurs.append("%s : %s" % (c.name(), "; ".join(c.commitErrors())))
        return False


class _defauts_temporaires:
    """Pose diamètre et matériau par défaut le temps d'un tracé, puis les rend.

    Les outils de dessin lisent le diamètre et le matériau dans les réglages
    du plugin, pas dans leurs arguments : c'est la couture, et on ne la
    contourne pas. Mais un pilotage ne doit pas laisser la session modifiée
    derrière lui — d'où la restauration en sortie, y compris sur exception.
    """

    def __init__(self, cle, diametre=None, materiau=None):
        self.cle = cle
        self.pose = {}
        # None ou "" : garder la valeur de la Configuration. Les recettes
        # declarent "" (et pas null, qui voudrait dire « a fournir ») pour
        # que chaque reseau prenne ses propres defauts — EP 311, AEP 110 FD.
        if diametre not in (None, ""):
            # Depuis Processing, les parametres de recette arrivent en texte.
            if isinstance(diametre, str):
                try:
                    diametre = int(float(diametre.replace(",", ".")))
                except ValueError:
                    raise RuntimeError("Diametre illisible : %r" % diametre)
            self.pose["diametre"] = diametre
        if materiau not in (None, ""):
            self.pose["materiau"] = materiau
        self.avant = None

    def __enter__(self):
        courant = config()["defauts"]
        if self.pose and self.cle in courant:
            self.avant = dict(courant[self.cle])
            config(defauts={self.cle: self.pose})
        return dict(courant.get(self.cle, {}), **self.pose)

    def __exit__(self, *exc):
        if self.avant is not None:
            config(defauts={self.cle: self.avant})
        return False


def _vider(couche):
    ids = [f.id() for f in couche.getFeatures()]
    if ids:
        couche.startEditing()
        couche.deleteFeatures(ids)
        couche.commitChanges()


# ───────────────────────────────────────────────────── numérotation et cotes

def extremites(reseau, pres_de=None, portee_repere=2000.0):
    """Les deux regards d'extremite du reseau, orientes par l'exutoire.

    `pres_de` designe le point de raccordement — l'exutoire, presque toujours
    le collecteur de la voie voisine : « a partir du chemin de Champcourt »
    ne dit pas ou passe le reseau, mais par ou il s'en va. L'extremite la plus
    proche de ce repere devient `aval`, l'autre `amont`.

    Il accepte une `QgsGeometry` (l'axe rendu par `axe_de_rue`), un couple
    [x, y] en Lambert 93, ou un nom de voie — « Rue de Champcourt, Cusset » —
    resolu par `voie()` puis `axe_de_rue()`.

    **Le sens vient de l'exutoire, jamais du terrain.** Le TN a longtemps servi
    de repli — l'extremite la plus basse faisait l'aval — au motif qu'un reseau
    gravitaire s'en va par le bas. C'est une correlation, pas une cause : un
    collecteur remonte sous une rue qui descend des que l'exutoire est en haut,
    et le reseau se trouvait alors cote a l'envers sans un mot. Le terrain ne
    tranche plus rien ici. Faute de repere, le nord fait l'amont — convention
    arbitraire, annoncee comme telle dans `repere`, a corriger en nommant
    l'exutoire.

    **Un repere invraisemblable est refuse.** « Rue de Venise » sans commune se
    resout sur une homonyme a 348 km, et l'orientation se joue alors sur l'ecart
    entre deux distances de 348 km, c'est-a-dire sur du bruit — les deux
    extremites sortent dans l'ordre du hasard. Au-dela de `portee_repere` metres
    du reseau, l'appel echoue en demandant la commune plutot que de rendre une
    orientation tiree au sort. Un exutoire est par nature mitoyen du chantier.

    Rend les noms des deux regards tels qu'ils sont **avant** renumerotation :
    les passer a `renumeroter(de=..., vers=...)` oriente la numerotation dans
    le sens de l'ecoulement.
    """
    jeu = _couches(reseau)
    conduite, regard = jeu["conduite"], jeu["regard"]
    regards = list(regard.getFeatures())
    if len(regards) < 2:
        raise RuntimeError("Il faut au moins deux regards.")

    ordre = _chaine_regards(conduite, regard)
    if len(ordre) < 2:
        ordre = sorted(regards, key=lambda f: -f.geometry().asPoint().y())
    a, b = ordre[0], ordre[-1]

    repere, geom = None, None
    if isinstance(pres_de, QgsGeometry):
        repere, geom = "geometrie fournie", pres_de
    elif isinstance(pres_de, (list, tuple)) and len(pres_de) == 2:
        repere = "point %s" % (list(pres_de),)
        geom = QgsGeometry.fromPointXY(
            QgsPointXY(float(pres_de[0]), float(pres_de[1])))
    elif isinstance(pres_de, str) and pres_de.strip():
        nom_voie, _, commune = pres_de.partition(",")
        # Le nom brut, pas celui redresse par la BAN : `axe_de_rue` essaie les
        # deux, et c'est souvent la graphie de l'usager qu'OSM porte.
        d = axe_de_rue(nom_voie.strip(), commune.strip() or None, detail=True)
        # Un repere se prend entier : une voie coupee en troncons disjoints
        # verrait sinon son seul plus long morceau servir de reference, et le
        # raccordement se ferait a l'autre bout du quartier.
        geom = d["complet"]
        repere = "%s (%s, %.0f m)" % (d["nom_osm"], d["demande"],
                                      d["longueur_totale"])

    if geom is not None:
        da, db = geom.distance(a.geometry()), geom.distance(b.geometry())
        # Un repere hors de portee n'oriente rien : l'ecart entre `da` et `db`
        # y devient negligeable devant les deux, et le tri sort au hasard.
        if portee_repere and min(da, db) > portee_repere:
            raise RuntimeError(
                "Repere de raccordement « %s » resolu a %.0f km du reseau : "
                "c'est une homonyme, pas l'exutoire du chantier. Preciser la "
                "commune — par exemple « Rue de Venise, Vichy »."
                % (repere, min(da, db) / 1000.0))
        if da < db:
            a, b, da, db = b, a, db, da
        distances = (round(da, 2), round(db, 2))
    else:
        # Le nord est une convention, pas une mesure : il est annonce comme
        # tel. Le TN ne sert plus de repli — voir la docstring.
        repere = "nord (convention, exutoire non precise)"
        a, b = sorted([a, b], key=lambda f: -f.geometry().asPoint().y())
        distances = (None, None)

    # Les identifiants en plus des noms : au sortir de `tracer_conduite` les
    # regards ne sont pas encore nommes, et `@ext.amont` ne valait que NULL.
    return {"amont": a["nom"], "aval": b["nom"],
            "amont_fid": a.id(), "aval_fid": b.id(),
            "nommes": not (_vide(a["nom"]) or _vide(b["nom"])),
            "repere": repere,
            "distance_amont": distances[0], "distance_aval": distances[1],
            "regards": len(regards)}


def renumeroter(reseau, prefixe_regard=None, prefixe_tabouret=None, depart=1,
                de=None, vers=None, piquages=True, prefixe_piquage=None):
    """Renumérote regards, tabourets et piquages de l'amont vers l'aval.

    Piquages (EU/EP) : `P01`, `P02`… écrits dans le champ `piquage` du
    branchement, dans l'ordre des branchements le long du chemin (le même que
    celui des tabourets). `piquages=False` les laisse tels quels ;
    `prefixe_piquage` change le « P ». En AEP rien à faire : le piquage est le
    robinet de branchement, déjà numéroté (`RB01`…).

    Appelle l'outil du plugin, donc hérite de sa numérotation en parcours de
    graphe et de l'ordonnancement des tabourets par abscisse curviligne
    mesurée depuis `de`. `de` et `vers` designent chacun un regard, par son nom ou par
    son identifiant (`amont_fid` / `aval_fid` de `extremites`) ; à défaut, les
    deux extrémités du réseau sont prises (le nord comme amont).

    Fournir l'un sans l'autre, ou un repere vide, est refuse : le repli
    silencieux sur le nord faisait passer une orientation demandee pour une
    orientation appliquee.
    """
    from . import renommer_tool as rt
    jeu = _couches(reseau)
    regards = list(jeu["regard"].getFeatures())
    if len(regards) < 2:
        raise RuntimeError("Il faut au moins deux regards.")

    def _regard(repere):
        if isinstance(repere, int) and not isinstance(repere, bool):
            for f in regards:
                if f.id() == repere:
                    return f
            raise RuntimeError("Regard d'identifiant %d introuvable." % repere)
        for f in regards:
            if f["nom"] == repere:
                return f
        raise RuntimeError("Regard « %s » introuvable." % repere)

    vide_de, vide_vers = _vide(de), _vide(vers)
    if vide_de != vide_vers:
        raise RuntimeError(
            "`de` et `vers` vont par paire : %s est renseigne, l'autre non."
            % ("de" if not vide_de else "vers"))
    if not vide_de:
        amont, aval = _regard(de), _regard(vers)
        if amont.id() == aval.id():
            raise RuntimeError("`de` et `vers` designent le meme regard.")
    else:
        # Seuls les nœuds du graphe (extrémités de tronçon) peuvent servir
        # d'extrémités : un robinet de branchement AEP, posé au milieu d'un
        # tronçon, n'en est pas un et ne mène nulle part.
        from .graph_utils import build_graph
        graphe, _r = build_graph(jeu["conduite"], jeu["regard"])
        candidats = [f for f in regards if f.id() in graphe] or regards
        tri = sorted(candidats, key=lambda f: -f.geometry().asPoint().y())
        amont, aval = tri[0], tri[-1]

    defauts = rt._DEFAULTS.get(reseau, rt._DEFAULTS["EU"])

    class _Prefixes:
        def __init__(self, *_a, **_k):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted
        regard_prefix = property(lambda s: prefixe_regard or defauts["regard"])
        tabouret_prefix = property(lambda s: prefixe_tabouret or defauts["tabouret"])
        start_num_regard = property(lambda s: depart)
        start_num_tabouret = property(lambda s: depart)
        numeroter_piquages = property(lambda s: bool(piquages))
        piquage_prefix = property(lambda s: prefixe_piquage or defauts.get("piquage", "P"))
        start_num_piquage = property(lambda s: depart)

    origine = rt._PrefixDialog
    rt._PrefixDialog = _Prefixes
    try:
        with sans_fenetre() as sf:
            outil = rt.RenommerTool(_iface().mapCanvas(), _iface(), reseau, jeu)
            # AEP : un compteur par type d'appareil, premier numéro `depart`.
            outil._demander_depart = lambda: depart
            outil._rename_path(amont, aval)
    finally:
        rt._PrefixDialog = origine

    # Numerotation et dessin doivent dire la meme chose : REU01 en amont ET
    # chaque conduite dessinee de l'amont vers l'aval. Sans cela la pente,
    # calculee dans le sens du dessin, sortait negative sur tout un reseau
    # pourtant bien cote des que l'exutoire etait au debut de l'axe OSM.
    # Gravitaire seulement : l'AEP, sous pression, n'a pas de sens d'ecoulement.
    retournees = []
    if reseau in ("EU", "EP"):
        retournees = _orienter_conduites(jeu, aval.id())
        if retournees:
            recalculer_pentes(reseau)

    return {"regards": [f["nom"] for f in sorted(
                jeu["regard"].getFeatures(), key=lambda f: f["nom"] or "")],
            "tabourets": sorted(f["nom"] for f in jeu["tabouret"].getFeatures()
                                if f["nom"]),
            "piquages": (sorted(
                str(f["piquage"]) for f in jeu["branchement"].getFeatures()
                if f.fields().indexOf("piquage") >= 0 and not _vide(f["piquage"]))
                if reseau in ("EU", "EP") else []),
            "conduites_retournees": len(retournees),
            "messages": sf.messages}


def _orienter_conduites(jeu, aval_fid):
    """Met chaque conduite dans le sens de l'ecoulement, vers `aval_fid`.

    Le sens d'un troncon se lit sur son rang dans le graphe compte depuis
    l'aval : l'extremite la plus eloignee de l'exutoire est l'amont. Une
    conduite dessinee a l'envers est retournee, et l'abscisse de piquage
    (`pk_debut`, mesuree depuis le debut du dessin) des branchements qu'elle
    porte devient `longueur - pk`. Un troncon dont les deux extremites sont au
    meme rang (maille) est laisse tel quel. Rend les fid retournes.
    """
    from collections import deque
    from .graph_utils import build_graph
    conduite, branchement = jeu["conduite"], jeu.get("branchement")
    graphe, regards = build_graph(conduite, jeu["regard"])
    if aval_fid not in graphe:
        return []
    rang = {aval_fid: 0}
    file = deque([aval_fid])
    while file:
        n = file.popleft()
        for _feat, voisin in graphe.get(n, []):
            if voisin not in rang:
                rang[voisin] = rang[n] + 1
                file.append(voisin)

    geoms, longueurs, vus = {}, {}, set()
    for n, aretes in graphe.items():
        for feat, voisin in aretes:
            if feat.id() in vus or rang.get(n) is None                     or rang.get(voisin) is None or rang[n] == rang[voisin]:
                continue
            vus.add(feat.id())
            line = feat.geometry().asPolyline()
            debut = QgsPointXY(line[0])
            p_n = QgsPointXY(regards[n].geometry().asPoint())
            p_v = QgsPointXY(regards[voisin].geometry().asPoint())
            debut_en_n = debut.distance(p_n) <= debut.distance(p_v)
            amont_en_n = rang[n] > rang[voisin]
            if debut_en_n != amont_en_n:
                g = QgsGeometry(feat.geometry().constGet().reversed())
                geoms[feat.id()] = g
                longueurs[feat.id()] = g.length()
    if not geoms:
        return []

    conduite.dataProvider().changeGeometryValues(geoms)
    conduite.triggerRepaint()
    if branchement is not None and branchement.fields().indexOf("pk_debut") >= 0:
        i_pk = branchement.fields().indexOf("pk_debut")
        amap = {}
        for br in branchement.getFeatures():
            cid, pk = _nb(br["id_conduite"]), _nb(br["pk_debut"])
            if cid is None or pk is None or int(cid) not in longueurs:
                continue
            amap[br.id()] = {i_pk: round(max(0.0, longueurs[int(cid)] - pk), 3)}
        if amap:
            branchement.dataProvider().changeAttributeValues(amap)
            branchement.triggerRepaint()
    return sorted(geoms)


def tn_mnt(reseau, roles=("regard", "tabouret"), ecraser=True):
    """Renseigne le TN de chaque ouvrage depuis le MNT IGN.

    La source la plus fine disponible est prise ouvrage par ouvrage — LiDAR HD
    quand la dalle existe, RGE ALTI sinon — et son nom est rendu pour chacune :
    un TN calcule doit pouvoir se justifier.

    C'est le verbe qui manquait aux recettes. Faute de lui, `caler_cotes`
    recevait un `tn` unique — 100.0 dans `reseau_de_voie` — et le reseau etait
    cote sur un terrain plat fictif.

    `ecraser=False` preserve un TN deja renseigne : un leve de geometre ne se
    remplace pas par un modele.

    France seulement : les MNT mondiaux (maille 30 m, erreur de plusieurs
    metres) ne permettent pas de caler un fil d'eau.
    """
    _france_seulement("tn_mnt")
    from . import altimetrie_qgis as alt
    jeu = _couches(reseau)
    roles = tuple(roles)
    infos, mesures = alt.echantillonner_reseau(jeu, roles=roles)
    if not mesures:
        raise RuntimeError("Aucun ouvrage a echantillonner sur le reseau %s."
                           % reseau)

    ecrits, gardes, sources, echecs = 0, [], {}, []
    touchees = set()
    for (role, fid), mesure in mesures.items():
        couche = jeu.get(role)
        if couche is None:
            continue
        idx = couche.fields().indexOf("tn")
        if idx < 0:
            continue
        nom = (infos.get((role, fid)) or {}).get("nom")
        z = mesure.get("z") if isinstance(mesure, dict) else None
        if z is None:
            echecs.append(nom)
            continue
        if not ecraser and not _vide(couche.getFeature(fid)["tn"]):
            gardes.append(nom)
            continue
        if not couche.isEditable():
            couche.startEditing()
        couche.changeAttributeValue(fid, idx, round(float(z), 3))
        source = mesure.get("source", "inconnue")
        sources[source] = sources.get(source, 0) + 1
        touchees.add(role)
        ecrits += 1

    for role in touchees:
        jeu[role].commitChanges()

    zs = [m["z"] for m in mesures.values()
          if isinstance(m, dict) and m.get("z") is not None]
    return {"reseau": reseau, "ouvrages": ecrits, "sources": sources,
            "tn_min": round(min(zs), 2) if zs else None,
            "tn_max": round(max(zs), 2) if zs else None,
            "conserves": gardes, "echecs": echecs}


def caler_cotes(reseau, tn=None, ancrage=None, pente=None, tabourets=None):
    """Renseigne TN, profondeurs et fils d'eau.

    `tn`        : terrain naturel appliqué à tous les regards.
    `tabourets` : dict {'tn': .., 'profondeur': ..} appliqué à tous les tabourets.
    `ancrage`   : (nom_regard, profondeur) — le point dur d'où part le calcul.
    `pente`     : pente en %, **convention CanaPlan** — positive pour une
                  conduite descendante (FE aval = FE amont − pente% × L). Une
                  chute de 1 cm/m se saisit donc `1.0`, pas `-1.0` ; saisir une
                  valeur négative crée une contre-pente.

    Si l'ancrage est le point bas (cas courant : l'exutoire), le calcul remonte
    le réseau. Sinon il descend. **Le sens d'ecoulement est lu sur la
    numerotation** — `renumeroter` va de l'amont vers l'aval depuis l'exutoire,
    donc REU01 est l'amont — et jamais sur le TN : le terrain peut monter vers
    l'exutoire sans que le reseau cesse d'y couler. Un reseau non numerote est
    refuse plutot que devine.

    Les branchements sont cotés dans la foulée : poser les fils d'eau des
    regards sans propager la cote de piquage laissait le réseau à moitié coté
    et faisait échouer tout contrôle en aval.
    """
    jeu = _couches(reseau)
    regard, tabouret, conduite = jeu["regard"], jeu["tabouret"], jeu["conduite"]

    def _ecrire(couche, feat_id, champ, valeur):
        idx = couche.fields().indexOf(champ)
        if idx < 0:
            return
        if not couche.isEditable():
            couche.startEditing()
        couche.changeAttributeValue(feat_id, idx, valeur)
        couche.commitChanges()

    if tn is not None:
        for f in regard.getFeatures():
            _ecrire(regard, f.id(), "tn", float(tn))
    if tabourets:
        for f in tabouret.getFeatures():
            # Sans TN impose, on garde celui du tabouret : `tn_mnt` vient de
            # l'ecrire ouvrage par ouvrage, l'ancien `tn or 0` le remettait a 0.
            if "tn" in tabourets:
                t = float(tabourets["tn"])
            elif tn is not None:
                t = float(tn)
            else:
                t = 0.0 if _vide(f["tn"]) else float(f["tn"])
            p = float(tabourets["profondeur"])
            _ecrire(tabouret, f.id(), "tn", t)
            _ecrire(tabouret, f.id(), "profondeur", p)
            _ecrire(tabouret, f.id(), "fe_entree", round(t - p, 3))

    if not ancrage or pente is None:
        _coter_branchements(reseau)
        return _recap_cotes(jeu)

    nom_ancre, prof_ancre = ancrage
    ancre = next((f for f in regard.getFeatures() if f["nom"] == nom_ancre), None)
    if ancre is None:
        raise RuntimeError("Regard d'ancrage « %s » introuvable." % nom_ancre)
    tn_ancre = float(ancre["tn"] if ancre["tn"] is not None else (tn or 0))
    _ecrire(regard, ancre.id(), "profondeur", float(prof_ancre))
    _ecrire(regard, ancre.id(), "fe_radier", round(tn_ancre - float(prof_ancre), 3))

    # Chaîne des regards dans l'ordre du réseau, par proximité des extrémités.
    ordre = _chaine_regards(conduite, regard)
    # ...puis orientee amont -> aval. `_chaine_regards` part d'une extremite
    # arbitraire : prendre son ordre pour le sens d'ecoulement faisait coter
    # le reseau a l'envers des que cette extremite etait le point bas, sans
    # aucun signalement.
    #
    # **C'est la numerotation qui porte le sens d'ecoulement, jamais le TN.**
    # `renumeroter` va de l'amont vers l'aval depuis l'exutoire : REU01 est
    # l'amont, point. Le terrain a longtemps tranche en premier ici, au motif
    # qu'un reseau gravitaire suit la pente du sol. Il ne la suit pas toujours —
    # un collecteur remonte sous une rue qui descend des que l'exutoire est en
    # haut — et le TN renversait alors une orientation pourtant demandee par
    # l'operateur, en silence. Le sol est une correlation, la numerotation est
    # la decision.
    if len(ordre) >= 2:
        num_tete, num_pied = _numero(ordre[0]["nom"]), _numero(ordre[-1]["nom"])
        if num_tete is None or num_pied is None or num_tete == num_pied:
            raise RuntimeError(
                "Reseau non numerote : impossible d'etablir le sens "
                "d'ecoulement. Passer `renumeroter(de=amont, vers=aval)` "
                "avant de coter — l'orientation se decide sur l'exutoire, "
                "pas sur le terrain.")
        if num_tete > num_pied:
            ordre = list(reversed(ordre))
    noms = [f["nom"] for f in ordre]
    if nom_ancre not in noms:
        raise RuntimeError("L'ancrage n'est pas sur la chaîne principale.")
    i_ancre = noms.index(nom_ancre)

    def _longueur_entre(a, b):
        pa = a.geometry().asPoint()
        pb = b.geometry().asPoint()
        for f in conduite.getFeatures():
            l = f.geometry().asPolyline()
            if not l:
                continue
            e0, e1 = QgsPointXY(l[0]), QgsPointXY(l[-1])
            if (e0.distance(pa) < 0.5 and e1.distance(pb) < 0.5) or \
               (e0.distance(pb) < 0.5 and e1.distance(pa) < 0.5):
                return f.geometry().length(), f.id()
        return None, None

    # En remontant depuis l'ancrage : FE amont = FE aval + pente% × L
    for i in range(i_ancre - 1, -1, -1):
        aval, amont = ordre[i + 1], ordre[i]
        L, cid = _longueur_entre(amont, aval)
        if L is None:
            continue
        fe_aval = regard.getFeature(aval.id())["fe_radier"]
        fe = round(float(fe_aval) + pente / 100.0 * L, 3)
        tn_i = float(regard.getFeature(amont.id())["tn"] or tn or 0)
        _ecrire(regard, amont.id(), "fe_radier", fe)
        _ecrire(regard, amont.id(), "profondeur", round(tn_i - fe, 2))
        _ecrire(conduite, cid, "pente", round(pente, 3))
    # En descendant : FE aval = FE amont − pente% × L
    for i in range(i_ancre + 1, len(ordre)):
        amont, aval = ordre[i - 1], ordre[i]
        L, cid = _longueur_entre(amont, aval)
        if L is None:
            continue
        fe_amont = regard.getFeature(amont.id())["fe_radier"]
        fe = round(float(fe_amont) - pente / 100.0 * L, 3)
        tn_i = float(regard.getFeature(aval.id())["tn"] or tn or 0)
        _ecrire(regard, aval.id(), "fe_radier", fe)
        _ecrire(regard, aval.id(), "profondeur", round(tn_i - fe, 2))
        _ecrire(conduite, cid, "pente", round(pente, 3))

    _coter_branchements(reseau)
    return _recap_cotes(jeu)


def _coter_branchements(reseau):
    """Propage les cotes des ouvrages aux branchements (cote_piquage, pente).

    C'est `calc_pentes.recalc_pentes` qui fait le travail, exactement comme
    après une saisie manuelle dans le tableau.
    """
    try:
        recalculer_pentes(reseau)
    except Exception as err:            # une cote manquante ne doit rien bloquer
        return {"erreur": "%s: %s" % (type(err).__name__, err)}
    return None


def _chaine_regards(conduite, regard):
    """Regards ordonnés le long du réseau, en suivant les extrémités des tronçons."""
    pts = {f.id(): QgsPointXY(f.geometry().asPoint()) for f in regard.getFeatures()}
    voisins = {fid: set() for fid in pts}
    for f in conduite.getFeatures():
        l = f.geometry().asPolyline()
        if not l:
            continue
        e0, e1 = QgsPointXY(l[0]), QgsPointXY(l[-1])
        a = min(pts, key=lambda k: pts[k].distance(e0))
        b = min(pts, key=lambda k: pts[k].distance(e1))
        if a != b:
            voisins[a].add(b)
            voisins[b].add(a)
    extremites = [fid for fid, v in voisins.items() if len(v) == 1]
    depart = (max(extremites, key=lambda fid: pts[fid].y())
              if extremites else next(iter(pts)))
    ordre, vus, courant = [], set(), depart
    while courant is not None and courant not in vus:
        vus.add(courant)
        ordre.append(regard.getFeature(courant))
        suite = [v for v in voisins[courant] if v not in vus]
        courant = suite[0] if suite else None
    return ordre


def _recap_cotes(jeu):
    r = [{"nom": f["nom"], "tn": _nb(f["tn"]), "profondeur": _nb(f["profondeur"]),
          "fe_radier": _nb(f["fe_radier"])}
         for f in sorted(jeu["regard"].getFeatures(), key=lambda f: f["nom"] or "")]
    pentes = [_nb(f["pente"]) for f in jeu["conduite"].getFeatures()]
    # Un set de triplets dédoublonnait les tabourets : 17 ouvrages cotés à
    # l'identique ne rendaient qu'une ligne, illisible pour un appelant.
    tabourets = [{"nom": f["nom"], "tn": _nb(f["tn"]),
                  "profondeur": _nb(f["profondeur"]),
                  "fe_entree": _nb(f["fe_entree"])}
                 for f in sorted(jeu["tabouret"].getFeatures(),
                                 key=lambda f: f["nom"] or "")]
    return {"regards": r, "pentes": pentes, "tabourets": tabourets,
            "nb_tabourets": len(tabourets)}


def controler_branchements(reseau, pente_max=30.0):
    """Pente de chaque branchement, du tabouret vers le piquage.

    Une pente négative est une contre-pente (l'écoulement ne se fait pas) ;
    au-delà de `pente_max` il s'agit d'une chute, pas d'un branchement
    ordinaire — le plus souvent le signe de tabourets tous calés à la même
    profondeur au-dessus d'un collecteur qui, lui, s'enfonce.
    """
    from .branchement_libre import est_libre
    jeu = _couches(reseau)
    anomalies, pentes, non_cotes, libres = [], [], [], []
    for f in jeu["branchement"].getFeatures():
        # Lecture NULL-safe : un champ vide remonte un QVariant nul, que le
        # test `is None` laissait passer jusqu'au float() — l'API levait alors
        # un TypeError au lieu de rendre le compte rendu attendu.
        cp, L = _nb(f["cote_piquage"]), _nb(f["longueur"])
        fin = f.geometry().asPolyline()[-1]
        tab = min(jeu["tabouret"].getFeatures(),
                  key=lambda t: t.geometry().asPoint().distance(QgsPointXY(fin)),
                  default=None)
        fe = _nb(tab["fe_entree"]) if tab is not None else None
        if cp is None or not L or fe is None:
            manque = [nom for nom, v in (("cote_piquage", cp), ("longueur", L),
                                         ("fe_entree du tabouret", fe)) if not v]
            if est_libre(f):
                # Non raccordé : information, pas une anomalie. Sa cote de
                # départ n'a pas de conduite d'où se déduire ; elle se saisit.
                libres.append({"id": f.id(), "manque": manque})
                continue
            non_cotes.append({"id": f.id(), "manque": manque})
            anomalies.append({"id": f.id(), "cause": "cotes incomplètes",
                              "manque": manque})
            continue
        p = (fe - cp) / L * 100
        pentes.append(p)
        if p < 0:
            anomalies.append({"id": f.id(), "pente": round(p, 2), "cause": "contre-pente"})
        elif p > pente_max:
            anomalies.append({"id": f.id(), "pente": round(p, 2), "cause": "chute"})
    res = {"nombre": len(pentes),
           "pente_min": round(min(pentes), 2) if pentes else None,
           "pente_max": round(max(pentes), 2) if pentes else None,
           "non_cotes": non_cotes,
           "anomalies": anomalies}
    if libres:
        res["non_raccordes"] = libres
    if non_cotes:
        res["conseil"] = ("Branchements non cotés : appeler caler_cotes(), qui "
                          "propage désormais les cotes de piquage, ou "
                          "recalculer_pentes() après une saisie manuelle.")
    return res


# ──────────────────────────────────────────────────────────────── export

_FORMATS = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420),
            "A1": (841, 594), "A0": (1189, 841)}


# Défaut de la fenêtre Exporter : gui/print_settings_widget.py, _DPI_PRESETS
# et _DPI_DEFAULT_IDX = 1. La façade doit rendre le même plan que l'IHM.
_DPI_DEFAUT = 150


def reglages_plan(echelle=200, format="A4", orientation="portrait",
                  dpi=_DPI_DEFAUT, cadrage="auto", titre=None,
                  plan_ensemble=True):
    """Construit le dictionnaire de réglages attendu par PrintTool.

    Écrit à la main plutôt que lu dans `ExportDialog` : instancier la fenêtre
    pour lire ses accesseurs laisse un widget vivant derrière soi.
    """
    w, h = _FORMATS[format]
    if orientation == "portrait":
        w, h = h, w
    return {"titre": titre or i18n.tr("pd_plan_reseau"), "format": format,
            "orientation": orientation, "w_mm": float(w), "h_mm": float(h),
            "echelle": echelle, "dpi": dpi, "cadrage_auto": cadrage == "auto",
            "plan_ensemble": plan_ensemble}


def _choix_export(dossier, pdf_complet=True, plan_pdf=True, plan_dxf=False):
    return {"plan_pdf": plan_pdf, "plan_dxf": plan_dxf,
            "profil_eu": False, "profil_ep": False, "profil_groupe": False,
            "profil_eu_format": "A3", "profil_ep_format": "A3",
            "profil_groupe_format": "A3", "profil_groupe_reseau": "EU",
            "cubature": False, "cubature_perimetre": None,
            "cubature_conduites": True, "cubature_branchements": True,
            "cubature_pdf": True, "cubature_xlsx": False, "cubature_csv": False,
            "coupe_eu": False, "coupe_ep": False, "coupe_papier": None,
            "coupe_fichier": "pdf", "tout_en_un": False,
            "schemas_aep_pdf": False, "schemas_aep_svg": False,
            "pdf_complet": pdf_complet, "output_dir": dossier}


def exporter(dossier=None, pdf_complet=True, fonds_wms=True, **reglages):
    """Export synchrone du plan. Voir `exporter_async` pour les gros tirages.

    `fonds_wms=True` (defaut) garde l'ortho et l'OSM sur les planches : c'est
    ce qui est attendu d'un plan livre. Le passer a False accelere l'export
    mais produit un plan sans fond, bon pour un controle interne seulement.
    """
    return _executer_export(dossier, pdf_complet, fonds_wms, reglages)


def exporter_async(dossier=None, pdf_complet=True, fonds_wms=True, **reglages):
    """Lance l'export et rend immédiatement un ticket.

    L'appelant n'est plus bloqué : `tache(ticket)` renseigne l'avancement en
    quelques millisecondes. Le rendu des planches passe par des jobs QGIS
    parallèles qui pompent la boucle d'événements — les appels d'interrogation
    sont donc servis pendant l'export.

    **Sonder depuis des appels séparés.** L'export s'exécute sur le fil
    principal de QGIS. Une boucle d'attente écrite dans le même script
    (`while ...: time.sleep(2)`) garde ce fil et empêche la tâche d'avancer :
    l'état reste « en cours » aussi longtemps que dure la boucle. Un pilote
    distant doit rendre la main entre deux `tache()`.
    """
    ticket = uuid.uuid4().hex[:8]
    _taches[ticket] = {"etat": "en cours", "debut": time.time(),
                       "operation": "export", "resultat": None}

    def _go():
        try:
            _taches[ticket]["resultat"] = _executer_export(
                dossier, pdf_complet, fonds_wms, reglages)
            _taches[ticket]["etat"] = "fini"
        except Exception as e:
            _taches[ticket]["etat"] = "erreur"
            _taches[ticket]["resultat"] = {"erreur": "%s: %s" % (type(e).__name__, e)}
        _taches[ticket]["secondes"] = round(time.time() - _taches[ticket]["debut"], 1)

    QTimer.singleShot(0, _go)
    return {"ticket": ticket, "etat": "en cours",
            "sondage": "Interroger tache('%s') depuis des appels séparés : une "
                       "boucle d'attente bloquante dans le script appelant "
                       "empêche l'export de progresser." % ticket}


def tache(ticket):
    """État d'une tâche lancée en asynchrone."""
    t = _taches.get(ticket)
    if t is None:
        return {"ticket": ticket, "etat": "inconnu"}
    d = dict(t)
    d["ticket"] = ticket
    d.setdefault("secondes", round(time.time() - t["debut"], 1))
    d.pop("debut", None)
    return d


def _executer_export(dossier, pdf_complet, fonds_wms, reglages):
    import glob
    from qgis.PyQt.QtWidgets import QApplication
    plugin = _plugin()
    dossier = _chemin(dossier or os.path.join("~", "Documents", "CanaPlan"))
    settings = reglages_plan(**reglages)
    choix = _choix_export(dossier, pdf_complet=pdf_complet)

    if pdf_complet:
        from . import dependances
        if not dependances.tout_est_la(dependances.REQUIS_PDF):
            raise RuntimeError("pypdf absent : l'assemblage du PDF complet est "
                               "impossible. Installer via le menu Dépendances.")

    # L'ortho est ce qui permet de verifier l'implantation sur le terrain : un
    # plan livre sans elle n'est pas le meme document. `fonds_wms` vaut donc
    # True par defaut. Le passer a False fait gagner ~3 s par page A4 a 300 dpi,
    # mais ampute les planches de leur fond : reserve au tirage de controle.
    caches = []
    if not fonds_wms:
        racine = QgsProject.instance().layerTreeRoot()
        for c in QgsProject.instance().mapLayers().values():
            if c.dataProvider() and c.dataProvider().name() == "wms":
                noeud = racine.findLayer(c.id())
                if noeud is not None and noeud.isVisible():
                    noeud.setItemVisibilityChecked(False)
                    caches.append(noeud)

    def _instantane():
        return {p: os.stat(p).st_mtime_ns for ext in ("*.pdf", "*.zip")
                for p in glob.glob(os.path.join(dossier, ext))}

    avant = _instantane()
    t0 = time.perf_counter()
    try:
        with sans_fenetre() as sf:
            plugin._export_tout_en_un(choix, settings,
                                      mode="pdf" if pdf_complet else "zip")
            for _ in range(200):
                QApplication.processEvents()
    finally:
        for noeud in caches:
            noeud.setItemVisibilityChecked(True)

    # PDF (mode complet) ou ZIP (sinon), nouveaux ou réécrits sous le même nom.
    apres = _instantane()
    nouveaux = sorted(p for p, m in apres.items() if avant.get(p) != m)
    return {"fichiers": nouveaux, "secondes": round(time.perf_counter() - t0, 1),
            "reglages": settings, "fonds_wms": fonds_wms,
            "messages": sf.messages}


# ─────────────────────────────────────────────────────────── enchaînement

def chantier(adresse, dossier=None, nom=None, rue=None, commune=None,
             reseau="EU", entraxe_max=50.0, tol_axe=0.5, distance_max=10.0,
             cotes=None, export=None):
    """Enchaîne la séquence complète : projet, réseau, branchements, cotes, PDF.

    Rend le compte rendu de chaque étape. L'export part en asynchrone : le
    ticket est dans `resultat['export']['ticket']`.
    """
    cr = {}
    cr["projet"] = nouveau_projet(adresse=adresse, dossier=dossier, nom=nom)
    cr["axe"] = "OSM"
    axe = axe_de_rue(rue or adresse.split(",")[0], commune)
    cr["conduite"] = tracer_conduite(reseau, axe=axe, entraxe_max=entraxe_max,
                                     tol_axe=tol_axe, vider=True)
    cr["branchements"] = creer_branchements(reseau, distance_max=distance_max,
                                            vider=True)
    cr["numerotation"] = renumeroter(reseau)
    if cotes:
        cr["cotes"] = caler_cotes(reseau, **cotes)
        cr["controle"] = controler_branchements(reseau)
    cr["enregistrement"] = enregistrer()
    if export is not None:
        cr["export"] = exporter_async(dossier=dossier, **export)
    return cr


# ═════════════════════════════════════════════════════════════════════════
#  FONDS DE PLAN
# ═════════════════════════════════════════════════════════════════════════

#: Clés acceptées par `fonds()`.
FONDS = ("ban", "noms_voie", "pci_bati", "pci_parcelles", "osm", "ortho")


def fonds(*demandes, **bascules):
    """Charge des fonds de plan. Sans argument, charge tout.

    Clés : 'osm', 'ortho', 'ban', 'noms_voie', 'pci_bati', 'pci_parcelles'.
    Les quatre derniers passent par un WFS **asynchrone** : ils n'existent pas
    au retour de cet appel. Enchaîner sur `attendre_fonds()`.

    À l'international, 'osm' charge OpenStreetMap, 'ortho' la photo aérienne
    Esri et 'pci_bati' (alias 'bati') le bâti OpenStreetMap, lui aussi
    asynchrone ; les autres clés sont sans effet.

        api.fonds("pci_bati", "pci_parcelles")
        api.fonds(ortho=False, osm=True)
    """
    options = {c: False for c in FONDS} if demandes else {}
    demandes = tuple("pci_bati" if d == "bati" else d for d in demandes)
    if "bati" in bascules:
        bascules["pci_bati"] = bascules.pop("bati")
    for d in demandes:
        if d not in FONDS:
            raise RuntimeError("Fond inconnu : %s (attendus : %s)"
                               % (d, ", ".join(FONDS)))
        options[d] = True
    options.update(bascules)
    with sans_fenetre() as sf:
        _plugin().run_fond_projet(options)
    return {"demandes": options, "messages": sf.messages,
            "note": "WFS asynchrone : voir attendre_fonds()."}


def courbes_niveau(equidistance=None):
    """Courbes de niveau sur la carte affichée, depuis les MNT de l'IGN.

    MNT LiDAR HD 0,5 m complété par le RGE ALTI 1 m, **sans lissage** : les
    courbes suivent le terrain que `tn_mnt` lit pour les regards. Une
    maîtresse cotée toutes les 5 courbes. `equidistance` en m (0.1, 0.25,
    0.5, 1, 2, 5…) ; None = automatique : la plus petite de 0,5 / 1 / 2 / 5 m qui
    garde au plus 40 courbes sur le dénivelé de l'emprise.

    **Synchrone**, contrairement à `fonds()` : la couche « Courbes de niveau »
    existe au retour, pas besoin d'`attendre_fonds()`. Elle est créée, ou mise
    à jour sur place si elle existe déjà. Cadrer la carte d'abord ; au-delà
    de 2 km de côté, RGE ALTI 1 m seul ; au-delà de 5 km, refus. France
    seulement. À l'export DXF, chaque courbe porte son altitude.

    Rend `nombre`, `equidistance`, `auto`, `source` (lidar, mixte, rge),
    `zmin`, `zmax`, `chemin` (GeoPackage temporaire, copié dans le .bet à
    l'enregistrement).
    """
    _france_seulement("courbes_niveau")
    if equidistance is not None:
        equidistance = _nb(equidistance)
        if equidistance is None or equidistance <= 0:
            raise RuntimeError("Équidistance invalide : %r (m, > 0 ; None = "
                               "automatique)." % (equidistance,))
    with sans_fenetre() as sf:
        res = _plugin().charger_courbes_niveau(equidistance, synchrone=True)
    res = dict(res or {})
    res["messages"] = sf.messages
    return res


def attendre_fonds(noms=("PCI - Bati",), delai=90.0, pas=0.5):
    """Bloque jusqu'à l'apparition des couches WFS, ou expiration du délai.

    Le chargement des fonds part dans une `QgsTask` : sans cette attente, un
    script enchaîne sur des couches qui n'existent pas encore. C'est le piège
    numéro un du pilotage de CanaPlan.
    """
    from qgis.PyQt.QtWidgets import QApplication
    from . import territoire as terr
    # Noms français traduits vers le territoire : une recette écrite pour la
    # France attend « PCI - Bati », qui s'appelle « OSM - Bati » ailleurs.
    attendus = {terr.nom_couche(n) for n in noms} - {None}
    t0 = time.time()
    while time.time() - t0 < delai:
        presents = {c.name() for c in QgsProject.instance().mapLayers().values()}
        if attendus <= presents:
            return {"prets": sorted(attendus),
                    "secondes": round(time.time() - t0, 1)}
        QApplication.processEvents()
        time.sleep(pas)
    presents = {c.name() for c in QgsProject.instance().mapLayers().values()}
    return {"prets": sorted(attendus & presents),
            "manquants": sorted(attendus - presents),
            "secondes": round(time.time() - t0, 1), "expire": True}


# ═════════════════════════════════════════════════════════════════════════
#  CONFIGURATION, PENTES, STYLES, ÉTIQUETTES
# ═════════════════════════════════════════════════════════════════════════

def config(defauts=None, cubature=None, defaut_poste=False):
    """Lit ou modifie les valeurs par défaut du plugin.

    Sans argument, retourne la configuration courante : diamètres et matériaux
    par défaut (conduites et branchements, EU et EP) et paramètres de cubature
    (épaisseur du lit de pose, largeurs de tranchée).

        api.config()
        api.config(defauts={"conduite_eu": {"diametre": 315, "materiau": "PVC"}})
        api.config(cubature={"largeur_conduite_eu": 1.0, "largeur_auto_aep": True})

    `cubature` accepte les noms que rend `config()["cubature"]`, les clés
    courtes de stockage (`larg_cond_eu`...) et les anciennes `largeur_auto` /
    `ep_blindage` (valables pour les deux blocs). Clé inconnue ou valeur
    invalide : refus, rien n'est écrit. Le retour montre les valeurs relues.

    Les réglages de cubature sont PAR PROJET : `cubature` modifie le projet
    ouvert (enregistré dans le .bet), les clés non données restant celles du
    poste. `defaut_poste=True` les écrit aussi dans les réglages du poste, qui
    sont les valeurs par défaut des nouveaux projets.
    """
    from qgis.PyQt.QtCore import QSettings
    from ..config_dialog import get_default_params, get_cubature_config, SETTINGS_KEY
    s = QSettings()
    if defauts:
        courant = get_default_params()
        for cle, vals in defauts.items():
            if cle not in courant:
                raise RuntimeError("Clé inconnue : %s (attendues : %s)"
                                   % (cle, ", ".join(courant)))
            for champ, val in vals.items():
                s.setValue("%s/%s_%s" % (SETTINGS_KEY, cle, champ), val)
    if cubature:
        # Même table que la lecture par get_cubature_config (projet d'abord,
        # puis CanaPlan/cubature/<clé courte> du poste) : l'ancien code
        # écrivait sous CanaPlan/default/ et n'avait aucun effet.
        from ..gui.quick_config_widgets import ecrire_cubature_config
        try:
            ecrire_cubature_config(cubature, defaut_poste=defaut_poste)
        except ValueError as err:
            raise RuntimeError(str(err)) from None
    return {"defauts": get_default_params(), "cubature": get_cubature_config()}


def recalculer_pentes(reseau="EU", tolerance=0.05):
    """Recalcule les pentes des conduites depuis les fils d'eau des ouvrages.

    À appeler après toute modification manuelle des cotes hors `caler_cotes`.
    """
    from .calc_pentes import recalc_pentes
    jeu = _couches(reseau)
    recalc_pentes(jeu["conduite"], jeu["regard"], tol=tolerance,
                  branchement_layer=jeu["branchement"],
                  tabouret_layer=jeu["tabouret"])
    return {"pentes": [f["pente"] for f in jeu["conduite"].getFeatures()]}


def styles(reseau="EU"):
    """Réapplique la symbologie CanaPlan (EU rouge, EP bleu)."""
    plugin = _plugin()
    jeu = _couches(reseau)
    for role, couche in jeu.items():
        plugin._apply_style(couche, role, reseau)
    _iface().mapCanvas().refreshAllLayers()
    return {"reseau": reseau, "couches": sorted(jeu)}


#: Unités de taille d'étiquette acceptées.
#:
#: 'mm' est la seule qui réponde à la question qu'on se pose vraiment — quelle
#: hauteur de texte sur la feuille imprimée ? Le moteur d'étiquettes de
#: CanaPlan travaille en unités carte, parce que tout le reste de sa mise en
#: page en dépend (fonds d'étiquette, lignes de rappel, décalages) ; l'API fait
#: donc la conversion à partir de l'échelle du plan :
#:
#:     taille_carte = taille_mm / 1000 × echelle
#:
#: soit, au 1/200, 2,5 mm de papier pour 0,50 m au sol. Sans cette conversion,
#: une taille lue comme « 2 » en unités carte donne 2 m de haut, c'est-à-dire
#: 10 mm de texte sur la feuille : illisible de trop gros.
_UNITES = {"mm": "mm_papier", "papier": "mm_papier", "mm_papier": "mm_papier",
           "points": "points", "pt": "points",
           "map": "map_units", "map_units": "map_units", "carte": "map_units",
           "m": "map_units", "metres": "map_units", "mètres": "map_units"}


def _prefs_visibilite(reseau, visibilite):
    """Normalise `visibilite` vers la forme {reseau: {role: bool}}.

    Accepte un booléen (tous les rôles du réseau visé), {role: bool} pour ce
    réseau, ou la forme complète {reseau: {role: bool}} qu'attend l'IHM.
    """
    from ..gui.etiquettes import get_label_display_prefs
    prefs = get_label_display_prefs(_plugin())
    if isinstance(visibilite, bool):
        prefs[reseau] = {role: visibilite for role in prefs.get(reseau, {})}
    elif set(visibilite) <= {"EU", "EP", "AEP"}:
        for r, v in visibilite.items():
            prefs.setdefault(r, {}).update(v)
    else:
        prefs.setdefault(reseau, {}).update(visibilite)
    return prefs


def etiquettes(reseau="EU", roles=None, taille=None, unite=None,
               champs=None, visibilite=None, forcer_toutes=None,
               echelle_min=None, echelle=None):
    """Applique le moteur d'étiquettes de CanaPlan.

    `taille` + `unite` : 'mm' — hauteur du texte **sur la feuille imprimée**,
        convertie en unités carte d'après `echelle` (2,5 mm au 1/200 font
        0,50 m au sol) ; 'map' — unités carte directes ; 'points' — points
        typographiques, taille fixe à l'écran. S'applique à tout le projet.
    `echelle` : dénominateur de l'échelle du plan (200 pour un 1/200), exigé
        par 'mm'. À ne pas confondre avec `echelle_min`, seuil de dézoom
        au-delà duquel les étiquettes disparaissent.
    `champs` : dict {role: [champs affichés]}.
    `visibilite` : booléen pour tous les rôles du réseau, {role: bool}, ou la
        forme complète {reseau: {role: bool}}.
    `forcer_toutes` : True affiche les étiquettes malgré les collisions.

    Rend l'état obtenu — rôles traités, étiquettes actives par rôle, taille,
    forçage — et non l'écho des arguments reçus : un appelant qui n'a pas
    l'écran doit pouvoir rendre compte à partir du seul retour.
    """
    from ..gui.etiquettes import etiquettes_visibles
    from ..gui.etiquettes import (apply_etiquettes, apply_label_size_all,
                                  apply_label_fields, apply_label_display_prefs,
                                  set_force_all_labels, get_force_all_labels,
                                  get_label_display_prefs)
    plugin = _plugin()
    jeu = _couches(reseau)
    roles = tuple(roles or ("conduite", "branchement", "regard", "tabouret"))
    inconnus = [r for r in roles if r not in jeu]
    if inconnus:
        raise RuntimeError("Rôle inconnu : %s (attendus : %s)"
                           % (", ".join(inconnus), ", ".join(sorted(jeu))))
    for role in roles:
        apply_etiquettes(jeu[role], role, reseau)
    mode, taille_carte = None, None
    if taille is not None:
        mode = _UNITES.get(str(unite or "mm").lower())
        if mode is None:
            raise RuntimeError("Unité inconnue : %s (attendues : %s)"
                               % (unite, ", ".join(sorted(_UNITES))))
        taille_carte = float(taille)
        if mode == "mm_papier":
            if not echelle:
                raise RuntimeError(
                    "Une taille en millimètres de papier exige l'échelle du "
                    "plan : etiquettes(taille=2.5, unite='mm', echelle=200).")
            taille_carte = float(taille) * float(echelle) / 1000.0
            mode = "map_units"
        apply_label_size_all(plugin, mode, taille_carte, echelle_min)
    if champs:
        apply_label_fields(plugin, champs)
    if visibilite is not None:
        apply_label_display_prefs(plugin, _prefs_visibilite(reseau, visibilite))
    if forcer_toutes is not None:
        set_force_all_labels(bool(forcer_toutes), _iface().mapCanvas(), plugin)
    _iface().mapCanvas().refreshAllLayers()
    return {"reseau": reseau, "roles": list(roles),
            "actives": {role: etiquettes_visibles(couche)
                        for role, couche in sorted(jeu.items())},
            "visibilite": get_label_display_prefs(plugin).get(reseau, {}),
            "taille": taille, "unite": mode,
            "taille_carte_m": taille_carte,
            "taille_mm_papier": (round(taille_carte * 1000.0 / float(echelle), 2)
                                 if taille_carte is not None and echelle else None),
            "echelle": echelle, "echelle_min": echelle_min,
            "champs": champs or None,
            "forcer_toutes": get_force_all_labels()}


# ═════════════════════════════════════════════════════════════════════════
#  SAISIE ATTRIBUTAIRE ET ÉDITION D'OUVRAGES
# ═════════════════════════════════════════════════════════════════════════

def saisir(reseau, role, valeurs, ou=None):
    """Écrit des attributs en masse, sans ouvrir le tableau de saisie.

    `valeurs` : dict {champ: valeur}. `ou` : filtre callable(feature) -> bool.

        api.saisir("EU", "regard", {"tn": 100})
        api.saisir("EU", "conduite", {"materiau": "PVC"},
                   ou=lambda f: f["diametre"] == 160)

    Les champs dérivés ne sont pas recalculés : enchaîner sur `caler_cotes()`
    ou `recalculer_pentes()` selon le besoin.
    """
    couche = _couches(reseau)[role]
    champs = couche.fields()
    for c in valeurs:
        if champs.indexOf(c) < 0:
            raise RuntimeError("Champ « %s » absent de %s (présents : %s)"
                               % (c, couche.name(),
                                  ", ".join(f.name() for f in champs)))
    touchees = 0
    couche.startEditing()
    for f in couche.getFeatures():
        if ou is not None and not ou(f):
            continue
        for c, v in valeurs.items():
            couche.changeAttributeValue(f.id(), champs.indexOf(c), v)
        touchees += 1
    couche.commitChanges()
    return {"couche": couche.name(), "entites_modifiees": touchees,
            "valeurs": valeurs}


def lire(reseau, role, champs=None):
    """Retourne les entités d'un rôle sous forme de liste de dicts."""
    couche = _couches(reseau)[role]
    noms = champs or [f.name() for f in couche.fields()]
    return [dict({"__id": f.id()}, **{c: f[c] for c in noms})
            for f in couche.getFeatures()]


def inserer_regard(point, reseau=None):
    """Insère un regard sur une conduite existante et la coupe en deux.

    Délègue à `InsertRegardTool` : le regard est posé sur la projection du
    point sur la conduite la plus proche, et le tronçon est scindé avec report
    des attributs et recalcul des longueurs.
    """
    from qgis.core import QgsFeature
    from .insert_regard_tool import InsertRegardTool
    _cadrer([point], marge=5.0)
    outil = InsertRegardTool(_iface().mapCanvas(), _couches("EU"), _couches("EP"))
    if reseau:
        outil.couches = {reseau: _couches(reseau)}
    with sans_fenetre() as sf:
        res = outil._find_closest_conduite(point)
        if not res:
            raise RuntimeError("Aucune conduite à proximité du point.")
        feat, proj, res_reseau = res
        jeu = _couches(res_reseau)
        rl = jeu["regard"]
        rl.startEditing()
        nf = QgsFeature(rl.fields())
        nf.setGeometry(QgsGeometry.fromPointXY(proj))
        rl.addFeature(nf)
        rl.commitChanges()
        outil._split_conduite(jeu["conduite"], feat, proj, jeu.get("branchement"))
    return {"reseau": res_reseau, "regards": jeu["regard"].featureCount(),
            "troncons": jeu["conduite"].featureCount(), "messages": sf.messages}


def supprimer(reseau, role, ids):
    """Supprime des entités par identifiant.

    Suppression brute, volontairement : le `DeleteTool` du plugin gère en plus
    un survol, un lasso et l'effacement d'étiquettes, logique attachée au
    pointeur et non reproduite ici. Contrôler la cohérence après coup
    (`recalculer_pentes`, `verifier`).
    """
    from .calc_pentes import fusionner_conduites_regard, recalc_apres_edition
    ids = list(ids)
    jeu = _couches(reseau)
    couche = jeu[role]
    fusions = ouverts = 0
    if role == "regard":
        # Même règle que le DeleteTool : un regard intermédiaire à deux
        # conduites est retiré en les fusionnant, sinon le réseau reste ouvert.
        for fid in ids:
            feat = couche.getFeature(fid)
            if not feat.isValid() or feat.geometry().isEmpty():
                continue
            etat, nb = fusionner_conduites_regard(jeu, feat.geometry().asPoint())
            if etat == "fusion":
                fusions += 1
            elif etat == "ouvert":
                ouverts += nb
    couche.startEditing()
    couche.deleteFeatures(ids)
    couche.commitChanges()
    if role in ("regard", "conduite"):
        recalc_apres_edition(jeu)
    return {"couche": couche.name(), "supprimees": len(ids),
            "restantes": couche.featureCount(),
            "conduites_fusionnees": fusions, "conduites_ouvertes": ouverts}


def vider(reseau, roles=("conduite", "branchement", "regard", "tabouret")):
    """Vide les couches métier d'un réseau. Irréversible sans rechargement."""
    jeu = _couches(reseau)
    return {role: (_vider(jeu[role]), jeu[role].featureCount())[1]
            for role in roles}


# ═════════════════════════════════════════════════════════════════════════
#  PROFILS, CUBATURE, COUPES
# ═════════════════════════════════════════════════════════════════════════

def profil(reseau="EU", format="A3", dossier=None):
    """Exporte le profil en long d'un réseau en PDF.

    Le profil suit la chaîne principale (plus long chemin entre deux
    extrémités) et porte les branchements piqués, à leur abscisse.
    """
    from .profil_batch import export_profils_eu_ep
    dossier = _chemin(dossier or os.path.join("~", "Documents", "CanaPlan"))
    os.makedirs(dossier, exist_ok=True)
    with sans_fenetre() as sf:
        fichiers = export_profils_eu_ep(_couches(reseau), reseau, format, dossier)
    return {"fichiers": fichiers, "format": format, "messages": sf.messages}


def profil_groupe(reference="EU", format="A3", dossier=None):
    """Profil en long combiné EU + EP (+ AEP), calé sur l'axe du réseau `reference`."""
    from .profil_batch import export_profils_groupe
    dossier = _chemin(dossier or os.path.join("~", "Documents", "CanaPlan"))
    os.makedirs(dossier, exist_ok=True)
    with sans_fenetre() as sf:
        aep = _couches("AEP") if "AEP" in _plugin().reseaux_actifs() else None
        fichiers = export_profils_groupe(_couches("EU"), _couches("EP"),
                                         format, dossier, reference,
                                         couches_aep=aep)
    return {"fichiers": fichiers, "reference": reference, "messages": sf.messages}


def cubature(reseau="EU", reglages=None):
    """Calcule la cubature (déblais, lit de pose, remblai) du réseau.

    Retourne le détail par ouvrage et les totaux. `reglages` surcharge la
    configuration du plugin (épaisseur du lit de pose, largeurs de tranchée).
    Largeur automatique (largeur d'excavation par tronçon, Dext et profondeur
    moyenne de fouille) : `largeur_auto_eu_ep=True` selon le fascicule 70-I
    (tableau 11), `largeur_auto_aep=True` selon le fascicule 71 (tableau 2,
    mêmes valeurs) ; l'épaisseur de blindage (m, défaut 0.10) s'ajoute 2 fois
    à la largeur entre blindages quand la tranchée est blindée (h >= 1,30 m) :
    `ep_blindage_eu_ep` pour EU/EP, `ep_blindage_aep` pour l'AEP ; l'ancien
    `ep_blindage` seul vaut pour les deux, une clé explicite l'emporte.
    L'ancien `largeur_auto=True` vaut les deux cases à la fois.
    """
    from .calc_cubature import calculer_cubature_reseau
    from ..config_dialog import get_cubature_config
    cfg = dict(get_cubature_config())
    cfg.update(reglages or {})
    from .calc_cubature import compat_largeur_auto, compat_ep_blindage
    compat_largeur_auto(cfg, reglages)
    compat_ep_blindage(cfg, reglages)
    lignes = calculer_cubature_reseau(_couches(reseau), cfg, reseau)
    # Seules les grandeurs additives se totalisent (longueurs, surfaces,
    # volumes) ; err_* se compte. Sommer diametres, pentes ou cotes ne veut rien dire.
    totaux = {}
    for l in lignes:
        for k, v in l.items():
            if k in ("err_debut", "err_fin"):
                totaux[k] = totaux.get(k, 0) + (1 if v else 0)
            elif (k in ("l2d", "l3d", "surface", "volume") or k.startswith("vol_"))                     and isinstance(v, (int, float)):
                totaux[k] = round(totaux.get(k, 0) + v, 3)
    return {"reseau": reseau, "lignes": lignes, "totaux": totaux,
            "config": cfg, "nombre": len(lignes)}


def croisements(seuil=0.20, reseaux=None, meme_reseau=False, tiers=False,
                epaisseur_paroi=0.0, carte=False):
    """Croisements entre réseaux et distance verticale libre entre ouvrages.

    Rend la liste des croisements 2D entre conduites / branchements de
    réseaux différents (EU, EP, AEP), triée par distance libre croissante.
    Chaque élément : `x`, `y`, `a` et `b` (réseau, rôle, id, nom, dn, fe,
    gen_inf, gen_sup), `dz` (m, négatif = conflit ; None si une cote manque),
    `ecart_fe`, `statut` ('conflit' | 'insuffisant' | 'ok' | 'inconnue'),
    `raison`. `a` est l'ouvrage du dessus quand `dessus == 'a'`.

    `seuil` : distance minimale (m) sous laquelle le statut est « insuffisant »
    (0,20 par défaut : valeur courante, à confirmer selon le cahier des
    charges). `reseaux` : sous-ensemble de ('EU', 'EP', 'AEP') ; un réseau
    sans couches est ignoré. `epaisseur_paroi` (m) : ajoutée de part et d'autre
    (le DN seul donne la génératrice sans paroi). `tiers=True` : ajoute les
    réseaux DT-DICT importés, toujours « inconnue » (sans cote).
    `carte=True` : met aussi à jour la couche mémoire « Croisements réseaux ».
    """
    return _plugin().calculer_croisements(
        seuil=seuil, meme_reseau=meme_reseau, tiers=tiers,
        paroi=epaisseur_paroi, reseaux=reseaux, carte=carte)


def appareil_aep(point, type_appareil):
    """Pose un appareil AEP : type donné au nœud sous `point` (TOL_SNAP_M), ou
    nœud inséré sur la conduite la plus proche (coupée en deux).

    `type_appareil` : code du registre tools/reseaux.AEP_NOEUD_TYPES
    ('vanne', 'poteau_incendie', 'ventouse'…). `point` : QgsPointXY ou [x, y].
    """
    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY
    from . import reseaux as R
    if type_appareil not in R.AEP_NOEUD_TYPES:
        raise RuntimeError("Type AEP inconnu : %s. Types : %s"
                           % (type_appareil, ", ".join(R.AEP_NOEUD_TYPES)))
    return _poser_type_noeud("AEP", point, type_appareil)


def equipement_ep(point, type_equipement):
    """Pose un équipement EP (grille, avaloir, caniveau…) : type donné au
    regard EP sous `point` (TOL_SNAP_M), ou regard inséré sur le collecteur le
    plus proche (coupé en deux).

    `type_equipement` : code de tools/reseaux.EP_TYPES — 'regard' (regard de
    visite, champ `type` vide), 'grille_avaloir', 'grille_circulaire',
    'avaloir' (bouche d'égout), 'avaloir_selectif', 'caniveau_grille'.
    `point` : QgsPointXY ou [x, y]. L'équipement reste un regard de la
    topologie : cotes, profils et cubature le lisent comme avant.
    """
    from . import reseaux as R
    if type_equipement not in R.EP_TYPES:
        raise RuntimeError("Type EP inconnu : %s. Types : %s"
                           % (type_equipement, ", ".join(R.EP_TYPES)))
    return _poser_type_noeud("EP", point, type_equipement)


def _poser_type_noeud(reseau, point, code):
    """Cœur d'`appareil_aep` et d'`equipement_ep` : donne `code` au regard
    (ou nœud) sous `point`, ou en insère un sur la conduite la plus proche."""
    from qgis.core import QgsFeature, QgsGeometry, QgsPointXY
    if not isinstance(point, QgsPointXY):
        point = QgsPointXY(float(point[0]), float(point[1]))
    from . import reseaux as R
    from .spatial_utils import nearest_point_feature, nearest_line_feature
    # EP : le regard de visite s'écrit NULL (rendu et exports d'avant).
    valeur = R.ep_type_stocke(code) if reseau == "EP" else code
    type_appareil = code
    jeu = _couches(reseau)
    noeuds = jeu["regard"]
    idx = noeuds.fields().indexOf("type")
    if idx < 0:
        raise RuntimeError("Champ « type » absent de %s." % noeuds.name())
    noeud, _d = nearest_point_feature(noeuds, point, TOL_SNAP_M)
    if noeud is not None:
        noeuds.startEditing()
        noeuds.changeAttributeValue(noeud.id(), idx, valeur)
        noeuds.commitChanges()
        noeuds.triggerRepaint()
        return {"noeud": noeud.id(), "type": type_appareil, "insere": False}
    cond, proj, _d = nearest_line_feature(jeu["conduite"], point, 5.0)
    if cond is None:
        raise RuntimeError("Aucune conduite %s à moins de 5 m du point." % reseau)
    from .insert_regard_tool import InsertRegardTool
    outil = InsertRegardTool(_iface().mapCanvas(), {}, {})
    feat = QgsFeature(noeuds.fields())
    feat.setGeometry(QgsGeometry.fromPointXY(proj))
    feat.setAttribute("type", valeur)
    # Cotes interpolees entre les deux noeuds de la conduite coupee : un noeud
    # insere sans TN echappait a `couverture_aep` et sortait vide des profils.
    cotes = {}
    g = cond.geometry()
    line = g.asPolyline()
    if len(line) >= 2 and g.length() > 0:
        t = g.lineLocatePoint(QgsGeometry.fromPointXY(proj)) / g.length()
        a, _da = nearest_point_feature(noeuds, QgsPointXY(line[0]), TOL_SNAP_M)
        b, _db = nearest_point_feature(noeuds, QgsPointXY(line[-1]), TOL_SNAP_M)
        for champ in ("tn", "fe_radier", "profondeur"):
            if a is None or b is None or noeuds.fields().indexOf(champ) < 0:
                continue
            va, vb = _nb(a[champ]), _nb(b[champ])
            if va is not None and vb is not None:
                cotes[champ] = round(va + (vb - va) * t, 3)
                feat.setAttribute(champ, cotes[champ])
    noeuds.startEditing()
    noeuds.addFeature(feat)
    noeuds.commitChanges()
    outil._split_conduite(jeu["conduite"], cond, proj, jeu.get("branchement"))
    if reseau != "AEP":
        # Comme « Insérer un regard » : pentes et piquages des deux morceaux.
        from .calc_pentes import recalc_apres_edition
        recalc_apres_edition(jeu)
    return {"type": type_appareil, "insere": True, "x": proj.x(), "y": proj.y(),
            "cotes": cotes}


def branchements_auto(reseau, conduites=None, mode="parcelle", cote="deux",
                      distance_max=10.0, apercu=False, diametre=None,
                      materiau=None):
    """Magic Box : branchements automatiques sur des tronçons choisis.

    `conduites` : identifiants (fid) des conduites du réseau à desservir ;
    None = toutes. `mode` : "parcelle" (une par parcelle riveraine, même non
    bâtie), "bati" (une par bâtiment) ou "numero" (une par adresse BAN).
    `cote` : "deux", "gauche" ou "droite", dans le sens de numérisation de la
    conduite. Couches de fond requises : parcelles (parcelle, numero), bâti
    (bati), « BAN Adresses » (numero).

    Même moteur que le bouton Magic Box : piquage perpendiculaire au milieu du
    front de rue, arrêt sur la limite de parcelle, cibles déjà raccordées
    laissées telles quelles, piquage tenu à 1 m (`ECART_RESEAU`) d'un
    branchement d'un autre réseau sur la même façade, branchement de moins de
    0,10 m (`LONGUEUR_MIN`) écarté. `avertissements` signale une couche de
    fond chargée sur une autre zone que les tronçons (aucune cible, sinon). `apercu=True` rend les propositions sans rien
    écrire ; sinon elles sont tracées par l'outil branchement (tabouret,
    robinet AEP, contrôle topologique), avec `diametre` / `materiau` pour ce
    seul appel, standard du réseau sinon.
    """
    from . import magic_branchements as MB
    if mode not in MB.MODES:
        raise RuntimeError("mode inconnu : %s. Modes : %s" % (mode, ", ".join(MB.MODES)))
    if cote not in MB.COTES:
        raise RuntimeError("cote inconnu : %s. Côtés : %s" % (cote, ", ".join(MB.COTES)))
    manquantes = MB.couches_manquantes(mode)
    if manquantes:
        raise RuntimeError("Couches de fond absentes : %s (voir fonds())."
                           % ", ".join(manquantes))
    jeu = _couches(reseau)
    fids = (list(conduites) if conduites is not None
            else [f.id() for f in jeu["conduite"].getFeatures()])
    res = MB.calculer(jeu, fids, mode, distance_max, cote)
    propositions = [{"cible": p["cible"],
                     "piquage": [round(p["pa"].x(), 3), round(p["pa"].y(), 3)],
                     "limite": [round(p["pb"].x(), 3), round(p["pb"].y(), 3)]}
                    for p in res["propositions"]]
    sortie = {"reseau": reseau, "mode": mode, "cote": cote,
              "propositions": propositions, "ecartes": res["ecartes"],
              "avertissements": [MB.texte_hors_zone(h) for h in
                                 MB.couches_hors_zone(mode, jeu["conduite"], fids,
                                                      distance_max)]}
    if apercu or not res["propositions"]:
        sortie["faits"] = 0
        return sortie
    if diametre is None and materiau is None:
        diametre, materiau = MB.defauts_branchement(reseau)
    trace = MB.tracer(_iface().mapCanvas(), reseau, jeu, res["propositions"],
                      diametre=diametre, materiau=materiau)
    sortie.update(faits=trace["faits"], echecs=trace["echecs"],
                  messages=trace["messages"])
    return sortie


def couverture_aep(couverture=None):
    """AEP : fil d'eau = TN − couverture − DN et profondeur = TN − fil d'eau,
    sur tous les nœuds et terminaux qui ont un TN. Même calcul que le bouton
    « Couverture → FE » du Tableau de saisie."""
    from . import reseaux as R
    from ..gui.tableau_saisie_dialog import TableauSaisieDialog
    from qgis.PyQt.QtWidgets import QInputDialog
    cv = R.couverture_aep() if couverture is None else float(couverture)
    dlg = TableauSaisieDialog(_couches("EU"), _couches("EP"), iface=_iface(),
                              couches_aep=_couches("AEP"))
    origine = QInputDialog.getDouble
    QInputDialog.getDouble = staticmethod(lambda *a, **k: (cv, True))
    try:
        dlg._set_reseau("AEP")
        dlg._appliquer_couverture()
        texte = dlg.lbl_status.text()
    finally:
        QInputDialog.getDouble = origine
        dlg.close()
        dlg.deleteLater()
    return {"couverture": cv, "message": texte}


def coupe_type(reseau="EU", dossier=None, reglages=None):
    """Exporte la coupe type de tranchée du réseau (PDF)."""
    from .coupe_type import exporter_coupe_type
    from ..config_dialog import get_cubature_config
    cfg = dict(get_cubature_config())
    cfg.update(reglages or {})
    from .calc_cubature import compat_largeur_auto, compat_ep_blindage
    compat_largeur_auto(cfg, reglages)
    compat_ep_blindage(cfg, reglages)
    dossier = _chemin(dossier or os.path.join("~", "Documents", "CanaPlan"))
    os.makedirs(dossier, exist_ok=True)
    jeu = _couches(reseau)
    with sans_fenetre() as sf:
        # exporter_coupe_type rend (chemin, stats), ou (None, None) si le
        # réseau ne permet pas de coupe : on ne met pas le tuple dans "fichier".
        chemin, stats = exporter_coupe_type(jeu, cfg, reseau, dossier)
    return {"fichier": chemin, "stats": stats, "messages": sf.messages}


# ═════════════════════════════════════════════════════════════════════════
#  EXPORTS ET IMPORTS MÉTIER
# ═════════════════════════════════════════════════════════════════════════

def exporter_dxf(dossier=None, emprise=None):
    """Export DXF 2018 de l'emprise visible (ou de `emprise`), échelle 1/200.

    Les étiquettes ne survivent qu'en DXF 2018 ; en 2013 elles sont perdues.
    Nécessite ezdxf (voir `dependances_manquantes()`).

    `fichiers` : les DXF écrits par l'appel, y compris un fichier du même nom
    réécrit — la confirmation d'écrasement reçoit oui. Seuls les noms nouveaux
    étaient rendus : un second export dans le même dossier renvoyait une liste
    vide alors que le fichier avait bien été remplacé.
    """
    import glob
    canvas = _iface().mapCanvas()
    if emprise is not None:
        canvas.setExtent(emprise)
        canvas.refresh()
    dossier = _chemin(dossier or os.path.join("~", "Documents", "CanaPlan"))
    os.makedirs(dossier, exist_ok=True)
    def _dates():
        return {p: os.path.getmtime(p)
                for p in glob.glob(os.path.join(dossier, "*.dxf"))}

    avant = _dates()
    with sans_fenetre() as sf:
        _plugin()._export_dxf_direct(out_dir=dossier)
    ecrits = sorted(p for p, t in _dates().items()
                    if p not in avant or t > avant[p])
    return {"fichiers": ecrits, "messages": sf.messages}


def controle_stareau(type_fichier="ASS"):
    """Contrôle de conformité StaR-Eau (CNIG/ASTEE) avant export.

    Retourne les non-conformités : champs obligatoires vides, ouvrages
    orphelins, géométries douteuses. À passer avant `exporter_stareau`.
    `type_fichier` : "ASS" (assainissement EU/EP) ou "EAU" (réseau AEP),
    comme la clé `type_fichier` des paramètres d'export.
    """
    _france_seulement("controle_stareau")
    from .stareau_export import check_conformity, source_layers
    domaine = "EAU" if type_fichier == "EAU" else "ASS"
    return {"couches_sources": [c.name() for c in source_layers().values() if c],
            "type_fichier": domaine,
            "controle": check_conformity(domaine=domaine)}


def exporter_stareau(parametres, chemin):
    """Écrit le GeoPackage StaR-Eau (CNIG/ASTEE).

    `parametres` : dict attendu par `stareau_export.export_stareau` (maître
    d'ouvrage, commune, date de relevé, précision…). Voir
    `gui/stareau_export_dialog.params()` pour la liste exacte.
    """
    _france_seulement("exporter_stareau")
    from .stareau_export import export_stareau
    chemin = os.path.expanduser(chemin)
    with sans_fenetre() as sf:
        path, stats = export_stareau(parametres, chemin)
    return {"fichier": path, "stats": stats, "messages": sf.messages}


def importer_star_dt(fichiers, dossier_sortie, types=None):
    """Importe des fichiers d'échange Star-DT vers des couches SIG."""
    _france_seulement("importer_star_dt")
    from .star_dt_import import import_star_dt
    dossier_sortie = os.path.expanduser(dossier_sortie)
    os.makedirs(dossier_sortie, exist_ok=True)
    with sans_fenetre() as sf:
        crees = import_star_dt([os.path.expanduser(f) for f in fichiers],
                               dossier_sortie, selected_types=types)
    return {"couches_creees": crees, "fichiers_lus": len(fichiers),
            "messages": sf.messages}


def importer_dxf(fichier, sortie=None, **options):
    """Convertit un DXF/DWG en GeoPackage via le fournisseur intégré.

    `sortie` : chemin d'un fichier .gpkg, ou d'un dossier (créé au besoin) où le
    GeoPackage prend le nom du DXF. Une erreur est levée si rien n'est écrit.

    Les étiquettes ne sont récupérées que depuis un DXF 2018. Nécessite ezdxf.
    """
    import processing
    from .dxf_convert.alg_cad_to_gis_convert import AlgCadToGisConvert
    fichier = os.path.expanduser(fichier)
    sortie = os.path.expanduser(sortie or os.path.splitext(fichier)[0] + ".gpkg")
    if not sortie.lower().endswith(".gpkg"):
        # Un dossier : le moteur y écrirait « bundle.gpkg » sans le créer, donc rien.
        sortie = os.path.join(sortie, os.path.splitext(os.path.basename(fichier))[0] + ".gpkg")
    os.makedirs(os.path.dirname(os.path.abspath(sortie)), exist_ok=True)
    # L'algorithme est joue directement : son fournisseur n'est pas inscrit au
    # registre Processing (seul `canaplan` l'est), et l'ancien appel par nom
    # « cad_to_gis:convert » echouait toujours. Le systeme source vaut celui
    # du projet : le defaut de l'algorithme (EPSG:3826) n'a rien de francais.
    srid = QgsProject.instance().crs().postgisSrid() or 2154
    params = {"INPUT": fichier, "OUT_GPKG": sortie, "SRC_EPSG": srid}
    params.update(options)
    with sans_fenetre() as sf:
        res = processing.run(AlgCadToGisConvert(), params)
    if "<li>" not in (res.get("SUMMARY") or ""):
        raise RuntimeError("Import DXF : aucune couche écrite dans %s (DXF vide, "
                           "calques filtrés ou GeoPackage verrouillé) — détail "
                           "dans le journal « Traitement »." % sortie)
    return {"sortie": res.get("OUT_GPKG") or sortie,
            "resume": res.get("SUMMARY"), "messages": sf.messages}


# ═════════════════════════════════════════════════════════════════════════
#  PROJETS ET DIAGNOSTIC
# ═════════════════════════════════════════════════════════════════════════

def projets_recents():
    """Les derniers projets .bet ouverts, du plus récent au plus ancien."""
    from .projet_bet import recent_projects, current_bet_name, project_dir
    return {"recents": recent_projects(), "courant": current_bet_name(),
            "dossier": project_dir()}


def enregistrer_sous(chemin):
    """Enregistre le projet sous un nouveau nom, sans boîte de dialogue."""
    from .projet_bet import _do_save
    chemin = os.path.expanduser(chemin)
    if not chemin.endswith(".bet"):
        chemin += ".bet"
    base = os.path.splitext(chemin)[0]
    os.makedirs(os.path.dirname(chemin) or ".", exist_ok=True)
    t = time.perf_counter()
    with sans_fenetre() as sf:
        erreurs = _do_save(_plugin(), _iface(), base + "_tmp.gpkg", chemin,
                           silencieux=True)
    return {"bet": chemin, "secondes": round(time.perf_counter() - t, 2),
            "erreurs": erreurs or [], "messages": sf.messages}


def dependances_manquantes():
    """Bibliothèques tierces absentes, par fonction.

    'dxf' : export DXF et conversion DXF/DWG. 'pdf' : assemblage du PDF
    complet. Tout le reste du plugin fonctionne sans elles.
    """
    from . import dependances
    return {"dxf": dependances.manquants(dependances.REQUIS),
            "pdf": dependances.manquants(dependances.REQUIS_PDF)}


def verifier(reseau="EU"):
    """Contrôle de cohérence avant livraison : renseignement, pentes, topologie.

    Rend, par rôle, le nombre d'entités et les champs restés vides ; la liste
    des conduites en contre-pente ; et le contrôle des branchements.
    """
    from .branchement_libre import ids_libres
    jeu = _couches(reseau)
    manques = {}
    # Memes champs que le Tableau de saisie (diametre des regards et tabourets
    # compris), pour que les deux comptes de valeurs manquantes concordent.
    # AEP : reseau sous pression, ni pente ni cote de piquage ; les noeuds
    # sans numero (coudes, tes, reductions) sont normaux.
    aep = reseau == "AEP"
    regles = (
        ("regard", ("tn", "profondeur", "fe_radier") if aep
         else ("nom", "tn", "profondeur", "fe_radier", "diametre")),
        ("tabouret", ("nom", "tn", "profondeur", "fe_entree")
         + (() if aep else ("diametre",))),
        ("conduite", ("diametre", "materiau") + (() if aep else ("pente",))),
        ("branchement", ("diametre", "materiau")
         + (() if aep else ("cote_piquage",))),
    )
    for role, champs in regles:
        couche = jeu[role]
        vides = {c: 0 for c in champs if couche.fields().indexOf(c) >= 0}
        libres = (ids_libres(couche) if role == "branchement" else set())
        for f in couche.getFeatures():
            for c in vides:
                # Un branchement non raccordé n'a pas de cote de piquage à déduire.
                if c == "cote_piquage" and f.id() in libres:
                    continue
                v = f[c]
                if v is None or str(v) == "NULL" or v == "":
                    vides[c] += 1
        manques[role] = {"entites": couche.featureCount(),
                         "champs_vides": {k: v for k, v in vides.items() if v}}
    if aep:
        return {"reseau": reseau, "renseignement": manques,
                "conduites_en_contre_pente": [],
                "branchements": {"sans_objet": "reseau sous pression"}}
    contre_pentes = [f.id() for f in jeu["conduite"].getFeatures()
                     if f["pente"] is not None and str(f["pente"]) != "NULL"
                     and float(f["pente"]) < 0]
    return {"reseau": reseau, "renseignement": manques,
            "conduites_en_contre_pente": contre_pentes,
            "branchements": controler_branchements(reseau)}


#: Sommaire de l'API, par domaine. Sert à `aide()` et à la documentation.
# ═════════════════════════════════════════════════════════════════════════
#  SUITES ET RECETTES
# ═════════════════════════════════════════════════════════════════════════
#
# Ce que coûte un pilotage distant, ce n'est pas le calcul — les verbes de ce
# module rendent la main en moins d'une seconde — c'est l'aller-retour : le
# pilote envoie un appel, attend, réfléchit, en envoie un autre. Sur une
# séance mesurée, 87 % du temps était de la latence d'échange, 13 % du travail
# réel. La bonne réponse n'est donc pas d'accélérer les fonctions, mais d'en
# passer plusieurs d'un coup.
#
# `suite()` exécute une liste d'appels en un seul échange. `recette()` est la
# même chose, nommée, paramétrée et rangée dans un fichier : la procédure de
# travail écrite une fois, rejouée à volonté.
#
# Deux substitutions suffisent à tout enchaîner :
#
#   "$param"        la valeur passée à l'appel, ou le défaut de la recette ;
#   "@etape.chemin" le résultat d'une étape précédente.
#
# La seconde règle un problème que rien d'autre ne règle : l'axe de rue est un
# `QgsGeometry`, qui ne franchit aucun protocole. Dans une suite il ne sort
# jamais de QGIS — l'étape qui le fabrique le nomme, l'étape suivante le
# reprend par son nom.


def _vide(valeur):
    """Vrai pour None, un NULL de champ QGIS, ou une chaine vide / "NULL".

    Un champ `nom` jamais renseigne revient en NULL : passe tel quel a
    `renumeroter`, il valait faux et l'orientation demandee etait ignoree sans
    un mot. Il faut donc un test explicite, partout ou une valeur peut venir
    d'un attribut.
    """
    if valeur is None:
        return True
    try:
        if hasattr(valeur, "isNull") and valeur.isNull():
            return True
    except (AttributeError, TypeError, RuntimeError):
        pass
    if isinstance(valeur, str) and (not valeur.strip()
                                    or valeur.strip().upper() == "NULL"):
        return True
    return False


def _numero(nom):
    """Le nombre qui termine un nom d'ouvrage : REU12 -> 12, sinon None."""
    if _vide(nom):
        return None
    chiffres = ""
    for c in reversed(str(nom)):
        if c.isdigit():
            chiffres = c + chiffres
        else:
            break
    return int(chiffres) if chiffres else None


def _appel_public(nom):
    """La fonction publique `nom`, ou une erreur si elle n'existe pas.

    Une suite ne peut appeler que les verbes documentés par `aide()` : pas
    d'accès arbitraire au module depuis un fichier de recette.
    """
    permis = {n for noms in DOMAINES.values() for n in noms}
    if nom not in permis:
        raise RuntimeError("Appel inconnu : %s (voir aide())" % nom)
    fonction = globals().get(nom)
    if not callable(fonction):
        raise RuntimeError("Appel indisponible : %s" % nom)
    return fonction


def _chemin_valeur(racine, chemin):
    """Descend `chemin` ('regards[-1].nom') dans un résultat déjà obtenu."""
    valeur = racine
    for morceau in chemin.split("."):
        if not morceau:
            continue
        nom, _, reste = morceau.partition("[")
        if nom:
            if isinstance(valeur, dict):
                if nom not in valeur:
                    raise RuntimeError("Clé absente du résultat : %s" % nom)
                valeur = valeur[nom]
            else:
                valeur = getattr(valeur, nom)
        while reste:
            index, _, reste = reste.partition("]")
            valeur = valeur[int(index)]
            reste = reste.lstrip("[")
    return valeur


def _resoudre(valeur, parametres, nommes):
    """Remplace les "$param" et "@etape.chemin" partout dans `valeur`."""
    if isinstance(valeur, dict):
        return {k: _resoudre(v, parametres, nommes) for k, v in valeur.items()}
    if isinstance(valeur, (list, tuple)):
        return [_resoudre(v, parametres, nommes) for v in valeur]
    if not isinstance(valeur, str) or len(valeur) < 2:
        return valeur
    if valeur[0] == "$":
        cle = valeur[1:]
        if cle not in parametres:
            raise RuntimeError("Paramètre inconnu : %s (connus : %s)"
                               % (cle, ", ".join(sorted(parametres)) or "aucun"))
        return parametres[cle]
    if valeur[0] == "@":
        nom, _, chemin = valeur[1:].partition(".")
        if nom not in nommes:
            raise RuntimeError("Étape non nommée ou pas encore jouée : %s "
                               "(nommées : %s)"
                               % (nom, ", ".join(nommes) or "aucune"))
        return _chemin_valeur(nommes[nom], chemin)
    return valeur


def _serialisable(valeur, rang=0):
    """Rend `valeur` transmissible : ce qui ne l'est pas devient sa description.

    Un résultat d'étape peut contenir un `QgsGeometry` — utile à l'étape
    suivante, intransmissible au pilote. Le compte rendu en garde une trace
    lisible plutôt que d'échouer à la sérialisation.
    """
    if valeur is None or isinstance(valeur, (bool, int, float, str)):
        return valeur
    if rang > 6:
        return "…"
    if isinstance(valeur, dict):
        return {str(k): _serialisable(v, rang + 1) for k, v in valeur.items()}
    if isinstance(valeur, (list, tuple, set)):
        return [_serialisable(v, rang + 1) for v in valeur]
    if isinstance(valeur, QgsGeometry):
        return "<QgsGeometry %s, %.2f m>" % (
            "vide" if valeur.isEmpty() else valeur.wkbType(), valeur.length())
    return repr(valeur)[:200]


def _references(valeur, sortie):
    """Collecte tous les "$param" et "@etape.chemin" d'une valeur d'etape."""
    if isinstance(valeur, dict):
        for v in valeur.values():
            _references(v, sortie)
    elif isinstance(valeur, (list, tuple)):
        for v in valeur:
            _references(v, sortie)
    elif isinstance(valeur, str) and len(valeur) >= 2 and valeur[0] in "$@":
        sortie.append(valeur)


OPERATEURS_ATTENDU = ("egal", "vide", "non_vide", "min", "max",
                      "contient", "taille")


def _confronter(resultat, attentes):
    """Confronte le resultat d'une etape a ce qu'elle promettait.

    Sans cela une recette pouvait conclure "ok" en rendant n'importe quoi :
    `coter_mnt` a rendu un reseau a quatre contre-pentes et six metres de
    profondeur en tete, etat `ok`, parce que personne ne regardait le
    resultat de l'etape `verifier` qu'elle venait de jouer.

    Chaque cle est un chemin dans le resultat ("branchements.anomalies"),
    chaque valeur une regle : soit une valeur attendue telle quelle, soit un
    dict d'operateurs — egal, vide, non_vide, min, max, contient, taille.
    """
    manques = []
    for chemin, regle in (attentes or {}).items():
        try:
            obtenu = _chemin_valeur(resultat, chemin)
        except Exception as err:
            manques.append("%s : absent du resultat (%s)" % (chemin, err))
            continue
        if not isinstance(regle, dict):
            regle = {"egal": regle}
        for op, ref in regle.items():
            if op == "egal" and obtenu != ref:
                manques.append("%s : %r attendu, %r obtenu" % (chemin, ref, obtenu))
            elif op == "vide" and bool(ref) != (not obtenu):
                manques.append("%s : %s attendu, %r obtenu"
                               % (chemin, "vide" if ref else "non vide", obtenu))
            elif op == "non_vide" and bool(ref) != bool(obtenu):
                manques.append("%s : %s attendu, %r obtenu"
                               % (chemin, "non vide" if ref else "vide", obtenu))
            elif op == "min" and (obtenu is None or float(obtenu) < float(ref)):
                manques.append("%s : au moins %s attendu, %r obtenu" % (chemin, ref, obtenu))
            elif op == "max" and (obtenu is None or float(obtenu) > float(ref)):
                manques.append("%s : au plus %s attendu, %r obtenu" % (chemin, ref, obtenu))
            elif op == "contient" and ref not in (obtenu or []):
                manques.append("%s : %r absent de %r" % (chemin, ref, obtenu))
            elif op == "taille" and len(obtenu or []) != int(ref):
                manques.append("%s : %s elements attendus, %d obtenus"
                               % (chemin, ref, len(obtenu or [])))
    return manques


def _params_requis(etapes, valeurs):
    """Les parametres que les etapes REELLEMENT jouees vont consommer.

    Exiger tout ce qui est declare obligeait a fournir les cotes de chantier
    meme pour une recette lancee sans coter, dont l'etape `caler_cotes` allait
    etre sautee. Une etape ecartee par son `si` n'exige plus rien.
    """
    requis = set()
    for etape in etapes:
        condition, negation = etape.get("si"), etape.get("si_non")
        ecartee = False
        try:
            if condition is not None and not _resoudre(condition, valeurs, {}):
                ecartee = True
            if negation is not None and _resoudre(negation, valeurs, {}):
                ecartee = True
        except (RuntimeError, KeyError, AttributeError, TypeError, IndexError):
            pass                          # indecidable : on suppose l'etape jouee
        if ecartee:
            continue
        refs = []
        _references(etape.get("args") or {}, refs)
        _references(condition, refs)
        _references(negation, refs)
        for ref in refs:
            if ref[0] == "$":
                requis.add(ref[1:])
    return requis


def _controler_etapes(etapes, parametres):
    """Verifie verbes, "$param" et "@etape" AVANT d'enregistrer une recette.

    Une faute de frappe dans un "$diametre" ne se voyait qu'a l'execution,
    apres les deux minutes de telechargement des fonds : le controle se fait
    donc a l'ecriture, ou il ne coute rien.

    Rend (erreurs, avertissements). Un "@etape" nomme sous condition `si` est
    un avertissement : la reference tient tant que la condition tient.
    """
    declares = set(parametres or {})
    erreurs, avertis = [], []
    nommes, nommes_si, utilises = set(), set(), set()
    for rang, etape in enumerate(etapes, 1):
        try:
            _appel_public(etape.get("appel"))
        except RuntimeError as err:
            erreurs.append("etape %d : %s" % (rang, err))
        for chemin, regle in (etape.get("attendu") or {}).items():
            if isinstance(regle, dict):
                for op in regle:
                    if op not in OPERATEURS_ATTENDU:
                        erreurs.append(
                            "etape %d : operateur inconnu dans attendu.%s : %s "
                            "(connus : %s)" % (rang, chemin, op,
                                               ", ".join(OPERATEURS_ATTENDU)))
        refs = []
        _references(etape.get("args") or {}, refs)
        _references(etape.get("attendu") or {}, refs)
        _references(etape.get("si"), refs)
        _references(etape.get("si_non"), refs)
        for ref in refs:
            if ref[0] == "$":
                cle = ref[1:]
                utilises.add(cle)
                if cle not in declares:
                    erreurs.append(
                        "etape %d : parametre non declare %s (declares : %s)"
                        % (rang, ref, ", ".join(sorted(declares)) or "aucun"))
            else:
                base = ref[1:].partition(".")[0]
                if base in nommes_si:
                    avertis.append(
                        "etape %d : %s vient d'une etape conditionnelle ; la "
                        "reference casse si la condition est fausse"
                        % (rang, ref))
                elif base not in nommes:
                    erreurs.append(
                        "etape %d : %s ne designe aucune etape nommee avant "
                        "elle (nommees : %s)"
                        % (rang, ref,
                           ", ".join(sorted(nommes | nommes_si)) or "aucune"))
        if etape.get("nomme"):
            conditionnelle = (etape.get("si") is not None
                              or etape.get("si_non") is not None)
            cible = nommes_si if conditionnelle else nommes
            cible.add(etape["nomme"])
    for cle in sorted(declares - utilises):
        avertis.append("parametre declare jamais utilise : $%s" % cle)
    return erreurs, avertis


def valider_recette(nom=None):
    """Controle une recette enregistree, ou toutes : verbes, $param, @etapes.

    Sert d'abord aux recettes ecrites avant que ce controle n'existe.
    """
    fiches = _charger_recettes()
    if nom is not None and nom not in fiches:
        raise RuntimeError("Recette inconnue : %s (connues : %s)"
                           % (nom, ", ".join(sorted(fiches)) or "aucune"))
    cibles = ([fiches[nom]] if nom is not None
              else sorted(fiches.values(), key=lambda f: f["nom"]))
    rapport = []
    for fiche in cibles:
        if fiche.get("erreur"):
            rapport.append({"nom": fiche["nom"], "etat": "illisible",
                            "erreurs": [fiche["erreur"]],
                            "avertissements": []})
            continue
        err, avert = _controler_etapes(fiche.get("etapes") or [],
                                       fiche.get("parametres") or {})
        rapport.append({"nom": fiche["nom"], "origine": fiche.get("origine"),
                        "etat": "erreur" if err else "ok",
                        "erreurs": err, "avertissements": avert})
    return rapport[0] if nom is not None else rapport


def suite(etapes, parametres=None, arret_si_erreur=True, sorties=None,
          reprendre_a=1):
    """Exécute une liste d'appels de l'API en un seul échange.

    Chaque étape est un dict :

        {"appel": "tracer_conduite",        # verbe public, cf. aide()
         "args": {"reseau": "EU", "axe": "@axe"},
         "nomme": "conduite",               # pour s'y référer plus loin
         "si": "$avec_export",              # étape sautée si la valeur est fausse
         "si_non": "$adresse",              # ...ou si la valeur est vraie
         "attendu": {"regards": {"min": 2}},  # sinon l'étape est en échec
         "ignorer_erreur": false}

    `sorties` nomme les étapes dont le résultat brut est rendu dans
    `valeurs` : c'est ce qui permet à une recette d'en appeler une autre et
    d'en récupérer une géométrie, que la sérialisation du compte rendu
    réduirait à sa description.

    `reprendre_a` reprend à l'étape de ce rang, les précédentes étant
    déclarées sautées — utile après un échec tardif, pour ne pas rejouer
    deux minutes de téléchargement de fonds. Les valeurs nommées par les
    étapes sautées n'existent alors pas : une référence `@` vers elles
    échoue.

    Rend le compte rendu de chaque étape — appel résolu, durée, résultat — et
    l'état final. Sans `arret_si_erreur`, la suite continue et l'erreur reste
    consignée dans l'étape fautive.
    """
    parametres = dict(parametres or {})
    nommes, comptes = {}, []
    t_total = time.perf_counter()
    for rang, etape in enumerate(etapes, 1):
        nom = etape.get("appel")
        cr = {"rang": rang, "appel": nom}
        if rang < int(reprendre_a or 1):
            cr["etat"] = "sautee (reprise)"
            comptes.append(cr)
            continue
        try:
            condition = etape.get("si")
            if condition is not None and not _resoudre(condition, parametres, nommes):
                cr["etat"] = "sautee"
                comptes.append(cr)
                continue
            negation = etape.get("si_non")
            if negation is not None and _resoudre(negation, parametres, nommes):
                cr["etat"] = "sautee"
                comptes.append(cr)
                continue
            fonction = _appel_public(nom)
            args = _resoudre(etape.get("args") or {}, parametres, nommes)
            cr["args"] = _serialisable(args)
            t0 = time.perf_counter()
            resultat = fonction(**args)
            cr["secondes"] = round(time.perf_counter() - t0, 2)
            cr["etat"] = "ok"
            cr["resultat"] = _serialisable(resultat)
            attendu = etape.get("attendu")
            if attendu:
                manques = _confronter(resultat,
                                      _resoudre(attendu, parametres, nommes))
                if manques:
                    cr["etat"] = "attente non tenue"
                    cr["attentes"] = manques
                    comptes.append(cr)
                    if arret_si_erreur and not etape.get("ignorer_erreur"):
                        return {"etapes": comptes, "etat": "erreur",
                                "secondes": round(time.perf_counter() - t_total, 2),
                                "echouee": rang}
                    continue
            if etape.get("nomme"):
                nommes[etape["nomme"]] = resultat
        except Exception as err:
            cr["etat"] = "erreur"
            cr["erreur"] = "%s: %s" % (type(err).__name__, err)
            comptes.append(cr)
            if arret_si_erreur and not etape.get("ignorer_erreur"):
                return {"etapes": comptes, "etat": "erreur",
                        "secondes": round(time.perf_counter() - t_total, 2),
                        "echouee": rang}
            continue
        comptes.append(cr)
    final = {"etapes": comptes, "etat": "ok",
             "secondes": round(time.perf_counter() - t_total, 2),
             "nommees": sorted(nommes)}
    if sorties:
        # Brut, non serialise : c'est par la qu'une geometrie passe d'une
        # recette a celle qui l'appelle.
        final["valeurs"] = {c: nommes[c] for c in sorties if c in nommes}
        absents = [c for c in sorties if c not in nommes]
        if absents:
            final["sorties_absentes"] = absents
    return final


def _dossiers_recettes():
    """Les deux dossiers de recettes : celles livrées, puis celles de l'agent."""
    from qgis.core import QgsApplication
    livrees = os.path.join(os.path.dirname(__file__), "recettes")
    perso = os.path.join(QgsApplication.qgisSettingsDirPath(), "CanaPlan",
                         "recettes")
    return [("livree", livrees), ("perso", perso)]


def _charger_recettes():
    fiches = {}
    for origine, dossier in _dossiers_recettes():
        if not os.path.isdir(dossier):
            continue
        for fichier in sorted(os.listdir(dossier)):
            if not fichier.endswith(".json"):
                continue
            chemin = os.path.join(dossier, fichier)
            try:
                with open(chemin, encoding="utf-8") as flux:
                    fiche = json.load(flux)
            except Exception as err:
                fiches[os.path.splitext(fichier)[0]] = {
                    "nom": os.path.splitext(fichier)[0],
                    "erreur": "%s: %s" % (type(err).__name__, err),
                    "origine": origine, "fichier": chemin}
                continue
            fiche.setdefault("nom", os.path.splitext(fichier)[0])
            fiche["origine"] = origine       # une perso masque celle livrée
            fiche["fichier"] = chemin
            fiches[fiche["nom"]] = fiche
    return fiches


def _resume_court(texte, limite=220):
    """La premiere phrase d'un resume, pour un sommaire lisible."""
    texte = " ".join((texte or "").split())
    if not texte:
        return ""
    # Accumuler jusqu'a une phrase qui dise quelque chose : un resume ouvert
    # par « BLOC. » se serait resume a « BLOC. ».
    coupe, garde = 0, 0
    while 0 <= coupe < limite:
        coupe = texte.find(". ", coupe + 1)
        if coupe < 0:
            break
        garde = coupe + 1
        if garde >= 40:
            break
    if garde < 40:
        garde = 0          # une seule phrase, ou trop courte : tout garder
    if 0 < garde <= limite:
        return texte[:garde]
    return texte if len(texte) <= limite else texte[:limite - 1].rstrip() + "…"


def _fiche_courte(fiche):
    """Une recette en sommaire : ce qu'elle fait, ce qu'elle exige, un exemple.

    Distinguer les parametres exiges de ceux qui ont un defaut evite d'avoir
    a ouvrir la fiche complete pour savoir quoi fournir.
    """
    params = fiche.get("parametres") or {}
    etapes = fiche.get("etapes") or []
    sans_valeur = {c for c, v in params.items() if v is None}
    # Ce que le moteur exigera vraiment : une etape ecartee par son `si`
    # n'exige rien. Annoncer autre chose ferait mentir le sommaire.
    try:
        consommes = _params_requis(etapes, params)
    except Exception:
        consommes = set(params)
    requis = sorted(sans_valeur & consommes)
    conditionnels = sorted(sans_valeur - consommes)
    exemple = ", ".join(['%s=…' % c for c in requis])
    return {"nom": fiche["nom"],
            "resume": _resume_court(fiche.get("resume", "")),
            "requis": requis,
            "requis_si_active": conditionnels,
            "optionnels": {c: v for c, v in params.items() if v is not None},
            "etapes": len(fiche.get("etapes", [])),
            "origine": fiche.get("origine"),
            "exemple": 'api.recette("%s"%s)' % (fiche["nom"],
                                                ", " + exemple if exemple else "")}


GRAMMAIRE_RECETTE = {
    "principe": "Une recette est une suite d'appels rangee dans un JSON, avec "
                "ses parametres et leurs valeurs par defaut. Elle se rejoue, "
                "se compose et se controle ; un enchainement ecrit a la main "
                "ne fait rien de tout cela.",
    "fiche": {
        "nom": "identifiant, egal au nom du fichier",
        "resume": "ce que la recette fait, et ce qu'elle laisse a faire",
        "parametres": "valeurs par defaut ; null = a fournir a l'appel",
        "sorties": "noms d'etapes dont le resultat BRUT est rendu dans "
                   "`valeurs` — c'est par la qu'une geometrie passe a la "
                   "recette appelante, la serialisation la reduirait sinon "
                   "a sa description",
        "etapes": "la liste des appels",
    },
    "etape": {
        "appel": "un verbe public, et lui seul (cf. aide()) — pas d'acces "
                 "arbitraire au module depuis un fichier de recette",
        "args": "les arguments de l'appel",
        "nomme": "nom sous lequel s'y referer plus loin, via @nom",
        "si": "etape sautee si la valeur est fausse ; ses parametres ne sont "
              "alors plus exiges",
        "si_non": "l'inverse — etape sautee si la valeur est vraie. Les deux "
                  "ensemble ecrivent une alternative : meme appel, deux "
                  "etapes, conditions opposees",
        "attendu": "ce que le resultat doit verifier, sinon l'etape echoue",
        "ignorer_erreur": "poursuivre malgre l'echec de cette etape",
    },
    "references": {
        "$parametre": "la valeur d'un parametre de la recette",
        "@etape.chemin": "un morceau du resultat d'une etape nommee : "
                         "@ext.aval_fid, @num.regards[-1], @p.valeurs.axe",
    },
    "attendu": {
        "egal": "valeur exacte", "vide": "true = doit etre vide",
        "non_vide": "true = ne doit pas etre vide",
        "min": "borne inferieure", "max": "borne superieure",
        "contient": "doit contenir cet element",
        "taille": "nombre d'elements attendu",
    },
    "composition": "Une etape peut appeler `recette` : les blocs "
                   "projet_sur_voie, tracer_reseau, coter_mnt et habiller "
                   "s'assemblent ainsi, au lieu de recopier leurs etapes.",
    "outils": {
        "recettes()": "le sommaire ; recettes(nom) la fiche complete",
        "recette(nom, **params)": "jouer une recette",
        "recette(..., reprendre_a=N)": "reprendre au rang N sans rejouer le "
                                       "debut (les fonds, surtout)",
        "valider_recette()": "controler verbes, $param et @etape",
        "enregistrer_recette(nom, etapes, resume, parametres)": "figer une "
            "sequence eprouvee ; elle est controlee avant d'etre ecrite",
    },
}


def recettes(nom=None):
    """Les procédures enregistrées : nom, résumé, paramètres, nombre d'étapes.

    Une recette est une suite d'appels rangée dans un fichier JSON, avec ses
    paramètres et leurs valeurs par défaut. Passer `nom` rend la fiche
    complète, étapes comprises.
    """
    fiches = _charger_recettes()
    if nom is not None:
        if nom not in fiches:
            raise RuntimeError("Recette inconnue : %s (connues : %s)"
                               % (nom, ", ".join(sorted(fiches)) or "aucune"))
        return fiches[nom]
    return [_fiche_courte(f)
            for f in sorted(fiches.values(), key=lambda f: f["nom"])]


def recette(nom, arret_si_erreur=True, reprendre_a=1, **parametres):
    """Joue une recette enregistrée, ses paramètres complétés par défaut.

        api.recette("collecteur_de_rue", adresse="Rue …, 03250 …",
                    rue="Rue …", commune="…", pente=1.0)

    Rend le compte rendu de `suite()`, précédé du nom et des paramètres
    effectivement retenus.
    """
    fiche = recettes(nom)
    if fiche.get("erreur"):
        raise RuntimeError("Recette illisible : %s" % fiche["erreur"])
    attendus = dict(fiche.get("parametres") or {})
    inconnus = [p for p in parametres if p not in attendus]
    if inconnus:
        raise RuntimeError("Paramètre(s) hors recette : %s (attendus : %s)"
                           % (", ".join(inconnus), ", ".join(sorted(attendus))))
    attendus.update(parametres)
    etapes = fiche.get("etapes") or []
    requis = _params_requis(etapes, attendus)
    manquants = sorted(p for p in requis if attendus.get(p) is None)
    if manquants:
        raise RuntimeError(
            "Paramètre(s) sans valeur, exigés par les étapes qui vont être "
            "jouées : %s" % ", ".join(manquants))
    cr = suite(etapes, parametres=attendus, arret_si_erreur=arret_si_erreur,
               sorties=fiche.get("sorties"), reprendre_a=reprendre_a)
    cr["recette"] = nom
    cr["parametres"] = _serialisable(attendus)
    return cr


def enregistrer_recette(nom, etapes, resume=None, parametres=None):
    """Écrit une recette dans le dossier personnel du profil QGIS.

    C'est ainsi qu'une séquence éprouvée en direct devient une procédure
    rejouable : la passer telle quelle, avec les valeurs variables remplacées
    par des "$param".
    """
    if not nom or any(c in nom for c in "\\/:*?\"<>|"):
        raise RuntimeError("Nom de recette invalide : %r" % nom)
    if not isinstance(etapes, (list, tuple)) or not etapes:
        raise RuntimeError("`etapes` doit être une liste non vide.")
    erreurs, avertis = _controler_etapes(etapes, parametres)
    if erreurs:
        raise RuntimeError("Recette refusee :\n  - %s"
                           % "\n  - ".join(erreurs))
    dossier = _dossiers_recettes()[1][1]
    os.makedirs(dossier, exist_ok=True)
    chemin = os.path.join(dossier, nom + ".json")
    fiche = {"nom": nom, "resume": resume or "",
             "parametres": dict(parametres or {}), "etapes": list(etapes)}
    with open(chemin, "w", encoding="utf-8") as flux:
        json.dump(fiche, flux, ensure_ascii=False, indent=2)
    return {"nom": nom, "fichier": chemin, "etapes": len(etapes),
            "avertissements": avertis}


DOMAINES = {
    "Lecture et séance": ["etat", "lire", "verifier", "aide", "fermer",
                          "dependances_manquantes"],
    "Données externes": ["adresse", "voie", "axe_de_rue"],
    "Projet": ["nouveau_projet", "territoire", "charger", "enregistrer",
               "enregistrer_sous", "projets_recents"],
    "Fonds de plan": ["fonds", "attendre_fonds", "courbes_niveau"],
    "Dessin": ["implanter_regards", "tracer_conduite", "creer_branchements",
               "tracer_branchement_libre",
               "branchements_auto", "inserer_regard", "supprimer", "vider"],
    "Attributs et cotes": ["saisir", "extremites", "renumeroter", "tn_mnt",
                           "caler_cotes",
                           "recalculer_pentes", "controler_branchements"],
    "Eau potable (AEP)": ["appareil_aep", "couverture_aep"],
    "Équipements EP": ["equipement_ep"],
    "Présentation": ["styles", "etiquettes", "config"],
    "Calculs": ["cubature", "coupe_type", "croisements"],
    "Sorties": ["profil", "profil_groupe", "reglages_plan", "exporter",
                "exporter_async", "tache", "exporter_dxf", "controle_stareau",
                "exporter_stareau"],
    "Imports": ["importer_dxf", "importer_star_dt"],
    "Enchaînement": ["chantier"],
    "Recettes": ["suite", "recette", "recettes", "enregistrer_recette",
                 "valider_recette"],
}


def aide(domaine=None):
    """Sommaire du module : par ou commencer, les recettes, puis les verbes.

    Point d'entree pour qui decouvre le module. Il mene d'abord aux recettes
    — la reponse est souvent deja ecrite — puis donne la signature exacte et
    la premiere ligne de docstring de chaque verbe.

    L'ordre compte : un annuaire de cinquante verbes, recettes reléguées en
    fin de liste, se lit comme une invitation a reconstruire a la main une
    sequence qui existe deja, testee.

    `domaine` filtre sur le titre : aide("recette") rend la grammaire seule,
    aide("cotes") les verbes de cotation.
    """
    import inspect
    res = {}
    veut_recettes = not domaine or domaine.lower() in "recettes"

    if veut_recettes:
        res["demarrage"] = [
            "1. recettes() — la sequence demandee est peut-etre deja ecrite.",
            "2. recettes(nom) — sa fiche : parametres exiges et etapes.",
            "3. recette(nom, **params) — la jouer ; le compte rendu donne "
            "chaque etape, sa duree et son resultat.",
            "4. Les verbes ci-dessous ne servent que pour ce qu'aucune "
            "recette ne couvre — ou pour composer une nouvelle recette, "
            "qu'on fige ensuite par enregistrer_recette().",
            "5. suite(etapes) joue une liste d'appels en un seul echange : "
            "toujours preferable a autant d'allers-retours que d'appels.",
        ]
        try:
            res["recettes"] = recettes()
        except Exception as err:
            res["recettes"] = {"erreur": "%s: %s" % (type(err).__name__, err)}
        res["grammaire"] = GRAMMAIRE_RECETTE
        if domaine and domaine.lower() in "recettes":
            res["Recettes"] = [
                {"appel": n + str(inspect.signature(globals()[n])),
                 "resume": (inspect.getdoc(globals()[n]) or "").split("\n")[0]}
                for n in DOMAINES["Recettes"] if globals().get(n)]
            return res
    for titre, noms in DOMAINES.items():
        if domaine and domaine.lower() not in titre.lower():
            continue
        res[titre] = []
        for n in noms:
            f = globals().get(n)
            if f is None:
                continue
            try:
                sig = str(inspect.signature(f))
            except (TypeError, ValueError):
                sig = "(...)"
            res[titre].append({"appel": n + sig,
                               "resume": (inspect.getdoc(f) or "").split("\n")[0]})
    return res
