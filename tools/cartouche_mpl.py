# -*- coding: utf-8 -*-
"""
tools/cartouche_mpl.py — En-tête et pied de page (cartouche) de la planche « coupe type », en matplotlib
=======================================================================================================

Transposition fidèle de ``planche_coupe_type_pdf._dessiner_entete`` / ``_dessiner_pied`` (ReportLab)
pour les dessins matplotlib du plugin (coupe transversale, dessinateur de tranchées composé).
Aucune dépendance à QGIS ni à ReportLab : seuls matplotlib et la bibliothèque standard.

Repère
------
Les fonctions dessinent dans un axes ``ax`` dont l'unité est le MILLIMÈTRE PAPIER, x vers la droite,
y vers le HAUT (xlim (0, W), ylim (0, H) ou (H - H_c, H)). Les arguments ``y0`` / ``y_bas`` sont en
mm DEPUIS LE HAUT de la page (origine en haut à gauche, y vers le bas, comme ``_Page`` du dialogue) ;
la conversion utilise ``h_page`` (par défaut : max(ax.get_ylim()), c'est-à-dire le haut de l'axes).

``k`` est le facteur d'affichage (1 à l'export ; page affichée / page papier à l'écran) : il multiplie
corps de police ET épaisseurs de trait (comme ``_Page.pt``). Les corps sont ceux de la planche PDF
(points papier : 17 pt le titre, 9 pt le sous-titre, 7,8 pt les cases du pied…) quel que soit le
format ; le titre, le sous-titre, le logo et la case « objet » rétrécissent seulement si la page est
trop étroite (portrait).

Segments de texte
-----------------
``titre_segments``, ``sous_titre_segments``, ``objet_segments`` : liste de ``(texte, style, couleur)``
avec style ``'n'`` (normal) ou ``'b'`` (gras) ; la taille est imposée par le module.
Réseaux : liste de ``{'code': 'EU', 'lib': 'Eaux usées' (facultatif), 'coul': '#E30613' (facultatif)}``
ou simples chaînes ``'EU'``.

API
---
    h = hauteur_entete(W, *, titre_segments, sous_titre_segments, projet, date, reseaux,
                       mx=12.0, logo='auto', langue='fr')
    h = dessiner_entete(ax, W, y0, k, *, titre_segments, sous_titre_segments, projet, date, reseaux,
                        coul_filet=None, mx=12.0, logo='auto', langue='fr', h_page=None)
        -> hauteur occupée (mm) depuis y0 : bloc d'en-tête + filet épais (compris) ; le contenu
           suivant peut commencer à y0 + h (+ marge). coul_filet None : couleur du réseau s'il n'y
           en a qu'un, anthracite sinon.

    h = hauteur_pied(W, *, projet, objet_segments, echelle_txt, date, indice='A', page='1 / 1',
                     projet_court=None, mx=12.0, langue='fr')
    h = dessiner_pied(ax, W, y_bas, k, *, projet, objet_segments, echelle_txt, date, indice='A',
                      page='1 / 1', projet_court=None, mx=12.0, langue='fr', h_page=None)
        -> hauteur occupée (mm) : le bloc va de y_bas - h à y_bas (y_bas = bas du texte de la ligne
           « DOCUMENT INDICATIF », donc la marge basse de la page).

    echelle_segments(S, format_court='A4') -> [('1:20', 'b', noir), (' (A4)', 'n', gris)]
    segments_reseaux(reseaux, sep=' · ', langue='fr') -> segments colorés « EU · EP · AEP »
    libelle_reseau(code, langue='fr') -> 'Eaux usées' ...
    texte(cle, langue='fr', **kw) -> libellé du module (planche si importable, repli local)

Exemple
-------
    reseaux = [{'code': 'EU'}, {'code': 'EP'}]
    segs = [('Coupe transversale — ', 'b', NOIR)] + segments_reseaux(reseaux)
    h_ent = hauteur_entete(297.0, titre_segments=segs, sous_titre_segments=[...], projet='X',
                           date='12/12/2026', reseaux=reseaux, mx=8.0)
    dessiner_entete(ax, 297.0, 6.0, k, titre_segments=segs, sous_titre_segments=[...], projet='X',
                    date='12/12/2026', reseaux=reseaux, mx=8.0)
    h_pied = dessiner_pied(ax, 297.0, 204.0, k, projet='X', objet_segments=segs,
                           echelle_txt=echelle_segments(20, 'A4'), date='12/12/2026', mx=8.0)
"""

import os
import re

