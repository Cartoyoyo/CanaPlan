from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsSpatialIndex

from .graph_utils import _to_float


def _build_point_index(layer, fe_field):
    """Index spatial + {fid: (point, fe)} d'une couche de points.

    Retourne (QgsSpatialIndex, dict). Couche None → index vide.
    """
    pts = {}
    index = QgsSpatialIndex()
    if layer is None:
        return index, pts
    for feat in layer.getFeatures():
        g = feat.geometry()
        if not g.isEmpty():
            pts[feat.id()] = (QgsPointXY(g.asPoint()),
                              _to_float(feat[fe_field]))
            index.addFeature(feat)
    return index, pts


def _fe_at(index, pts, pt, tol):
    """FE de l'entité la plus proche de pt dans le rayon tol, sinon None."""
    for fid in index.nearestNeighbor(pt, 1, tol):
        rpt, fe = pts[fid]
        if pt.distance(rpt) <= tol:
            return fe
    return None


def rattacher_branchements(conduite_layer, branchement_layer, tol=0.05):
    """Réaffecte `id_conduite` / `pk_debut` des branchements dont la conduite
    n'existe plus ou ne passe plus par leur départ (point de piquage).

    Cas type : conduite coupée par l'insertion d'un regard ou d'un appareil
    AEP après le tracé des branchements — les deux morceaux ont de nouveaux
    fid et les branchements disparaissaient des profils en long.
    Idempotente ; rend le nombre de branchements corrigés.
    """
    if conduite_layer is None or branchement_layer is None:
        return 0
    fields = branchement_layer.fields()
    ic_idx = fields.indexOf('id_conduite')
    pk_idx = fields.indexOf('pk_debut')
    if ic_idx < 0:
        return 0

    from .spatial_utils import nearest_line_feature
    from .branchement_libre import est_libre

    geoms = {}
    amap = {}
    for br in branchement_layer.getFeatures():
        # Branchement non raccordé : jamais accroché de force à la conduite
        # voisine, même si une conduite passe ensuite sous son départ.
        if est_libre(br):
            continue
        g = br.geometry()
        if g.isEmpty():
            continue
        line = g.asPolyline()
        if len(line) < 2:
            continue
        depart = QgsPointXY(line[0])
        pt_geom = QgsGeometry.fromPointXY(depart)

        try:
            cid = int(br['id_conduite'])
        except (TypeError, ValueError):
            cid = None
        if cid is not None:
            if cid not in geoms:
                cf = conduite_layer.getFeature(cid)
                geoms[cid] = cf.geometry() if cf.isValid() else None
            cg = geoms[cid]
            if cg is not None and not cg.isEmpty() and cg.distance(pt_geom) <= tol:
                continue

        cond, _proj, _d = nearest_line_feature(conduite_layer, depart, tol)
        if cond is None:
            continue
        changes = {ic_idx: cond.id()}
        if pk_idx >= 0:
            changes[pk_idx] = round(cond.geometry().lineLocatePoint(pt_geom), 3)
        amap[br.id()] = changes

    if amap:
        branchement_layer.dataProvider().changeAttributeValues(amap)
        branchement_layer.triggerRepaint()
    return len(amap)


