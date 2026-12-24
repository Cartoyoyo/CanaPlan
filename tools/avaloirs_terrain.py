# tools/avaloirs_terrain.py
"""Grilles et avaloirs levés sur CanaTopo : de vrais équipements EP.

La tablette les range avec les ouvrages hors réseau (« Terrain · Ouvrages
divers »). À l'ouverture du .bet, ils passent dans la couche regard_EP, avec
leur type, leurs cotes, leur dessin et leurs dimensions levés, comme un
équipement posé dans CanaPlan. Le contour, les points mesurés et la photo
suivent.

Tout se fait sur les fichiers extraits, avant le chargement des couches ; le
.bet lui-même n'est pas touché. Les entités sont d'abord écrites dans le
GeoPackage : si l'écriture échoue, la couche terrain reste telle quelle.
"""
import base64
import json
import os
import re

from qgis.core import (QgsFeature, QgsField, QgsGeometry, QgsPointXY,
                       QgsVectorLayer)
from qgis.PyQt.QtCore import QMetaType
from qgis.PyQt.QtXml import QDomDocument

from . import errlog
from .style_terrain import EQUIPEMENT_EP, PREFIXE

_TEXTE, _REEL = QMetaType.Type.QString, QMetaType.Type.Double
_COLONNES = (('type', _TEXTE), ('symbole', _TEXTE), ('ct_type', _TEXTE),
             ('ct_w', _REEL), ('ct_h', _REEL), ('ct_a', _REEL), ('ct_d', _REEL),
             ('ct_svg', _TEXTE), ('ct_leve', _TEXTE))
_A_LA_DEMANDE = ('ct_commentaire', 'ct_releve_par')
_COUCHE_PHOTOS = PREFIXE + 'Photos'


def _nombre(v):
    try:
        return None if v in (None, '') else float(v)
    except (TypeError, ValueError):
        return None


def _entree(fonds, nom):
    return next((e for e in fonds if e.get('name') == nom), None)


def _fichier(dossier, relatif):
    """Chemin d'un fichier de l'archive extraite, ou None."""
    if not relatif or '..' in relatif.split('/'):
        return None
    chemin = os.path.join(dossier, *relatif.split('/'))
    return chemin if os.path.isfile(chemin) else None


def _lire(chemin):
    with open(chemin, encoding='utf-8') as f:
        return json.load(f)


