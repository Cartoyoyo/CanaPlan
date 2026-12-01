# tools/magic_branchements.py
"""Magic Box — branchements automatiques sur des tronçons choisis.

Trois modes, un branchement :
    parcelle : par parcelle riveraine (même non bâtie) ;
    bati     : par bâtiment riverain ;
    numero   : par adresse BAN riveraine.

Le calcul (`calculer`) ne touche à aucune couche : il rend des propositions
que l'interface affiche en aperçu. Seul `tracer` écrit, et il passe par
`DrawBranchementTool._finish`, comme le tracé à la main : tabouret, robinet
AEP, contrôle topologique et attributs restent ceux de l'outil.

Règles communes :
- le piquage est perpendiculaire à la conduite, au milieu du front de rue de
  la cible (parcelle, bâtiment) ou en face du numéro ;
- le branchement s'arrête sur la limite de parcelle côté rue, où se pose le
  tabouret ; en mode bâti sans parcelle, sur la façade ;
- les deux côtés de la rue sont raccordés, sauf choix d'un seul côté ;
- une cible déjà raccordée n'est pas touchée ;
- un piquage se tient à ECART_RESEAU d'un branchement d'un autre réseau
  (AEP / EU / EP) qui dessert la même façade : sur des conduites parallèles,
  les deux branchements seraient sinon confondus ;
- EU et EP partagent la tranchée : le branchement de l'un vise celui de
  l'autre pour la même cible et se pose à côté, l'AEP restant en dehors.

Les géométries et index viennent de `api`, qui porte la même logique pour
`creer_branchements` (tout le réseau, pilotage par script).
"""

from qgis.core import QgsFeatureRequest, QgsGeometry, QgsPointXY, QgsProject

from . import api
from . import territoire as terr

MODES = ('parcelle', 'bati', 'numero')
COTES = ('deux', 'gauche', 'droite')

COUCHE_BAN = "BAN Adresses"

FRONT_MIN = 1.0          # m : en deçà, la cible est après le bout du tronçon
ECART_MIN = 1.0          # m entre deux piquages
ECART_RESEAU = 1.0       # m d'un branchement d'un autre réseau, même façade
GARDE_REGARD = 0.5       # m : pas de piquage sur une chambre
SURFACE_MIN = 20.0       # m² : bandes et délaissés ne sont pas raccordés
TOL_FRONT = 3.0          # m : sommets de parcelle retenus comme front de rue
PORTEE_ADRESSE = 40.0    # m au-delà de distance_max pour chercher les numéros
TOL_DEJA = 5.0           # m le long de l'axe : numéro déjà raccordé
TOL_ADRESSE = 5.0        # m : point BAN « entrée » posé devant sa parcelle
LONGUEUR_MIN = 0.10      # m : en deçà, branchement dégénéré (conduite contre la limite)
PORTEE_FOND = 50.0       # m : aucun objet de fond aussi près = couche chargée ailleurs


# ── Accès aux couches ───────────────────────────────────────────────────────

def _couche(nom):
    if not nom:
        return None
    for c in QgsProject.instance().mapLayers().values():
        if c.name() == nom and hasattr(c, "getFeatures"):
            return c
    return None


def _couches_requises(mode):
    """Couches de fond dont le mode a besoin (None : sans équivalent dans le
    territoire, comme les parcelles à l'international)."""
    return {
        'parcelle': [terr.couche_parcelles()],
        'bati': [terr.couche_bati()],
        'numero': [terr.couche_parcelles(), COUCHE_BAN],
    }[mode]


def couches_manquantes(mode):
    """Noms des couches de fond nécessaires au mode et absentes du projet."""
    return [n or "PCI - Parcelles" for n in _couches_requises(mode)
            if not n or _couche(n) is None]


# Où recharger chaque couche de fond : (section du menu Fond de plan, action,
# clé de api.fonds). Les entrées du menu rechargent la couche sur l'emprise
# affichée ; « Fond de projet » saute une couche qui existe déjà.
ENTREES_FOND = {
    terr.COUCHE_PARCELLES[terr.FRANCE]: ('grp_fond_france', 'pci_parcelles',
                                         'pci_parcelles'),
    terr.COUCHE_BATI[terr.FRANCE]: ('grp_fond_france', 'pci_bati', 'pci_bati'),
    terr.COUCHE_BATI[terr.INTERNATIONAL]: ('grp_fond_international',
                                           'monde_bati_osm', 'pci_bati'),
    COUCHE_BAN: ('grp_fond_france', 'ban_vecteur', 'ban'),
}


