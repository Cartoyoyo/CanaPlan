# -*- coding: utf-8 -*-
"""
tools/_planche_motifs.py — copie PRIVÉE des briques ReportLab de la planche « coupe type »
==========================================================================================

Extrait du prototype rl_composants.py (couleurs, polices Arial/Liberation, motifs des couches,
pastille numérotée, étiquette réseau). Copie volontairement figée : la planche coupe type
(tools/planche_coupe_type_pdf.py) ne dépend pas des évolutions de tools/rl_composants.py.

Ajouts par rapport au prototype :
  - motif 'blind' (panneau de blindage acier, c-blind de coupes_types.html, en mm papier) ;
  - substitution de « ≥ » (et « × ») quand seule Helvetica est disponible.

Aucune dépendance QGIS.
"""

import math
import os

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont

# =====================================================================================
# Couleurs (reprises du CSS / SVG des maquettes)
# =====================================================================================
ANTHRACITE = '#1E1E1E'
COUL_RESEAU = {'EU': '#E30613', 'EP': '#0033CC', 'AEP': '#00838F'}
COUL_ABSENT = '#BDBDBD'
# Teintes de la colonne n° 3 (conduite) : (en-tête, corps)
TEINTE_RESEAU = {'EU': ('#FBE1E3', '#FDF0F1'), 'EP': ('#DFE6FA', '#F0F3FD'), 'AEP': ('#D6EEEF', '#ECF7F8')}

# Fonds des colonnes de décomposition : code -> (en-tête, corps). 3 = teinte du réseau.
FOND_DC = {1: ('#F3E9CC', '#FAF4E3'), 2: ('#F8F2DF', '#FCF9EF'), 3: ('#E4E4E4', '#F3F3F3'),
           4: ('#DEDEDE', '#F1F1F1'), 5: ('#3B3B3B', '#E6E6E6'), 6: ('#EFDDB6', '#FAF0DC'),
           'sb': ('#F1E5C2', '#F8F0DA')}
FOND_DEBLAI = ('#CFCFCF', '#F0F0F0')
# Ligne de groupes d'en-tête : nom du groupe -> couleur de fond
FOND_GROUPE = {'Déblai': '#6A6A6A', 'Décomposition du déblai': '#5A4A2C', 'Apport': '#9C7A3C'}
FOND_GROUPE_DEFAUT = '#2E2E2E'


def couleur(c):
    """Accepte '#RRGGBB' ou un objet couleur ReportLab."""
    if c is None:
        return None
    return colors.HexColor(c) if isinstance(c, str) else c


def assombrir(c, facteur=0.93):
    """Équivalent de filter: brightness(.93) (sous-totaux des colonnes teintées)."""
    c = couleur(c)
    return colors.Color(c.red * facteur, c.green * facteur, c.blue * facteur)


# =====================================================================================
# Polices : Arial TTF si disponible (mêmes métriques que la maquette), sinon Liberation
# Sans (métriques compatibles), sinon Helvetica intégrée (avec substitution de caractères).
# =====================================================================================
POLICE = {'n': 'Helvetica', 'b': 'Helvetica-Bold', 'i': 'Helvetica-Oblique', 'bi': 'Helvetica-BoldOblique'}
FAMILLE = 'Helvetica'
_POLICES = {'fait': False, 'ttf': False}

_CANDIDATS_POLICES = [
    # (normal, gras, italique, gras italique)
    ('arial.ttf', 'arialbd.ttf', 'ariali.ttf', 'arialbi.ttf'),
    ('LiberationSans-Regular.ttf', 'LiberationSans-Bold.ttf',
     'LiberationSans-Italic.ttf', 'LiberationSans-BoldItalic.ttf'),
]
_DOSSIERS_POLICES = [
    os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'),
    '/usr/share/fonts/truetype/liberation', '/usr/share/fonts/liberation-sans',
    '/usr/share/fonts/truetype/msttcorefonts', '/Library/Fonts', '/System/Library/Fonts/Supplemental',
]


