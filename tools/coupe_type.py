# tools/coupe_type.py
"""Coupe type d'un réseau, générée sans désigner de tronçon sur la carte.

L'outil Coupe transversale demande de tracer un axe : il produit la coupe
réelle à un endroit précis. Pour l'export groupé (dialogue Exporter), on a
besoin d'une coupe *représentative* du chantier, calculée sur les seules
statistiques du réseau :

* diamètre  → le plus fréquent parmi les conduites ;
* matériau  → le dominant parmi les conduites ;
* profondeur → la moyenne des (TN − fil d'eau) relevés sur les regards ;
* largeur   → celle de la configuration projet, comme partout ailleurs ;
              en mode « largeur automatique », celle du fascicule 70-I (EU/EP)
              ou 71 (AEP) pour ce diamètre et cette profondeur.

Le dessin lui-même est délégué à CoupeTransversaleDialog, qui sait déjà
mettre en page une liste de « crossings ». On l'instancie sans l'afficher,
puis on écrit la figure : aucune duplication du code de rendu.
"""
import os
from collections import Counter

from qgis.PyQt import sip
from . import i18n
from . import errlog
from .graph_utils import _to_float, QGIS_NULL


def _valeur_num(feat, champ):
    """Nombre d'un champ, ou None si le champ manque ou n'est pas numérique."""
    try:
        return _to_float(feat[champ])
    except KeyError:
        return None


def _valeur_texte(feat, champ):
    """Chaîne non vide d'un champ, ou '' si NULL / absent."""
    try:
        v = feat[champ]
    except KeyError:
        return ''
    if v is None or (QGIS_NULL is not None and v == QGIS_NULL):
        return ''
    return str(v).strip()


def _couche_vivante(couches, cle):
    """Couche utilisable, ou None si absente ou détruite côté C++."""
    couche = couches.get(cle) if couches else None
    if couche is None or sip.isdeleted(couche):
        return None
    return couche


def stats_reseau(couches, reseau, config):
    """Statistiques de la coupe type, ou None si les données sont trop pauvres.

    Renvoie un dict directement consommable comme « crossing » par
    CoupeTransversaleDialog, enrichi des effectifs ayant servi au calcul
    (nb_conduites / nb_regards) pour le compte rendu.
    """
    conduites = _couche_vivante(couches, 'conduite')
    regards   = _couche_vivante(couches, 'regard')
    if conduites is None or regards is None:
        return None

    # ── Diamètre le plus fréquent et matériau dominant ────────────────────
    diams = Counter()
    mats  = Counter()
    for feat in conduites.getFeatures():
        d = _valeur_num(feat, 'diametre')
        if d and d > 0:
            diams[round(d)] += 1
        mat = _valeur_texte(feat, 'materiau')
        if mat:
            mats[mat] += 1

    if not diams:
        return None

    diam_mm, nb_conduites = diams.most_common(1)[0]
    materiau = mats.most_common(1)[0][0] if mats else ''

    # ── TN moyen et profondeur moyenne, relevés sur les regards ───────────
    tns, profondeurs = [], []
    for feat in regards.getFeatures():
        tn = _valeur_num(feat, 'tn')
        fe = _valeur_num(feat, 'fe_radier')
        if tn is None:
            continue
        tns.append(tn)
        if fe is not None and tn - fe > 0:
            profondeurs.append(tn - fe)

    if not tns or not profondeurs:
        return None

    tn_moy   = sum(tns) / len(tns)
    prof_moy = sum(profondeurs) / len(profondeurs)

    # Mode auto (fascicule 70-I en EU/EP, 71 en AEP) : la coupe type est
    # dessinée pour le diamètre le plus fréquent et la profondeur moyenne ; la largeur se calcule pour ce
    # même couple (+ lit de pose, comme la profondeur de fouille du calcul de
    # cubature) pour que le dessin reste cohérent avec la coupe affichée.
    # La largeur dessinée est la largeur d'EXCAVATION (entre blindages + 2 x
    # épaisseur du blindage si tranchée blindée) ; le dessin n'a pas de blindage.
    from .calc_cubature import _largeur_tranchee, largeur_auto_actif
    largeur = _largeur_tranchee(config, reseau, 'conduite', diam_mm,
                                prof_moy + config.get('ep_lit_pose', 0.10),
                                materiau)

    return {
        'x':            0.0,
        'tn':           tn_moy,
        'fe':           tn_moy - prof_moy,
        'diam_m':       diam_mm / 1000.0,
        'materiau':     materiau,
        'reseau':       reseau,
        'width':        largeur,
        'largeur_auto': largeur_auto_actif(config, reseau),
        'nom_amont':    i18n.tr('exp_coupe_type', code=reseau),
        'nom_aval':     '',
        # Informations de compte rendu, ignorées par le dessin
        'diam_mm':      diam_mm,
        'profondeur':   prof_moy,
        'nb_conduites': nb_conduites,
        'nb_regards':   len(profondeurs),
    }


