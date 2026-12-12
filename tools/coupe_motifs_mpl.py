# -*- coding: utf-8 -*-
"""Motifs hachurés de la coupe type, pour matplotlib.

Reprend à l'identique les définitions de tools/_planche_motifs.MOTIFS (lit de
pose, enrobage, grave bitume, enrobé, remblai 0/31,5, terrain naturel) afin que
la coupe transversale et le dessinateur de tranchées aient le même habillage que
la planche « coupe type » du PDF.

Les coordonnées sont celles de l'axe (mètres). `echelle` est le dénominateur
d'échelle d'impression (20 pour 1/20) : une unité de motif mesure `unite_mm`
millimètres sur le papier, donc `unite_mm * echelle / 1000` mètres sur l'axe.
Les épaisseurs de trait sont en points (papier), comme dans le PDF.
"""
import math

from matplotlib.collections import EllipseCollection, LineCollection
from matplotlib.patches import Rectangle

from ._planche_motifs import MOTIFS, CODE_MOTIF

UNITE_COUPE_MM = 0.3        # coupe type : 1 unité de motif = 0,3 mm papier
_PT_PAR_MM = 72.0 / 25.4

# Mêmes teintes que la planche
COUL_NOIR = '#1E1E1E'
COUL_TRAIT_COUCHE = '#555555'


def _nom(motif):
    return CODE_MOTIF.get(motif, motif)


def fond_motif(motif):
    """Couleur de fond du motif (pour une légende ou un échantillon)."""
    return MOTIFS[_nom(motif)]['fond']


def dessiner_motif(ax, x, y, w, h, motif, echelle, zorder=2, unite_mm=UNITE_COUPE_MM,
                   origine=None):
    """Remplit le rectangle (x, y, w, h) [m, y vers le haut] avec le motif.

    motif   : 'lit' | 'enrobage' | 'gb' | 'enrobe' | 'remblai' | 'tn' ou numéro 1, 2, 4, 5, 6.
    origine : (x, y_haut) de la grille des tuiles ; la même pour toutes les
              couches d'une coupe pour des motifs continus. Défaut : coin haut-gauche.
    Retourne le rectangle de fond (pour retirer ou masquer le motif au besoin).
    """
    if w <= 0 or h <= 0:
        return None
    m = MOTIFS[_nom(motif)]
    unite = unite_mm * echelle / 1000.0            # mètres par unité de motif
    P = m['periode'] * unite
    ox, oy = origine if origine else (x, y + h)

    fond = Rectangle((x, y), w, h, facecolor=m['fond'], edgecolor='none',
                     linewidth=0, zorder=zorder)
    ax.add_patch(fond)
    clip = Rectangle((x, y), w, h, transform=ax.transData)

    def _poser(coll):
        coll.set_zorder(zorder + 0.01)
        ax.add_collection(coll)
        coll.set_clip_path(clip)      # après add_collection, qui impose sinon le cadre de l'axe

    # repère du motif : u vers la droite, v vers le BAS, depuis l'origine
    umin, umax = x - ox, x + w - ox
    vmin, vmax = oy - (y + h), oy - y
    i0, i1 = int(math.floor(umin / P)) - 1, int(math.ceil(umax / P)) + 1
    j0, j1 = int(math.floor(vmin / P)) - 1, int(math.ceil(vmax / P)) + 1

    def _centres(lst):
        return [(ox + i * P + cx * unite, oy - (j * P + cy * unite))
                for i in range(i0, i1) for j in range(j0, j1) for (cx, cy, *_r) in lst]

    # disques pleins (une collection par couleur)
    par_coul = {}
    for (cx, cy, r, col) in m.get('disques', []):
        par_coul.setdefault(col, []).append((cx, cy, r))
    for col, lst in par_coul.items():
        for (cx, cy, r) in lst:
            offs = _centres([(cx, cy)])
            d = 2 * r * unite
            _poser(EllipseCollection([d] * len(offs), [d] * len(offs), [0] * len(offs),
                                     units='xy', offsets=offs, offset_transform=ax.transData,
                                     facecolors=col, edgecolors='none'))

    # cercles tracés (remblai)
    if 'cercles' in m:
        lst, col, ep = m['cercles']
        for (cx, cy, r) in lst:
            offs = _centres([(cx, cy)])
            d = 2 * r * unite
            _poser(EllipseCollection([d] * len(offs), [d] * len(offs), [0] * len(offs),
                                     units='xy', offsets=offs, offset_transform=ax.transData,
                                     facecolors='none', edgecolors=col,
                                     linewidths=ep * unite_mm * _PT_PAR_MM))

    def _u(u, v):
        return (ox + u, oy - v)

    # croisillons (grave bitume)
    if 'croix' in m:
        col, ep = m['croix']
        segs = []
        for k in range(int(math.floor((vmin - umax) / P)) - 1, int(math.ceil((vmax - umin) / P)) + 2):
            segs.append([_u(umin, umin + k * P), _u(umax, umax + k * P)])
        for k in range(int(math.floor((umin + vmin) / P)) - 1, int(math.ceil((umax + vmax) / P)) + 2):
            segs.append([_u(umin, k * P - umin), _u(umax, k * P - umax)])
        _poser(LineCollection(segs, colors=col, linewidths=ep * unite_mm * _PT_PAR_MM))

    # hachures « / » (terrain naturel)
    if 'hachure' in m:
        col, ep = m['hachure']
        pas = P * math.sqrt(2.0)
        segs = []
        for k in range(int(math.floor((umin + vmin) / pas)) - 1, int(math.ceil((umax + vmax) / pas)) + 2):
            segs.append([_u(umin, k * pas - umin), _u(umax, k * pas - umax)])
        _poser(LineCollection(segs, colors=col, linewidths=ep * unite_mm * _PT_PAR_MM))
    return fond