def couches_hors_zone(mode, conduites, conduite_fids, distance_max=10.0):
    """Couches de fond du mode qui ne couvrent pas tous les tronçons choisis.

    Le fond se télécharge sur l'emprise de la carte. Chargé sur un secteur
    puis le chantier dessiné ailleurs (Vichy, puis Saint-Yorre), la couche
    existe mais n'a rien autour des tronçons : la Magic Box ne trouvait
    aucune cible et disait seulement « Aucun branchement à proposer ».

    Un tronçon est hors de la couche quand aucun de ses objets n'est à moins
    de PORTEE_FOND (ou de la portée de recherche des adresses, si elle est
    plus grande) **et** que son centre tombe hors de l'emprise de la couche.
    La seconde condition garde la campagne : un tronçon sans bâtiment à
    50 m, au milieu d'une couche chargée sur la zone, n'est pas signalé.

    Rend [{"couche", "troncons" (hors couche), "total", "portee"}], vide si
    tout est couvert. Une couche dans un autre système que les conduites
    n'est pas jugée : `calculer` ne saurait pas la lire non plus.
    """
    geoms = [f.geometry() for f in conduites.getFeatures(
        QgsFeatureRequest().setFilterFids(list(conduite_fids)))
        if not f.geometry().isEmpty()]
    if not geoms:
        return []
    portee = max(PORTEE_FOND, distance_max + PORTEE_ADRESSE)
    sortie = []
    for nom in _couches_requises(mode):
        couche = _couche(nom)
        if couche is None or couche.crs() != conduites.crs():
            continue
        emprise = couche.extent()
        hors = 0
        for g in geoms:
            if emprise.contains(g.centroid().asPoint()):
                continue
            zone = g.boundingBox()
            zone.grow(portee)
            proche = any(
                f.geometry().distance(g) <= portee
                for f in couche.getFeatures(
                    QgsFeatureRequest(zone).setNoAttributes()))
            if not proche:
                hors += 1
        if hors:
            sortie.append({"couche": nom, "troncons": hors,
                           "total": len(geoms), "portee": portee})
    return sortie


def texte_hors_zone(h):
    """Avertissement en français pour l'API (la fenêtre passe par i18n)."""
    cle = ENTREES_FOND.get(h["couche"], (None, None, None))[2]
    recharger = ("la retirer du projet, la recharger par fonds('%s') suivi "
                 "de attendre_fonds()" % cle if cle else "la recharger")
    return ("« %s » ne couvre pas %d tronçon(s) sur %d : aucun objet à moins "
            "de %.0f m, la couche a été chargée sur une autre zone. Cadrer la "
            "carte sur ces tronçons, %s, et relancer."
            % (h["couche"], h["troncons"], h["total"], h["portee"], recharger))


# ── Géométrie ───────────────────────────────────────────────────────────────

def _normale(axe, s):
    """Normale gauche unitaire de l'axe en s (sens de numérisation)."""
    tx, ty = api._tangente(axe, s)
    return -ty, tx


def _cote(axe, s, pa, cible_pt):
    """'gauche' ou 'droite' du point cible, dans le sens de l'axe."""
    nx, ny = _normale(axe, s)
    return 'gauche' if ((cible_pt.x() - pa.x()) * nx
                        + (cible_pt.y() - pa.y()) * ny) >= 0 else 'droite'


def _premier_croisement(pa, axe, s, vers_pt, surface, portee):
    """Premier point de la limite de `surface` sur le rayon perpendiculaire à
    l'axe issu de pa, tourné du côté de `vers_pt`."""
    nx, ny = _normale(axe, s)
    if (vers_pt.x() - pa.x()) * nx + (vers_pt.y() - pa.y()) * ny < 0:
        nx, ny = -nx, -ny
    rayon = QgsGeometry.fromPolylineXY(
        [pa, QgsPointXY(pa.x() + nx * portee, pa.y() + ny * portee)])
    bord = QgsGeometry(surface.constGet().boundary())
    touche = rayon.intersection(bord)
    if touche.isEmpty():
        return None
    pts = [QgsPointXY(v) for v in touche.vertices()]
    return min(pts, key=pa.distance) if pts else None


