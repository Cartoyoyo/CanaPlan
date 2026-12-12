# -*- coding: utf-8 -*-
"""
rapport_cubature_pdf.py — Rapport PDF « Cubature — Remblai de tranchées » (rendu v2, ReportLab)
===============================================================================================

Reproduit la maquette validée « proposition_C2.html » (11/12/2026) :

  page 1 : 1 Paramètres de calcul · 2 Récapitulatif projet (une ligne par réseau + TOTAL PROJET)
           · 3 Matériaux à approvisionner · 4 Linéaires (par matériau puis Ø) ; à droite : chiffres
           clés, barres de décomposition, règle de calcul, avertissement, encadré « Ouvrages »
           (une ligne par réseau). Si la page 1 n'a pas la place, la section 4 part sur une page 2
           dédiée (linéaires | ouvrages côte à côte, sinon empilés).
  puis, pour chaque réseau présent (EU, EP, AEP ; n° 5, 6, 7…) sur une nouvelle page :
           n.1 Détail par élément (tableau découpé ligne à ligne, en-têtes répétés, « suite »)
           + notes (anomalies, décomposition) · n.2 Synthèse des ouvrages (bandeau des linéaires,
           ouvrages | ouvrages de branchement, colonnes et lignes ajustées à la page).

Le moteur de mise en page imite celui de la maquette (blocs posés l'un après l'autre, marges
fusionnées comme en CSS, essais réels de hauteur / largeur) : même découpage des pages.

Entrée : dictionnaire DONNEES (format de donnees_fictives.js de la maquette) :

    {'projet': str, 'date': 'jj/mm/aaaa', 'fictif': bool (facultatif : mentions « démonstration »),
     'reseaux': {'EU' | 'EP' | 'AEP': {
         'libelle', 'couleur', 'conduites': [élément], 'branchements': [élément],
         'st_conduites', 'st_branchements', 'total' : mêmes clés numériques que élément + 'nb',
         'ouvrages': [{'nom', 'type', 'tn', 'prof', 'fe'}], 'ouvrages_lib',
         'ouvrages_branchement': [{'nom', 'tn', 'prof'}], 'ouvrages_branchement_lib',
         'lineaires': [{'nature', 'mat', 'd', 'l'}]}},
     'total_projet': {...},
     'apports': {'EU': {'sable', 'gb', 'enrobe', 'remblai', 'total'}, ..., 'TOTAL': {...}},
     'parametres': {...}  (facultatif, voir ci-dessous)}

    élément = {'id', 'type', 'mat', 'd', 'debut', 'fin', 'l2d', 'l3d', 'pente', 'pmin', 'pmax',
               'pmoy', 'larg', 'surf', 'deblai', 'lit', 'enrobage', 'conduite', 'chinf', 'chsup',
               'remblai', 'sable'}   (valeur absente : None -> « — »)

    parametres (facultatif ; à défaut, valeurs de la maquette) : schéma de
    tools/rapport_donnees.parametres_calcul :
        {'lit': {'ep', 'materiau'}, 'enrobage': {...}, 'remblai': {'materiau'},
         'chaussee_inf' / 'chaussee_sup': {'ep', 'materiau'} ou None (couche désactivée),
         'largeur': {'EU' | 'EP' | 'AEP': {'mode': 'auto' | 'fixe', 'fascicule', 'blindage',
                                           'conduite', 'branchement'}}}
    ou textes imposés :
        {'lit':      {'ep': 0.10, 'mat': 'Sable'},
         'enrobage': {'ep': 0.15, 'mat': 'Sable'},
         'remblai':  {'mat': '0/31,5'},
         'chinf':    {'ep': 0.20, 'mat': 'GB (Grave bitume)', 'actif': True},
         'chsup':    {'ep': 0.08, 'mat': 'Enrobé', 'actif': True},
         'largeur_eu_ep': {'texte': 'Auto fascicule 70-I', 'detail': '(blindage 0,10 m)'},
         'largeur_aep':   {'texte': 'Auto fascicule 71', 'detail': '(blindage 0,10 m)'}}
    Les clés « à plat » de la configuration de cubature (ep_lit_pose, materiau_lit_pose,
    ep_enrobage, materiau_enrobage, materiau_remblai, chaussee_inf, ep_chaussee_inf,
    materiau_chaussee_inf, chaussee_sup, ep_chaussee_sup, materiau_chaussee_sup) sont aussi lues.

Libellés : français complet, anglais ; les autres langues de CanaPlan prennent l'anglais (avec
leur séparateur décimal). Langue = celle de CanaPlan (tools/i18n), ou le paramètre `langue`.
"""

import math
import os
import re

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import Flowable, Paragraph, Table, TableStyle

try:
    from . import rl_composants as rl
except ImportError:                      # module chargé hors du paquet du plugin (essais)
    import rl_composants as rl

couleur = rl.couleur
POLICE = rl.POLICE
ANTH = rl.ANTHRACITE

PW, PH = landscape(A4)
MX = 12 * mm                             # marges latérales de la page
LARG = PW - 2 * MX                       # largeur du flux (273 mm)
NETS = ('EU', 'EP', 'AEP')
COUL_DEF = {'EU': '#E30613', 'EP': '#0033CC', 'AEP': '#00838F'}
TEINTE = {'EU': ('#FBE1E3', '#FDF0F1'), 'EP': ('#DFE6FA', '#F0F3FD'), 'AEP': ('#D6EEEF', '#ECF7F8')}
ROUGE = '#C00000'                        # valeur négative
ROUGE_NOIR = '#FF8A8A'                   # valeur négative sur fond noir
GRILLE = '#B5B5B5'
FOND_GROUPE = {'deblai': '#6A6A6A', 'dc': '#5A4A2C', 'apport': '#9C7A3C'}
DC = (('lit', 1), ('enrobage', 2), ('conduite', 3), ('chinf', 4), ('chsup', 5), ('remblai', 6))
INTERLIGNE = 1.147                       # interligne « normal » d'Arial (corps des tableaux)
LEAD_OUV = 6.9 * 1.11                    # interligne mesuré des tableaux d'ouvrages de la maquette

# =====================================================================================
# LIBELLÉS (fr, en)
# =====================================================================================
_TXT = {
    'titre': ("Cubature — Remblai de tranchées", "Earthworks — Trench backfill"),
    'kicker': ("CanaPlan · Rapport de cubature", "CanaPlan · Earthworks report"),
    'demo': ("Données de démonstration (fictives)", "Demonstration data (fictitious)"),
    'projet': ("Projet", "Project"),
    'date': ("Date", "Date"),
    'reseaux': ("Réseaux", "Networks"),
    'pied_ind': ("Document indicatif", "Indicative document"),
    'pied_txt': (" — résultats à vérifier par l'utilisateur", " — results to be checked by the user"),
    'pied_av': (" (avertissement p. 1)", " (disclaimer p. 1)"),
    'pied_centre': ("CanaPlan · Cubature / Remblai de tranchées · {projet} · {date}",
                    "CanaPlan · Earthworks / Trench backfill · {projet} · {date}"),
    'page': ("Page {n} / {t}", "Page {n} / {t}"),
    'lib_EU': ("Eaux usées", "Wastewater"),
    'lib_EP': ("Eaux pluviales", "Stormwater"),
    'lib_AEP': ("Adduction d'eau potable", "Drinking water supply"),
    # section 1
    's1': ("Paramètres de calcul", "Calculation parameters"),
    's1_a': ("Valeurs appliquées à l'ensemble des tronçons et branchements, tous réseaux",
             "Values applied to all pipe sections and service connections, all networks"),
    'p_lit': ("Lit de pose", "Bedding"),
    'p_enr': ("Enrobage", "Pipe surround"),
    'p_remb': ("Remblai", "Backfill"),
    'p_chinf': ("Chaussée inf.", "Road base"),
    'p_chsup': ("Chaussée sup.", "Road surface"),
    'p_larg_euep': ("Largeur EU / EP", "Width EU / EP"),
    'p_larg_aep': ("Largeur AEP", "Width AEP"),
    'p_sable': ("Sable", "Sand"),
    'p_gb': ("GB (Grave bitume)", "Bitumen-bound base"),
    'p_enrobe': ("Enrobé", "Asphalt"),
    'p_auto70': ("Auto fascicule 70-I", "Auto (fascicule 70-I)"),
    'p_auto71': ("Auto fascicule 71", "Auto (fascicule 71)"),
    'p_blind': ("(blindage {v} m)", "(shoring {v} m)"),
    'p_sans': ("sans", "none"),
    'p_branch': ("(branch. {v} m)", "(conn. {v} m)"),
    # section 2 et tableaux
    's2': ("Récapitulatif projet", "Project summary"),
    's2_a': ("Une ligne par réseau · profondeurs et largeurs : mini / maxi / moyennes",
             "One row per network · depths and widths: min / max / average"),
    'g_ident': ("Identification", "Identification"),
    'g_metre': ("Métré", "Quantities"),
    'g_deblai': ("Déblai", "Excavation"),
    'g_dc': ("Décomposition du déblai", "Excavation breakdown"),
    'g_apport': ("Apport", "Supply"),
    'c_reseau': ("Réseau", "Network"),
    'c_nb': ("Nb", "No."),
    'c_id': ("ID", "ID"),
    'c_type': ("Type", "Type"),
    'c_mat': ("Mat.", "Mat."),
    'c_debut': ("Début", "Start"),
    'c_fin': ("Fin", "End"),
    'c_l2d': ("L. 2D", "L. 2D"),
    'c_l3d': ("L. 3D", "L. 3D"),
    'c_pente': ("Pente", "Slope"),
    'c_pmin': ("Prof. mini", "Min. depth"),
    'c_pmax': ("Prof. maxi", "Max. depth"),
    'c_pmoy': ("Prof. moy.", "Avg. depth"),
    'c_larg': ("Larg.", "Width"),
    'c_largeur': ("Largeur", "Width"),
    'c_surf': ("Surf.", "Area"),
    'c_surfouv': ("Surf. ouv.", "Open area"),
    'c_deblai': ("Déblai", "Excav."),
    'c_lit': ("Lit pose", "Bedding"),
    'c_enr': ("Enrobage", "Surround"),
    'c_cond': ("Conduite", "Pipe"),
    'c_chinf': ("Ch. inf.", "Base"),
    'c_chsup': ("Ch. sup.", "Surface"),
    'c_remb': ("Remblai", "Backfill"),
    'c_sable': ("Sable", "Sand"),
    'element': ("élément", "element"),
    'elements': ("éléments", "elements"),
    'absent': ("absent", "absent"),
    'total_projet_maj': ("TOTAL PROJET", "PROJECT TOTAL"),
    'reseau_s': ("réseau", "network"),
    'reseau_p': ("réseaux", "networks"),
    # section 3
    's3': ("Matériaux à approvisionner", "Materials to supply"),
    's3_a': ("Volumes théoriques en place (m³), hors foisonnement et compactage",
             "Theoretical in-place volumes (m³), excluding bulking and compaction"),
    'ma_mat': ("Matériau", "Material"),
    'total_projet': ("Total projet", "Project total"),
    'ma_sable': ("Sable", "Sand"),
    'ma_sable_em': ("(lit + enrobage)", "(bedding + surround)"),
    'ma_gb': ("Grave bitume (GB)", "Bitumen-bound base"),
    'ma_gb_em': ("ch. inf.", "road base"),
    'ma_enrobe': ("Enrobé", "Asphalt"),
    'ma_enrobe_em': ("ch. sup.", "road surface"),
    'ma_remb': ("Remblai {mat}", "Backfill {mat}"),
    'ma_total': ("Total apports", "Total supply"),
    # section 4
    's4': ("Linéaires et ouvrages", "Lengths and structures"),
    's4_a': ("Linéaires 3D par matériau et diamètre, conduites et branchements confondus · nombre "
             "d'ouvrages",
             "3D lengths by material and diameter, pipes and service connections together · number "
             "of structures"),
    'q_lin': ("Linéaires 3D", "3D lengths"),
    'q_lin_tot': ("Linéaire total", "Total length"),
    'q_ouv': ("Ouvrages", "Structures"),
    'q_ouv_tot': ("Total ouvrages", "Total structures"),
    'q_aucun': ("Aucun ouvrage", "No structure"),
    'q_aucun_min': ("aucun ouvrage", "no structure"),
    'q_mat_ouv': ("Matériau / ouvrage", "Material / structure"),
    'q_ouvrage': ("Ouvrage", "Structure"),
    'q_mat_nr': ("Matériau non renseigné", "Material not specified"),
    'q_d_nr': ("Ø non renseigné", "Ø not specified"),
    'q_autres': ("Autres ouvrages", "Other structures"),
    'q_ouv_branch': ("Ouvrages de branchement", "Service connection structures"),
    # colonne de droite
    'k_lin': ("Linéaire 3D", "3D length"),
    'k_surf': ("Surface ouverte", "Open area"),
    'k_deblai': ("Déblai total", "Total excavation"),
    'k_apports': ("Apports totaux", "Total supply"),
    'k_larg': ("largeur moyenne {v} m", "average width {v} m"),
    'k_prof': ("profondeur moyenne {v} m", "average depth {v} m"),
    'k_remb': ("dont remblai {mat} : ", "incl. backfill {mat}: "),
    'b_titre': ("Décomposition du déblai total", "Total excavation breakdown"),
    'b_code': (" — code des coupes", " — cross-section key"),
    'b_lit': ("Lit pose", "Bedding"),
    'b_enr': ("Enrobage", "Surround"),
    'b_cond': ("Conduite", "Pipe"),
    'b_chinf': ("Ch. inf. GB", "Road base"),
    'b_chsup': ("Ch. sup. enrobé", "Road surface"),
    'b_remb': ("Remblai {mat}", "Backfill {mat}"),
    'b_reseau': ("Déblai par réseau", "Excavation by network"),
    'f_regle': ("Règle de calcul :", "Calculation rule:"),
    'f_remb': (" Remblai ", " Backfill "),
    'f_deblai': (" = Déblai − ( ", " = Excavation − ( "),
    'f_soit': (" ), soit ", " ), i.e. "),
    'avert': ("Avertissement", "Disclaimer"),
    'avert_txt': ("Les résultats produits par CanaPlan (métrés, cubatures, profils en long, cotes, "
                  "pentes) sont fournis à titre indicatif. Ils doivent être vérifiés par "
                  "l'utilisateur, par ses propres moyens, et ne se substituent pas à une étude de "
                  "conception complète menée par un professionnel qualifié. L'auteur ne peut être "
                  "tenu responsable de l'usage qui en est fait.",
                  "The results produced by CanaPlan (quantities, earthworks, long sections, levels, "
                  "slopes) are given for information only. They must be checked by the user, by "
                  "their own means, and do not replace a complete design study carried out by a "
                  "qualified professional. The author cannot be held liable for their use."),
    # réseaux
    'r_titre': ("Réseau {R} — {lib}", "Network {R} — {lib}"),
    'r_cond_s': ("conduite", "pipe"),
    'r_cond_p': ("conduites", "pipes"),
    'r_br_s': ("branchement", "service connection"),
    'r_br_p': ("branchements", "service connections"),
    'r_sans_br': ("aucun branchement", "no service connection"),
    'd_titre': ("Détail par élément", "Breakdown by element"),
    'd_suite': ("Détail par élément — suite", "Breakdown by element — continued"),
    'd_aside': ("Réseau {R} — {lib} · conduites puis branchements",
                "Network {R} — {lib} · pipes then service connections"),
    'd_aside2': ("Réseau {R} — {lib}", "Network {R} — {lib}"),
    'cat_cond': ("Conduites", "Pipes"),
    'cat_br': ("Branchements", "Service connections"),
    'cat_suite': ("{lib} (suite)", "{lib} (continued)"),
    'st': ("Sous-total {lib} {R} ({n})", "Subtotal {lib} {R} ({n})"),
    'tot_res': ("TOTAL RÉSEAU {R} ({n})", "NETWORK {R} TOTAL ({n})"),
    'libre': ("libre", "free"),
    'n_decomp': ("Décomposition :", "Breakdown:"),
    'n_deblai': (" Déblai = ", " Excavation = "),
    'n_lit': (" Lit + ", " Bedding + "),
    'n_enr': (" Enrobage + ", " Surround + "),
    'n_cond': (" Conduite + ", " Pipe + "),
    'n_chinf': (" Ch. inf. + ", " Base + "),
    'n_chsup': (" Ch. sup. + ", " Surface + "),
    'n_remb': (" Remblai.", " Backfill."),
    'n_sable': ("Sable", "Sand"),
    'n_sable_t': (" = lit + enrobage (apport, hors décomposition).",
                  " = bedding + surround (supply, outside the breakdown)."),
    'n_pente': ("Pente", "Slope"),
    'n_pente_t': (" : en %, de Début vers Fin.", ": in %, from Start to End."),
    'n_pente_aep': (" : sans objet en AEP (—).", ": not applicable to drinking water (—)."),
    'n_surf': ("Surf.", "Area"),
    'n_surf_t': (" = L. 3D × largeur.", " = L. 3D × width."),
    'a_titre_s': ("Anomalie :", "Anomaly:"),
    'a_titre_p': ("Anomalies :", "Anomalies:"),
    'a_remb': ("remblai négatif", "negative backfill"),
    'a_remb_t': (" : tranchée moins profonde que lit + enrobage + conduite + chaussée, profondeurs "
                 "à vérifier", ": trench shallower than bedding + surround + pipe + road layers, "
                 "check the depths"),
    'a_num': ("n°", "no."),
    'a_remb0': ("remblai ramené à 0", "backfill set to 0"),
    'a_diam': ("diamètre inconnu", "unknown diameter"),
    'a_diam_t': (" : remblai non calculé", ": backfill not computed"),
    'a_prof_d': ("profondeur absente au début", "missing depth at start"),
    'a_prof_f': ("profondeur absente à la fin", "missing depth at end"),
    'a_prof_t': (" : reprise de l'autre extrémité, à vérifier", ": taken from the other end, to be checked"),
    'a_a': ("à", "to"),
    # synthèse
    's_titre': ("Synthèse des ouvrages", "Structures summary"),
    's_suite': ("Synthèse des ouvrages — suite", "Structures summary — continued"),
    's_aside': ("Réseau {R} — linéaires 3D, {o}, {b}", "Network {R} — 3D lengths, {o}, {b}"),
    's_tronc': ("Tronçons", "Pipes"),
    's_branch': ("Branch.", "Conn."),
    's_lin': ("Linéaire 3D {R}", "3D length {R}"),
    's_ouvrage_s': ("ouvrage", "structure"),
    's_ouvrage_p': ("ouvrages", "structures"),
    's_num': ("n° {a} à {b} sur {n}", "no. {a} to {b} of {n}"),
    's_lbr': (" · L. branch. = longueur 3D du branchement",
              " · L. conn. = 3D length of the service connection"),
    's_aucun_m': ("Aucun", "No"),
    's_aucun_f': ("Aucune", "No"),
    's_sans_br': (" : réseau sans branchement", ": network without service connections"),
    's_suite_c': (" (suite)", " (continued)"),
    't_type': ("Type", "Type"),
    't_tn': ("TN", "GL"),
    't_ngf': ("(m NGF)", "(m)"),
    't_prof': ("Prof.", "Depth"),
    't_fe': ("Fil d'eau", "Invert"),
    't_pique': ("Piqué sur", "Connected to"),
    't_lbr': ("L. branch.", "L. conn."),
    't_pminmax': ("Prof. mini – maxi", "Depth min – max"),
    'ouvrage_def': ("Ouvrage", "Structure"),
}

