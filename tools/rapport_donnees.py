# -*- coding: utf-8 -*-
"""Données du rapport de cubature « C2 », sans Qt, ReportLab ni QGIS.

`construire_donnees(results, config, projet, date)` transforme les résultats
de cubature (liste de dicts de tools/calc_cubature.py `_make_result`, tels que
CubatureDialog les reçoit dans `self.results`) et la config de cubature
(`get_cubature_config()`) en un dict de même structure que `DONNEES` de la
maquette validée (donnees_fictives.js) :

    projet, date, fictif,
    reseaux.{EU,EP,AEP}.{libelle, couleur, conduites[], branchements[],
        st_conduites, st_branchements, total, ouvrages[], ouvrages_lib,
        ouvrages_branchement[], ouvrages_branchement_lib, lineaires[], coupe},
    total_projet, apports.{EU,EP,AEP,TOTAL}, parametres

Un réseau sans aucun résultat n'a de clé ni dans `reseaux` ni dans `apports`.
Toute valeur inconnue vaut None (jamais NaN) ; « — » est l'affaire du rendu.

Règles (décisions de l'utilisateur, 11/12/2026) :
- prof. moy. et largeur des sous-totaux / totaux : moyennes PONDÉRÉES par la
  longueur 3D ; prof. mini / maxi : min / max ;
- ouvrages : profondeur = la plus grande relevée sur les conduites qui s'y
  raccordent (comme CubatureDialog._synthese_data._profondeurs_noeuds), TN
  idem ; une profondeur recopiée de l'autre extrémité (err_debut / err_fin,
  fil d'eau absent) n'est pas retenue ; fil d'eau = cote réelle (fe_debut /
  fe_fin des résultats), jamais TN - prof (qui est le fond de fouille) ;
- branchements : `debut` = nom produit par CanaPlan (« C<id> » ou « libre ») ;
- type des ouvrages : champ `type` de la couche des regards (type_debut /
  type_fin des résultats), sinon « Regard » (EU/EP) ou « Appareil » (AEP).

Libellés en français, dans ce module (LIBELLES, TYPES_*), pour ne pas
toucher à i18n.py : la maquette s'appuie sur certaines de ces chaînes
(« Tronçons », « Regards (… », « Extrémités de branchement »…).
"""
import datetime as _dt
import json
import math
import re

RESEAUX = ('EU', 'EP', 'AEP')

# Couleurs du rapport (maquette C2), distinctes de reseaux.HEX_FONCE.
COULEURS = {'EU': '#E30613', 'EP': '#0033CC', 'AEP': '#00838F'}

LIBELLES = {
    'reseau': {'EU': 'Eaux usées', 'EP': 'Eaux pluviales',
               'AEP': 'Eau potable'},
    'troncons': 'Tronçons',
    'branchements': 'Branchements',
    'ouvrages_branchement': {'EU': 'Tabourets',
                             'EP': 'Extrémités de branchement',
                             'AEP': 'Compteurs'},
    'regards': 'Regards',
    'ouvrages': 'Ouvrages',
    'appareils': 'Appareils',
    'projet_defaut': 'Projet sans nom',
}

# Type par défaut quand le champ `type` manque (EU) ou est vide.
TYPE_DEFAUT = {'EU': 'Regard', 'EP': 'Regard', 'AEP': 'Appareil'}

# Codes stockés par CanaPlan (reseaux.EP_TYPES, AEP_NOEUD_TYPES,
# AEP_TERMINAL_TYPES) -> libellé singulier. Les sigles (PI, BI, RP…) restent
# invariables au pluriel ; les autres prennent un « s » (voir _pluriel).
TYPES_OUVRAGES = {
    # EP : regards et équipements
    'regard': 'Regard',
    'avaloir': 'Avaloir',
    'avaloir_selectif': 'Avaloir',
    'grille_avaloir': 'Grille',
    'grille_circulaire': 'Grille',
    'caniveau_grille': 'Grille',
    # AEP : nœuds
    'vanne': 'Vanne',
    'robinet_branchement': 'RB',
    'ventouse': 'Ventouse',
    'vidange': 'Vidange',
    'poteau_incendie': 'PI',
    'bouche_incendie': 'BI',
    'reducteur_pression': 'RP',
    'compteur': 'Compteur',
    'raccordement_existant': 'Raccordement',
    'te': 'Té',
    'reducteur_dn': 'Réduction',
    'coude': 'Coude',
    'bouchon': 'Bouchon',
    # AEP : terminaux
    'regard_compteur': 'Compteur',
    'extremite_libre': 'Extrémité',
}

