# -*- coding: utf-8 -*-
"""
tools/planche_coupe_type_pdf.py — Planche « Coupe type de tranchée » (A4 paysage, ReportLab)
============================================================================================

Transposition fidèle de la maquette VALIDÉE « coupes_types.html » (une page par réseau) :

  - en-tête logo | kicker + titre + ligne projet | cartouche Projet / Date / Réseau, filet couleur ;
  - « 1 Coupe type » : dessin À L'ÉCHELLE (196 x 149 mm papier), échelle choisie automatiquement
    par planche dans la série 1:5, 1:7,5, 1:10, 1:15, 1:20, 1:25, 1:33,3, 1:50, 1:75, 1:100 ;
    règle NGF adaptée, couches à motifs numérotées 1 à 6 avec étiquettes à droite, chaîne de
    cotes verticale, cotes de largeur (blindage | espace libre | Ø | espace libre | blindage + total),
    blindage dessiné à l'échelle (panneaux) seulement s'il est demandé (profondeur >= 1,30 m) ;
  - « 2 Caractéristiques » (+ ligne « Contrôle » si couches nulles / négatives), notes,
    échelle graphique ; cartouche de pied.

Toutes les cotes du dessin sont en MILLIMÈTRES PAPIER (1 unité de la maquette = 1 mm), les
données en MILLIMÈTRES RÉELS entiers. Les fonctions _couches, _textes_etiquettes, _cadrage,
_echelle_mini, _dessiner_coupe et _dessiner_echelle_graphique reprennent une à une couches(),
textesEtiquettes(), cadrage(), echelleMini(), coupeSVG() et echelleGraphique() de la maquette.

Format des données (identique à PROJET / RESEAUX de la maquette) :
  projet  = {'nom', 'date', 'echelle' (dénominateur de départ, défaut 5), 'indice',
             'echelleCommune' (défaut False)}
  reseaux = [{'code', 'lib', 'coul', 'mat', 'd', 'L', 'tn', 'fond', 'fe', 'feCourt', 'feLong',
              'fasc', 'ep': {'es', 'gb', 'remb' (facultatif), 'enr', 'lit'}, 'fictif',
              'bl' (facultatif : mm par côté ; None -> 100 si profondeur >= 1300 mm)}]
  Clés facultatives propres au plugin (absentes de la maquette, défauts = rendu de la maquette) :
    'dext'    : diamètre extérieur (mm) pour la géométrie si différent de 'd' (fonte DN) ;
    'enrSup'  : surépaisseur d'enrobage au-dessus de la conduite (mm, défaut 150) ;
    'noms'    : {5: 'Enrobé', 4: 'Grave bitume', 6: 'Remblai 0/31,5', 'enr': 'sable', 'lit': 'sable'} ;
    'blMotif' : texte du blindage absent quand la largeur est saisie ('saisie').
  Une couche de chaussée d'épaisseur théorique nulle (case décochée) n'a ni dessin ni étiquette.

Aucune dépendance QGIS (la langue est lue dans tools/i18n.py si disponible).
"""

import datetime
import math
import os

from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas

from . import _planche_motifs as M

# =====================================================================================
# Libellés (FR complet, EN ; les autres langues retombent sur l'anglais)
# =====================================================================================
_LIB = {
    'fr': {
        'kicker': 'CanaPlan · Plan de coupe',
        'titre': 'Coupe type de tranchée — ',
        'reseau': 'Réseau {code}',
        'projet': 'Projet',
        'date': 'Date',
        'reseau_th': 'Réseau',
        'ligne_projet': ' · conduite {mat} Ø{d} · tranchée {L} m · profondeur {p} m',
        'sect1': 'Coupe type — Réseau {code}',
        'aside1': 'Échelle 1:{e} (A4 imprimé à 100 %) · altitudes en m NGF',
        'sect2': 'Caractéristiques',
        'conduite': 'Conduite',
        'dext': '(Ø ext. {v} m)',
        'largeur': 'Largeur de tranchée',
        'blindage': 'Blindage',
        'bl_oui': '2 × {v} m ',
        'bl_seuil': '(prof. ≥ 1,30 m)',
        'bl_impose': '(imposé)',
        'bl_aucun': 'aucun ',
        'bl_aucun_g': '(prof. < 1,30 m)',
        'bl_saisie': 'non dessiné ',
        'bl_saisie_g': '(largeur saisie)',
        'tn': 'Terrain naturel (TN)', 'tn_abr': 'TN',
        'gen_sup': 'Génératrice supérieure',
        'fond': 'Fond de fouille',
        'prof': 'Profondeur totale',
        'recouv': 'Recouvrement',
        'recouv_g': '(TN − génératrice sup.)',
        'ngf': ' m NGF',
        'controle': 'Contrôle',
        'notes': 'Notes',
        'note1': 'Cotes et épaisseurs en mètres, altitudes en m NGF.',
        'note2': 'Épaisseurs des couches : repères 1 à 6 de la coupe.',
        'note3_bl': "Blindage dessiné à l'échelle (2 × {v} m), appliqué à partir de 1,30 m de "
                    "profondeur (paramètre CanaPlan).",
        'note3_sans': 'Blindage appliqué à partir de 1,30 m de profondeur (paramètre CanaPlan) : '
                      'sans objet ici.',
        'note3_saisie': 'Largeur de tranchée saisie : le blindage éventuel (profondeur ≥ 1,30 m) '
                        "n'est pas dessiné.",
        'note4': "Dessin à l'échelle 1:{e} : imprimer en A4 à 100 % (sans « ajuster "
                 "à la page »).",
        'ech_graph': 'Échelle graphique — ',
        'objet': 'Objet',
        'echelle': 'Échelle',
        'indice': 'Indice',
        'page': 'Page',
        'indicatif': 'Document indicatif',
        'indicatif_suite': " — résultats à vérifier par l'utilisateur",
        'demo': 'Données de démonstration (fictives)',
        'bas_droite': 'CanaPlan · Plan de coupe · {nom}',
        # dessin
        'altitude': 'Altitude NGF (m)',
        'blindage_d': 'Blindage',
        'fond_fouille': 'fond de fouille',
        'larg_tr': 'largeur de tranchée · ',
        'entre_bl': '{v} m entre blindages',
        'sans_bl': 'sans blindage (h < 1,30 m)',
        'bl_non_dessine': 'blindage non dessiné (largeur saisie)',
        'prof_tot': 'Prof. totale',
        'prof_court': 'Prof.',
        # étiquettes numérotées
        'enrobe': 'Enrobé', 'ch_sup': 'ch. sup.',
        'gb': 'Grave bitume', 'ch_inf': 'ch. inf.',
        'remblai': 'Remblai 0/31,5', 'remblai_pref': 'Remblai',
        'enrobage': 'Enrobage', 'sable': 'sable',
        'cond_n': 'Conduite',
        'lit': 'Lit de pose',
        'e_eq': 'e = {v} m',
        'o_plus': ' (Ø + {v})',
        'reduit': ' réduit (théor. {v})',
        'nul': ' (nul)',
        # anomalies
        'an_structure': 'structure plus épaisse que la tranchée : couches réduites',
        'an_remb_nul': 'remblai nul : enrobage réduit à {v} m (théorique {t} m)',
        'an_remb_recalc': 'remblai recalculé : {v} m (donnée {t} m)',
        'an_dessus_tn': 'conduite au-dessus du TN ({v} m)',
        'an_structure_ch': 'conduite dans la structure de chaussée (recouvrement {v} m)',
        # niveaux
        'fe_court': "fil d'eau", 'fe_long': "Fil d'eau",
        'gi_court': 'gén. inf.', 'gi_long': 'Génératrice inférieure',
        'lib_EU': 'Eaux usées', 'lib_EP': 'Eaux pluviales', 'lib_AEP': "Adduction d'eau potable",
        'fasc_70': 'fascicule 70-I', 'fasc_71': 'fascicule 71', 'fasc_saisie': 'largeur saisie',
    },
    'en': {
        'kicker': 'CanaPlan · Cross-section sheet',
        'titre': 'Typical trench section — ',
        'reseau': '{code} network',
        'projet': 'Project',
        'date': 'Date',
        'reseau_th': 'Network',
        'ligne_projet': ' · pipe {mat} Ø{d} · trench {L} m · depth {p} m',
        'sect1': 'Typical section — {code} network',
        'aside1': 'Scale 1:{e} (A4 printed at 100 %) · levels in m (datum)',
        'sect2': 'Characteristics',
        'conduite': 'Pipe',
        'dext': '(ext. Ø {v} m)',
        'largeur': 'Trench width',
        'blindage': 'Shoring',
        'bl_oui': '2 × {v} m ',
        'bl_seuil': '(depth ≥ 1.30 m)',
        'bl_impose': '(imposed)',
        'bl_aucun': 'none ',
        'bl_aucun_g': '(depth < 1.30 m)',
        'bl_saisie': 'not drawn ',
        'bl_saisie_g': '(width entered)',
        'tn': 'Ground level (GL)', 'tn_abr': 'GL',
        'gen_sup': 'Pipe crown',
        'fond': 'Trench bottom',
        'prof': 'Total depth',
        'recouv': 'Cover',
        'recouv_g': '(GL − pipe crown)',
        'ngf': ' m',
        'controle': 'Check',
        'notes': 'Notes',
        'note1': 'Dimensions and thicknesses in metres, levels in m.',
        'note2': 'Layer thicknesses: marks 1 to 6 of the section.',
        'note3_bl': 'Shoring drawn to scale (2 × {v} m), applied from 1.30 m depth '
                    '(CanaPlan setting).',
        'note3_sans': 'Shoring applied from 1.30 m depth (CanaPlan setting): not applicable here.',
        'note3_saisie': 'Trench width entered manually: any shoring (depth ≥ 1.30 m) is not drawn.',
        'note4': 'Drawn at scale 1:{e}: print on A4 at 100 % (no "fit to page").',
        'ech_graph': 'Graphic scale — ',
        'objet': 'Subject',
        'echelle': 'Scale',
        'indice': 'Revision',
        'page': 'Page',
        'indicatif': 'Indicative document',
        'indicatif_suite': ' — results to be checked by the user',
        'demo': 'Demonstration data (fictitious)',
        'bas_droite': 'CanaPlan · Cross-section sheet · {nom}',
        'altitude': 'Level (m)',
        'blindage_d': 'Shoring',
        'fond_fouille': 'trench bottom',
        'larg_tr': 'trench width · ',
        'entre_bl': '{v} m between shoring',
        'sans_bl': 'no shoring (h < 1.30 m)',
        'bl_non_dessine': 'shoring not drawn (width entered)',
        'prof_tot': 'Total depth',
        'prof_court': 'Depth',
        'enrobe': 'Asphalt', 'ch_sup': 'wearing course',
        'gb': 'Bituminous base', 'ch_inf': 'base course',
        'remblai': 'Backfill 0/31.5', 'remblai_pref': 'Backfill',
        'enrobage': 'Surround', 'sable': 'sand',
        'cond_n': 'Pipe',
        'lit': 'Bedding',
        'e_eq': 't = {v} m',
        'o_plus': ' (Ø + {v})',
        'reduit': ' reduced (theor. {v})',
        'nul': ' (none)',
        'an_structure': 'pavement thicker than the trench: layers reduced',
        'an_remb_nul': 'no backfill: surround reduced to {v} m (theoretical {t} m)',
        'an_remb_recalc': 'backfill recalculated: {v} m (input {t} m)',
        'an_dessus_tn': 'pipe above ground level ({v} m)',
        'an_structure_ch': 'pipe within the pavement (cover {v} m)',
        'fe_court': 'invert', 'fe_long': 'Invert level',
        'gi_court': 'pipe bottom', 'gi_long': 'Pipe bottom',
        'lib_EU': 'Wastewater', 'lib_EP': 'Stormwater', 'lib_AEP': 'Drinking water',
        'fasc_70': 'fascicule 70-I', 'fasc_71': 'fascicule 71', 'fasc_saisie': 'width entered',
    },
}