def _axe_proche(axes, geom):
    return min(range(len(axes)), key=lambda k: axes[k].distance(geom))


def _front(axe, geom, tol=None):
    """(s_min, s_max) : projection sur l'axe des sommets de `geom` qui font
    face à la rue (à moins de tol de la distance minimale), tous si tol=None."""
    d0 = axe.distance(geom)
    bornes = []
    for v in geom.vertices():
        p = QgsGeometry.fromPointXY(QgsPointXY(v))
        if tol is None or axe.distance(p) <= d0 + tol:
            bornes.append(axe.lineLocatePoint(p))
    if not bornes:
        return None
    return min(bornes), max(bornes)


def _parcelle_de(parcelles, geom_pt):
    """(fid, géométrie) de la parcelle qui contient le point, sinon (None, None)."""
    if parcelles is None:
        return None, None
    index, geoms = parcelles
    for pid in index.intersects(geom_pt.boundingBox().buffered(0.5)):
        if geoms[pid].contains(geom_pt):
            return pid, geoms[pid]
    return None, None


# ── Branchements existants ──────────────────────────────────────────────────

def _existants(couche_branchement):
    """Départs (piquages) et arrivées (tabourets) des branchements en place."""
    departs, arrivees = [], []
    for f in couche_branchement.getFeatures():
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        ligne = g.asPolyline() if not g.isMultipart() else \
            [p for part in g.asMultiPolyline() for p in part]
        if len(ligne) < 2:
            continue
        departs.append(QgsPointXY(ligne[0]))
        arrivees.append(QgsPointXY(ligne[-1]))
    return departs, arrivees


def _arrivees_autres_reseaux(couche_branchement):
    """Arrivées (côté parcelle) des branchements des AUTRES réseaux du projet
    — couches « branchement_* » autres que celle du réseau en cours."""
    pts = []
    for c in QgsProject.instance().mapLayers().values():
        if (c is couche_branchement or not hasattr(c, "getFeatures")
                or not c.name().lower().startswith("branchement_")):
            continue
        pts.extend(_existants(c)[1])
    return pts


# ── Espacement des piquages ─────────────────────────────────────────────────

def _espacer(cibles, axes, couche_regard, departs_existants,
             autres_reseaux=(), portee=None):
    """Comme api._espacer_piquages, en évitant aussi les piquages existants
    et les branchements des autres réseaux (`autres_reseaux` : leurs
    arrivées, projetées sur l'axe quand elles sont à moins de `portee`)."""
    # (abscisse interdite, garde, décalage possible des deux côtés)
    interdits = {i: [] for i in range(len(axes))}
    for f in couche_regard.getFeatures():
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        i = _axe_proche(axes, g)
        if axes[i].distance(g) <= GARDE_REGARD:
            interdits[i].append((axes[i].lineLocatePoint(g), GARDE_REGARD, False))
    for p in departs_existants:
        g = QgsGeometry.fromPointXY(p)
        i = _axe_proche(axes, g)
        if axes[i].distance(g) <= 0.5:
            interdits[i].append((axes[i].lineLocatePoint(g), ECART_MIN, False))
    for p in autres_reseaux:
        g = QgsGeometry.fromPointXY(p)
        i = _axe_proche(axes, g)
        if portee is None or axes[i].distance(g) <= portee:
            interdits[i].append((axes[i].lineLocatePoint(g), ECART_RESEAU, True))
    for i in interdits:
        interdits[i].sort()

    cibles.sort(key=lambda c: (c["axe"], c["s"]))
    precedent = {}
    for c in cibles:
        i, vise = c["axe"], c["s"]
        plancher = precedent[i] + ECART_MIN if i in precedent else 0.0
        c["s"] = _place_libre(vise, plancher, c.get("front"), interdits[i],
                              axes[i].length(), c.get("reserver", False))
        precedent[i] = c["s"]