# Pluriel / singulier des types d'ouvrages (valeurs des données, en français)
PLUR_O = {'Regard': 'Regards', 'Avaloir': 'Avaloirs', 'Grille': 'Grilles', 'Tabouret': 'Tabourets',
          'Vanne': 'Vannes', 'Ventouse': 'Ventouses', 'Vidange': 'Vidanges', 'Compteur': 'Compteurs',
          'PI': 'PI', 'BI': 'BI'}
SING_O = dict((v, k) for k, v in PLUR_O.items())
ORDRE_O = ['Regards', 'Avaloirs', 'Grilles', 'Tabourets', 'Extrémités de branchement', 'Vannes', 'PI',
           'BI', 'Ventouses', 'Vidanges', 'Compteurs']
SING_LIB = {'Regards': 'Regard', 'Appareils': 'Appareil', 'Ouvrages': 'Ouvrage', 'Tabourets': 'Tabouret',
            'Compteurs': 'Compteur', 'Extrémités de branchement': 'Extrémité'}
COURT = {'Extrémités de branchement': 'Extrémités'}
ABR_TYPE = {'Conduite': 'Cond.', 'Branchement': 'Branch.'}


def _langue_courante():
    """Langue de CanaPlan (préférence ou QGIS) ; français hors du plugin."""
    try:
        from . import i18n
        return i18n.langue()
    except Exception:          # hors du paquet du plugin, ou QGIS absent
        return 'fr'


def _avertissement_i18n(langue):
    """(titre, texte) de l'avertissement traduits par tools/i18n, ou None."""
    try:
        from . import i18n
        if i18n.langue() != langue:
            return None
        titre, texte = i18n.tr('avert_titre'), i18n.tr('avert_texte')
    except Exception:          # hors du paquet du plugin, ou QGIS absent
        return None
    if texte == 'avert_texte' or titre == 'avert_titre':
        return None
    return titre, texte


# =====================================================================================
# TEXTE EN LIGNE : texte + pastilles + étiquettes réseau + échantillons, retour à la ligne
# =====================================================================================
NTAG = 6.5                                 # corps des étiquettes réseau


def T(texte, style='n', corps=8.0, coul=ANTH, esp=0.0):
    return ('t', texte, style, corps, coul, esp)


def N(n, coul=None, d=3.3 * mm):
    return ('n', n, coul, d)


def SW(code, coul=None, cote=4.2 * mm):
    return ('sw', code, coul, cote)


def TAG(code, coul=None, marge=1 * mm):
    return ('tag', code, coul, marge)


def ESP(e):
    return ('esp', e)


def _l_tag(code):
    return rl.largeur(code, NTAG, 'b', .1 * mm) + 2.4 * mm


_MOT = re.compile(r'[^ ]+ *| +')


class TexteRiche(Flowable):
    """Ligne(s) de texte mêlant pastilles, étiquettes et échantillons, alignés comme en CSS
    (texte sur sa ligne de base, pastilles « vertical-align: middle », étiquettes sur la ligne de
    base) ; retour à la ligne aux espaces (couper=True).

    corps : corps du parent (strut) ; interligne : line-height (1,15 ≈ « normal » d'Arial).
    """

    def __init__(self, elements, corps=8.0, interligne=1.15, align='LEFT', couper=True):
        Flowable.__init__(self)
        self.corps, self.lh, self.align, self.couper = corps, interligne, align, couper
        self.atomes = []
        for e in elements:
            if e[0] == 't':
                s = rl.txt(e[1])
                morceaux = _MOT.findall(s) if couper else [s]
                for mot in morceaux:
                    self.atomes.append(('t', mot) + tuple(e[2:]))
            else:
                self.atomes.append(e)

    def _l(self, a, fin=False):
        k = a[0]
        if k == 't':
            return rl.largeur(a[1].rstrip(' ') if fin else a[1], a[3], a[2], a[5])
        if k in ('n', 'sw'):
            return a[3]
        if k == 'tag':
            return _l_tag(a[1]) + (0 if fin else a[3])
        return 0 if fin else a[1]

    def _m(self, a):
        k = a[0]
        if k == 't':
            c = a[3]
            hl = (self.lh * c - 1.117 * c) / 2.0
            return .905 * c + hl, .212 * c + hl
        if k in ('n', 'sw'):
            xm = .26 * self.corps
            return a[3] / 2.0 + xm, a[3] / 2.0 - xm
        if k == 'tag':
            c = NTAG
            hl = (self.lh * c - 1.117 * c) / 2.0
            return .905 * c + hl + .2 * mm, .212 * c + hl + .2 * mm
        return 0.0, 0.0

    def largeur_naturelle(self):
        if not self.atomes:
            return 0.0
        return sum(self._l(a) for a in self.atomes[:-1]) + self._l(self.atomes[-1], True)

    def wrap(self, aW, aH):
        lignes, cur, lc = [], [], 0.0
        for a in self.atomes:
            if cur and self.couper and lc + self._l(a, True) > aW + .01:
                lignes.append(cur)
                cur, lc = [], 0.0
                if a[0] == 't' and not a[1].strip():
                    continue
            cur.append(a)
            lc += self._l(a)
        if cur:
            lignes.append(cur)
        c = self.corps
        hl = (self.lh * c - 1.117 * c) / 2.0
        self._lignes, h, wm = [], 0.0, 0.0
        for ln in lignes or [[]]:
            up, dn = .905 * c + hl, .212 * c + hl
            for a in ln:
                u, d = self._m(a)
                up, dn = max(up, u), max(dn, d)
            wl = (sum(self._l(a) for a in ln[:-1]) + self._l(ln[-1], True)) if ln else 0.0
            self._lignes.append((ln, up, dn, wl))
            h += up + dn
            wm = max(wm, wl)
        self._aW = aW
        self.width = aW if self.align != 'LEFT' else wm
        self.height = h
        return self.width, self.height

    def draw(self):
        c = self.canv
        y = self.height
        for ln, up, dn, wl in self._lignes:
            base = y - up
            x = 0.0
            if self.align == 'RIGHT':
                x = self._aW - wl
            elif self.align == 'CENTER':
                x = (self._aW - wl) / 2.0
            for a in ln:
                k = a[0]
                if k == 't':
                    c.setFillColor(couleur(a[4]))
                    c.setFont(POLICE[a[2]], a[3])
                    c.drawString(x, base, a[1], charSpace=a[5])
                elif k == 'n':
                    d = a[3]
                    rl.dessiner_pastille(c, x + d / 2.0, base + .26 * self.corps, a[1], a[2], d,
                                         corps=5.6 * d / (3.3 * mm))
                elif k == 'sw':
                    d = a[3]
                    rl.dessiner_echantillon(c, x, base + .26 * self.corps - d / 2.0, d, a[1], a[2])
                elif k == 'tag':
                    _dessiner_tag(c, x, base, a[1], a[2], self.lh)
                x += self._l(a)
            y -= up + dn