def _ecrire(chemin, contenu):
    """Remplace le fichier d'un coup : jamais de fichier à moitié écrit."""
    with open(chemin + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(contenu, f, ensure_ascii=False)
    os.replace(chemin + '.tmp', chemin)


def _enfants(element, *chemin):
    """Éléments au bout du chemin de balises, sous `element`."""
    trouves = [element]
    for balise in chemin:
        suivants = []
        for parent in trouves:
            enfant = parent.firstChildElement(balise)
            while not enfant.isNull():
                suivants.append(enfant)
                enfant = enfant.nextSiblingElement(balise)
        trouves = suivants
    return trouves


def _dessins(qml):
    """{valeur de catégorie: SVG} des dessins embarqués dans un style."""
    doc = QDomDocument()
    with open(qml, encoding='utf-8') as f:
        doc.setContent(f.read())        # illisible : document vide, sans dessin
    rendu = doc.documentElement().firstChildElement('renderer-v2')
    images = {}
    for symbole in _enfants(rendu, 'symbols', 'symbol'):
        for option in _enfants(symbole, 'layer', 'Option', 'Option'):
            valeur = option.attribute('value')
            if (option.attribute('name') == 'name'
                    and valeur.startswith('base64:')):
                images[symbole.attribute('name')] = base64.b64decode(
                    valeur[7:]).decode('utf-8', 'replace')
    return {c.attribute('value'): images[c.attribute('symbol')]
            for c in _enfants(rendu, 'categories', 'category')
            if c.attribute('symbol') in images}


def _aux_couleurs_du_reseau(svg):
    """Dessin de la couche terrain (couleur fixe) en dessin de regard_EP, que
    CanaPlan colore et dont il règle le trait. Rend du base64."""
    trouve = re.search(r'<svg[^>]*\sstroke="(#[0-9a-fA-F]{3,8})"', svg)
    if trouve:
        couleur = re.escape(trouve.group(1))
        svg = re.sub(rf'stroke="{couleur}"', 'stroke="param(outline)"', svg)
        svg = re.sub(rf'fill="{couleur}"', 'fill="param(fill)"', svg)
    svg = re.sub(r'(<svg[^>]*\sstroke-width=")[^"]*"',
                 r'\1param(outline-width)"', svg, count=1)
    return base64.b64encode(svg.encode('utf-8')).decode('ascii')


def _commentaire(p):
    """Remarque de la fiche, suivie des saisies sans colonne dans CanaPlan."""
    lignes = [str(p['commentaire'])] if p.get('commentaire') else []
    for cle, libelle in (('type_av', 'Type'), ('siphon', 'Siphon'),
                         ('branchement_dn', 'Branchement DN'), ('etat', 'État'),
                         ('reseau', 'Réseau')):
        valeur = p.get(cle)
        if valeur not in (None, '') and (cle, valeur) != ('reseau', 'EP'):
            lignes.append(f'{libelle} : {valeur}')
    return '\n'.join(lignes) or None


def _attributs(entite, dessins):
    """Valeurs de regard_EP pour un avaloir levé."""
    p = entite['properties']
    x, y = entite['geometry']['coordinates'][:2]
    symbole = p.get('symbole')
    code = EQUIPEMENT_EP.get(symbole, 'grille_avaloir')
    tn = _nombre(p.get('cote_grille'))
    if tn is None:
        tn = _nombre(p.get('tn'))
    profondeur, diametre = _nombre(p.get('profondeur')), _nombre(p.get('diametre'))
    v = {'type': code, 'nom': p.get('nom') or None, 'tn': tn,
         'profondeur': profondeur, 'diametre': diametre,
         'fe_radier': (round(tn - profondeur, 3)
                       if tn is not None and profondeur is not None else None),
         'ct_commentaire': _commentaire(p),
         'ct_releve_par': p.get('releve_par') or None}
    svg = dessins.get(p.get('ct_style'))
    if symbole and svg:
        try:
            leve = json.loads(p.get('canatopo_leve') or '{}')
        except ValueError:
            leve = {}
        v.update(symbole=symbole, ct_type=code, ct_w=_nombre(p.get('ct_w')),
                 ct_h=_nombre(p.get('ct_h')), ct_a=_nombre(p.get('ct_a')),
                 ct_svg=_aux_couleurs_du_reseau(svg),
                 ct_leve=json.dumps({'x': x, 'y': y, 'forme': p.get('forme'),
                                     'dim_b': _nombre(p.get('dim_b')),
                                     'd': diametre, 'poly': leve.get('poly')}))
        if v['ct_w'] and v['ct_h']:
            v['ct_d'] = diametre
    return QgsPointXY(x, y), v


def _ajouter(gpkg, table, ouvrages):
    """Écrit les ouvrages dans la table ; rend leurs fid, ou None."""
    couche = QgsVectorLayer(f'{gpkg}|layername={table}', table, 'ogr')
    if not couche.isValid():
        return None
    source = couche.dataProvider()
    voulues = _COLONNES + tuple(
        (c, _TEXTE) for c in _A_LA_DEMANDE if any(v.get(c) for _p, v in ouvrages))
    manquent = [QgsField(nom, genre) for nom, genre in voulues
                if couche.fields().indexOf(nom) < 0]
    if manquent:
        if not source.addAttributes(manquent):
            return None
        couche.updateFields()
    entites = []
    for point, valeurs in ouvrages:
        entite = QgsFeature(couche.fields())
        entite.setGeometry(QgsGeometry.fromPointXY(point))
        for nom, valeur in valeurs.items():
            if valeur is not None and couche.fields().indexOf(nom) >= 0:
                entite.setAttribute(nom, valeur)
        entites.append(entite)
    ok, ajoutees = source.addFeatures(entites)
    return [e.id() for e in ajoutees] if ok else None


def _suivre(dossier, fonds, ids):
    """Contours et points mesurés : rattachés au regard EP qu'ils décrivent."""
    for nom, motif, change in (
            (PREFIXE + 'Contours', r':contour$',
             {'kind': 'regard', 'pour': 'regard_EP'}),
            (PREFIXE + 'Points levés', r':pt\d+$', {'objet': 'Regard'})):
        entree = _entree(fonds, nom)
        chemin = _fichier(dossier, (entree or {}).get('file'))
        if not chemin or not chemin.lower().endswith('.geojson'):
            continue
        contenu, touche = _lire(chemin), False
        for f in contenu.get('features') or []:
            p = f.get('properties') or {}
            if re.sub(motif, '', str(p.get('releve_id'))) in ids:
                p.update(change)
                touche = True
        if touche:
            _ecrire(chemin, contenu)


def _photos(dossier, fonds, table, avaloirs, fids):
    """Index des photos : celle d'un avaloir revient au regard EP. Son repère
    s'ajoute à « Terrain · Photos »."""
    index = _fichier(dossier, 'photos/index.json')
    if not index:
        return
    contenu = _lire(index)
    par_id = {str(a['properties'].get('releve_id')): (a, fid)
              for a, fid in zip(avaloirs, fids)}
    reperes = []
    for e in contenu.get('photos') or []:
        a, fid = par_id.get(str(e.get('id')), (None, None))
        if a is None:
            continue
        x, y = a['geometry']['coordinates'][:2]
        nom = a['properties'].get('nom') or None
        del e['id']
        e.update(kind='regard', res='EP', table=table, fid=fid, uid=None,
                 nom=nom, x=x, y=y)
        reperes.append({'type': 'Feature',
                        'geometry': {'type': 'Point', 'coordinates': [x, y]},
                        'properties': {'photo': e['f'], 'nom': nom,
                                       'kind': 'regard', 'reseau': 'EP'}})
    if not reperes:
        return
    _ecrire(index, contenu)
    entree = _entree(fonds, _COUCHE_PHOTOS)
    chemin = _fichier(dossier, (entree or {}).get('file'))
    if chemin and chemin.lower().endswith('.geojson'):
        couche = _lire(chemin)
        couche['features'] = (couche.get('features') or []) + reperes
        _ecrire(chemin, couche)
    elif entree is None:
        fichier = 'fonds/terrain_photos.geojson'
        _ecrire(os.path.join(dossier, *fichier.split('/')), {
            'type': 'FeatureCollection', 'name': _COUCHE_PHOTOS,
            'crs': {'type': 'name',
                    'properties': {'name': 'urn:ogc:def:crs:EPSG::2154'}},
            'features': reperes})
        fonds.insert(0, {'name': _COUCHE_PHOTOS, 'provider': 'ogr',
                         'visible': True, 'opacity': 1.0, 'kind': 'vector',
                         'file': fichier})


def convertir(dossier, bet_data):
    """Passe les avaloirs levés du .bet extrait dans `dossier` en équipements
    EP. Modifie `bet_data['fonds']` si la couche terrain se vide. Rend leur
    nombre."""
    fonds = bet_data.get('fonds') or []
    entree = _entree(fonds, PREFIXE + 'Ouvrages divers')
    chemin = _fichier(dossier, (entree or {}).get('file'))
    table = ((bet_data.get('layers') or {}).get('EP') or {}).get('regard')
    gpkg = _fichier(dossier, 'data.gpkg')
    if not (chemin and table and gpkg) or not chemin.lower().endswith('.geojson'):
        return 0
    contenu = _lire(chemin)
    entites = contenu.get('features') or []
    avaloirs = [f for f in entites
                if (f.get('properties') or {}).get('kind') == 'avaloir'
                and (f.get('geometry') or {}).get('type') == 'Point']
    if not avaloirs:
        return 0

    dessins, qml = {}, _fichier(dossier, entree.get('qml'))
    if qml:
        try:
            dessins = _dessins(qml)
        except (OSError, ValueError) as _err:
            errlog.ignored(_err, 'avaloirs_terrain._dessins')
    fids = _ajouter(gpkg, table, [_attributs(f, dessins) for f in avaloirs])
    if fids is None:
        return 0

    # Écrits dans le réseau : ils quittent la couche terrain.
    contenu['features'] = [f for f in entites if f not in avaloirs]
    if contenu['features']:
        _ecrire(chemin, contenu)
    else:
        fonds.remove(entree)
    for suite in (
            lambda: _suivre(dossier, fonds,
                            {str(f['properties'].get('releve_id'))
                             for f in avaloirs}),
            lambda: _photos(dossier, fonds, table, avaloirs, fids)):
        try:
            suite()
        except Exception as _err:
            errlog.ignored(_err, 'avaloirs_terrain.convertir')
    return len(avaloirs)
