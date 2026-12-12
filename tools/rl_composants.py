# -*- coding: utf-8 -*-
"""
rl_composants.py — Briques ReportLab communes aux PDF de CanaPlan
==================================================================

Reproduit en vectoriel le langage graphique des maquettes HTML validées
(« proposition_C2.html » : rapport de cubature ; « coupes_types.html » : planche coupe type) :

  1. Motifs des couches (lit de pose, enrobage, remblai 0/31,5, grave bitume, enrobé,
     terrain naturel hachuré) : dessiner_motif() remplit un rectangle avec découpe (clipping).
  2. Pastille numérotée cerclée, bandeau d'en-tête (motif ou couleur), étiquette réseau « ntag ».
  3. EnteteVerticale : cellule d'en-tête à titre vertical (lecture de bas en haut), unité
     horizontale dessous, bandeau motif + pastille en haut.
  4. calculer_colonnes() : largeurs de colonnes mesurées (stringWidth + 2,2 mm) et choix
     titre vertical / horizontal — même règle que layoutCols() de la maquette.
  5. TitreSection, en-têtes de page (complet / réduit), pied de page, CanvasNumerote
     (« Page n / N » en deux passes).
  6. Tableau de détail (lignes de catégorie, sous-totaux, total, zébrage optionnel) et
     TableauPagine : découpe ligne à ligne, en-têtes répétés, titre « suite », rappel de catégorie.

Aucune dépendance QGIS, aucun chemin absolu : le module se copie tel quel dans le plugin.
Unités : points PDF (1 pt = 1/72 in) ; les cotes de la maquette sont converties avec `mm`.
"""

import math
import os

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import Flowable, Paragraph, Table, TableStyle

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
               '\u03a3': 'Somme'}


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


# =====================================================================================
# Ligne composée : texte + pastilles + échantillons + étiquettes, sur une même ligne
# (remplace le HTML « inline » : Paragraph ne sait pas insérer ces petits dessins)
# =====================================================================================
def T(texte, style='n', corps=8.0, coul=ANTHRACITE, espacement=0.0):
    """Élément texte d'une Ligne. style : 'n' | 'b' | 'i' | 'bi'."""
    return ('t', texte, style, corps, coul, espacement)


def N(n, coul=None, diametre=3.3 * mm):
    """Élément pastille d'une Ligne."""
    return ('n', n, coul, diametre)


def SW(code, coul=None, cote=4.2 * mm):
    """Élément échantillon de matériau d'une Ligne."""
    return ('sw', code, coul, cote)


def TAG(code, coul=None):
    """Élément étiquette réseau d'une Ligne (suivie d'une marge de 1 mm)."""
    return ('tag', code, coul)


def ESP(e):
    """Espace horizontal (en points)."""
    return ('esp', e)


class Ligne(Flowable):
    """Une ligne d'éléments alignés sur l'axe médian (vertical-align: middle de la maquette).

    elements : liste de T(), N(), SW(), TAG(), ESP().
    hauteur  : hauteur imposée (points) ; défaut = plus grand élément.
    """

    def __init__(self, elements, hauteur=None, align='LEFT'):
        Flowable.__init__(self)
        self.elements = elements
        self.hauteur = hauteur
        self.hAlign = align

    def _largeur_el(self, e):
        k = e[0]
        if k == 't':
            return largeur(e[1], e[3], e[2], e[5])
        if k == 'n':
            return e[3]
        if k == 'sw':
            return e[3]
        if k == 'tag':
            return taille_ntag(e[1])[0] + 1 * mm
        return e[1]

    def _hauteur_el(self, e):
        k = e[0]
        if k == 't':
            return e[3] * 1.15
        if k in ('n', 'sw'):
            return e[3]
        if k == 'tag':
            return taille_ntag(e[1])[1]
        return 0

    def wrap(self, aW, aH):
        self.width = sum(self._largeur_el(e) for e in self.elements)
        self.height = self.hauteur or max([self._hauteur_el(e) for e in self.elements] + [1])
        return self.width, self.height

    def draw(self):
        c = self.canv
        ym = self.height / 2.0                       # axe médian
        x = 0.0
        for e in self.elements:
            k = e[0]
            if k == 't':
                _, s, st, corps, coul, esp = e
                c.setFillColor(couleur(coul))
                c.setFont(POLICE[st], corps)
                c.drawString(x, ym - corps * HAUT_CAPITALE / 2.0, txt(s), charSpace=esp)
            elif k == 'n':
                d = e[3]
                dessiner_pastille(c, x + d / 2.0, ym, e[1], e[2], d, corps=5.6 * d / (3.3 * mm))
            elif k == 'sw':
                d = e[3]
                dessiner_echantillon(c, x, ym - d / 2.0, d, e[1], e[2])
            elif k == 'tag':
                h = taille_ntag(e[1])[1]
                dessiner_ntag(c, x, ym - h / 2.0, e[1], e[2])
            x += self._largeur_el(e)


# =====================================================================================
# 3. CELLULE D'EN-TÊTE À TITRE VERTICAL
# =====================================================================================
CORPS_TITRE_COL = 7.0          # titres de colonnes (gras)
CORPS_UNITE = 6.2              # unités « (m³) » (normal, #555)


class EnteteVerticale(Flowable):
    """Cellule d'en-tête : titre pivoté de 90° (lu de bas en haut), unité horizontale dessous,
    bandeau (motif / couleur) de 3 mm en haut et pastille au pied du titre (colonnes de
    décomposition du déblai, th.dc de la maquette).

    Placer dans une cellule de Table SANS marge interne (padding 0) : le bandeau touche le haut
    et les bords ; la hauteur du flowable = hauteur de la ligne d'en-tête (hv).

    pastille : None, 1..6 ou 'sb' (pastilles 1 + 2) ; bandeau : None ou code (voir dessiner_bandeau).
    """

    def __init__(self, titre, unite=None, hauteur=20 * mm, pastille=None, bandeau=None,
                 coul_reseau=None, coul_texte=ANTHRACITE, coul_unite='#555555'):
        Flowable.__init__(self)
        self.titre, self.unite, self.hauteur = titre, unite, hauteur
        self.pastille, self.bandeau, self.coul_reseau = pastille, bandeau, coul_reseau
        self.coul_texte, self.coul_unite = coul_texte, coul_unite

    def wrap(self, aW, aH):
        self.width, self.height = aW, self.hauteur
        return aW, self.hauteur

    def draw(self):
        c = self.canv
        w, h = self.width, self.height
        cx = w / 2.0
        if self.bandeau is not None:
            dessiner_bandeau(c, 0, h - 3 * mm, w, 3 * mm, self.bandeau, self.coul_reseau)
        # unité : ligne de 6,2 pt (interligne 1,1) au pied ; dc : collée en bas, sinon 0,8 mm de marge
        bas = 0.0 if self.bandeau is not None else .8 * mm
        y = bas
        if self.unite:
            c.setFillColor(couleur(self.coul_unite))
            c.setFont(POLICE['n'], CORPS_UNITE)
            c.drawCentredString(cx, y + .45 * mm, txt(self.unite))
            y += CORPS_UNITE * 1.1 + .4 * mm
        if self.bandeau is not None:
            y += .8 * mm                                 # marge basse du titre (th.dc .vt)
        else:
            y += 0.0 if self.unite else 0.0
        # titre pivoté : repère tourné, x' = vers le haut, y' = vers la gauche
        c.saveState()
        corps = CORPS_TITRE_COL
        c.translate(cx + corps * 0.36, y)
        c.rotate(90)
        xx = 0.0
        ym = corps * 0.36                                # axe médian du texte dans le repère tourné
        if self.pastille is not None:
            nums = (1, 2) if self.pastille == 'sb' else (self.pastille,)
            for n in nums:
                coul = self.coul_reseau if (n == 3 and self.coul_reseau) else None
                dessiner_pastille(c, xx + 1.65 * mm, ym, n, coul)
                xx += 3.3 * mm
            xx += largeur(' ', corps, 'b')
        c.setFillColor(couleur(self.coul_texte))
        c.setFont(POLICE['b'], corps)
        c.drawString(xx, 0, txt(self.titre))
        c.restoreState()