import matplotlib.patches as mpatches
from matplotlib.font_manager import FontProperties, findfont
from matplotlib.lines import Line2D
from matplotlib.textpath import text_to_path

NOIR = '#1E1E1E'
COUL_RESEAU = {'EU': '#E30613', 'EP': '#0033CC', 'AEP': '#00838F'}
_GRIS_TXT = '#666666'

# Agrandissement des petits textes du cartouche (tableau, pied, sous-titre) : 1,0 = planche PDF
# True = aperçu écran (le hinting élargit les petits textes : on lit la largeur rendue) ;
# False pour un export PDF/PNG, où les textes ont leur largeur exacte (les dialogues le règlent).
HINTING = True

_ZP = 1.25                    # tableau Projet/Date/Réseau + cases du pied
_ZS = 1.2                     # surtitre et sous-titre
C_KICK = 7.0 * _ZS
C_BAS, C_PET, C_VAL, C_VAL2, C_MIN = (6.4 * _ZP, 5.6 * _ZP, 7.8 * _ZP, 7.4 * _ZP, 6.0 * _ZP)

_MM_PT = 25.4 / 72.0          # 1 pt en mm
_PX = 25.4 / 96.0             # 1 px CSS en mm

# ------------------------------------------------------------------ libellés

_LOC = {
    'fr': {
        'kicker': 'CanaPlan · Plan de coupe', 'projet': 'Projet', 'date': 'Date', 'reseau_th': 'Réseau',
        'objet': 'Objet', 'echelle': 'Échelle', 'indice': 'Indice', 'page': 'Page',
        'indicatif': 'Document indicatif', 'indicatif_suite': " — résultats à vérifier par l'utilisateur",
        'bas_droite': 'CanaPlan · Plan de coupe · {nom}',
        'lib_EU': 'Eaux usées', 'lib_EP': 'Eaux pluviales', 'lib_AEP': "Adduction d'eau potable",
    },
    'en': {
        'kicker': 'CanaPlan · Cross-section sheet', 'projet': 'Project', 'date': 'Date', 'reseau_th': 'Network',
        'objet': 'Subject', 'echelle': 'Scale', 'indice': 'Revision', 'page': 'Page',
        'indicatif': 'Indicative document', 'indicatif_suite': ' — results to be checked by the user',
        'bas_droite': 'CanaPlan · Cross-section sheet · {nom}',
        'lib_EU': 'Wastewater', 'lib_EP': 'Stormwater', 'lib_AEP': 'Drinking water',
    },
    'es': {
        'kicker': 'CanaPlan · Plano de sección', 'projet': 'Proyecto', 'date': 'Fecha', 'reseau_th': 'Red',
        'objet': 'Objeto', 'echelle': 'Escala', 'indice': 'Índice', 'page': 'Página',
        'indicatif': 'Documento indicativo', 'indicatif_suite': ' — resultados a verificar por el usuario',
        'bas_droite': 'CanaPlan · Plano de sección · {nom}',
        'lib_EU': 'Aguas residuales', 'lib_EP': 'Aguas pluviales', 'lib_AEP': 'Agua potable',
    },
    'pt': {
        'kicker': 'CanaPlan · Plano de corte', 'projet': 'Projeto', 'date': 'Data', 'reseau_th': 'Rede',
        'objet': 'Objeto', 'echelle': 'Escala', 'indice': 'Índice', 'page': 'Página',
        'indicatif': 'Documento indicativo', 'indicatif_suite': ' — resultados a verificar pelo utilizador',
        'bas_droite': 'CanaPlan · Plano de corte · {nom}',
        'lib_EU': 'Águas residuais', 'lib_EP': 'Águas pluviais', 'lib_AEP': 'Água potável',
    },
    'de': {
        'kicker': 'CanaPlan · Schnittplan', 'projet': 'Projekt', 'date': 'Datum', 'reseau_th': 'Netz',
        'objet': 'Gegenstand', 'echelle': 'Maßstab', 'indice': 'Index', 'page': 'Seite',
        'indicatif': 'Unverbindliches Dokument', 'indicatif_suite': ' — Ergebnisse vom Benutzer zu prüfen',
        'bas_droite': 'CanaPlan · Schnittplan · {nom}',
        'lib_EU': 'Abwasser', 'lib_EP': 'Regenwasser', 'lib_AEP': 'Trinkwasser',
    },
}