def recalc_pentes(conduite_layer, regard_layer, tol=0.05,
                  branchement_layer=None, tabouret_layer=None):
    """Recalcule les pentes des conduites et les cotes de piquage / pentes des
    branchements à partir des FE radier des regards et des FE entrée des tabourets.

    Recherches par index spatial (O(n log m)) et écritures batch via le
    dataProvider (un seul lot de signaux, pas de pile d'undo : recalcul
    automatique, pas une action utilisateur annulable)."""
    if conduite_layer is None or regard_layer is None:
        return

    r_index, r_pts = _build_point_index(regard_layer, 'fe_radier')

    # ── 1. Pentes des conduites ─────────────────────────────────────
    pente_idx = conduite_layer.fields().indexOf('pente')
    if pente_idx >= 0:
        amap = {}
        for feat in conduite_layer.getFeatures():
            g = feat.geometry()
            if g.isEmpty():
                continue
            line = g.asPolyline()
            if len(line) < 2:
                continue

            pt0, pt1 = QgsPointXY(line[0]), QgsPointXY(line[-1])
            fe0 = _fe_at(r_index, r_pts, pt0, tol)
            fe1 = _fe_at(r_index, r_pts, pt1, tol)
            if fe0 is None or fe1 is None:
                continue

            longueur = _to_float(feat['longueur']) or g.length()
            if not longueur or longueur <= 0:
                continue

            pente = (fe0 - fe1) / longueur * 100
            amap[feat.id()] = {pente_idx: round(pente, 3)}

        if amap:
            conduite_layer.dataProvider().changeAttributeValues(amap)
            conduite_layer.triggerRepaint()

    # ── 2. Cotes de piquage et pentes des branchements ──────────────
    if branchement_layer is None:
        return

    rattacher_branchements(conduite_layer, branchement_layer, tol)

    cp_idx = branchement_layer.fields().indexOf('cote_piquage')
    bp_idx = branchement_layer.fields().indexOf('pente')
    if cp_idx < 0 and bp_idx < 0:
        return

    t_index, t_pts = _build_point_index(tabouret_layer, 'fe_entree')

    from .branchement_libre import est_libre
    amap = {}
    for feat in branchement_layer.getFeatures():
        if est_libre(feat):
            # Pas de conduite mère : la cote de départ est celle qui a été
            # saisie, elle n'est jamais recalculée ; seule la pente en découle.
            cp = _to_float(feat['cote_piquage']) if cp_idx >= 0 else None
            br_geom = feat.geometry()
            if bp_idx >= 0 and cp is not None and not br_geom.isEmpty():
                br_line = br_geom.asPolyline()
                longueur = _to_float(feat['longueur']) or br_geom.length()
                if len(br_line) >= 2 and longueur and longueur > 0:
                    pt_arrivee = QgsPointXY(br_line[-1])
                    fe_arrivee = _fe_at(t_index, t_pts, pt_arrivee, tol)
                    if fe_arrivee is None:
                        fe_arrivee = _fe_at(r_index, r_pts, pt_arrivee, tol)
                    if fe_arrivee is not None:
                        amap[feat.id()] = {
                            bp_idx: round((cp - fe_arrivee) / longueur * 100, 3)}
            continue
        id_conduite = feat['id_conduite']
        if id_conduite is None:
            continue

        conduite_feat = conduite_layer.getFeature(int(id_conduite))
        if not conduite_feat.isValid():
            continue

        cond_geom = conduite_feat.geometry()
        if cond_geom.isEmpty():
            continue

        cond_line = cond_geom.asPolyline()
        if len(cond_line) < 2:
            continue

        cond_len = cond_geom.length()
        if cond_len <= 0:
            continue

        # FE amont / aval de la conduite
        fe_dep = _fe_at(r_index, r_pts, QgsPointXY(cond_line[0]), tol)
        fe_arr = _fe_at(r_index, r_pts, QgsPointXY(cond_line[-1]), tol)
        if fe_dep is None or fe_arr is None:
            continue

        # Cote piquage = interpolation linéaire
        pk = _to_float(feat['pk_debut'])
        if pk is None:
            continue

        cote_piquage = fe_dep + (fe_arr - fe_dep) * (pk / cond_len)

        changes = {}
        if cp_idx >= 0:
            changes[cp_idx] = round(cote_piquage, 3)

        # Pente du branchement = (cote_piquage - fe_arrivee) / longueur * 100
        if bp_idx >= 0:
            br_geom = feat.geometry()
            if not br_geom.isEmpty():
                br_line = br_geom.asPolyline()
                longueur = _to_float(feat['longueur']) or br_geom.length()
                if len(br_line) >= 2 and longueur and longueur > 0:
                    # Le dernier point arrive sur un tabouret ou un regard
                    pt_arrivee = QgsPointXY(br_line[-1])
                    fe_arrivee = _fe_at(t_index, t_pts, pt_arrivee, tol)
                    if fe_arrivee is None:
                        fe_arrivee = _fe_at(r_index, r_pts, pt_arrivee, tol)
                    if fe_arrivee is not None:
                        pente_br = (cote_piquage - fe_arrivee) / longueur * 100
                        changes[bp_idx] = round(pente_br, 3)

        if changes:
            amap[feat.id()] = changes

    if amap:
        branchement_layer.dataProvider().changeAttributeValues(amap)
        branchement_layer.triggerRepaint()


def recalc_apres_edition(couches):
    """Recalcule pentes et cotes de piquage d'un réseau après une édition
    géométrique (insertion, déplacement, tracé, suppression d'un ouvrage).

    `couches` : dict {'conduite', 'regard', 'branchement', 'tabouret'}.
    Les longueurs sont déjà réécrites par l'outil qui modifie la géométrie
    (une longueur saisie à la main n'est donc jamais écrasée ici)."""
    if not couches:
        return
    recalc_pentes(couches.get('conduite'), couches.get('regard'),
                  branchement_layer=couches.get('branchement'),
                  tabouret_layer=couches.get('tabouret'))


