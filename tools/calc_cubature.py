# -*- coding: utf-8 -*-
import math
import re

from qgis.core import QgsGeometry, QgsPointXY

from .graph_utils import _to_float, build_graph as _build_graph, bfs as _bfs, QGIS_NULL


# ------------------------------------------------------------------ largeur auto
#
# Largeur minimale de tranchée, UNE seule table pour les trois réseaux
# (CCTG v4.01, mai 2021, § 6.7.4, source vérifiée par l'auteur) :
#   - EU/EP (gravitaire) : fascicule 70-I, tableau 11, pp. 138-141 (classes de
#     « profondeur du fond de tranchée ») ;
#   - AEP (sous pression) : fascicule 71, tableau 2, pp. 89-92 (« profondeur
#     de tranchée »).
# Les deux tableaux ont EXACTEMENT les mêmes valeurs (mêmes classes de Dext et
# de profondeur, même colonne non blindée, mêmes cases sans objet) ; le
# commentaire du 70-I précise qu'elles vont au-delà des minimums de la
# NF EN 1610. Voir F71_largeur_tranchees_v3.docx, section 9. Si les deux
# fascicules divergeaient un jour, scinder cette table en deux.
# Largeur minimale au fond = Dext + L (mm), Dext = diamètre EXTÉRIEUR du tuyau.
# Lignes : (Dext max INCLUS en mm, L blindée par classe de profondeur,
#           L' non blindée), en mm ; None = pas de borne haute.
# Classes de profondeur h (blindée), bornes basses INCLUSES :
#   h < 1,30 | 1,30 <= h < 2,50 | 2,50 <= h < 4,00 | h >= 4,00
# None dans une case = « sans objet » (le fascicule ne donne pas de valeur).
#
# Profondeur retenue (choix de calcul, décision utilisateur, pas du
# fascicule) : la profondeur de fouille MOYENNE du tronçon,
# (prof_debut + prof_fin) / 2. Elle inclut déjà le lit de pose (cf.
# _profondeur_regard). La même profondeur moyenne sert à choisir la classe de
# profondeur, le seuil de blindage (1,30 m) et le volume (largeur x longueur x
# profondeur moyenne) : une seule valeur, donc un tableau de cubature lisible.
LARGEUR_AUTO_RESEAUX = ('EU', 'EP', 'AEP')   # EU/EP : fasc. 70-I ; AEP : fasc. 71
F71_PROF_BORNES = (1.30, 2.50, 4.00)
F71_TABLEAU_2 = [
    (225,  (500, 700, 1000, 1000), 500),
    (350,  (600, 700, 1000, 1200), 600),
    (600,  (800, 800, 1100, 1300), 800),
    (1200, (None, 900, 1100, 1300), 900),
    (None, (None, 1000, 1100, 1400), 1000),
]

# Règle de choix blindée / non blindée (interprétation, pas du fascicule) :
# h >= 1,30 m -> colonne blindée de la profondeur (le code du travail impose
# le blindage au-delà de 1,30 m dans le cas courant) ; h < 1,30 m -> colonne
# non blindée L' (qui couvre aussi les cases « sans objet »).
#
# Branchements (AEP, et EU/EP par extension) : les fascicules ne les excluent
# pas mais ne les citent pas (§ 2.7.4 du 71 silencieux sur la largeur) ; la
# même règle leur est appliquée en mode auto (interprétation, à préciser au
# CCTP).

# Dext (mm) de la fonte ductile selon le DN : valeurs courantes de la norme
# NF EN 545, À VALIDER par l'auteur avec la fiche du fabricant.
DEXT_FONTE_DUCTILE = {
    60: 77, 80: 98, 100: 118, 125: 144, 150: 170, 200: 222, 250: 274,
    300: 326, 350: 378, 400: 429, 450: 480, 500: 532, 600: 635, 700: 738,
    800: 842, 900: 945, 1000: 1048,
}