# =====================================================================================
# 4. LARGEURS DE COLONNES ET CHOIX VERTICAL / HORIZONTAL (layoutCols de la maquette)
# =====================================================================================
def calculer_colonnes(cols, lignes, corps_corps):
    """Calcule pour chaque colonne c['w'] (mm) et c['vert'] (titre vertical) ; retourne hv (mm),
    hauteur de la ligne d'en-tête (= plus long titre vertical).

    cols  : liste de dict {k, t (titre), u (unité), f (format), short (titre toujours horizontal),
            flex (absorbe le reste de la largeur), dc (n° de couche ou 'sb'), g (groupe)}.
    lignes: liste de dict de données (toutes les lignes, sous-totaux et total compris).
    Règle : largeur = plus grand contenu (police réelle, gras) + 2,2 mm ; titre vertical si
    « titre + unité » est plus large que le contenu + 1,2 mm ; colonnes dc toujours verticales.
    """
    hv = 8.0
    for c in cols:
        f = c.get('f') or fmt_fr
        w = 0.0
        for d in lignes:
            v = d.get(c['k'])
            if v is None or isinstance(v, (dict, list, tuple, Flowable)):
                continue
            w = max(w, largeur_mm(f(v), corps_corps, True))
        t, u = c['t'], c.get('u')
        head = largeur_mm(t, CORPS_TITRE_COL, True) + (largeur_mm(' ' + u, CORPS_UNITE, False) if u else 0)
        head_v = largeur_mm(t, CORPS_TITRE_COL, True)
        if c.get('short'):
            c['vert'] = False
            w = max(w, largeur_mm(t, CORPS_TITRE_COL, True), largeur_mm(u, CORPS_UNITE, False) if u else 0)
        else:
            c['vert'] = True if c.get('dc') else head > w + 1.2
            w = max(w, largeur_mm('0,00', corps_corps, True))   # colonne vide : un petit nombre
        if c['vert'] and u:
            w = max(w, largeur_mm(u, CORPS_UNITE, False))
        c['w'] = round(w + 2.2, 2)
        if c['vert']:
            hv = max(hv, head_v + ((3.8 + 3) if c.get('dc') else 0) + 2.4 + (3 if u else 0))
    return math.ceil(hv)


def largeurs_points(cols, largeur_dispo):
    """colWidths (points) : colonnes fixes = c['w'] mm, colonnes flex = reste partagé."""
    fixe = sum(c['w'] * mm for c in cols if not c.get('flex'))
    nflex = sum(1 for c in cols if c.get('flex')) or 1
    reste = max(largeur_dispo - fixe, 5 * mm) / nflex
    return [reste if c.get('flex') else c['w'] * mm for c in cols]


# =====================================================================================
# 5. TITRES DE SECTION, EN-TÊTE ET PIED DE PAGE, NUMÉROTATION « Page n / N »
# =====================================================================================
class TitreSection(Flowable):
    """Titre de section (style variante 1) : numéro + titre en capitales espacées, filet de la
    couleur sous toute la largeur, texte « aside » gris aligné à droite.

    niveau 1 : 9,5 pt, filet 0,35 mm ; niveau 2 : 8 pt, filet 0,2 mm.
    """

    def __init__(self, num, titre, aside='', coul=ANTHRACITE, niveau=1):
        Flowable.__init__(self)
        self.num, self.titre, self.aside = str(num), titre, aside or ''
        self.coul = coul
        self.niveau = niveau
        if niveau == 1:
            self.corps, self.filet, self.min_num = 9.5, .35 * mm, 6 * mm
            self.spaceBefore, self.spaceAfter = 3.4 * mm, 1.6 * mm
        else:
            self.corps, self.filet, self.min_num = 8.0, .2 * mm, 7 * mm
            self.spaceBefore, self.spaceAfter = 2.4 * mm, 1.4 * mm

    def wrap(self, aW, aH):
        self.width = aW
        self.height = self.corps * 1.15 + .8 * mm + self.filet
        return aW, self.height

    def draw(self):
        c = self.canv
        corps, esp = self.corps, 0.08 * self.corps
        base = self.filet + .8 * mm + corps * 0.215 + (corps * 1.15 - corps * 1.117) / 2.0
        c.setFillColor(couleur(self.coul))
        c.setFont(POLICE['b'], corps)
        num = txt(self.num).upper()
        c.drawString(0, base, num, charSpace=esp)
        x_t = max(self.min_num, largeur(num, corps, 'b', esp)) + 2.5 * mm
        titre = txt(self.titre).upper()
        c.drawString(x_t, base, titre, charSpace=esp)
        fin_titre = x_t + largeur(titre, corps, 'b', esp)
        if self.aside:
            a, ca = txt(self.aside), 6.8
            dispo = self.width - fin_titre - 3 * mm
            while ca > 5.0 and largeur(a, ca) > dispo:          # réduit le corps si collision
                ca -= 0.2
            while len(a) > 4 and largeur(a, ca) > dispo:         # dernier recours : tronque
                a = a[:-2] + '\u2026'
            c.setFillColor(couleur('#555555'))
            c.setFont(POLICE['n'], ca)
            c.drawRightString(self.width, base, a)
        c.setStrokeColor(couleur(self.coul))
        c.setLineWidth(self.filet)
        c.line(0, self.filet / 2.0, self.width, self.filet / 2.0)


def dessiner_regle(c, x, y, w, coul=None, ep=.9 * mm):
    """Filet épais sous l'en-tête : couleur du réseau ou tricolore EU/EP/AEP (coul=None)."""
    dessiner_bandeau(c, x, y, w, ep, 3, coul)


def _dessiner_logo(c, logo, x, y_centre, hauteur):
    """Logo (chemin ou ImageReader) de hauteur donnée, centré verticalement ; retourne sa largeur."""
    if not logo:
        return 0.0
    img = logo if isinstance(logo, ImageReader) else ImageReader(logo)
    iw, ih = img.getSize()
    lw = hauteur * iw / float(ih)
    c.drawImage(img, x, y_centre - hauteur / 2.0, lw, hauteur, mask='auto')
    return lw


