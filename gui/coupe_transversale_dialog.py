# gui/coupe_transversale_dialog.py
"""Plan de coupe transversale des tranchées (matplotlib).

Dessin au style « coupe type » de la planche PDF : règle d'altitudes NGF,
triangles TN / FE / fond de fouille, motifs hachurés des couches, conduites au
trait du réseau, cotes de largeur à tirets obliques, chaîne de profondeur par
tranchée, légende commune sous le dessin (vignettes de motif, sans numéros).

Tout est tracé dans UN axe « page » dont l'unité est le millimètre papier : les
mètres du terrain y sont convertis à l'échelle choisie (_nice_scale), si bien que
l'échelle inscrite au cartouche est exacte et que les motifs ont la même densité
papier que la planche PDF, quel que soit le format.
"""

import math
import os
import datetime

from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
import matplotlib.patches as mpatches
from matplotlib.collections import LineCollection
from matplotlib.colors import to_rgba
from matplotlib.font_manager import FontProperties, findfont
from matplotlib.textpath import text_to_path

from qgis.PyQt.QtCore import Qt, QTimer

from ..tools import i18n
from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QPushButton,
    QComboBox, QLabel, QFileDialog, QSizePolicy,
)
from qgis.core import QgsProject
from ..tools import errlog
from ..tools import cartouche_mpl as cart


# ------------------------------------------------------------------ couleurs

MATERIAU_CONDUIT_COLORS = {
    'PVC':    '#4fc3f7',
    'Fonte':  '#90a4ae',
    'Beton':  '#b0bec5',
    'PEHD':   '#a5d6a7',
    'Acier':  '#ce93d8',
    'Gres':   '#ffcc80',
    '':       '#e0e0e0',
}

MATERIAU_REMBLAI_COLORS = {
    'Sable':              '#fff9c4',
    '2/6':               '#ffcc80',
    '0/31.5':            '#bcaaa4',
    'Tout-venant':       '#d7ccc8',
    'Recyclé':           '#a8bba3',
    'GB (Grave bitume)': '#546e7a',
    'GC (Grave ciment)': '#90a4ae',
    'Enrobé':            '#424242',
    '':                  '#f5f5f5',
}

RESEAU_EDGE_COLORS = {
    'EU': '#c62828',
    'EP': '#1565c0',
    'AEP': '#00838F',
}

_NOIR = '#1E1E1E'
_GRIS = '#555555'

# ------------------------------------------------------------------ formats papier (mm, portrait)

# Clé stable (indépendante de la langue) → (largeur, hauteur) en mm.
# _libelle_format() donne le texte affiché dans la liste déroulante.
PAPER_SIZES = {
    'a4_paysage':   (297, 210),
    'a3_paysage':   (420, 297),
    'a4_portrait':  (210, 297),
    'a3_portrait':  (297, 420),
}


def _libelle_format(cle):
    """« A4 paysage » dans la langue courante, depuis la clé de PAPER_SIZES."""
    format_court, orientation = cle.split('_')
    return i18n.tr('ct_format_paysage' if orientation == 'paysage'
                   else 'ct_format_portrait', format=format_court.upper())

_MARGIN_MM    = 8      # marge de page (mm)
_HAUT_MM      = 6      # haut de page -> en-tête (mm)
_BAS_PAGE_MM  = 6      # bas du pied de page -> bas de la feuille (mm)
_BANDE_MM     = 4.8    # bande « notes + échelle graphique » au-dessus du pied (mm)

_NICE_SCALES = [10, 15, 20, 25, 50, 100, 200, 500, 1000, 2000, 5000]
# Échelles proposées au choix manuel (les valeurs utiles pour une coupe de tranchée).
_ECHELLES_MANUELLES = [s for s in _NICE_SCALES if s <= 100]


def _nice_scale(raw):
    for s in _NICE_SCALES:
        if s >= raw:
            return s
    return int(math.ceil(raw / 1000) * 1000)


# ------------------------------------------------------------------ libellés propres à ce dessin
# Le projet a un i18n central (tools/i18n.py) ; les libellés ajoutés par ce dessin
# vivent ici, avec le même repli que la planche coupe type : langue courante, sinon
# anglais, et le français pour une clé absente.

_LIB = {
    'fr': {
        'bandeau': "CanaPlan · Plan de coupe",
        'projet': "Projet : {nom}",
        'echelle': "Échelle",
        'date': "Date",
        'notes1': "Altitudes en m NGF",
        'notes2': "cotes en m",
        'prof_totale': "Prof. totale {v} m",
        'largeur_tranchee': "largeur de tranchée",
        'largeur_court': "largeur",
        'conduite': "Conduite {tag}",
        'd_ext': "Ø ext. {d} m",
        'fe': "FE",
        'fond': "fond",
        'tn': "TN",
        'e_eq': "e = {v} m",
        'unite_m': "m",
        'echelle_impr': "Échelle d'impression :",
        'auto': "Auto",
        'auto_min': "auto",
        'manuelle': "manuelle",
        'ne_tient_pas': "Ne tient pas sur la feuille : choisir une échelle plus petite ou un autre format",
        'legende': "Légende",
        'titre_transv': "Coupe transversale — ",
        'titre_court': "Coupe — ",
        'reseau_s': "Réseau ",
        'reseaux_p': "Réseaux ",
        'tranchee_1': "{n} tranchée",
        'tranchee_n': "{n} tranchées",
        'prof_max': "profondeur max {v} m",
    },
    'en': {
        'bandeau': "CanaPlan · Section drawing",
        'projet': "Project: {nom}",
        'echelle': "Scale",
        'date': "Date",
        'notes1': "Levels in m NGF",
        'notes2': "dimensions in m",
        'prof_totale': "Total depth {v} m",
        'largeur_tranchee': "trench width",
        'largeur_court': "width",
        'conduite': "Pipe {tag}",
        'd_ext': "Outer Ø {d} m",
        'fe': "IL",
        'fond': "base",
        'tn': "GL",
        'e_eq': "t = {v} m",
        'unite_m': "m",
        'echelle_impr': "Print scale:",
        'auto': "Auto",
        'auto_min': "auto",
        'manuelle': "manual",
        'ne_tient_pas': "Does not fit on the sheet: choose a smaller scale or another format",
        'legende': "Legend",
        'titre_transv': "Cross section — ",
        'titre_court': "Section — ",
        'reseau_s': "Network ",
        'reseaux_p': "Networks ",
        'tranchee_1': "{n} trench",
        'tranchee_n': "{n} trenches",
        'prof_max': "max depth {v} m",
    },
    'es': {
        'echelle_impr': "Escala de impresión:",
        'auto_min': "auto",
        'manuelle': "manual",
        'ne_tient_pas': "No cabe en la hoja: elija una escala menor u otro formato",
        'legende': "Leyenda",
        'titre_transv': "Sección transversal — ",
        'titre_court': "Sección — ",
        'reseau_s': "Red ",
        'reseaux_p': "Redes ",
        'tranchee_1': "{n} zanja",
        'tranchee_n': "{n} zanjas",
        'prof_max': "profundidad máx. {v} m",
    },
    'pt': {
        'echelle_impr': "Escala de impressão:",
        'auto_min': "auto",
        'manuelle': "manual",
        'ne_tient_pas': "Não cabe na folha: escolha uma escala menor ou outro formato",
        'legende': "Legenda",
        'titre_transv': "Corte transversal — ",
        'titre_court': "Corte — ",
        'reseau_s': "Rede ",
        'reseaux_p': "Redes ",
        'tranchee_1': "{n} vala",
        'tranchee_n': "{n} valas",
        'prof_max': "profundidade máx. {v} m",
    },
    'de': {
        'echelle_impr': "Druckmaßstab:",
        'auto_min': "auto",
        'manuelle': "manuell",
        'ne_tient_pas': "Passt nicht aufs Blatt: kleineren Maßstab oder anderes Format wählen",
        'legende': "Legende",
        'titre_transv': "Querschnitt — ",
        'titre_court': "Schnitt — ",
        'reseau_s': "Netz ",
        'reseaux_p': "Netze ",
        'tranchee_1': "{n} Graben",
        'tranchee_n': "{n} Gräben",
        'prof_max': "max. Tiefe {v} m",
    },
}


def _langue_courante():
    try:
        return i18n.langue()
    except Exception:   # hors QGIS : français
        return 'fr'


def _L(cle, **kw):
    d = _LIB.get(_langue_courante()) or _LIB['en']
    s = d.get(cle, _LIB['en'].get(cle, _LIB['fr'].get(cle, cle)))
    return s.format(**kw) if kw else s


def _fr(v, n=2):
    """Nombre avec la décimale de la langue courante (virgule sauf anglais)."""
    s = '%.*f' % (n, v)
    return s if _langue_courante() == 'en' else s.replace('.', ',')


def _lon(m):
    """Longueur en m : 2 décimales, ou 3 si elle n'est pas un multiple du centimètre."""
    mm = int(round(m * 1000))
    return _fr(mm / 1000.0, 2 if mm % 10 == 0 else 3)


# ------------------------------------------------------------------ bornes de tranchée