# Pluriels irréguliers (mêmes que PLUR_O de la maquette).
_PLURIELS = {'Regard': 'Regards', 'Avaloir': 'Avaloirs', 'Grille': 'Grilles',
             'Tabouret': 'Tabourets', 'Vanne': 'Vannes',
             'Ventouse': 'Ventouses', 'Vidange': 'Vidanges',
             'Compteur': 'Compteurs', 'PI': 'PI', 'BI': 'BI'}

# Ordre d'énumération dans ouvrages_lib (même ordre que ORDRE_O de la maquette).
_ORDRE_TYPES = ('Regard', 'Avaloir', 'Grille', 'Vanne', 'PI', 'BI',
                'Ventouse', 'Vidange', 'Compteur')

# Clés de volume, dans l'ordre de la maquette.
_VOLUMES = ('surf', 'deblai', 'lit', 'enrobage', 'conduite', 'chinf',
            'chsup', 'remblai', 'sable')

# Clés de la maquette <- clés des résultats CanaPlan.
_CORRESPONDANCE = (
    ('l2d', 'l2d'), ('l3d', 'l3d'), ('pente', 'pente_pct'),
    ('pmin', 'prof_min'), ('pmax', 'prof_max'), ('pmoy', 'prof_moy'),
    ('larg', 'largeur'), ('surf', 'surface'), ('deblai', 'volume'),
    ('lit', 'vol_lit_pose'), ('enrobage', 'vol_enrobage'),
    ('conduite', 'vol_conduite'), ('chinf', 'vol_chaussee_inf'),
    ('chsup', 'vol_chaussee_sup'), ('remblai', 'vol_remblai'),
)

# Drapeaux d'anomalie recopiés tels quels sur chaque ligne (en plus de la
# maquette) : le rendu peut griser une ligne ou expliquer un remblai à 0.
_DRAPEAUX = ('err_debut', 'err_fin', 'err_diametre', 'err_tranchee_etroite')


# ------------------------------------------------------------------ outils


def _num(val):
    """Nombre fini (float) ou None : None, NaN, infini, texte -> None."""
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _r2(val):
    v = _num(val)
    return None if v is None else round(v + 0.0, 2)


def _texte(val):
    """Texte nettoyé, ou None si vide ou absent."""
    if val is None:
        return None
    s = str(val).strip()
    return s or None


def _diametre(val):
    """Diamètre en mm : entier s'il l'est (200 et non 200.0), sinon float."""
    v = _num(val)
    if v is None or v <= 0:
        return None
    return int(round(v)) if abs(v - round(v)) < 1e-6 else round(v, 1)


def _cle_naturelle(nom):
    """Tri naturel : REU2 avant REU10 (même clé que _listing_ouvrages)."""
    return [int(m) if m.isdigit() else m.lower()
            for m in re.split(r'(\d+)', str(nom))]


def _somme(valeurs, vide):
    """Somme des valeurs connues ; `vide` si la liste est vide, None si
    aucune valeur n'est connue (couche désactivée, diamètre absent…)."""
    vals = [v for v in (_num(x) for x in valeurs) if v is not None]
    if not vals:
        return vide
    return _r2(sum(vals))


def _moyenne_ponderee(lignes, cle):
    """Moyenne de `cle` pondérée par la longueur 3D, sur les lignes où la
    valeur est connue ; moyenne simple si aucune longueur n'est positive."""
    paires = [(_num(l.get(cle)), _num(l.get('l3d')) or 0.0) for l in lignes]
    paires = [(v, p) for v, p in paires if v is not None]
    if not paires:
        return None
    poids = sum(p for _v, p in paires if p > 0)
    if poids > 0:
        return _r2(sum(v * p for v, p in paires if p > 0) / poids)
    return _r2(sum(v for v, _p in paires) / len(paires))