def dessiner_entete_complet(c, page_w, page_h, logo, kicker, demo, titre, projet, cartouche,
                            regle=None, marge_x=12 * mm, marge_haut=8 * mm, titre_rz=None):
    """En-tête de la page 1 : logo 13 mm | kicker + grand titre + « Projet … » | cartouche.

    cartouche : liste de (libellé, valeur) ; valeur = texte ou liste de codes réseau
                (['EU', 'EP']) dessinés en étiquettes ; ou ('tag', code, texte).
    titre_rz  : (texte, couleur) ajouté au titre dans la couleur du réseau (planche coupe type).
    regle     : couleur du filet (None = tricolore).
    Retourne l'ordonnée du bas du filet (haut de la zone de contenu).
    """
    x0, x1 = marge_x, page_w - marge_x
    # --- cartouche (à droite) : th 17 mm gris clair, td gras, bordures 0,25 mm #9A9A9A
    corps, pad_x, pad_y = 7.5, 2.2 * mm, .9 * mm
    hl = corps * 1.15 + 2 * pad_y + .25 * mm
    w_th = 17 * mm
    w_td = 32 * mm
    for _lib, val in cartouche:
        if isinstance(val, str):
            w_td = max(w_td, largeur(val, corps, 'b') + 2 * pad_x)
        elif isinstance(val, tuple):
            w_td = max(w_td, taille_ntag(val[1])[0] + 1 * mm + largeur(val[2], corps, 'b') + 2 * pad_x)
        else:
            w_td = max(w_td, sum(taille_ntag(k)[0] + 1 * mm for k in val) + 2 * pad_x)
    h_cart = hl * len(cartouche)
    h_tete = max(13 * mm, h_cart, 14.6 * mm)
    y_haut = page_h - marge_haut
    y_c = y_haut - h_tete / 2.0
    xc = x1 - w_th - w_td
    yc_top = y_c + h_cart / 2.0
    c.saveState()
    c.setLineWidth(.25 * mm)
    c.setStrokeColor(couleur('#9A9A9A'))
    for k, (lib, val) in enumerate(cartouche):
        yy = yc_top - (k + 1) * hl
        c.setFillColor(couleur('#EFEFEF'))
        c.rect(xc, yy, w_th, hl, stroke=1, fill=1)
        c.rect(xc + w_th, yy, w_td, hl, stroke=1, fill=0)
        yb = yy + (hl - corps * HAUT_CAPITALE) / 2.0
        c.setFillColor(couleur('#555555'))
        c.setFont(POLICE['n'], corps)
        c.drawString(xc + pad_x, yb, txt(lib))
        c.setFillColor(couleur(ANTHRACITE))
        c.setFont(POLICE['b'], corps)
        if isinstance(val, str):
            c.drawString(xc + w_th + pad_x, yb, txt(val))
        else:
            codes = [val[1]] if isinstance(val, tuple) else val
            xx = xc + w_th + pad_x
            for code in codes:
                th = taille_ntag(code)[1]
                xx += dessiner_ntag(c, xx, yy + (hl - th) / 2.0, code) + 1 * mm
            if isinstance(val, tuple):
                c.setFillColor(couleur(ANTHRACITE))
                c.setFont(POLICE['b'], corps)
                c.drawString(xx, yb, txt(val[2]))
    # --- logo + bloc titre
    lw = _dessiner_logo(c, logo, x0, y_c, 13 * mm)
    xt = x0 + lw + 6 * mm
    c.setStrokeColor(couleur('#BDBDBD'))
    c.setLineWidth(.3 * mm)
    c.line(xt, y_haut, xt, y_haut - h_tete)
    xt += 5 * mm
    # trois lignes : kicker 7 pt, titre 17 pt, projet 9,5 pt — centrées verticalement
    hauteur_bloc = 7 * 1.15 + .6 * mm + 17 * 1.15 + .4 * mm + 9.5 * 1.15
    y = y_c + hauteur_bloc / 2.0
    y -= 7 * 1.15
    c.setFillColor(couleur('#6A6A6A'))
    c.setFont(POLICE['n'], 7)
    k = txt(kicker).upper()
    c.drawString(xt, y + 1.6, k, charSpace=.4 * mm)
    if demo:
        c.setFillColor(couleur('#8A8A8A'))
        c.setFont(POLICE['i'], 6.4)
        c.drawString(xt + largeur(k, 7, 'n', .4 * mm) + 2 * mm, y + 1.6, txt(demo))
    y -= .6 * mm + 17 * 1.15
    c.setFillColor(couleur(ANTHRACITE))
    c.setFont(POLICE['b'], 17)
    c.drawString(xt, y + 3.9, txt(titre), charSpace=.1 * mm)
    if titre_rz:
        c.setFillColor(couleur(titre_rz[1]))
        c.drawString(xt + largeur(titre, 17, 'b', .1 * mm), y + 3.9, txt(titre_rz[0]), charSpace=.1 * mm)
    y -= .4 * mm + 9.5 * 1.15
    # ligne « Projet … » : texte (nom en gras) ou liste de segments (texte, style)
    segs = [('Projet ', 'n'), (projet, 'b')] if isinstance(projet, str) else projet
    xx = xt
    for s, st in segs:
        c.setFillColor(couleur('#333333'))
        c.setFont(POLICE[st], 9.5)
        c.drawString(xx, y + 2.2, txt(s))
        xx += largeur(s, 9.5, st)
    # --- filet
    y_regle = y_haut - h_tete - 2.6 * mm - .9 * mm
    dessiner_regle(c, x0, y_regle, x1 - x0, regle)
    c.restoreState()
    return y_regle


def dessiner_entete_reduit(c, page_w, page_h, logo, titre, meta1, meta2='', regle=None,
                           marge_x=12 * mm, marge_haut=8 * mm):
    """En-tête des pages suivantes : logo 8,5 mm | titre 12 pt | méta à droite (2 lignes).

    meta1 : liste de (texte, style) pour la 1re ligne, ex. [('Projet ', 'n'), ('les_GRivats', 'b')] ;
    meta2 : 2e ligne en italique gris (« Données de démonstration (fictives) »).
    Retourne l'ordonnée du bas du filet.
    """
    x0, x1 = marge_x, page_w - marge_x
    h_tete = 8.5 * mm
    y_haut = page_h - marge_haut
    y_c = y_haut - h_tete / 2.0
    c.saveState()
    lw = _dessiner_logo(c, logo, x0, y_c, 8.5 * mm)
    xt = x0 + lw + 6 * mm
    c.setStrokeColor(couleur('#BDBDBD'))
    c.setLineWidth(.3 * mm)
    c.line(xt, y_haut, xt, y_haut - h_tete)
    c.setFillColor(couleur(ANTHRACITE))
    c.setFont(POLICE['b'], 12)
    c.drawString(xt + 4 * mm, y_c - 12 * HAUT_CAPITALE / 2.0, txt(titre), charSpace=.1 * mm)
    # méta : 7,5 pt, interligne 1,45, alignée à droite
    il = 7.5 * 1.45
    yb1 = y_c + il / 2.0 - 7.5 * HAUT_CAPITALE / 2.0
    tot = sum(largeur(s, 7.5, st) for s, st in meta1)
    xx = x1 - tot
    for s, st in meta1:
        c.setFillColor(couleur('#333333'))
        c.setFont(POLICE[st], 7.5)
        c.drawString(xx, yb1, txt(s))
        xx += largeur(s, 7.5, st)
    if meta2:
        c.setFillColor(couleur('#8A8A8A'))
        c.setFont(POLICE['i'], 7.5)
        c.drawRightString(x1, yb1 - il, txt(meta2))
    y_regle = y_haut - h_tete - 2.6 * mm - .9 * mm
    dessiner_regle(c, x0, y_regle, x1 - x0, regle)
    c.restoreState()
    return y_regle


