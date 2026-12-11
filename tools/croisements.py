# -*- coding: utf-8 -*-
"""Points de croisement entre réseaux et distance verticale libre.

Deux canalisations de réseaux différents (EU, EP, AEP) qui se croisent en plan
doivent aussi se croiser en hauteur avec une marge : on repère ici chaque
intersection 2D, on y interpole le fil d'eau des deux lignes et on en déduit
la distance libre entre la génératrice inférieure de la conduite du dessus et
la génératrice supérieure de la conduite du dessous.

    dz = (FE_haut - e) - (FE_bas + DN_bas / 1000 + e)       (e = paroi)

Convention de cotes (celle du reste du plugin) : le fil d'eau `fe_radier` est
la génératrice INFÉRIEURE INTÉRIEURE ; en AEP il se déduit de la couverture
(reseaux.fe_depuis_couverture). Le code ne connaît AUCUNE épaisseur de paroi
(le DN est le diamètre nominal) : `epaisseur_paroi` vaut 0 par défaut, donc la
génératrice supérieure est FE + DN/1000. Une paroi réelle de 10 à 20 mm
diminuerait dz d'autant (deux parois) : à saisir si l'on veut être sûr.

Le module est pur : il prend des couches, rend une liste de dicts.
"""
from qgis.PyQt import sip
from qgis.core import (
    Qgis, QgsCoordinateTransform, QgsFeature, QgsGeometry, QgsPointXY,
    QgsProject, QgsSpatialIndex,
)

from .graph_utils import _to_float

# Distance verticale libre minimale entre deux réseaux. 0,20 m est une valeur
# courante en pratique, PAS une valeur réglementaire du code : à confirmer par
# l'auteur selon le règlement de service ou le cahier des charges du chantier.
SEUIL_DEFAUT = 0.20

# Tolérance de rattachement d'une extrémité de ligne à son regard (m), la même
# que calc_pentes / calc_cubature.
TOL_SNAP = 0.05

STATUTS = ('conflit', 'insuffisant', 'ok', 'inconnue')

# Ordre de présentation des réseaux quand aucune cote ne départage le haut du bas.
_RANG = {'EU': 0, 'EP': 1, 'AEP': 2}

# Préfixe des groupes créés par l'import DT-DICT (star_dt_import).
_GROUPE_DT = "Star-DT"


# ───────────────────────────────────────────────────────────── lecture des couches

def _valeur(feat, champ):
    """Valeur numérique d'un champ, None si le champ manque ou est vide."""
    if feat.fields().indexOf(champ) < 0:
        return None
    return _to_float(feat[champ])


def _texte(feat, champ):
    if feat.fields().indexOf(champ) < 0:
        return ''
    v = feat[champ]
    if v is None or str(v) in ('NULL', ''):
        return ''
    return str(v)


def _vivante(couche):
    return couche is not None and not sip.isdeleted(couche)


def _points_ligne(geom):
    """Sommets d'une ligne simple ; première partie d'une multiligne."""
    if geom.isMultipart():
        parties = geom.asMultiPolyline()
        return list(parties[0]) if parties else []
    return list(geom.asPolyline())


def _grille_cotes(couche, champ):
    """PointGrid {point -> cote} d'une couche de points (None si absente)."""
    from .spatial_utils import PointGrid
    items = []
    if _vivante(couche):
        for f in couche.getFeatures():
            g = f.geometry()
            if g.isEmpty():
                continue
            items.append((QgsPointXY(g.asPoint()), _valeur(f, champ)))
    return PointGrid(items)