def _pluriel(lib):
    """Pluriel d'un libellé de type (même règle que plurO de la maquette)."""
    if lib in _PLURIELS:
        return _PLURIELS[lib]
    if re.fullmatch(r'[A-Z0-9]+', lib) or lib[-1:] in ('s', 'x'):
        return lib
    return lib + 's'


def _libelle_type(code, reseau):
    code = _texte(code)
    if code is None:
        return TYPE_DEFAUT.get(reseau, 'Regard')
    if code in TYPES_OUVRAGES:
        return TYPES_OUVRAGES[code]
    return code[:1].upper() + code[1:].replace('_', ' ')


# ------------------------------------------------------------------ config


def _largeur_auto_actif(config, reseau):
    """Même règle que calc_cubature.largeur_auto_actif (recopiée : ce
    module-ci ne doit pas importer qgis)."""
    cle = 'largeur_auto_aep' if reseau == 'AEP' else 'largeur_auto_eu_ep'
    if config.get(cle) is not None:
        return bool(config[cle])
    return bool(config.get('largeur_auto', False))


def _ep_blindage_reseau(config, reseau):
    """Même règle que calc_cubature.ep_blindage_reseau."""
    cle = 'ep_blindage_aep' if reseau == 'AEP' else 'ep_blindage_eu_ep'
    val = config.get(cle)
    if val is None:
        val = config.get('ep_blindage', 0.10)
    return val


def _couche(config, cle_ep, defaut_ep, cle_mat, defaut_mat, drapeau=None):
    """{ep, materiau} d'une couche ({materiau} sans clé d'épaisseur) ; None
    si son drapeau de config est faux (chaussée désactivée)."""
    if drapeau is not None and not config.get(drapeau, False):
        return None
    couche = {}
    if cle_ep:
        couche['ep'] = _num(config.get(cle_ep, defaut_ep))
    couche['materiau'] = _texte(config.get(cle_mat, defaut_mat))
    return couche


def parametres_calcul(config):
    """Paramètres de calcul de la page 1, lus aux clés de get_cubature_config.

    {lit, enrobage, remblai, chaussee_inf, chaussee_sup, largeur, blindage}.
    chaussee_inf / chaussee_sup valent None quand la couche est désactivée.
    largeur.R = {mode: 'auto' | 'fixe', fascicule: '70-I' | '71' | None,
    blindage, conduite, branchement} ; blindage.R = épaisseur (m) en mode
    auto, None en largeur fixe (le blindage n'entre pas dans la largeur).
    En mode auto, conduite / branchement restent les largeurs saisies, qui
    servent de repli quand le fascicule ne donne rien (diamètre inconnu).
    """
    config = config or {}
    largeur, blindage = {}, {}
    defauts = {'EU': (0.80, 0.60), 'EP': (0.80, 0.60), 'AEP': (0.60, 0.40)}
    for R in RESEAUX:
        auto = _largeur_auto_actif(config, R)
        ep_bl = _num(_ep_blindage_reseau(config, R)) if auto else None
        d_cond, d_br = defauts[R]
        largeur[R] = {
            'mode': 'auto' if auto else 'fixe',
            'fascicule': ('71' if R == 'AEP' else '70-I') if auto else None,
            'blindage': ep_bl,
            'conduite': _num(config.get(f'largeur_conduite_{R.lower()}', d_cond)),
            'branchement': _num(config.get(f'largeur_branchement_{R.lower()}', d_br)),
        }
        blindage[R] = ep_bl
    return {
        'lit': _couche(config, 'ep_lit_pose', 0.10, 'materiau_lit_pose', 'Sable'),
        'enrobage': _couche(config, 'ep_enrobage', 0.15, 'materiau_enrobage', 'Sable'),
        'remblai': _couche(config, None, None, 'materiau_remblai', '0/31.5'),
        'chaussee_inf': _couche(config, 'ep_chaussee_inf', 0.20, 'materiau_chaussee_inf',
                                'GB (Grave bitume)', drapeau='chaussee_inf'),
        'chaussee_sup': _couche(config, 'ep_chaussee_sup', 0.08, 'materiau_chaussee_sup',
                                'Enrobé', drapeau='chaussee_sup'),
        'largeur': largeur,
        'blindage': blindage,
    }