def haut_contenu_complet(page_h, nb_lignes_cartouche=3, marge_haut=8 * mm):
    """Ordonnée du haut de la zone de contenu sous dessiner_entete_complet()."""
    h_cart = (7.5 * 1.15 + 1.8 * mm + .25 * mm) * nb_lignes_cartouche
    return page_h - marge_haut - max(13 * mm, h_cart, 14.6 * mm) - 2.6 * mm - .9 * mm


def haut_contenu_reduit(page_h, marge_haut=8 * mm):
    """Ordonnée du haut de la zone de contenu sous dessiner_entete_reduit()."""
    return page_h - marge_haut - 8.5 * mm - 2.6 * mm - .9 * mm


def bas_contenu(marge_bas=6.5 * mm):
    """Ordonnée du bas de la zone de contenu au-dessus de dessiner_pied() (marge 1,4 mm)."""
    return marge_bas + 7.4 * 1.15 + 1.5 * mm + 1.4 * mm


def dessiner_pied(c, page_w, gauche_suffixe, centre, centre_italique='', marge_x=12 * mm,
                  marge_bas=6.5 * mm, gabarit_numero='Page 99 / 99'):
    """Pied de page : « DOCUMENT INDICATIF — … » | texte central | « Page n / N ».

    Le numéro est seulement réservé ici : CanvasNumerote l'écrit à la fin (total N connu).
    Retourne l'ordonnée du filet supérieur (bas de la zone de contenu = cette valeur + 1,4 mm).
    """
    x0, x1 = marge_x, page_w - marge_x
    hl = 7.4 * 1.15
    yb = marge_bas + (hl - 6.5 * HAUT_CAPITALE) / 2.0          # ligne de base commune
    y_filet = marge_bas + hl + 1.5 * mm
    c.saveState()
    c.setStrokeColor(couleur(ANTHRACITE))
    c.setLineWidth(.25 * mm)
    c.line(x0, y_filet, x1, y_filet)
    # gauche
    ind = 'DOCUMENT INDICATIF'
    c.setFillColor(couleur(ANTHRACITE))
    c.setFont(POLICE['b'], 6.5)
    c.drawString(x0, yb, ind, charSpace=.2 * mm)
    wl = largeur(ind, 6.5, 'b', .2 * mm)
    c.setFillColor(couleur('#444444'))
    c.setFont(POLICE['n'], 6.5)
    c.drawString(x0 + wl, yb, txt(gauche_suffixe))
    wl += largeur(gauche_suffixe, 6.5)
    # droite (réservée) et centre réparti comme justify-content: space-between
    wr = largeur(gabarit_numero, 7.4, 'b')
    wc = largeur(centre, 6.5) + largeur(centre_italique, 6.5, 'i')
    xc = x0 + wl + (x1 - x0 - wl - wr - wc) / 2.0
    c.drawString(xc, yb, txt(centre))
    if centre_italique:
        c.setFillColor(couleur('#8A8A8A'))
        c.setFont(POLICE['i'], 6.5)
        c.drawString(xc + largeur(centre, 6.5), yb, txt(centre_italique))
    c.restoreState()
    # mémorise la position du numéro pour CanvasNumerote (copiée avec l'état de la page)
    c._cp_numero = {'x': x1, 'y': yb, 'corps': 7.4, 'align': 'droite', 'coul': ANTHRACITE,
                    'fmt': 'Page %d / %d'}
    return y_filet


def dessiner_cartouche_coupe(c, page_w, projet, objet, objet_rz, echelle, date, indice,
                             demo='', bas_droite='', marge_x=12 * mm, marge_bas=6 * mm):
    """Cartouche de pied de la planche « coupe type » (table.ct de coupes_types.html) :
    Projet | Objet | Échelle | Date | Indice | Page (case noire, « n / N » via CanvasNumerote),
    puis ligne « DOCUMENT INDICATIF — … » (rouge #C00000) / démo / bas_droite.

    objet + objet_rz : objet_rz = (texte, couleur, suite) -> « Coupe type de tranchée — » + « Réseau EU » en
    couleur + « · PVC Ø200 ».  Retourne l'ordonnée du haut du cartouche (bas du contenu = + 2 mm).
    """
    x0, x1 = marge_x, page_w - marge_x
    # ligne du bas
    hb = 6.4 * 1.15
    yb = marge_bas + (hb - 6.4 * HAUT_CAPITALE) / 2.0
    c.saveState()
    ind = 'DOCUMENT INDICATIF'
    c.setFillColor(couleur('#C00000'))
    c.setFont(POLICE['b'], 6.4)
    c.drawString(x0, yb, ind, charSpace=.2 * mm)
    c.setFillColor(couleur('#444444'))
    c.setFont(POLICE['n'], 6.4)
    c.drawString(x0 + largeur(ind, 6.4, 'b', .2 * mm), yb, " — résultats à vérifier par l'utilisateur")
    c.drawRightString(x1, yb, txt(bas_droite))
    if demo:
        c.setFillColor(couleur('#777777'))
        c.setFont(POLICE['i'], 6.4)
        c.drawCentredString((x0 + x1) / 2.0, yb, txt(demo))
    # cartouche : 6 cases
    h = 5.6 * 1.15 + 7.8 * 1.15 + 1.6 * mm
    y = marge_bas + hb + .9 * mm
    larg = [42 * mm, None, 27 * mm, 25 * mm, 14 * mm, 21 * mm]
    larg[1] = (x1 - x0) - sum(w for w in larg if w)
    cases = [('Projet', [(projet, 'b', ANTHRACITE)]),
             ('Objet', [(objet, 'b', ANTHRACITE)] + ([(objet_rz[0], 'b', objet_rz[1]), (objet_rz[2], 'b', ANTHRACITE)]
                                                    if objet_rz else [])),
             ('Échelle', [('1:%s' % echelle, 'b', ANTHRACITE), (' (A4)', 'n', '#666666')]),
             ('Date', [(date, 'b', ANTHRACITE)]), ('Indice', [(indice, 'b', ANTHRACITE)]), ('Page', [])]
    x = x0
    c.setLineWidth(.3 * mm)
    c.setStrokeColor(couleur(ANTHRACITE))
    for k, (lib, segs) in enumerate(cases):
        w = larg[k]
        page = lib == 'Page'
        c.setFillColor(couleur(ANTHRACITE) if page else colors.white)
        c.rect(x, y, w, h, stroke=1, fill=1)
        ytop = y + h - .7 * mm
        c.setFillColor(couleur('#CCCCCC' if page else '#666666'))
        c.setFont(POLICE['n'], 5.6)
        lib_u = lib.upper()
        if page:
            c.drawCentredString(x + w / 2.0, ytop - 5.6 * .9, lib_u, charSpace=.2 * mm)
            c._cp_numero = {'x': x + w / 2.0, 'y': ytop - 5.6 * 1.15 - 7.8 * .9, 'corps': 7.8,
                            'align': 'centre', 'coul': '#FFFFFF', 'fmt': '%d / %d'}
        else:
            c.drawString(x + 2 * mm, ytop - 5.6 * .9, lib_u, charSpace=.2 * mm)
            xx = x + 2 * mm
            for s, st, col in segs:
                corps = 7.8 if st == 'b' else 7.4
                c.setFillColor(couleur(col))
                c.setFont(POLICE[st], corps)
                c.drawString(xx, ytop - 5.6 * 1.15 - 7.8 * .9, txt(s))
                xx += largeur(s, corps, st)
        x += w
    c.restoreState()
    return y + h