def texte(cle, langue='fr', **kw):
    """Libellé : planche coupe type (fr/en) si importable, sinon dictionnaire local ; repli en → fr."""
    s = None
    if langue in ('fr', 'en'):
        try:
            from . import planche_coupe_type_pdf as _pl
            v = _pl.libelle(cle, langue)
            if v and v != cle:
                s = v
        except Exception:        # ReportLab absent, hors plugin… : dictionnaire local
            s = None
    if s is None:
        d = _LOC.get(langue) or _LOC['en']
        s = d.get(cle) or _LOC['en'].get(cle) or _LOC['fr'].get(cle, cle)
    return s.format(**kw) if kw else s


def libelle_reseau(code, langue='fr'):
    return texte('lib_' + str(code), langue) if ('lib_' + str(code)) in _LOC['fr'] else str(code)


def _reseau(r, langue):
    """Normalise un réseau en dict {'code', 'lib', 'coul'}."""
    if not isinstance(r, dict):
        r = {'code': str(r)}
    code = str(r.get('code') or '?')
    return {'code': code, 'lib': r.get('lib') or libelle_reseau(code, langue),
            'coul': r.get('coul') or COUL_RESEAU.get(code, '#333333')}


def segments_reseaux(reseaux, sep=' · ', langue='fr'):
    """[('EU', 'b', rouge), (' · ', 'b', noir), ('EP', 'b', bleu)…]"""
    segs = []
    for i, r in enumerate(reseaux):
        r = _reseau(r, langue)
        if i:
            segs.append((sep, 'b', NOIR))
        segs.append((r['code'], 'b', r['coul']))
    return segs


def echelle_segments(S, format_court='A4'):
    """Contenu de la case ÉCHELLE : « 1:20 » gras + « (A4) » gris."""
    segs = [('1:%s' % (int(S) if float(S).is_integer() else ('%.1f' % S).replace('.', ',')), 'b', NOIR)]
    if format_court:
        segs.append((' (%s)' % format_court, 'n', _GRIS_TXT))
    return segs


# ------------------------------------------------------------------ mesure des textes (comme le dialogue)

_FAMILLE = []
_EM = {}


def _famille():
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
    if not txt:
        return 0.0
    fp = FontProperties(family=_famille(), weight='bold' if gras else 'normal', size=100)
    return text_to_path.get_text_width_height_descent(txt, fp, False)[0] / 100.0


def _em_espace(gras):
    cle = ('<sp>', bool(gras))
    v = _EM.get(cle)
    if v is None:
        v = _em_encre('a a', gras) - _em_encre('aa', gras)
        if not (0.15 < v < 0.5):
            v = 0.28
        _EM[cle] = v
    return v


def _em_car(c, gras):
    """Avance d'un caractère (em) : mesuré entre deux « H » (l'encre seule ignore les chasses)."""
    if c == ' ':
        return _em_espace(gras)
    cle = ('c', c, bool(gras))
    v = _EM.get(cle)
    if v is None:
        v = _em_encre('H' + c + 'H', gras) - _em_encre('HH', gras)
        if not (0.05 < v < 1.5):
            v = 0.6
        _EM[cle] = v
    return v


def _decoupe(txt):
    core = txt.strip(' ')
    return len(txt) - len(txt.lstrip(' ')), core, len(txt) - len(txt.rstrip(' '))


def _em_texte(txt, gras):
    """Largeur (em) : encre + 3 % de marge (hinting / crénage) + espaces de tête et de queue."""
    cle = (txt, bool(gras))
    v = _EM.get(cle)
    if v is None:
        lead, core, trail = _decoupe(txt)
        v = _em_encre(core, gras) * 1.03 + (lead + trail) * _em_espace(gras) + (0.02 if core else 0.0)
        _EM[cle] = v
    return v


def _em_exact(txt, gras):
    """Largeur (em) sans marge : sert au PLACEMENT (alignement, enchaînement des segments)."""
    lead, core, trail = _decoupe(txt)
    return _em_encre(core, gras) + (lead + trail) * _em_espace(gras)


def _larg(txt, corps, gras=False, esp=0.0, exact=False):
    """Largeur en mm d'un texte de ``corps`` points ; ``esp`` = espacement entre lettres (mm).

    Par défaut avec 3 % de marge (décisions d'ajustement) ; ``exact`` : largeur de placement."""
    if esp:
        return sum(_em_car(c, gras) for c in txt) * corps * _MM_PT + esp * len(txt)
    return (_em_exact(txt, gras) if exact else _em_texte(txt, gras)) * corps * _MM_PT


def _larg_runs(runs, corps, esp=0.0):
    return sum(_larg(r[0], r[3] if len(r) > 3 else corps, r[1] == 'b', esp) for r in runs)


# Hauteurs de ligne : modèle du navigateur qui a rendu la maquette (identique à la planche).
_ASC, _DESC, _GAP = 1854 / 2048.0, 434 / 2048.0, 67 / 2048.0