def _dessiner_tag(c, x, base, code, coul, lh=1.15):
    """Étiquette réseau posée sur la ligne de base (inline-block de la maquette)."""
    hl = (lh * NTAG - 1.117 * NTAG) / 2.0
    up = .905 * NTAG + hl + .2 * mm
    dn = .212 * NTAG + hl + .2 * mm
    c.saveState()
    c.setFillColor(couleur(coul or rl.COUL_ABSENT))
    c.rect(x, base - dn, _l_tag(code), up + dn, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont(POLICE['b'], NTAG)
    c.drawString(x + 1.2 * mm, base, rl.txt(code), charSpace=.1 * mm)
    c.restoreState()


# =====================================================================================
# BOÎTES, PILES, RANGÉES (box model CSS)
# =====================================================================================
class Espace(Flowable):
    def __init__(self, h):
        Flowable.__init__(self)
        self.h = h

    def wrap(self, aW, aH):
        return 0, self.h

    def draw(self):
        return None


class Boite(Flowable):
    """Boîte CSS : bordures (dessinées à l'intérieur), fond, marges internes, contenu empilé.

    bord : (épaisseur, couleur) des 4 côtés ; gauche / haut : remplacent le côté correspondant.
    """

    def __init__(self, contenu, pad=(0, 0, 0, 0), fond=None, bord=None, gauche=None, haut=None,
                 tirets=False, gap=0.0, largeur=None):
        Flowable.__init__(self)
        self.contenu, self.pad, self.fond, self.bord = list(contenu), pad, fond, bord
        self.gauche, self.haut, self.tirets, self.gap = gauche, haut, tirets, gap
        self.largeur, self.h_min = largeur, 0.0

    def _ep(self):
        b = self.bord[0] if self.bord else 0.0
        return (self.haut[0] if self.haut else b), b, b, (self.gauche[0] if self.gauche else b)

    def wrap(self, aW, aH):
        w = self.largeur or aW
        et, er, eb, el = self._ep()
        pt, pr, pb, pl = self.pad
        iw = w - el - er - pl - pr
        self._hs = [f.wrap(iw, aH)[1] for f in self.contenu]
        h = et + pt + sum(self._hs) + self.gap * max(0, len(self._hs) - 1) + pb + eb
        self.width, self.height = w, max(h, self.h_min)
        return self.width, self.height

    def draw(self):
        c = self.canv
        w, h = self.width, self.height
        et, er, eb, el = self._ep()
        c.saveState()
        if self.fond:
            c.setFillColor(couleur(self.fond))
            c.rect(0, 0, w, h, stroke=0, fill=1)
        if self.bord and not self.tirets:
            c.setFillColor(couleur(self.bord[1]))
            c.rect(0, 0, w, eb, stroke=0, fill=1)
            c.rect(w - er, 0, er, h, stroke=0, fill=1)
            if not self.haut:
                c.rect(0, h - et, w, et, stroke=0, fill=1)
            if not self.gauche:
                c.rect(0, 0, el, h, stroke=0, fill=1)
        if self.tirets and self.bord:
            e = self.bord[0]
            c.setStrokeColor(couleur(self.bord[1]))
            c.setLineWidth(e)
            c.setDash(3 * e, 2 * e)
            c.rect(e / 2.0, e / 2.0, w - e, h - e, stroke=1, fill=0)
            c.setDash()
        if self.haut:
            c.setFillColor(couleur(self.haut[1]))
            c.rect(0, h - et, w, et, stroke=0, fill=1)
        if self.gauche:
            c.setFillColor(couleur(self.gauche[1]))
            c.rect(0, 0, el, h, stroke=0, fill=1)
        c.restoreState()
        y = h - et - self.pad[0]
        for f, fh in zip(self.contenu, self._hs):
            y -= fh
            f.drawOn(c, el + self.pad[3], y)
            y -= self.gap


class _B(object):
    """Bloc posé dans un flux : flowable + marges CSS (fusionnées entre voisins).
    mt_tete : marge haute quand le bloc ouvre la page (titres : 2,6 mm)."""

    def __init__(self, f, mt=0.0, mb=0.0, x=0.0, w=None, mt_tete=None):
        self.f, self.mt, self.mb, self.x, self.w = f, mt, mb, x, w
        self.mt_tete = mt if mt_tete is None else mt_tete
        self.h = None

    def mesurer(self, largeur):
        if self.h is None:
            self.h = self.f.wrap(self.w or largeur, 100000)[1]
        return self.h


class Pile(Flowable):
    """Empilement vertical de _B : marges fusionnées (gap=None, flux CSS) ou écart fixe (flex)."""

    def __init__(self, blocs, gap=None, pad_haut=0.0, tete=False):
        Flowable.__init__(self)
        self.blocs, self.gap, self.pad_haut, self.tete = list(blocs), gap, pad_haut, tete

    def wrap(self, aW, aH):
        y, mb, self._pos = self.pad_haut, None, []
        for b in self.blocs:
            b.h = None
            h = b.mesurer(aW)
            if self.gap is None:
                g = (b.mt_tete if self.tete else b.mt) if mb is None else max(mb, b.mt)
            else:
                g = 0.0 if not self._pos else self.gap
            y += g
            self._pos.append(y)
            y += h
            mb = b.mb
        self.width, self.height = aW, y
        return aW, y

    def draw(self):
        for b, y in zip(self.blocs, self._pos):
            b.f.drawOn(self.canv, b.x, self.height - y - b.h)


class Rangee(Flowable):
    """Rangée flex : items (flowable, largeur) séparés de `gap`, alignés en haut ;
    etirer=True : les Boite prennent la hauteur de la rangée (align-items: stretch)."""

    def __init__(self, items, gap=0.0, etirer=False):
        Flowable.__init__(self)
        self.items, self.gap, self.etirer = list(items), gap, etirer

    def wrap(self, aW, aH):
        self._hs = [f.wrap(w, aH)[1] for f, w in self.items]
        self.height = max(self._hs) if self._hs else 0.0
        if self.etirer:
            for k, (f, w) in enumerate(self.items):
                if isinstance(f, Boite):
                    f.h_min = self.height
                    self._hs[k] = f.wrap(w, aH)[1]
        self.width = sum(w for _f, w in self.items) + self.gap * max(0, len(self.items) - 1)
        return self.width, self.height

    def draw(self):
        x = 0.0
        for (f, w), h in zip(self.items, self._hs):
            f.drawOn(self.canv, x, self.height - h)
            x += w + self.gap


class DeuxCotes(Flowable):
    """Deux textes sur une ligne : l'un à gauche, l'autre à droite (justify-content: space-between)."""

    def __init__(self, gauche, droite):
        Flowable.__init__(self)
        self.g, self.d = gauche, droite

    def wrap(self, aW, aH):
        wd = self.d.wrap(aW, aH)[0] if self.d else 0.0
        hg = self.g.wrap(max(aW - wd - 2 * mm, 10), aH)[1]
        hd = self.d.height if self.d else 0.0
        self.width, self.height = aW, max(hg, hd)
        return aW, self.height

    def draw(self):
        self.g.drawOn(self.canv, 0, self.height - self.g.height)
        if self.d:
            self.d.drawOn(self.canv, self.width - self.d.width, self.height - self.d.height)


class Barre(Flowable):
    """Barre de décomposition (svg.bar) : segments (code ou couleur, valeur) proportionnels."""

    def __init__(self, segments, separateurs=True, coul3='#7A7A7A', hauteur=5.5 * mm):
        Flowable.__init__(self)
        self.segments, self.seps, self.coul3, self.hauteur = segments, separateurs, coul3, hauteur

    def wrap(self, aW, aH):
        self.width, self.height = aW, self.hauteur
        return aW, self.hauteur

    def draw(self):
        c = self.canv
        tot = float(sum(max(0.0, v) for _c, v in self.segments)) or 1.0
        x, seps = 0.0, []
        for code, v in self.segments:
            w = self.width * max(0.0, v) / tot
            if w <= 0:
                if x > 0:
                    seps.append(x)
                continue
            if code == 3:
                rl.dessiner_bandeau(c, x, 0, w, self.height, self.coul3)
            else:
                rl.dessiner_bandeau(c, x, 0, w, self.height, code)
            if x > 0:
                seps.append(x)
            x += w
        c.saveState()
        if self.seps:
            c.setStrokeColor(colors.white)
            c.setLineWidth(.9)
            for xs in seps:
                c.line(xs, 0, xs, self.height)
        c.setStrokeColor(couleur(ANTH))
        c.setLineWidth(.75)
        c.rect(.19, .19, self.width - .38, self.height - .38, stroke=1, fill=0)
        c.restoreState()


class Parametres(Flowable):
    """Bandeau des paramètres de calcul (.params) : cellules flex 1 1 auto."""

    def __init__(self, cellules):
        Flowable.__init__(self)
        self.cellules = cellules          # [(code | None, libellé, valeur, matière)]

    @staticmethod
    def _contenu(cel):
        code, lib, val, mat = cel
        w1 = rl.largeur(lib.upper(), 6.3, 'n', .15 * mm)
        w2 = rl.largeur(val, 8, 'b') + (rl.largeur(' ' + mat, 7, 'n') if mat else 0)
        return (6.6 * mm if code is not None else 0) + max(w1, w2)

    def wrap(self, aW, aH):
        bases = [self._contenu(c) + 3.2 * mm + (.25 * mm if i else 0) for i, c in enumerate(self.cellules)]
        dispo = aW - .5 * mm
        extra = (dispo - sum(bases)) / max(1, len(bases))
        if extra >= 0:
            self._ws = [b + extra for b in bases]
        else:
            self._ws = [b * dispo / sum(bases) for b in bases]
        self.width = aW
        self.height = .5 * mm + 2.2 * mm + max(5 * mm, (6.3 + 8) * 1.15)
        return aW, self.height

    def draw(self):
        c = self.canv
        w, h = self.width, self.height
        c.saveState()
        c.setFillColor(couleur('#9A9A9A'))
        for x, y, ww, hh in ((0, 0, w, .25 * mm), (0, h - .25 * mm, w, .25 * mm),
                             (0, 0, .25 * mm, h), (w - .25 * mm, 0, .25 * mm, h)):
            c.rect(x, y, ww, hh, stroke=0, fill=1)
        x = .25 * mm
        ym = h / 2.0
        hb = (6.3 + 8) * 1.15
        for i, (cel, cw) in enumerate(zip(self.cellules, self._ws)):
            code, lib, val, mat = cel
            if i:
                c.setFillColor(couleur('#D0D0D0'))
                c.rect(x, .25 * mm, .25 * mm, h - .5 * mm, stroke=0, fill=1)
                xx = x + .25 * mm + 1.6 * mm
            else:
                xx = x + 1.6 * mm
            if code is not None:
                rl.dessiner_echantillon(c, xx, ym - 2.5 * mm, 5 * mm, code)
                xx += 6.6 * mm
            top = ym + hb / 2.0
            b1 = top - (.905 * 6.3 + (6.3 * 1.15 - 6.3 * 1.117) / 2.0)
            b2 = top - 6.3 * 1.15 - (.905 * 8 + (8 * 1.15 - 8 * 1.117) / 2.0)
            c.setFillColor(couleur('#666666'))
            c.setFont(POLICE['n'], 6.3)
            c.drawString(xx, b1, rl.txt(lib.upper()), charSpace=.15 * mm)
            c.setFillColor(couleur(ANTH))
            c.setFont(POLICE['b'], 8)
            c.drawString(xx, b2, rl.txt(val))
            if mat:
                c.setFillColor(couleur('#333333'))
                c.setFont(POLICE['n'], 7)
                c.drawString(xx + rl.largeur(val, 8, 'b'), b2, rl.txt(' ' + mat))
            x += cw
        c.restoreState()


class Bandeau(Flowable):
    """Bandeau des linéaires d'un réseau (.linb) : une rangée, ou une grille de `rangs` rangées."""

    def __init__(self, items, coul, rangs=1):
        Flowable.__init__(self)
        self.items, self.coul, self.rangs = items, coul, rangs     # items : (parts, total?)

    @staticmethod
    def _lp(parts):
        return sum(rl.largeur(s, cps, st, esp) for s, st, cps, _c, esp in parts) + 1.6 * mm * (len(parts) - 1)

    def largeurs(self, aW):
        """(largeurs des colonnes, déborde ?)"""
        n = len(self.items)
        if self.rangs <= 1:
            bases = [self._lp(p) + 4.8 * mm + (.25 * mm if i else 0) for i, (p, _t) in enumerate(self.items)]
            dispo = aW - .5 * mm
            ex = (dispo - sum(bases)) / n
            return [b + max(ex, 0) for b in bases], sum(bases) > dispo + .01
        nc = int(math.ceil(n / float(self.rangs)))
        cols = [0.0] * nc
        for i, (p, _t) in enumerate(self.items):
            cols[i % nc] = max(cols[i % nc], self._lp(p) + 4.8 * mm + .25 * mm)
        dispo = aW - .5 * mm
        ex = (dispo - sum(cols)) / nc
        return [w + max(ex, 0) for w in cols], sum(cols) > dispo + .01

    def deborde(self, aW):
        return self.largeurs(aW)[1]

    @staticmethod
    def _ligne():
        up = max(.905 * cps + (cps * 1.15 - 1.117 * cps) / 2.0 for cps in (6.6, 6.8, 9.5))
        dn = max(.212 * cps + (cps * 1.15 - 1.117 * cps) / 2.0 for cps in (6.6, 6.8, 9.5))
        return up, dn

    def wrap(self, aW, aH):
        self._ws, _d = self.largeurs(aW)
        up, dn = self._ligne()
        n = len(self.items)
        nc = len(self._ws)
        nr = int(math.ceil(n / float(nc)))
        self._hr = []
        for r in range(nr):
            hs = []
            for i in range(r * nc, min(n, (r + 1) * nc)):
                tot = self.items[i][1]
                bt = .8 * mm if tot else (.25 * mm if (self.rangs > 1 and r > 0) else 0.0)
                hs.append(bt + 2.4 * mm + up + dn)
            self._hr.append(max(hs))
        self.width, self.height = aW, sum(self._hr) + .5 * mm
        return aW, self.height

    def draw(self):
        c = self.canv
        w, h = self.width, self.height
        up, _dn = self._ligne()
        nc = len(self._ws)
        c.saveState()
        y_top = h - .25 * mm
        for i, (parts, tot) in enumerate(self.items):
            r, k = divmod(i, nc)
            x = .25 * mm + sum(self._ws[:k])
            y = y_top - sum(self._hr[:r])
            hr = self._hr[r]
            cw = self._ws[k]
            if tot:
                c.setFillColor(couleur('#F2F2F2'))
                c.rect(x, y - hr, cw, hr, stroke=0, fill=1)
                c.setFillColor(couleur(self.coul))
                c.rect(x, y - .8 * mm, cw, .8 * mm, stroke=0, fill=1)
                bt = .8 * mm
            else:
                bt = .25 * mm if (self.rangs > 1 and r > 0) else 0.0
            if k > 0:
                c.setFillColor(couleur('#D0D0D0'))
                c.rect(x, y - hr, .25 * mm, hr - (.8 * mm if tot else 0), stroke=0, fill=1)
            if self.rangs > 1 and r > 0 and not tot:
                c.setFillColor(couleur('#D0D0D0'))
                c.rect(x, y - .25 * mm, cw, .25 * mm, stroke=0, fill=1)
            base = y - bt - 1.2 * mm - up
            xx = x + (.25 * mm if k > 0 else 0) + 2.4 * mm
            for s, st, cps, col, esp in parts:
                c.setFillColor(couleur(col))
                c.setFont(POLICE[st], cps)
                c.drawString(xx, base, rl.txt(s), charSpace=esp)
                xx += rl.largeur(s, cps, st, esp) + 1.6 * mm
        c.setFillColor(couleur('#9A9A9A'))
        for x, y, ww, hh in ((0, 0, w, .25 * mm), (0, h - .25 * mm, w, .25 * mm),
                             (0, 0, .25 * mm, h), (w - .25 * mm, 0, .25 * mm, h)):
            c.rect(x, y, ww, hh, stroke=0, fill=1)
        c.restoreState()


class TeteCarte(Flowable):
    """En-tête d'une carte d'ouvrages (.card .ch) : titre à gauche, mention à droite, filet noir."""

    def __init__(self, titre, droite):
        Flowable.__init__(self)
        self.titre, self.droite = titre, droite

    def largeur_naturelle(self):
        return (rl.largeur(self.titre.upper(), 7.6, 'b', .2 * mm) + 3 * mm
                + (rl.largeur(self.droite, 6.6) if self.droite else 0))

    def wrap(self, aW, aH):
        self.width, self.height = aW, 7.6 * 1.15 + 1.0 * mm
        return aW, self.height

    def draw(self):
        c = self.canv
        base = 1.0 * mm + (7.6 * 1.15 - 1.117 * 7.6) / 2.0 + .212 * 7.6
        c.setFillColor(couleur(ANTH))
        c.setFont(POLICE['b'], 7.6)
        c.drawString(0, base, rl.txt(self.titre.upper()), charSpace=.2 * mm)
        if self.droite:
            c.setFillColor(couleur('#555555'))
            c.setFont(POLICE['n'], 6.6)
            c.drawRightString(self.width, base, rl.txt(self.droite))
        c.setFillColor(couleur(ANTH))
        c.rect(0, 0, self.width, .5 * mm, stroke=0, fill=1)


def _style_para(corps, style='n', align=0, coul=ANTH, interligne=1.15):
    return ParagraphStyle('cp%s%s%s' % (corps, style, align), fontName=POLICE[style], fontSize=corps,
                          leading=corps * interligne, alignment=align, textColor=couleur(coul))


def _echapper(s):
    return rl.txt(s).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _couper_lignes(s, largeur_max, corps=8.0, style='n'):
    """Coupe s en lignes ≤ largeur_max : après « - », « _ », espace ou « / », sinon n'importe où."""
    morceaux = re.findall(r'[^-_ /]*[-_ /]|[^-_ /]+$', s) or [s]
    lignes, cur = [], ''
    for m in morceaux:
        if cur and rl.largeur((cur + m).rstrip(' '), corps, style) > largeur_max:
            lignes.append(cur.rstrip(' '))
            cur = ''
        cur += m
        while rl.largeur(cur.rstrip(' '), corps, style) > largeur_max and len(cur) > 1:
            k = len(cur) - 1
            while k > 1 and rl.largeur(cur[:k], corps, style) > largeur_max:
                k -= 1
            lignes.append(cur[:k])
            cur = cur[k:]
    if cur:
        lignes.append(cur.rstrip(' '))
    return lignes


_ABSENT = object()


# =====================================================================================
# CONTEXTE : données, langue, formats
# =====================================================================================
class _Ctx(object):
    def __init__(self, donnees, langue, logo):
        self.D = donnees
        self.lang = (langue or 'fr').lower()[:2]
        self.i = 0 if self.lang == 'fr' else 1
        self.logo = logo
        self.reseaux = donnees.get('reseaux') or {}
        self.present = [R for R in NETS if self.reseaux.get(R)]
        self.fictif = bool(donnees.get('fictif'))
        self.projet = str(donnees.get('projet') or '')
        self.date = str(donnees.get('date') or '')
        self.avert = []

    # ---- libellés
    def t(self, cle, **kw):
        s = _TXT[cle][self.i]
        return s.format(**kw) if kw else s

    def plur(self, n, cle_s, cle_p):
        n = n or 0
        pl = n > 1 if self.lang == 'fr' else n != 1
        return '%s %s' % (n, self.t(cle_p if pl else cle_s))

    def coul(self, R):
        r = self.reseaux.get(R) or {}
        return r.get('couleur') or COUL_DEF.get(R, ANTH)

    def lib(self, R):
        return self.t('lib_' + R)

    # ---- nombres
    def fr(self, v, dec=2):
        if v is None:
            return '—'
        try:
            x = float(v)
        except (TypeError, ValueError):
            return str(v)
        s = '{:,.{d}f}'.format(abs(x), d=dec)
        if self.lang == 'en':
            pass_s = s
        elif self.lang == 'de':
            pass_s = s.replace(',', '§').replace('.', ',').replace('§', '.')
        else:
            pass_s = s.replace(',', '§').replace('.', ',').replace('§', ' ')
        if x < 0 and any(ch in '123456789' for ch in s):
            return '−' + pass_s
        return pass_s

    @staticmethod
    def fi(v):
        if v is None:
            return '—'
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return str(v)

    @staticmethod
    def fs(v):
        return '—' if v is None or v == '' else str(v)

    @staticmethod
    def ftxt(v):
        return '' if v is None else str(v)

    def pct(self, a, b):
        if not b:
            return '—'
        s = ('%.1f' % (100.0 * a / b))
        if self.lang != 'en':
            s = s.replace('.', ',')
        return s.replace('-', '−') + (' %' if self.lang != 'en' else '%')

    def dec(self, s):
        """« 0/31.5 » -> « 0/31,5 » dans les langues à virgule."""
        s = '' if s is None else str(s)
        return s if self.lang == 'en' else re.sub(r'(\d)\.(\d)', r'\1,\2', s)

    @staticmethod
    def neg(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and v < 0


def _mat_d(mat, d, fi):
    """« PVC Ø200 » ; sans « Ø » quand le diamètre manque (jamais « ØNone »)."""
    m = '' if mat is None else str(mat).strip()
    if d is None or str(d).strip() == '':
        return m
    return ('%s Ø%s' % (m, fi(d))).strip()


def _r2(v):
    return round(float(v) * 100.0) / 100.0


# =====================================================================================
# MOTEUR DE PAGINATION (pages de la maquette : blocs posés, marges fusionnées)
# =====================================================================================
class _Page(object):
    def __init__(self, genre, coul, hauteur):
        self.genre, self.coul, self.H = genre, coul, hauteur
        self.objets = []                  # (_B, y_haut depuis le haut du flux)
        self.y, self.mb = 0.0, None

    @property
    def vide(self):
        return not self.objets


class _Moteur(object):
    def __init__(self, ctx, h_p1, h_n):
        self.ctx, self.h_p1, self.h_n = ctx, h_p1, h_n
        self.pages = []

    @property
    def page(self):
        return self.pages[-1]

    def nouvelle_page(self, coul=None, genre='n'):
        self.pages.append(_Page(genre, coul, self.h_p1 if genre == 'p1' else self.h_n))
        return self.page

    def hauteur_apres(self, blocs):
        p = self.page
        y, mb, vide = p.y, p.mb, p.vide
        for b in blocs:
            h = b.mesurer(LARG)
            g = b.mt_tete if vide else max(mb or 0.0, b.mt)
            y += g + h
            mb, vide = b.mb, False
        return y

    def tient(self, blocs):
        return self.hauteur_apres(blocs) <= self.page.H + .01

    def poser(self, blocs):
        p = self.page
        for b in blocs:
            h = b.mesurer(LARG)
            g = b.mt_tete if p.vide else max(p.mb or 0.0, b.mt)
            p.objets.append((b, p.y + g))
            p.y += g + h
            p.mb = b.mb

    def placer(self, blocs, coul):
        """Bloc insécable : sur la page en cours s'il tient, sinon sur une nouvelle page."""
        if not self.tient(blocs) and not self.page.vide:
            self.nouvelle_page(coul)
        if not self.tient(blocs):
            self.ctx.avert.append('bloc plus haut qu\'une page')
        self.poser(blocs)


# =====================================================================================
# RAPPORT
# =====================================================================================
class _Rapport(object):

    def __init__(self, ctx):
        self.ctx = ctx
        c = ctx
        self.t = c.t
        self.A = c.D.get('apports') or {}
        self.TP = c.D.get('total_projet') or {}
        self.params = self._parametres(c.D.get('parametres'))
        self.remb_mat = self.params['remblai']
        self.h_tete1 = self._geo_entete_complet()['h_tete']
        haut1 = PH - 8 * mm - self.h_tete1 - 2.6 * mm - .9 * mm
        hautn = PH - 8 * mm - 8.5 * mm - 2.6 * mm - .9 * mm
        bas = 6.5 * mm + 7.4 * 1.15 + 1.5 * mm + .25 * mm + 1.4 * mm
        self.haut1, self.hautn, self.bas = haut1, hautn, bas
        self.m = _Moteur(ctx, haut1 - bas, hautn - bas)
        self.q4_fait = False

    # ------------------------------------------------------------------ paramètres
    def _parametres(self, p):
        c = self.ctx
        p = p or {}

        def couche(cles, flat_ep, flat_mat, flat_actif):
            """dict de la couche (schéma de rapport_donnees : {ep, materiau}, None = désactivée ;
            ou {ep, mat, actif}) ; sinon clés « à plat » de la configuration."""
            for cle in cles:
                if cle in p:
                    v = p[cle]
                    if v is None or (isinstance(v, dict) and v.get('actif') is False):
                        return None
                    if isinstance(v, dict):
                        return {'ep': v.get('ep'), 'mat': v.get('materiau', v.get('mat'))}
            if flat_actif and flat_actif in p and not p[flat_actif]:
                return None
            return {'ep': p.get(flat_ep) if flat_ep else None, 'mat': p.get(flat_mat)}

        def ep(v, defaut):
            v = defaut if v in (None, '') else v
            return (c.fr(v) + ' m') if isinstance(v, (int, float)) else c.dec(v)

        def mat(d, defaut):
            v = (d or {}).get('mat')
            return defaut if v in (None, '') else str(v)
        lit = couche(('lit',), 'ep_lit_pose', 'materiau_lit_pose', None) or {}
        enr = couche(('enrobage',), 'ep_enrobage', 'materiau_enrobage', None) or {}
        remb = couche(('remblai',), None, 'materiau_remblai', None) or {}
        chi = couche(('chaussee_inf', 'chinf'), 'ep_chaussee_inf', 'materiau_chaussee_inf', 'chaussee_inf')
        chs = couche(('chaussee_sup', 'chsup'), 'ep_chaussee_sup', 'materiau_chaussee_sup', 'chaussee_sup')
        return {
            'lit': (ep(lit.get('ep'), 0.10), mat(lit, c.t('p_sable'))),
            'enr': (ep(enr.get('ep'), 0.15), mat(enr, c.t('p_sable'))),
            'remblai': c.dec(mat(remb, '0/31,5')),
            'chinf': (ep(chi.get('ep'), 0.20), mat(chi, c.t('p_gb'))) if chi is not None else ('—', c.t('p_sans')),
            'chsup': (ep(chs.get('ep'), 0.08), mat(chs, c.t('p_enrobe'))) if chs is not None else ('—', c.t('p_sans')),
            'chinf_actif': chi is not None, 'chsup_actif': chs is not None,
            'larg_euep': self._largeur(p, ('EU', 'EP'), 'largeur_eu_ep', c.t('p_auto70')),
            'larg_aep': self._largeur(p, ('AEP',), 'largeur_aep', c.t('p_auto71')),
        }

    def _largeur(self, p, reseaux, cle_texte, auto_txt):
        """(valeur, précision) de la largeur de tranchée : texte imposé, schéma de rapport_donnees
        (largeur.R = {mode, fascicule, blindage, conduite, branchement}), sinon auto + blindage 0,10."""
        c = self.ctx
        v = p.get(cle_texte)
        if isinstance(v, dict) and v.get('texte'):
            return str(v['texte']), str(v.get('detail') or '')
        lg = p.get('largeur')
        presents = [R for R in reseaux if R in c.present] or list(reseaux)
        reseaux = presents
        infos = [lg.get(R) for R in reseaux if isinstance(lg, dict) and isinstance(lg.get(R), dict)]
        if not infos:
            return auto_txt, c.t('p_blind', v=c.fr(0.10))
        i0 = infos[0]
        if i0.get('mode') == 'auto':
            return auto_txt, c.t('p_blind', v=c.fr(i0.get('blindage') or 0.0))
        txt = ' · '.join('%s %s m' % (R, c.fr(i.get('conduite'))) for R, i in zip(reseaux, infos)) \
            if len(infos) > 1 and any(i.get('conduite') != i0.get('conduite') for i in infos) \
            else '%s m' % c.fr(i0.get('conduite'))
        return txt, c.t('p_branch', v=c.fr(i0.get('branchement')))

    # ------------------------------------------------------------------ titres
    def titre(self, num, titre, aside='', coul=ANTH, niveau=1):
        f = rl.TitreSection(num, titre, aside, coul, niveau)
        return _B(f, f.spaceBefore, f.spaceAfter, mt_tete=2.6 * mm)

    # ------------------------------------------------------------------ colonnes des tableaux
    def cols_det(self):
        c, t = self.ctx, self.t
        cols = [
            dict(k='id', t=t('c_id'), a='c', f=c.fi, short=1, g='ident'),
            dict(k='type', t=t('c_type'), a='l', f=c.ftxt, flex=1, short=1, g='ident'),
            dict(k='mat', t=t('c_mat'), a='l', f=c.ftxt, short=1, g='ident'),
            dict(k='d', t='Ø', u='(mm)', a='r', f=c.fi, short=1, g='ident'),
            dict(k='debut', t=t('c_debut'), a='l', f=c.fs, short=1, g='ident'),
            dict(k='fin', t=t('c_fin'), a='l', f=c.fs, short=1, g='ident'),
            dict(k='l2d', t=t('c_l2d'), u='(m)', g='metre'), dict(k='l3d', t=t('c_l3d'), u='(m)', g='metre'),
            dict(k='pente', t=t('c_pente'), u='(%)', g='metre'),
            dict(k='pmin', t=t('c_pmin'), u='(m)', g='metre'), dict(k='pmax', t=t('c_pmax'), u='(m)', g='metre'),
            dict(k='pmoy', t=t('c_pmoy'), u='(m)', g='metre'), dict(k='larg', t=t('c_larg'), u='(m)', g='metre'),
            dict(k='surf', t=t('c_surf'), u='(m²)', g='metre'),
            dict(k='deblai', t=t('c_deblai'), u='(m³)', g='deblai', cls='deb')]
        return cols + self._cols_dc()

    def _cols_dc(self):
        t = self.t
        noms = {'lit': 'c_lit', 'enrobage': 'c_enr', 'conduite': 'c_cond', 'chinf': 'c_chinf',
                'chsup': 'c_chsup', 'remblai': 'c_remb'}
        cols = [dict(k=k, t=t(noms[k]), u='(m³)', g='dc', dc=n) for k, n in DC]
        cols.append(dict(k='sable', t=t('c_sable'), u='(m³)', g='apport', dc='sb'))
        for col in cols:
            col['f'] = self.ctx.fr
        return cols

    def cols_rec(self):
        c, t = self.ctx, self.t
        cols = [
            dict(k='lbl', t=t('c_reseau'), a='l', flex=1, short=1, g=''),
            dict(k='nb', t=t('c_nb'), a='r', f=c.fi, short=1, g='metre'),
            dict(k='l3d', t=t('c_l3d'), u='(m)', g='metre'),
            dict(k='pmin', t=t('c_pmin'), u='(m)', g='metre'), dict(k='pmax', t=t('c_pmax'), u='(m)', g='metre'),
            dict(k='pmoy', t=t('c_pmoy'), u='(m)', g='metre'), dict(k='larg', t=t('c_largeur'), u='(m)', g='metre'),
            dict(k='surf', t=t('c_surfouv'), u='(m²)', g='metre'),
            dict(k='deblai', t=t('c_deblai'), u='(m³)', g='deblai', cls='deb')]
        return cols + self._cols_dc()

    def disposer_colonnes(self, cols, lignes, corps):
        """Largeurs mesurées + titres verticaux (layoutCols de la maquette) ; retourne hv (mm)."""
        for col in cols:
            col.setdefault('f', self.ctx.fr)
        hv = rl.calculer_colonnes(cols, lignes, corps)
        i = 0
        while i < len(cols):
            j = i
            while j + 1 < len(cols) and cols[j + 1].get('g') == cols[i].get('g'):
                j += 1
            gid = cols[i].get('g')
            grp = cols[i:j + 1]
            if gid and not any(x.get('flex') for x in grp):
                nom = self.t('g_' + gid).upper()
                ls = 0.0 if gid in ('deblai', 'apport') else .2
                need = rl.largeur_mm(nom, 6.3, True) + ls * len(nom) + .9
                have = sum(x['w'] for x in grp)
                if need > have:
                    cols[j]['w'] = round(cols[j]['w'] + need - have, 2)
            i = j + 1
        return hv

    # ================================================================== PAGE 1
    def page1(self):
        c, t, m = self.ctx, self.t, self.m
        m.nouvelle_page(None, 'p1')
        p = self.params
        cel = [(1, t('p_lit'), p['lit'][0], p['lit'][1]), (2, t('p_enr'), p['enr'][0], p['enr'][1]),
               (6, t('p_remb'), p['remblai'], ''), (4, t('p_chinf'), p['chinf'][0], p['chinf'][1]),
               (5, t('p_chsup'), p['chsup'][0], p['chsup'][1])]
        # Largeurs : seulement pour les réseaux présents (pas de « Largeur
        # AEP » sur un projet sans AEP) ; projet vide : les deux, par défaut.
        presents = [R for R in ('EU', 'EP', 'AEP') if R in c.present]
        euep = [R for R in ('EU', 'EP') if R in presents]
        if euep or not presents:
            lib = t('p_larg_euep') if len(euep) != 1 else '%s %s' % (
                t('p_larg_euep').rsplit(' ', 3)[0], euep[0])
            cel.append((None, lib, p['larg_euep'][0], p['larg_euep'][1]))
        if 'AEP' in presents or not presents:
            cel.append((None, t('p_larg_aep'), p['larg_aep'][0], p['larg_aep'][1]))
        m.poser([self.titre(1, t('s1'), t('s1_a')), _B(Parametres(cel))])

        wg, wd = LARG - 7 * mm - 96 * mm, 96 * mm
        gauche = [_B(rl.TitreSection(2, t('s2'), t('s2_a')), 0, 1.6 * mm), _B(self.table_recap(wg)),
                  self.titre(3, t('s3'), t('s3_a')), _B(self.table_materiaux(wg))]
        droite = self.colonne_droite(wd)
        # section 4 (variante « compact ») : linéaires à gauche, ouvrages à droite — essai réel
        q4g = [self.titre(4, t('s4'), t('s4_a')), _B(self.table_q4(wg, 'lin'))]
        q4d = [_B(self.ouv_compact())]
        essai = Rangee([(Pile(gauche + q4g), wg), (Pile(droite + q4d, gap=2.4 * mm, pad_haut=3.4 * mm), wd)],
                       gap=7 * mm)
        bloc = _B(essai)
        if m.tient([bloc]) and not self.q4_large(wg, 'lin'):
            m.poser([bloc])
            self.q4_fait = True
            return
        rang = Rangee([(Pile(gauche), wg), (Pile(droite, gap=2.4 * mm, pad_haut=3.4 * mm), wd)], gap=7 * mm)
        bloc = _B(rang)
        if not m.tient([bloc]):
            c.avert.append('page 1 : contenu plus haut que la page')
        m.poser([bloc])

    def section4_page2(self):
        if self.q4_fait:
            return
        m, t = self.m, self.t
        m.nouvelle_page(None)
        for mode in ('side', 'stack'):
            blocs = [self.titre(4, t('s4'), t('s4_a')), _B(self.q4_corps(mode))]
            if m.tient(blocs) and not self.q4_large(LARG if mode == 'stack' else (LARG - 5 * mm) / 2.0, mode):
                m.poser(blocs)
                return
        m.poser([self.titre(4, t('s4'), t('s4_a')), _B(self.q4_corps('stack'))])
        if m.page.y > m.page.H:
            self.ctx.avert.append('section 4 plus haute qu\'une page')

    # ------------------------------------------------------------------ récapitulatif
    def _lbl_reseau(self, R, corps, tot=None, coupe=False):
        c, t = self.ctx, self.t
        if tot is not None:
            n = len(c.present)
            l1 = TexteRiche([T(t('total_projet_maj'), 'b', corps, '#FFFFFF')], corps, 1.15, couper=coupe)
            l2 = TexteRiche([T(c.plur(n, 'reseau_s', 'reseau_p'), 'n', 6.2, '#CCCCCC')], 6.2, 1.15, couper=coupe)
            return [l1, l2]
        r = c.reseaux.get(R)
        if r:
            l1 = TexteRiche([TAG(R, c.coul(R)), T(c.plur((r.get('total') or {}).get('nb'), 'element', 'elements'),
                                                    'n', corps)], corps, 1.15, couper=coupe)
        else:
            l1 = TexteRiche([TAG(R, rl.COUL_ABSENT), T(t('absent'), 'n', corps, '#A3A3A3')], corps, 1.15,
                            couper=coupe)
        l2 = TexteRiche([T(c.lib(R), 'n', 6.2, '#666666')], 6.2, 1.15, couper=coupe)
        return [l1, l2]

    def table_recap(self, largeur):
        c = self.ctx
        lignes_d = []
        for R in NETS:
            r = c.reseaux.get(R)
            lignes_d.append(dict(r.get('total') or {}) if r else None)
        tot = dict(self.TP)
        corps = 7.4
        while True:
            cols = self.cols_rec()
            hv = self.disposer_colonnes(cols, [d for d in lignes_d if d] + [tot], corps)
            flexw = largeur - sum(x['w'] * mm for x in cols if not x.get('flex')) - 1.8 * mm
            besoin = 0.0
            for R in NETS:
                for f in self._lbl_reseau(R, corps):
                    besoin = max(besoin, f.largeur_naturelle())
            for f in self._lbl_reseau(None, corps, tot=True):
                besoin = max(besoin, f.largeur_naturelle())
            if besoin <= flexw + .5:
                coupe = False
                break
            if corps <= 6.6:
                coupe = True
                break
            corps = round(corps - .2, 2)
        fab = _TableT(self, cols, hv, None, ('#E4E4E4', '#F3F3F3'), largeur, corps)
        lignes = []
        for R, d in zip(NETS, lignes_d):
            if d is None:
                lignes.append({'type': 'abs', 'lbl': self._lbl_reseau(R, corps, coupe=coupe)})
            else:
                d['lbl'] = self._lbl_reseau(R, corps, coupe=coupe)
                lignes.append({'type': 'el', 'd': d})
        tot['lbl'] = self._lbl_reseau(None, corps, tot=True, coupe=coupe)
        lignes.append({'type': 'tot', 'd': tot, 'lib': None})
        return fab.fabriquer(lignes)

    # ------------------------------------------------------------------ tableaux « ma »
    def _entete_ma(self, lib, unite, gauche_seul=False):
        c = self.ctx
        st = '#444444'
        ent = [TexteRiche([T(lib, 'b', 6.5, st)], 6.5, 1.2)]
        for R in c.present:
            cel = [TexteRiche([TAG(R, c.coul(R), 0)], 6.5, 1.2, align='RIGHT')]
            if unite:
                cel.append(TexteRiche([T(unite, 'n', 6.5, st)], 6.5, 1.2, align='RIGHT'))
            ent.append(cel)
        tp = [TexteRiche([T(self.t('total_projet'), 'b', 6.5, st)], 6.5, 1.2, align='RIGHT')]
        if unite:
            tp.append(TexteRiche([T(unite, 'n', 6.5, st)], 6.5, 1.2, align='RIGHT'))
        ent.append(tp)
        return ent

    def _table_ma(self, largeur, entete, lignes, mode='ma'):
        """Tableau au gabarit « Matériaux à approvisionner » (table.ma).

        lignes : [{'type': 'n' | 'sum' | 'mat' | 'dia' | 'it', 'cells': [...], 'neg': [indices]}]
        """
        n = len(self.ctx.present)
        cw = [largeur - 21 * mm * n - 23 * mm] + [21 * mm] * n + [23 * mm]
        ptd = {'ma': .7, 'q4t': .75, 'q4l': .2}[mode] * mm
        pth = {'ma': .7, 'q4t': .7, 'q4l': .3}[mode] * mm
        data = [entete] + [ln['cells'] for ln in lignes]
        cmds = [('FONT', (0, 0), (-1, -1), POLICE['n'], 7.4, 7.4 * INTERLIGNE),
                ('TEXTCOLOR', (0, 0), (-1, -1), couleur(ANTH)),
                ('LEFTPADDING', (0, 0), (-1, -1), 1.3 * mm), ('RIGHTPADDING', (0, 0), (-1, -1), 1.3 * mm),
                ('TOPPADDING', (0, 0), (-1, 0), pth), ('BOTTOMPADDING', (0, 0), (-1, 0), pth + .2 * mm),
                ('TOPPADDING', (0, 1), (-1, -1), ptd), ('BOTTOMPADDING', (0, 1), (-1, -1), ptd + .2 * mm),
                ('ALIGN', (1, 0), (-1, -1), 'RIGHT'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('BACKGROUND', (0, 0), (-1, 0), couleur('#EDEDED')),
                ('LINEBELOW', (0, 0), (-1, 0), .2 * mm, couleur('#C9C9C9'))]
        for i, ln in enumerate(lignes, start=1):
            ty = ln['type']
            if ty != 'sum' and not (i < len(lignes) and lignes[i]['type'] == 'sum'):
                cmds.append(('LINEBELOW', (0, i), (-1, i), (.3 if ty == 'it' else .2) * mm,
                             couleur('#9A9A9A' if ty == 'it' else '#C9C9C9')))
            if ty in ('n', 'dia'):
                cmds += [('FONT', (-1, i), (-1, i), POLICE['b'], 7.4, 7.4 * INTERLIGNE),
                         ('BACKGROUND', (-1, i), (-1, i), couleur('#F4F4F4'))]
                if ty == 'dia':
                    cmds += [('LEFTPADDING', (0, i), (0, i), 5 * mm), ('TEXTCOLOR', (0, i), (0, i), couleur('#333333'))]
            elif ty == 'mat':
                cmds += [('FONT', (0, i), (-1, i), POLICE['b'], 7.4, 7.4 * INTERLIGNE),
                         ('BACKGROUND', (0, i), (-1, i), couleur('#EFEFEF')),
                         ('BACKGROUND', (-1, i), (-1, i), couleur('#E2E2E2'))]
            elif ty == 'sum':
                cmds += [('FONT', (0, i), (-1, i), POLICE['b'], 7.4, 7.4 * INTERLIGNE),
                         ('BACKGROUND', (0, i), (-1, i), couleur('#E4E4E4')),
                         ('BACKGROUND', (-1, i), (-1, i), couleur(ANTH)),
                         ('TEXTCOLOR', (-1, i), (-1, i), colors.white),
                         ('LINEABOVE', (0, i), (-1, i), .45 * mm, couleur(ANTH))]
            elif ty == 'it':
                cmds += [('BACKGROUND', (-1, i), (-1, i), couleur('#F4F4F4')),
                         ('TOPPADDING', (0, i), (-1, i), 1.5 * mm), ('BOTTOMPADDING', (0, i), (-1, i), .8 * mm)]
            for k in ln.get('neg', ()):
                cmds += [('TEXTCOLOR', (k, i), (k, i), couleur(ROUGE)),
                         ('FONT', (k, i), (k, i), POLICE['b'], 7.4, 7.4 * INTERLIGNE)]
        tb = Table(data, colWidths=cw, hAlign='LEFT')
        tb.setStyle(TableStyle(cmds))
        tb._cp_cw = cw
        return tb

    def table_materiaux(self, largeur):
        c, t = self.ctx, self.t
        A = self.A

        def lab(code, lib, em):
            el = [SW(code), ESP(1.1 * mm)]
            el += [N(1), ESP(1.1 * mm), N(2)] if code == 'sb' else [N(code)]
            el += [ESP(1.1 * mm), T(lib, 'n', 7.4)]
            if em:
                el += [ESP(1.1 * mm), T(em, 'n', 6.4, '#666666')]
            return [TexteRiche(el, 7.4, 1.15, couper=False)]

        def ligne(code, lib, em, k):
            vals = [(A.get(R) or {}).get(k) for R in c.present] + [(A.get('TOTAL') or {}).get(k)]
            return {'type': 'n', 'cells': [lab(code, lib, em)] + [c.fr(v) for v in vals],
                    'neg': [i + 1 for i, v in enumerate(vals) if c.neg(v)]}
        # une couche de chaussée désactivée n'a pas de ligne
        lignes = [ligne('sb', t('ma_sable'), t('ma_sable_em'), 'sable')]
        if self.params['chinf_actif']:
            lignes.append(ligne(4, t('ma_gb'), t('ma_gb_em'), 'gb'))
        if self.params['chsup_actif']:
            lignes.append(ligne(5, t('ma_enrobe'), t('ma_enrobe_em'), 'enrobe'))
        lignes.append(ligne(6, t('ma_remb', mat=self.remb_mat), '', 'remblai'))
        lignes.append({'type': 'sum', 'cells': [t('ma_total')] + [c.fr((A.get(R) or {}).get('total'))
                                                                    for R in c.present]
                       + [c.fr((A.get('TOTAL') or {}).get('total'))]})
        return self._table_ma(largeur, self._entete_ma(t('ma_mat'), '(m³)'), lignes, 'ma')

    # ------------------------------------------------------------------ section 4
    def plur_o(self, typ):
        if typ is None or str(typ).strip() == '':
            return self.t('q_autres')
        s = str(typ).strip()
        if s in PLUR_O:
            return PLUR_O[s]
        return s if (re.match(r'^[A-Z0-9]+$', s) or re.search(r'[sx]$', s)) else s + 's'

    def quant(self):
        c = self.ctx
        mats, ouv, lin_r, ouv_r = {}, {}, {}, {}
        tot = {'lin': 0.0, 'ouv': 0}

        def add_o(lab, R, n):
            if not n:
                return
            o = ouv.setdefault(lab, {'lab': lab, 'v': {}, 'tot': 0})
            o['v'][R] = o['v'].get(R, 0) + n
            o['tot'] += n
            ouv_r[R] = ouv_r.get(R, 0) + n
            tot['ouv'] += n
        for R in c.present:
            r = c.reseaux[R]
            for g in r.get('lineaires') or []:
                mk = g.get('mat')
                mk = self.t('q_mat_nr') if mk is None or str(mk).strip() == '' else str(mk)
                m = mats.setdefault(mk, {'mat': mk, 'v': {}, 'tot': 0.0, 'ds': {}})
                dk = -1.0 if g.get('d') is None else float(g['d'])
                x = m['ds'].setdefault(dk, {'d': g.get('d'), 'v': {}, 'tot': 0.0})
                lg = float(g.get('l') or 0.0)
                for o in (m, x):
                    o['v'][R] = o['v'].get(R, 0.0) + lg
                    o['tot'] += lg
                lin_r[R] = lin_r.get(R, 0.0) + lg
                tot['lin'] += lg
            for o in r.get('ouvrages') or []:
                add_o(self.plur_o(o.get('type')), R, 1)
            add_o(r.get('ouvrages_branchement_lib') or self.t('q_ouv_branch'), R,
                  len(r.get('ouvrages_branchement') or []))
            l3d = (r.get('total') or {}).get('l3d')
            if l3d is not None and abs(_r2(lin_r.get(R, 0.0)) - float(l3d)) > .015:
                c.avert.append('section 4 : somme des linéaires %s ≠ L. 3D' % R)
        mat_list = sorted(mats.values(), key=lambda m: (-m['tot'], m['mat'].lower()))
        for m in mat_list:
            m['ds'] = sorted(m['ds'].values(), key=lambda x: -(float(x['d']) if x['d'] is not None else -1.0))

        def rang(lab):
            if lab in ORDRE_O:
                return ORDRE_O.index(lab)
            return len(ORDRE_O) + (1 if lab == self.t('q_autres') else 0)
        ouv_list = sorted(ouv.values(), key=lambda o: rang(o['lab']))
        return dict(mats=mat_list, ouvs=ouv_list, lin_r=lin_r, lin_t=tot['lin'], ouv_r=ouv_r, ouv_t=tot['ouv'])

    def _q4_lignes(self, Q, quoi):
        c, t = self.ctx, self.t

        def cells(v, tot, f):
            return [f(v[R]) if v.get(R) else '—' for R in c.present] + [f(tot) if tot else '—']
        fl = lambda v: c.fr(_r2(v))
        fn = lambda v: str(v)
        lignes = []
        if quoi == 'lin':
            for m in Q['mats']:
                lignes.append({'type': 'mat', 'cells': [m['mat']] + cells(m['v'], m['tot'], fl)})
                for x in m['ds']:
                    lib = t('q_d_nr') if x['d'] is None else 'Ø' + c.fi(x['d'])
                    lignes.append({'type': 'dia', 'cells': [lib] + cells(x['v'], x['tot'], fl)})
            lignes.append({'type': 'sum', 'cells': [t('q_lin_tot')] + cells(Q['lin_r'], Q['lin_t'], fl)})
        else:
            if Q['ouvs']:
                for o in Q['ouvs']:
                    lignes.append({'type': 'n', 'cells': [o['lab']] + cells(o['v'], o['tot'], fn)})
            else:
                lignes.append({'type': 'dia', 'cells': [TexteRiche([T(t('q_aucun'), 'i', 7)], 7.4, 1.15)]
                               + cells({}, 0, fn)})
            lignes.append({'type': 'sum', 'cells': [t('q_ouv_tot')] + cells(Q['ouv_r'], Q['ouv_t'], fn)})
        return lignes

    def _ligne_it(self, lib, unite):
        n = len(self.ctx.present)
        return {'type': 'it', 'cells': [TexteRiche([T(lib.upper(), 'b', 6.3, '#666666', .2 * mm), T(' ' + unite, 'n', 6.3,
                                                                                                  '#666666')], 6.3, 1.15)]
                + [''] * (n + 1)}

    def table_q4(self, largeur, mode):
        t = self.t
        Q = self.quant()
        if mode == 'lin':
            return self._table_ma(largeur, self._entete_ma(t('q_lin'), '(m)'), self._q4_lignes(Q, 'lin'), 'q4l')
        if mode == 'lin_side':
            return self._table_ma(largeur, self._entete_ma(t('ma_mat'), '(m)'),
                                  [self._ligne_it(t('q_lin'), '(m)')] + self._q4_lignes(Q, 'lin'), 'q4t')
        if mode == 'ouv_side':
            return self._table_ma(largeur, self._entete_ma(t('q_ouvrage'), '(nb)'),
                                  [self._ligne_it(t('q_ouv'), '(nb)')] + self._q4_lignes(Q, 'ouv'), 'q4t')
        # stack
        lignes = ([self._ligne_it(t('q_lin'), '(m)')] + self._q4_lignes(Q, 'lin')
                  + [self._ligne_it(t('q_ouv'), '(nb)')] + self._q4_lignes(Q, 'ouv'))
        return self._table_ma(largeur, self._entete_ma(t('q_mat_ouv'), None), lignes, 'q4t')

    def q4_corps(self, mode):
        if mode == 'stack':
            return self.table_q4(LARG, 'stack')
        w = (LARG - 5 * mm) / 2.0
        return Rangee([(self.table_q4(w, 'lin_side'), w), (self.table_q4(w, 'ouv_side'), w)], gap=5 * mm)

    def q4_large(self, largeur, mode):
        """Un texte de la section 4 serait-il coupé (colonne trop étroite) ?"""
        c = self.ctx
        Q = self.quant()
        n = len(c.present)
        w0 = largeur - 21 * mm * n - 23 * mm - 2.6 * mm
        libs = [m['mat'] for m in Q['mats']] + [self.t('q_lin_tot')]
        libs_dia = ['Ø' + c.fi(x['d']) for m in Q['mats'] for x in m['ds'] if x['d'] is not None]
        if mode != 'lin':
            libs += [o['lab'] for o in Q['ouvs']] + [self.t('q_ouv_tot')]
        need = max([rl.largeur(s, 7.4, 'b') for s in libs] + [rl.largeur(s, 7.4) + 3.7 * mm for s in libs_dia] + [0])
        nums = [c.fr(_r2(v)) for m in Q['mats'] for v in list(m['v'].values()) + [m['tot']]] + [c.fr(_r2(Q['lin_t']))]
        wn = max([rl.largeur(s, 7.4, 'b') for s in nums] + [0]) + 2.6 * mm
        return need > w0 + .1 or wn > 21 * mm

    def ouv_compact(self):
        c, t = self.ctx, self.t
        Q = self.quant()

        def lib(lab, n):
            s = (SING_O.get(lab) or re.sub(r's$', '', lab)) if n == 1 else lab
            return s if re.match(r'^[A-Z0-9]+$', s) else s.lower()
        ct = DeuxCotes(TexteRiche([T(t('q_ouv').upper(), 'b', 6.3, '#444444', .25 * mm), ESP(1.5 * mm),
                                   T('(nb)', 'n', 6.3, '#444444')], 6.3, 1.5, couper=False),
                       TexteRiche([T(t('total_projet') + ' ', 'n', 6.3, '#444444'),
                                   T(str(Q['ouv_t']), 'b', 6.3, '#444444')], 6.3, 1.5, couper=False))
        contenu = [ct]
        for R in c.present:
            el = [TAG(R, c.coul(R), 1.6 * mm)]
            items = [o for o in Q['ouvs'] if o['v'].get(R)]
            if items:
                for k, o in enumerate(items):
                    if k:
                        el.append(T(' · ', 'n', 7))
                    el += [T(str(o['v'][R]), 'b', 7), T(' ' + lib(o['lab'], o['v'][R]), 'n', 7)]
            else:
                el.append(T(t('q_aucun_min'), 'i', 7))
            el.append(T(' = %d' % Q['ouv_r'].get(R, 0), 'n', 7, '#555555'))
            contenu.append(TexteRiche(el, 7, 1.5))
        return Boite(contenu, pad=(1 * mm, 1.6 * mm, 1 * mm, 1.6 * mm), fond='#F7F7F7', bord=(.25 * mm, '#C9C9C9'))

    # ------------------------------------------------------------------ colonne de droite (page 1)
    def colonne_droite(self, wd):
        c, t = self.ctx, self.t
        TP, A = self.TP, self.A
        AT = A.get('TOTAL') or {}

        def kpi(lib, val, un, det, haut='#2E2E2E'):
            return Boite([TexteRiche([T(lib.upper(), 'n', 6.4, '#666666', .15 * mm)], 6.4, 1.15),
                          TexteRiche([T(val, 'b', 12.5), T(' ' + un, 'b', 8)], 8, 1.15),
                          Espace(.2 * mm), TexteRiche(det, 6.3, 1.15)],
                         pad=(1.1 * mm, 2.2 * mm, 1.3 * mm, 2.2 * mm), bord=(.25 * mm, '#9A9A9A'),
                         haut=(1 * mm, haut))
        det_l = [T(' · '.join('%s %s' % (R, c.fr((c.reseaux[R].get('total') or {}).get('l3d')))
                              for R in c.present), 'n', 6.3, '#555555')]
        remb = AT.get('remblai')
        det_a = [T(t('k_remb', mat=self.remb_mat), 'n', 6.3, '#555555'),
                 T(c.fr(remb), 'b' if c.neg(remb) else 'n', 6.3, ROUGE if c.neg(remb) else '#555555')]
        wk = (wd - 2.4 * mm) / 2.0
        k1 = Rangee([(kpi(t('k_lin'), c.fr(TP.get('l3d')), 'm', det_l), wk),
                     (kpi(t('k_surf'), c.fr(TP.get('surf')), 'm²',
                          [T(t('k_larg', v=c.fr(TP.get('larg'))), 'n', 6.3, '#555555')]), wk)],
                    gap=2.4 * mm, etirer=True)
        k2 = Rangee([(kpi(t('k_deblai'), c.fr(TP.get('deblai')), 'm³',
                          [T(t('k_prof', v=c.fr(TP.get('pmoy'))), 'n', 6.3, '#555555')]), wk),
                     (kpi(t('k_apports'), c.fr(AT.get('total')), 'm³', det_a, '#9C7A3C'), wk)],
                    gap=2.4 * mm, etirer=True)
        kpis = Pile([_B(k1), _B(k2)], gap=2.4 * mm)

        # --- décomposition du déblai total
        deb = TP.get('deblai') or 0.0
        brut = [TP.get(k) for k, _n in DC]           # None : couche sans objet (« — »)
        vals = [v or 0.0 for v in brut]
        tete = DeuxCotes(TexteRiche([T(t('b_titre'), 'b', 7.2), T(t('b_code'), 'n', 7.2)], 7.2, 1.15),
                         TexteRiche([T('Σ = ', 'n', 7.2), T(c.fr(deb) + ' m³', 'b', 7.2)], 7.2, 1.15, couper=False))
        barre = Barre([(n, v) for (_k, n), v in zip(DC, vals)])
        libs = [t('b_lit'), t('b_enr'), t('b_cond'), t('b_chinf'), t('b_chsup'), t('b_remb', mat=self.remb_mat)]

        def val(v):
            ng = c.neg(v)
            return [TexteRiche([T(c.fr(v), 'b', 6.5, ROUGE if ng else ANTH),
                                T(' ' + (c.pct(v, deb) if v is not None else ''), 'b' if ng else 'n', 6.5,
                                  ROUGE if ng else '#666666')],
                               6.5, 1.15)]
        leg = []
        for a in (0, 3):
            leg.append([[TexteRiche([N(i + 1), T(' ' + libs[i], 'n', 6.5)], 6.5, 1.15)] for i in range(a, a + 3)])
            leg.append([val(brut[i]) for i in range(a, a + 3)])
        wl = wd - 4.5 * mm
        lg = Table(leg, colWidths=[wl / 3.0] * 3, hAlign='LEFT')
        lg.setStyle(TableStyle([('LEFTPADDING', (0, 0), (-1, -1), .7 * mm), ('RIGHTPADDING', (0, 0), (-1, -1), .7 * mm),
                                ('TOPPADDING', (0, 0), (-1, -1), .3 * mm), ('BOTTOMPADDING', (0, 0), (-1, -1), .3 * mm),
                                ('BOTTOMPADDING', (0, 1), (-1, 1), .9 * mm), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                                ('LINEBEFORE', (1, 0), (-1, -1), .2 * mm, couleur('#DDDDDD'))]))
        box1 = Boite([tete, Espace(1 * mm), barre, Espace(1 * mm), lg], pad=(1.4 * mm, 2 * mm, 1.1 * mm, 2 * mm),
                     bord=(.25 * mm, '#9A9A9A'))

        # --- déblai par réseau
        tete2 = DeuxCotes(TexteRiche([T(t('b_reseau'), 'b', 7.2)], 7.2, 1.15),
                          TexteRiche([T('m³', 'n', 7.2)], 7.2, 1.15, couper=False))
        segs = [(c.coul(R), (c.reseaux[R].get('total') or {}).get('deblai') or 0.0) for R in c.present]
        barre2 = Barre(segs, separateurs=False)
        cel = []
        for R in c.present:
            v = (c.reseaux[R].get('total') or {}).get('deblai')
            cel.append([TexteRiche([TAG(R, c.coul(R)), T(c.fr(v), 'b', 6.5), T(' ' + c.pct(v or 0, deb), 'n', 6.5,
                                                                                '#666666')], 6.5, 1.15)])
        cel = cel or ['—']              # aucun réseau
        lg2 = Table([cel], colWidths=[wl / len(cel)] * len(cel), hAlign='LEFT')
        lg2.setStyle(TableStyle([('LEFTPADDING', (0, 0), (-1, -1), .7 * mm), ('RIGHTPADDING', (0, 0), (-1, -1), .7 * mm),
                                 ('TOPPADDING', (0, 0), (-1, -1), .3 * mm), ('BOTTOMPADDING', (0, 0), (-1, -1), .3 * mm),
                                 ('LINEBEFORE', (1, 0), (-1, -1), .2 * mm, couleur('#DDDDDD'))]))
        box2 = Boite([tete2, Espace(1 * mm), barre2, Espace(1 * mm), lg2], pad=(1.4 * mm, 2 * mm, 1.1 * mm, 2 * mm),
                     bord=(.25 * mm, '#9A9A9A'))

        # --- règle de calcul
        s5 = _r2(sum(vals[:5]))
        rem = TP.get('remblai')
        ng = c.neg(rem)
        el = [T(t('f_regle'), 'b', 6.8), T(t('f_remb'), 'n', 6.8), N(6), T(t('f_deblai'), 'n', 6.8)]
        for i in range(1, 6):
            el.append(N(i))
            el.append(T(' + ' if i < 5 else '', 'n', 6.8))
        el += [T(t('f_soit') + c.fr(deb) + ' − ' + c.fr(s5) + ' = ', 'n', 6.8),
               T(c.fr(rem) + ' m³', 'b', 6.8, ROUGE if ng else ANTH), T('.', 'n', 6.8)]
        formule = Boite([TexteRiche(el, 6.8, 1.45)], pad=(1.2 * mm, 2 * mm, 1.2 * mm, 2 * mm), fond='#F4F4F4',
                        bord=(.25 * mm, '#C9C9C9'))

        # --- avertissement
        av = _avertissement_i18n(c.lang) or (t('avert'), t('avert_txt'))
        avert = Boite([TexteRiche([T(av[0].upper(), 'b', 6.5, '#333333', .2 * mm), ESP(1 * mm),
                                   T(av[1], 'n', 6.7, '#333333')], 6.7, 1.35)],
                      pad=(1.3 * mm, 2.4 * mm, 1.3 * mm, 2.4 * mm), fond='#FAFAFA', bord=(.25 * mm, '#C9C9C9'),
                      gauche=(1.2 * mm, ANTH))
        return [_B(kpis), _B(box1), _B(box2), _B(formule), _B(avert)]

    # ================================================================== RÉSEAUX
    def cat_info(self, R, cat):
        r = self.ctx.reseaux[R]
        vus = []
        for x in r.get(cat) or []:
            s = _mat_d(x.get('mat'), x.get('d'), self.ctx.fi)
            if s and s not in vus:
                vus.append(s)
        return ', '.join(vus)

    def reseau(self, R, n):
        c, t, m = self.ctx, self.t, self.m
        r = c.reseaux[R]
        coul = c.coul(R)
        m.nouvelle_page(coul)
        cond, br = r.get('conduites') or [], r.get('branchements') or []
        sc, sb, tot = r.get('st_conduites') or {}, r.get('st_branchements') or {}, r.get('total') or {}
        elems = cond + br
        cols = self.cols_det()
        hv = self.disposer_colonnes(cols, elems + [sc, sb, tot], 8)

        # --- noms trop longs : Début / Fin puis Mat. sur 2 lignes, puis Type abrégé
        avail = LARG / mm - .5
        type_w = lambda f: max([rl.largeur_mm('Type', 7, True)] + [rl.largeur_mm(f(c.ftxt(e.get('type'))), 8, False)
                                                                   for e in elems]) + 2.2
        type_min = type_w(lambda s: s)
        exc = sum(x['w'] for x in cols if not x.get('flex')) + type_min - avail

        def deux_lignes(s):
            s = str(s)
            best = rl.largeur_mm(s, 8, False)
            for i in range(1, len(s)):
                if s[i - 1] in '-_ /':
                    best = min(best, max(rl.largeur_mm(s[:i], 8, False), rl.largeur_mm(s[i:], 8, False)))
            return best
        abr = False
        if exc > 0:
            cand = sorted([x for x in cols if x['k'] in ('debut', 'fin')], key=lambda x: -x['w'])
            cand += [x for x in cols if x['k'] == 'mat']
            for col in cand:
                if exc <= 0:
                    break
                mini = max([rl.largeur_mm(col['t'], 7, True)]
                           + [0 if e.get(col['k']) is None else deux_lignes(e.get(col['k'])) for e in elems]) + 2.4
                cut = min(exc, col['w'] - mini)
                if cut > 0:
                    col['w'] = round(col['w'] - cut, 2)
                    col['wrap'] = True
                    exc -= cut
            if exc > 0:
                abr = True
                exc -= type_min - type_w(lambda s: ABR_TYPE.get(s, s))
            if exc > 0:
                c.avert.append('détail %s : tableau plus large que la page de %.1f mm' % (R, exc))

        fab = _TableT(self, cols, hv, coul, TEINTE.get(R, ('#E4E4E4', '#F3F3F3')), LARG, 8)
        lignes = []
        for k, lib, st in (('conduites', t('cat_cond'), sc), ('branchements', t('cat_br'), sb)):
            lst = r.get(k) or []
            if not lst:
                continue
            compl = '— %s · %s' % (self.cat_info(R, k), c.plur(st.get('nb'), 'element', 'elements'))
            lignes.append({'type': 'cat', 'lib': fab.ligne_categorie(lib, compl), 'cat': True, 'catLabel': lib})
            for e in lst:
                d = dict(e)
                if abr:
                    d['type'] = ABR_TYPE.get(d.get('type'), d.get('type'))
                if k == 'branchements' and e.get('debut') is None:
                    d['debut'] = t('libre')
                lignes.append({'type': 'el', 'd': d, 'catLabel': lib})
            if cond and br:
                d = dict(st)
                d.pop('pente', None)
                lignes.append({'type': 'st', 'd': d, 'lib': t('st', lib=lib, R=R, n=c.fi(st.get('nb'))),
                               'catLabel': lib, 'fin': True})
        d = dict(tot)
        d.pop('pente', None)
        lignes.append({'type': 'tot', 'd': d, 'lib': t('tot_res', R=R, n=c.fi(tot.get('nb'))), 'fin': True})

        aside = c.plur(tot.get('nb'), 'element', 'elements')
        if sc.get('nb') or not sb.get('nb'):
            aside += ' · %s %s' % (c.plur(sc.get('nb'), 'r_cond_s', 'r_cond_p'), self.cat_info(R, 'conduites'))
        if sb.get('nb'):
            aside += ' · %s %s' % (c.plur(sb.get('nb'), 'r_br_s', 'r_br_p'), self.cat_info(R, 'branchements'))
        else:
            aside += ' · ' + t('r_sans_br')
        aside += ' · L. 3D %s m' % c.fr(tot.get('l3d'))
        titre_r = t('r_titre', R=R, lib=c.lib(R))

        def titres():
            return [self.titre(n, titre_r, aside, coul),
                    self.titre('%s.1' % n, t('d_titre'), t('d_aside', R=R, lib=c.lib(R)), coul, 2)]

        def titres_suite():
            return [self.titre('%s.1' % n, t('d_suite'), t('d_aside2', R=R, lib=c.lib(R)), coul, 2)]
        self.placer_tableau(fab, lignes, titres, titres_suite, coul)

        # --- notes : anomalies (remblai négatif) puis décomposition
        notes = []
        # Drapeaux posés par CanaPlan (tools/calc_cubature) : tranchée trop étroite (remblai ramené
        # à 0 ; un remblai négatif reçu tel quel compte aussi), diamètre inconnu (remblai non
        # calculé), profondeur absente au début / à la fin (recopiée de l'autre extrémité).
        regles = (('a_remb', 'a_remb_t', lambda e: c.neg(e.get('remblai'))),
                  ('a_remb0', 'a_remb_t', lambda e: e.get('err_tranchee_etroite') and not c.neg(e.get('remblai'))),
                  ('a_diam', 'a_diam_t', lambda e: e.get('err_diametre')),
                  ('a_prof_d', 'a_prof_t', lambda e: e.get('err_debut')),
                  ('a_prof_f', 'a_prof_t', lambda e: e.get('err_fin')))
        anomalies = []
        for cle, cle_t, test in regles:
            groupes = []
            for cle_s, cle_p, arr in (('r_cond_s', 'r_cond_p', cond), ('r_br_s', 'r_br_p', br)):
                ids = [e.get('id') for e in arr if test(e)]
                if ids:
                    groupes.append('%s %s %s' % (t(cle_p if len(ids) > 1 else cle_s), t('a_num'), self.plages(ids)))
            if groupes:
                anomalies.append((cle, cle_t, groupes))
        if anomalies:
            el = [T(t('a_titre_p' if len(anomalies) > 1 else 'a_titre_s'), 'b', 6.6, ROUGE)]
            for k, (cle, cle_t, groupes) in enumerate(anomalies):
                el += [T('  ·  ' if k else ' ', 'n', 6.6, '#8A0000'), T(t(cle), 'b', 6.6, ROUGE),
                       T(' (%s)%s.' % (' ; '.join(groupes), t(cle_t)), 'n', 6.6, '#8A0000')]
            notes.append(_B(Boite([TexteRiche(el, 6.6, 1.4)], pad=(.4 * mm, 0, .4 * mm, 1.6 * mm), fond='#FDF3F3',
                                  gauche=(.8 * mm, ROUGE)), 1.2 * mm, 0, mt_tete=1.2 * mm))
        nt = lambda s: T(s, 'n', 6.6, '#333333')
        el = [T(t('n_decomp'), 'b', 6.6, '#000000'), nt(t('n_deblai')), N(1), nt(t('n_lit')), N(2),
              nt(t('n_enr')), N(3, coul), nt(t('n_cond')), N(4), nt(t('n_chinf')), N(5), nt(t('n_chsup')), N(6),
              nt(t('n_remb') + '  ·  '), T(t('n_sable'), 'b', 6.6, '#000000'),
              nt(t('n_sable_t') + '  ·  '), T(t('n_pente'), 'b', 6.6, '#000000'),
              nt((t('n_pente_aep') if R == 'AEP' else t('n_pente_t')) + '  ·  '),
              T(t('n_surf'), 'b', 6.6, '#000000'), nt(t('n_surf_t'))]
        notes.append(_B(TexteRiche(el, 6.6, 1.4), 1.2 * mm, 0, mt_tete=1.2 * mm))
        m.placer(notes, coul)

        self.synthese(R, n, coul)

    def plages(self, v):
        """n° en plages : 1 à 6, 9, 12 à 14 (au plus 6 groupes)."""
        out, k = [], 0
        a = self.t('a_a')
        while k < len(v):
            fin = k
            while fin + 1 < len(v) and isinstance(v[fin], int) and v[fin + 1] == v[fin] + 1:
                fin += 1
            if fin > k + 1:
                out.append('%s %s %s' % (v[k], a, v[fin]))
            elif fin == k + 1:
                out.append('%s, %s' % (v[k], v[fin]))
            else:
                out.append('%s' % v[k])
            k = fin + 1
        return ', '.join(out[:6]) + '…' if len(out) > 6 else ', '.join(out)

    def placer_tableau(self, fab, lignes, titres, titres_suite, coul):
        """Tableau découpé ligne à ligne (placeTable de la maquette)."""
        m = self.m
        complet = fab.fabriquer([x for x in lignes])
        complet.wrap(LARG, 100000)
        hs = complet._rowHeights
        h_ent = sum(hs[:2])
        h_lig = hs[2:]
        rp = fab.fabriquer([{'type': 'cat', 'lib': fab.ligne_categorie(self.t('cat_suite', lib='X'))}])
        rp.wrap(LARG, 100000)
        h_rappel = rp._rowHeights[2]
        i, premier, garde = 0, True, 0
        while i < len(lignes) and garde < 1000:
            garde += 1
            ti = titres() if premier else titres_suite()
            vide = m.page.vide
            rappel = None
            if not premier and lignes[i]['type'] != 'cat' and lignes[i].get('catLabel'):
                rappel = {'type': 'cat', 'lib': fab.ligne_categorie(self.t('cat_suite', lib=lignes[i]['catLabel']))}
            y = m.hauteur_apres(ti + [_B(Espace(h_ent))]) + (h_rappel if rappel else 0.0)
            dispo = m.page.H - y + .01
            n, cumul = 0, 0.0
            while i + n < len(lignes) and cumul + h_lig[i + n] <= dispo:
                cumul += h_lig[i + n]
                n += 1
            if 0 < n and i + n < len(lignes) and lignes[i + n].get('fin'):
                while n > 1 and lignes[i + n - 1].get('fin'):
                    n -= 1
                k = 0
                while k < 2 and n > 1 and lignes[i + n - 1]['type'] != 'cat' and not lignes[i + n - 1].get('fin'):
                    n -= 1
                    k += 1
            if n > 0 and i + n < len(lignes) and lignes[i + n - 1]['type'] == 'cat':
                n -= 1
            besoin = min(4, len(lignes) - i)
            if n < besoin and not vide:
                m.nouvelle_page(coul)
                continue
            if n <= 0:
                n = 1
                self.ctx.avert.append('ligne de tableau plus haute que la page')
            part = ([rappel] if rappel else []) + lignes[i:i + n]
            m.poser(ti + [_B(fab.fabriquer(part))])
            i += n
            premier = False
            if i < len(lignes):
                m.nouvelle_page(coul)

    # ------------------------------------------------------------------ synthèse des ouvrages
    def synthese(self, R, n, coul):
        c, t, m = self.ctx, self.t, self.m
        r = c.reseaux[R]
        L = r.get('lineaires') or []
        ob = r.get('ouvrages_branchement') or []
        ro = r.get('ouvrages') or []
        lib_o_full = r.get('ouvrages_lib') or t('q_ouv')
        lib_o = lib_o_full.split(' (')[0]
        lib_b = r.get('ouvrages_branchement_lib') or t('q_ouv_branch')
        s_o = SING_LIB.get(lib_o) or (t('ouvrage_def') if c.lang == 'fr' else re.sub(r's$', '', lib_o))
        s_b = SING_LIB.get(lib_b) or (t('ouvrage_def') if c.lang == 'fr' else re.sub(r's$', '', lib_b))

        def aucun(sg):
            if c.lang == 'fr':
                return '%s %s' % (t('s_aucun_f') if sg == 'Extrémité' else t('s_aucun_m'), sg.lower())
            return '%s %s' % (t('s_aucun_m'), sg.lower())
        lib_bc = COURT.get(lib_b, lib_b)
        br_par_fin = {}
        for b in r.get('branchements') or []:
            br_par_fin[b.get('fin')] = b
        pv = [o.get('prof') for o in ro if o.get('prof') is not None]
        pmi, pma = (min(pv), max(pv)) if pv else (None, None)

        # bandeau des linéaires
        def part(s, st, cps, col='#555555', esp=0.0):
            return (s, st, cps, col, esp)
        items = []
        for g in L:
            k = t('s_tronc') if g.get('nature') == 'Tronçons' else t('s_branch')
            items.append(([part(k.upper(), 'n', 6.6, '#555555', .2 * mm),
                           part(_mat_d(g.get('mat'), g.get('d'), c.fi) or '\u2014', 'n', 6.8),
                           part(c.fr(g.get('l')), 'b', 9.5, ANTH), part('m', 'n', 6.8)], False))
        items.append(([part(t('s_lin', R=R).upper(), 'n', 6.6, '#555555', .2 * mm),
                       part(c.fr(_r2(sum(float(g.get('l') or 0) for g in L))), 'b', 9.5, ANTH),
                       part('m', 'n', 6.8)], True))
        items.append(([part(lib_o.upper(), 'n', 6.6, '#555555', .2 * mm), part(str(len(ro)), 'b', 9.5, ANTH)], False))
        items.append(([part(lib_bc.upper(), 'n', 6.6, '#555555', .2 * mm), part(str(len(ob)), 'b', 9.5, ANTH)], False))
        bandeau = Bandeau(items, coul, 1)
        if bandeau.deborde(LARG):
            for rg in range(2, 5):
                bandeau = Bandeau(items, coul, rg)
                if not bandeau.deborde(LARG):
                    break

        def split(lst, k, mm_):
            per = max(1, min(mm_, int(math.ceil(len(lst) / float(k))) if lst else 0))
            out, i = [], 0
            while i < len(lst) and len(out) < k:
                out.append(lst[i:i + per])
                i += per
            return out

        # tableaux
        def t_ouv(lst, pied):
            ent = [(s_o, None, 'l'), (t('t_type'), None, 'l'), (t('t_tn'), t('t_ngf'), 'r'),
                   (t('t_prof'), '(m)', 'r'), (t('t_fe'), t('t_ngf'), 'r')]
            rows = [[(o.get('nom'), 'b'), (c.fs(o.get('type')), 'n'), (c.fr(o.get('tn')), 'n'),
                     (c.fr(o.get('prof')), 'n'), (c.fr(o.get('fe')), 'n')] for o in lst]
            foot = None
            if pied:
                foot = (t('t_pminmax'), '—' if pmi is None else '%s – %s m' % (c.fr(pmi), c.fr(pma)))
            return _TableOuv(ent, rows, foot, coul)

        def t_br(lst):
            ent = [(s_b, None, 'l'), (t('t_pique'), None, 'l'), (t('t_lbr'), '(m)', 'r'),
                   (t('t_tn'), t('t_ngf'), 'r'), (t('t_prof'), '(m)', 'r')]
            rows = []
            for o in lst:
                b = br_par_fin.get(o.get('nom'))
                pq = (t('libre') if b.get('debut') is None else str(b.get('debut'))) if b else '—'
                rows.append([(o.get('nom'), 'b'), (pq, 'n'), (c.fr(b.get('l3d')) if b else '—', 'n'),
                             (c.fr(o.get('tn')), 'n'), (c.fr(o.get('prof')), 'n')])
            return _TableOuv(ent, rows, None, coul)

        def carte_o(a, mm_, k, large):
            part_ = ro[a:a + mm_ * k]
            cont = a > 0
            last = a + len(part_) >= len(ro)
            tete = TeteCarte(lib_o + (t('s_suite_c') if cont else ''),
                             t('s_num', a=a + 1, b=a + len(part_), n=len(ro)) if cont
                             else c.plur(len(ro), 's_ouvrage_s', 's_ouvrage_p'))
            style = 'flex' if k > 1 else ('large' if large else 'fixe')
            if not ro:
                return dict(tete=tete, vide=aucun(s_o), tables=[], style=style, n=0)
            cl = split(part_, k, mm_)
            tabs = [t_ouv(lst, last and i == len(cl) - 1) for i, lst in enumerate(cl)] or [t_ouv([], last)]
            return dict(tete=tete, vide=None, tables=tabs, style=style, n=len(part_), subs=k > 1 or len(cl) > 1)

        def carte_b(b, mm_, k):
            part_ = ob[b:b + mm_ * k]
            cont = b > 0
            droite = (t('s_num', a=b + 1, b=b + len(part_), n=len(ob)) if cont else
                      (c.plur(len(ob), 's_ouvrage_s', 's_ouvrage_p') + t('s_lbr') if ob else ''))
            tete = TeteCarte(lib_b + (t('s_suite_c') if cont else ''), droite)
            if not ob:
                v = aucun(s_b) + ('' if r.get('branchements') else t('s_sans_br'))
                return dict(tete=tete, vide=v, tables=[], style='flex', n=0)
            tabs = [t_br(lst) for lst in split(part_, k, mm_)]
            return dict(tete=tete, vide=None, tables=tabs, style='flex', n=len(part_), subs=True)

        def rangee(co, cb):
            """Largeurs des cartes (flex) ; retourne (Rangee, ok_largeur)."""
            ok = True
            cartes = [x for x in (co, cb) if x]
            nat = []
            for x in cartes:
                if x['tables']:
                    tw_ = sum(tb.largeur_naturelle() for tb in x['tables']) + 3 * mm * (len(x['tables']) - 1)
                else:
                    tw_ = 0.0
                nat.append(max(tw_, x['tete'].largeur_naturelle()))
            ws = []
            if len(cartes) == 2:
                if co['style'] == 'fixe':
                    wo = 74 * mm
                elif co['style'] == 'large':
                    wo = max(74 * mm, nat[0])
                else:
                    wo = None
                if wo is None:       # deux cartes flex 1 1 auto : base = contenu, reste partagé
                    ex = (LARG - 5 * mm - nat[0] - nat[1]) / 2.0
                    ws = [nat[0] + ex, nat[1] + ex]
                else:
                    ws = [wo, LARG - 5 * mm - wo]
            else:
                x = cartes[0]
                if x['style'] == 'fixe':
                    ws = [74 * mm]
                elif x['style'] == 'large':
                    ws = [max(74 * mm, nat[0])]
                else:
                    ws = [LARG]
            items = []
            for x, w, nt_ in zip(cartes, ws, nat):
                if nt_ > w + .01:
                    ok = False
                blocs = [_B(x['tete'], 0, 1 * mm)]
                if x['vide'] is not None:
                    blocs.append(_B(Boite([TexteRiche([T(x['vide'], 'i', 7, '#666666')], 7, 1.15)],
                                          pad=(1.6 * mm, 2.2 * mm, 1.6 * mm, 2.2 * mm), fond='#FAFAFA',
                                          bord=(.25 * mm, '#BDBDBD'), tirets=True)))
                elif x.get('subs'):
                    k = len(x['tables'])
                    wt = (w - 3 * mm * (k - 1)) / k
                    blocs.append(_B(Rangee([(tb.fixer(wt), wt) for tb in x['tables']], gap=3 * mm)))
                else:
                    tb = x['tables'][0]
                    wt = min(w, tb.largeur_naturelle())
                    blocs.append(_B(tb.fixer(wt), w=wt))
                items.append((Pile(blocs), w))
            return Rangee(items, gap=5 * mm), ok

        t_s = lambda: self.titre('%s.2' % n, t('s_titre'),
                                 t('s_aside', R=R, o=lib_o_full[:1].lower() + lib_o_full[1:],
                                   b=lib_b[:1].lower() + lib_b[1:]), coul, 2)
        t_sc = lambda: self.titre('%s.2' % n, t('s_suite'), t('d_aside2', R=R, lib=c.lib(R)), coul, 2)
        a = b = 0
        premier = True
        etat = {}

        def essai(s, mm_):
            co = carte_o(a, mm_, s['kO'], s['large']) if s['showO'] else None
            cb = carte_b(b, mm_, s['kB']) if s['showB'] else None
            rg, ok_h = rangee(co, cb)
            blocs = [t_s() if premier else t_sc()]
            if premier:
                blocs.append(_B(bandeau, .6 * mm, 2.2 * mm))
            blocs.append(_B(rg))
            etat['nO'] = co['n'] if co else 0
            etat['nB'] = cb['n'] if cb else 0
            return blocs, ok_h, m.tient(blocs)

        garde = 0
        while (premier or a < len(ro) or b < len(ob)) and garde < 200:
            garde += 1
            show_o = premier or a < len(ro)
            show_b = premier or b < len(ob)
            vide = m.page.vide
            rem_o, rem_b = len(ro) - a, len(ob) - b

            def m_all(ko, kb):
                return max(1, int(math.ceil(rem_o / float(ko))) if show_o else 0,
                           int(math.ceil(rem_b / float(kb))) if show_b else 0)
            s = None
            for large in (False, True):
                for ko in ([1] if show_b else [3, 2, 1]):
                    for kb in ([2, 1] if show_o else [3, 2, 1]):
                        if s:
                            break
                        cand = dict(kO=ko, kB=kb, showO=show_o, showB=show_b, large=large)
                        if essai(cand, m_all(ko, kb))[1]:
                            s = cand
                if s:
                    break
            if not s:
                s = dict(kO=1, kB=1, showO=show_o, showB=show_b, large=True)
                c.avert.append('synthèse %s : trop large pour la page' % R)
            m_max = m_all(s['kO'], s['kB'])
            lo, hi = 0, m_max
            while lo < hi:
                mid = int(math.ceil((lo + hi) / 2.0))
                if essai(s, mid)[2]:
                    lo = mid
                else:
                    hi = mid - 1
            if lo < min(3, m_max) and not vide:
                m.nouvelle_page(coul)
                continue
            mm_ = max(1, lo)
            if 0 < m_max - lo < 4:
                if not vide:
                    m.nouvelle_page(coul)
                    continue
                mm_ = max(1, lo - (4 - (m_max - lo)))
            blocs, _ok, ok_v = essai(s, mm_)
            if not ok_v:
                c.avert.append('synthèse %s : bloc plus haut qu\'une page' % R)
            m.poser(blocs)
            a += etat['nO']
            b += etat['nB']
            premier = False
            if a < len(ro) or b < len(ob):
                m.nouvelle_page(coul)

    # ================================================================== EN-TÊTES, PIEDS
    def _geo_entete_complet(self):
        c = self.ctx
        corps, pad_x, pad_y = 7.5, 2.2 * mm, .9 * mm
        hl = corps * 1.15 + 2 * pad_y + .25 * mm
        w_th = 17 * mm
        cps_p = 7.5
        w_val = rl.largeur(c.projet, cps_p, 'b')
        cap = 105 * mm
        while w_val + 2 * pad_x > cap and cps_p > 5.6:
            cps_p -= .2
            w_val = rl.largeur(c.projet, cps_p, 'b')
        w_td = max(32 * mm, min(cap, w_val + 2 * pad_x + .25 * mm), rl.largeur(c.date, corps, 'b') + 2 * pad_x,
                   sum(_l_tag(R) + 1 * mm for R in c.present) + 2 * pad_x)
        h_cart = hl * 3 + .25 * mm
        logo = self._logo()
        lw = 0.0
        if logo:
            iw, ih = logo.getSize()
            lw = 13 * mm * iw / float(ih)
        xt = MX + lw + 6 * mm
        x_txt = xt + .3 * mm + 5 * mm
        xc = PW - MX - w_th - w_td
        dispo = xc - 6 * mm - x_txt
        projet_lignes = 1
        cps_n = 9.5
        if rl.largeur(self.t('projet') + ' ', 9.5) + rl.largeur(c.projet, 9.5, 'b') > dispo:
            projet_lignes = 2
            while rl.largeur(c.projet, cps_n, 'b') > dispo and cps_n > 6:
                cps_n -= .25
        h_titre = 7 * 1.15 + .6 * mm + 17 * 1.15 + .4 * mm + 9.5 * 1.15 * projet_lignes
        h_tete = max(13 * mm, h_titre, h_cart)
        return dict(h_tete=h_tete, hl=hl, w_th=w_th, w_td=w_td, h_cart=h_cart, lw=lw, xt=xt, x_txt=x_txt, xc=xc,
                    h_titre=h_titre, projet_lignes=projet_lignes, cps_n=cps_n, cps_p=cps_p, pad_x=pad_x)

    def _logo(self):
        if not hasattr(self, '_logo_img'):
            self._logo_img = None
            if self.ctx.logo and os.path.isfile(self.ctx.logo):
                self._logo_img = ImageReader(self.ctx.logo)
        return self._logo_img

    def dessiner_entete_complet(self, cv):
        c, t = self.ctx, self.t
        g = self._geo_entete_complet()
        y_haut = PH - 8 * mm
        y_c = y_haut - g['h_tete'] / 2.0
        cv.saveState()
        # cartouche
        xc, hl, w_th, w_td = g['xc'], g['hl'], g['w_th'], g['w_td']
        yc_top = y_c + g['h_cart'] / 2.0 - .125 * mm
        cv.setLineWidth(.25 * mm)
        cv.setStrokeColor(couleur('#9A9A9A'))
        lignes = [(t('projet'), c.projet), (t('date'), c.date), (t('reseaux'), None)]
        for k, (lib, val) in enumerate(lignes):
            yy = yc_top - (k + 1) * hl
            cv.setFillColor(couleur('#EFEFEF'))
            cv.rect(xc, yy, w_th, hl, stroke=1, fill=1)
            cv.rect(xc + w_th, yy, w_td, hl, stroke=1, fill=0)
            base = yy + hl / 2.0 - 7.5 * rl.HAUT_CAPITALE / 2.0
            cv.setFillColor(couleur('#555555'))
            cv.setFont(POLICE['n'], 7.5)
            cv.drawString(xc + g['pad_x'], base, rl.txt(lib))
            if val is not None:
                cps = g['cps_p'] if k == 0 else 7.5
                s = val
                while k == 0 and len(s) > 4 and rl.largeur(s, cps, 'b') > w_td - 2 * g['pad_x']:
                    s = s[:-2] + '…'
                cv.setFillColor(couleur(ANTH))
                cv.setFont(POLICE['b'], cps)
                cv.drawString(xc + w_th + g['pad_x'], base, rl.txt(s))
            else:
                xx = xc + w_th + g['pad_x']
                for R in c.present:
                    _dessiner_tag(cv, xx, base, R, c.coul(R))
                    xx += _l_tag(R) + 1 * mm
        # logo
        logo = self._logo()
        if logo:
            cv.drawImage(logo, MX, y_c - 6.5 * mm, g['lw'], 13 * mm, mask='auto')
        cv.setStrokeColor(couleur('#BDBDBD'))
        cv.setLineWidth(.3 * mm)
        cv.line(g['xt'] + .15 * mm, y_haut, g['xt'] + .15 * mm, y_haut - g['h_tete'])
        # bloc titre (centré verticalement)
        x = g['x_txt']
        y = y_c + g['h_titre'] / 2.0
        b = y - (7 * 1.15 - 1.117 * 7) / 2.0 - .905 * 7
        kick = t('kicker').upper()
        cv.setFillColor(couleur('#6A6A6A'))
        cv.setFont(POLICE['n'], 7)
        cv.drawString(x, b, rl.txt(kick), charSpace=.4 * mm)
        if c.fictif:
            cv.setFillColor(couleur('#8A8A8A'))
            cv.setFont(POLICE['i'], 6.4)
            cv.drawString(x + rl.largeur(kick, 7, 'n', .4 * mm) + 2 * mm, b, rl.txt(t('demo')))
        y -= 7 * 1.15 + .6 * mm
        b = y - (17 * 1.15 - 1.117 * 17) / 2.0 - .905 * 17
        cv.setFillColor(couleur(ANTH))
        cv.setFont(POLICE['b'], 17)
        cv.drawString(x, b, rl.txt(t('titre')), charSpace=.1 * mm)
        y -= 17 * 1.15 + .4 * mm
        b = y - (9.5 * 1.15 - 1.117 * 9.5) / 2.0 - .905 * 9.5
        cv.setFillColor(couleur('#333333'))
        cv.setFont(POLICE['n'], 9.5)
        cv.drawString(x, b, rl.txt(t('projet') + ' '))
        if g['projet_lignes'] == 1:
            cv.setFont(POLICE['b'], 9.5)
            cv.drawString(x + rl.largeur(t('projet') + ' ', 9.5), b, rl.txt(c.projet))
        else:
            b -= 9.5 * 1.15
            cv.setFont(POLICE['b'], g['cps_n'])
            cv.drawString(x, b, rl.txt(c.projet))
        rl.dessiner_regle(cv, MX, self.haut1, LARG, None)
        cv.restoreState()

    def dessiner_entete_reduit(self, cv, coul):
        c, t = self.ctx, self.t
        meta1 = [(t('projet') + ' ', 'n'), (c.projet, 'b'), (' · ' + c.date, 'n')]
        rl.dessiner_entete_reduit(cv, PW, PH, self.ctx.logo if self._logo() else None, t('titre'), meta1,
                                  t('demo') if c.fictif else '', regle=coul)

    def dessiner_pied(self, cv, num, total, premiere):
        c, t = self.ctx, self.t
        x0, x1 = MX, PW - MX
        bas = 6.5 * mm
        hl = 7.4 * 1.15
        y_filet = bas + hl + 1.5 * mm
        cv.saveState()
        cv.setFillColor(couleur(ANTH))
        cv.rect(x0, y_filet, x1 - x0, .25 * mm, stroke=0, fill=1)

        def base(cps):
            return bas + (hl - 1.149 * cps) / 2.0 + .228 * cps
        ind = t('pied_ind').upper()
        suf = t('pied_txt') + ('' if premiere else t('pied_av'))
        cv.setFont(POLICE['b'], 6.5)
        cv.drawString(x0, base(6.5), rl.txt(ind), charSpace=.2 * mm)
        wl = rl.largeur(ind, 6.5, 'b', .2 * mm)
        cv.setFillColor(couleur('#444444'))
        cv.setFont(POLICE['n'], 6.5)
        cv.drawString(x0 + wl, base(6.5), rl.txt(suf))
        wl += rl.largeur(suf, 6.5)
        pg = t('page', n=num, t=total)
        wr = rl.largeur(pg, 7.4, 'b')
        cv.setFillColor(couleur(ANTH))
        cv.setFont(POLICE['b'], 7.4)
        cv.drawRightString(x1, base(7.4), rl.txt(pg))
        segs = [(t('pied_centre', projet=c.projet, date=c.date) + (' · ' if c.fictif else ''), 'n', '#444444')]
        if c.fictif:
            segs.append((t('demo'), 'i', '#8A8A8A'))
        wc = sum(rl.largeur(s, 6.5, st) for s, st, _c in segs)
        dispo = x1 - x0 - wl - wr - 8 * mm
        if wc > dispo:
            ell = '…'
            reste = dispo - rl.largeur(ell, 6.5)
            out = []
            for s, st, col in segs:
                if reste <= 0:
                    break
                ws = rl.largeur(s, 6.5, st)
                if ws <= reste:
                    out.append((s, st, col))
                    reste -= ws
                else:
                    k = len(s)
                    while k > 0 and rl.largeur(s[:k], 6.5, st) > reste:
                        k -= 1
                    out.append((s[:k].rstrip() + ell, st, col))
                    reste = 0
            segs = out
            xc = x0 + wl + 4 * mm
        else:
            xc = x0 + wl + (x1 - x0 - wl - wr - wc) / 2.0
        for s, st, col in segs:
            cv.setFillColor(couleur(col))
            cv.setFont(POLICE[st], 6.5)
            cv.drawString(xc, base(6.5), rl.txt(s))
            xc += rl.largeur(s, 6.5, st)
        cv.restoreState()

    # ================================================================== ASSEMBLAGE
    def construire(self):
        self.page1()
        self.section4_page2()
        for i, R in enumerate(self.ctx.present):
            self.reseau(R, 5 + i)

    def ecrire(self, chemin):
        c = self.ctx
        cv = rl_canvas.Canvas(chemin, pagesize=(PW, PH))
        cv.setTitle('%s — %s' % (c.projet, self.t('titre')))
        cv.setAuthor('CanaPlan')
        cv.setCreator('CanaPlan')
        total = len(self.m.pages)
        for num, p in enumerate(self.m.pages, start=1):
            if p.genre == 'p1':
                self.dessiner_entete_complet(cv)
                haut = self.haut1
            else:
                self.dessiner_entete_reduit(cv, p.coul)
                haut = self.hautn
            self.dessiner_pied(cv, num, total, p.genre == 'p1')
            for b, y in p.objets:
                b.f.wrap(b.w or LARG, 100000)
                b.f.drawOn(cv, MX + b.x, haut - y - b.h)
            cv.showPage()
        cv.save()
        return total


# =====================================================================================
# TABLEAUX
# =====================================================================================
class _TableT(object):
    """Tableau au gabarit table.t (récapitulatif, détail par élément) : bandeau de groupes,
    titres verticaux, colonnes de décomposition teintées, lignes de catégorie / sous-total / total."""
    NB_ENTETE = 2

    def __init__(self, rapport, cols, hv, coul, teinte, largeur, corps):
        self.rp, self.ctx = rapport, rapport.ctx
        self.cols, self.hv, self.coul, self.teinte, self.corps = cols, hv, coul, teinte, corps
        self.col_w = rl.largeurs_points(cols, largeur)

    def _entetes(self):
        cols = self.cols
        grp, ent, cmds = [], [], []
        i = 0
        while i < len(cols):
            j = i
            while j + 1 < len(cols) and cols[j + 1].get('g') == cols[i].get('g'):
                j += 1
            gid = cols[i].get('g') or ''
            if gid:
                nom = self.rp.t('g_' + gid).upper()
                esp = 0 if gid in ('deblai', 'apport') else .2 * mm
                al = 'LEFT' if gid == 'ident' else 'CENTER'
                grp.append([rl.Ligne([rl.T(nom, 'b', 6.3, '#FFFFFF', esp)], hauteur=6.3 * 1.15, align=al)])
                cmds.append(('BACKGROUND', (i, 0), (j, 0), couleur(FOND_GROUPE.get(gid, rl.FOND_GROUPE_DEFAUT))))
                cmds.append(('ALIGN', (i, 0), (j, 0), al))
                cmds += [('LEFTPADDING', (i, 0), (j, 0), .4 * mm), ('RIGHTPADDING', (i, 0), (j, 0), .4 * mm)]
                if gid == 'ident':
                    cmds.append(('LEFTPADDING', (i, 0), (i, 0), 1 * mm))
            else:
                grp.append(rl.entete_horizontal(cols[i]['t'], None, 'l'))
                cmds += [('BACKGROUND', (i, 0), (j, 0), couleur('#EDEDED')), ('VALIGN', (i, 0), (j, 0), 'BOTTOM'),
                         ('LEFTPADDING', (i, 0), (j, 0), .9 * mm)]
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
                fh = self.teinte[0] if n == 3 else rl.FOND_DC[n][0]
                ct = '#FFFFFF' if n == 5 else ANTH
                cu = '#DDDDDD' if n == 5 else '#555555'
                ent.append([rl.EnteteVerticale(c['t'], c.get('u'), hv, pastille=n, bandeau=n,
                                               coul_reseau=self.coul, coul_texte=ct, coul_unite=cu)])
                cmds += [('BACKGROUND', (k, 1), (k, 1), couleur(fh)),
                         ('LEFTPADDING', (k, 1), (k, 1), 0), ('RIGHTPADDING', (k, 1), (k, 1), 0),
                         ('TOPPADDING', (k, 1), (k, 1), 0), ('BOTTOMPADDING', (k, 1), (k, 1), 0)]
            elif c.get('vert'):
                ent.append([rl.EnteteVerticale(c['t'], c.get('u'), hv)])
                fh = rl.FOND_DEBLAI[0] if c.get('cls') == 'deb' else '#EDEDED'
                cmds += [('BACKGROUND', (k, 1), (k, 1), couleur(fh)),
                         ('LEFTPADDING', (k, 1), (k, 1), 0), ('RIGHTPADDING', (k, 1), (k, 1), 0),
                         ('TOPPADDING', (k, 1), (k, 1), 0), ('BOTTOMPADDING', (k, 1), (k, 1), 0)]
            else:
                ent.append(rl.entete_horizontal(c['t'], c.get('u'), 'l' if c.get('a') == 'l' else 'c'))
                fh = rl.FOND_DEBLAI[0] if c.get('cls') == 'deb' else '#EDEDED'
                cmds.append(('BACKGROUND', (k, 1), (k, 1), couleur(fh)))
        cmds += [('VALIGN', (0, 1), (-1, 1), 'BOTTOM'),
                 ('FONT', (0, 0), (-1, 0), POLICE['b'], 6.3, 6.3 * 1.15),
                 ('TOPPADDING', (0, 0), (-1, 0), .7 * mm), ('BOTTOMPADDING', (0, 0), (-1, 0), .7 * mm),
                 ('VALIGN', (0, 0), (-1, 0), 'MIDDLE')]
        return [grp, ent], cmds

    def ligne_categorie(self, libelle, complement=''):
        el = [rl.T(libelle.upper(), 'b', 6.8, self.coul, .2 * mm)]
        if complement:
            el.append(rl.T(' ' + complement, 'n', 6.8, '#555555'))
        return [rl.Ligne(el)]

    def _valeur(self, k, c, d):
        v = d.get(c['k'], _ABSENT)
        if v is _ABSENT:
            return ''
        if isinstance(v, (list, Flowable)):
            return v
        s = rl.txt((c.get('f') or self.ctx.fr)(v))
        if c.get('wrap') and s:
            w = self.col_w[k] - 1.8 * mm
            lignes = _couper_lignes(s, w, self.corps, 'n')
            if len(lignes) > 1:
                al = {'l': 0, 'c': 1}.get(c.get('a'), 2)
                return Paragraph('<br/>'.join(_echapper(x) for x in lignes),
                                 _style_para(self.corps, 'n', al, ANTH, 1.1))
        return s

    def fabriquer(self, lignes):
        cols, n = self.cols, len(self.cols)
        data, cmds_ent = self._entetes()
        cmds = [('LEFTPADDING', (0, 0), (-1, -1), .9 * mm), ('RIGHTPADDING', (0, 0), (-1, -1), .9 * mm),
                ('TOPPADDING', (0, 0), (-1, -1), .3 * mm), ('BOTTOMPADDING', (0, 0), (-1, -1), .3 * mm),
                ('FONT', (0, 0), (-1, -1), POLICE['n'], self.corps, self.corps * INTERLIGNE)]
        cmds += list(cmds_ent)
        R = len(data)
        corps = self.corps
        cmds += [('TEXTCOLOR', (0, 2), (-1, -1), couleur(ANTH)),
                 ('GRID', (0, 0), (-1, -1), .2 * mm, couleur(GRILLE)),
                 ('LEFTPADDING', (0, 2), (-1, -1), .9 * mm), ('RIGHTPADDING', (0, 2), (-1, -1), .9 * mm),
                 ('TOPPADDING', (0, 2), (-1, -1), .4 * mm), ('BOTTOMPADDING', (0, 2), (-1, -1), .4 * mm),
                 ('VALIGN', (0, 2), (-1, -1), 'MIDDLE')]
        for k, c in enumerate(cols):
            al = {'l': 'LEFT', 'c': 'CENTER'}.get(c.get('a'), 'RIGHT')
            cmds.append(('ALIGN', (k, 2), (k, -1), al))
        for ln in lignes:
            r = R
            ty = ln['type']
            d = ln.get('d', {})
            if ty == 'cat':
                data.append(ln['lib'] + [''] * (n - 1))
                cmds += [('SPAN', (0, r), (-1, r)), ('BACKGROUND', (0, r), (-1, r), colors.white),
                         ('ALIGN', (0, r), (-1, r), 'LEFT'),
                         ('FONT', (1, r), (-1, r), POLICE['n'], 1, 1),
                         ('LINEBEFORE', (0, r), (0, r), 1.2 * mm, couleur(self.coul or ANTH), 0),
                         ('TOPPADDING', (0, r), (-1, r), .9 * mm), ('BOTTOMPADDING', (0, r), (-1, r), .4 * mm),
                         ('LEFTPADDING', (0, r), (0, r), 1.1 * mm)]
            elif ty == 'abs':
                data.append([ln['lbl']] + ['—'] * (n - 1))
                cmds += [('TEXTCOLOR', (1, r), (-1, r), couleur('#A3A3A3')), ('ALIGN', (1, r), (-1, r), 'CENTER')]
            elif ty == 'el':
                data.append([self._valeur(k, c, d) for k, c in enumerate(cols)])
                for k, c in enumerate(cols):
                    if c.get('cls') == 'deb':
                        cmds += [('BACKGROUND', (k, r), (k, r), couleur(rl.FOND_DEBLAI[1])),
                                 ('FONT', (k, r), (k, r), POLICE['b'], corps, corps * INTERLIGNE)]
                    elif c.get('dc'):
                        fc = self.teinte[1] if c['dc'] == 3 else rl.FOND_DC[c['dc']][1]
                        cmds.append(('BACKGROUND', (k, r), (k, r), couleur(fc)))
                        if c['dc'] in (6, 'sb'):
                            cmds.append(('FONT', (k, r), (k, r), POLICE['b'], corps, corps * INTERLIGNE))
                    if c['k'] != 'pente' and self.ctx.neg(d.get(c['k'])):
                        cmds += [('TEXTCOLOR', (k, r), (k, r), couleur(ROUGE)),
                                 ('FONT', (k, r), (k, r), POLICE['b'], corps, corps * INTERLIGNE)]
            else:      # 'st' / 'tot'
                nf = 6
                if ln.get('lib') is not None:
                    row = [ln['lib']] + [''] * (nf - 1) + [self._valeur(k, c, d) for k, c in enumerate(cols)][nf:]
                    cmds += [('SPAN', (0, r), (nf - 1, r)), ('ALIGN', (0, r), (0, r), 'LEFT')]
                else:
                    row = [self._valeur(k, c, d) for k, c in enumerate(cols)]
                data.append(row)
                cmds += [('FONT', (0, r), (-1, r), POLICE['b'], corps, corps * INTERLIGNE)]
                if ty == 'st':
                    cmds += [('BACKGROUND', (0, r), (-1, r), couleur('#E4E4E4')),
                             ('LINEABOVE', (0, r), (-1, r), .45 * mm, couleur('#555555'))]
                    for k, c in enumerate(cols):
                        if c.get('cls') == 'deb':
                            cmds.append(('BACKGROUND', (k, r), (k, r), couleur('#D2D2D2')))
                        elif c.get('dc'):
                            fc = self.teinte[1] if c['dc'] == 3 else rl.FOND_DC[c['dc']][1]
                            cmds.append(('BACKGROUND', (k, r), (k, r), rl.assombrir(fc)))
                else:
                    cmds += [('BACKGROUND', (0, r), (-1, r), couleur(ANTH)),
                             ('TEXTCOLOR', (0, r), (-1, r), colors.white),
                             ('INNERGRID', (0, r), (-1, r), .2 * mm, couleur(ANTH)),
                             ('LINEABOVE', (0, r), (-1, r), .2 * mm, couleur(ANTH))]
                for k, c in enumerate(cols):
                    if c['k'] != 'pente' and self.ctx.neg(d.get(c['k'])):
                        cmds.append(('TEXTCOLOR', (k, r), (k, r), couleur(ROUGE if ty == 'st' else ROUGE_NOIR)))
            R += 1
        t = Table(data, colWidths=self.col_w, hAlign='LEFT')
        t.setStyle(TableStyle(cmds))
        return t


class _TableOuv(object):
    """Tableau d'ouvrages d'une carte (table.t.ouv dans .card) : largeur automatique ; fixer(w)
    étire les colonnes au prorata de leur contenu (table-layout: auto)."""

    def __init__(self, entete, lignes, pied, coul):
        self.entete, self.lignes, self.pied, self.coul = entete, lignes, pied, coul
        nat = []
        for k, (titre, unite, _a) in enumerate(entete):
            w = max(rl.largeur(titre, 7, 'b'), rl.largeur(unite, 6.2) if unite else 0)
            for ln in lignes:
                s, st = ln[k]
                w = max(w, rl.largeur(s, 6.9, st))
            nat.append(w + 2 * mm + .2 * mm)
        if pied:
            w0 = rl.largeur(pied[0], 6.9, 'b') + 2.2 * mm
            if nat[0] + nat[1] < w0:
                nat[1] = w0 - nat[0]
            w1 = rl.largeur(pied[1], 6.9, 'b') + 2.2 * mm
            if nat[3] + nat[4] < w1:
                nat[4] = w1 - nat[3]
        self.nat = nat

    def largeur_naturelle(self):
        return sum(self.nat)

    def fixer(self, largeur):
        tot = sum(self.nat)
        ws = [w * largeur / tot for w in self.nat] if largeur > tot else list(self.nat)
        data = [[rl.entete_horizontal(ti, un, 'l' if al == 'l' else 'c') for ti, un, al in self.entete]]
        for ln in self.lignes:
            data.append([rl.txt(s) for s, _st in ln])
        cmds = [('FONT', (0, 0), (-1, -1), POLICE['n'], 6.9, LEAD_OUV),
                ('TEXTCOLOR', (0, 0), (-1, -1), couleur(ANTH)),
                ('GRID', (0, 0), (-1, -1), .2 * mm, couleur(GRILLE)),
                ('LEFTPADDING', (0, 0), (-1, -1), 1 * mm), ('RIGHTPADDING', (0, 0), (-1, -1), 1 * mm),
                ('TOPPADDING', (0, 0), (-1, -1), .45 * mm), ('BOTTOMPADDING', (0, 0), (-1, -1), .65 * mm),
                ('BACKGROUND', (0, 0), (-1, 0), couleur('#EDEDED')),
                ('VALIGN', (0, 0), (-1, 0), 'BOTTOM'), ('VALIGN', (0, 1), (-1, -1), 'MIDDLE'),
                ('LINEBELOW', (0, 0), (-1, 0), .5 * mm, couleur(self.coul)),
                ('FONT', (0, 1), (0, -1), POLICE['b'], 6.9, LEAD_OUV)]
        for k, (_ti, _un, al) in enumerate(self.entete):
            cmds.append(('ALIGN', (k, 1), (k, -1), 'LEFT' if al == 'l' else 'RIGHT'))
        for i in range(2, len(self.lignes) + 1, 2):
            cmds.append(('BACKGROUND', (0, i), (-1, i), couleur('#F7F7F7')))
        if self.pied:
            r = len(data)
            data.append([rl.txt(self.pied[0]), '', '', rl.txt(self.pied[1]), ''])
            cmds += [('SPAN', (0, r), (1, r)), ('SPAN', (3, r), (4, r)),
                     ('FONT', (0, r), (-1, r), POLICE['b'], 6.9, LEAD_OUV),
                     ('BACKGROUND', (0, r), (-1, r), couleur('#E4E4E4')),
                     ('ALIGN', (0, r), (-1, r), 'LEFT'),
                     ('LINEABOVE', (0, r), (-1, r), .45 * mm, couleur(ANTH))]
        tb = Table(data, colWidths=ws, hAlign='LEFT')
        tb.setStyle(TableStyle(cmds))
        return tb


# =====================================================================================
# POINT D'ENTRÉE
# =====================================================================================
def generer_rapport_cubature(donnees, chemin_pdf, logo=None, langue=None):
    """Écrit le PDF « Cubature — Remblai de tranchées » à partir du dictionnaire DONNEES.

    logo   : chemin du PNG du logo (défaut : icon/logo-full.png du plugin).
    langue : 'fr', 'en'… (défaut : langue courante de CanaPlan).
    Retourne {'pages': nombre de pages, 'avertissements': [textes de diagnostic]}.
    """
    rl.enregistrer_polices()
    if logo is None:
        logo = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'icon', 'logo-full.png')
    ctx = _Ctx(donnees or {}, langue or _langue_courante(), logo)
    rapport = _Rapport(ctx)
    rapport.construire()
    pages = rapport.ecrire(chemin_pdf)
    return {'pages': pages, 'avertissements': list(ctx.avert)}