class CanvasNumerote(rl_canvas.Canvas):
    """Canvas à deux passes : mémorise chaque page, puis écrit « Page n / N » à l'enregistrement.

    Utilisation : doc.build(story, canvasmaker=CanvasNumerote). La position et le format sont
    fournis par dessiner_pied() ou dessiner_cartouche_coupe() (attribut _cp_numero) ; sans
    pied, rien n'est écrit sur la page.
    """

    def __init__(self, *args, **kwargs):
        rl_canvas.Canvas.__init__(self, *args, **kwargs)
        self._pages_memo = []
        self._cp_numero = None

    def showPage(self):
        self._pages_memo.append(dict(self.__dict__))
        self._startPage()
        self._cp_numero = None

    def save(self):
        total = len(self._pages_memo)
        for etat in self._pages_memo:
            self.__dict__.update(etat)
            pos = etat.get('_cp_numero')
            if pos:
                texte = pos['fmt'] % (self._pageNumber, total)
                self.saveState()
                self.setFillColor(couleur(pos['coul']))
                self.setFont(POLICE['b'], pos['corps'])
                if pos['align'] == 'centre':
                    self.drawCentredString(pos['x'], pos['y'], texte)
                else:
                    self.drawRightString(pos['x'], pos['y'], texte)
                self.restoreState()
            rl_canvas.Canvas.showPage(self)
        rl_canvas.Canvas.save(self)


# =====================================================================================
# 7. COUPE TYPE DE TRANCHÉE (coupes_types.html) : couches, TN, blindage, conduite, repères
#    Repère « papier » : longueurs réelles en mm divisées par l'échelle (1:15 -> 1 m = 66,7 mm).
# =====================================================================================
def dessiner_tranchee(c, x0, y_tn, larg_reel, ep, d_reel, coul, echelle=15, blindage=None,
                      origine_motifs=None, unite=UNITE_COUPE):
    """Dessine la tranchée (sans cotes) ; (x0, y_tn) = paroi gauche au niveau du terrain naturel.

    larg_reel : largeur de tranchée (mm réels) ; ep = {'es', 'gb', 'remb', 'enr', 'lit'} (mm réels) ;
    d_reel : diamètre de la conduite (mm) ; blindage : mm par côté (None -> 100 si prof. >= 1,30 m).
    origine_motifs : origine commune des motifs (défaut : coin haut-gauche du TN gauche).
    Retourne la géométrie (points PDF) utile aux cotes et aux repères.
    """
    f = lambda v: v / float(echelle) * mm        # mm réels -> points papier
    prof = ep['es'] + ep['gb'] + ep['remb'] + ep['enr'] + ep['lit']
    bl = blindage if blindage is not None else (100 if prof >= 1300 else 0)
    W = f(larg_reel)
    x1 = x0 + W
    D = lambda dep: y_tn - f(dep)                # profondeur réelle -> ordonnée
    dEs = ep['es']
    dGb = dEs + ep['gb']
    dRe = dGb + ep['remb']
    dEn = dRe + ep['enr']
    dLi = dEn + ep['lit']
    yF = D(dLi)
    xg = x0 - 25 * mm
    org = origine_motifs or (xg, y_tn)
    c.saveState()
    # terrain naturel de part et d'autre (jusqu'à 5 mm sous le fond de fouille)
    dessiner_motif(c, xg, yF - 5 * mm, x0 - xg, y_tn - yF + 5 * mm, 'tn', unite, org)
    dessiner_motif(c, x1, yF - 5 * mm, 7 * mm, y_tn - yF + 5 * mm, 'tn', unite, org)
    # couches (même origine de motif : continuité comme userSpaceOnUse)
    for a, b, m in ((0, dEs, 'enrobe'), (dEs, dGb, 'gb'), (dGb, dRe, 'remblai'), (dRe, dEn, 'enrobage'),
                    (dEn, dLi, 'lit')):
        dessiner_motif(c, x0, D(b), W, D(a) - D(b), m, unite, org)
    c.setStrokeColor(couleur('#555555'))
    c.setLineWidth(.15 * mm)
    for d in (dEs, dGb, dRe, dEn):
        c.line(x0, D(d), x1, D(d))
    # génératrice supérieure (repère enrobage = 0,15 m au-dessus)
    y_gen = D(dRe + 150)
    c.setStrokeColor(couleur('#7A6230'))
    c.setDash(.7 * mm, .5 * mm)
    c.line(x0 + 1.5 * mm, y_gen, x1 - 1.5 * mm, y_gen)
    c.setDash()
    # conduite
    R = f(d_reel) / 2.0
    xm = (x0 + x1) / 2.0
    yc = D(dEn - d_reel / 2.0)
    c.setFillColor(colors.white)
    c.setStrokeColor(couleur(coul))
    c.setLineWidth(.7 * mm)
    c.circle(xm, yc, R - .35 * mm, stroke=1, fill=1)
    fs = min(2.3, R / mm * .45) * mm
    c.setFillColor(couleur(coul))
    c.setFont(POLICE['b'], fs)
    c.drawCentredString(xm, yc - fs * HAUT_CAPITALE / 2.0, 'Ø%d' % d_reel)
    # parois, terrain naturel, blindage
    c.setStrokeColor(couleur(ANTHRACITE))
    c.setLineWidth(.3 * mm)
    p = c.beginPath()
    p.moveTo(x0, y_tn)
    p.lineTo(x0, yF)
    p.lineTo(x1, yF)
    p.lineTo(x1, y_tn)
    c.drawPath(p, stroke=1, fill=0)
    c.setLineWidth(.4 * mm)
    c.line(xg, y_tn, x1 + 7 * mm, y_tn)
    if bl:
        c.setStrokeColor(couleur('#2E2E2E'))
        c.setLineWidth(1.4 * mm)
        c.line(x0 + .8 * mm, y_tn + 4 * mm, x0 + .8 * mm, yF)
        c.line(x1 - .8 * mm, y_tn + 4 * mm, x1 - .8 * mm, yF)
        c.setStrokeColor(couleur('#333333'))
        c.setLineWidth(.15 * mm)
        for sgn, xb in ((-1, x0 + .8 * mm), (1, x1 - .8 * mm)):
            p = c.beginPath()
            p.moveTo(xm + sgn * 6.5 * mm, y_tn + 9.3 * mm)
            p.lineTo(xb - sgn * 2.2 * mm, y_tn + 9.3 * mm)
            p.lineTo(xb, y_tn + 4.6 * mm)
            c.drawPath(p, stroke=1, fill=0)
        c.setFillColor(couleur('#333333'))
        c.setFont(POLICE['n'], 2.3 * mm)
        c.drawCentredString(xm, y_tn + 8.5 * mm, 'Blindage')
    c.restoreState()
    return {'x0': x0, 'x1': x1, 'xm': xm, 'y_tn': y_tn, 'y_fond': yF, 'yc': yc, 'R': R, 'y_gen': y_gen,
            'D': D, 'prof': prof, 'blindage': bl,
            'milieux': {5: D(dEs / 2.0), 4: D(dEs + ep['gb'] / 2.0), 6: D(dGb + ep['remb'] / 2.0),
                        2: D(dRe + 75), 1: D(dEn + ep['lit'] / 2.0)}}