def _place_libre(vise, plancher, front, interdits, longueur, reserver=False):
    """Abscisse de piquage la plus proche de `vise` qui respecte TOUS les
    écarts à la fois — une passe unique pouvait, en évitant un branchement,
    retomber sur son voisin (EP calé à côté de l'EU, sur l'AEP).

    Candidates : la visée et chaque bord de zone interdite. Retenue : la plus
    proche de la visée parmi celles qui sont libres, au-delà du plancher
    (ordre des piquages) et, si possible, dans la façade de la cible. Sans
    place libre, repli sur l'ancienne règle : juste en aval.

    `reserver` : garder libre, à ECART_RESEAU d'un côté, la place du
    branchement partenaire de la même tranchée (EP pour l'EU, EU pour l'EP)
    qui n'est pas encore tracé — sinon l'EU se glisse entre deux AEP voisins
    et l'EP ne peut plus le rejoindre. Abandonné s'il n'y a pas la place.
    """
    def libre(s):
        return (s >= plancher - 1e-9
                and all(abs(s - sr) >= garde - 1e-9
                        for sr, garde, _ in interdits))

    def place_partenaire(s):
        return any(0.0 <= t <= longueur and libre(t)
                   and (front is None or front[0] <= t <= front[1])
                   for t in (s - ECART_RESEAU, s + ECART_RESEAU))

    bords = {max(vise, plancher)}
    for sr, garde, deux_cotes in interdits:
        bords.add(sr + garde)
        if deux_cotes:
            bords.add(sr - garde)
    cands = set(bords)
    if reserver:
        cands |= {b + d for b in bords for d in (ECART_RESEAU, -ECART_RESEAU)}
    cands = [s for s in cands if 0.0 <= s <= longueur and libre(s)]
    if front is not None:
        cands = ([s for s in cands if front[0] <= s <= front[1]]
                 or cands)
    if reserver:
        cands = [s for s in cands if place_partenaire(s)] or cands
    if cands:
        return min(cands, key=lambda s: (abs(s - vise), s))
    s = max(vise, plancher)
    for sr, garde, _ in interdits:
        if abs(s - sr) < garde:
            s = sr + garde
    return min(max(s, 0.0), longueur)


# ── Même tranchée EU / EP ───────────────────────────────────────────────────

# Réseaux posés dans la même tranchée : le branchement de l'un se cale à côté
# de celui de l'autre (ECART_RESEAU), plutôt qu'au milieu de la façade où
# l'AEP pouvait se glisser entre les deux.
PARTENAIRES = {'EU': 'EP', 'EP': 'EU'}


def _reseau_de(couche_branchement):
    nom = couche_branchement.name()
    return nom.rsplit('_', 1)[-1].upper() if '_' in nom else ''


def _aligner_tranchee(cibles, axes, couche_branchement, distance_max):
    """Vise, pour chaque cible, l'abscisse du branchement du réseau partenaire
    (EU pour l'EP, EP pour l'EU) qui dessert déjà la même cible. Une cible
    sans partenaire tracé garde sa visée et réserve la place du partenaire
    (`c["reserver"]`, voir _place_libre)."""
    partenaire = PARTENAIRES.get(_reseau_de(couche_branchement))
    if not partenaire:
        return 0
    couche = _couche("branchement_" + partenaire)
    arrivees = ([QgsGeometry.fromPointXY(p) for p in _existants(couche)[1]]
                if couche is not None else [])
    n = 0
    for c in cibles:
        c["reserver"] = True
        axe = axes[c["axe"]]
        if c.get("limite") is not None:
            zone = c["limite"].buffer(0.5, 4)
            siens = [g for g in arrivees if zone.contains(g)]
        else:
            siens = [g for g in arrivees
                     if g.distance(c["geom"]) <= distance_max]
        abscisses = [axe.lineLocatePoint(g) for g in siens
                     if axe.distance(g) <= distance_max + 2.0]
        front = c.get("front")
        if front is not None:
            abscisses = [s for s in abscisses
                         if front[0] - ECART_RESEAU <= s <= front[1] + ECART_RESEAU]
        if abscisses:
            c["s"] = min(abscisses, key=lambda s: abs(s - c["s"]))
            c["reserver"] = False
            n += 1
    return n


# ── Collecte des cibles par mode ────────────────────────────────────────────

