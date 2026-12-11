# gui/etiquette_affichage_dialog.py

from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QGridLayout,
    QGroupBox, QCheckBox, QDialogButtonBox, QLabel,
    QPushButton, QTabWidget, QWidget,
)
from qgis.PyQt.QtGui import QFont, QColor
from qgis.PyQt.QtCore import Qt

from ..tools import i18n

_ROLES   = ('regard', 'tabouret', 'conduite', 'branchement')
# Visibilité : les quatre couches + la famille « Piquages » (EU/EP), qui n'est
# pas une couche mais une règle d'étiquette du branchement.
_ROLES_VIS = _ROLES + ('piquage',)
_RESEAUX = ('EU', 'EP', 'AEP')

# Clés i18n, traduites à l'affichage
_ROLE_LABELS = {
    'regard':      'qc_regards',
    'tabouret':    'qc_tabourets',
    'conduite':    'qc_conduites',
    'branchement': 'qc_branchements',
    'piquage':     'ea_piquages',
}

# Champs disponibles par rôle : (clé, libellé affiché)
ROLE_FIELDS_AVAIL = {
    'regard': [
        ('type',       'col_type'),     # AEP seulement : classe de l'ouvrage
        ('nom',        'col_nom'),
        ('tn',         'col_tn'),
        ('fe_radier',  'col_fe_radier'),
        ('profondeur', 'col_profondeur'),
    ],
    'tabouret': [
        ('type',       'col_type'),     # AEP seulement : type de compteur
        ('nom',        'col_nom'),
        ('tn',         'col_tn'),
        ('fe_entree',  'col_fe_entree'),
        ('profondeur', 'col_profondeur'),
    ],
    'conduite': [
        ('materiau',  'col_materiau'),
        ('diametre',  'col_diametre'),
        ('longueur',  'col_longueur'),
        ('pente',     'col_pente'),
    ],
    'branchement': [
        ('materiau',    'col_materiau'),
        ('diametre',    'col_diametre'),
        ('longueur',    'col_longueur'),
        ('pente',       'col_pente'),
        ('cote_piquage','col_cote_piquage'),
    ],
    # EU/EP seulement : numéro P01 et, en option, la cote de piquage
    'piquage': [
        ('numero',       'col_piquage_num'),
        ('cote_piquage', 'col_cote_piquage'),
    ],
}

# Préférences par défaut : tout visible, tous les champs
DEFAULT_FIELDS = {
    role: {f: True for f, _ in fields}
    for role, fields in ROLE_FIELDS_AVAIL.items()
}
# La cote est déjà sur l'étiquette du branchement : le piquage n'affiche que
# son numéro tant qu'on ne la demande pas.
DEFAULT_FIELDS['piquage']['cote_piquage'] = False
DEFAULT_VISIBILITY = {
    reseau: {role: True for role in _ROLES_VIS}
    for reseau in _RESEAUX
}


def prefs_from_dict(d):
    """Reconstruit des prefs complètes depuis un dict partiel (compatibilité)."""
    # Ancien format : {reseau: {role: bool}} → migrer vers nouveau format
    if d and 'EU' in d and isinstance(d.get('EU'), dict) and 'visibility' not in d:
        visibility = {r: dict(d.get(r, {})) for r in _RESEAUX}
        for r in _RESEAUX:
            for role in _ROLES_VIS:
                visibility[r].setdefault(role, True)
        return {'visibility': visibility, 'fields': _copy_default_fields()}

    prefs = {
        'visibility': {r: {role: True for role in _ROLES_VIS} for r in _RESEAUX},
        'fields':     _copy_default_fields(),
        'robinets':   True,
        'regards_compteur': True,
    }
    if not d:
        return prefs
    if 'robinets' in d:
        prefs['robinets'] = bool(d['robinets'])
    if 'regards_compteur' in d:
        prefs['regards_compteur'] = bool(d['regards_compteur'])

    # Une préférence absente n'est pas une erreur : réseau ajouté après coup
    # (AEP dans un projet d'assainissement), champ apparu dans une version
    # récente. Le défaut s'applique, sans trace dans le journal.
    vis = d.get('visibility') or {}
    for reseau in _RESEAUX:
        par_role = vis.get(reseau) if isinstance(vis, dict) else None
        if not isinstance(par_role, dict):
            continue
        for role in _ROLES_VIS:
            if role in par_role:
                prefs['visibility'][reseau][role] = bool(par_role[role])

    flds = d.get('fields') or {}
    for role, avail in ROLE_FIELDS_AVAIL.items():
        par_champ = flds.get(role) if isinstance(flds, dict) else None
        if not isinstance(par_champ, dict):
            continue
        for f, _ in avail:
            if f in par_champ:
                prefs['fields'][role][f] = bool(par_champ[f])

    return prefs


