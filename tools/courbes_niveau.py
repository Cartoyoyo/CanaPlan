# tools/courbes_niveau.py
"""Courbes de niveau sur l'emprise de la carte, depuis les MNT de l'IGN.

Même source et même cascade que le TN automatique (`altimetrie`) : MNT LiDAR HD
à 0,5 m, complété cellule par cellule par le RGE ALTI à 1 m là où le LiDAR n'est
pas encore livré. Les courbes sont tirées de la grille brute, **sans lissage**
(choix de l'utilisateur, 07/11/2026, sur planche de variantes) : elles
coïncident ainsi avec le TN que CanaPlan lit pour les regards.

Chaque courbe porte :
    alt       altitude NGF (m) ;
    maitresse 1 toutes les MAITRESSE_TOUTES courbes, 0 sinon ;
    cote      texte de l'étiquette (maîtresses seulement), séparateur décimal
              de la langue de l'interface, unité collée : « 287,5m ».

Le calcul (réseau, numpy, GDAL) tourne dans une QgsTask ; aucune couche QGIS
n'est créée ici. Le résultat est un GeoPackage neuf à chaque appel : la couche
déjà chargée garde un verrou sur l'ancien fichier sous Windows.
"""
import os
import uuid

from qgis.core import QgsApplication, QgsTask

from . import altimetrie as A
from . import i18n

NOM_COUCHE = "Courbes de niveau"
NOM_TABLE = "courbes_niveau"
EQUIDISTANCES = (0.1, 0.25, 0.5, 1.0, 2.0, 5.0)   # 0,1 m : demande du 07/11/2026
EQUIDISTANCES_AUTO = (0.5, 1.0, 2.0, 5.0)
COURBES_MAX_AUTO = 40        # sur le dénivelé de l'emprise, en automatique
MAITRESSE_TOUTES = 5
COTE_MAX_LIDAR = 2000.0      # m de côté : au-delà, RGE ALTI 1 m seul
COTE_MAX = 5000.0            # m de côté : au-delà, refus
NODATA = -99999.0
# Sommets alignés retirés à la création (Douglas-Peucker) : la courbe ne bouge
# pas de plus de 2 cm (0,1 mm au 1:200), ce n'est pas un lissage. Sans lui, la
# grille LiDAR donne un sommet par cellule traversée : 103 800 sommets sur
# 457 x 300 m à 0,5 m, un DXF de 4,6 Mo et 113 s d'export ; 47 % de sommets en
# moins à 2 cm (mesuré le 07/11/2026, choix de l'utilisateur).
TOLERANCE_SOMMETS = 0.02
# Unité accolée à la cote des maîtresses, sans espace : « 287,5m » (demande de
# l'utilisateur, 07/11/2026). Vaut pour l'écran, le PDF et le texte du DXF.
UNITE_COTE = "m"

SRC_LIDAR, SRC_RGE, SRC_MIXTE = 'lidar', 'rge', 'mixte'

_ACTIVE_TASKS = []


class ErreurCourbes(Exception):
    """Calcul impossible : message destiné à l'utilisateur."""


# ── Grille ──────────────────────────────────────────────────────────────────

def _grille_numpy(layer, bbox, res, task=None, part=(0.0, 1.0)):
    """Mosaïque des dalles BIL d'une source, en tableau numpy (nord en haut)."""
    import numpy as np
    xmin, ymin, xmax, ymax = bbox
    nx = int(round((xmax - xmin) / res))
    ny = int(round((ymax - ymin) / res))
    sortie = np.full((ny, nx), np.nan, dtype=np.float32)
    tuiles = A._tuiles(bbox, res)
    for n, t in enumerate(tuiles, 1):
        if task is not None and task.isCanceled():
            return None
        g = A.charger_grille(layer, t, res)
        a = np.frombuffer(g.vals, dtype=np.float32).reshape(g.ny, g.nx).copy()
        a[(a <= A._NODATA_MAX) | np.isnan(a)] = np.nan
        i0 = int(round((ymax - t[3]) / res))
        j0 = int(round((t[0] - xmin) / res))
        sortie[i0:i0 + g.ny, j0:j0 + g.nx] = a
        if task is not None:
            task.setProgress(100.0 * (part[0] + part[1] * n / len(tuiles)))
    return sortie