def _metr(corps):
    px = corps * 4 / 3.0
    return (int(_ASC * px + .5), int(_DESC * px + .5), int(_GAP * px + .5))


def _lh(corps):
    a, d, g = _metr(corps)
    return (a + d + g) * _PX


def _bl(corps):
    a, d, g = _metr(corps)
    return (g / 2.0 + a) * _PX


# ------------------------------------------------------------------ outils de mise en page

def _tronquer(runs, maxw, corps, esp=0.0):
    """Tronque la fin des runs avec « … » pour tenir dans maxw."""
    runs = [tuple(r) for r in runs]
    while runs and _larg_runs(runs, corps, esp) > maxw:
        r = runs[-1]
        t = r[0]
        if len(t.strip()) <= 1:
            runs.pop()
            continue
        t = t[:-2].rstrip() + '…'
        runs[-1] = (t,) + r[1:]
    return runs


def _jeu_police(runs, corps_max, corps_min, maxw, esp=0.0):
    """Plus grand corps (pas de 0,5 pt) dans [corps_min, corps_max] qui tient dans maxw ; None sinon."""
    c = float(corps_max)
    while c >= corps_min - 1e-9:
        if _larg_runs(runs, c, esp) <= maxw:
            return c
        c -= 0.5
    return None


def _jetons(runs):
    out = []
    for r in runs:
        for m in re.finditer(r'[ ]+|[^ ]+', r[0]):
            out.append((m.group(0), r[1], r[2]))
    return out


def _cesure(runs, maxw, corps, nmax):
    """Découpe des runs en lignes (aux espaces) ≤ maxw ; None si plus de nmax lignes."""
    lignes, cur = [], []
    for t, st, col in _jetons(runs):
        essai = cur + [(t, st, col)]
        if cur and _larg_runs(essai, corps) > maxw and t.strip():
            lignes.append(cur)
            cur = [(t, st, col)] if t.strip() else []
        elif not (not cur and not t.strip()):
            cur = essai
    if cur:
        lignes.append(cur)
    for l in lignes[1:]:            # une ligne ne commence pas par le séparateur « · » du saut
        if l and l[0][0].startswith('·\u00a0'):
            l[0] = (l[0][0][2:], l[0][1], l[0][2])
    if len(lignes) > nmax or any(_larg_runs(l, corps) > maxw + 1e-6 for l in lignes):
        return None
    out = []
    for l in lignes:
        fus = []
        for t, st, col in l:
            if fus and fus[-1][1] == st and fus[-1][2] == col:
                fus[-1] = (fus[-1][0] + t, st, col)
            else:
                fus.append((t, st, col))
        if fus:
            fus[-1] = (fus[-1][0].rstrip(), fus[-1][1], fus[-1][2])
        out.append(fus)
    return out


def _couper_nom(nom, maxw, corps, nmax=2):
    """Nom de projet sur ≤ nmax lignes (coupe après « _ », « - » ou espace) ; dernière ligne tronquée."""
    jet = re.findall(r'[^_\- ]+[_\- ]?|[_\- ]+', nom)
    lignes, cur = [], ''
    for j in jet:
        if cur and _larg(cur + j, corps, True) > maxw:
            lignes.append(cur)
            cur = j
        else:
            cur += j
    lignes.append(cur)
    if len(lignes) > nmax:
        lignes = lignes[:nmax]
        lignes[-1] = lignes[-1].rstrip('_- ') + '…'
    out = []
    for l in lignes:
        r = _tronquer([(l.rstrip(), 'b', NOIR)], maxw, corps)
        out.append(r[0][0] if r else '')
    return out


# ------------------------------------------------------------------ logo

_LOGOS = {}


def _chemin_logo_defaut():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'icon', 'logo-full.png')
    return p if os.path.isfile(p) else None


def _charger_logo(logo):
    """Tableau d'image (ou None). 'auto' = icon/logo-full.png du plugin ; False/None = sans logo."""
    if logo is None or logo is False:
        return None
    if isinstance(logo, str):
        chemin = _chemin_logo_defaut() if logo == 'auto' else logo
        if not chemin:
            return None
        if chemin not in _LOGOS:
            try:
                import matplotlib.image as mpimg
                _LOGOS[chemin] = mpimg.imread(chemin)
            except Exception:
                _LOGOS[chemin] = None
        return _LOGOS[chemin]
    return logo           # déjà un tableau


# ------------------------------------------------------------------ peintre (mm papier, y vers le bas)