def _est_fonte(materiau):
    """Vrai si le matériau est une fonte (insensible à la casse et aux accents)."""
    import unicodedata
    if not materiau:
        return False
    txt = unicodedata.normalize('NFD', str(materiau).lower())
    txt = ''.join(c for c in txt if unicodedata.category(c) != 'Mn')
    return 'fonte' in txt


def dext_aep(diametre_mm, materiau=None):
    """Diamètre extérieur (mm) d'une conduite (nom historique : sert aux 3 réseaux).

    Le champ diamètre est saisi tantôt en Ø extérieur (PE, PVC), tantôt en DN
    (fonte) : pour une fonte dont le DN est dans la table, Dext = table ;
    sinon Dext = diamètre saisi.
    """
    if not diametre_mm or diametre_mm <= 0:
        return None
    if _est_fonte(materiau):
        dn = int(round(diametre_mm))
        if dn in DEXT_FONTE_DUCTILE and abs(diametre_mm - dn) < 1e-6:
            return float(DEXT_FONTE_DUCTILE[dn])
    return float(diametre_mm)


def largeur_f71(diametre_mm, prof_m, materiau=None, ep_blindage=0.0):
    """Largeur minimale de tranchée (m, arrondie au cm SUPÉRIEUR), selon le
    tableau 11 du fascicule 70-I (EU/EP) = tableau 2 du fascicule 71 (AEP).
    Retourne 0.0 si diamètre ou profondeur inconnus.

    Les fascicules donnent la largeur ENTRE BLINDAGES : la largeur
    d'excavation réelle ajoute 2 x ep_blindage, mais seulement quand la
    colonne blindée est utilisée (h >= 1,30 m). Sous 1,30 m (colonne non
    blindée L'), il n'y a pas de blindage donc pas d'ajout."""
    dext = dext_aep(diametre_mm, materiau)
    if dext is None or prof_m is None:
        return 0.0
    dext = round(dext, 6)
    h = round(prof_m, 6)   # évite 1.2999999999 qui basculerait de classe
    for borne, l_blinde, l_non_blinde in F71_TABLEAU_2:
        if borne is None or dext <= borne:
            if h < F71_PROF_BORNES[0]:
                surlargeur = l_non_blinde
            else:
                col = 1 + sum(1 for b in F71_PROF_BORNES[1:] if h >= b)
                surlargeur = l_blinde[col] + 2000.0 * max(ep_blindage or 0.0, 0.0)
            break
    return math.ceil(round(dext + surlargeur, 6) / 10.0) / 100.0


def largeur_auto_actif(config, reseau):
    """Vrai si la largeur automatique est active pour ce réseau.

    Deux cases : 'largeur_auto_eu_ep' (EU et EP, fascicule 70-I) et
    'largeur_auto_aep' (AEP, fascicule 71). Compatibilité : l'ancienne clé
    'largeur_auto' vaut « les deux à la fois » quand la nouvelle clé du réseau
    est absente de la config.
    """
    cle = 'largeur_auto_aep' if (reseau or '').upper() == 'AEP' \
        else 'largeur_auto_eu_ep'
    if config.get(cle) is not None:
        return bool(config[cle])
    return bool(config.get('largeur_auto', False))


def compat_largeur_auto(cfg, reglages):
    """Après cfg.update(reglages) : un réglage hérité 'largeur_auto' (sans les
    nouvelles clés) s'applique aux deux réseaux, même si la config enregistrée
    porte déjà les nouvelles clés."""
    if reglages and 'largeur_auto' in reglages:
        for cle in ('largeur_auto_eu_ep', 'largeur_auto_aep'):
            if cle not in reglages:
                cfg[cle] = bool(reglages['largeur_auto'])
    return cfg


def ep_blindage_reseau(config, reseau):
    """Épaisseur de blindage (m) du réseau : 'ep_blindage_aep' en AEP,
    'ep_blindage_eu_ep' en EU/EP. Compatibilité : l'ancienne clé unique
    'ep_blindage' vaut pour les deux tant que la clé du réseau est absente ;
    défaut 0,10 m."""
    cle = 'ep_blindage_aep' if (reseau or '').upper() == 'AEP' \
        else 'ep_blindage_eu_ep'
    val = config.get(cle)
    if val is None:
        val = config.get('ep_blindage', 0.10)
    return val


