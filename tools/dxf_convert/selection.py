# -*- coding: utf-8 -*-
"""Choix des objets à importer : une ligne par couple (calque, entité).

La même clé sert au tableau, à l'aperçu et au filtrage du fichier : ce qui est
coché est exactement ce qui est importé.

Le moteur d'import ne sait filtrer que par calque. Pour trier par entité, on lui
donne une copie du DXF débarrassée des objets non cochés.
"""

import os

# type DXF -> famille affichée (clé i18n « dx_ent_<famille> »)
_FAMILLES = {
    "LINE": "ligne",
    "LWPOLYLINE": "polyligne", "POLYLINE": "polyligne",
    "ARC": "arc", "CIRCLE": "arc",
    "ELLIPSE": "courbe", "SPLINE": "courbe",
    "TEXT": "texte", "MTEXT": "texte", "ATTDEF": "texte", "ATTRIB": "texte",
    "INSERT": "bloc",
    "HATCH": "hachure", "MPOLYGON": "hachure",
    "DIMENSION": "cote",
    "LEADER": "rappel", "MULTILEADER": "rappel", "MLEADER": "rappel",
    "POINT": "point",
    "SOLID": "surface", "TRACE": "surface", "3DFACE": "surface",
    "MLINE": "multiligne",
}


def famille(dxftype):
    """Famille d'un type DXF ; un type inconnu garde son nom DXF."""
    return _FAMILLES.get(dxftype, dxftype)


def cle(entite):
    """(calque, famille) d'une entité de l'espace objet."""
    return (str(entite.dxf.layer), famille(entite.dxftype()))


def calques_exclus(coches, toutes):
    """Calques (en minuscules) à retirer aussi de l'intérieur des blocs.

    Un calque dont toutes les lignes sont décochées est exclu, même pour ses
    objets contenus dans un bloc coché. Un calque sans aucune ligne (il
    n'existe qu'à l'intérieur de blocs) suit son bloc.
    """
    # les noms de calques DXF ne distinguent pas la casse
    voulus = {c.lower() for c, _f in coches}
    exclus = {c.lower() for c, _f in toutes} - voulus
    # « Defpoints » : points de construction des cotes, jamais imprimés par
    # AutoCAD ; ils ne passent que si leur ligne est cochée
    if "defpoints" not in voulus:
        exclus.add("defpoints")
    # dans un bloc, le calque 0 prend celui de l'insertion : à garder
    exclus.discard("0")
    return exclus


def _calque_exclu(entite, exclus):
    try:
        return str(entite.dxf.layer).lower() in exclus
    except Exception:  # nosec B110
        return False


def _retirer_attributs(entite, exclus):
    """Attributs d'une insertion placés sur un calque exclu."""
    if entite.dxftype() == "INSERT" and entite.attribs:
        entite.attribs[:] = [a for a in entite.attribs
                             if not _calque_exclu(a, exclus)]


def ecrire_filtre(source, coches, toutes, dossier):
    """Écrit dans `dossier` une copie du DXF réduite aux lignes cochées.

    Tout le filtrage se fait ici : le moteur lit ensuite la copie sans filtre
    (une liste de centaines de calques dépasserait la ligne de commande).
    La copie garde le nom du fichier : le moteur en tire le nom du GPKG et du
    groupe de couches. Retourne son chemin.
    """
    import ezdxf

    doc = ezdxf.readfile(source)
    espace = doc.modelspace()
    a_retirer = []
    for e in espace:
        try:
            if cle(e) in coches:
                continue
        except Exception:  # nosec B110
            pass           # sans calque lisible : absent du tableau, donc retiré
        a_retirer.append(e)
    for e in a_retirer:
        e.destroy()
    espace.purge()
    # l'espace papier n'est pas dans le tableau : il ne s'importe pas
    doc.paperspace().delete_all_entities()
    exclus = calques_exclus(coches, toutes)
    for e in espace:
        _retirer_attributs(e, exclus)
    for bloc in doc.blocks:
        if bloc.name.lower().startswith(("*model_space", "*paper_space")):
            continue
        a_retirer = [e for e in bloc if _calque_exclu(e, exclus)]
        for e in a_retirer:
            e.destroy()
        if a_retirer:
            bloc.purge()
        for e in bloc:
            _retirer_attributs(e, exclus)
    cible = os.path.join(dossier, os.path.basename(source))
    doc.saveas(cible)
    return cible