def _trench_bounds(crossings):
    """Borne gauche/droite de chaque tranchée.

    La frontière entre deux conduites adjacentes est au milieu des bords
    extérieurs de leurs cylindres.
    """
    n      = len(crossings)
    bounds = []
    for i, c in enumerate(crossings):
        x_left = (c['x'] - c['width'] / 2 if i == 0
                  else (crossings[i-1]['x'] + crossings[i-1]['diam_m'] / 2
                        + c['x'] - c['diam_m'] / 2) / 2.0)
        x_right = (c['x'] + c['width'] / 2 if i == n - 1
                   else (c['x'] + c['diam_m'] / 2
                         + crossings[i+1]['x'] - crossings[i+1]['diam_m'] / 2) / 2.0)
        bounds.append((x_left, x_right))
    return bounds


# ------------------------------------------------------------------ pile de couches

def _layer_stack(config, fe, diam_m, tn):
    """Couches de bas en haut : (y_bas, y_haut, nom, épaisseur, matériau, code).

    `code` est stable (indépendant de la langue) : 'lit', 'enrobage', 'remblai',
    'gb' (chaussée inf.) ou 'enrobe' (chaussée sup.) ; il désigne le motif.
    """
    ep_lit = config.get('ep_lit_pose', 0.10)
    ep_enr = config.get('ep_enrobage', 0.15)
    ch_inf = config.get('chaussee_inf', False)
    ep_inf = config.get('ep_chaussee_inf', 0.20)
    ch_sup = config.get('chaussee_sup', False)
    ep_sup = config.get('ep_chaussee_sup', 0.08)

    mat_lit = config.get('materiau_lit_pose', 'Sable')
    mat_enr = config.get('materiau_enrobage', 'Sable')
    mat_rem = config.get('materiau_remblai', '0/31.5')
    mat_ci  = config.get('materiau_chaussee_inf', 'GB (Grave bitume)')
    mat_cs  = config.get('materiau_chaussee_sup', 'Enrobé')

    y_bot     = fe - ep_lit
    y_enr_top = fe + diam_m + ep_enr

    y_fill_top = tn
    if ch_sup: y_fill_top -= ep_sup
    if ch_inf: y_fill_top -= ep_inf

    layers = [
        (y_bot,    fe,        i18n.tr('ct_couche_lit_pose'), ep_lit,         mat_lit, 'lit'),
        (fe,       y_enr_top, i18n.tr('ct_couche_enrobage'), diam_m + ep_enr, mat_enr, 'enrobage'),
    ]
    rem_h = y_fill_top - y_enr_top
    if rem_h > 0.005:
        layers.append((y_enr_top, y_fill_top, i18n.tr('ct_couche_remblai'),
                       rem_h, mat_rem, 'remblai'))
    if ch_inf:
        y_ci = tn - (ep_sup if ch_sup else 0) - ep_inf
        layers.append((y_ci, y_ci + ep_inf, i18n.tr('ct_couche_chaussee_inf'),
                       ep_inf, mat_ci, 'gb'))
    if ch_sup:
        layers.append((tn - ep_sup, tn, i18n.tr('ct_couche_chaussee_sup'),
                       ep_sup, mat_cs, 'enrobe'))
    return layers


# Nom i18n de chaque couche, de haut en bas.
_CLE_COUCHE = {'enrobe': 'ct_couche_chaussee_sup', 'gb': 'ct_couche_chaussee_inf',
               'remblai': 'ct_couche_remblai', 'enrobage': 'ct_couche_enrobage',
               'lit': 'ct_couche_lit_pose'}
_ORDRE_COUCHES = ('enrobe', 'gb', 'remblai', 'enrobage', 'lit')


# ------------------------------------------------------------------ noms pour titre / fichier

def _ordered_regard_names(crossings):
    seen, names = set(), []
    for c in crossings:
        for n in (c['nom_amont'], c['nom_aval']):
            if n and n not in seen:
                seen.add(n)
                names.append(n)
    return names


def _build_title(crossings):
    return ("  ·  ".join(_ordered_regard_names(crossings))
            or i18n.tr('ct_coupe_defaut'))


def _build_filename(crossings, ext="pdf"):
    parts = _ordered_regard_names(crossings)
    safe  = "_".join(p.replace(" ", "_").replace("/", "-") for p in parts)
    return f"{safe}_plan_de_coupe.{ext}" if safe else f"plan_de_coupe.{ext}"


def _nom_projet():
    """Titre QGIS ; à défaut le nom du .bet ouvert (un projet CanaPlan est un .bet)."""
    project_name = QgsProject.instance().title()
    if not project_name:
        try:
            from ..tools.projet_bet import current_bet_name
            project_name = current_bet_name()
        except Exception as _err:
            errlog.ignored(_err, "coupe_transversale_dialog._nom_projet")
    return project_name or "—"


# ------------------------------------------------------------------ texte : police et largeurs

_PT = 72.0 / 25.4          # points par mm
# Coefficient central de taille des textes : appliqué à la mesure (_tw) ET au tracé
# (_Page.text), donc largeurs, retours à la ligne et décalages le suivent ; les
# distances dépendant de la hauteur d'un texte le reprennent explicitement.
_COEF_TEXTE = 1.2
_FAMILLE = []
_LARGEURS = {}


def _famille():
    """Première police disponible parmi celles de la maquette (sans toucher aux rcParams)."""
    if not _FAMILLE:
        choix = 'DejaVu Sans'
        for nom in ('Arial', 'Liberation Sans', 'Helvetica', 'DejaVu Sans'):
            try:
                findfont(FontProperties(family=nom), fallback_to_default=False)
                choix = nom
                break
            except (ValueError, OSError, RuntimeError, KeyError):
                continue   # police absente : on essaie la suivante
        _FAMILLE.append(choix)
    return _FAMILLE[0]


def _em_encre(txt, gras):
    """Largeur (en em) de l'encre d'un texte sans espace de tête/queue."""
    if not txt:
        return 0.0
    fp = FontProperties(family=_famille(), weight='bold' if gras else 'normal', size=100)
    return text_to_path.get_text_width_height_descent(txt, fp, False)[0] / 100.0


def _em_espace(gras):
    """Largeur d'une espace (em), mesurée entre deux lettres : fiable quelle que soit la version
    de matplotlib (qui peut ignorer les espaces de tête/queue d'un texte isolé)."""
    cle = ('<sp>', bool(gras))
    v = _LARGEURS.get(cle)
    if v is None:
        v = _em_encre('a a', gras) - _em_encre('aa', gras)
        if not (0.15 < v < 0.5):
            v = 0.28
        _LARGEURS[cle] = v
    return v


def _decoupe(txt):
    """(espaces de tête, texte, espaces de queue)."""
    core = txt.strip(' ')
    return len(txt) - len(txt.lstrip(' ')), core, len(txt) - len(txt.rstrip(' '))


def _tw(txt, taille_mm, gras=False):
    """Largeur d'un texte en mm papier pour une taille (hauteur d'em) en mm.

    Légère marge (3 %) pour absorber l'écart de crénage / hinting entre l'aperçu
    écran et le PDF."""
    cle = (txt, bool(gras))
    em = _LARGEURS.get(cle)
    if em is None:
        lead, core, trail = _decoupe(txt)
        em = (_em_encre(core, gras) * 1.03 + (lead + trail) * _em_espace(gras)
              + (0.02 if core else 0.0))
        _LARGEURS[cle] = em
    return em * taille_mm * _COEF_TEXTE


def _largeur_runs(runs):
    return sum(_tw(t, s, g == 'b') for t, s, g, _c in runs)


def _ajuster_runs(runs, maxw, reduc_max=0.8):
    """Fait tenir une ligne de runs dans maxw : police réduite (jusqu'à 80 %), puis tronquée."""
    w = _largeur_runs(runs)
    if w <= maxw or w <= 0:
        return runs
    f = max(maxw / w, reduc_max)
    runs = [(t, s * f, g, c) for t, s, g, c in runs]
    if _largeur_runs(runs) <= maxw:
        return runs
    runs = list(runs)
    while runs and _largeur_runs(runs) > maxw:
        t, s, g, c = runs[-1]
        if len(t) <= 1:
            runs.pop()
            continue
        t = t[:-2].rstrip() + '…'
        runs[-1] = (t, s, g, c)
        if len(t) <= 2 and _largeur_runs(runs) > maxw:
            runs.pop()
    return runs


# ------------------------------------------------------------------ page (axe en mm, y vers le bas dans le code)