COUL_RESEAU = {'EU': '#E30613', 'EP': '#0033CC', 'AEP': '#00838F'}
_SEP = {'fr': ',', 'en': '.', 'es': ',', 'pt': ',', 'de': ','}
_ETAT = {'langue': 'fr'}


def _t(cle, **kw):
    d = _LIB.get(_ETAT['langue']) or _LIB['en']
    s = d.get(cle, _LIB['fr'].get(cle, cle))
    return s.format(**kw) if kw else s


def libelle(cle, langue='fr', **kw):
    """Libellé du module dans une langue donnée (utilisé par le plugin pour construire les données)."""
    d = _LIB.get(langue) or _LIB['en']
    s = d.get(cle, _LIB['fr'].get(cle, cle))
    return s.format(**kw) if kw else s


def _langue_courante():
    try:
        from . import i18n
        return i18n.langue()
    except Exception:   # hors QGIS : français
        return 'fr'


# =====================================================================================
# Formats (fr / lon / alt de la maquette)
# =====================================================================================
def _jsround(v):
    """Math.round de JavaScript (demi vers +infini)."""
    return math.floor(v + 0.5)


def _r2(x):
    return math.floor(x * 100 + 0.5) / 100.0


def _fr(v, n):
    s = '%.*f' % (n, float(v) + 0.0)
    if s.startswith('-') and float(s) == 0:
        s = s[1:]
    return s.replace('.', _SEP.get(_ETAT['langue'], '.'))


def _lon(v):
    v = int(round(v))
    return _fr(v / 1000.0, 2 if v % 10 == 0 else 3)


def _alt(v):
    return _fr(v / 1000.0, 2)


def _alt_p(v):
    v = int(round(v))
    return _fr(v / 1000.0, 2 if v % 10 == 0 else 3)


def _fmt_s(S):
    return str(int(S)) if float(S).is_integer() else _fr(S, 1)


def _ent(v):
    """Ø affiché : entier si possible."""
    try:
        f = float(v)
        return str(int(f)) if f.is_integer() else _fr(f, 1)
    except (TypeError, ValueError):
        return str(v)


def _tw(texte, taille_mm, gras=False):
    """Largeur d'un texte en mm papier (tw() de la maquette)."""
    return M.largeur(texte, taille_mm * mm, 'b' if gras else 'n') / mm


def _twp(texte, corps_pt, style='n', espacement_mm=0.0):
    """Largeur en mm d'un texte en points (styles 'n', 'b', 'i')."""
    return (M.largeur(texte, corps_pt, style) + espacement_mm * mm * len(M.txt(texte))) / mm


# =====================================================================================
# Constantes de la maquette
# =====================================================================================
SERIE = [5, 7.5, 10, 15, 20, 25, 100 / 3.0, 50, 75, 100]
_Y_CENTRE = 3 + 2000 / 15.0 / 2
_LARG = 196.0
_HAUT = 149.0
_CADRE_HAUT, _CADRE_BAS, _CADRE_DROITE = 0.3, 149.1, _LARG - 0.5
_ORANGE = '#B35C00'
_NOIR = '#1E1E1E'

# Mise en page (mm, depuis le haut de la page)
_PAGE_W, _PAGE_H = 297.0, 210.0
_MX, _MH, _MB = 12.0, 7.0, 6.0
_COL_T = _MX + _LARG + 5.0             # 213
_COL_T_W = _PAGE_W - _MX - _COL_T      # 72

# Hauteurs de ligne : modèle du navigateur qui a rendu la maquette (Arial, ascendante 1854,
# descendante 434, interligne 67 / 2048 em, chacune arrondie au pixel CSS).
_ASC, _DESC, _GAP = 1854 / 2048.0, 434 / 2048.0, 67 / 2048.0
_PX = 25.4 / 96.0            # 1 px CSS en mm


def _pt(v):
    return v * 25.4 / 72.0     # points -> mm


def _metriques(corps):
    px = corps * 4 / 3.0
    return (math.floor(_ASC * px + .5), math.floor(_DESC * px + .5), math.floor(_GAP * px + .5))