def compat_ep_blindage(cfg, reglages):
    """Après cfg.update(reglages) : un réglage hérité 'ep_blindage' (sans les
    nouvelles clés) s'applique aux deux blocs, même si la config enregistrée
    porte déjà les nouvelles clés ; une clé explicite l'emporte."""
    if reglages and 'ep_blindage' in reglages:
        for cle in ('ep_blindage_eu_ep', 'ep_blindage_aep'):
            if cle not in reglages:
                cfg[cle] = reglages['ep_blindage']
    return cfg


def _largeur_tranchee(config, reseau, role, dn_mm, prof_m, materiau=None):
    """Largeur de tranchée d'un tronçon (role = 'conduite' ou 'branchement').

    Mode manuel (défaut) : largeur saisie, comme avant. Mode auto : fascicule
    70-I (EU/EP) ou 71 (AEP), même table (matériau utile pour le Dext de la
    fonte), largeur d'EXCAVATION (entre blindages + 2 x l'épaisseur de
    blindage du réseau, ep_blindage_eu_ep / ep_blindage_aep, quand la
    tranchée est blindée) ; si ni diamètre ni profondeur ne permettent un
    calcul (résultat nul), repli sur la largeur saisie plutôt qu'une surface
    nulle. La case est choisie selon le réseau.
    """
    defaut = 0.80 if role == 'conduite' else 0.60
    saisie = config.get(f'largeur_{role}_{reseau.lower()}', defaut)
    if (reseau or '').upper() not in LARGEUR_AUTO_RESEAUX \
            or not largeur_auto_actif(config, reseau):
        return saisie
    calc = largeur_f71(dn_mm, prof_m, materiau,
                       ep_blindage_reseau(config, reseau))
    return calc if calc > 0 else saisie


def _prof_largeur(prof_debut, prof_fin):
    """Profondeur de fouille MOYENNE servant à la largeur automatique (classe
    de profondeur et seuil de blindage). Même valeur que prof_moy du résultat.
    Une seule extrémité connue : on prend celle-là (comme le volume)."""
    vals = [p for p in (prof_debut, prof_fin) if p is not None]
    return sum(vals) / len(vals) if vals else None


# ------------------------------------------------------------------ profondeurs


def _profondeur_regard(feat, ep_lit_pose):
    tn = _to_float(feat['tn'])
    fe = _to_float(feat['fe_radier'])
    if tn is None or fe is None:
        return None
    return tn - fe + ep_lit_pose


def _profondeur_tabouret(feat, ep_lit_pose):
    tn = _to_float(feat['tn'])
    fe = _to_float(feat['fe_entree'])
    if tn is None or fe is None:
        return None
    return tn - fe + ep_lit_pose


# ------------------------------------------------------------------ longueur 3D


def _longueur_3d(geom, z_start=None, z_end=None):
    l2d = geom.length()
    if not l2d or l2d <= 0:
        return 0.0
    if z_start is not None and z_end is not None:
        dz = z_end - z_start
        return (l2d ** 2 + dz ** 2) ** 0.5
    points = geom.asPolyline()
    if len(points) >= 2 and hasattr(points[0], 'z'):
        dz = points[-1].z() - points[0].z()
        return (l2d ** 2 + dz ** 2) ** 0.5
    return l2d


# ------------------------------------------------------------------ snapping


def _snap_regard(pt, regard_layer, tol=0.05):
    if regard_layer is None:
        return None
    from .spatial_utils import nearest_point_feature
    best, _ = nearest_point_feature(regard_layer, pt, tol)
    return best