# ------------------------------------------------------------------ lignes


def _ligne(r, reseau):
    """Une ligne du détail (conduite ou branchement), clés de la maquette."""
    lg = {
        'id': r.get('id'),
        'type': r.get('type'),
        'mat': _texte(r.get('materiau')),
        'd': _diametre(r.get('diametre')),
        'debut': _texte(r.get('nom_debut')),
        'fin': _texte(r.get('nom_fin')),
    }
    for cle, src in _CORRESPONDANCE:
        lg[cle] = _r2(r.get(src))
    for cle in ('l2d', 'l3d'):
        if lg[cle] is None:
            lg[cle] = 0.0
    if reseau == 'AEP':
        # Réseau sous pression : pente sans objet (maquette : « — » en AEP)
        lg['pente'] = None
    # Apport de sable = lit + enrobage (inconnu si l'un des deux l'est)
    lg['sable'] = (_r2(lg['lit'] + lg['enrobage'])
                   if lg['lit'] is not None and lg['enrobage'] is not None
                   else None)
    for cle in _DRAPEAUX:
        lg[cle] = bool(r.get(cle, False))
    return lg


def _agreger(lignes, config):
    """Sous-total / total : nb, sommes, prof. mini / maxi, prof. moy. et
    largeur pondérées par la longueur 3D."""
    vide = not lignes
    pmins = [v for v in (_num(l.get('pmin')) for l in lignes) if v is not None]
    pmaxs = [v for v in (_num(l.get('pmax')) for l in lignes) if v is not None]
    t = {
        'nb': len(lignes),
        'l2d': _somme((l.get('l2d') for l in lignes), 0.0) or 0.0,
        'l3d': _somme((l.get('l3d') for l in lignes), 0.0) or 0.0,
        'pmin': _r2(min(pmins)) if pmins else None,
        'pmax': _r2(max(pmaxs)) if pmaxs else None,
        'pmoy': _moyenne_ponderee(lignes, 'pmoy'),
        'larg': _moyenne_ponderee(lignes, 'larg'),
    }
    for cle in _VOLUMES:
        t[cle] = _somme((l.get(cle) for l in lignes), 0.0 if vide else None)
    # Couche de chaussée désactivée : « sans objet », même sur un groupe vide
    if not (config or {}).get('chaussee_inf', False):
        t['chinf'] = None
    if not (config or {}).get('chaussee_sup', False):
        t['chsup'] = None
    return t


def _apports(total):
    """Matériaux à approvisionner d'un réseau (m³) ; total = déblai -
    conduite quand aucune ligne n'a de remblai inconnu."""
    a = {'sable': total.get('sable'), 'gb': total.get('chinf'),
         'enrobe': total.get('chsup'), 'remblai': total.get('remblai')}
    a['total'] = _somme(a.values(), None)
    return a


def _lineaires(conduites, branchements):
    """Linéaires 3D par (matériau, Ø), tronçons puis branchements, triés
    comme _synthese_data (matériau, puis Ø décroissant)."""
    sortie = []
    for nature, lignes in ((LIBELLES['troncons'], conduites),
                           (LIBELLES['branchements'], branchements)):
        groupes = {}
        for l in lignes:
            g = groupes.setdefault((l['mat'], l['d']),
                                   {'nature': nature, 'mat': l['mat'],
                                    'd': l['d'], 'nb': 0, 'l': 0.0})
            g['nb'] += 1
            g['l'] += _num(l.get('l3d')) or 0.0
        for g in sorted(groupes.values(),
                        key=lambda g: ((g['mat'] or '').lower(), -(g['d'] or 0))):
            g['l'] = _r2(g['l'])
            sortie.append(g)
    return sortie