def dessiner_repere(c, xp, yp, xb, xl, yl, n, nom, qualif='', sous_titre='', coul=None):
    """Repère numéroté de la coupe : point (xp, yp) -> coude (xb, yl) -> pastille 4,6 mm en (xl, yl),
    puis « Nom · qualificatif » (gras / gris) et sous-titre dessous (coupes_types.html)."""
    c.saveState()
    c.setStrokeColor(couleur(ANTHRACITE))
    c.setLineWidth(.15 * mm)
    p = c.beginPath()
    p.moveTo(xp, yp)
    p.lineTo(xb, yl)
    p.lineTo(xl - 2.3 * mm, yl)
    c.drawPath(p, stroke=1, fill=0)
    c.setFillColor(couleur(ANTHRACITE))
    c.setStrokeColor(colors.white)
    c.circle(xp, yp, .5 * mm, stroke=1, fill=1)
    dessiner_pastille(c, xl, yl, n, coul, diametre=4.6 * mm, trait=(.3 if coul else .22) * mm,
                      corps=2.5 * mm)
    c.setFillColor(couleur(ANTHRACITE))
    c.setFont(POLICE['b'], 2.45 * mm)
    xt = xl + 3.6 * mm
    c.drawString(xt, yl + .4 * mm, txt(nom))
    if qualif:
        c.setFillColor(couleur('#666666'))
        c.setFont(POLICE['n'], 2.45 * mm)
        c.drawString(xt + largeur(nom + ' ', 2.45 * mm, 'b'), yl + .4 * mm, '· ' + txt(qualif))
    if sous_titre:
        c.setFillColor(couleur('#333333'))
        c.setFont(POLICE['n'], 2.2 * mm)
        c.drawString(xt, yl - 2.9 * mm, txt(sous_titre))
    c.restoreState()


# =====================================================================================
# 6. TABLEAU DE DÉTAIL (gabarit table.t de la maquette) ET PAGINATION
# =====================================================================================
GRILLE = '#B5B5B5'
# Interligne du corps des tableaux = ligne « normale » d'Arial mesurée dans la maquette (Chrome) ;
# 1,15 ferait perdre une ligne par page sur 31 lignes.
INTERLIGNE = 1.147


def _style_para(corps, style='b', align=0, coul=ANTHRACITE, interligne=1.15):
    return ParagraphStyle('cp', fontName=POLICE[style], fontSize=corps, leading=corps * interligne,
                          alignment=align, textColor=couleur(coul))


def entete_horizontal(titre, unite=None, align='c', coul_unite='#555555'):
    """Titre de colonne horizontal (7 pt gras) avec l'unité dessous (6,2 pt normal gris)."""
    al = {'l': 0, 'c': 1, 'r': 2}.get(align or 'c', 1)
    html = txt(titre).replace('&', '&amp;')
    if unite:
        html += '<br/><font name="%s" size="%s" color="%s">%s</font>' % (
            POLICE['n'], CORPS_UNITE, coul_unite, txt(unite))
    return Paragraph(html, _style_para(CORPS_TITRE_COL, 'b', al))