class _Page(object):
    """Primitives de dessin en mm papier, origine en haut à gauche, y vers le bas.

    k : facteur d'affichage (1 à l'export ; < 1 à l'écran quand la page est
    rétrécie) appliqué aux épaisseurs de trait et aux tailles de police, pour que
    l'écran reste proportionnel au papier.
    """

    def __init__(self, ax, W, H, k, motifs):
        self.ax, self.W, self.H, self.k = ax, W, H, k
        self.motifs = motifs
        self._segs = {}
        self._rend = None

    def Y(self, y):
        return self.H - y

    def pt(self, mm):
        return mm * _PT * self.k

    # -- traits
    def seg(self, x1, y1, x2, y2, color=_NOIR, sw=.3, z=6, dash=None):
        """Segment (mis en lot : tracé au flush())."""
        liste = self._segs.setdefault((color, sw, z), [])
        if not dash:
            liste.append(((x1, self.Y(y1)), (x2, self.Y(y2))))
            return
        on, off = dash
        L = math.hypot(x2 - x1, y2 - y1)
        if L <= 0:
            return
        ux, uy = (x2 - x1) / L, (y2 - y1) / L
        d = 0.0
        while d < L:
            e = min(d + on, L)
            liste.append(((x1 + ux * d, self.Y(y1 + uy * d)),
                          (x1 + ux * e, self.Y(y1 + uy * e))))
            d += on + off

    def tick(self, x, y, color=_NOIR, sw=.18):
        """Tiret oblique de cote (à la place d'une flèche)."""
        self.seg(x - .8, y + .8, x + .8, y - .8, color, sw, z=6)

    def flush(self):
        for (color, sw, z), liste in self._segs.items():
            self.ax.add_collection(LineCollection(
                liste, colors=color, linewidths=self.pt(sw), zorder=z,
                capstyle='butt'))
        self._segs = {}

    def poly(self, pts, color=_NOIR, sw=.3, z=6):
        self.ax.plot([p[0] for p in pts], [self.Y(p[1]) for p in pts],
                     color=color, linewidth=self.pt(sw), zorder=z,
                     solid_joinstyle='miter', solid_capstyle='butt')

    # -- surfaces
    def rect(self, x, y, w, h, fill='none', stroke=None, sw=.25, alpha=None, z=4):
        if w <= 0 or h <= 0:
            return
        fc = fill
        if alpha is not None and fill != 'none':
            fc = to_rgba(fill, alpha)
        self.ax.add_patch(mpatches.Rectangle(
            (x, self.Y(y + h)), w, h, facecolor=fc,
            edgecolor=stroke if stroke else 'none',
            linewidth=self.pt(sw) if stroke else 0, zorder=z))

    def circle(self, cx, cy, r, fill='none', stroke=None, sw=.25, z=5):
        self.ax.add_patch(mpatches.Circle(
            (cx, self.Y(cy)), r, facecolor=fill,
            edgecolor=stroke if stroke else 'none',
            linewidth=self.pt(sw) if stroke else 0, zorder=z))

    def tri(self, x, y, color, kk=1.0, z=7):
        """Triangle de niveau, pointe vers le bas, pointe en (x, y)."""
        self.ax.add_patch(mpatches.Polygon(
            [(x - 1.1 * kk, self.Y(y - 1.9 * kk)), (x + 1.1 * kk, self.Y(y - 1.9 * kk)),
             (x, self.Y(y))], closed=True, facecolor=color, edgecolor='none', zorder=z))

    def motif(self, x, y, w, h, nom, z=2, fallback='#eeeeee'):
        """Rectangle hachuré (y = haut du rectangle). Motifs continus : origine commune."""
        if w <= 0 or h <= 0:
            return
        m = self.motifs
        if m is not None:
            try:
                k = self.k
                m.dessiner_motif(self.ax, x, self.Y(y + h), w, h, nom, 1000.0 / k,
                                 zorder=z, unite_mm=m.UNITE_COUPE_MM * k,
                                 origine=(0.0, self.H))
                return
            except Exception as err:
                errlog.ignored(err, "coupe_transversale_dialog.motif")
        self.rect(x, y, w, h, fill=fallback, z=z)

    # -- texte
    def text(self, x, y, runs, anchor='start', rot=False, z=9):
        """runs : [(texte, taille_mm, 'n'|'b', couleur)] ; (x, y) = ligne de base."""
        if rot:
            t, s, g, c = runs[0]
            self.ax.text(x, self.Y(y), t.strip(' '), fontsize=self.pt(s * _COEF_TEXTE), color=c, zorder=z,
                         fontweight='bold' if g == 'b' else 'normal',
                         fontfamily=_famille(), rotation=90, rotation_mode='anchor',
                         ha='left', va='baseline', clip_on=False)
            return
        total = _largeur_runs(runs)
        cur = x - total / 2.0 if anchor == 'middle' else (x - total if anchor == 'end' else x)
        for t, s, g, c in runs:
            lead, core, _trail = _decoupe(t)
            surplus = 0.0
            if core:
                tx = self.ax.text(cur + lead * _em_espace(g == 'b') * s * _COEF_TEXTE, self.Y(y), core,
                                  fontsize=self.pt(s * _COEF_TEXTE), color=c, zorder=z,
                                  fontweight='bold' if g == 'b' else 'normal',
                                  fontfamily=_famille(), ha='left', va='baseline',
                                  clip_on=False)
                if len(runs) > 1:
                    surplus = self._surplus(tx, core, s, g == 'b')
            cur += _tw(t, s, g == 'b') + surplus

    def _surplus(self, tx, core, s, gras):
        """Largeur rendue en plus de la largeur prévue (mm), pour décaler le segment suivant.

        À l'écran les polices sont très petites : matplotlib arrondit alors la largeur des
        lettres (hinting) et un texte devient plus large que sa mesure linéaire, ce qui le
        faisait chevaucher le segment suivant (« FE » / « 12,40 »). On lit la largeur réelle ;
        on ne décale que vers la droite, jamais en deçà de la mesure prévue."""
        if not cart.HINTING:      # export PDF/PNG : largeurs exactes, pas de hinting
            return 0.0
        try:
            if self._rend is None:
                self.ax.apply_aspect()
                self._rend = self.ax.figure.canvas.get_renderer()
            bb = tx.get_window_extent(self._rend)
            tr = self.ax.transData
            px_mm = tr.transform((1.0, 0.0))[0] - tr.transform((0.0, 0.0))[0]
            if px_mm <= 0:
                return 0.0
            return max(0.0, bb.width / px_mm - _tw(core, s, gras))
        except Exception:
            return 0.0

    def ntag(self, x, y, code, coul, fs=2.3):
        w = _tw(code, fs, True) + 2.0
        hh = fs * 1.4 * _COEF_TEXTE
        self.rect(x, y, w, hh, fill=coul, z=8)
        self.text(x + 1.0, y + hh / 2 + fs * _COEF_TEXTE * .36, [(code, fs, 'b', '#FFFFFF')], z=10)
        return w


class _Occupation(object):
    """Rectangles de texte déjà posés (mm) : sert à déporter un texte plutôt que le superposer."""

    def __init__(self):
        self.r = []

    def libre(self, x0, x1, y0, y1, marge=.3):
        for a0, a1, b0, b1 in self.r:
            if x0 < a1 + marge and x1 > a0 - marge and y0 < b1 + marge and y1 > b0 - marge:
                return False
        return True

    def prendre(self, x0, x1, y0, y1):
        self.r.append((x0, x1, y0, y1))


_MOTIFS = []


def _module_motifs():
    """tools/coupe_motifs_mpl (dépend de ReportLab) ; None → aplats de couleur."""
    if not _MOTIFS:
        try:
            from ..tools import coupe_motifs_mpl
            _MOTIFS.append(coupe_motifs_mpl)
        except Exception as err:
            errlog.ignored(err, "coupe_transversale_dialog._module_motifs")
            _MOTIFS.append(None)
    return _MOTIFS[0]


# ------------------------------------------------------------------ tranchées

def _preparer_tranchees(crossings, config):
    """Tranchées collées de gauche à droite (largeur configurée), conduite centrée."""
    compte, vu, tr, curseur = {}, {}, [], 0.0
    for c in crossings:
        res = c.get('reseau') or ''
        compte[res] = compte.get(res, 0) + 1
    for c in crossings:
        res = c.get('reseau') or ''
        vu[res] = vu.get(res, 0) + 1
        tag = (res or '?') if compte[res] == 1 else '%s-%d' % (res or '?', vu[res])
        d = max(float(c['diam_m']), 0.02)
        w = float(c['width'])
        if w < d + 0.10:                  # tranchée plus étroite que la conduite : on garde 5 cm de chaque côté
            w = d + 0.10
        fe, tn = float(c['fe']), float(c['tn'])
        layers = _layer_stack(config, fe, d, tn)
        tr.append(dict(
            c=c, reseau=res, tag=tag, coul=RESEAU_EDGE_COLORS.get(res, '#333333'),
            mat=c.get('materiau') or '', d=d, fe=fe, tn=tn, w=w,
            x0=curseur, x1=curseur + w, xm=curseur + w / 2.0,
            layers=layers, L=dict((l[5], l) for l in layers), fond=layers[0][0],
            ep_enr=config.get('ep_enrobage', 0.15)))
        curseur += w
    return tr


def _mat_aff(mat):
    s = str(mat)
    return s if _langue_courante() == 'en' else s.replace('.', ',')


# ------------------------------------------------------------------ légende commune (sous le dessin)

_PAS_LEG = 7.9 * 1.1      # pas vertical d'une entrée de légende (mm)
_PAS_LIGNE = 3.2 * _COEF_TEXTE    # ligne supplémentaire d'une entrée
_VIGN_W = 7.5 * _COEF_TEXTE       # largeur de la vignette
_VIGN_H = 4.6 * _COEF_TEXTE       # hauteur de la vignette
_SOUS_DY = 3.0 * _COEF_TEXTE      # ligne de base de la sous-ligne sous le titre
_FS_T, _FS_S = 2.7, 2.4   # titre / sous-ligne de légende (mm)
_LEG_GAP_COL = 3.0        # dessin -> colonne de légende à droite (mm)
_LEG_TITRE_H = 10.2       # titre « Légende », filet et marge avant la 1re entrée (mm)
_DIMS_BAS = 21.0          # bas du dessin (cotes de largeur comprises) sous le point bas (mm)