def _cibles_parcelles(axes, union, parcelles_couche, distance_max,
                      arrivees, ecartes):
    cibles = []
    zone = union.buffer(distance_max, 8).boundingBox()
    for f in parcelles_couche.getFeatures(QgsFeatureRequest(zone)):
        g = f.geometry()
        if g is None or g.isEmpty():
            continue
        nom = _libelle_parcelle(f)
        if g.distance(union) > distance_max:
            continue
        if g.area() < SURFACE_MIN:
            ecartes.append({"cible": nom, "cause": "parcelle trop petite"})
            continue
        if g.intersects(union):
            ecartes.append({"cible": nom,
                            "cause": "la conduite traverse la parcelle"})
            continue
        zone_deja = g.buffer(0.5, 4)
        if any(zone_deja.contains(QgsGeometry.fromPointXY(p)) for p in arrivees):
            ecartes.append({"cible": nom, "cause": "déjà raccordée"})
            continue
        i = _axe_proche(axes, g)
        front = _front(axes[i], g, TOL_FRONT)
        if front is None or front[1] - front[0] < FRONT_MIN:
            ecartes.append({"cible": nom, "cause": "sans front sur le tronçon"})
            continue
        cibles.append({"cible": nom, "geom": QgsGeometry(g), "axe": i,
                       "s": 0.5 * (front[0] + front[1]), "front": front,
                       "vers": g.pointOnSurface().asPoint(),
                       "limite": QgsGeometry(g)})
    return cibles


def _cibles_bati(axes, union, bati_couche, parcelles, distance_max,
                 arrivees, ecartes):
    cibles = []
    zone = union.buffer(distance_max, 8).boundingBox()
    for f in bati_couche.getFeatures(QgsFeatureRequest(zone)):
        g = f.geometry()
        if g is None or g.isEmpty() or g.distance(union) > distance_max:
            continue
        nom = "bâtiment %s" % f.id()
        if api._vrai(f, "construction_legere"):
            ecartes.append({"cible": nom, "cause": "construction légère"})
            continue
        i = _axe_proche(axes, g)
        front = _front(axes[i], g)
        if front is None or front[1] - front[0] < FRONT_MIN:
            ecartes.append({"cible": nom, "cause": "sans front sur le tronçon"})
            continue
        _pid, parcelle = _parcelle_de(parcelles, g.centroid())
        if _deja_en_face(axes[i], front, parcelle, g, distance_max, arrivees):
            ecartes.append({"cible": nom, "cause": "déjà raccordé"})
            continue
        cibles.append({"cible": nom, "geom": QgsGeometry(g), "axe": i,
                       "s": 0.5 * (front[0] + front[1]), "front": front,
                       "vers": g.centroid().asPoint(),
                       "limite": parcelle, "bati": QgsGeometry(g)})
    return cibles


def _deja_en_face(axe, front, parcelle, bati, distance_max, arrivees):
    """Un tabouret existant dans la parcelle (ou près du bâtiment), en face
    du front du bâtiment."""
    for p in arrivees:
        gp = QgsGeometry.fromPointXY(p)
        if parcelle is not None:
            if not parcelle.buffer(0.5, 4).contains(gp):
                continue
        elif gp.distance(bati) > distance_max:
            continue
        s = axe.lineLocatePoint(gp)
        if front[0] - 1.0 <= s <= front[1] + 1.0:
            return True
    return False


def _parcelle_adresse(f, parcelles, par_idu):
    """Parcelle d'une adresse BAN.

    Les points BAN sont souvent des « entrées », posés un à quelques mètres
    devant la limite, côté trottoir : ils ne tombent alors dans aucune
    parcelle. Ordre de recherche : le champ BAN `cad_parcelles` (identifiants
    cadastraux), la parcelle qui contient le point, la plus proche à moins de
    TOL_ADRESSE.
    """
    g = f.geometry()
    if "cad_parcelles" in f.fields().names() and not api._vide(f["cad_parcelles"]):
        for idu in str(f["cad_parcelles"]).replace(",", "|").split("|"):
            if idu.strip() in par_idu:
                return par_idu[idu.strip()]
    _pid, parcelle = _parcelle_de(parcelles, g)
    if parcelle is not None or parcelles is None:
        return parcelle
    index, geoms = parcelles
    proches = [geoms[pid] for pid in index.intersects(
        g.boundingBox().buffered(TOL_ADRESSE))
        if geoms[pid].distance(g) <= TOL_ADRESSE]
    return min(proches, key=lambda x: x.distance(g)) if proches else None