def _lh(corps, interligne=None):
    """Hauteur de ligne (mm) ; interligne None = line-height: normal."""
    a, d, g = _metriques(corps)
    if interligne is None:
        return (a + d + g) * _PX
    return interligne * corps * 4 / 3.0 * _PX


def _bl(corps, interligne=None):
    """Position de la ligne de base depuis le haut de la ligne (mm)."""
    a, d, g = _metriques(corps)
    if interligne is None:
        return (g / 2.0 + a) * _PX
    return ((interligne * corps * 4 / 3.0 - (a + d)) / 2.0 + a) * _PX


# =====================================================================================
# Petite surface de dessin en mm papier (repère SVG : y vers le bas)
# =====================================================================================
class _Surface(object):

    def __init__(self, c, x0_mm, ytop_mm):
        self.c = c
        self.x0 = x0_mm
        self.yt = ytop_mm

    def P(self, x, y):
        return (self.x0 + x) * mm, (_PAGE_H - self.yt - y) * mm

    def _trait(self, stroke, sw, dash=None):
        c = self.c
        c.setStrokeColor(M.couleur(stroke))
        c.setLineWidth(sw * mm)
        if dash:
            c.setDash([d * mm for d in dash], 0)
        else:
            c.setDash([], 0)

    def line(self, x1, y1, x2, y2, stroke=_NOIR, sw=.3, dash=None):
        self._trait(stroke, sw, dash)
        a, b = self.P(x1, y1)
        e, f = self.P(x2, y2)
        self.c.line(a, b, e, f)

    def polyline(self, pts, stroke=_NOIR, sw=.3, dash=None):
        self._trait(stroke, sw, dash)
        p = self.c.beginPath()
        p.moveTo(*self.P(*pts[0]))
        for q in pts[1:]:
            p.lineTo(*self.P(*q))
        self.c.drawPath(p, stroke=1, fill=0)

    def polygon(self, pts, fill):
        c = self.c
        c.setFillColor(M.couleur(fill))
        p = c.beginPath()
        p.moveTo(*self.P(*pts[0]))
        for q in pts[1:]:
            p.lineTo(*self.P(*q))
        p.close()
        c.drawPath(p, stroke=0, fill=1)

    def rect(self, x, y, w, h, fill=None, stroke=None, sw=.25, alpha=None):
        if w <= 0 or h <= 0:
            return
        c = self.c
        c.saveState()
        if fill:
            c.setFillColor(M.couleur(fill))
            if alpha is not None:
                c.setFillAlpha(alpha)
        if stroke:
            self._trait(stroke, sw)
        X, Y = self.P(x, y + h)
        c.rect(X, Y, w * mm, h * mm, stroke=1 if stroke else 0, fill=1 if fill else 0)
        c.restoreState()

    def motif(self, x, y, w, h, motif, unite=0.3, stroke=None, sw=.25):
        """Rectangle rempli d'un motif (origine des tuiles = coin haut-gauche de la surface,
        comme patternUnits="userSpaceOnUse")."""
        if w <= 0 or h <= 0:
            return
        X, Y = self.P(x, y + h)
        M.dessiner_motif(self.c, X, Y, w * mm, h * mm, motif, unite * mm, origine=self.P(0, 0))
        if stroke:
            self.rect(x, y, w, h, stroke=stroke, sw=sw)

    def circle(self, cx, cy, r, fill=None, stroke=None, sw=.25):
        c = self.c
        c.saveState()
        if fill:
            c.setFillColor(M.couleur(fill))
        if stroke:
            self._trait(stroke, sw)
        X, Y = self.P(cx, cy)
        c.circle(X, Y, r * mm, stroke=1 if stroke else 0, fill=1 if fill else 0)
        c.restoreState()

    def text(self, x, y, runs, anchor='start', rot=False, espacement=0.0):
        """runs : [(texte, taille_mm, 'n'|'b'|'i', couleur)] ; (x, y) = ligne de base."""
        c = self.c
        larg = sum(M.largeur(t, s * mm, st) + espacement * mm * len(M.txt(t)) for t, s, st, _ in runs)
        X, Y = self.P(x, y)
        c.saveState()
        c.translate(X, Y)
        if rot:
            c.rotate(90)
        dx = 0.0
        if anchor == 'middle':
            dx = -larg / 2.0
        elif anchor == 'end':
            dx = -larg
        for t, s, st, col in runs:
            c.setFillColor(M.couleur(col or '#000000'))
            c.setFont(M.POLICE[st], s * mm)
            if espacement:
                c.drawString(dx, 0, M.txt(t), charSpace=espacement * mm)
            else:
                c.drawString(dx, 0, M.txt(t))
            dx += M.largeur(t, s * mm, st) + espacement * mm * len(M.txt(t))
        c.restoreState()
        return larg / mm


# =====================================================================================
# Calculs de la maquette
# =====================================================================================
def _num(v):
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _dext(r):
    d = r.get('dext')
    return int(round(d)) if d else int(round(r['d']))


def _couches(r):
    """couches() : couches effectives (écrêtées à 0, somme = profondeur) + anomalies."""
    prof = r['tn'] - r['fond']
    T = r['ep']
    anom = []
    reste = [prof]

    def prend(v):
        x = max(0, min(_jsround(_num(v)), reste[0]))
        reste[0] -= x
        return x

    es = prend(T.get('es'))
    gb = prend(T.get('gb'))
    lit = prend(T.get('lit'))
    enr = prend(T.get('enr'))
    remb = reste[0]
    t_es, t_gb, t_lit, t_enr = (_num(T.get(k)) for k in ('es', 'gb', 'lit', 'enr'))
    if es < t_es or gb < t_gb or lit < t_lit:
        anom.append(_t('an_structure'))
    elif enr < t_enr:
        anom.append(_t('an_remb_nul', v=_lon(enr), t=_lon(t_enr)))
    t_remb = T.get('remb')
    if t_remb is not None and t_remb >= 0 and t_remb != remb:
        anom.append(_t('an_remb_recalc', v=_lon(remb), t=_lon(t_remb)))
    d = _dext(r)
    d_gen = prof - lit - d
    if d_gen < 0:
        anom.append(_t('an_dessus_tn', v=_lon(-d_gen)))
    elif d_gen < es + gb:
        anom.append(_t('an_structure_ch', v=_lon(d_gen)))
    bl = r.get('bl')
    if bl is None:
        bl = 100 if prof >= 1300 else 0
    return {'prof': prof, 'es': es, 'gb': gb, 'remb': remb, 'enr': enr, 'lit': lit,
            'dGen': d_gen, 'T': T, 'anom': anom, 'bl': int(round(bl))}


def _actives(r):
    """Numéros d'étiquettes affichés : 5 / 4 absents si la couche de chaussée est désactivée."""
    T = r['ep']
    return [n for n in (5, 4, 6, 2, 3, 1)
            if not (n == 5 and not _num(T.get('es'))) and not (n == 4 and not _num(T.get('gb')))]


def _textes_etiquettes(r, C):
    T = C['T']
    noms = r.get('noms') or {}
    d = _dext(r)
    sup = r.get('enrSup', 150)

    def red(k):
        return _t('reduit', v=_lon(_num(T.get(k)))) if C[k] < _num(T.get(k)) else ''

    return {
        5: {'nom': noms.get(5) or _t('enrobe'), 'q': _t('ch_sup'), 'sub': _t('e_eq', v=_lon(C['es'])),
            'ano': red('es')},
        4: {'nom': noms.get(4) or _t('gb'), 'q': _t('ch_inf'), 'sub': _t('e_eq', v=_lon(C['gb'])),
            'ano': red('gb')},
        6: {'nom': noms.get(6) or _t('remblai'), 'q': '', 'sub': _t('e_eq', v=_lon(C['remb'])),
            'ano': _t('nul') if C['remb'] == 0 else ''},
        2: {'nom': _t('enrobage'), 'q': noms.get('enr') or _t('sable'),
            'sub': _t('e_eq', v=_lon(C['enr'])) + (_t('o_plus', v=_lon(sup)) if C['enr'] == d + sup else ''),
            'ano': red('enr')},
        3: {'nom': _t('cond_n'), 'q': '%s Ø%s' % (r['mat'], _ent(r['d'])), 'sub': 'Ø %s m' % _lon(d),
            'ano': '', 'rz': True},
        1: {'nom': _t('lit'), 'q': noms.get('lit') or _t('sable'), 'sub': _t('e_eq', v=_lon(C['lit'])),
            'ano': red('lit')},
    }