def _enregistrements_reseau(reseau, couches, tol):
    """Une entrée par conduite / branchement : géométrie, DN, cotes d'extrémité."""
    enr = []
    cl, bl = couches.get('conduite'), couches.get('branchement')
    grille_r = _grille_cotes(couches.get('regard'), 'fe_radier')
    grille_t = _grille_cotes(couches.get('tabouret'), 'fe_entree')
    par_conduite = {}

    def _cote_ext(pt, grille):
        return grille.nearest(pt, tol)

    if _vivante(cl):
        for f in cl.getFeatures():
            g = f.geometry()
            pts = _points_ligne(g) if not g.isEmpty() else []
            if len(pts) < 2:
                continue
            e = {'reseau': reseau, 'role': 'conduite', 'fid': f.id(),
                 'nom': _texte(f, 'nom'), 'dn': _valeur(f, 'diametre'),
                 'geom': g, 'longueur': g.length(),
                 'fe0': _cote_ext(QgsPointXY(pts[0]), grille_r),
                 'fe1': _cote_ext(QgsPointXY(pts[-1]), grille_r),
                 'parent': None, 'tiers': False}
            enr.append(e)
            par_conduite[f.id()] = e

    if _vivante(bl):
        for f in bl.getFeatures():
            g = f.geometry()
            pts = _points_ligne(g) if not g.isEmpty() else []
            if len(pts) < 2:
                continue
            fin = QgsPointXY(pts[-1])
            # Arrivée : fil d'eau d'entrée du tabouret, sinon celui d'un regard
            # (même repli que calc_pentes.recalc_pentes).
            fe1 = _cote_ext(fin, grille_t)
            if fe1 is None:
                fe1 = _cote_ext(fin, grille_r)
            fe0 = _valeur(f, 'cote_piquage')
            try:
                parent = int(f['id_conduite'])
            except (KeyError, TypeError, ValueError):
                parent = None
            e = {'reseau': reseau, 'role': 'branchement', 'fid': f.id(),
                 'nom': _texte(f, 'nom'), 'dn': _valeur(f, 'diametre'),
                 'geom': g, 'longueur': g.length(), 'fe0': fe0, 'fe1': fe1,
                 'parent': parent, 'tiers': False,
                 'depart': QgsPointXY(pts[0])}
            enr.append(e)

    # cote_piquage absente : on la lit sur la conduite mère, à l'endroit du
    # départ du branchement, plutôt que de déclarer le croisement sans cote.
    for e in enr:
        if e['role'] == 'branchement' and e['fe0'] is None:
            mere = par_conduite.get(e['parent'])
            if mere is not None:
                e['fe0'] = _fe_en(mere, e['depart'])
    return enr


def _enregistrements_tiers(tiers, crs_ref):
    """Lignes de réseaux tiers (DT-DICT) : géométrie seule, jamais de cote."""
    enr = []
    for nom, couche in tiers or ():
        if not _vivante(couche) or couche.geometryType() != Qgis.GeometryType.Line:
            continue
        tr = None
        if crs_ref is not None and couche.crs() != crs_ref:
            tr = QgsCoordinateTransform(couche.crs(), crs_ref, QgsProject.instance())
        for f in couche.getFeatures():
            g = QgsGeometry(f.geometry())
            if g.isEmpty():
                continue
            if tr is not None:
                g.transform(tr)
            enr.append({'reseau': 'DT', 'role': 'tiers', 'fid': f.id(),
                        'nom': nom, 'dn': None, 'geom': g,
                        'longueur': g.length(), 'fe0': None, 'fe1': None,
                        'parent': None, 'tiers': True})
    return enr


def _fe_en(enr, pt):
    """Fil d'eau de la ligne au point `pt` : interpolation linéaire entre ses
    cotes d'extrémité selon l'abscisse curviligne. None si une cote manque."""
    if enr['fe0'] is None or enr['fe1'] is None or not enr['longueur']:
        return None
    s = enr['geom'].lineLocatePoint(QgsGeometry.fromPointXY(QgsPointXY(pt)))
    t = min(max(s / enr['longueur'], 0.0), 1.0)
    return enr['fe0'] + (enr['fe1'] - enr['fe0']) * t


# ───────────────────────────────────────────────────────────── intersections