def enregistrer_polices(dossiers=None):
    """Enregistre la famille « CP-Sans » (Arial ou Liberation Sans). Idempotent.

    Retourne True si une police TrueType a été trouvée, False si repli sur Helvetica.
    """
    global FAMILLE
    if _POLICES['fait']:
        return _POLICES['ttf']
    _POLICES['fait'] = True
    for dossier in list(dossiers or []) + _DOSSIERS_POLICES:
        for jeu in _CANDIDATS_POLICES:
            chemins = [os.path.join(dossier, f) for f in jeu]
            if not all(os.path.isfile(p) for p in chemins):
                continue
            noms = ('CP-Sans', 'CP-Sans-Gras', 'CP-Sans-Ital', 'CP-Sans-GrasItal')
            for nom, chemin in zip(noms, chemins):
                pdfmetrics.registerFont(TTFont(nom, chemin))
            pdfmetrics.registerFontFamily('CP-Sans', normal=noms[0], bold=noms[1],
                                          italic=noms[2], boldItalic=noms[3])
            POLICE.update(n=noms[0], b=noms[1], i=noms[2], bi=noms[3])
            FAMILLE = 'CP-Sans'
            _POLICES['ttf'] = True
            return True
    return False


# Caractères absents du codage WinAnsi des polices intégrées (repli Helvetica)
_SUBST_HELV = {'\u2212': '-', '\u2713': 'OK', '\u2717': 'X', '\u03c0': 'pi', '\u202f': ' ',
               '\u03a3': 'Somme', '\u2265': '>=', '\u2264': '<=', '\u2026': '...'}


def txt(s):
    """Rend une chaîne imprimable dans la police active (substitutions si Helvetica)."""
    s = '' if s is None else str(s)
    if not _POLICES['ttf']:
        for a, b in _SUBST_HELV.items():
            s = s.replace(a, b)
    return s


def largeur(s, corps, style='n', espacement=0.0):
    """Largeur d'une chaîne en points (espacement des lettres compris)."""
    s = txt(s)
    return stringWidth(s, POLICE[style], corps) + espacement * len(s)


def largeur_mm(s, corps, gras=True):
    """Équivalent de tw() de la maquette : largeur en mm."""
    return largeur(s, corps, 'b' if gras else 'n') / mm


# =====================================================================================
# Formats français
# =====================================================================================
def fmt_fr(v, dec=2):
    """1 462,31 (espace insécable) ; None -> « — »."""
    if v is None:
        return '\u2014'
    s = '{:,.{d}f}'.format(float(v), d=dec)
    return s.replace(',', '\u00a7').replace('.', ',').replace('\u00a7', '\u00a0')


def fmt_ent(v):
    return '\u2014' if v is None else str(v)


def fmt_txt(v):
    return '' if v is None else str(v)


# =====================================================================================
# 1. MOTIFS DES COUCHES
#    Définition = motif SVG de la maquette, en « unités motif » (1 unité = `unite` points).
#    - rapport (bandeaux, pastilles de matériau, barres) : unite = 0,75 pt (1 px CSS)
#    - coupe type (coupes_types.html, c-* = scale 0.3 dans un repère mm) : unite = 0,3 mm
# =====================================================================================
UNITE_RAPPORT = 0.75
UNITE_COUPE = 0.3 * mm

MOTIFS = {
    # lit de pose : sable serré
    'lit': {'periode': 3, 'fond': '#E2CC8E', 'disques': [(1.5, 1.5, .6, '#6E5A2A')]},
    # enrobage : sable, points en quinconce
    'enrobage': {'periode': 6, 'fond': '#F4EBCB',
                 'disques': [(1.5, 1.5, .55, '#A88A4A'), (4.5, 4.5, .55, '#A88A4A')]},
    # grave bitume : quadrillage diagonal
    'gb': {'periode': 5, 'fond': '#B4B4B4', 'croix': ('#6B6B6B', .55)},
    # enrobé : fond sombre, petits granulats clairs
    'enrobe': {'periode': 4, 'fond': '#3B3B3B', 'disques': [(1, 1, .45, '#8C8C8C')]},
    # remblai 0/31,5 : cailloux (cercles) + gravillons (points)
    'remblai': {'periode': 10, 'fond': '#EBD3A0',
                'cercles': ([(2.5, 2.5, 1.3), (7.4, 7, 1.6)], '#9C7A3C', .5),
                'disques': [(7.6, 2, .5, '#9C7A3C'), (2.2, 7.8, .45, '#9C7A3C')]},
    # terrain naturel : hachures « / » (motif 6 x 6 tourné de 45°)
    'tn': {'periode': 6, 'fond': '#FFFFFF', 'hachure': ('#A5A5A5', .7)},
    # panneau de blindage (acier) : gris foncé + fines hachures claires ; défini en mm papier
    # (c-blind : période 0,9 mm, trait 0,16 mm) -> à dessiner avec unite = 1 mm
    'blind': {'periode': .9, 'fond': '#4B5055', 'hachure': ('#9AA1A8', .16)},
}
# Numéros de couche (pastilles) -> motif ; 3 = conduite (couleur du réseau)
CODE_MOTIF = {1: 'lit', 2: 'enrobage', 4: 'gb', 5: 'enrobe', 6: 'remblai'}
LIB_COUCHE = {1: 'Lit de pose', 2: 'Enrobage', 3: 'Conduite', 4: 'Grave bitume', 5: 'Enrobé', 6: 'Remblai 0/31,5'}