class _Peintre(object):
    def __init__(self, ax, k, h_page=None):
        self.ax, self.k = ax, k
        self.top = float(h_page) if h_page is not None else float(max(ax.get_ylim()))
        self._rend = None

    def Y(self, y):
        return self.top - y

    def _lw(self, sw_mm):
        return sw_mm / _MM_PT * self.k

    def rect(self, x, y, w, h, fill=None, stroke=None, sw=.25, z=4):
        if w <= 0 or h <= 0:
            return
        self.ax.add_patch(mpatches.Rectangle(
            (x, self.Y(y + h)), w, h, facecolor=fill if fill else 'none',
            edgecolor=stroke if stroke else 'none',
            linewidth=self._lw(sw) if stroke else 0, zorder=z, joinstyle='miter'))

    def trait(self, x1, y1, x2, y2, coul, sw, z=5):
        self.ax.add_line(Line2D([x1, x2], [self.Y(y1), self.Y(y2)], color=coul,
                                linewidth=self._lw(sw), solid_capstyle='butt', zorder=z))

    def _ajoute(self, x, yb, txt, corps, gras, coul, z):
        return self.ax.text(x, self.Y(yb), txt, fontsize=corps * self.k, color=coul, zorder=z,
                            fontweight='bold' if gras else 'normal', fontfamily=_famille(),
                            ha='left', va='baseline', clip_on=False)

    def _surplus(self, tx, core, corps, gras):
        """Largeur rendue en plus de la largeur prévue (mm) : hinting à l'écran (cf. dialogue)."""
        if not HINTING:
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
            return max(0.0, bb.width / px_mm - _larg(core, corps, gras, exact=True))
        except Exception:
            return 0.0

    def texte(self, x, yb, runs, corps, align='start', esp=0.0, z=9):
        """runs [(texte, style, couleur[, corps])] ; (x, yb) = ligne de base ; retourne la largeur."""
        tot = sum(_larg(r[0], r[3] if len(r) > 3 else corps, r[1] == 'b', esp, exact=True) for r in runs)
        cur = x - tot if align == 'end' else (x - tot / 2.0 if align == 'middle' else x)
        for r in runs:
            t, st, col = r[0], r[1], r[2]
            cp = r[3] if len(r) > 3 else corps
            gras = st == 'b'
            if esp:
                for c in t:
                    if c != ' ':
                        self._ajoute(cur, yb, c, cp, gras, col, z)
                    cur += _em_car(c, gras) * cp * _MM_PT + esp
                continue
            lead, core, _trail = _decoupe(t)
            surplus = 0.0
            if core:
                tx = self._ajoute(cur + lead * _em_espace(gras) * cp * _MM_PT, yb, core, cp, gras, col, z)
                if len(runs) > 1:
                    surplus = self._surplus(tx, core, cp, gras)
            cur += _larg(t, cp, gras, exact=True) + surplus
        return tot

    def image(self, arr, x, y, w, h, z=5):
        try:
            import matplotlib.image as mpimg
            try:
                im = mpimg.AxesImage(self.ax, extent=(x, x + w, self.Y(y + h), self.Y(y)),
                                     origin='upper', interpolation='antialiased', zorder=z)
            except Exception:
                im = mpimg.AxesImage(self.ax, extent=(x, x + w, self.Y(y + h), self.Y(y)),
                                     origin='upper', interpolation='bilinear', zorder=z)
            im.set_data(arr)
            self.ax.add_image(im)
        except Exception as _err:   # logo illisible : en-tête sans logo
            from . import errlog
            errlog.ignored(_err, "cartouche_mpl.logo")


class _SansDessin(object):
    """Peintre muet : la mise en page est calculée sans rien tracer (fonctions hauteur_*)."""
    def __getattr__(self, nom):
        return lambda *a, **kw: 0.0


# ------------------------------------------------------------------ en-tête

def _dim_tableau(nom, date, res):
    """Dimensions du tableau Projet / Date / Réseau (mm, corps en pt)."""
    corps, tag_pt = 7.5 * _ZP, 6.5 * _ZP
    lh = _lh(corps)
    larg_nom_max = 54.0 * _ZP
    lignes_nom = _couper_nom(nom, larg_nom_max, corps) if _larg(nom, corps, True) > larg_nom_max else [nom]
    w_nom = larg_nom_max if len(lignes_nom) > 1 else _larg(nom, corps, True)
    w_b = [_larg(r['code'], tag_pt, True) + 2.4 for r in res]
    if len(res) == 1:
        w_res = w_b[0] + 1 + _larg(res[0]['lib'], corps, True)
    else:
        w_res = sum(w_b) + 1.2 * max(0, len(res) - 1)
    w_td = max(34.0 * _ZP, w_nom + 4.4, _larg(date, corps, True) + 4.4, w_res + 4.4)
    w_th = 17.0 * _ZP
    return corps, tag_pt, lh, lignes_nom, w_b, w_td, w_th