def _tn_au_piquage(br_feat, pt, regard_layer, conduite_layer, champ='tn'):
    """`champ` (TN par defaut) au piquage, interpole entre les regards
    d'extremite de la conduite mere."""
    if conduite_layer is None or regard_layer is None:
        return None
    try:
        cid = int(br_feat['id_conduite'])
    except (TypeError, ValueError):
        return None
    cond = conduite_layer.getFeature(cid)
    if not cond.isValid() or cond.geometry().isEmpty():
        return None
    g = cond.geometry()
    line = g.asPolyline()
    longueur = g.length()
    if len(line) < 2 or not longueur:
        return None
    r0 = _snap_regard(QgsPointXY(line[0]), regard_layer)
    r1 = _snap_regard(QgsPointXY(line[-1]), regard_layer)
    tn0 = _to_float(r0[champ]) if r0 else None
    tn1 = _to_float(r1[champ]) if r1 else None
    if tn0 is None or tn1 is None:
        return tn0 if tn1 is None else tn1
    s = g.lineLocatePoint(QgsGeometry.fromPointXY(pt))
    return tn0 + (tn1 - tn0) * min(max(s / longueur, 0.0), 1.0)


def _snap_tabouret(pt, tabouret_layer, tol=0.05):
    if tabouret_layer is None:
        return None
    from .spatial_utils import nearest_point_feature
    best, _ = nearest_point_feature(tabouret_layer, pt, tol)
    return best


# ------------------------------------------------------------------ calcul cubature


def _calc_remblai_volumes(largeur, l3d, diametre_mm, volume, config,
                          materiau=None):
    """Retourne (vol_lit_pose, vol_conduite, vol_enrobage,
                 vol_chaussee_inf, vol_chaussee_sup, vol_remblai,
                 err_diametre, err_tranchee_etroite)."""
    if not l3d or largeur is None:
        return None, None, None, None, None, None, False, False

    ep_lit = config.get('ep_lit_pose', 0.10)
    ep_enr = config.get('ep_enrobage', 0.15)

    vol_lit_pose = largeur * l3d * ep_lit

    # Le volume de la conduite et la hauteur d'enrobage dépendent du diamètre
    # EXTÉRIEUR, pas du DN saisi (fonte : Dext > DN). Même fonction que pour la
    # largeur de tranchée, pour ne pas dupliquer la règle. None si diamètre
    # absent ou nul.
    dext_mm = dext_aep(diametre_mm, materiau)

    vol_conduite = None
    if dext_mm:
        r_m = (dext_mm / 1000.0) / 2.0
        vol_conduite = math.pi * r_m * r_m * l3d

    vol_enrobage = None
    if dext_mm:
        d_m = dext_mm / 1000.0
        vol_zone = largeur * l3d * (d_m + ep_enr)
        vol_enrobage = vol_zone - (vol_conduite or 0)

    ch_inf = config.get('chaussee_inf', False)
    ep_inf = config.get('ep_chaussee_inf', 0.20)
    vol_chaussee_inf = largeur * l3d * ep_inf if ch_inf else None

    ch_sup = config.get('chaussee_sup', False)
    ep_sup = config.get('ep_chaussee_sup', 0.08)
    vol_chaussee_sup = largeur * l3d * ep_sup if ch_sup else None

    vol_remblai = None
    err_diametre = False
    err_tranchee_etroite = False
    if volume is not None:
        if dext_mm is None:
            # Sans diamètre, conduite et enrobage ne sont pas retirables : un
            # remblai « déblai - lit » serait surévalué. Mieux vaut inconnu que
            # faux ; la ligne est signalée (grisée, comptée au récapitulatif).
            err_diametre = True
        else:
            vol_remblai = volume
            for v in [vol_lit_pose, vol_enrobage, vol_conduite,
                       vol_chaussee_inf, vol_chaussee_sup]:
                if v is not None:
                    vol_remblai -= v
            if vol_remblai < 0:
                # Tranchée plus étroite ou moins profonde que lit + enrobage +
                # conduite : incohérence des données ou des réglages. On borne
                # à 0 (pas de volume négatif) mais on la signale, sans la
                # masquer.
                vol_remblai = 0.0
                err_tranchee_etroite = True

    return vol_lit_pose, vol_conduite, vol_enrobage, \
        vol_chaussee_inf, vol_chaussee_sup, vol_remblai, \
        err_diametre, err_tranchee_etroite