class TableauDetail(object):
    """Fabrique des tableaux « Détail par élément » à partir de la définition des colonnes.

    cols   : colonnes déjà passées dans calculer_colonnes() (w, vert renseignés).
    hv     : hauteur de la ligne d'en-tête (mm).
    coul   : couleur du réseau (lignes de catégorie, pastille 3, bandeau 3).
    teinte : (en-tête, corps) de la colonne n° 3.
    largeur_dispo : largeur totale du tableau (points).
    Lignes : dict {'type': 'cat'|'el'|'st'|'tot', 'd': données, 'lib': libellé (cat/st/tot),
                   'cat': nom de la catégorie (pour le rappel « (suite) »)}.
    zebre : lignes paires d'éléments en #F7F7F7 (hors colonnes teintées) — absent du « Détail » validé.
    separateurs_groupes : trait anthracite 0,3 mm entre groupes de colonnes (.gs du CSS). Désactivé par
                          défaut : invisible sur les captures validées (Chrome le fond dans la grille à
                          l'écran), alors qu'il apparaîtrait à l'impression de la maquette.
    """
    NB_ENTETE = 2

    def __init__(self, cols, hv, coul, teinte, largeur_dispo, corps=8.0, zebre=False, nb_fusion=6,
                 separateurs_groupes=False):
        self.cols, self.hv, self.coul, self.teinte = cols, hv, coul, teinte
        self.corps, self.zebre, self.nb_fusion = corps, zebre, nb_fusion
        self.separateurs_groupes = separateurs_groupes
        self.col_w = largeurs_points(cols, largeur_dispo)

    # ---- lignes d'en-tête (groupes + titres)
    def _entetes(self):
        cols = self.cols
        grp, ent, cmds = [], [], []
        i = 0
        while i < len(cols):
            j = i
            while j + 1 < len(cols) and cols[j + 1].get('g') == cols[i].get('g'):
                j += 1
            nom = cols[i].get('g') or ''
            if nom:
                esp = 0 if nom in ('Déblai', 'Apport') else .2 * mm
                al = 'LEFT' if nom == 'Identification' else 'CENTER'
                grp.append([Ligne([T(nom.upper(), 'b', 6.3, '#FFFFFF', esp)], align=al)])
                cmds.append(('BACKGROUND', (i, 0), (j, 0), couleur(FOND_GROUPE.get(nom, FOND_GROUPE_DEFAUT))))
                cmds.append(('ALIGN', (i, 0), (j, 0), al))
                if nom == 'Identification':
                    cmds.append(('LEFTPADDING', (i, 0), (i, 0), 1 * mm))
            else:
                grp.append(entete_horizontal(cols[i]['t'], None, 'l'))
                cmds.append(('BACKGROUND', (i, 0), (j, 0), couleur('#EDEDED')))
                cmds.append(('VALIGN', (i, 0), (j, 0), 'BOTTOM'))
            grp.extend([''] * (j - i))
            if j > i:
                cmds.append(('SPAN', (i, 0), (j, 0)))
            i = j + 1
        hv = self.hv * mm
        for k, c in enumerate(cols):
            if not c.get('g'):
                ent.append('')
                cmds.append(('BACKGROUND', (k, 1), (k, 1), couleur('#EDEDED')))
                continue
            if c.get('dc'):
                n = c['dc']
                fh = self.teinte[0] if n == 3 else FOND_DC[n][0]
                ct = '#FFFFFF' if n == 5 else ANTHRACITE
                cu = '#DDDDDD' if n == 5 else '#555555'
                ent.append([EnteteVerticale(c['t'], c.get('u'), hv, pastille=n, bandeau=n,
                                            coul_reseau=self.coul, coul_texte=ct, coul_unite=cu)])
                cmds += [('BACKGROUND', (k, 1), (k, 1), couleur(fh)),
                         ('LEFTPADDING', (k, 1), (k, 1), 0), ('RIGHTPADDING', (k, 1), (k, 1), 0),
                         ('TOPPADDING', (k, 1), (k, 1), 0), ('BOTTOMPADDING', (k, 1), (k, 1), 0)]
            elif c.get('vert'):
                ent.append([EnteteVerticale(c['t'], c.get('u'), hv)])
                fh = FOND_DEBLAI[0] if c.get('cls') == 'deb' else '#EDEDED'
                cmds += [('BACKGROUND', (k, 1), (k, 1), couleur(fh)),
                         ('LEFTPADDING', (k, 1), (k, 1), 0), ('RIGHTPADDING', (k, 1), (k, 1), 0),
                         ('TOPPADDING', (k, 1), (k, 1), 0), ('BOTTOMPADDING', (k, 1), (k, 1), 0)]
            else:
                ent.append(entete_horizontal(c['t'], c.get('u'), 'l' if c.get('a') == 'l' else 'c'))
                fh = FOND_DEBLAI[0] if c.get('cls') == 'deb' else '#EDEDED'
                cmds.append(('BACKGROUND', (k, 1), (k, 1), couleur(fh)))
        cmds += [('VALIGN', (0, 1), (-1, 1), 'BOTTOM'),
                 ('TOPPADDING', (0, 0), (-1, 0), .7 * mm), ('BOTTOMPADDING', (0, 0), (-1, 0), .7 * mm),
                 ('VALIGN', (0, 0), (-1, 0), 'MIDDLE')]
        return [grp, ent], cmds

    def ligne_categorie(self, libelle, complement=''):
        """Contenu de la cellule d'une ligne de catégorie (« CONDUITES — PVC Ø200 · 9 éléments »)."""
        el = [T(libelle.upper(), 'b', 6.8, self.coul, .2 * mm)]
        if complement:
            el.append(T(' ' + complement, 'n', 6.8, '#555555'))
        return [Ligne(el)]

    def _valeur(self, c, d):
        v = d.get(c['k'], _ABSENT)
        if v is _ABSENT:
            return ''
        if isinstance(v, (list, Flowable)):          # cellule déjà composée (étiquette + texte…)
            return v
        return txt((c.get('f') or fmt_fr)(v))

    def fabriquer(self, lignes):
        """Construit une Table (en-têtes + lignes) avec son style, d'après le type de chaque ligne."""
        cols, n = self.cols, len(self.cols)
        data, cmds_ent = self._entetes()
        # marges par défaut de table.t (0,3 / 0,9 mm) AVANT les réglages propres aux en-têtes
        cmds = [('LEFTPADDING', (0, 0), (-1, -1), .9 * mm), ('RIGHTPADDING', (0, 0), (-1, -1), .9 * mm),
                ('TOPPADDING', (0, 0), (-1, -1), .3 * mm), ('BOTTOMPADDING', (0, 0), (-1, -1), .3 * mm)]
        cmds += list(cmds_ent)
        R = len(data)
        grille = couleur(GRILLE)
        cmds += [('FONT', (0, 0), (-1, -1), POLICE['n'], self.corps, self.corps * INTERLIGNE),
                 ('TEXTCOLOR', (0, 2), (-1, -1), couleur(ANTHRACITE)),
                 ('GRID', (0, 0), (-1, -1), .2 * mm, grille),
                 ('LEFTPADDING', (0, 2), (-1, -1), .9 * mm), ('RIGHTPADDING', (0, 2), (-1, -1), .9 * mm),
                 ('TOPPADDING', (0, 2), (-1, -1), .4 * mm), ('BOTTOMPADDING', (0, 2), (-1, -1), .4 * mm),
                 ('VALIGN', (0, 2), (-1, -1), 'MIDDLE')]
        for k, c in enumerate(cols):
            al = {'l': 'LEFT', 'c': 'CENTER'}.get(c.get('a'), 'RIGHT')
            cmds.append(('ALIGN', (k, 2), (k, -1), al))
        rang_el = 0
        for ln in lignes:
            r = R
            t = ln['type']
            d = ln.get('d', {})
            if t == 'cat':
                data.append(ln['lib'] + [''] * (n - 1))
                cmds += [('SPAN', (0, r), (-1, r)), ('BACKGROUND', (0, r), (-1, r), colors.white),
                         ('ALIGN', (0, r), (-1, r), 'LEFT'),
                         # cellules vides fusionnées : interligne minimal, sinon elles imposent 9,2 pt
                         ('FONT', (1, r), (-1, r), POLICE['n'], 1, 1),
                         ('LINEBEFORE', (0, r), (0, r), 1.2 * mm, couleur(self.coul), 0),
                         ('TOPPADDING', (0, r), (-1, r), .9 * mm), ('BOTTOMPADDING', (0, r), (-1, r), .3 * mm),
                         ('LEFTPADDING', (0, r), (0, r), 1.1 * mm)]
                rang_el = 0
            elif t == 'el':
                data.append([self._valeur(c, d) for c in cols])
                if self.zebre and rang_el % 2 == 1:
                    cmds.append(('BACKGROUND', (0, r), (-1, r), couleur('#F7F7F7')))
                rang_el += 1
                for k, c in enumerate(cols):
                    if c.get('cls') == 'deb':
                        cmds += [('BACKGROUND', (k, r), (k, r), couleur(FOND_DEBLAI[1])),
                                 ('FONT', (k, r), (k, r), POLICE['b'], self.corps, self.corps * INTERLIGNE)]
                    elif c.get('dc'):
                        fc = self.teinte[1] if c['dc'] == 3 else FOND_DC[c['dc']][1]
                        cmds.append(('BACKGROUND', (k, r), (k, r), couleur(fc)))
                        if c['dc'] in (6, 'sb'):
                            cmds.append(('FONT', (k, r), (k, r), POLICE['b'], self.corps, self.corps * INTERLIGNE))
            else:   # 'st' (sous-total) ou 'tot' (total) ; lib None = pas de fusion des 1res cellules
                if ln.get('lib') is not None:
                    nf = self.nb_fusion
                    row = [ln['lib']] + [''] * (nf - 1) + [self._valeur(c, d) for c in cols[nf:]]
                    cmds += [('SPAN', (0, r), (nf - 1, r)), ('ALIGN', (0, r), (0, r), 'LEFT')]
                else:
                    row = [self._valeur(c, d) for c in cols]
                data.append(row)
                cmds += [('FONT', (0, r), (-1, r), POLICE['b'], self.corps, self.corps * INTERLIGNE)]
                if t == 'st':
                    cmds += [('BACKGROUND', (0, r), (-1, r), couleur('#E4E4E4')),
                             ('LINEABOVE', (0, r), (-1, r), .45 * mm, couleur('#555555'))]
                    for k, c in enumerate(cols):
                        if c.get('cls') == 'deb':
                            cmds.append(('BACKGROUND', (k, r), (k, r), couleur('#D2D2D2')))
                        elif c.get('dc'):
                            fc = self.teinte[1] if c['dc'] == 3 else FOND_DC[c['dc']][1]
                            cmds.append(('BACKGROUND', (k, r), (k, r), assombrir(fc)))
                else:
                    cmds += [('BACKGROUND', (0, r), (-1, r), couleur(ANTHRACITE)),
                             ('TEXTCOLOR', (0, r), (-1, r), colors.white),
                             ('INNERGRID', (0, r), (-1, r), .2 * mm, couleur(ANTHRACITE)),
                             ('LINEABOVE', (0, r), (-1, r), .2 * mm, couleur(ANTHRACITE))]
            R += 1
        # séparateurs de groupes (.gs) : trait 0,3 mm à gauche du premier élément de chaque groupe
        for k in range(1, n):
            if self.separateurs_groupes and cols[k].get('g') != cols[k - 1].get('g'):
                cmds.append(('LINEBEFORE', (k, 0), (k, -1), .3 * mm, couleur(ANTHRACITE)))
        t = Table(data, colWidths=self.col_w, hAlign='LEFT')
        t.setStyle(TableStyle(cmds))
        return t