def _debut_titre(arr, titre_segments, x_tab, mx):
    """Largeur du logo (réduite sur pages étroites) et abscisse du bloc titre."""
    ratio = (arr.shape[1] / float(arr.shape[0])) if arr is not None else 0.0
    if arr is None:
        f, xt, lw = 0.0, mx, 0.0
    else:
        f = 1.0
        for f in (1.0, .85, .72, .6):
            lw = 12.5 * f * ratio
            xt = mx + lw + 6 + .3 + 5
            if _larg_runs(titre_segments, 14.0, .1) <= x_tab - 6 - xt:
                break
    return f, lw, xt


def titre_qui_tient(variantes, W, *, projet, date='', reseaux=(), mx=12.0, logo='auto', langue='fr'):
    """Première formulation du titre (liste de segments) qui tient SANS réduction sous 11 pt ;
    à défaut la dernière (la plus courte). Mêmes dimensions que l'en-tête (tableau + logo)."""
    res = [_reseau(r, langue) for r in (reseaux or [])]
    nom, date = str(projet or '—'), str(date or '')
    _c, _t, _l, _n, _wb, w_td, w_th = _dim_tableau(nom, date, res)
    x_tab = W - mx - w_th - w_td
    arr = _charger_logo(logo)
    for v in variantes:
        _f, _lw, xt = _debut_titre(arr, v, x_tab, mx)
        if _larg_runs(v, 11.0, .1) <= x_tab - 6 - xt - 0.5:
            return v
    return variantes[-1]


def _entete(P, W, y0, mx, langue, titre_segments, sous_titre_segments, projet, date, reseaux,
            coul_filet, logo):
    t = lambda c, **kw: texte(c, langue, **kw)
    res = [_reseau(r, langue) for r in (reseaux or [])]
    nom = str(projet or '—')
    date = str(date or '')

    # --- tableau Projet / Date / Réseau (à droite)
    corps, tag_pt, lh, lignes_nom, w_b, w_td, w_th = _dim_tableau(nom, date, res)
    h_tag = max(_bl(corps), _bl(tag_pt) + .2) + max(lh - _bl(corps), _lh(tag_pt) - _bl(tag_pt) + .2)
    rows = [len(lignes_nom) * lh + 1.6, lh + 1.6, h_tag + 1.6]
    h_cart = sum(rows) + 4 * .25
    x_tab = W - mx - w_th - w_td

    # --- logo : réduit sur les pages étroites pour laisser la place au titre
    arr = _charger_logo(logo)
    f, lw, xt = _debut_titre(arr, titre_segments, x_tab, mx)
    avail = x_tab - 6 - xt

    # --- titre : 17 pt, réduit jusqu'à 11 pt, sinon tronqué
    corps_t = _jeu_police(titre_segments, 17.0, 11.0, avail, .1)
    titre = titre_segments
    if corps_t is None:
        corps_t = 11.0
        titre = _tronquer(titre_segments, avail, corps_t, .1)
    # --- sous-titre : 9 pt sur ≤ 2 lignes, puis 7,5 pt sur ≤ 3 lignes, puis tronqué
    sous, corps_s = None, 9.0 * _ZS
    for cs, nmax in ((9.0 * _ZS, 2), (8.0 * _ZS, 2), (7.5 * _ZS, 3)):
        sous = _cesure(sous_titre_segments, avail, cs, nmax)
        if sous is not None:
            corps_s = cs
            break
    if sous is None:
        corps_s = 7.5 * _ZS
        sous = _cesure(_tronquer(sous_titre_segments, avail * 3 - 8, corps_s), avail, corps_s, 3) or \
            [_tronquer(sous_titre_segments, avail, corps_s)]
    h_titre = _lh(C_KICK) + .5 + _lh(corps_t) + .3 + len(sous) * _lh(corps_s)
    H = max(h_cart, h_titre, 12.5 * f if arr is not None else 0.0, 12.5)

    # --- tableau
    yc0 = y0 + (H - h_cart) / 2.0
    y = yc0 + .125
    for k, hr in enumerate(rows):
        hh = hr + .25
        P.rect(x_tab, y, w_th, hh, fill='#EFEFEF', stroke='#9A9A9A', sw=.25)
        P.rect(x_tab + w_th, y, w_td, hh, stroke='#9A9A9A', sw=.25)
        y_mid = y + hh / 2.0
        yb = y_mid - lh / 2.0 + _bl(corps)
        if k == 2:
            yb = y_mid - h_tag / 2.0 + max(_bl(corps), _bl(tag_pt) + .2)
        lib = (t('projet'), t('date'), t('reseau_th'))[k]
        P.texte(x_tab + 2.2, yb, [(lib, 'n', '#555555')], corps)
        xv = x_tab + w_th + 2.2
        if k == 0:
            y_l = y_mid - len(lignes_nom) * lh / 2.0 + _bl(corps)
            for ln in lignes_nom:
                P.texte(xv, y_l, [(ln, 'b', NOIR)], corps)
                y_l += lh
        elif k == 1:
            P.texte(xv, yb, [(date, 'b', NOIR)], corps)
        else:
            th = _lh(tag_pt) + .4
            x = xv
            for i, r in enumerate(res):
                P.rect(x, yb - .2 - _bl(tag_pt), w_b[i], th, fill=r['coul'], z=5)
                P.texte(x + 1.2, yb, [(r['code'], 'b', '#FFFFFF')], tag_pt, z=10)
                x += w_b[i]
                if len(res) == 1:
                    P.texte(x + 1, yb, [(r['lib'], 'b', NOIR)], corps)
                else:
                    x += 1.2
        y += hh

    # --- logo + filet vertical + bloc titre
    if arr is not None:
        hl = 12.5 * f
        P.image(arr, mx, y0 + (H - hl) / 2.0, lw, hl)
        P.trait(mx + lw + 6 + .15, y0, mx + lw + 6 + .15, y0 + H, '#BDBDBD', .3)
    y = y0 + (H - h_titre) / 2.0
    P.texte(xt, y + _bl(C_KICK), [(t('kicker').upper(), 'n', '#6A6A6A')], C_KICK, esp=.4)
    y += _lh(C_KICK) + .5
    P.texte(xt, y + _bl(corps_t), titre, corps_t, esp=.1)
    y += _lh(corps_t) + .3
    for ligne in sous:
        P.texte(xt, y + _bl(corps_s), ligne, corps_s)
        y += _lh(corps_s)
    # --- filet épais
    if coul_filet is None:
        coul_filet = res[0]['coul'] if len(res) == 1 else NOIR
    y_regle = y0 + H + 2.4
    P.rect(mx, y_regle, W - 2 * mx, .9, fill=coul_filet, z=5)
    return y_regle + .9 - y0