def _copy_default_fields():
    return {role: dict(fields) for role, fields in DEFAULT_FIELDS.items()}


class EtiquetteAffichageDialog(QDialog):

    def __init__(self, prefs=None, parent=None, reseaux=None):
        super().__init__(parent)
        # Lignes affichées : les réseaux présents dans le projet. Les autres
        # gardent leurs préférences telles quelles (voir get_prefs).
        self._reseaux = tuple(reseaux) if reseaux else ('EU', 'EP')
        self.setWindowTitle(i18n.tr('ea_titre'))
        self.setMinimumWidth(480)
        self._prefs = prefs_from_dict(prefs)
        self._vis_checks  = {}   # (reseau, role) → QCheckBox
        self._field_checks = {}  # (role, field)  → QCheckBox
        self._robinets_check = None   # colonne AEP « Robinets »
        self._build_ui()

    # ------------------------------------------------------------------ UI

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # ── Titre ────────────────────────────────────────────────────────
        title = QLabel(i18n.tr('ea_visibilite_contenu'))
        f = QFont(); f.setBold(True); f.setPointSize(10)
        title.setFont(f)
        layout.addWidget(title)

        # ── Section 1 : Visibilité ────────────────────────────────────────
        grp_vis = QGroupBox(i18n.tr('ea_visibilite_reseau'))
        grid = QGridLayout(grp_vis)
        grid.setSpacing(6)

        # En-têtes colonnes (EU / EP)
        if any(r != 'AEP' for r in self._reseaux):
            for col, role in enumerate(_ROLES_VIS):
                lbl = QLabel(i18n.tr(_ROLE_LABELS[role]))
                lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                f2 = QFont(); f2.setBold(True)
                lbl.setFont(f2)
                grid.addWidget(lbl, 0, col + 1)

        # Lignes EU / EP ; l'AEP a sa propre ligne d'en-têtes, à son vocabulaire :
        # Nœuds, Compteurs, Conduites, Branchements, Robinets. « Compteurs »
        # couvre toute la couche (regards compteurs et extrémités libres) :
        # une colonne « Regards » à part visait les vrais compteurs RC et
        # laissait la case « Compteurs » ne masquer que les extrémités libres.
        from ..tools.reseaux import hex_fonce
        f2 = QFont(); f2.setBold(True)
        row = 0
        for reseau in self._reseaux:
            row += 1
            color = hex_fonce(reseau)
            if reseau == 'AEP':
                cols = [('regard', 'aep_qc_noeuds'), ('tabouret', 'aep_qc_compteurs'),
                        ('conduite', 'qc_conduites'),
                        ('branchement', 'qc_branchements'), ('__robinets', 'ea_robinets')]
                for col, (_r, cle) in enumerate(cols):
                    lbl = QLabel(i18n.tr(cle))
                    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    lbl.setFont(f2)
                    lbl.setStyleSheet(f'color: {color}')
                    grid.addWidget(lbl, row, col + 1)
                row += 1
            else:
                cols = [(r, _ROLE_LABELS[r]) for r in _ROLES_VIS]
            lbl = QLabel(f"<b><font color='{color}'>■ {reseau}</font></b>")
            grid.addWidget(lbl, row, 0)
            for col, (role, cle) in enumerate(cols):
                cb = QCheckBox()
                if role == '__robinets':
                    cb.setChecked(self._prefs.get('robinets', True))
                    cb.setToolTip(i18n.tr('ea_robinets_tip'))
                    self._robinets_check = cb
                else:
                    cb.setChecked(self._prefs['visibility'][reseau][role])
                    cb.setToolTip(i18n.tr('ea_etiquettes_role', role=i18n.tr(cle), reseau=reseau))
                    self._vis_checks[(reseau, role)] = cb
                grid.addWidget(cb, row, col + 1, alignment=Qt.AlignmentFlag.AlignCenter)

        # Boutons rapides visibilité
        btn_row = QHBoxLayout()
        for cle, state in [('ea_tout_afficher', True),
                           ('ea_tout_masquer', False)]:
            btn = QPushButton(i18n.tr(cle))
            btn.clicked.connect(lambda _, s=state: self._set_all_vis(s))
            btn_row.addWidget(btn)
        btn_row.addStretch()
        vis_col = QVBoxLayout()
        vis_col.addWidget(grp_vis)
        vis_col.addLayout(btn_row)
        layout.addLayout(vis_col)

        # ── Section 2 : Contenu des étiquettes ───────────────────────────
        grp_fields = QGroupBox(i18n.tr('ea_infos_affichees'))
        tab_layout = QVBoxLayout(grp_fields)

        tabs = QTabWidget()
        for role in _ROLES_VIS:
            if role == 'piquage' and not any(r != 'AEP' for r in self._reseaux):
                continue    # AEP seul : le piquage est le robinet de branchement
            tab = QWidget()
            vbox = QVBoxLayout(tab)
            vbox.setSpacing(4)
            avail = ROLE_FIELDS_AVAIL[role]
            for field, cle_label in avail:
                cb = QCheckBox(i18n.tr(cle_label))
                cb.setChecked(self._prefs['fields'][role].get(field, True))
                self._field_checks[(role, field)] = cb
                vbox.addWidget(cb)
            vbox.addStretch()

            # Boutons rapides par onglet
            row2 = QHBoxLayout()
            for cle2, st2 in [('ea_tout', True), ('ea_aucun', False)]:
                b = QPushButton(i18n.tr(cle2))
                b.setFixedWidth(55)
                b.clicked.connect(lambda _, r=role, s=st2: self._set_role_fields(r, s))
                row2.addWidget(b)
            row2.addStretch()
            vbox.addLayout(row2)

            titre = i18n.tr(_ROLE_LABELS[role])
            if 'AEP' in self._reseaux and role in ('regard', 'tabouret'):
                # le même onglet règle les nœuds et les compteurs AEP
                aep = i18n.tr('aep_qc_noeuds' if role == 'regard' else 'aep_qc_compteurs')
                titre = aep if self._reseaux == ('AEP',) else f'{titre} / {aep}'
            tabs.addTab(tab, titre)

        tab_layout.addWidget(tabs)
        layout.addWidget(grp_fields)

        # ── Boutons OK / Annuler ──────────────────────────────────────────
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    # ------------------------------------------------------------------ slots

    def _set_all_vis(self, state):
        for cb in self._vis_checks.values():
            cb.setChecked(state)
        if self._robinets_check is not None:
            self._robinets_check.setChecked(state)

    def _set_role_fields(self, role, state):
        for (r, f), cb in self._field_checks.items():
            if r == role:
                cb.setChecked(state)

    # ------------------------------------------------------------------ résultat

    def get_prefs(self):
        visibility = {
            reseau: {
                role: (self._vis_checks[(reseau, role)].isChecked()
                       if (reseau, role) in self._vis_checks
                       else self._prefs['visibility'][reseau][role])
                for role in _ROLES_VIS
            }
            for reseau in _RESEAUX
        }
        return {
            'visibility': visibility,
            'fields': {
                role: {
                    field: (self._field_checks[(role, field)].isChecked()
                            if (role, field) in self._field_checks
                            else self._prefs['fields'][role].get(field, True))
                    for field, _ in ROLE_FIELDS_AVAIL[role]
                }
                for role in _ROLES_VIS
            },
            'robinets': (self._robinets_check.isChecked()
                         if self._robinets_check is not None
                         else self._prefs.get('robinets', True)),
            # Clé gardée pour les .bet : elle suit la case unique « Compteurs ».
            'regards_compteur': visibility['AEP']['tabouret'],
        }