def _points_de(geom):
    """Points d'une intersection. Un recouvrement linéaire (lignes confondues)
    n'est pas un croisement : il est ignoré."""
    if geom is None or geom.isEmpty():
        return []
    t = geom.type()
    if t == Qgis.GeometryType.Point:
        return [QgsPointXY(p) for p in
                (geom.asMultiPoint() if geom.isMultipart() else [geom.asPoint()])]
    if t == Qgis.GeometryType.Line:
        return []
    pts = []
    # Collection hétérogène (points + recouvrement) : on ne garde que les points.
    for partie in geom.asGeometryCollection():
        pts.extend(_points_de(partie))
    return pts


def _aux_extremite(enr, pt, tol):
    """Vrai si `pt` est une extrémité de la ligne (raccordement, pas croisement)."""
    pts = _points_ligne(enr['geom'])
    return (QgsPointXY(pts[0]).distance(pt) <= tol
            or QgsPointXY(pts[-1]).distance(pt) <= tol)


def _paire_a_tester(a, b, meme_reseau):
    if a['tiers'] and b['tiers']:
        return False
    if a['reseau'] != b['reseau']:
        return True
    # Même réseau : seulement conduite × branchement, hors branchement de
    # cette conduite (il y est raccordé, il ne la croise pas).
    if not meme_reseau or a['role'] == b['role'] or a['tiers']:
        return False
    cond, br = (a, b) if a['role'] == 'conduite' else (b, a)
    return br['parent'] != cond['fid']


def _cote_ouvrage(enr, pt, paroi):
    fe = _fe_en(enr, pt)
    dn = enr['dn'] if enr['dn'] and enr['dn'] > 0 else None
    return {
        'reseau': enr['reseau'], 'role': enr['role'], 'id': enr['fid'],
        'nom': enr['nom'], 'dn': dn, 'fe': None if fe is None else round(fe, 3),
        'gen_inf': None if fe is None else round(fe - paroi, 3),
        'gen_sup': None if (fe is None or dn is None)
        else round(fe + dn / 1000.0 + paroi, 3),
    }


def _statut(dz, seuil):
    if dz is None:
        return 'inconnue'
    if dz < 0:
        return 'conflit'
    return 'insuffisant' if dz < seuil else 'ok'


def _evaluer(a, b, pt, seuil, paroi):
    """Dict du croisement entre les lignes `a` et `b` au point `pt`."""
    ca, cb = _cote_ouvrage(a, pt, paroi), _cote_ouvrage(b, pt, paroi)
    dessus, raison = None, None
    if ca['fe'] is not None and cb['fe'] is not None:
        # Le plus haut est celui dont le fil d'eau est le plus haut.
        if cb['fe'] > ca['fe']:
            ca, cb = cb, ca
        dessus = 'a'
        if cb['gen_sup'] is None:
            raison = 'dn_manquant'
    else:
        if (_RANG.get(cb['reseau'], 9), cb['role']) < (_RANG.get(ca['reseau'], 9), ca['role']):
            ca, cb = cb, ca
        raison = 'tiers' if (a['tiers'] or b['tiers']) else 'cote_manquante'
    dz = None
    if dessus and raison is None:
        dz = round(ca['gen_inf'] - cb['gen_sup'], 3)
    ecart_fe = (round(ca['fe'] - cb['fe'], 3)
                if ca['fe'] is not None and cb['fe'] is not None else None)
    return {
        'x': round(pt.x(), 3), 'y': round(pt.y(), 3),
        'a': ca, 'b': cb, 'dessus': dessus,
        'dz': dz, 'ecart_fe': ecart_fe,
        'statut': _statut(dz, seuil), 'raison': raison, 'seuil': seuil,
    }