def hauteur_entete(W, *, titre_segments, sous_titre_segments, projet, date='', reseaux=(), mx=12.0,
                   logo='auto', langue='fr'):
    """Hauteur (mm) de l'en-tête, filet épais compris (mêmes calculs que dessiner_entete)."""
    return _entete(_SansDessin(), W, 0.0, mx, langue, titre_segments, sous_titre_segments, projet,
                   date, reseaux, None, logo)


def dessiner_entete(ax, W, y0, k, *, titre_segments, sous_titre_segments, projet, date, reseaux,
                    coul_filet=None, mx=12.0, logo='auto', langue='fr', h_page=None):
    """Dessine l'en-tête à partir de y0 (mm depuis le haut) ; retourne la hauteur occupée (mm)."""
    xl, yl = ax.get_xlim(), ax.get_ylim()
    P = _Peintre(ax, k, h_page)
    h = _entete(P, W, y0, mx, langue, titre_segments, sous_titre_segments, projet, date, reseaux,
                coul_filet, logo)
    ax.set_xlim(xl)
    ax.set_ylim(yl)
    return h


# ------------------------------------------------------------------ pied (cartouche)

def _pied(P, W, y_bas, mx, langue, projet, objet_segments, echelle_txt, date, indice, page,
          projet_court):
    t = lambda c, **kw: texte(c, langue, **kw)
    nom = str(projet or '—')
    x0, x1 = mx, W - mx
    h_bas = _lh(C_BAS)
    h_small, h_b = _lh(C_PET), _lh(C_VAL)
    h = .7 + h_small + h_b + .9 + .3
    total = h + .9 + h_bas
    if isinstance(echelle_txt, str):
        echelle_txt = [(echelle_txt, 'b', NOIR)]
    # ligne du bas
    yb = y_bas - h_bas + _bl(C_BAS)
    ind = [(t('indicatif').upper(), 'b', '#C00000')]
    suite = [(t('indicatif_suite'), 'n', '#444444')]
    w_l = _larg_runs(ind, C_BAS, .2) + _larg_runs(suite, C_BAS)
    droite = [(t('bas_droite', nom=str(projet_court if projet_court is not None else nom)), 'n', '#444444')]
    droite = _tronquer(droite, max(10.0, (x1 - x0) - w_l - 8.0), C_BAS)
    P.texte(x0, yb, ind, C_BAS, esp=.2)
    P.texte(x0 + _larg_runs(ind, C_BAS, .2), yb, suite, C_BAS)
    P.texte(x1, yb, droite, C_BAS, align='end')
    # cartouche : 6 cases
    y = y_bas - total
    objet = [tuple(r) for r in objet_segments]
    fixes = [f * _ZP for f in (27.0, 25.0, 14.0, 21.0)]
    larg_obj = _larg_runs([(a, b, c, C_VAL) for a, b, c in objet], C_VAL) + 4.3
    w_proj = 42.0 * _ZP if _larg(nom, C_VAL, True) + 4.3 <= 42.0 * _ZP else min(60.0 * _ZP, _larg(nom, C_VAL, True) + 4.3)
    dispo = (x1 - x0) - sum(fixes)
    if dispo - w_proj < larg_obj:                       # page étroite : case projet resserrée d'abord
        w_proj = max(24.0 * _ZP, min(w_proj, dispo - larg_obj))
    if dispo - w_proj < larg_obj:                       # puis cases fixes resserrées
        s = max(0.75, (x1 - x0 - w_proj - larg_obj) / float(sum(fixes)))
        fixes = [f * s for f in fixes]
        dispo = (x1 - x0) - sum(fixes)
    larg = [w_proj, dispo - w_proj] + fixes
    cases = [
        (t('projet'), [(nom, 'b', NOIR)]),
        (t('objet'), objet),
        (t('echelle'), list(echelle_txt)),
        (t('date'), [(str(date or ''), 'b', NOIR)]),
        (t('indice'), [(str(indice), 'b', NOIR)]),
        (t('page'), [(str(page), 'b', '#FFFFFF')]),
    ]
    x = x0
    for k, (lib, segs) in enumerate(cases):
        w = larg[k]
        est_page = k == 5
        P.rect(x, y, w, h, fill=NOIR if est_page else '#FFFFFF', stroke=NOIR, sw=.3, z=3)
        ys = y + .15 + .7 + _bl(C_PET)
        yv = y + .15 + .7 + h_small + _bl(C_VAL)
        segs = [(s[0], s[1], s[2], C_VAL if s[1] == 'b' else C_VAL2) for s in segs]
        maxw = w - 4.3
        if _larg_runs(segs, C_VAL) > maxw:
            c = _jeu_police(segs, C_VAL, C_MIN, maxw)
            if c is None:
                segs = [tuple(r) for r in _tronquer(segs, maxw, C_MIN)]
                c = C_MIN
            segs = [(s[0], s[1], s[2], c if s[1] == 'b' else min(c, C_VAL2)) for s in segs]
        if est_page:
            P.texte(x + w / 2.0, ys, [(lib.upper(), 'n', '#CCCCCC')], C_PET, esp=.2, align='middle', z=10)
            P.texte(x + w / 2.0, yv, segs, C_VAL, align='middle', z=10)
        else:
            P.texte(x + 2.15, ys, [(lib.upper(), 'n', '#666666')], C_PET, esp=.2, z=10)
            P.texte(x + 2.15, yv, segs, C_VAL, z=10)
        x += w
    return total


def hauteur_pied(W, *, projet='', objet_segments=(), echelle_txt='', date='', indice='A', page='1 / 1',
                 projet_court=None, mx=12.0, langue='fr'):
    """Hauteur (mm) occupée par le pied de page (cartouche + ligne « document indicatif »)."""
    return _pied(_SansDessin(), W, 0.0, mx, langue, projet, objet_segments, echelle_txt, date, indice,
                 page, projet_court)


def dessiner_pied(ax, W, y_bas, k, *, projet, objet_segments, echelle_txt, date, indice='A',
                  page='1 / 1', projet_court=None, mx=12.0, langue='fr', h_page=None):
    """Dessine le pied : le bloc occupe [y_bas - h, y_bas] (mm depuis le haut) ; retourne h."""
    xl, yl = ax.get_xlim(), ax.get_ylim()
    P = _Peintre(ax, k, h_page)
    h = _pied(P, W, y_bas, mx, langue, projet, objet_segments, echelle_txt, date, indice, page,
              projet_court)
    ax.set_xlim(xl)
    ax.set_ylim(yl)
    return h