def dessiner_motif(c, x, y, w, h, motif, unite=UNITE_RAPPORT, origine=None):
    """Remplit le rectangle (x, y, w, h) du canvas `c` avec un motif, découpé au rectangle.

    motif   : 'lit' | 'enrobage' | 'gb' | 'enrobe' | 'remblai' | 'tn' ou numéro de couche 1, 2, 4, 5, 6.
    unite   : taille en points d'une unité du motif SVG.
    origine : (x, y_haut) de la grille des tuiles ; par défaut le coin haut-gauche du rectangle.
              Donner la même origine à toutes les couches d'une coupe pour des motifs continus
              (comme patternUnits="userSpaceOnUse").
    """
    if w <= 0 or h <= 0:
        return
    m = MOTIFS[CODE_MOTIF.get(motif, motif)]
    ox, oy = origine if origine else (x, y + h)
    P = m['periode'] * unite
    c.saveState()
    p = c.beginPath()
    p.rect(x, y, w, h)
    c.clipPath(p, stroke=0, fill=0)
    c.setFillColor(couleur(m['fond']))
    c.rect(x, y, w, h, stroke=0, fill=1)

    # Repère du motif : u vers la droite, v vers le BAS (comme en SVG), depuis l'origine.
    umin, umax = x - ox, x + w - ox
    vmin, vmax = oy - (y + h), oy - y
    i0, i1 = int(math.floor(umin / P)) - 1, int(math.ceil(umax / P)) + 1
    j0, j1 = int(math.floor(vmin / P)) - 1, int(math.ceil(vmax / P)) + 1

    def pt(u, v):
        return ox + u, oy - v

    # disques pleins, regroupés par couleur (un seul chemin PDF par couleur)
    par_coul = {}
    for (cx, cy, r, col) in m.get('disques', []):
        par_coul.setdefault(col, []).append((cx, cy, r))
    for col, lst in par_coul.items():
        p = c.beginPath()
        for i in range(i0, i1):
            for j in range(j0, j1):
                for (cx, cy, r) in lst:
                    X, Y = pt(i * P + cx * unite, j * P + cy * unite)
                    p.circle(X, Y, r * unite)
        c.setFillColor(couleur(col))
        c.drawPath(p, stroke=0, fill=1)

    # cercles tracés (remblai)
    if 'cercles' in m:
        lst, col, ep = m['cercles']
        p = c.beginPath()
        for i in range(i0, i1):
            for j in range(j0, j1):
                for (cx, cy, r) in lst:
                    X, Y = pt(i * P + cx * unite, j * P + cy * unite)
                    p.circle(X, Y, r * unite)
        c.setStrokeColor(couleur(col))
        c.setLineWidth(ep * unite)
        c.drawPath(p, stroke=1, fill=0)

    # croisillons (grave bitume) : diagonales continues espacées d'une période
    if 'croix' in m:
        col, ep = m['croix']
        p = c.beginPath()
        for k in range(int(math.floor((vmin - umax) / P)) - 1, int(math.ceil((vmax - umin) / P)) + 2):
            # « \ » : v - u = k P
            p.moveTo(*pt(umin, umin + k * P))
            p.lineTo(*pt(umax, umax + k * P))
        for k in range(int(math.floor((umin + vmin) / P)) - 1, int(math.ceil((umax + vmax) / P)) + 2):
            # « / » : u + v = k P
            p.moveTo(*pt(umin, k * P - umin))
            p.lineTo(*pt(umax, k * P - umax))
        c.setStrokeColor(couleur(col))
        c.setLineWidth(ep * unite)
        c.drawPath(p, stroke=1, fill=0)

    # hachures du terrain naturel : traits « / » espacés de P perpendiculairement
    if 'hachure' in m:
        col, ep = m['hachure']
        pas = P * math.sqrt(2.0)                 # pas mesuré le long de u
        p = c.beginPath()
        for k in range(int(math.floor((umin + vmin) / pas)) - 1, int(math.ceil((umax + vmax) / pas)) + 2):
            p.moveTo(*pt(umin, k * pas - umin))
            p.lineTo(*pt(umax, k * pas - umax))
        c.setStrokeColor(couleur(col))
        c.setLineWidth(ep * unite)
        c.drawPath(p, stroke=1, fill=0)
    c.restoreState()