_ABSENT = object()


def _empiler(flowables, aW):
    """Hauteurs et espacements internes (marges fusionnées comme en CSS / platypus)."""
    lst, h, prev_after = [], 0.0, None
    for f in flowables:
        _w, fh = f.wrap(aW, 10000)
        gap = 0.0 if prev_after is None else max(prev_after, f.getSpaceBefore())
        lst.append((f, gap, fh))
        h += gap + fh
        prev_after = f.getSpaceAfter()
    return lst, h


class _Bloc(Flowable):
    """Pile verticale de flowables dessinés ensemble (titres + morceau de tableau)."""

    def __init__(self, flowables):
        Flowable.__init__(self)
        self.flowables = flowables
        self.spaceBefore = flowables[0].getSpaceBefore()
        self.spaceAfter = flowables[-1].getSpaceAfter()

    def wrap(self, aW, aH):
        self._pile, self.height = _empiler(self.flowables, aW)
        self.width = aW
        return aW, self.height

    def draw(self):
        y = self.height
        for f, gap, fh in self._pile:
            y -= gap + fh
            f.drawOn(self.canv, 0, y)


class TableauPagine(Flowable):
    """Tableau découpé ligne à ligne sur plusieurs pages, comme placeTable() de la maquette :
    en-têtes répétés à chaque page, titres gardés avec le tableau, titre « suite » ensuite,
    rappel « Catégorie (suite) » si la page commence au milieu d'une catégorie, jamais de ligne
    de catégorie orpheline en bas de page, au moins `min_lignes` lignes sur une page entamée.

    fabrique    : TableauDetail (méthodes fabriquer(lignes) et ligne_categorie(lib)).
    titres      : flowables placés au-dessus de la 1re partie.
    titres_suite: fonction () -> flowables placés au-dessus des parties suivantes.
    """

    def __init__(self, fabrique, lignes, titres=None, titres_suite=None, min_lignes=4, suite=False):
        Flowable.__init__(self)
        self.fabrique, self.lignes = fabrique, lignes
        self.titres, self.titres_suite = list(titres or []), titres_suite
        self.min_lignes, self.suite = min_lignes, suite
        if suite and lignes and lignes[0]['type'] != 'cat' and lignes[0].get('cat'):
            rappel = {'type': 'cat', 'lib': fabrique.ligne_categorie(lignes[0]['cat'] + ' (suite)')}
            self.lignes = [rappel] + list(lignes)
        self.spaceBefore = self.titres[0].getSpaceBefore() if self.titres else 0
        self.spaceAfter = 0

    def _bloc(self, lignes):
        return _Bloc(self.titres + [self.fabrique.fabriquer(lignes)])

    def wrap(self, aW, aH):
        self._b = self._bloc(self.lignes)
        self.width, self.height = self._b.wrap(aW, aH)
        return self.width, self.height

    def draw(self):
        self._b.drawOn(self.canv, 0, 0)

    def split(self, aW, aH):
        lignes = self.lignes
        # hauteur des titres et de l'en-tête, puis de chaque ligne (une seule mesure)
        _p, h_titres = _empiler(self.titres, aW) if self.titres else ([], 0.0)
        gap = max(self.titres[-1].getSpaceAfter(), 0) if self.titres else 0.0
        t = self.fabrique.fabriquer(lignes)
        t.wrap(aW, aH)
        hs = t._rowHeights
        nb_ent = self.fabrique.NB_ENTETE
        dispo = aH - h_titres - gap - sum(hs[:nb_ent]) - 0.01      # tolérance d'arrondi
        n, cumul = 0, 0.0
        for hr in hs[nb_ent:]:
            if cumul + hr > dispo:
                break
            cumul += hr
            n += 1
        while n > 0 and lignes[n - 1]['type'] == 'cat':        # pas de catégorie orpheline
            n -= 1
        cadre = getattr(self, '_frame', None)
        en_haut = bool(cadre is not None and getattr(cadre, '_atTop', 0))
        if n < min(self.min_lignes, len(lignes)) and not en_haut:
            return []                                           # page suivante
        if n <= 0:
            return []
        reste = [dict(x) for x in lignes[n:]]
        premier = self._bloc(lignes[:n])
        suite = TableauPagine(self.fabrique, reste,
                              titres=self.titres_suite() if self.titres_suite else [],
                              titres_suite=self.titres_suite, min_lignes=self.min_lignes, suite=True)
        return [premier, suite]


# =====================================================================================
# Autres petits composants de la maquette
# =====================================================================================
class BarreMotifs(Flowable):
    """Barre de décomposition (svg.bar) : segments proportionnels remplis de motifs / couleurs,
    séparateurs blancs, contour anthracite. segments = [(code, valeur), ...] (code 3 -> coul3)."""

    def __init__(self, segments, hauteur=5.5 * mm, coul3='#7A7A7A'):
        Flowable.__init__(self)
        self.segments, self.hauteur, self.coul3 = segments, hauteur, coul3

    def wrap(self, aW, aH):
        self.width, self.height = aW, self.hauteur
        return aW, self.hauteur

    def draw(self):
        c = self.canv
        tot = float(sum(v for _c, v in self.segments)) or 1.0
        x, seps = 0.0, []
        for code, v in self.segments:
            w = self.width * v / tot
            if code == 3 or (isinstance(code, str) and code.startswith('#')):
                dessiner_bandeau(c, x, 0, w, self.height, self.coul3 if code == 3 else code)
            else:
                dessiner_bandeau(c, x, 0, w, self.height, code)
            if x > 0:
                seps.append(x)
            x += w
        c.setStrokeColor(colors.white)
        c.setLineWidth(.9)
        for xs in seps:
            c.line(xs, 0, xs, self.height)
        c.setStrokeColor(couleur(ANTHRACITE))
        c.setLineWidth(.75)
        c.rect(0, 0, self.width, self.height, stroke=1, fill=0)