def _make_result(id_, type_, reseau, nom_debut, nom_fin, l2d, l3d, pente_pct,
                 prof_debut, prof_fin, largeur, volume, materiau='', diametre=None,
                 tn_debut=None, tn_fin=None,
                 err_debut=False, err_fin=False, vol_lit_pose=None,
                 vol_conduite=None, vol_enrobage=None, vol_chaussee_inf=None,
                 vol_chaussee_sup=None, vol_remblai=None,
                 err_diametre=False, err_tranchee_etroite=False,
                 fe_debut=None, fe_fin=None, type_debut=None, type_fin=None):
    prof_moy = None
    if prof_debut is not None and prof_fin is not None:
        prof_moy = (prof_debut + prof_fin) / 2.0
    # Mini / maxi des deux extrémités (affichés à côté de la moyenne)
    _ext = [p for p in (prof_debut, prof_fin) if p is not None]
    prof_min = min(_ext) if _ext else None
    prof_max = max(_ext) if _ext else None

    def _r(val, ndigits=2):
        return round(val, ndigits) if val is not None else None

    def _txt(val):
        """Texte sans caractère de contrôle : openpyxl refuse \\x00-\\x08,
        \\x0b, \\x0c et \\x0e-\\x1f (IllegalCharacterError) et l'export Excel
        échouait entier. Ces caractères viennent de noms ou de matériaux
        importés (DXF, CSV, GML)."""
        if not isinstance(val, str):
            return val
        return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', val)

    materiau = _txt(materiau)
    nom_debut = _txt(nom_debut)
    nom_fin = _txt(nom_fin)

    return {
        'id': id_,
        'type': type_,
        'reseau': reseau,
        'materiau': materiau or '',
        'diametre': round(diametre, 1) if diametre is not None else None,
        'nom_debut': nom_debut,
        'nom_fin': nom_fin,
        'l2d': round(l2d, 2) if l2d else 0.0,
        'l3d': round(l3d, 2) if l3d else 0.0,
        'pente_pct': round(pente_pct, 2) if pente_pct is not None else None,
        # TN des ouvrages d'extremite : sert au listing de la synthese,
        # ou la profondeur seule ne suffit pas a situer l'ouvrage.
        'tn_debut': round(tn_debut, 2) if tn_debut is not None else None,
        'tn_fin': round(tn_fin, 2) if tn_fin is not None else None,
        'prof_debut': round(prof_debut, 2) if prof_debut is not None else None,
        'prof_fin': round(prof_fin, 2) if prof_fin is not None else None,
        'prof_min': round(prof_min, 2) if prof_min is not None else None,
        'prof_max': round(prof_max, 2) if prof_max is not None else None,
        'prof_moy': round(prof_moy, 2) if prof_moy is not None else None,
        'largeur': largeur,
        'surface': round(largeur * l3d, 2) if (l3d and largeur is not None) else None,
        'volume': round(volume, 2) if volume is not None else None,
        'vol_lit_pose': _r(vol_lit_pose),
        'vol_conduite': _r(vol_conduite),
        'vol_enrobage': _r(vol_enrobage),
        'vol_chaussee_inf': _r(vol_chaussee_inf),
        'vol_chaussee_sup': _r(vol_chaussee_sup),
        'vol_remblai': _r(vol_remblai),
        'err_debut': err_debut,
        'err_fin': err_fin,
        'err_diametre': err_diametre,
        'err_tranchee_etroite': err_tranchee_etroite,
        # Rapport de cubature (tools/rapport_donnees.py) : cote du fil d'eau
        # REELLE aux extremites (m NGF ; AEP : generatrice inferieure), lue
        # avant tout repli de profondeur, et code brut du champ `type` de
        # l'ouvrage (EP, AEP ; None en EU). Aucun calcul ne s'en sert.
        'fe_debut': _r(fe_debut),
        'fe_fin': _r(fe_fin),
        'type_debut': type_debut,
        'type_fin': type_fin,
    }