def _entrees_legende(T, colw):
    """Entrées de la légende : couches (vignette de motif) puis conduites (vignette anneau)."""
    larg = colw - (_VIGN_W + 2.0) - 2.0
    gris, g3 = _GRIS, '#333333'
    couches, pipes = [], []
    for code in _ORDRE_COUCHES:
        pres = [t for t in T if code in t['L']]
        if not pres:
            continue
        l0 = pres[0]['L'][code]
        vals = [t['L'][code][3] for t in pres]
        titre = [(i18n.tr(_CLE_COUCHE[code]), _FS_T, 'b', _NOIR)]
        if l0[4]:
            titre.append((' · ' + _mat_aff(l0[4]), _FS_T, 'n', '#666666'))
        if max(vals) - min(vals) < 0.0005:
            sub = [[(_L('e_eq', v=_lon(vals[0])), _FS_S, 'n', g3)]]
        else:       # valeur propre à chaque tranchée, dans la couleur du réseau
            toks = []
            for t, v in zip(pres, vals):
                toks.append([(t['tag'] + ' ', _FS_S, 'n', gris), (_lon(v), _FS_S, 'b', t['coul']),
                             ('  ', _FS_S, 'n', gris)])
            toks[-1][-1] = (' ' + _L('unite_m'), _FS_S, 'n', gris)
            sub, cur = [], []
            for tk in toks:
                if cur and _largeur_runs(cur + tk) > larg:
                    sub.append(cur)
                    cur = []
                cur = cur + tk
            sub.append(cur)
        couches.append(dict(kind='couche', code=code, titre=titre, sub=sub, coul=None))
    for t in T:
        nom_dn = ('%s ' % t['mat'] if t['mat'] else '') + 'Ø%d' % int(round(t['d'] * 1000))
        titre = [(_L('conduite', tag=t['tag']), _FS_T, 'b', _NOIR),
                 (' · ' + nom_dn, _FS_T, 'n', '#666666')]
        sub = [[(_L('d_ext', d=_lon(t['d'])) + '  ·  ' + _L('fe') + ' ', _FS_S, 'n', g3),
                (_fr(t['fe']), _FS_S, 'b', t['coul'])]]
        pipes.append(dict(kind='pipe', titre=titre, sub=sub, coul=t['coul']))
    return couches, pipes


def _hauteur_entree(e):
    return _PAS_LEG + _PAS_LIGNE * (max(1, len(e['sub'])) - 1)


def _plan_legende(T, W):
    """Répartit les entrées en colonnes sur toute la largeur, le moins de lignes possible.

    Retourne (colonnes, hauteur utile depuis la 1re ligne de base, largeur de colonne).
    """
    nl = len(set(c for t in T for c in t['L']))
    npipe = len(T)
    lignes = 2
    while True:
        ncol = (nl + lignes - 1) // lignes + (npipe + lignes - 1) // lignes
        colw = (W - 2 * _MARGIN_MM) / float(ncol)
        couches, pipes = _entrees_legende(T, colw)
        larg_max = max(_largeur_runs(e['titre']) for e in couches + pipes)
        if colw >= larg_max + _VIGN_W + 5.0 or lignes >= max(nl, npipe):
            break
        lignes += 1
    cols = []
    for lst in (couches, pipes):
        for i in range(0, len(lst), lignes):
            cols.append(lst[i:i + lignes])
    haut = 0.0
    for col in cols:
        y = 0.0
        for e in col:
            e['dy'] = y
            y += _hauteur_entree(e)
        last = col[-1]
        haut = max(haut, last['dy'] + _SOUS_DY + _PAS_LIGNE * (len(last['sub']) - 1) + .9)
    return cols, haut, colw


def _plan_legende_droite(T, colw, replier):
    """Légende en une colonne verticale de largeur ``colw`` : couches puis conduites (même
    contenu qu'en bas). Avec ``replier``, le matériau (gris) de chaque titre passe sur la ligne
    de détail (colonne plus étroite, agencement homogène). Retourne (entrées avec 'dy', hauteur utile depuis la 1re
    ligne de base, ok) ; ok = chaque ligne rentre sans réduction de police."""
    larg = colw - (_VIGN_W + 2.0) - 2.0
    couches, pipes = _entrees_legende(T, colw)
    for e in couches + pipes:
        if replier and len(e['titre']) > 1:
            t, sz, g, c = e['titre'][1]
            e['titre'] = e['titre'][:1]
            e['sub'] = [[(t.replace(' · ', '', 1), _FS_S, g, c)]] + e['sub']
    ok = all(_largeur_runs(e['titre']) <= larg and all(_largeur_runs(l) <= larg for l in e['sub'])
             for e in couches + pipes)
    entrees, y = [], 0.0
    for lst in (couches, pipes):
        if lst and entrees:
            y += 3.0
        for e in lst:
            e['dy'] = y
            y += _hauteur_entree(e)
            entrees.append(e)
    last = entrees[-1]
    haut = last['dy'] + _SOUS_DY + _PAS_LIGNE * (len(last['sub']) - 1) + .9
    return entrees, haut, ok


def _variantes_legende_droite(T):
    """Largeurs de colonne essayées : naturelle (titres sur une ligne), puis la plus étroite
    où tout reste lisible (matériaux repliés). Liste de (colw, entrées, haut)."""
    res = []
    for replier in (False, True):
        colw = 40.0
        while colw < 120.0:
            ent, haut, ok = _plan_legende_droite(T, colw, replier)
            if ok:
                break
            colw += 0.5
        if not res or colw < res[-1][0] - 1e-6:
            res.append((colw, ent, haut))
    return res


def _dessiner_entree(p, e, cx, y, colw):
    """Une entrée de légende : vignette (motif ou anneau), titre, lignes de détail."""
    if e['kind'] == 'couche':      # vignette de motif
        p.motif(cx, y - 2.3, _VIGN_W, _VIGN_H, e['code'], z=2)
        p.rect(cx, y - 2.3, _VIGN_W, _VIGN_H, fill='none', stroke=_GRIS, sw=.15, z=3)
    else:                          # vignette anneau coloré
        p.circle(cx + _VIGN_W / 2.0, y + .3, 2.3, fill='#FFFFFF', stroke=e['coul'], sw=.55, z=5)
    xt_ = cx + _VIGN_W + 2.0
    larg = colw - (_VIGN_W + 2.0) - 2.0
    p.text(xt_, y - .3, _ajuster_runs(e['titre'], larg))
    for li, ligne in enumerate(e['sub']):
        p.text(xt_, y + _SOUS_DY + _PAS_LIGNE * li, _ajuster_runs(ligne, larg))


def _etaler(ys, pas, y_min, y_max):
    """Positions d'étiquettes triées : écart mini `pas`, bornées à [y_min, y_max]."""
    out = []
    for i, y in enumerate(ys):
        out.append(max(y, y_min) if i == 0 else max(y, out[-1] + pas))
    if out and out[-1] > y_max:
        out[-1] = y_max
        for i in range(len(out) - 2, -1, -1):
            out[i] = min(out[i], out[i + 1] - pas)
    return out


def _segments_epaisseur(t):
    """Chaîne d'épaisseurs d'une tranchée, de haut en bas : [(z_haut, z_bas, épaisseur)].

    Bornes = limites des couches réellement dessinées (écrêtées au TN et au fond) et
    sommet de la conduite : chaussées, remblai, enrobage au-dessus de la conduite, Ø de
    la conduite, lit de pose. La somme retombe sur la profondeur totale."""
    zt, zf = t['tn'], t['fond']
    bornes = set([zt, zf, min(max(t['fe'] + t['d'], zf), zt)])
    for (yb, yh, *_r) in t['layers']:
        bornes.add(min(max(yb, zf), zt))
        bornes.add(min(max(yh, zf), zt))
    zs = sorted(bornes, reverse=True)
    return [(a, b, a - b) for a, b in zip(zs, zs[1:]) if a - b > .004]


