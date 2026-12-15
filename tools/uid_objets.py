"""Identifiant stable des objets réseau : champ « uid » (texte, UUID).

Chaque conduite, branchement, regard et tabouret reçoit un identifiant unique qui
ne change plus : il survit aux enregistrements du .bet (qui renumérotent les fid),
aux exports GeoPackage et aux découpes. Un outil de synchronisation (Synchro PD)
s'en sert pour suivre chaque objet d'un export à l'autre.

Un seul point d'entrée, garantir(layer), appelé par plugin._apply_style (création,
chargement, rechargement après enregistrement) :
- ajoute le champ s'il manque (ancien projet) ;
- remplit les valeurs vides et remplace les doublons (anciens projets, levés
  CanaTopo, copier-coller QGIS) ;
- cache le champ dans le formulaire (il reste visible dans la table attributaire) ;
- relie la couche à beforeCommitChanges : à chaque validation, les objets ajoutés
  ou modifiés reçoivent un uid s'ils n'en ont pas ou s'il est déjà pris. Lors
  d'une découpe, le premier morceau garde l'uid, le second en reçoit un nouveau.
"""
import uuid

from qgis.PyQt.QtCore import QMetaType
from qgis.core import QgsEditorWidgetSetup, QgsFeatureRequest, QgsField

CHAMP = 'uid'
ALIAS = 'Identifiant'
# Espace de noms des uid calculés au remplissage (uuid5) : un objet d'un .bet non
# réenregistré reçoit le même uid à chaque ouverture.
_ESPACE = uuid.UUID('6f1f6c1e-3b0a-5d2e-9c41-ca4a91a40001')

# Couches déjà reliées à beforeCommitChanges (par identifiant de couche)
_RELIEES = set()


def nouveau():
    return str(uuid.uuid4())


def calcule(layer, feature):
    """uid reproductible d'un objet existant : même couche, même fid, même
    géométrie => même uid. Sert au remplissage à l'ouverture (ancien projet,
    levé CanaTopo) : tant que le .bet n'est pas réenregistré, chaque ouverture
    redonne les mêmes uid, et un export fait entre-temps reste valable."""
    geom = feature.geometry()
    wkt = geom.asWkt(3) if geom is not None and not geom.isNull() else ''
    return str(uuid.uuid5(_ESPACE, f"{layer.name()}|{feature.id()}|{wkt}"))


def _vide(valeur):
    if valeur is None:
        return True
    if hasattr(valeur, 'isNull') and valeur.isNull():
        return True
    return not str(valeur).strip() or str(valeur) == 'NULL'


def champ():
    f = QgsField(CHAMP, QMetaType.Type.QString)
    f.setAlias(ALIAS)
    return f


def _requete(idx):
    return (QgsFeatureRequest()
            .setFlags(QgsFeatureRequest.Flag.NoGeometry)
            .setSubsetOfAttributes([idx]))


def _ajouter_champ(layer):
    idx = layer.fields().indexOf(CHAMP)
    if idx >= 0:
        return idx
    if not layer.dataProvider().addAttributes([champ()]):
        return -1
    layer.updateFields()
    return layer.fields().indexOf(CHAMP)


def _remplir(layer, idx):
    """Valeurs vides ou en double : un uid calculé (reproductible), écrit
    directement dans la source (couche hors édition). Le plus petit fid garde
    un uid partagé."""
    requete = QgsFeatureRequest().setSubsetOfAttributes([idx])
    objets = sorted(layer.getFeatures(requete), key=lambda f: f.id())
    vus, changements = set(), {}
    for f in objets:
        valeur = f[idx]
        if _vide(valeur) or str(valeur) in vus:
            valeur = calcule(layer, f)
            if valeur in vus:  # improbable : repli au hasard
                valeur = nouveau()
            changements[f.id()] = {idx: valeur}
        vus.add(str(valeur))
    if changements:
        layer.dataProvider().changeAttributeValues(changements)
    return len(changements)


def _avant_validation(layer):
    """Juste avant l'écriture des modifications : uid des objets ajoutés et des
    uid modifiés (vidés ou recopiés). Les modifications faites ici partent avec
    la validation en cours."""
    try:
        idx = layer.fields().indexOf(CHAMP)
        tampon = layer.editBuffer()
    except RuntimeError:  # couche détruite
        return
    if idx < 0 or tampon is None:
        return
    ajoutes = tampon.addedFeatures()
    modifies = {fid: attrs[idx] for fid, attrs in tampon.changedAttributeValues().items()
                if idx in attrs}
    if not ajoutes and not modifies:
        return
    vus = set()
    for f in layer.getFeatures(_requete(idx)):
        if f.id() in ajoutes or f.id() in modifies:
            continue
        if not _vide(f[idx]):
            vus.add(str(f[idx]))
    # Objets existants d'abord, puis les ajoutés dans l'ordre de création
    # (QGIS donne aux ajouts des fid négatifs décroissants : -2, -3…).
    a_traiter = [(fid, modifies[fid]) for fid in sorted(modifies) if fid not in ajoutes]
    a_traiter += [(fid, ajoutes[fid][idx]) for fid in sorted(ajoutes, reverse=True)]
    for fid, valeur in a_traiter:
        if _vide(valeur) or str(valeur) in vus:
            valeur = nouveau()
            layer.changeAttributeValue(fid, idx, valeur)
        vus.add(str(valeur))


def _relier(layer):
    lid = layer.id()
    if lid in _RELIEES:
        return
    layer.beforeCommitChanges.connect(lambda *_a, lyr=layer: _avant_validation(lyr))
    layer.willBeDeleted.connect(lambda lid=lid: _RELIEES.discard(lid))
    _RELIEES.add(lid)


def garantir(layer):
    """Champ uid présent, rempli, unique, caché du formulaire, et tenu à jour à
    chaque validation. Renvoie le nombre d'objets qui ont reçu un uid."""
    if layer is None or not layer.isValid():
        return 0
    idx = _ajouter_champ(layer)
    if idx < 0:
        return 0
    if layer.isEditable():
        _avant_validation(layer)  # objets ajoutés pas encore validés
        n = 0
    else:
        n = _remplir(layer, idx)
    layer.setEditorWidgetSetup(idx, QgsEditorWidgetSetup('Hidden', {}))
    _relier(layer)
    return n