def _largeur_etiquette(e):
    return max(_tw(e['nom'], 2.45, True) + (_tw(' · ' + e['q'], 2.45, False) if e['q'] else 0),
               _tw(e['sub'] + e['ano'], 2.2, False))


def _graduation(S):
    for m in (50, 100, 250, 500, 1000, 2000):
        if m / float(S) >= 8:
            return {'maj': m, 'min': m // 5}
    return {'maj': 2000, 'min': 400}


def _cadrage(r, C, S, force=False):
    g = _graduation(S)
    z_top = int(math.ceil(r['tn'] / float(g['maj']))) * g['maj']
    z_bot = int(math.floor(r['fond'] / float(g['maj']))) * g['maj']
    y0 = _Y_CENTRE - (z_top - z_bot) / float(S) / 2
    y_tn = y0 + (z_top - r['tn']) / float(S)
    y_f = y0 + (z_top - r['fond']) / float(S)
    haut = min(y0 - 0.9, y_tn - 10.5)
    bas = max(y0 + (z_top - z_bot) / float(S) + 1, y_f + 14)
    E = _textes_etiquettes(r, C)
    droite = 46 + r['L'] / float(S) + 30.6 + max(_largeur_etiquette(E[n]) for n in _actives(r))
    tient = (bas - haut <= _CADRE_BAS - _CADRE_HAUT) and droite <= _CADRE_DROITE
    if not tient and not force:
        return None
    if haut < _CADRE_HAUT:
        y0 += _CADRE_HAUT - haut
    elif bas > _CADRE_BAS:
        y0 -= min(bas - _CADRE_BAS, haut - _CADRE_HAUT)
    return {'S': S, 'g': g, 'zTop': z_top, 'zBot': z_bot, 'y0': y0, 'tient': tient}


def _echelle_mini(r, projet):
    C = _couches(r)
    S0 = projet.get('echelle') or SERIE[0]
    for S in SERIE:
        if S >= S0 - 1e-9 and _cadrage(r, C, S):
            return S
    return SERIE[-1]


# =====================================================================================
# Dessin de la coupe (coupeSVG)
# =====================================================================================
def _dessiner_coupe(sf, r, S):
    def f(v):
        return v / float(S)

    C = _couches(r)
    K = _cadrage(r, C, S, True)
    prof, bl = C['prof'], C['bl']
    z_top, z_bot, y0 = K['zTop'], K['zBot'], K['y0']
    coul = r['coul']
    d = _dext(r)

    def Y(zz):
        return _r2(y0 + (z_top - zz) / float(S))

    yTN, yF = Y(r['tn']), Y(r['fond'])

    def D(dep):
        return _r2(yTN + f(dep))

    dEs = C['es']
    dGb = dEs + C['gb']
    dRe = dGb + C['remb']
    dEn = dRe + C['enr']
    dLi = dEn + C['lit']
    xR, xg, x0 = 16, 21, 46
    x1 = _r2(x0 + f(r['L']))
    xm = _r2((x0 + x1) / 2.0)
    xc, xt, xb, xp = x1 + 11, x1 + 18, x1 + 22, x1 + 27
    xa = _r2(x0 + f(bl)) if bl else x0
    xz = _r2(x1 - f(bl)) if bl else x1
    R = f(d) / 2.0
    yc = D(dEn - d / 2.0)
    yGen = D(C['dGen'])
    yFE = Y(r['fe'])

    # règle des altitudes NGF
    sf.text(4, _r2((Y(z_top) + Y(z_bot)) / 2), [(_t('altitude'), 2.3, 'n', '#444444')], 'middle', rot=True)
    sf.line(xR, Y(z_top), xR, Y(z_bot), _NOIR, .3)
    zz = z_bot
    while zz <= z_top:
        maj = zz % K['g']['maj'] == 0
        y = Y(zz)
        sf.line(xR, y, xR + (3 if maj else 1.5), y, _NOIR, .3 if maj else .18)
        if maj:
            sf.text(xR - 1.4, _r2(y + .75), [(_alt(zz), 2.1, 'n', '#333333')], 'end')
        zz += K['g']['min']

    # terrain naturel de part et d'autre
    sf.motif(xg, yTN, x0 - xg, _r2(yF + 5 - yTN), 'tn')
    sf.motif(x1, yTN, 7, _r2(yF + 5 - yTN), 'tn')

    # couches (entre les panneaux de blindage) ; couche d'épaisseur nulle non dessinée
    W = _r2(xz - xa)
    for a, b, p in ((0, dEs, 'enrobe'), (dEs, dGb, 'gb'), (dGb, dRe, 'remblai'), (dRe, dEn, 'enrobage'),
                    (dEn, dLi, 'lit')):
        if b > a:
            sf.motif(xa, D(a), W, _r2(D(b) - D(a)), p)
    vus = []
    for dd in (dEs, dGb, dRe, dEn):
        if dd not in vus:
            vus.append(dd)
    for dd in vus:
        if 0 < dd < prof:
            sf.line(xa, D(dd), xz, D(dd), '#555555', .15)
    if C['dGen'] > 0:
        sf.line(xa + 1.5, yGen, xz - 1.5, yGen, '#7A6230', .15, dash=(.7, .5))

    # niveaux repérés sur la règle
    sf.line(xR, yTN, xg, yTN, '#555555', .2, dash=(1, .6))
    sf.line(xR, yFE, xm, yFE, coul, .22, dash=(1, .6))
    sf.line(xR, yF, x0, yF, '#555555', .2, dash=(1, .6))

    # conduite
    fs = _r2(min(2.3, R * 0.45))
    sf.circle(xm, yc, _r2(max(R - .35, .3)), fill='#FFFFFF', stroke=coul,
              sw=.7 if R >= 3 else (.45 if R >= 1.5 else .4))
    if R >= 3:
        sf.text(xm, _r2(yc + fs * .36), [('Ø%s' % _ent(r['d']), fs, 'b', coul)], 'middle')

    # parois, TN, blindage
    sf.polyline([(x0, yTN), (x0, yF), (x1, yF), (x1, yTN)], _NOIR, .3)
    sf.line(xg, yTN, x1 + 7, yTN, _NOIR, .4)
    if bl:
        yH = _r2(yTN - 4)
        wP = _r2(xa - x0)
        cxG = _r2((x0 + xa) / 2.0)
        cxD = _r2((xz + x1) / 2.0)
        for a, b in ((x0, xa), (xz, x1)):
            sf.motif(a, yH, _r2(b - a), _r2(yF - yH), 'blind', unite=1.0,
                     stroke=_NOIR, sw=.25 if wP >= 2.5 else .18)
        bras = xm - 6.5 >= cxG + 3.2
        g_pts = [(xm - 6.5, yTN - 9.3)] + ([(_r2(cxG + 2.2), yTN - 9.3)] if bras else []) + [(cxG, _r2(yH - .5))]
        d_pts = [(xm + 6.5, yTN - 9.3)] + ([(_r2(cxD - 2.2), yTN - 9.3)] if bras else []) + [(cxD, _r2(yH - .5))]
        sf.polyline(g_pts, '#333333', .15)
        sf.polyline(d_pts, '#333333', .15)
        sf.text(xm, yTN - 8.5, [(_t('blindage_d'), 2.3, 'n', '#333333')], 'middle')

    # étiquettes de niveaux (à gauche)
    def tri(x, y, c):
        sf.polygon([(x - 1.1, _r2(y - 1.9)), (x + 1.1, _r2(y - 1.9)), (x, y)], c)

    yFEt = min(yFE, _r2(yF - 5.6))
    tri(23.5, yTN, _NOIR)
    sf.text(26, _r2(yTN - .8), [(_t('tn_abr') + ' ', 2.2, 'n', _NOIR), (_alt(r['tn']), 2.2, 'b', _NOIR)])
    sf.rect(21.5, _r2(yFEt - 6), 24, 5.7, fill='#FFFFFF', alpha=.92)
    sf.text(22.2, _r2(yFEt - 3.7), [(r['feCourt'], 1.95, 'n', '#555555')])
    tri(23.5, yFE, coul)
    sf.text(26, _r2(yFEt - .8), [(_alt(r['fe']), 2.2, 'b', coul)])
    sf.rect(21.5, _r2(yF - 3), 24, 2.8, fill='#FFFFFF', alpha=.92)
    tri(23.5, yF, _NOIR)
    sf.text(26, _r2(yF - .8), [(_alt(r['fond']), 2.2, 'b', '#000000')])
    sf.rect(21.5, _r2(yF + .4), 24, 2.9, fill='#FFFFFF', alpha=.92)
    sf.text(22.2, _r2(yF + 2.7), [(_t('fond_fouille'), 1.95, 'n', '#555555')])

    # cotes de largeur (bas)
    libre = r['L'] - 2 * bl - d
    e1 = int(math.floor(libre / 2.0))
    e2 = libre - e1
    yc1, yc2 = _r2(yF + 5.2), _r2(yF + 10.6)
    if bl:
        xsL = [x0, _r2(x0 + f(bl)), _r2(xm - R), _r2(xm + R), _r2(x1 - f(bl)), x1]
        vals, iD = [bl, e1, d, e2, bl], 2
    else:
        xsL = [x0, _r2(xm - R), _r2(xm + R), x1]
        vals, iD = [e1, d, e2], 1
    for x in xsL:
        sf.line(x, _r2(yF + .8), x, _r2(yc2 + 1) if (x == x0 or x == x1) else _r2(yc1 + 1), '#777777', .13)

    def tick(x, y):
        sf.line(_r2(x - .8), _r2(y + .8), _r2(x + .8), _r2(y - .8), _NOIR, .18)

    sf.line(x0, yc1, x1, yc1, _NOIR, .18)
    for x in xsL:
        tick(x, yc1)
    sf.line(x0, yc2, x1, yc2, _NOIR, .18)
    tick(x0, yc2)
    tick(x1, yc2)
    deportes = []
    for i, v in enumerate(vals):
        est_d = i == iD
        tx = ('Ø ' if est_d else '') + _lon(v)
        w = _tw(tx, 1.95, est_d)
        x = _r2((xsL[i] + xsL[i + 1]) / 2.0)
        y = _r2(yc1 - .7)
        a = 'middle'
        run = [(tx, 1.95, 'b' if est_d else 'n', coul if est_d else '#000000')]
        if w + 1.2 > xsL[i + 1] - xsL[i]:
            if i == 0:
                x, a = _r2(x0 - 1.1), 'end'
            elif i == len(vals) - 1:
                x, a = _r2(x1 + 1.1), 'start'
            else:
                y = _r2(yc1 + 2.6)
            xr = x - w if a == 'end' else (x if a == 'start' else x - w / 2.0)
            deportes.append((xr, x, y, w, a, run))
            continue
        sf.text(x, y, run, a)
    totA = _lon(r['L']) + ' m '
    if bl:
        totB = _t('larg_tr') + _t('entre_bl', v=_lon(r['L'] - 2 * bl))
    elif r.get('blMotif') == 'saisie' and prof >= 1300:
        totB = _t('larg_tr') + _t('bl_non_dessine')
    else:
        totB = _t('larg_tr') + _t('sans_bl')
    xTot = _r2(max(xm, 1 + (_tw(totA, 2.4, True) + _tw(totB, 2.1, False)) / 2.0))
    sf.text(xTot, _r2(yc2 + 3), [(totA, 2.4, 'b', '#000000'), (totB, 2.1, 'n', '#555555')], 'middle')

    # chaîne de cotes des couches + profondeur totale (droite)
    ch = sorted(set(v for v in (0, dEs, dGb, dRe, C['dGen'], dEn, dLi) if 0 <= v <= prof))
    couche = {0, dEs, dGb, dRe, dEn, dLi}
    for dd in ch:
        sf.line(x1 if dd in couche else _r2(xm + R), D(dd), xt + 2 if (dd == 0 or dd == dLi) else xc + 2, D(dd),
                '#888888', .13, dash=(.5, .4))
    sf.line(xc, yTN, xc, yF, _NOIR, .18)
    sf.line(xt, yTN, xt, yF, _NOIR, .18)
    for dd in ch:
        sf.line(xc - .9, _r2(D(dd) + .9), xc + .9, _r2(D(dd) - .9), _NOIR, .18)
    for y in (yTN, yF):
        sf.line(xt - .9, _r2(y + .9), xt + .9, _r2(y - .9), _NOIR, .18)

    # étiquettes numérotées + traits de rappel
    E = _textes_etiquettes(r, C)

    def dx(k):
        return _r2(max(xa + 1.5, xz - k))

    if xz - 8 >= xm + R + 1:
        dot_enr = [_r2(xz - 8), D(dRe + min(75, C['enr'] / 2.0))]
    else:
        dot_enr = [_r2((xm + R + xz) / 2.0), yc]
    L = [
        {'n': 5, 'dot': [dx(9), D(dEs / 2.0)], 't': yTN - 8},
        {'n': 4, 'dot': [dx(12), D(dEs + C['gb'] / 2.0)], 't': D(dEs + C['gb'] / 2.0) + 3},
        {'n': 6, 'dot': [dx(14), D(dGb + C['remb'] / 2.0)], 't': D(dGb + C['remb'] / 2.0) - 4},
        {'n': 2, 'dot': dot_enr, 't': dot_enr[1] - 4},
        {'n': 3, 'dot': [_r2(xm + R * .866), _r2(yc - R * .5)], 't': yc},
        {'n': 1, 'dot': [dx(9), D(dEn + C['lit'] / 2.0)], 't': D(dEn + C['lit'] / 2.0) + 4},
    ]
    act = _actives(r)
    L = [dict(l, **E[l['n']]) for l in L if l['n'] in act]
    L.sort(key=lambda l: l['dot'][1])
    t_min, t_max = 2.6, 145.6
    t0 = [min(max(l['t'], t_min), t_max) for l in L]

    def place(g):
        for i, l in enumerate(L):
            l['t'] = max(t0[i], L[i - 1]['t'] + g) if i else t0[0]

    place(13)
    if L[-1]['t'] > t_max:
        g = max(7, min(13, (t_max - t_min) / (len(L) - 1)))
        place(g)
        L[-1]['t'] = min(L[-1]['t'], t_max)
        for i in range(len(L) - 2, -1, -1):
            L[i]['t'] = min(L[i]['t'], L[i + 1]['t'] - g)

    xs = xt - 2
    cuts = [yTN, yF]
    for l in L:
        ex, ey = l['dot']
        t = l['t']
        if ex < xs < xb:
            cuts.append(ey + (t - ey) * (xs - ex) / (xb - ex))
    cuts.sort()
    gy, gmax = (yTN + yF) / 2.0, 0
    for i in range(1, len(cuts)):
        a = max(cuts[i - 1], yTN)
        b = min(cuts[i], yF)
        if b - a > gmax:
            gmax, gy = b - a, (a + b) / 2.0
    sf.text(xt - 1.1, _r2(gy), [('%s %s m' % (_t('prof_tot') if gmax >= 26 else _t('prof_court'), _lon(prof)),
                                 2.3, 'b', '#000000')], 'middle', rot=True)
    for l in L:
        y = _r2(l['t'])
        c = coul if l.get('rz') else _NOIR
        sf.polyline([tuple(l['dot']), (xb, y), (xp - 2.3, y)], _NOIR, .15)
        sf.circle(l['dot'][0], l['dot'][1], .5, fill=_NOIR, stroke='#FFFFFF', sw=.15)
        sf.circle(xp, y, 2.3, fill='#FFFFFF', stroke=c, sw=.3 if l.get('rz') else .22)
        sf.text(xp, _r2(y + .9), [(str(l['n']), 2.5, 'b', c)], 'middle')
        runs = [(l['nom'] + (' ' if l['q'] else ''), 2.45, 'b', _NOIR)]
        if l['q']:
            runs.append(('· ' + l['q'], 2.45, 'n', '#666666'))
        sf.text(xp + 3.6, _r2(y - .4), runs)
        runs = [(l['sub'], 2.2, 'n', '#333333')]
        if l['ano']:
            runs.append((l['ano'], 2.2, 'n', _ORANGE))
        sf.text(xp + 3.6, _r2(y + 2.9), runs)

    for xr, x, y, w, a, run in deportes:
        sf.rect(_r2(xr - .3), _r2(y - 1.6), _r2(w + .6), 2, fill='#FFFFFF', alpha=.92)
        sf.text(x, y, run, a)
    return C


# =====================================================================================
# Échelle graphique
# =====================================================================================
def _dessiner_echelle_graphique(sf, S):
    B = None
    for m_, n_ in ((5, 5), (2, 5), (1, 5), (.5, 5), (.3, 6)):
        if m_ * 1000 / float(S) <= 200 / 3.0 + 1e-9:
            B = (m_, n_)
            break
    Lm, n = B or (.3, 6)
    Lp = Lm * 1000 / float(S)
    if n == 6:
        cotes = [[k * Lp / 6, _fr(k * Lm / 6, 2)] for k in (0, 2, 4, 6)]
    else:
        cotes = [[0, ''], [Lp / 2, _fr(Lm / 2, 2)], [Lp, _fr(Lm, 2)]]
    cotes[0][1] = '0'
    cotes[-1][1] += ' m'
    for k in range(n):
        sf.rect(_r2(2 + k * Lp / n), 1, _r2(Lp / n), 1.6, fill='#FFFFFF' if k % 2 else _NOIR)
    sf.rect(2, 1, _r2(Lp), 1.6, stroke=_NOIR, sw=.25)
    for x, t in cotes:
        sf.text(_r2(2 + x), 5.6, [(t, 2.2, 'n', '#333333')], 'middle')


# =====================================================================================
# Mise en page : texte, coupure de lignes
# =====================================================================================
def _mots(runs):
    """Découpe des segments [(texte, style, couleur)] en mots (espace final rattaché)."""
    out = []
    for t, st, col in runs:
        cur = ''
        for ch in t:
            cur += ch
            if ch == ' ':
                out.append((cur, st, col))
                cur = ''
        if cur:
            out.append((cur, st, col))
    return out


def _couper(runs, larg_mm, corps):
    """Coupure gloutonne aux espaces (pas aux espaces insécables). Renvoie une liste de lignes."""
    lignes, ligne, w = [], [], 0.0
    for mot in _mots(runs):
        wm = _twp(mot[0].rstrip(' '), corps, mot[1])
        if ligne and w + wm > larg_mm + 1e-6:
            lignes.append(ligne)
            ligne, w = [], 0.0
        ligne.append(mot)
        w += _twp(mot[0], corps, mot[1])
    if ligne:
        lignes.append(ligne)
    return lignes or [[]]


def _ecrire(c, x_mm, y_mm, runs, corps, espacement=0.0, align='start'):
    """Écrit des segments [(texte, style, couleur[, corps])] ; (x, y) en mm depuis le haut, y = ligne de base."""
    tot = 0.0
    for r in runs:
        cp = r[3] if len(r) > 3 else corps
        tot += _twp(r[0], cp, r[1], espacement)
    if align == 'end':
        x_mm -= tot
    elif align == 'middle':
        x_mm -= tot / 2.0
    X = x_mm * mm
    for r in runs:
        t, st, col = r[0], r[1], r[2]
        cp = r[3] if len(r) > 3 else corps
        c.setFillColor(M.couleur(col))
        c.setFont(M.POLICE[st], cp)
        if espacement:
            c.drawString(X, (_PAGE_H - y_mm) * mm, M.txt(t), charSpace=espacement * mm)
        else:
            c.drawString(X, (_PAGE_H - y_mm) * mm, M.txt(t))
        X += _twp(t, cp, st, espacement) * mm
    return tot


def _rect(c, x, y, w, h, fill=None, stroke=None, sw=.25):
    """Rectangle en mm depuis le haut de la page."""
    c.saveState()
    if fill:
        c.setFillColor(M.couleur(fill))
    if stroke:
        c.setStrokeColor(M.couleur(stroke))
        c.setLineWidth(sw * mm)
    c.rect(x * mm, (_PAGE_H - y - h) * mm, w * mm, h * mm, stroke=1 if stroke else 0, fill=1 if fill else 0)
    c.restoreState()


def _hline(c, x1, x2, y, coul, ep):
    c.saveState()
    c.setStrokeColor(M.couleur(coul))
    c.setLineWidth(ep * mm)
    c.line(x1 * mm, (_PAGE_H - y) * mm, x2 * mm, (_PAGE_H - y) * mm)
    c.restoreState()


def _nom_long(t):
    return len(str(t)) > 24


def _couper_nom(nom, larg_mm, corps):
    """Nom long sans espace : coupure après « _ » (nomH), lignes de largeur <= larg_mm."""
    morceaux, cur = [], ''
    for ch in str(nom):
        cur += ch
        if ch == '_':
            morceaux.append(cur)
            cur = ''
    if cur:
        morceaux.append(cur)
    lignes, ligne = [], ''
    for m_ in morceaux:
        if ligne and _twp(ligne + m_, corps, 'b') > larg_mm + 1e-6:
            lignes.append(ligne)
            ligne = ''
        ligne += m_
    if ligne:
        lignes.append(ligne)
    return lignes


def _ellipse(texte, larg_mm, corps, style='b'):
    """text-overflow: ellipsis sur larg_mm."""
    if _twp(texte, corps, style) <= larg_mm:
        return texte
    s = texte
    while s and _twp(s + '…', corps, style) > larg_mm:
        s = s[:-1]
    return s + '…'


def _logo_defaut():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'icon', 'logo-full.png')
    return p if os.path.isfile(p) else None