def _plan_epaisseurs(t, segs, K, fs_p):
    """Place la chaîne d'épaisseurs dans la tranchée, le long de la paroi gauche.

    Retourne None si la tranchée est trop étroite (pas de chaîne, comportement
    ancien), sinon un dict : positions de la chaîne (xc), de la colonne de valeurs
    (cx), de la cote « Prof. totale » (xt, cx_txt) et, pour chaque valeur, son
    ordonnée centrée dans la couche (yid), son ordonnée finale (y, décalée si la
    couche est trop fine pour son texte) et sa largeur."""
    ytn, yf = t['yTN'], t['yF']
    pipe = (t['pxm'] - t['R'], t['pxm'] + t['R'], t['yc'] - t['R'], t['yc'] + t['R'])
    for fsv in (2.2, 2.0, 1.8, 1.6):
        em = fsv * _COEF_TEXTE
        th = em * .72                                  # hauteur des chiffres
        txts = [_lon(v) for _a, _b, v in segs]
        ws = [_tw(x, fsv) + 1.0 for x in txts]
        wv = max(ws) * 1.10 + .4                       # +10 % : hinting à l'écran
        xc = t["px0"] + 1.5
        xv0 = xc + .9
        xt = xv0 + wv + .9
        cx_txt = xt + .8 + .78 * fs_p * _COEF_TEXTE
        if cx_txt + .6 + .4 > t['px1']:
            continue
        pas = th + .8
        yid = [ytn + (t['tn'] - (a + b) / 2.0) * K for a, b, _v in segs]
        lo, hi = ytn + th / 2.0 + .3, yf + 2.0 - th / 2.0
        ys = _etaler(yid, pas, lo, hi)
        if ys[0] < lo - 1e-6 or any(ys[i + 1] - ys[i] < pas - .05 for i in range(len(ys) - 1)):
            continue
        cx = xv0 + wv / 2.0
        items, gene = [], False
        for x, w, y, y0 in zip(txts, ws, ys, yid):
            rect = (cx - w / 2, cx + w / 2, y - th / 2 - .4, y + th / 2 + .4)
            if rect[1] > pipe[0] - .3 and rect[0] < pipe[1] + .3 and rect[3] > pipe[2] and rect[2] < pipe[3]:
                gene = True                             # empiète sur la conduite
                continue
            items.append(dict(txt=x, w=w, y=y, yid=y0))
        if gene and fsv > 1.6:
            continue                                    # police plus petite : tout tient peut-être
        return dict(fs=fsv, th=th, em=em, xc=xc, cx=cx, xt=xt, cx_txt=cx_txt, items=items)
    return None


# ------------------------------------------------------------------ dessin de la page

def _params_cartouche(T, crossings, nom_projet, w_mm):
    """Arguments communs de l'en-tête et du pied (tools/cartouche_mpl) pour ce dessin.

    Titre : « Coupe transversale — Réseaux EU · EP · AEP » (réseaux présents seulement) ;
    sous-titre : projet, noms de regards (comme l'ancien titre), nombre de tranchées,
    profondeur maximale."""
    langue = _langue_courante()
    codes = []
    for t in T:
        if t['reseau'] and t['reseau'] not in codes:
            codes.append(t['reseau'])
    reseaux = [{'code': c} for c in codes]
    if reseaux:
        res = cart.segments_reseaux(reseaux, langue=langue)
        mot = _L('reseau_s' if len(reseaux) == 1 else 'reseaux_p')
        # sur page étroite (portrait) l'en-tête tronquerait le titre : formulations de plus en
        # plus courtes, on garde la première qui tient (les réseaux restent toujours en entier)
        titre = cart.titre_qui_tient(
            [[(_L('titre_transv'), 'b', cart.NOIR), (mot, 'b', cart.NOIR)] + res,
             [(_L('titre_transv'), 'b', cart.NOIR)] + res,
             [(_L('titre_court'), 'b', cart.NOIR)] + res],
            w_mm, projet=nom_projet, date=datetime.date.today().strftime('%d/%m/%Y'),
            reseaux=reseaux, mx=_MARGIN_MM, langue=langue)
    else:
        titre = [(i18n.tr('ct_coupe_defaut'), 'b', cart.NOIR)]
    gris = '#333333'
    sous = [(cart.texte('projet', langue) + ' ', 'n', gris), (nom_projet, 'b', gris)]
    noms = _ordered_regard_names(crossings)
    if noms:
        sous.append((' ·\u00a0' + ' ·\u00a0'.join(noms), 'n', gris))
    if T:
        sous.append((' ·\u00a0' + _L('tranchee_1' if len(T) == 1 else 'tranchee_n', n=len(T)), 'n', gris))
        sous.append((' ·\u00a0' + _L('prof_max', v=_lon(max(t['tn'] - t['fond'] for t in T))), 'n', gris))
    date = datetime.date.today().strftime('%d/%m/%Y')
    entete = dict(titre_segments=titre, sous_titre_segments=sous, projet=nom_projet, date=date,
                  reseaux=reseaux, mx=_MARGIN_MM, langue=langue)
    pied = dict(projet=nom_projet, objet_segments=titre, date=date, mx=_MARGIN_MM, langue=langue,
                projet_court=nom_projet)
    return entete, pied


def _bande_echelle(p, W, M, y, scale):
    """Notes (altitudes / cotes) à gauche et échelle graphique à droite, juste au-dessus du pied.
    y = haut de la bande (_BANDE_MM de haut)."""
    gy = y + 2.6
    p.text(M, gy + 1.2, [(_L('notes1') + ' · ' + _L('notes2'), 2.0, 'n', _GRIS)])
    for total in (50, 20, 10, 5, 2, 1, .5, .2, .1):
        if total * 1000.0 / scale <= 30.0:
            break
    long_mm = total * 1000.0 / scale
    gx = W - M - 4.0 - long_mm
    sg = long_mm / 5.0
    for i in range(5):
        p.rect(gx + i * sg, gy, sg, 1.2, fill=_NOIR if i % 2 == 0 else '#FFFFFF',
               stroke=_NOIR, sw=.15, z=3)
    p.text(gx, gy - .6, [('0', 1.8, 'n', '#333333')], 'middle')
    lab = (_fr(total, 1) if total < 1 else '%d' % total) + ' m'
    p.text(gx + long_mm, gy - .6, [(lab, 1.8, 'n', '#333333')], 'middle')