def _cibles_numeros(axes, union, ban_couche, parcelles, parcelles_couche,
                    distance_max, arrivees, ecartes):
    cibles = []
    par_idu = {}
    if parcelles_couche is not None and "idu" in parcelles_couche.fields().names():
        par_idu = {str(f["idu"]): QgsGeometry(f.geometry())
                   for f in parcelles_couche.getFeatures()
                   if not api._vide(f["idu"])}
    portee = distance_max + PORTEE_ADRESSE
    zone = union.buffer(portee, 8).boundingBox()
    for f in ban_couche.getFeatures(QgsFeatureRequest(zone)):
        g = f.geometry()
        if g is None or g.isEmpty() or g.distance(union) > portee:
            continue
        nom = _libelle_adresse(f)
        parcelle = _parcelle_adresse(f, parcelles, par_idu)
        if parcelle is None:
            ecartes.append({"cible": nom, "cause": "aucune parcelle sous le numéro"})
            continue
        if parcelle.distance(union) > distance_max:
            continue    # parcelle en second rang : pas riveraine
        if parcelle.intersects(union):
            ecartes.append({"cible": nom,
                            "cause": "la conduite traverse la parcelle"})
            continue
        i = _axe_proche(axes, g)
        axe = axes[i]
        s = axe.lineLocatePoint(g)
        if s <= 0.01 or s >= axe.length() - 0.01:
            ecartes.append({"cible": nom, "cause": "hors du tronçon"})
            continue
        zone_deja = parcelle.buffer(0.5, 4)
        if any(zone_deja.contains(QgsGeometry.fromPointXY(p))
               and abs(axe.lineLocatePoint(QgsGeometry.fromPointXY(p)) - s) <= TOL_DEJA
               for p in arrivees):
            ecartes.append({"cible": nom, "cause": "déjà raccordé"})
            continue
        cibles.append({"cible": nom, "geom": QgsGeometry(g), "axe": i, "s": s,
                       "vers": g.asPoint(), "limite": parcelle})
    return cibles


def _libelle_parcelle(f):
    noms = f.fields().names()
    if "section" in noms and "numero" in noms and not api._vide(f["numero"]):
        return "parcelle %s %s" % (f["section"], f["numero"])
    for champ in ("idu", "id"):
        if champ in noms and not api._vide(f[champ]):
            return "parcelle %s" % f[champ]
    return "parcelle %s" % f.id()


def _libelle_adresse(f):
    noms = f.fields().names()
    num = f["numero"] if "numero" in noms and not api._vide(f["numero"]) else "?"
    rep = f["rep"] if "rep" in noms and not api._vide(f["rep"]) else ""
    voie = ""
    for champ in ("nom_voie", "nom_afnor", "voie"):
        if champ in noms and not api._vide(f[champ]):
            voie = " " + str(f[champ])
            break
    return "n° %s%s%s" % (num, rep, voie)


# ── Calcul ──────────────────────────────────────────────────────────────────