def calculer_croisements(jeux, seuil=SEUIL_DEFAUT, meme_reseau=False,
                         tiers=None, epaisseur_paroi=0.0, tol=TOL_SNAP):
    """Croisements 2D entre conduites et branchements de réseaux différents.

    jeux : [(réseau, couches)] ou {réseau: couches} ; `couches` est le dict
        {'conduite', 'branchement', 'regard', 'tabouret'} de main._get_couches.
        Un réseau absent (None) ou sans conduite est simplement ignoré.
    seuil : distance verticale libre minimale (m) ; en dessous : « insuffisant ».
    meme_reseau : compte aussi, dans un même réseau, la conduite et un
        branchement d'une autre branche (hors défaut : raccordements).
    tiers : [(nom, couche_lignes)] réseaux DT-DICT, croisés avec EU/EP/AEP
        mais toujours « inconnue » (aucune cote).
    epaisseur_paroi : m, ajoutée sous la génératrice du haut et sur celle du bas.

    Retour : liste de dicts triée par `dz` croissant (inconnus en fin), clés :
    x, y, a, b (ouvrages : reseau, role, id, nom, dn, fe, gen_inf, gen_sup),
    dessus ('a' si `a` est au-dessus, None si indéterminé), dz (m ou None),
    ecart_fe (écart des fils d'eau, utile même sans DN), statut
    ('conflit' | 'insuffisant' | 'ok' | 'inconnue'), raison, seuil.
    """
    if isinstance(jeux, dict):
        jeux = list(jeux.items())
    enr, crs_ref = [], None
    for reseau, couches in jeux:
        if not couches or not _vivante(couches.get('conduite')):
            continue
        if crs_ref is None:
            crs_ref = couches['conduite'].crs()
        enr.extend(_enregistrements_reseau(reseau, couches, tol))
    if crs_ref is None:
        crs_ref = QgsProject.instance().crs()
    enr.extend(_enregistrements_tiers(tiers, crs_ref))
    if len(enr) < 2:
        return []

    index = QgsSpatialIndex()
    for i, e in enumerate(enr):
        f = QgsFeature(i)
        f.setGeometry(e['geom'])
        index.addFeature(f)

    res = []
    for i, a in enumerate(enr):
        for j in index.intersects(a['geom'].boundingBox()):
            if j <= i:
                continue
            b = enr[j]
            if not _paire_a_tester(a, b, meme_reseau):
                continue
            inter = a['geom'].intersection(b['geom'])
            for pt in _points_de(inter):
                if a['reseau'] == b['reseau'] and (
                        _aux_extremite(a, pt, tol) or _aux_extremite(b, pt, tol)):
                    continue
                res.append(_evaluer(a, b, pt, seuil, epaisseur_paroi))
    res.sort(key=lambda c: (c['dz'] is None, c['dz'] if c['dz'] is not None else 0.0))
    for n, c in enumerate(res, 1):
        c['numero'] = n
    return res


# ───────────────────────────────────────────────────────────── DT-DICT

def couches_tiers(projet=None):
    """Couches de lignes des groupes « Star-DT… » (import DT-DICT) du projet."""
    projet = projet or QgsProject.instance()
    trouvees = []
    for groupe in projet.layerTreeRoot().findGroups():
        if not groupe.name().startswith(_GROUPE_DT):
            continue
        for noeud in groupe.findLayers():
            c = noeud.layer()
            if c is not None and c.geometryType() == Qgis.GeometryType.Line \
                    and all(c is not t[1] for t in trouvees):
                trouvees.append((c.name(), c))
    return trouvees


# ───────────────────────────────────────────────────────────── présentation

def libelle_dz(c, decimales=2):
    """« EU/AEP Δz = 0,35 m » (ou « Δz = ? » sans cote), séparateur selon la langue."""
    from . import i18n
    # Ordre EU, EP, AEP, tiers (et non dessus/dessous) : l'étiquette se lit
    # pareil quel que soit celui qui passe au-dessus ; le tableau le précise.
    ra, rb = sorted((c['a']['reseau'], c['b']['reseau']),
                    key=lambda r: _RANG.get(r, 9))
    if c['dz'] is None:
        return i18n.tr('crx_etiquette_inconnue', a=ra, b=rb)
    return i18n.tr('crx_etiquette', a=ra, b=rb,
                   dz=i18n.nombre(c['dz'], decimales))


COULEURS_STATUT = {
    'conflit': (220, 30, 30),
    'insuffisant': (255, 140, 0),
    'ok': (40, 170, 70),
    'inconnue': (140, 140, 140),
}