def _type_ouvrage(feat):
    """Code brut du champ `type` d'un regard ou d'un tabouret, ou None.

    EU n'a pas ce champ ; NULL et vide valent None (jamais le NULL de QGIS,
    que json.dumps refuse). Sert au rapport seulement."""
    if feat is None:
        return None
    try:
        val = feat['type']
    except (KeyError, IndexError):
        return None
    if val is None or (QGIS_NULL is not None and val == QGIS_NULL):
        return None
    s = str(val).strip()
    return s or None


def _nom_regard(feat):
    nom = feat['nom']
    if nom is not None and (QGIS_NULL is None or nom != QGIS_NULL):
        s = str(nom).strip()
        if s:
            return s
    return f"R{feat.id()}"


def _nom_tabouret(feat):
    nom = feat['nom']
    if nom is not None and (QGIS_NULL is None or nom != QGIS_NULL):
        s = str(nom).strip()
        if s:
            return s
    return f"T{feat.id()}"


def calculer_cubature_troncon(conduite_feat, regard_start, regard_end, config, reseau):
    geom = conduite_feat.geometry()
    if geom.isEmpty():
        return None

    l2d = geom.length()
    if not l2d or l2d <= 0:
        return None

    fe_start = _to_float(regard_start['fe_radier'])
    fe_end = _to_float(regard_end['fe_radier'])

    l3d = _longueur_3d(geom, fe_start, fe_end)

    prof_debut = _profondeur_regard(regard_start, config['ep_lit_pose'])
    prof_fin = _profondeur_regard(regard_end, config['ep_lit_pose'])
    tn_debut = _to_float(regard_start['tn'])
    tn_fin = _to_float(regard_end['tn'])

    err_debut = prof_debut is None
    err_fin = prof_fin is None

    diam = _to_float(conduite_feat['diametre'])
    # Avant le repli des profondeurs ci-dessous : seule la profondeur connue compte
    largeur = _largeur_tranchee(config, reseau, 'conduite', diam,
                                _prof_largeur(prof_debut, prof_fin),
                                str(conduite_feat['materiau'] or ''))

    if err_debut and err_fin:
        volume = None
    else:
        if err_debut:
            prof_debut = prof_fin
        elif err_fin:
            prof_fin = prof_debut
        prof_moy = (prof_debut + prof_fin) / 2.0
        volume = largeur * l3d * prof_moy

    pente_pct = None
    if fe_start is not None and fe_end is not None and l2d > 0:
        pente_pct = (fe_start - fe_end) / l2d * 100

    v_lit, v_cond, v_enr, v_inf, v_sup, v_remb, e_diam, e_etroit = \
        _calc_remblai_volumes(largeur, l3d, diam, volume, config,
                              str(conduite_feat['materiau'] or ''))

    return _make_result(
        conduite_feat.id(), 'Conduite', reseau,
        _nom_regard(regard_start), _nom_regard(regard_end),
        l2d, l3d, pente_pct, prof_debut, prof_fin, largeur, volume,
        materiau=str(conduite_feat['materiau'] or '') if conduite_feat['materiau'] else '',
        diametre=diam, tn_debut=tn_debut, tn_fin=tn_fin,
        err_debut=err_debut, err_fin=err_fin,
        vol_lit_pose=v_lit, vol_conduite=v_cond, vol_enrobage=v_enr,
        vol_chaussee_inf=v_inf, vol_chaussee_sup=v_sup, vol_remblai=v_remb,
        err_diametre=e_diam, err_tranchee_etroite=e_etroit,
        fe_debut=fe_start, fe_fin=fe_end,
        type_debut=_type_ouvrage(regard_start),
        type_fin=_type_ouvrage(regard_end),
    )