# ------------------------------------------------------------------ ouvrages


def _noeuds(results, avec_debut):
    """{nom: {tn, prof, fe, type}} des extrémités des résultats.

    Même règle que _profondeurs_noeuds : profondeur la plus grande relevée,
    TN qui l'accompagne (ou le premier TN connu). Une profondeur recopiée de
    l'autre extrémité (err_*) est ignorée. FE et type : première valeur
    connue (un même ouvrage a une seule cote et un seul type)."""
    noeuds = {}
    for r in results:
        paires = [(r.get('nom_fin'), r.get('tn_fin'), r.get('prof_fin'),
                   r.get('fe_fin'), r.get('type_fin'), r.get('err_fin'))]
        if avec_debut:
            paires.append((r.get('nom_debut'), r.get('tn_debut'),
                           r.get('prof_debut'), r.get('fe_debut'),
                           r.get('type_debut'), r.get('err_debut')))
        for nom, tn, prof, fe, typ, err in paires:
            nom = _texte(nom)
            if not nom:
                continue
            tn, fe = _num(tn), _num(fe)
            prof = None if err else _num(prof)
            n = noeuds.setdefault(nom, {'tn': None, 'prof': None,
                                        'fe': None, 'type': None})
            if n['prof'] is None or (prof is not None and prof > n['prof']):
                if prof is not None:
                    n['prof'] = prof
                    if tn is not None:
                        n['tn'] = tn
            if n['tn'] is None and tn is not None:
                n['tn'] = tn
            if n['fe'] is None and fe is not None:
                n['fe'] = fe
            if n['type'] is None and _texte(typ):
                n['type'] = _texte(typ)
    return noeuds


def _ouvrages(conduites_res, reseau):
    noeuds = _noeuds(conduites_res, avec_debut=True)
    return [{'nom': nom, 'type': _libelle_type(n['type'], reseau),
             'tn': _r2(n['tn']), 'prof': _r2(n['prof']), 'fe': _r2(n['fe'])}
            for nom, n in sorted(noeuds.items(),
                                 key=lambda kv: _cle_naturelle(kv[0]))]


def _ouvrages_branchement(branchements_res):
    # Le début d'un branchement est un piquage, pas un ouvrage : seule la fin
    noeuds = _noeuds(branchements_res, avec_debut=False)
    return [{'nom': nom, 'tn': _r2(n['tn']), 'prof': _r2(n['prof']),
             'fe': _r2(n['fe'])}
            for nom, n in sorted(noeuds.items(),
                                 key=lambda kv: _cle_naturelle(kv[0]))]


def _ouvrages_lib(ouvrages, reseau):
    """« Regards » ; EP avec équipements : « Ouvrages (regards, avaloirs,
    grilles) » ; AEP : « Appareils (vannes, PI, …) »."""
    types = []
    for o in ouvrages:
        if o['type'] not in types:
            types.append(o['type'])
    types.sort(key=lambda t: (_ORDRE_TYPES.index(t) if t in _ORDRE_TYPES
                              else len(_ORDRE_TYPES)))
    if reseau == 'AEP':
        tete = LIBELLES['appareils']
        # « Appareils (appareils, …) » : le type par défaut n'est pas détaillé
        types = [t for t in types if t != TYPE_DEFAUT['AEP']]
    elif not types or types == ['Regard']:
        return LIBELLES['regards']
    else:
        tete = LIBELLES['ouvrages']
    if not types:
        return tete
    liste = []
    for t in types:
        p = _pluriel(t)
        liste.append(p if re.fullmatch(r'[A-Z0-9]+', p) else p.lower())
    return f"{tete} ({', '.join(liste)})"