# =====================================================================================
# 2. PASTILLE, BANDEAU, ÉCHANTILLON, ÉTIQUETTE RÉSEAU (ntag)
# =====================================================================================
HAUT_CAPITALE = 0.716          # hauteur des capitales / chiffres d'Arial, en fraction du corps


def dessiner_pastille(c, cx, cy, n, coul=None, diametre=3.3 * mm, trait=.25 * mm, corps=5.6):
    """Pastille numérotée cerclée (.n de la maquette) centrée en (cx, cy).

    coul : couleur du cercle et du chiffre (pastille 3 = couleur du réseau) ; défaut #222 / #111.
    Coupe type : diametre = 4,6 mm, trait = 0,22 mm, corps = 7,1 pt.
    """
    r = (diametre - trait) / 2.0
    c.saveState()
    c.setFillColor(colors.white)
    c.setStrokeColor(couleur(coul or '#222222'))
    c.setLineWidth(trait)
    c.circle(cx, cy, r, stroke=1, fill=1)
    c.setFillColor(couleur(coul or '#111111'))
    c.setFont(POLICE['b'], corps)
    c.drawCentredString(cx, cy - corps * HAUT_CAPITALE / 2.0, txt(n))
    c.restoreState()


def dessiner_bandeau(c, x, y, w, h, code, coul=None, unite=UNITE_RAPPORT):
    """Bandeau d'en-tête de colonne / échantillon de matériau.

    code : 1, 2, 4, 5, 6 -> motif ; 3 -> couleur du réseau (tricolore EU/EP/AEP si coul=None) ;
           'sb' -> moitié lit de pose / moitié enrobage (sable) ; chaîne '#RRGGBB' -> aplat.
    """
    if code == 3:
        if coul:
            c.saveState()
            c.setFillColor(couleur(coul))
            c.rect(x, y, w, h, stroke=0, fill=1)
            c.restoreState()
        else:
            c.saveState()
            for k, cc in enumerate((COUL_RESEAU['EU'], COUL_RESEAU['EP'], COUL_RESEAU['AEP'])):
                c.setFillColor(couleur(cc))
                c.rect(x + k * w / 3.0, y, w / 3.0 + (0.2 if k < 2 else 0), h, stroke=0, fill=1)
            c.restoreState()
    elif code == 'sb':
        dessiner_motif(c, x, y, w / 2.0, h, 'lit', unite)
        dessiner_motif(c, x + w / 2.0, y, w / 2.0, h, 'enrobage', unite)
    elif isinstance(code, str) and code.startswith('#'):
        c.saveState()
        c.setFillColor(couleur(code))
        c.rect(x, y, w, h, stroke=0, fill=1)
        c.restoreState()
    else:
        dessiner_motif(c, x, y, w, h, code, unite)


def dessiner_echantillon(c, x, y, cote, code, coul=None, unite=UNITE_RAPPORT):
    """Petit carré de matériau (svg.sw de la maquette) : bandeau + contour #444."""
    dessiner_bandeau(c, x, y, cote, cote, code, coul, unite)
    c.saveState()
    c.setStrokeColor(couleur('#444444'))
    c.setLineWidth(0.5)
    c.rect(x, y, cote, cote, stroke=1, fill=0)
    c.restoreState()


NTAG_CORPS = 6.5
NTAG_PAD_X = 1.2 * mm
NTAG_PAD_Y = .2 * mm


def taille_ntag(code, corps=NTAG_CORPS):
    """(largeur, hauteur) de l'étiquette réseau, sans la marge droite."""
    return (largeur(code, corps, 'b', .1 * mm) + 2 * NTAG_PAD_X,
            corps * 1.15 + 2 * NTAG_PAD_Y)


def dessiner_ntag(c, x, y, code, coul=None, corps=NTAG_CORPS):
    """Étiquette réseau (fond couleur, texte blanc gras) ; (x, y) = coin bas-gauche.

    coul par défaut : couleur d'identité du réseau (EU rouge, EP bleu, AEP turquoise).
    Retourne la largeur dessinée.
    """
    w, h = taille_ntag(code, corps)
    c.saveState()
    c.setFillColor(couleur(coul or COUL_RESEAU.get(code, COUL_ABSENT)))
    c.rect(x, y, w, h, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont(POLICE['b'], corps)
    c.drawString(x + NTAG_PAD_X, y + (h - corps * HAUT_CAPITALE) / 2.0, txt(code), charSpace=.1 * mm)
    c.restoreState()
    return w