# =====================================================================================
# En-tête
# =====================================================================================
def _dessiner_entete(c, projet, r, prof, logo):
    coul = r['coul']
    nom = str(projet.get('nom') or '—')
    # --- cartouche (à droite) : th 17 mm, td >= 34 mm ; 7,5 pt ; bordures 0,25 mm #9A9A9A
    corps = 7.5
    lh = _lh(corps)
    tag_w = _twp(r['code'], 6.5, 'b') + 2.4
    lignes_nom = _couper_nom(nom, 54, corps) if _nom_long(nom) else [nom]
    # nom long : bloc de 54 mm maxi, coupé après « _ » ; s'il tient sur une ligne, largeur naturelle
    w_nom = 54.0 if len(lignes_nom) > 1 else _twp(nom, corps, 'b')
    w_td = max(34.0, w_nom + 4.4, _twp(projet.get('date', ''), corps, 'b') + 4.4,
               tag_w + 1 + _twp(r['lib'], corps, 'b') + 4.4)
    w_th = 17.0
    # ligne « Réseau » : l'étiquette (inline-block, padding 0,2 mm) agrandit la ligne
    h_tag = max(_bl(corps), _bl(6.5) + .2) + max(lh - _bl(corps), _lh(6.5) - _bl(6.5) + .2)
    rows = [len(lignes_nom) * lh + 1.6, lh + 1.6, h_tag + 1.6]
    h_cart = sum(rows) + 4 * .25
    h_titre = _lh(7) + .5 + _lh(17) + .3 + _lh(9)
    H = max(h_cart, h_titre, 12.5)
    xc = _PAGE_W - _MX - w_th - w_td
    yc0 = _MH + (H - h_cart) / 2.0
    y = yc0 + .125
    for k, hr in enumerate(rows):
        hh = hr + .25
        _rect(c, xc, y, w_th, hh, fill='#EFEFEF', stroke='#9A9A9A', sw=.25)
        _rect(c, xc + w_th, y, w_td, hh, stroke='#9A9A9A', sw=.25)
        y_mid = y + hh / 2.0
        yb = y_mid - lh / 2.0 + _bl(corps)
        if k == 2:
            yb = y_mid - h_tag / 2.0 + max(_bl(corps), _bl(6.5) + .2)
        lib = (_t('projet'), _t('date'), _t('reseau_th'))[k]
        _ecrire(c, xc + 2.2, yb, [(lib, 'n', '#555555')], corps)
        xv = xc + w_th + 2.2
        if k == 0:
            y_l = y_mid - len(lignes_nom) * lh / 2.0 + _bl(corps)
            for ln in lignes_nom:
                _ecrire(c, xv, y_l, [(ln, 'b', _NOIR)], corps)
                y_l += lh
        elif k == 1:
            _ecrire(c, xv, yb, [(projet.get('date', ''), 'b', _NOIR)], corps)
        else:
            th = _lh(6.5) + .4
            _rect(c, xv, yb - .2 - _bl(6.5), tag_w, th, fill=coul)
            _ecrire(c, xv + 1.2, yb, [(r['code'], 'b', '#FFFFFF')], 6.5)
            _ecrire(c, xv + tag_w + 1, yb, [(r['lib'], 'b', _NOIR)], corps)
        y += hh
    # --- logo
    x = _MX
    if logo:
        try:
            img = logo if isinstance(logo, ImageReader) else ImageReader(logo)
            iw, ih = img.getSize()
            lw = 12.5 * iw / float(ih)
            c.drawImage(img, x * mm, (_PAGE_H - _MH - H / 2.0 - 6.25) * mm, lw * mm, 12.5 * mm, mask='auto')
            x += lw
        except Exception:   # logo illisible : planche sans logo
            x += 0
    x += 6
    # --- bloc titre (filet gauche 0,3 mm #BDBDBD, padding 5 mm)
    c.saveState()
    c.setStrokeColor(M.couleur('#BDBDBD'))
    c.setLineWidth(.3 * mm)
    c.line((x + .15) * mm, (_PAGE_H - _MH) * mm, (x + .15) * mm, (_PAGE_H - _MH - H) * mm)
    c.restoreState()
    xt = x + .3 + 5
    y = _MH + (H - h_titre) / 2.0
    _ecrire(c, xt, y + _bl(7), [(_t('kicker').upper(), 'n', '#6A6A6A')], 7, espacement=.4)
    y += _lh(7) + .5
    _ecrire(c, xt, y + _bl(17), [(_t('titre'), 'b', _NOIR), (_t('reseau', code=r['code']), 'b', coul)],
            17, espacement=.1)
    y += _lh(17) + .3
    nom_e = _ellipse(nom, 36, 9) if _nom_long(nom) else nom
    _ecrire(c, xt, y + _bl(9),
            [(_t('projet') + ' ', 'n', '#333333'), (nom_e, 'b', '#333333'),
             (_t('ligne_projet', mat=r['mat'], d=_ent(r['d']), L=_lon(r['L']), p=_lon(prof)), 'n', '#333333')], 9)
    # --- filet
    y_regle = _MH + H + 2.4
    _rect(c, _MX, y_regle, _PAGE_W - 2 * _MX, .9, fill=coul)
    return y_regle + .9