def creer_couche(resultats, crs, nom=None):
    """Couche mémoire de points des croisements, colorée par statut.

    Recréée à chaque calcul (voir remplacer_couche) : elle est un instantané,
    pas une donnée du projet.
    """
    from qgis.core import (
        QgsVectorLayer, QgsField, QgsSymbol, QgsSimpleMarkerSymbolLayer,
        QgsCategorizedSymbolRenderer, QgsRendererCategory,
        QgsPalLayerSettings, QgsTextFormat, QgsTextBufferSettings,
        QgsVectorLayerSimpleLabeling,
    )
    from qgis.PyQt.QtCore import QMetaType
    from qgis.PyQt.QtGui import QColor
    from . import i18n

    couche = QgsVectorLayer("Point?crs=%s" % crs.authid(),
                            nom or i18n.tr('crx_couche'), "memory")
    dp = couche.dataProvider()
    dp.addAttributes([
        QgsField('statut', QMetaType.Type.QString),
        QgsField('dz', QMetaType.Type.Double),
        QgsField('reseaux', QMetaType.Type.QString),
        QgsField('ouvrage_a', QMetaType.Type.QString),
        QgsField('ouvrage_b', QMetaType.Type.QString),
        QgsField('etiquette', QMetaType.Type.QString),
    ])
    couche.updateFields()
    feats = []
    for c in resultats:
        f = QgsFeature(couche.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(c['x'], c['y'])))
        f.setAttributes([
            c['statut'], c['dz'], '%s/%s' % (c['a']['reseau'], c['b']['reseau']),
            _nom_ouvrage(c['a']), _nom_ouvrage(c['b']), libelle_dz(c)])
        feats.append(f)
    dp.addFeatures(feats)
    couche.updateExtents()

    # Taille en millimètres écran (et non en mètres terrain comme les ouvrages) :
    # un repère de diagnostic doit rester lisible à tout dézoom.
    cats = []
    for statut in STATUTS:
        sym = QgsSymbol.defaultSymbol(Qgis.GeometryType.Point)
        ml = QgsSimpleMarkerSymbolLayer(Qgis.MarkerShape.Circle, 3.6)
        ml.setColor(QColor(*COULEURS_STATUT[statut]))
        ml.setStrokeColor(QColor(30, 30, 30))
        ml.setSizeUnit(Qgis.RenderUnit.Millimeters)
        sym.changeSymbolLayer(0, ml)
        cats.append(QgsRendererCategory(statut, sym, i18n.tr('crx_statut_' + statut)))
    couche.setRenderer(QgsCategorizedSymbolRenderer('statut', cats))

    st = QgsPalLayerSettings()
    st.fieldName = 'etiquette'
    st.placement = Qgis.LabelPlacement.AroundPoint
    st.dist = 2.0
    st.distUnits = Qgis.RenderUnit.Millimeters
    fmt = QgsTextFormat()
    fmt.setSize(8)
    fmt.setSizeUnit(Qgis.RenderUnit.Points)
    fmt.setColor(QColor(30, 30, 30))
    tampon = QgsTextBufferSettings()
    tampon.setEnabled(True)
    tampon.setSize(1.0)
    tampon.setColor(QColor(255, 255, 255))
    fmt.setBuffer(tampon)
    st.setFormat(fmt)
    couche.setLabeling(QgsVectorLayerSimpleLabeling(st))
    couche.setLabelsEnabled(True)
    couche.setCustomProperty('canaplan/croisements', True)
    return couche


def _nom_ouvrage(o):
    return '%s %s%s' % (o['reseau'], o['role'], (' ' + o['nom']) if o['nom'] else '')


def remplacer_couche(resultats, crs, projet=None):
    """Retire la couche de croisements précédente et ajoute la nouvelle en tête
    de légende. Rend la nouvelle couche."""
    projet = projet or QgsProject.instance()
    for lid, c in list(projet.mapLayers().items()):
        if c.customProperty('canaplan/croisements', False):
            projet.removeMapLayer(lid)
    couche = creer_couche(resultats, crs)
    projet.addMapLayer(couche, False)
    projet.layerTreeRoot().insertLayer(0, couche)
    return couche