def _dessiner_coupe(fig, crossings, config, cle_format, W, H, k, nom_projet, echelle=None, ecran=False):
    """Trace la coupe sur `fig` ; retourne (dénominateur d'échelle, tient_sur_la_feuille).

    echelle : None = automatique (première échelle de _NICE_SCALES où dessin + légende
              tiennent) ; sinon l'échelle imposée, respectée même si le dessin déborde
              (le débordement reste visible, la feuille est alors cerclée de rouge).
    ecran   : True pour l'aperçu (fond gris autour de la feuille blanche).
    """
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(0, H)
    ax.set_aspect('equal', adjustable='box')
    ax.set_anchor('C')
    ax.axis('off')
    fig.set_facecolor('#dcdcdc' if ecran else '#ffffff')
    p = _Page(ax, W, H, k, _module_motifs())

    T = _preparer_tranchees(crossings, config)
    M = _MARGIN_MM

    fmt_court = cle_format.split('_')[0].upper()
    ent_kw, pied_kw = _params_cartouche(T, crossings, nom_projet, W)
    if not T:
        cart.dessiner_entete(ax, W, _HAUT_MM, p.k, h_page=H, **ent_kw)
        cart.dessiner_pied(ax, W, H - _BAS_PAGE_MM, p.k, h_page=H,
                           echelle_txt=cart.echelle_segments(_NICE_SCALES[0], fmt_court), **pied_kw)
        p.flush()
        return _NICE_SCALES[0], True
    h_ent = cart.hauteur_entete(W, **ent_kw)
    h_pied = cart.hauteur_pied(W, echelle_txt=cart.echelle_segments(20, fmt_court), **pied_kw)
    y_corps = _HAUT_MM + h_ent               # bas de l'en-tête (filet compris)

    # ── Légende (sa hauteur conditionne l'échelle) ───────────────────────
    cols_leg, haut_leg, colw = _plan_legende(T, W)          # variante en bas (3 colonnes)
    var_d = _variantes_legende_droite(T)                   # variantes en colonne à droite
    LEG_SEP, LEG_TOP = 21.0 + 2.0 * _COEF_TEXTE, 3.0 + 1.5 * _COEF_TEXTE   # sous le point bas : filet, 1re ligne
    TAG_TOP = 1.8 + 2.6 * 1.4 * _COEF_TEXTE   # haut de l'étiquette de réseau au-dessus du TN

    # ── Niveaux repères de la règle (largeur de la zone gauche) ──────────
    groupes_tn = {}
    for t in T:
        groupes_tn.setdefault(round(t['tn'], 2), []).append(t)
    nivs = []         # (kind, z, couleur, libellé)
    for tnv, ts in sorted(groupes_tn.items(), reverse=True):
        lab = _L('tn') + ('' if len(groupes_tn) == 1 else ' · ' + ','.join(x['tag'] for x in ts))
        nivs.append(('tn', ts[0]['tn'], _NOIR, lab))
    for t in T:
        nivs.append(('fe', t['fe'], t['coul'], _L('fe') + ' · ' + t['tag']))
        nivs.append(('fond', t['fond'], _NOIR, _L('fond') + ' · ' + t['tag']))
    FS_N, FS_NL = 2.5, 2.2
    larg_niv = max(_tw(_fr(z), FS_N, True) + _tw('  ' + lab, FS_NL) for _k, z, _c, lab in nivs)
    lz = max(32.0, 9.7 + larg_niv + 3.5)            # xR -> début des tranchées
    x_ruler = M + 14.0

    somme_w = sum(t['w'] for t in T)
    tn_max = max(t['tn'] for t in T)
    fond_min = min(t['fond'] for t in T)

    def _geom(S, var=None):
        droite = var is not None
        K = 1000.0 / S
        X0 = x_ruler + lz
        for maj in (50, 100, 250, 500, 1000, 2000, 5000):
            if maj * K / 1000.0 >= 11.0:
                break
        minor = maj // 5
        ztop_mm = int(math.ceil((tn_max * 1000 + 10) / float(minor) - 1e-9)) * minor
        zbot_mm = int(math.floor((fond_min * 1000 - 10) / float(minor) + 1e-9)) * minor
        ztop = ztop_mm / 1000.0
        y0 = y_corps + 2.0 + TAG_TOP - (ztop - tn_max) * K    # étiquettes de tranchée sous l'en-tête
        deep = y0 + (ztop - fond_min) * K
        if droite:      # légende en colonne à droite : le dessin ne garde que ses cotes sous lui
            bas = deep + _DIMS_BAS
            x_fin = X0 + somme_w * K + 3.5
            x_req = x_fin + _LEG_GAP_COL + var[0]
        else:           # légende sur toute la largeur sous le dessin
            bas = deep + LEG_SEP + LEG_TOP + haut_leg
            x_fin = X0 + somme_w * K + 8.0
            x_req = x_fin
        return dict(S=S, K=K, X0=X0, maj=maj, minor=minor, ztop=ztop, ztop_mm=ztop_mm,
                    zbot_mm=zbot_mm, y0=y0, deep=deep, bas=bas, x_fin=x_fin, x_req=x_req,
                    droite=droite, var=var)

    lim_bas = H - _BAS_PAGE_MM - h_pied - _BANDE_MM - 0.5

    def _tient(gg):
        return gg['x_req'] <= W - M + 1e-6 and gg['bas'] <= lim_bas + 1e-6

    def _colonne(S):
        """Géométrie avec légende en colonne à droite (largeur naturelle, puis la plus étroite
        lisible) si le dessin et elle tiennent à cette échelle sous l'en-tête, sinon None."""
        for var in var_d:
            g1 = _geom(S, var)
            if _tient(g1) and y_corps + 3.0 + _LEG_TITRE_H + var[2] <= lim_bas:
                return g1
        return None

    def _choisir(S):
        """Colonne à droite si elle tient à cette échelle, sinon légende en bas."""
        return _colonne(S) or _geom(S)

    if echelle:
        g = _choisir(int(echelle))
    else:
        # Auto : première échelle où le dessin tient avec la légende en bas ; la colonne de
        # droite est préférée même si elle coûte un cran d'échelle (A3 paysage : 1:15 au lieu
        # de 1:10, facteur <= 1,55), jamais davantage (A4 portrait : légende en bas).
        g = None
        for S in _NICE_SCALES:
            g = _geom(S)
            if _tient(g):
                break
        if _tient(g):
            s_bas = g['S']
            for S in [x for x in _NICE_SCALES if x <= s_bas * 1.55]:     # au plus ~un cran de perte
                gc = _colonne(S)
                if gc is not None:
                    g = gc
                    break
    scale, K = g['S'], g['K']
    tient = _tient(g)

    # centrage : horizontal (l'ensemble) et vertical (reste de page)
    droite = g['droite']
    x_zone = W - M - ((_LEG_GAP_COL + g['var'][0]) if droite else 0.0)     # fin de la zone du dessin
    dx = max(0.0, (x_zone - g['x_fin'])) / 2.0
    dy = max(0.0, lim_bas - g['bas']) / 2.0
    x_ruler += dx
    X0 = g['X0'] + dx
    y0 = g['y0'] + dy
    ztop = g['ztop']

    def Xm(v):          # mètres de tranchée -> mm page
        return X0 + v * K

    def Yz(z):          # altitude -> mm page
        return y0 + (ztop - z) * K

    for t in T:
        t['px0'], t['px1'], t['pxm'] = Xm(t['x0']), Xm(t['x1']), Xm(t['xm'])
        t['R'] = t['d'] * K / 2.0
        t['yTN'], t['yF'], t['yFE'] = Yz(t['tn']), Yz(t['fond']), Yz(t['fe'])
        t['yc'] = Yz(t['fe'] + t['d'] / 2.0)
    deep = max(t['yF'] for t in T)
    x1_last = T[-1]['px1']
    xg = x_ruler + 5.0
    x_end = x1_last + (3.0 if droite else 7.0)

    # ── Feuille : fond (aperçu) ou contour rouge (ne tient pas) ──────────
    H_c = H                                   # bas de page où se place le cartouche
    if not tient:
        # Le débordement reste visible : l'axe s'agrandit, polices et traits sont réduits
        # d'autant (pour rester proportionnels), le cartouche descend sous la légende.
        x_ext = max(W, g['x_fin'] + 2.0)
        H_c = max(H, g['bas'] + .5 + _BANDE_MM + h_pied + _BAS_PAGE_MM)
        p.k = k * min(W / x_ext, H / H_c)
        ax.set_xlim(0, x_ext)
        ax.set_ylim(H - H_c, H)
    cart.dessiner_entete(ax, W, _HAUT_MM, p.k, h_page=H, **ent_kw)
    if ecran:
        p.rect(0, 0, W, H, fill='#FFFFFF', stroke='#b5b5b5', sw=.2, z=0)
    if not tient:
        for (a, b, c_, d_) in ((0, 0, W, 0), (W, 0, W, H), (W, H, 0, H), (0, H, 0, 0)):
            p.seg(a, b, c_, d_, '#C62828', .5, z=12, dash=(3, 2))

    # ── Terrain naturel hachuré de part et d'autre et sous chaque tranchée ─
    p.motif(xg, T[0]['yTN'], T[0]['px0'] - xg, T[0]['yF'] + 5.0 - T[0]['yTN'], 'tn', z=2)
    for t in T:
        p.motif(t['px0'], t['yF'], t['px1'] - t['px0'], 5.0, 'tn', z=2)
    p.motif(x1_last, T[-1]['yTN'], x_end - x1_last, T[-1]['yF'] + 5.0 - T[-1]['yTN'], 'tn', z=2)

    # ── Corps des tranchées : couches hachurées ──────────────────────────
    for t in T:
        w_mm = t['px1'] - t['px0']
        for (yb, yh, _nom, _ep, mat, code) in t['layers']:
            ytop, yb_mm = max(Yz(yh), t['yTN']), min(Yz(yb), t['yF'])
            p.motif(t['px0'], ytop, w_mm, yb_mm - ytop, code, z=2,
                    fallback=MATERIAU_REMBLAI_COLORS.get(mat, '#f5f5f5'))
        for (yb, yh, *_r) in t['layers']:
            for zlim in (yb, yh):
                yy = Yz(zlim)
                if t['yTN'] + .05 < yy < t['yF'] - .05:
                    p.seg(t['px0'], yy, t['px1'], yy, _GRIS, .15, z=3)
        # génératrice supérieure de la conduite (trait de rappel)
        y_gen = Yz(t['fe'] + t['d'])
        if y_gen > t['yTN'] + .5:
            p.seg(t['px0'] + 1.5, y_gen, t['px1'] - 1.5, y_gen, '#7A6230', .15, z=3,
                  dash=(.7, .5))

    # ── Règle d'altitudes NGF ────────────────────────────────────────────
    xR = x_ruler
    yz_top, yz_bot = Yz(g['ztop_mm'] / 1000.0), Yz(g['zbot_mm'] / 1000.0)
    p.text(xR - 13.0, (yz_top + yz_bot) / 2.0 + _tw(i18n.tr('ct_axe_altitude'), 2.5) / 2.0,
           [(i18n.tr('ct_axe_altitude'), 2.5, 'n', '#444444')], rot=True)
    p.seg(xR, yz_top, xR, yz_bot, _NOIR, .3)
    for i in range(g['zbot_mm'], g['ztop_mm'] + 1, g['minor']):
        y = Yz(i / 1000.0)
        maj = (i % g['maj']) == 0
        p.seg(xR, y, xR + (3 if maj else 1.5), y, _NOIR, .3 if maj else .18)
        if maj:
            p.text(xR - 1.4, y + .8 * _COEF_TEXTE, [(_fr(i / 1000.0, 2), 2.3, 'n', '#333333')], 'end')

    # niveaux repères : TN, FE et fond de fouille de chaque tranchée.
    # Les libellés sont étalés (pas mini 3,7 mm) entre le haut de la règle et la
    # légende ; s'il y en a trop, le pas se resserre puis les fonds de fouille
    # secondaires perdent leur texte (le triangle reste à son altitude).
    items = sorted([(Yz(z), kd, col, z, lab) for kd, z, col, lab in nivs], key=lambda a: a[0])
    y_min, y_max = yz_top + 1.0, deep + LEG_SEP - 2.5
    pas0 = 3.7 * _COEF_TEXTE
    pas, etiquetes = pas0, set(range(len(items)))
    while True:
        idx = sorted(etiquetes)
        ty = _etaler([items[i][0] for i in idx], pas, y_min, y_max)
        if not ty or ty[0] >= y_min - 1e-6:
            break
        if pas > 2.7:
            pas -= .2
            continue
        sec = [i for i in idx if items[i][1] == 'fond'][:-1] or [i for i in idx if items[i][1] == 'fe']
        if not sec:
            break
        etiquetes.discard(sec[0])
    pos = dict(zip(idx, ty))
    fsn = max(.75, min(1.0, pas / pas0))
    for i, (y, kd, col, z, lab) in enumerate(items):
        if kd == 'tn':
            p.seg(xR, y, xg, y, '#555555', .2, z=6, dash=(1, .6))
        else:
            p.seg(xR, y, xR + 5.5, y, col, .2, z=6, dash=(1, .6))
        p.tri(xR + 7.2, y, col)
        if i not in pos:
            continue
        yy = pos[i]
        wtxt = (_tw(_fr(z), FS_N, True) + _tw('  ' + lab, FS_NL)) * fsn
        p.rect(xR + 9.0, yy - 3.1 * _COEF_TEXTE * fsn, wtxt + 1.4, 3.8 * _COEF_TEXTE * fsn, fill='#FFFFFF', alpha=.92, z=8)
        p.text(xR + 9.7, yy - .9 * _COEF_TEXTE * fsn, [(_fr(z), FS_N * fsn, 'b', col),
                                         ('  ' + lab, FS_NL * fsn, 'n', '#555555')], z=10)

    # ── Conduites ────────────────────────────────────────────────────────
    for t in T:
        R, xm, yc = t['R'], t['pxm'], t['yc']
        r = max(R - .35, .3)
        p.circle(xm, yc, r, fill='#FFFFFF', stroke=t['coul'],
                 sw=.7 if R >= 3 else (.45 if R >= 1.5 else .4), z=5)
        lab = 'Ø%d' % int(round(t['d'] * 1000))
        fs = min(2.6, R * .5) if R >= 3 else 1.6
        while fs > 1.15 and _tw(lab, fs, True) > 1.85 * r:
            fs -= .1
        if _tw(lab, fs, True) <= 1.85 * r:
            p.text(xm, yc + fs * _COEF_TEXTE * .36, [(lab, fs, 'b', t['coul'])], 'middle', z=6)
        p.tri(xm, t['yFE'] - .1, t['coul'], .55, z=6)

    # ── Parois noires fines (sans blindage) et ligne de TN épaisse ───────
    for t in T:
        p.poly([(t['px0'], t['yTN']), (t['px0'], t['yF']), (t['px1'], t['yF']),
                (t['px1'], t['yTN'])], _NOIR, .3, z=6)
        p.seg(t['px0'], t['yTN'], t['px1'], t['yTN'], _NOIR, .4, z=6.5)
    p.seg(xg, T[0]['yTN'], T[0]['px0'], T[0]['yTN'], _NOIR, .4, z=6.5)
    p.seg(x1_last, T[-1]['yTN'], x_end, T[-1]['yTN'], _NOIR, .4, z=6.5)

    # ── Étiquette de réseau (rectangle coloré) en tête de tranchée ───────
    for i, t in enumerate(T):
        placed = False
        for fs in (2.6, 2.0):
            w = _tw(t['tag'], fs, True) + 2.0
            lo = t['px0'] + .3 if i > 0 else -1e9
            hi = t['px1'] - .3 if i < len(T) - 1 else 1e9
            for x in ((t['pxm'] - w / 2.0), t['px0'] + .6, t['px1'] - .6 - w):
                if x < lo or x + w > hi:
                    continue
                p.ntag(x, t['yTN'] - 1.8 - fs * 1.4 * _COEF_TEXTE, t['tag'], t['coul'], fs)
                placed = True
                break
            if placed:
                break

    # ── Chaînes de cotes en hauteur par tranchée : épaisseurs des couches + profondeur totale ──
    FS_P = 2.6
    for t in T:
        libre = (t['pxm'] - t['R']) - t['px0'] - 1.0       # bande libre à gauche de la conduite
        prof = t['tn'] - t['fond']
        lab = _L('prof_totale', v=_lon(prof))
        segs = _segments_epaisseur(t)
        plan = _plan_epaisseurs(t, segs, K, FS_P) if segs else None
        if plan:
            xc, xt, cx_txt = plan['xc'], plan['xt'], plan['cx_txt']
            chaine = True
        elif libre >= 5.5:
            xc, xt, cx_txt, chaine = None, t['px0'] + 2.5, t['px0'] + 2.5 + 2.9, False
        else:
            xt = t['px0'] + max(1.0, libre * .4)
            xc, cx_txt, chaine = None, xt + 2.9, False
        if chaine:
            bnds = sorted(set([round(t['tn'] - a, 3) for a, _b, _v in segs]
                              + [round(t['tn'] - b, 3) for _a, b, _v in segs]))
            for bb in bnds:
                yb = t['yTN'] + bb * K
                p.seg(t['px0'], yb, xc + 2, yb, '#888888', .13, z=3.5, dash=(.5, .4))
            p.seg(xc, t['yTN'], xc, t['yF'], _NOIR, .18, z=3.5)
            for bb in bnds:
                p.tick(xc, t['yTN'] + bb * K)
            for it in plan['items']:
                if abs(it['y'] - it['yid']) > .5:           # valeur décalée : trait de rappel
                    p.seg(xc, it['yid'], plan['cx'] - it['w'] / 2, it['y'], '#666666', .13, z=3.6)
            for it in plan['items']:
                p.rect(plan['cx'] - it['w'] / 2, it['y'] - plan['th'] / 2 - .4, it['w'],
                       plan['th'] + .8, fill='#FFFFFF', alpha=.9, z=8)
                p.text(plan['cx'], it['y'] + plan['em'] * .36,
                       [(it['txt'], plan['fs'], 'n', '#000000')], 'middle', z=10)
        p.seg(xt, t['yTN'], xt, t['yF'], _NOIR, .18, z=3.5)
        for y in (t['yTN'], t['yF']):
            p.tick(xt, y)
            p.seg(t['px0'], y, xt + 2, y, '#888888', .13, z=3.5, dash=(.5, .4))
        # texte vertical ; si la conduite le gêne (tranchée étroite), au-dessus d'elle ;
        # si la place manque, police réduite puis la seule valeur
        y_haut = t['yTN'] + 1.0
        y_bas = t['yF'] - 1.0
        if cx_txt + .6 > t['pxm'] - t['R'] - .3:
            y_bas = min(y_bas, t['yc'] - t['R'] - 1.0)
        for lab_i in (lab, _lon(prof) + ' m'):
            fs = FS_P
            wl = _tw(lab_i, fs, True)
            while wl > (y_bas - y_haut) and fs > 1.7:
                fs -= .1
                wl = _tw(lab_i, fs, True)
            if wl <= (y_bas - y_haut):
                gy = (y_haut + y_bas) / 2.0
                p.rect(cx_txt - fs * _COEF_TEXTE * .78, gy - wl / 2 - .6, fs * _COEF_TEXTE * .78 + .6, wl + 1.2,
                       fill='#FFFFFF', alpha=.93, z=8)
                p.text(cx_txt, gy + wl / 2, [(lab_i, fs, 'b', '#000000')], rot=True)
                break

    # ── Cotes de largeur à tirets obliques ───────────────────────────────
    yc1, yc2 = deep + 7.6 + .6 * (_COEF_TEXTE - 1) * 5, deep + 13.0 + 1.6 * (_COEF_TEXTE - 1) * 5
    occ = _Occupation()
    for t in T:
        d = t['d']
        e1 = (t['w'] - d) / 2.0
        R, xm = t['R'], t['pxm']
        xs = [t['px0'], xm - R, xm + R, t['px1']]
        vals = [e1, d, e1]
        ystart = t['yF'] + 5.3
        for x in xs:
            p.seg(x, ystart, x, (yc2 + 1) if x in (t['px0'], t['px1']) else (yc1 + 1),
                  '#777777', .13, z=3)
        p.seg(t['px0'], yc1, t['px1'], yc1, _NOIR, .18)
        for x in xs:
            p.tick(x, yc1)
        p.seg(t['px0'], yc2, t['px1'], yc2, _NOIR, .18)
        p.tick(t['px0'], yc2)
        p.tick(t['px1'], yc2)
        for j, v in enumerate(vals):
            est_d = j == 1
            tx = ('Ø ' if est_d else '') + _lon(v)
            x = (xs[j] + xs[j + 1]) / 2.0
            for fs in (2.2, 1.7):
                w = _tw(tx, fs, est_d)
                ok = False
                for dy_ in (-.8, 2.9 * _COEF_TEXTE):                       # au-dessus puis sous le trait
                    yy = yc1 + dy_
                    rect = (x - w / 2, x + w / 2, yy - fs * _COEF_TEXTE * .75, yy + .3)
                    if occ.libre(*rect):
                        occ.prendre(*rect)
                        p.text(x, yy, [(tx, fs, 'b' if est_d else 'n',
                                        t['coul'] if est_d else '#000000')], 'middle')
                        ok = True
                        break
                if ok:
                    break
        # largeur totale sous la chaîne
        tot = _lon(t['w']) + ' m'
        xm_t = t['pxm']
        fait = False
        for fs, dy_ in ((2.7, 3.4 * _COEF_TEXTE), (2.1, 3.4 * _COEF_TEXTE), (2.7, 9.0), (1.9, 9.0)):
            w = _tw(tot, fs, True)
            rect = (xm_t - w / 2, xm_t + w / 2, yc2 + dy_ - fs * _COEF_TEXTE * .75, yc2 + dy_ + .3)
            if occ.libre(*rect):
                occ.prendre(*rect)
                p.text(xm_t, yc2 + dy_, [(tot, fs, 'b', '#000000')], 'middle')
                if dy_ == 3.4 * _COEF_TEXTE:
                    wmm = t['px1'] - t['px0']
                    for cap in (_L('largeur_tranchee'), _L('largeur_court')):
                        wc = _tw(cap, 2.15)
                        rc = (xm_t - wc / 2, xm_t + wc / 2, yc2 + 6.6 - 1.6 * _COEF_TEXTE, yc2 + 6.9)
                        if wc <= wmm - .8 and occ.libre(*rc):
                            occ.prendre(*rc)
                            p.text(xm_t, yc2 + 6.6, [(cap, 2.15, 'n', '#555555')], 'middle')
                            break
                fait = True
                break
        if not fait:
            p.text(xm_t, yc2 + 9.0, [(tot, 1.7, 'b', '#000000')], 'middle')

    # ── Légende commune (sans numéros) : colonne à droite, sinon sous le dessin ──
    if droite:
        colw_d, ent_d, haut_d = g['var']
        x_l = W - M - colw_d
        y_l = max(y_corps + 3.0, min(y0 - TAG_TOP, lim_bas - _LEG_TITRE_H - haut_d))
        p.text(x_l, y_l + 3.4, [(_L('legende'), 3.0, 'b', _NOIR)])
        p.seg(x_l, y_l + 5.4, W - M, y_l + 5.4, '#BBBBBB', .2, z=3)
        for e in ent_d:
            _dessiner_entree(p, e, x_l, y_l + _LEG_TITRE_H + e['dy'], colw_d)
    else:
        y_sep = deep + LEG_SEP
        p.seg(M, y_sep, W - M, y_sep, '#BBBBBB', .2, z=3)
        ly = y_sep + LEG_TOP
        for ci, col in enumerate(cols_leg):
            for e in col:
                _dessiner_entree(p, e, M + 1.0 + ci * colw, ly + e['dy'], colw)

    # ── Cartouche (bas de page, pleine largeur) ──────────────────────────
    y_pied = H_c - _BAS_PAGE_MM
    cart.dessiner_pied(ax, W, y_pied, p.k, h_page=H, echelle_txt=cart.echelle_segments(scale, fmt_court),
                       **pied_kw)
    _bande_echelle(p, W, M, y_pied - h_pied - _BANDE_MM, scale)

    p.flush()
    return scale, tient