def _titre_section(c, x, y, w, num, titre, coul, aside=''):
    """Titre de section (façon variante 1) ; y = haut ; retourne le bas (marge 1,4 mm comprise)."""
    y += 2.6
    corps = 9.5
    yb = y + _bl(corps)
    esp = 0.08 * corps * 25.4 / 72.0
    _ecrire(c, x, yb, [(num, 'b', coul)], corps)
    xt = x + max(4.0, _twp(num, corps, 'b')) + 2.5
    _ecrire(c, xt, yb, [(titre.upper(), 'b', coul)], corps, espacement=esp)
    if aside:
        _ecrire(c, x + w, yb, [(aside, 'n', '#555555')], 6.8, align='end')
    yl = y + _lh(corps) + .7
    _hline(c, x, x + w, yl + .175, coul, .35)
    return yl + .35 + 1.4


# =====================================================================================
# Colonne de droite : caractéristiques, notes, échelle graphique
# =====================================================================================
def _lignes_caracteristiques(r, C):
    coul = r['coul']
    prof, bl = C['prof'], C['bl']
    d = _dext(r)
    gen_sup = r['fond'] + C['lit'] + d
    recouv = r['tn'] - gen_sup
    B, G = 'b', 'n'
    if bl:
        bl_runs = [(_t('bl_oui', v=_lon(bl)), B, _NOIR),
                   (_t('bl_seuil') if prof >= 1300 else _t('bl_impose'), G, '#666666')]
    elif r.get('blMotif') == 'saisie' and prof >= 1300:
        bl_runs = [(_t('bl_saisie'), B, _NOIR), (_t('bl_saisie_g'), G, '#666666')]
    else:
        bl_runs = [(_t('bl_aucun'), B, _NOIR), (_t('bl_aucun_g'), G, '#666666')]
    lignes = [
        (_t('reseau_th'), [(r['code'], B, coul), (' — ' + r['lib'], B, _NOIR)]),
        (_t('conduite'), [('%s Ø%s ' % (r['mat'], _ent(r['d'])), B, _NOIR), (_t('dext', v=_lon(d)), G, '#666666')]),
        (_t('largeur'), [(_lon(r['L']) + ' m ', B, _NOIR), ('(%s)' % r['fasc'], G, '#666666')]),
        (_t('blindage'), bl_runs),
        (_t('tn'), [(_alt(r['tn']) + _t('ngf'), B, _NOIR)]),
        (_t('gen_sup'), [(_alt_p(gen_sup) + _t('ngf'), B, _NOIR)]),
        (r['feLong'], [(_alt(r['fe']), B, coul), (_t('ngf'), B, _NOIR)]),
        (_t('fond'), [(_alt(r['fond']) + _t('ngf') + ' ', B, _NOIR), ('(%s − %s)' % (_t('tn_abr'), _lon(prof)), G, '#666666')]),
        (_t('prof'), [(_lon(prof) + ' m', B, _NOIR)]),
        (_t('recouv'), [(_lon(recouv) + ' m ', B, _NOIR), (_t('recouv_g'), G, '#666666')]),
    ]
    return lignes