def calculer_cubature_branchement(br_feat, tabouret_feat, config, reseau,
                                  regard_layer, conduite_layer):
    geom = br_feat.geometry()
    if geom.isEmpty():
        return None

    l2d = geom.length()
    if not l2d or l2d <= 0:
        return None

    # Profondeur au point de piquage (côté conduite mère)
    cote_piquage = _to_float(br_feat['cote_piquage'])

    # Snapper le premier point du branchement au regard le plus proche pour avoir le TN
    line = geom.asPolyline()
    if len(line) < 2:
        return None
    pt_start = QgsPointXY(line[0])
    regard_proche = _snap_regard(pt_start, regard_layer)
    tn_debut = _to_float(regard_proche['tn']) if regard_proche else None
    if tn_debut is None:
        # Un piquage est en pleine conduite, presque jamais sur un regard : le
        # TN s'y interpole entre les deux regards de la conduite mere. Sans
        # cela la profondeur du tabouret servait sur toute la longueur et la
        # tranchee de branchement etait sous-estimee.
        tn_debut = _tn_au_piquage(br_feat, pt_start, regard_layer, conduite_layer)
    if cote_piquage is None and (reseau or '').upper() == 'AEP':
        # AEP sous pression : pas de cote de piquage. Le fil d'eau au piquage
        # est celui du robinet de branchement (Couverture -> FE), a defaut
        # interpole entre les noeuds de la conduite mere. Sans cela la
        # profondeur du compteur servait sur toute la longueur.
        fe_rb = _to_float(regard_proche['fe_radier']) if regard_proche else None
        if fe_rb is None or _to_float(regard_proche['tn']) is None:
            fe_rb = _tn_au_piquage(br_feat, pt_start, regard_layer,
                                   conduite_layer, champ='fe_radier')
        cote_piquage = fe_rb
    prof_debut = None
    if tn_debut is not None and cote_piquage is not None:
        prof_debut = tn_debut - cote_piquage + config['ep_lit_pose']

    prof_fin = None
    tn_fin = None
    if tabouret_feat:
        prof_fin = _profondeur_tabouret(tabouret_feat, config['ep_lit_pose'])
        tn_fin = _to_float(tabouret_feat['tn'])

    err_debut = prof_debut is None
    err_fin = prof_fin is None
    # Branchement non raccordé : pas de conduite mère, donc pas de TN ni de
    # cote au départ à interpoler. La profondeur du tabouret sert alors au
    # départ, sans signaler d'erreur (ce n'est pas une donnée manquante).
    from .branchement_libre import est_libre
    libre = est_libre(br_feat)
    if libre and err_debut and not err_fin:
        prof_debut = prof_fin
        err_debut = False

    # ΔZ pour L_3D : cote_piquage → fe_entree/fin
    z_end = None
    if tabouret_feat:
        z_end = _to_float(tabouret_feat['fe_entree'])
    l3d = _longueur_3d(geom, cote_piquage, z_end)

    diam = _to_float(br_feat['diametre'])
    largeur = _largeur_tranchee(config, reseau, 'branchement', diam,
                                _prof_largeur(prof_debut, prof_fin),
                                str(br_feat['materiau'] or ''))

    if err_debut and err_fin:
        volume = None
    else:
        if err_debut:
            prof_debut = prof_fin
        elif err_fin:
            prof_fin = prof_debut
        prof_moy = (prof_debut + prof_fin) / 2.0
        volume = largeur * l3d * prof_moy

    pente_pct = None
    if (z_end is not None and cote_piquage is not None and l2d > 0
            and (reseau or '').upper() != 'AEP'):
        pente_pct = (cote_piquage - z_end) / l2d * 100

    nom_tab = _nom_tabouret(tabouret_feat) if tabouret_feat else ''
    v_lit, v_cond, v_enr, v_inf, v_sup, v_remb, e_diam, e_etroit = \
        _calc_remblai_volumes(largeur, l3d, diam, volume, config,
                              str(br_feat['materiau'] or ''))

    return _make_result(
        br_feat.id(), 'Branchement', reseau,
        'libre' if libre else f"C{br_feat['id_conduite'] or ''}", nom_tab,
        l2d, l3d, pente_pct, prof_debut, prof_fin, largeur, volume,
        materiau=str(br_feat['materiau'] or '') if br_feat['materiau'] else '',
        diametre=diam, tn_debut=tn_debut, tn_fin=tn_fin,
        err_debut=err_debut, err_fin=err_fin,
        vol_lit_pose=v_lit, vol_conduite=v_cond, vol_enrobage=v_enr,
        vol_chaussee_inf=v_inf, vol_chaussee_sup=v_sup, vol_remblai=v_remb,
        err_diametre=e_diam, err_tranchee_etroite=e_etroit,
        fe_debut=cote_piquage, fe_fin=z_end,
        type_debut=_type_ouvrage(regard_proche),
        type_fin=_type_ouvrage(tabouret_feat),
    )