# ── Nouvelle planche (ReportLab, maquette coupes_types.html validée) ────────
# Réglage QgsSettings « CanaPlan/coupe_type_v2 » (défaut vrai) : le PDF A4
# paysage de la coupe type est la planche de tools/planche_coupe_type_pdf.py.
# PNG, A3 et portrait restent sur le rendu matplotlib ci-dessous, qui sert
# aussi de repli automatique si la planche échoue (message au journal).
CLE_COUPE_V2 = 'CanaPlan/coupe_type_v2'


def coupe_v2_active():
    """Vrai si la nouvelle planche coupe type est activée (défaut : oui)."""
    try:
        from qgis.core import QgsSettings
        return bool(QgsSettings().value(CLE_COUPE_V2, True, type=bool))
    except Exception as err:
        errlog.ignored(err, "coupe_type.coupe_v2_active")
        return True


def _profondeur_cubature(couches, config, reseau):
    """Profondeur de fouille moyenne (m, lit de pose COMPRIS) des conduites
    selon le calcul de cubature : moyenne des prof_moy des lignes « Conduite »
    PONDÉRÉE par la longueur 3D (même règle que le sous-total « Conduites » du
    nouveau rapport de cubature, rapport_donnees._moyenne_ponderee) ; moyenne
    simple si aucune longueur n'est positive. None si aucune profondeur."""
    try:
        from .calc_cubature import calculer_cubature_reseau
        lignes = calculer_cubature_reseau(couches, config, reseau)
        paires = [(float(r_['prof_moy']), float(r_.get('l3d') or 0.0)) for r_ in lignes
                  if r_.get('type') == 'Conduite' and r_.get('prof_moy') is not None]
        if not paires:
            return None
        poids = sum(p for _v, p in paires if p > 0)
        if poids > 0:
            return sum(v * p for v, p in paires if p > 0) / poids
        return sum(v for v, _p in paires) / len(paires)
    except Exception as err:
        errlog.ignored(err, "coupe_type._profondeur_cubature")
        return None


def _nom_projet():
    """Nom du projet CanaPlan (.bet), à défaut titre du projet QGIS."""
    nom = ''
    try:
        from .projet_bet import current_bet_name
        nom = current_bet_name()
    except Exception as err:
        errlog.ignored(err, "coupe_type._nom_projet:bet")
    if not nom:
        try:
            from qgis.core import QgsProject
            nom = QgsProject.instance().title() or QgsProject.instance().baseName()
        except Exception as err:
            errlog.ignored(err, "coupe_type._nom_projet:qgis")
    return nom or '—'