def _dessiner_kv(c, x, y, w, r, C):
    corps = 7.8
    lh = _lh(corps)
    w_th = 31.0
    for th, runs in _lignes_caracteristiques(r, C):
        l_th = _couper([(th, 'n', '#555555')], w_th - 1.6, corps)
        l_td = _couper(runs, w - w_th - 1.6, corps)
        n = max(len(l_th), len(l_td))
        yb = y + 1.55 + _bl(corps)
        for k, ln in enumerate(l_th):
            _ecrire(c, x + .8, yb + k * lh, ln, corps)
        for k, ln in enumerate(l_td):
            _ecrire(c, x + w_th + .8, yb + k * lh, ln, corps)
        y += n * lh + 3.1
        _hline(c, x, x + w, y + _PX / 2, '#E0E0E0', .2)
        y += _PX
    if C['anom']:
        lh_a = _lh(corps, 1.3)
        l_th = _couper([(_t('controle'), 'n', '#555555')], w_th - 1.6, corps)
        l_td = []
        for a in C['anom']:
            l_td += _couper([(a, 'n', _ORANGE)], w - w_th - 1.6, corps)
        yb = y + 1.55 + _bl(corps, 1.3)
        for k, ln in enumerate(l_th):
            _ecrire(c, x + .8, yb + k * lh, ln, corps)
        for k, ln in enumerate(l_td):
            _ecrire(c, x + w_th + .8, yb + k * lh_a, ln, corps)
        y += max(len(l_td) * lh_a, len(l_th) * lh) + 3.1
        _hline(c, x, x + w, y + _PX / 2, '#E0E0E0', .2)
        y += _PX
    return y


def _notes(r, C, S):
    bl, prof = C['bl'], C['prof']
    if bl:
        n3 = _t('note3_bl', v=_lon(bl))
    elif r.get('blMotif') == 'saisie' and prof >= 1300:
        n3 = _t('note3_saisie')
    else:
        n3 = _t('note3_sans')
    return [_t('note1'), _t('note2'), n3, _t('note4', e=_fmt_s(S))]