def _visible(dlg):
    try:
        return bool(dlg.isVisible())
    except Exception:
        return False


def _k_police(dlg, w_mm, h_mm):
    """Facteur d'affichage : 1 hors écran/à l'export, sinon page affichée / page papier."""
    try:
        if not dlg.isVisible():
            return 1.0
        fw, fh = dlg.figure.get_size_inches()
        k = min(fw / (w_mm / 25.4), fh / (h_mm / 25.4))
        return max(0.4, min(k, 2.0))
    except Exception:
        return 1.0


# ------------------------------------------------------------------ dialog

class CoupeTransversaleDialog(QDialog):

    def __init__(self, crossings, config, parent=None, cut_line_pts=None):
        super().__init__(parent)
        self.crossings      = crossings
        self.config         = config
        self._scale         = None
        # cut_line_pts : paramètre conservé pour les appelants (coupe_transversale_tool) ;
        # la feuille ne comporte plus de plan de situation, il n'est plus utilisé.
        self._cut_line_pts  = cut_line_pts or []
        self._k_dessin      = 1.0
        # Échelle d'impression choisie : None = auto (défaut à chaque ouverture, jamais
        # mémorisée). Lue par _refresh et transmise à _dessiner_coupe(echelle=...), donc
        # l'aperçu et les exports PDF/PNG (qui rappellent _refresh) l'utilisent tous.
        self._echelle_manuelle = None
        self._tient = True

        self.setWindowTitle(i18n.tr('ct_titre'))
        self.setMinimumSize(900, 580)
        self.resize(1100, 680)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)

        layout = QVBoxLayout(self)

        ctrl = QHBoxLayout()
        ctrl.addWidget(QLabel(i18n.tr('ct_format')))
        self.fmt_combo = QComboBox()
        for cle in PAPER_SIZES:
            self.fmt_combo.addItem(_libelle_format(cle), cle)
        self.fmt_combo.currentIndexChanged.connect(self._refresh)
        ctrl.addWidget(self.fmt_combo)
        ctrl.addSpacing(14)
        ctrl.addWidget(QLabel(_L('echelle_impr')))
        self.echelle_combo = QComboBox()
        self.echelle_combo.addItem(_L('auto'), None)
        for s_ in _ECHELLES_MANUELLES:
            self.echelle_combo.addItem('1/%d' % s_, s_)
        self.echelle_combo.currentIndexChanged.connect(self._on_echelle)
        ctrl.addWidget(self.echelle_combo)
        ctrl.addSpacing(14)
        self.lbl_scale = QLabel(i18n.tr('ct_echelle_vide'))
        ctrl.addWidget(self.lbl_scale)
        ctrl.addStretch()
        btn_pdf = QPushButton(i18n.tr('ct_export_pdf'))
        btn_pdf.clicked.connect(self._export_pdf)
        ctrl.addWidget(btn_pdf)
        btn_png = QPushButton(i18n.tr('ct_export_png'))
        btn_png.clicked.connect(self._export_png)
        ctrl.addWidget(btn_png)
        layout.addLayout(ctrl)

        # Avertissement discret (rouge) quand l'échelle choisie ne tient pas sur la feuille.
        self.lbl_avert = QLabel('')
        self.lbl_avert.setStyleSheet('color: #c62828; font-size: 8pt;')
        self.lbl_avert.setVisible(False)
        layout.addWidget(self.lbl_avert)

        self.figure = Figure()
        self.canvas = FigureCanvas(self.figure)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.canvas)
        self.canvas.mpl_connect('resize_event', self._on_resize)

        self._refresh()

    def _on_echelle(self, *_args):
        """Changement de la liste d'échelle : Auto (None) ou une échelle imposée."""
        self._echelle_manuelle = self.echelle_combo.currentData()
        self._refresh()

    def _on_resize(self, _event):
        """Redessine quand la page affichée change sensiblement de taille (polices à l'échelle)."""
        try:
            w_mm, h_mm = PAPER_SIZES[self.fmt_combo.currentData()]
            if abs(_k_police(self, w_mm, h_mm) - self._k_dessin) > 0.03:
                QTimer.singleShot(0, self._refresh)
        except Exception as _err:
            errlog.ignored(_err, "coupe_transversale_dialog._on_resize")

    # ------------------------------------------------------------------ dessin

    def _refresh(self, *_args, export=False):
        """Redessine la page ; export=True : polices à l'échelle papier (pas de rafraîchissement écran)."""
        cle = self.fmt_combo.currentData()
        w_mm, h_mm = PAPER_SIZES[cle]
        cart.HINTING = not export
        k = 1.0 if export else _k_police(self, w_mm, h_mm)
        self._k_dessin = k
        manuelle = getattr(self, '_echelle_manuelle', None)

        self.figure.clear()
        scale, tient = _dessiner_coupe(
            self.figure, self.crossings, self.config, cle, w_mm, h_mm, k, _nom_projet(),
            echelle=manuelle, ecran=(not export) and _visible(self))
        self._scale = scale
        self._tient = tient
        self.lbl_scale.setText(i18n.tr('ct_echelle', valeur=scale) + ' (' + _L(
            'manuelle' if manuelle else 'auto_min') + ')')
        avert = getattr(self, 'lbl_avert', None)
        if avert is not None:
            avert.setText('' if tient else _L('ne_tient_pas'))
            avert.setVisible(not tient)

        if not export:
            self.canvas.draw()

    # ------------------------------------------------------------------ export

    def _sauver_figure(self, path, fmt, dpi):
        """Enregistre la page à la taille papier (polices et traits à l'échelle 1)."""
        w_mm, h_mm = PAPER_SIZES[self.fmt_combo.currentData()]
        old_size = self.figure.get_size_inches().copy()
        self.figure.set_size_inches(w_mm / 25.4, h_mm / 25.4)
        try:
            self._refresh(export=True)
            self.figure.savefig(path, format=fmt, dpi=dpi, bbox_inches=None)
        finally:
            self.figure.set_size_inches(*old_size)
            self._refresh()

    def _export_pdf(self):
        default_name = _build_filename(self.crossings)
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.tr('ct_enregistrer_pdf'),
            default_name, i18n.tr('fic_pdf_court'))
        if not path:
            return

        self._sauver_figure(path, 'pdf', 150)

        from ..tools.notification import export_termine
        export_termine(i18n.tr('ct_export_pdf_titre'),
                       i18n.tr('msg_fichier_exporte',
                               fichier=os.path.basename(path)), path)

    def _export_png(self):
        default_name = _build_filename(self.crossings, ext="png")
        path, _ = QFileDialog.getSaveFileName(
            self, i18n.tr('ct_enregistrer_png'),
            default_name, i18n.tr('fic_png_court'))
        if not path:
            return

        self._sauver_figure(path, 'png', 300)

        from ..tools.notification import export_termine
        export_termine(i18n.tr('ct_export_png_titre'),
                       i18n.tr('msg_fichier_exporte',
                               fichier=os.path.basename(path)), path)