def donnees_planche(couches, config, reseau, stats):
    """Données PROJET / RESEAUX de la planche (mm réels entiers).

    Profondeur (décision utilisateur) : profondeur moyenne de la cubature
    (conduites, lit compris, pondérée L3D) si disponible ; sinon la source historique
    (moyenne TN − fil d'eau des regards de stats_reseau, + lit de pose).
    TN = TN moyen des regards (stats_reseau) ; TN et profondeur arrondis au
    centimètre ; fond = TN − profondeur ;
    fil d'eau (génératrice inférieure en AEP) = fond + lit de pose.
    La largeur est recalculée pour CETTE profondeur (classe du fascicule et
    seuil de blindage cohérents avec le dessin). Blindage dessiné seulement
    en largeur automatique et profondeur >= 1,30 m.
    Retourne (projet, reseau_planche, source) avec source 'cubature' ou 'regards'.
    """
    import datetime
    from .calc_cubature import (_largeur_tranchee, largeur_auto_actif,
                                ep_blindage_reseau, dext_aep)
    from . import planche_coupe_type_pdf as pl

    lang = pl._langue_courante()
    R = (reseau or '').upper()

    def mm_(v):
        return int(round(float(v) * 1000.0))

    def cm_(v):
        # TN et profondeur au centimètre : cotes cohérentes à 2 décimales
        return int(round(float(v) * 100.0)) * 10

    lit = mm_(config.get('ep_lit_pose', 0.10))
    tn = cm_(stats['tn'])
    prof_cub = _profondeur_cubature(couches, config, reseau)
    if prof_cub is not None and prof_cub > 0:
        prof, source = cm_(prof_cub), 'cubature'
    else:
        prof, source = cm_(stats['tn'] - stats['fe']) + lit, 'regards'
    fond = tn - prof
    diam = int(round(stats['diam_mm']))
    mat = stats.get('materiau') or ''
    auto = largeur_auto_actif(config, reseau) and R in ('EU', 'EP', 'AEP')
    largeur = _largeur_tranchee(config, reseau, 'conduite', diam, prof / 1000.0, mat)
    bl = mm_(ep_blindage_reseau(config, reseau)) if (auto and prof >= 1300) else 0
    dext = dext_aep(diam, mat) or diam
    ep_enr = mm_(config.get('ep_enrobage', 0.15))
    es = mm_(config.get('ep_chaussee_sup', 0.08)) if config.get('chaussee_sup', False) else 0
    gb = mm_(config.get('ep_chaussee_inf', 0.20)) if config.get('chaussee_inf', False) else 0

    sep = ',' if lang != 'en' else '.'
    noms = {}
    m_rem = str(config.get('materiau_remblai', '0/31.5') or '')
    if m_rem:
        noms[6] = '%s %s' % (pl.libelle('remblai_pref', lang), m_rem.replace('.', sep))
    m_ci = str(config.get('materiau_chaussee_inf', 'GB (Grave bitume)') or '')
    if m_ci and not m_ci.upper().startswith('GB'):
        noms[4] = m_ci[m_ci.find('(') + 1:m_ci.rfind(')')] if '(' in m_ci and ')' in m_ci else m_ci
    m_cs = str(config.get('materiau_chaussee_sup', 'Enrobé') or '')
    if m_cs and m_cs != 'Enrobé':
        noms[5] = m_cs
    for cle, cfg_cle in (('enr', 'materiau_enrobage'), ('lit', 'materiau_lit_pose')):
        m_ = str(config.get(cfg_cle, 'Sable') or '')
        if m_ and m_.lower() != 'sable':
            noms[cle] = m_

    if auto:
        fasc = pl.libelle('fasc_71' if R == 'AEP' else 'fasc_70', lang)
    else:
        fasc = pl.libelle('fasc_saisie', lang)
    pre = 'gi' if R == 'AEP' else 'fe'
    rz = {
        'code': R, 'lib': pl.libelle('lib_' + R, lang) if R in ('EU', 'EP', 'AEP') else R,
        'coul': pl.COUL_RESEAU.get(R, '#1E1E1E'),
        'mat': mat, 'd': diam, 'L': mm_(largeur),
        'tn': tn, 'fond': fond, 'fe': fond + lit,
        'feCourt': pl.libelle(pre + '_court', lang), 'feLong': pl.libelle(pre + '_long', lang),
        'fasc': fasc,
        'ep': {'es': es, 'gb': gb, 'enr': int(round(dext)) + ep_enr, 'lit': lit},
        'fictif': False, 'bl': bl, 'enrSup': ep_enr, 'noms': noms,
    }
    if int(round(dext)) != diam:
        rz['dext'] = int(round(dext))
    if not auto:
        rz['blMotif'] = 'saisie'
    projet = {'nom': _nom_projet(), 'date': datetime.date.today().strftime('%d/%m/%Y'),
              'echelle': 5, 'indice': 'A', 'echelleCommune': False}
    return projet, rz, source