def calculer_cubature_reseau(couches, config, reseau):
    """Calcule la cubature pour toutes les conduites et branchements d'un réseau.

    couches: dict {'conduite', 'branchement', 'regard', 'tabouret'}
    config: dict avec ep_lit_pose, largeur_conduite_xx, largeur_branchement_xx
    reseau: 'EU' ou 'EP'
    Retourne list[dict].
    """
    results = []
    conduite_layer = couches.get('conduite')
    branchement_layer = couches.get('branchement')
    regard_layer = couches.get('regard')
    tabouret_layer = couches.get('tabouret')

    if conduite_layer is None or regard_layer is None:
        return results

    tol = 0.05

    # Indexer les tabourets pour les branchements
    t_pts = {}
    if tabouret_layer:
        for feat in tabouret_layer.getFeatures():
            g = feat.geometry()
            if not g.isEmpty():
                t_pts[feat.id()] = (QgsPointXY(g.asPoint()), feat)

    # ── Conduites ──────────────────────────────────────────────
    for c_feat in conduite_layer.getFeatures():
        g = c_feat.geometry()
        if g.isEmpty():
            continue
        line = g.asPolyline()
        if len(line) < 2:
            continue

        pt0, pt1 = QgsPointXY(line[0]), QgsPointXY(line[-1])
        r0 = _snap_regard(pt0, regard_layer, tol)
        r1 = _snap_regard(pt1, regard_layer, tol)
        if r0 is None or r1 is None:
            continue

        res = calculer_cubature_troncon(c_feat, r0, r1, config, reseau)
        if res:
            results.append(res)

    # ── Branchements ───────────────────────────────────────────
    if branchement_layer:
        for br_feat in branchement_layer.getFeatures():
            g = br_feat.geometry()
            if g.isEmpty():
                continue
            line = g.asPolyline()
            if len(line) < 2:
                continue

            # Chercher le tabouret à l'extrémité
            pt_end = QgsPointXY(line[-1])
            tabouret_feat = None
            best_d = float('inf')
            for tid, (tpt, tfeat) in t_pts.items():
                d = pt_end.distance(tpt)
                if d <= tol and d < best_d:
                    best_d, tabouret_feat = d, tfeat

            res = calculer_cubature_branchement(
                br_feat, tabouret_feat, config, reseau,
                regard_layer, conduite_layer,
            )
            if res:
                results.append(res)

    return results


def calculer_cubature_bfs(start_regard, end_regard, couches, config, reseau):
    """Calcule la cubature le long d'un chemin BFS entre deux regards.

    Retourne list[dict] pour chaque tronçon de conduite sur le chemin.
    """
    conduite_layer = couches.get('conduite')
    regard_layer = couches.get('regard')

    if conduite_layer is None or regard_layer is None:
        return []

    graph, regard_by_id = _build_graph(conduite_layer, regard_layer)
    r_ids, c_feats = _bfs(graph, start_regard.id(), end_regard.id())

    if r_ids is None:
        return []

    results = []
    for i, c_feat in enumerate(c_feats):
        r_start = regard_by_id.get(r_ids[i])
        r_end = regard_by_id.get(r_ids[i + 1])
        if r_start is None or r_end is None:
            continue
        res = calculer_cubature_troncon(c_feat, r_start, r_end, config, reseau)
        if res:
            results.append(res)

    return results