def fusionner_conduites_regard(couches, point, exclure=(), tol=0.05):
    """Prépare la suppression d'un regard : si exactement deux conduites s'y
    terminent, elles sont fusionnées en une seule (attributs de l'amont,
    longueur recalculée, pente effacée puis recalculée par `recalc_pentes`).

    `exclure` : fids de conduites déjà condamnées (ignorées).
    Retourne ('fusion', n) si la fusion a eu lieu, ('ouvert', n) si n conduites
    resteront sans ouvrage à ce bout (regard d'extrémité, 3 conduites ou plus,
    boucle), ('aucune', 0) si aucune conduite n'était reliée.
    Les branchements piqués sont réaffectés à la conduite fusionnée."""
    from .spatial_utils import rect_request
    conduite_layer = couches.get('conduite')
    regard_layer = couches.get('regard')
    if conduite_layer is None or regard_layer is None:
        return 'aucune', 0

    pt = QgsPointXY(point)
    touche = []     # (feat, 'debut' | 'fin' | 'boucle')
    for feat in conduite_layer.getFeatures(rect_request(pt, tol)):
        if feat.id() in exclure:
            continue
        g = feat.geometry()
        if g.isEmpty():
            continue
        line = g.asPolyline()
        if len(line) < 2:
            continue
        d0 = QgsPointXY(line[0]).distance(pt) <= tol
        d1 = QgsPointXY(line[-1]).distance(pt) <= tol
        if d0 or d1:
            touche.append((feat, 'boucle' if d0 and d1 else ('debut' if d0 else 'fin')))

    if not touche:
        return 'aucune', 0
    if len(touche) != 2 or any(pos == 'boucle' for _, pos in touche):
        return 'ouvert', len(touche)

    (fa, pa), (fb, pb) = touche
    la = [QgsPointXY(p) for p in fa.geometry().asPolyline()]
    lb = [QgsPointXY(p) for p in fb.geometry().asPolyline()]

    # Amont : fil d'eau du bout opposé le plus haut ; à défaut, la conduite
    # qui arrive sur le regard (sens du tracé), sinon la plus ancienne.
    r_index, r_pts = _build_point_index(regard_layer, 'fe_radier')
    loin_a = la[0] if pa == 'fin' else la[-1]
    loin_b = lb[0] if pb == 'fin' else lb[-1]
    fe_a = _fe_at(r_index, r_pts, loin_a, tol)
    fe_b = _fe_at(r_index, r_pts, loin_b, tol)
    if fe_a is not None and fe_b is not None and fe_a != fe_b:
        a_amont = fe_a > fe_b
    elif pa != pb:
        a_amont = (pa == 'fin')
    else:
        a_amont = fa.id() < fb.id()
    if a_amont:
        amont, aval, p_amont, p_aval = fa, fb, pa, pb
        l_amont, l_aval = la, lb
    else:
        amont, aval, p_amont, p_aval = fb, fa, pb, pa
        l_amont, l_aval = lb, la

    # Amont orienté vers le regard supprimé, aval orienté depuis celui-ci.
    if p_amont == 'debut':
        l_amont = l_amont[::-1]
    if p_aval == 'fin':
        l_aval = l_aval[::-1]
    nouvelle = QgsGeometry.fromPolylineXY(l_amont + l_aval[1:])

    attributs = amont.attributes()
    for idx in conduite_layer.dataProvider().pkAttributeIndexes():
        if 0 <= idx < len(attributs):
            attributs[idx] = None
    nouvelle_feat = QgsFeature(conduite_layer.fields())
    nouvelle_feat.setAttributes(attributs)
    nouvelle_feat.setGeometry(nouvelle)
    champs = conduite_layer.fields()
    if champs.indexOf('longueur') >= 0:
        nouvelle_feat.setAttribute('longueur', nouvelle.length())
    if champs.indexOf('pente') >= 0:
        nouvelle_feat.setAttribute('pente', None)

    if not conduite_layer.isEditable():
        conduite_layer.startEditing()
    conduite_layer.addFeature(nouvelle_feat)
    conduite_layer.deleteFeature(fa.id())
    conduite_layer.deleteFeature(fb.id())
    conduite_layer.commitChanges()

    if couches.get('branchement') is not None:
        rattacher_branchements(conduite_layer, couches['branchement'])
    return 'fusion', 2