def _exporter_planche_v2(couches, config, reseau, stats, path):
    """Écrit la nouvelle planche ; lève une exception en cas d'échec."""
    from .planche_coupe_type_pdf import generer_planche_coupe_type
    projet, rz, source = donnees_planche(couches, config, reseau, stats)
    bilan = generer_planche_coupe_type(projet, [rz], path)
    # Informations de compte rendu (ignorées par le dessin matplotlib)
    stats['planche_v2'] = True
    stats['source_profondeur'] = source
    stats['profondeur_planche'] = (rz['tn'] - rz['fond']) / 1000.0
    stats['echelle_planche'] = bilan[0]['echelle'] if bilan else None


def exporter_coupe_type(couches, config, reseau, out_dir,
                        fmt='pdf', paper='a4_paysage', parent=None):
    """Écrit la coupe type du réseau dans out_dir.

    Retourne (chemin, stats) en cas de succès, (None, None) si le réseau
    ne fournit pas de quoi construire une coupe.

    PDF A4 paysage : nouvelle planche (planche_coupe_type_pdf) si le réglage
    CanaPlan/coupe_type_v2 est vrai (défaut) ; en cas d'exception, repli
    automatique sur le rendu matplotlib ci-dessous, inchangé.
    """
    stats = stats_reseau(couches, reseau, config)
    if stats is None:
        return None, None

    ext_v2 = 'png' if (fmt or 'pdf').lower() == 'png' else 'pdf'
    if ext_v2 == 'pdf' and paper == 'a4_paysage' and coupe_v2_active():
        path_v2 = os.path.join(out_dir, f"coupe_type_{reseau}.pdf")
        try:
            _exporter_planche_v2(couches, config, reseau, stats, path_v2)
            return path_v2, stats
        except Exception as err:
            try:
                import traceback
                from qgis.core import QgsMessageLog, Qgis
                QgsMessageLog.logMessage(
                    f"Coupe type {reseau} : nouvelle planche impossible "
                    f"({type(err).__name__}: {err}) — ancien rendu utilisé.\n"
                    f"{traceback.format_exc()}",
                    "CanaPlan", Qgis.MessageLevel.Warning)
            except Exception as err_log:
                errlog.ignored(err_log, "coupe_type.exporter_coupe_type:journal")

    from ..gui.coupe_transversale_dialog import (
        CoupeTransversaleDialog, PAPER_SIZES,
    )

    # Le dialogue dessine dès sa construction ; il n'est jamais affiché.
    dlg = CoupeTransversaleDialog([stats], config, parent, cut_line_pts=None)
    try:
        index = dlg.fmt_combo.findData(paper)
        if index >= 0 and index != dlg.fmt_combo.currentIndex():
            dlg.fmt_combo.setCurrentIndex(index)   # déclenche _refresh()

        ext  = 'png' if fmt.lower() == 'png' else 'pdf'
        path = os.path.join(out_dir, f"coupe_type_{reseau}.{ext}")

        w_mm, h_mm = PAPER_SIZES[dlg.fmt_combo.currentData()]
        old_size = dlg.figure.get_size_inches()
        dlg.figure.set_size_inches(w_mm / 25.4, h_mm / 25.4)
        dlg.figure.savefig(path, format=ext,
                           dpi=300 if ext == 'png' else 150,
                           bbox_inches=None)
        dlg.figure.set_size_inches(*old_size)
    finally:
        dlg.deleteLater()

    return path, stats