def mnt(bbox_l93, task=None):
    """(grille, bbox calée, résolution, source) sur l'emprise Lambert 93.

    Jusqu'à COTE_MAX_LIDAR de côté : LiDAR HD 0,5 m, trous comblés par le
    RGE ALTI 1 m. Au-delà : RGE ALTI 1 m seul (une grille 0,5 m de 5 km
    pèserait 400 Mo).
    """
    import numpy as np
    cote = max(bbox_l93[2] - bbox_l93[0], bbox_l93[3] - bbox_l93[1])
    if cote > COTE_MAX_LIDAR:
        res = A.RES_RGE_ALTI
        bbox = A._caler(bbox_l93, res)
        a = _grille_numpy(A.LAYER_RGE_ALTI, bbox, res, task)
        return a, bbox, res, SRC_RGE
    res = A.RES_LIDAR_HD
    bbox = A._caler(bbox_l93, A.RES_RGE_ALTI)   # calée sur 1 m : vaut aussi à 0,5 m
    a = _grille_numpy(A.LAYER_LIDAR_HD, bbox, res, task, (0.0, 0.6))
    if a is None or not np.isnan(a).any():
        return a, bbox, res, SRC_LIDAR
    rge = _grille_numpy(A.LAYER_RGE_ALTI, bbox, A.RES_RGE_ALTI, task, (0.6, 0.3))
    if rge is None:
        return None, bbox, res, SRC_MIXTE
    rge = np.kron(rge, np.ones((2, 2), dtype=np.float32))[:a.shape[0], :a.shape[1]]
    lidar_vide = bool(np.isnan(a).all())
    a = np.where(np.isnan(a), rge, a)
    return a, bbox, res, (SRC_RGE if lidar_vide else SRC_MIXTE)


def equidistance_auto(grille):
    """Plus petite équidistance qui garde au plus COURBES_MAX_AUTO courbes sur
    le dénivelé de l'emprise (1er au 99e centile : un pylône ou un trou de
    données ne décide pas)."""
    import numpy as np
    bas, haut = np.nanpercentile(grille, [1, 99])
    denivele = float(haut - bas)
    for eq in EQUIDISTANCES_AUTO:
        if denivele / eq <= COURBES_MAX_AUTO:
            return eq
    return EQUIDISTANCES_AUTO[-1]


def texte_cote(alt, sep=","):
    """« 402,5 », « 400 », « 401,25 » : au plus deux décimales, sans zéros."""
    t = ("%.2f" % alt).rstrip("0").rstrip(".")
    return t.replace(".", sep)


def est_maitresse(alt, equidistance):
    pas = MAITRESSE_TOUTES * equidistance
    return abs(alt / pas - round(alt / pas)) < 1e-6


# ── Courbes ─────────────────────────────────────────────────────────────────

def _chemin_sortie():
    from .wfs_utils import temp_dir
    return os.path.join(temp_dir(), "bet_cdn_%s.gpkg" % uuid.uuid4().hex[:10])


def courbes(grille, bbox, res, equidistance, chemin, sep=","):
    """Écrit les courbes de la grille dans un GeoPackage neuf ; rend leur nombre."""
    import numpy as np
    from osgeo import gdal, ogr, osr
    # Pas de gdal.UseExceptions() : il changerait GDAL pour toute la session
    # QGIS (autres extensions comprises). Codes de retour contrôlés à la main.
    ny, nx = grille.shape
    mem = gdal.GetDriverByName("MEM").Create("", nx, ny, 1, gdal.GDT_Float32)
    mem.SetGeoTransform((bbox[0], res, 0.0, bbox[3], 0.0, -res))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(2154)
    mem.SetProjection(srs.ExportToWkt())
    bande = mem.GetRasterBand(1)
    bande.SetNoDataValue(NODATA)
    bande.WriteArray(np.nan_to_num(grille, nan=NODATA))

    ds = ogr.GetDriverByName("GPKG").CreateDataSource(chemin)
    if ds is None:
        raise ErreurCourbes(i18n.tr('cn_ecriture', chemin=chemin))
    couche = ds.CreateLayer(NOM_TABLE, srs, ogr.wkbLineString)
    for nom, type_ogr in (("id", ogr.OFTInteger), ("alt", ogr.OFTReal),
                          ("maitresse", ogr.OFTInteger), ("cote", ogr.OFTString)):
        couche.CreateField(ogr.FieldDefn(nom, type_ogr))
    err = gdal.ContourGenerateEx(bande, couche, options=[
        "LEVEL_INTERVAL=%r" % equidistance, "ID_FIELD=0", "ELEV_FIELD=1",
        "NODATA=%r" % NODATA])
    if err not in (0, None):
        ds = None
        raise ErreurCourbes(i18n.tr('cn_ecriture', chemin=chemin))
    # Maîtresse et cote, dans une seule transaction (des milliers d'entités).
    i_alt = couche.GetLayerDefn().GetFieldIndex("alt")
    couche.StartTransaction()
    couche.ResetReading()
    n = 0
    for f in couche:
        alt = f.GetFieldAsDouble(i_alt)
        m = est_maitresse(alt, equidistance)
        f.SetField("maitresse", 1 if m else 0)
        if m:
            f.SetField("cote", texte_cote(alt, sep) + UNITE_COTE)
        geom = f.GetGeometryRef()
        if geom is not None and TOLERANCE_SOMMETS > 0:
            simple = geom.Simplify(TOLERANCE_SOMMETS)
            if simple is not None and not simple.IsEmpty() and simple.GetPointCount() >= 2:
                f.SetGeometry(simple)
        couche.SetFeature(f)
        n += 1
    couche.CommitTransaction()
    ds = None          # ferme et libère le fichier avant que QGIS ne l'ouvre
    mem = None
    return n