def _coupe(conduites, branchements, st, ouvrages):
    """Coupe représentative (non utilisée par C2, gardée pour la structure) :
    matériau / Ø du groupe le plus long, largeur et prof. moy. du groupe."""
    lignes = conduites or branchements
    groupes = {}
    for l in lignes:
        cle = (l['mat'], l['d'])
        groupes[cle] = groupes.get(cle, 0.0) + (_num(l.get('l3d')) or 0.0)
    mat, d = (max(groupes.items(), key=lambda kv: kv[1])[0]
              if groupes else (None, None))
    tns = [o['tn'] for o in ouvrages if o.get('tn') is not None]
    return {'mat': mat, 'd': d, 'larg': st.get('larg'), 'prof': st.get('pmoy'),
            'tn': _r2(sum(tns) / len(tns)) if tns else None}


# ------------------------------------------------------------------ assemblage


def _date_texte(date):
    if date is None:
        return _dt.date.today().strftime('%d/%m/%Y')
    if isinstance(date, (_dt.date, _dt.datetime)):
        return date.strftime('%d/%m/%Y')
    return str(date)


def construire_donnees(results, config, projet=None, date=None):
    """Résultats de cubature + config -> dict DONNEES de la maquette C2.

    results : liste de dicts de calc_cubature (clés 'type' = 'Conduite' /
        'Branchement', 'reseau' = 'EU' / 'EP' / 'AEP', …) ;
    config : dict de get_cubature_config() ;
    projet : nom affiché (défaut LIBELLES['projet_defaut']) ;
    date : datetime.date ou texte (défaut : aujourd'hui, jj/mm/aaaa).
    """
    config = config or {}
    results = [r for r in (results or []) if isinstance(r, dict)]
    donnees = {
        'projet': _texte(projet) or LIBELLES['projet_defaut'],
        'date': _date_texte(date),
        'fictif': False,
        'reseaux': {},
    }
    toutes = []
    for R in RESEAUX:
        res_R = [r for r in results if r.get('reseau') == R]
        if not res_R:
            continue
        c_res = [r for r in res_R if r.get('type') == 'Conduite']
        b_res = [r for r in res_R if r.get('type') == 'Branchement']
        conduites = [_ligne(r, R) for r in c_res]
        branchements = [_ligne(r, R) for r in b_res]
        toutes += conduites + branchements
        st_c = _agreger(conduites, config)
        st_b = _agreger(branchements, config)
        ouvrages = _ouvrages(c_res, R)
        donnees['reseaux'][R] = {
            'libelle': LIBELLES['reseau'][R],
            'couleur': COULEURS[R],
            'conduites': conduites,
            'branchements': branchements,
            'st_conduites': st_c,
            'st_branchements': st_b,
            'total': _agreger(conduites + branchements, config),
            'ouvrages': ouvrages,
            'ouvrages_lib': _ouvrages_lib(ouvrages, R),
            'ouvrages_branchement': _ouvrages_branchement(b_res),
            'ouvrages_branchement_lib': LIBELLES['ouvrages_branchement'][R],
            'lineaires': _lineaires(conduites, branchements),
            'coupe': _coupe(conduites, branchements, st_c, ouvrages),
        }
    donnees['total_projet'] = _agreger(toutes, config)
    apports = {R: _apports(r['total']) for R, r in donnees['reseaux'].items()}
    tot = {}
    for cle in ('sable', 'gb', 'enrobe', 'remblai', 'total'):
        tot[cle] = _somme((a[cle] for a in apports.values()),
                          0.0 if not apports else None)
    apports['TOTAL'] = tot
    donnees['apports'] = apports
    donnees['parametres'] = parametres_calcul(config)
    return donnees


def _propre(obj):
    """Copie sans NaN ni infini (-> None), pour un JSON valide."""
    if isinstance(obj, dict):
        return {str(k): _propre(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_propre(v) for v in obj]
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    return str(obj)


def exporter_js(donnees, chemin):
    """Écrit `const DONNEES = {…};` (JSON UTF-8) pour charger les vraies
    données dans la maquette HTML (proposition_C2.html?d=<nom>)."""
    texte = json.dumps(_propre(donnees), ensure_ascii=False, indent=1,
                       allow_nan=False)
    with open(chemin, 'w', encoding='utf-8', newline='\n') as f:
        f.write('// Données réelles CanaPlan (tools/rapport_donnees.py)\n')
        f.write('const DONNEES = ' + texte + ';\n')
    return chemin