def _dessiner_notes(c, x, y_bas, w, r, C, S):
    """Bloc « Notes » calé en bas (margin-top: auto) ; y_bas = bas du bloc."""
    corps = 6.9
    lh = _lh(corps, 1.45)
    larg_txt = w - 1.2 - 4 - 2.4
    lignes = []
    for n_ in _notes(r, C, S):
        lignes.append(_couper([(n_, 'n', '#444444')], larg_txt, corps))
    nb = sum(len(l_) for l_ in lignes)
    h_tit = _lh(6.8, 1.45)
    h = 1.3 + h_tit + .3 + nb * lh + 1.3
    y = y_bas - h
    _rect(c, x, y, w, h, fill='#F6F6F6')
    _rect(c, x, y, 1.2, h, fill='#BDBDBD')
    xt = x + 1.2 + 2
    yy = y + 1.3
    _ecrire(c, xt, yy + _bl(6.8, 1.45), [(_t('notes').upper(), 'b', _NOIR)], 6.8,
            espacement=.2)
    yy += h_tit + .3
    off = _bl(corps, 1.45)
    for bloc in lignes:
        _ecrire(c, xt, yy + off, [('–', 'n', '#444444')], corps)
        for ln in bloc:
            _ecrire(c, xt + 2.4, yy + off, ln, corps)
            yy += lh
    return y


# =====================================================================================
# Pied de page (cartouche)
# =====================================================================================
def _dessiner_pied(c, projet, r, S, i, n):
    coul = r['coul']
    nom = str(projet.get('nom') or '—')
    x0, x1 = _MX, _PAGE_W - _MX
    # ligne du bas
    h_bas = _lh(6.4)
    yb = _PAGE_H - _MB - h_bas + _bl(6.4)
    ind = _t('indicatif').upper()
    w_l = _ecrire(c, x0, yb, [(ind, 'b', '#C00000')], 6.4, espacement=.2)
    w_l += _ecrire(c, x0 + w_l, yb, [(_t('indicatif_suite'), 'n', '#444444')], 6.4)
    droite = _t('bas_droite', nom=nom)
    w_r = _twp(droite, 6.4, 'n')
    _ecrire(c, x1, yb, [(droite, 'n', '#444444')], 6.4, align='end')
    if r.get('fictif'):
        demo = _t('demo')
        w_m = _twp(demo, 6.4, 'i')
        xm_ = x0 + w_l + (x1 - x0 - w_l - w_m - w_r) / 2.0
        _ecrire(c, xm_, yb, [(demo, 'i', '#777777')], 6.4)
    # cartouche : 6 cases
    h_small = _lh(5.6)
    h_b = _lh(7.8)
    h = .7 + h_small + h_b + .9 + .3
    y_bot = _PAGE_H - _MB - h_bas - .9
    y = y_bot - h
    ech = _fmt_s(S)
    objet = [(_t('titre'), 'b', _NOIR), (_t('reseau', code=r['code']), 'b', coul),
             (' · %s Ø%s' % (r['mat'], _ent(r['d'])), 'b', _NOIR)]
    fixes = [27.0, 25.0, 14.0, 21.0]
    dispo = (x1 - x0) - sum(fixes)
    if _nom_long(nom):
        wp = _twp(nom, 7.8, 'b') + 4.3
        wo = sum(_twp(t, 7.8, st) for t, st, _ in objet) + 4.3
        w_proj = dispo * wp / (wp + wo)
    else:
        w_proj = 42.0
    larg = [w_proj, dispo - w_proj] + fixes
    cases = [
        (_t('projet'), [(nom, 'b', _NOIR, 7.8)]),
        (_t('objet'), [(t, st, col, 7.8) for t, st, col in objet]),
        (_t('echelle'), [('1:' + ech, 'b', _NOIR, 7.8), (' (A4)', 'n', '#666666', 7.4)]),
        (_t('date'), [(projet.get('date', ''), 'b', _NOIR, 7.8)]),
        (_t('indice'), [(str(projet.get('indice', '')), 'b', _NOIR, 7.8)]),
        (_t('page'), [('%d / %d' % (i, n), 'b', '#FFFFFF', 7.8)]),
    ]
    x = x0
    for k, (lib, segs) in enumerate(cases):
        w = larg[k]
        page = k == 5
        _rect(c, x, y, w, h, fill=_NOIR if page else '#FFFFFF', stroke=_NOIR, sw=.3)
        ys = y + .15 + .7 + _bl(5.6)
        yv = y + .15 + .7 + h_small + _bl(7.8)
        if page:
            _ecrire(c, x + w / 2.0, ys, [(lib.upper(), 'n', '#CCCCCC')], 5.6, espacement=.2, align='middle')
            _ecrire(c, x + w / 2.0, yv, segs, 7.8, align='middle')
        else:
            _ecrire(c, x + 2.15, ys, [(lib.upper(), 'n', '#666666')], 5.6, espacement=.2)
            _ecrire(c, x + 2.15, yv, segs, 7.8)
        x += w
    return y


# =====================================================================================
# Planche
# =====================================================================================
def _planche(c, projet, r, i, n, S, logo):
    C = _couches(r)
    prof = C['prof']
    coul = r['coul']
    y_corps = _dessiner_entete(c, projet, r, prof, logo)
    y_pied = _dessiner_pied(c, projet, r, S, i, n)
    y_bas_corps = y_pied - 2.0
    ech = _fmt_s(S)
    # colonne dessin
    y_svg = _titre_section(c, _MX, y_corps, _LARG, '1', _t('sect1', code=r['code']), coul,
                           _t('aside1', e=ech))
    sf = _Surface(c, _MX, y_svg)
    _dessiner_coupe(sf, r, S)
    # colonne de droite
    y = _titre_section(c, _COL_T, y_corps, _COL_T_W, '2', _t('sect2'), coul)
    _dessiner_kv(c, _COL_T, y, _COL_T_W, r, C)
    # échelle graphique (en bas) puis notes au-dessus
    y_svg_ech = y_bas_corps - 8.0
    h_et = _lh(7.2)
    y_et = y_svg_ech - .6 - h_et
    _ecrire(c, _COL_T, y_et + _bl(7.2),
            [(_t('ech_graph'), 'n', '#333333', 6.6), ('1:' + ech, 'b', '#333333', 7.2)], 6.6)
    _dessiner_echelle_graphique(_Surface(c, _COL_T, y_svg_ech), S)
    _dessiner_notes(c, _COL_T, y_et - 3.0, _COL_T_W, r, C, S)
    return C


def generer_planche_coupe_type(projet, reseaux, chemin_pdf, logo=None, langue=None):
    """Écrit la planche « coupe type » (A4 paysage, une page par réseau) dans chemin_pdf.

    projet / reseaux : format PROJET / RESEAUX de la maquette coupes_types.html (voir l'en-tête).
    logo   : chemin d'image (défaut : icon/logo-full.png du plugin) ; False = sans logo.
    langue : 'fr', 'en'… (défaut : langue de CanaPlan, sinon français).
    Retourne [{'code', 'echelle', 'anomalies'}] (une entrée par page).
    """
    if not reseaux:
        raise ValueError('aucun réseau')
    _ETAT['langue'] = (langue or _langue_courante() or 'fr')
    M.enregistrer_polices()
    if logo is None:
        logo = _logo_defaut()
    projet = dict(projet or {})
    projet.setdefault('date', datetime.date.today().strftime('%d/%m/%Y'))
    projet.setdefault('indice', 'A')
    projet.setdefault('echelle', 5)
    ech = [_echelle_mini(r, projet) for r in reseaux]
    if projet.get('echelleCommune') is True:
        ech = [max(ech)] * len(ech)
    c = rl_canvas.Canvas(chemin_pdf, pagesize=(_PAGE_W * mm, _PAGE_H * mm))
    c.setTitle('%s%s' % (_t('titre'), projet.get('nom', '')))
    c.setAuthor('CanaPlan')
    c.setCreator('CanaPlan')
    bilan = []
    for k, r in enumerate(reseaux):
        C = _planche(c, projet, r, k + 1, len(reseaux), ech[k], logo or None)
        bilan.append({'code': r['code'], 'echelle': '1:' + _fmt_s(ech[k]), 'S': ech[k], 'anomalies': C['anom']})
        c.showPage()
    c.save()
    return bilan