def calculer(couches, conduite_fids, mode, distance_max=10.0, cote='deux'):
    """Propositions de branchements pour les conduites choisies.

    couches : jeu de couches du réseau (plugin._get_couches).
    Rend {"propositions": [{cible, pa, pb, sur_parcelle}], "ecartes": [...]}.
    """
    if mode not in MODES:
        raise ValueError(mode)
    conduites = couches["conduite"]
    geoms = [f.geometry() for f in conduites.getFeatures(
        QgsFeatureRequest().setFilterFids(list(conduite_fids)))
        if not f.geometry().isEmpty()]
    if not geoms:
        return {"propositions": [], "ecartes": []}
    union = QgsGeometry.unaryUnion(geoms)
    axes = api._axes_continus(union)

    departs, arrivees = _existants(couches["branchement"])
    parcelles_couche = _couche(terr.couche_parcelles())
    parcelles = api._index_parcelles(terr.couche_parcelles())
    ecartes = []

    if mode == 'parcelle':
        cibles = _cibles_parcelles(axes, union, parcelles_couche, distance_max,
                                   arrivees, ecartes)
    elif mode == 'bati':
        cibles = _cibles_bati(axes, union, _couche(terr.couche_bati()),
                              parcelles, distance_max, arrivees, ecartes)
    else:
        cibles = _cibles_numeros(axes, union, _couche(COUCHE_BAN), parcelles,
                                 parcelles_couche, distance_max, arrivees,
                                 ecartes)

    # Côté de la rue, lu au milieu du front avant l'espacement.
    if cote != 'deux':
        gardees = []
        for c in cibles:
            axe = axes[c["axe"]]
            pa = QgsPointXY(axe.interpolate(c["s"]).asPoint())
            if _cote(axe, c["s"], pa, c["vers"]) == cote:
                gardees.append(c)
        cibles = gardees

    _aligner_tranchee(cibles, axes, couches["branchement"], distance_max)
    _espacer(cibles, axes, couches["regard"], departs,
             _arrivees_autres_reseaux(couches["branchement"]),
             portee=distance_max + 2.0)

    propositions = []
    for c in cibles:
        axe = axes[c["axe"]]
        pa = QgsPointXY(axe.interpolate(c["s"]).asPoint())
        if mode == 'bati':
            pb, sur_parcelle = api._arrivee_branchement(
                pa, axe, c["s"], c["bati"], parcelles, distance_max)
        else:
            if c["limite"].contains(QgsGeometry.fromPointXY(pa)):
                pb = None
            else:
                pb = _premier_croisement(pa, axe, c["s"], c["vers"],
                                         c["limite"], distance_max + 1.0)
            sur_parcelle = True
        if pb is None or pa.distance(pb) > distance_max:
            ecartes.append({"cible": c["cible"],
                            "cause": "aucune limite à moins de %.1f m"
                                     % distance_max})
            continue
        if pa.distance(pb) < LONGUEUR_MIN:
            ecartes.append({"cible": c["cible"],
                            "cause": "branchement de %.2f m, sous le minimum "
                                     "de %.2f m : conduite contre la limite"
                                     % (pa.distance(pb), LONGUEUR_MIN)})
            continue
        propositions.append({"cible": c["cible"], "pa": pa, "pb": pb,
                             "sur_parcelle": sur_parcelle})
    return {"propositions": propositions, "ecartes": ecartes}


# ── Tracé ───────────────────────────────────────────────────────────────────

def tracer(canvas, reseau, couches, propositions, diametre=None, materiau=None):
    """Écrit les branchements proposés. Rend {"faits", "echecs", "messages"}."""
    from .draw_branchement_tool import DrawBranchementTool

    edition = [couches["tabouret"], couches["branchement"]]
    if reseau == 'AEP':
        edition.append(couches["regard"])   # robinet de branchement

    faits, echecs = 0, []
    with api._defauts_temporaires("branchement_%s" % reseau.lower(),
                                  diametre=diametre, materiau=materiau), \
            api.sans_fenetre() as sf, api._edition_groupee(*edition) as ed:
        for p in propositions:
            outil = DrawBranchementTool(canvas, reseau, couches,
                                        tol_m=api.TOL_SNAP_M,
                                        differer_ecriture=True)
            res = outil._snap_to_conduite(p["pa"])
            if not res:
                echecs.append({"cible": p["cible"], "cause": "piquage impossible"})
                continue
            outil.snapped_points = [res[0], p["pb"]]
            outil.points = [p["pa"], p["pb"]]
            outil.id_conduite, outil.pk_debut = res[1], res[2]
            avant = couches["branchement"].featureCount()
            outil._finish()
            if couches["branchement"].featureCount() > avant:
                faits += 1
            else:
                echecs.append({"cible": p["cible"], "cause": "refus topologique"})
    for err in ed.erreurs:
        echecs.append({"cible": None, "cause": "enregistrement refusé : %s" % err})
    return {"faits": faits, "echecs": echecs, "messages": sf.messages}


def defauts_branchement(reseau):
    """(diamètre, matériau) par défaut des branchements du réseau."""
    cle = "branchement_%s" % reseau.lower()
    try:
        d = api.config()["defauts"].get(cle, {})
    except Exception:
        d = {}
    if not d:
        from ..gui.quick_config_widgets import INITIAL_DEFAULTS
        diam, mat = INITIAL_DEFAULTS.get(cle, (160, "PVC"))
        return diam, mat
    return d.get("diametre"), d.get("materiau")