def calculer(bbox_l93, equidistance=None, sep=",", task=None):
    """Calcul complet, synchrone ; rend un dict (chemin, nombre, équidistance…)."""
    import numpy as np
    grille, bbox, res, source = mnt(bbox_l93, task)
    if grille is None:
        return None                        # annulé
    if np.isnan(grille).all():
        raise ErreurCourbes(i18n.tr('cn_aucune_donnee'))
    auto = equidistance is None
    eq = equidistance_auto(grille) if auto else float(equidistance)
    chemin = _chemin_sortie()
    n = courbes(grille, bbox, res, eq, chemin, sep)
    if task is not None:
        task.setProgress(100.0)
    return {"chemin": chemin if n else None, "nombre": n, "equidistance": eq,
            "auto": auto, "source": source,
            "zmin": round(float(np.nanmin(grille)), 2),
            "zmax": round(float(np.nanmax(grille)), 2)}


def calculer_async(description, bbox_l93, equidistance, sep, on_done, on_info=None):
    """Lance `calculer` dans une QgsTask.

    on_done(results, errors) au format de `wfs_utils.fetch_wfs_async`, pour
    réutiliser l'ajout de couche du plugin (mise à jour sur place, style) ;
    on_info(resultat) ensuite, dans le thread principal, avec le dict complet.
    """
    def _work(task):
        return calculer(bbox_l93, equidistance, sep, task)

    def _finished(exception, value=None):
        if task in _ACTIVE_TASKS:
            _ACTIVE_TASKS.remove(task)
        if exception is not None:
            texte = (str(exception) if isinstance(exception, ErreurCourbes)
                     else "%s : %s" % (NOM_COUCHE, exception))
            on_done([], [texte])
        elif value is None:
            on_done([], [])                # annulé par l'utilisateur
        else:
            on_done([{"name": NOM_COUCHE, "path": value["chemin"],
                      "count": value["nombre"], "insecure": False}], [])
            if on_info is not None:
                on_info(value)

    task = QgsTask.fromFunction(description, _work, on_finished=_finished)
    _ACTIVE_TASKS.append(task)
    QgsApplication.taskManager().addTask(task)
    return task


def cote_emprise(bbox_l93):
    return max(bbox_l93[2] - bbox_l93[0], bbox_l93[3] - bbox_l93[1])


def libelle_source(source):
    return i18n.tr({SRC_LIDAR: 'cn_source_lidar', SRC_RGE: 'cn_source_rge',
                    SRC_MIXTE: 'cn_source_mixte'}[source])


def nombre_decimal(valeur, sep=","):
    """1 → « 1 », 0.25 → « 0,25 » (équidistance affichée)."""
    return texte_cote(valeur, sep)


__all__ = ["NOM_COUCHE", "EQUIDISTANCES", "MAITRESSE_TOUTES", "ErreurCourbes",
           "calculer", "calculer_async", "equidistance_auto", "texte_cote",
           "est_maitresse", "cote_emprise", "libelle_source", "nombre_decimal",
           "COTE_MAX", "COTE_MAX_LIDAR"]
