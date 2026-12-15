import os
from qgis.PyQt.QtCore import QObject, QSettings, Qt, QMetaType
from qgis.PyQt.QtGui import QIcon, QColor
from qgis.PyQt.QtWidgets import QAction, QActionGroup, QDialog, QMenu, QMessageBox
from qgis.core import (
    Qgis,
    QgsProject, QgsVectorLayer, QgsField, QgsWkbTypes,
    QgsSymbol, QgsSimpleLineSymbolLayer, QgsSimpleMarkerSymbolLayer,
    QgsSingleSymbolRenderer, QgsLayerTreeGroup,
    QgsProperty, QgsSymbolLayer,
)

from .tools import i18n
from .tools import errlog
from .tools import reseaux as R
from .tools.qt_exec import exec_dialog

SKETCHES_PREFIX = "CanaPlan/"

class ReseauAssainissementPlugin(QObject):
    def __init__(self, iface):
        super().__init__()
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.actions = []
        self.action_dict = {}
        self.tools = {}  # pour garder réf aux map tools
        self.provider = None  # fournisseur Processing (recettes publiées)

        # Translator (optionnel, désactivé pour l'instant)
        # self.translator = QTranslator()
        # locale = QSettings().value('locale/userLocale', 'fr_FR')[0:2]
        # self.translator.load(os.path.join(self.plugin_dir, 'i18n', f'reseau_{locale}.qm'))
        # QCoreApplication.installTranslator(self.translator)

    def initGui(self):
        """Création de la barre d'outils et des actions."""
        # Purge des GeoJSON temporaires (fonds WFS) des sessions précédentes
        try:
            from .tools.wfs_utils import purge_temp_dir
            purge_temp_dir()
        except Exception as _err:
            errlog.ignored(_err, "main.initGui:38")

        # Purge des dossiers %TEMP%/canaplan_* laisses par les sessions
        # precedentes : unload() ne peut pas les supprimer tant que le GPKG
        # extrait est encore ouvert par les couches du projet.
        try:
            from .tools.projet_bet import purge_stale_temp_dirs
            purge_stale_temp_dirs()
        except Exception as _err:
            errlog.ignored(_err, "main.initGui:purge_bet")

        # Publication des recettes dans la boite a outils Processing. C'est la
        # que QGIS — et tout agent qui l'interroge — cherche ce qui est
        # pilotable : sans entree `canaplan` au registre, le plugin passe pour
        # un outil a la souris. L'echec n'est pas fatal, la barre d'outils et
        # l'API restent entieres.
        try:
            from qgis.core import QgsApplication
            from .tools.processing_provider import CanaPlanProvider
            self.provider = CanaPlanProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)
        except Exception as _err:
            self.provider = None
            errlog.ignored(_err, "main.initGui:provider")

        # Groupe pour les outils de dessin (non exclusif pour permettre le toggle)
        self.tool_group = QActionGroup(self.iface.mainWindow())
        self.tool_group.setExclusive(False)

        # Actions
        self.action_dict['conduite_eu'] = self._add_action(
            "conduite_eu.svg",
            "Dessiner une conduite EU",
            self.run_conduite_eu,
            checkable=True
        )
        self.action_dict['conduite_ep'] = self._add_action(
            "conduite_ep.svg",
            "Dessiner une conduite EP",
            self.run_conduite_ep,
            checkable=True
        )
        self.action_dict['branchement_eu'] = self._add_action(
            "branchement_eu.svg",
            "Dessiner un branchement EU",
            self.run_branchement_eu,
            checkable=True
        )
        self.action_dict['branchement_ep'] = self._add_action(
            "branchement_ep.svg",
            "Dessiner un branchement EP",
            self.run_branchement_ep,
            checkable=True
        )
        # Réseau AEP (eau potable) : mêmes outils que EU/EP, plus la pose
        # d'appareils sur les nœuds.
        for cle, icone, libelle, cb in [
            ('conduite_aep',    "conduite_aep.svg",    "Dessiner une conduite AEP",       self.run_conduite_aep),
            ('branchement_aep', "branchement_aep.svg", "Dessiner un branchement AEP",     self.run_branchement_aep),
            ('appareil_aep',    "insert_regard.svg",   "Poser un appareil AEP",           self.run_appareil_aep),
            ('profil_aep',      "profil.svg",          "Profil en long AEP",              self.run_profil_aep),
            ('coupe_aep',       "profil.svg",          "Coupe transversale AEP",          self.run_coupe_aep),
            ('renommer_aep',    "renommer.svg",        "Renuméroter les appareils AEP",   self.run_renommer_aep),
        ]:
            self.action_dict[cle] = self._add_action(icone, libelle, cb, checkable=True)
        self.action_dict['renseignement'] = self._add_action(
            "renseignement.svg",
            "Renseigner un élément",
            self.run_renseignement,
            checkable=True
        )
        self.action_dict['insert_regard'] = self._add_action(
            "insert_regard.svg",
            "Insérer un regard sur conduite",
            self.run_insert_regard,
            checkable=True
        )
        self.action_dict['delete'] = self._add_action(
            "delete.svg",
            "Effacer un élément",
            self.run_delete,
            checkable=True
        )
        self.action_dict['move'] = self._add_action(
            "move.svg",
            "Déplacer un ouvrage",
            self.run_move,
            checkable=True
        )
        self.action_dict['copy_attributes'] = self._add_action(
            "copy_attrib.svg",
            "Copier les attributs",
            self.run_copy_attributes,
            checkable=True
        )
        self.action_dict['profil_eu'] = self._add_action(
            "profil.svg",
            "Profil en long EU",
            self.run_profil_eu,
            checkable=True
        )
        self.action_dict['coupe_eu'] = self._add_action(
            "profil.svg",
            "Coupe transversale EU",
            self.run_coupe_eu,
            checkable=True
        )
        self.action_dict['profil_ep'] = self._add_action(
            "profil.svg",
            "Profil en long EP",
            self.run_profil_ep,
            checkable=True
        )
        self.action_dict['coupe_ep'] = self._add_action(
            "profil.svg",
            "Coupe transversale EP",
            self.run_coupe_ep,
            checkable=True
        )
        self.action_dict['renommer_eu'] = self._add_action(
            "renommer.svg",
            "Renuméroter regards/tabourets EU",
            self.run_renommer_eu,
            checkable=True
        )
        self.action_dict['renommer_ep'] = self._add_action(
            "renommer.svg",
            "Renuméroter regards/tabourets EP",
            self.run_renommer_ep,
            checkable=True
        )
        self.action_dict['profil_groupe'] = self._add_action(
            "profil.svg",
            "Profil groupé EU + EP",
            self.run_profil_groupe,
            checkable=True
        )
        self.action_dict['croisements'] = self._add_action(
            "profil.svg",
            "Croisements entre réseaux",
            self.run_croisements,
            checkable=False
        )
        self.action_dict['coupe_transversale'] = self._add_action(
            "profil.svg",
            "Coupe transversale des tranchées",
            self.run_coupe_transversale,
            checkable=True
        )
        self.action_dict['cubature'] = self._add_action(
            "config.svg",
            "Cubature / Remblai tranchées",
            self.run_cubature,
            checkable=True
        )
        self.action_dict['coupe_tranchee_composee'] = self._add_action(
            "profil.svg",
            "Dessinateur – Coupe de tranchées composée",
            self.run_coupe_tranchee_composee,
            checkable=False
        )
        self.action_dict['creer_etiquettes'] = self._add_action(
            "etiquettes.svg",
            "Créer les étiquettes",
            self.creer_etiquettes,
            checkable=False
        )
        self.action_dict['afficher_etiquettes'] = self._add_action(
            "etiquettes_toggle.svg",
            "Afficher / Masquer les étiquettes",
            self.toggle_affichage_etiquettes,
            checkable=True
        )
        self.action_dict['taille_etiquettes'] = self._add_action(
            "etiquettes.svg",
            "Taille des étiquettes",
            self.run_taille_etiquettes,
            checkable=False
        )
        self.action_dict['forcer_etiquettes'] = self._add_action(
            "etiquettes_toggle.svg",
            "Forcer toutes les étiquettes visibles (décalage auto)",
            self.run_forcer_etiquettes,
            checkable=True
        )
        self.action_dict['affichage_etiquettes'] = self._add_action(
            "etiquettes.svg",
            "Gestion de l'affichage des étiquettes",
            self.run_affichage_etiquettes,
            checkable=False
        )
        self.action_dict['annotation'] = self._add_action(
            "etiquettes.svg",
            "Placer une annotation texte",
            self.run_annotation,
            checkable=True
        )
        for key, label, cb in [
            ('nouveau_projet_assistant', "Créer un projet avec l'assistant", self.run_nouveau_projet_assistant),
            ('fond_projet',            'Mise en place fond de projet',  self.run_fond_projet),
            ('enregistrer_projet_sous','Enregistrer sous',              self.run_enregistrer_projet_sous),
            ('ban_vecteur',            'BAN Adresses',        self.run_ban_vecteur),
            ('nom_voie',               'Noms de rue BD TOPO (emprise)', self.run_nom_voie),
        ]:
            self.action_dict[key] = self._add_action(
                "config.svg", label, cb, checkable=False)

        self.action_dict['pci_parcelles'] = self._add_action(
            "config.svg",
            "PCI Vecteur Parcelles",
            self.run_pci_parcelles,
            checkable=False
        )
        self.action_dict['pci_bati'] = self._add_action(
            "config.svg",
            "PCI Vecteur Bâti",
            self.run_pci_bati,
            checkable=False
        )
        self.action_dict['courbes_niveau'] = self._add_action(
            "config.svg",
            "Courbes de niveau (emprise)",
            self.run_courbes_niveau,
            checkable=False
        )
        self.action_dict['ortho_ign'] = self._add_action(
            "config.svg",
            "Ortho IGN (BD ORTHO nationale)",
            self.run_ortho_ign,
            checkable=False
        )
        self.action_dict['osm_desature'] = self._add_action(
            "config.svg",
            "OSM Desature",
            self.run_osm_desature,
            checkable=False
        )
        self.action_dict['opentopomap'] = self._add_action(
            "config.svg",
            "OpenTopoMap",
            self.run_opentopomap,
            checkable=False
        )
        # Fonds du monde : proposés quel que soit le territoire du projet.
        for key, label, cb in [
            ('monde_osm',      "OpenStreetMap (monde)",             self.run_monde_osm),
            ('monde_esri',     "Photo aérienne Esri (monde)",       self.run_monde_esri),
            ('monde_bati_osm', "Bâti OpenStreetMap (monde)",        self.run_monde_bati_osm),
        ]:
            self.action_dict[key] = self._add_action(
                "config.svg", label, cb, checkable=False)
        self.action_dict['enregistrer_projet'] = self._add_action(
            "config.svg",
            "Enregistrer le projet",
            self.run_enregistrer_projet,
            checkable=False
        )
        self.action_dict['projets_recents'] = self._add_action(
            "config.svg",
            "Projets récents…",
            self.run_projets_recents,
            checkable=False
        )
        self.action_dict['charger_projet'] = self._add_action(
            "config.svg",
            "Charger un projet",
            self.run_charger_projet,
            checkable=False
        )
        self.action_dict['imprimer'] = self._add_action(
            "config.svg",
            "Imprimer / Exporter PDF/DXF",
            self.run_imprimer,
            checkable=False
        )
        self.action_dict['import_dxf'] = self._add_action(
            "config.svg",
            "Importer DXF",
            self.run_import_dxf,
            checkable=False
        )
        self.action_dict['import_star_dt'] = self._add_action(
            "config.svg",
            "Importer Star-DT (GML)",
            self.run_import_star_dt,
            checkable=False
        )
        self.action_dict['export_stareau'] = self._add_action(
            "config.svg",
            "Exporter au format StaR-Eau",
            self.run_export_stareau,
            checkable=False
        )
        self.action_dict['transfert_canatopo'] = self._add_action(
            "config.svg",
            "Transfert CanaTopo",
            self.run_transfert_canatopo,
            checkable=False
        )

        self.action_dict['tableau_saisie'] = self._add_action(
            "config.svg",
            "Tableau de saisie - pente",
            self.show_tableau_saisie,
            checkable=False
        )

        self.action_dict['config'] = self._add_action(
            "config.svg",
            "Configurer les couches",
            self.show_config_dialog,
            checkable=False
        )

        self.action_dict['magic_box'] = self._add_action(
            "magic_box.svg",
            "Magic Box",
            self.run_magic_box,
            checkable=False
        )

        self.action_dict['schemaep'] = self._add_action(
            "insert_regard.svg",
            "SchemAEP",
            self.run_schemaep,
            checkable=False
        )

        # Ajouter aussi dans le menu, organisé par catégories (même
        # regroupement que le panneau latéral)
        self.menu = self.iface.pluginMenu().addMenu("CanaPlan")
        # Icone du plugin devant l'entree du menu Extensions : c'est ce que
        # l'utilisateur cherche des yeux quand il deroule la liste.
        self.menu.setIcon(
            QIcon(os.path.join(self.plugin_dir, "icon", "icon.png")))

        # Bascule affichage/masquage du panneau latéral : c'est la seule
        # interface du plugin, il faut pouvoir le rouvrir après fermeture.
        # L'action est créée après le panneau, en fin d'initGui.
        self.menu.addSeparator()

        menu_groups = [
            ('grp_projet', ['nouveau_projet_assistant', 'projets_recents', 'enregistrer_projet', 'enregistrer_projet_sous', 'charger_projet', 'import_dxf', 'import_star_dt']),
            ('grp_general', ['renseignement', 'tableau_saisie', 'insert_regard', 'move', 'copy_attributes', 'delete', 'config', 'magic_box']),
            ('grp_eu', ['conduite_eu', 'branchement_eu', 'profil_eu', 'coupe_eu', 'renommer_eu']),
            ('grp_ep', ['conduite_ep', 'branchement_ep', 'profil_ep', 'coupe_ep', 'renommer_ep']),
            ('grp_aep', ['conduite_aep', 'branchement_aep', 'appareil_aep', 'profil_aep', 'coupe_aep', 'renommer_aep', 'schemaep']),
            ('grp_etiquettes', ['creer_etiquettes', 'afficher_etiquettes', 'taille_etiquettes', 'forcer_etiquettes', 'affichage_etiquettes', 'annotation']),
            ('grp_sorties', ['imprimer', 'profil_groupe', 'croisements', 'coupe_transversale', 'cubature', 'coupe_tranchee_composee', 'export_stareau', 'transfert_canatopo']),
            ('grp_fond', ['fond_projet']),
        ]
        self.submenus = []
        # (sous-menu, clé i18n) : le titre est reposé à chaque changement de langue
        self._submenus_i18n = []
        # Sections France / International du menu Fond de plan, par clé i18n
        self._sous_menus_fond = {}
        for cle_titre, keys in menu_groups:
            submenu = self.menu.addMenu(i18n.tr(cle_titre))
            for key in keys:
                action = self.action_dict.get(key)
                if action is not None:
                    submenu.addAction(action)
            if cle_titre == 'grp_fond':
                for cle_section, cles_section in self._SECTIONS_FOND:
                    section = submenu.addMenu(i18n.tr(cle_section))
                    for key in cles_section:
                        action = self.action_dict.get(key)
                        if action is not None:
                            section.addAction(action)
                    self._sous_menus_fond[cle_section] = section
                    self._submenus_i18n.append((section, cle_section))
            self.submenus.append(submenu)
            self._submenus_i18n.append((submenu, cle_titre))

        # « À propos » est ajouté au menu après le sous-menu Langue, pour
        # rester la toute dernière entrée de la liste.
        self.action_dict['about'] = self._add_action(
            "config.svg",
            "À propos",
            self.show_about_dialog,
            checkable=False,
            add_to_toolbar=False,
            avertir=False,     # « À propos » porte lui-même l'avertissement
        )

        # Synchronise le bouton avec l'état actuel du moteur d'étiquettes
        from .gui.etiquettes import get_force_all_labels
        action_force = self.action_dict.get('forcer_etiquettes')
        if action_force is not None:
            action_force.blockSignals(True)
            action_force.setChecked(get_force_all_labels())
            action_force.blockSignals(False)

        # Panneau latéral
        from .gui.side_panel import SidePanel
        self.side_panel = SidePanel(self, self.iface.mainWindow())
        self.iface.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.side_panel)

        # Unique icône du plugin, dans la barre d'outils Extensions de QGIS :
        # elle allume et éteint le panneau latéral. toggleViewAction() est
        # déjà cochable et Qt la garde synchronisée avec l'état réel du dock,
        # y compris quand l'utilisateur ferme le panneau par sa croix.
        toggle_panel = self.side_panel.toggleViewAction()
        toggle_panel.setText(i18n.tr('toggle_panel'))
        toggle_panel.setIcon(
            QIcon(os.path.join(self.plugin_dir, "icon", "icon.png")))
        toggle_panel.setToolTip(i18n.tr('toggle_panel_tip'))
        self.action_dict['toggle_panel'] = toggle_panel
        self.menu.insertAction(self.menu.actions()[0], toggle_panel)
        self.iface.addToolBarIcon(toggle_panel)

        self._build_language_menu()

        self.menu.addSeparator()
        self.menu.addAction(self.action_dict['about'])

        i18n.signaux.langue_changee.connect(self._retranslate)
        # Le territoire est une propriété du projet : menus et panneau suivent
        # chaque ouverture, fermeture ou création de projet.
        QgsProject.instance().readProject.connect(self.appliquer_territoire)
        QgsProject.instance().cleared.connect(self.appliquer_territoire)
        QgsProject.instance().cleared.connect(self._schemaep_projet_ferme)
        # Transfert CanaTopo : le serveur ne survit pas au projet servi.
        QgsProject.instance().readProject.connect(self.fermer_transfert)
        QgsProject.instance().cleared.connect(self.fermer_transfert)
        self._retranslate()

    # --- Territoire (France / International) ---

    # Entrées qui n'existent qu'en France : services français (BAN, BD TOPO,
    # cadastre, orthophoto IGN, OSM de datagrandest) ou normes françaises
    # (StaR-Eau, Star-DT). Les fonds du monde (monde_*) restent visibles
    # partout : en France, ils s'ajoutent aux fonds français.
    _ACTIONS_FRANCE = ('import_star_dt', 'export_stareau', 'ban_vecteur',
                       'nom_voie', 'pci_parcelles', 'pci_bati', 'ortho_ign',
                       'osm_desature', 'opentopomap', 'courbes_niveau')

    # Sections du Fond de plan (menu et panneau) : (clé i18n, actions).
    _SECTIONS_FOND = (
        ('grp_fond_france', ['osm_desature', 'opentopomap', 'ortho_ign',
                             'pci_parcelles', 'pci_bati', 'ban_vecteur',
                             'nom_voie', 'courbes_niveau']),
        ('grp_fond_international', ['monde_osm', 'monde_esri',
                                    'monde_bati_osm']),
    )

    def appliquer_territoire(self, *_args):
        """Masque les entrées propres à la France hors du territoire France."""
        from .tools import territoire
        france = territoire.est_france()
        for cle in self._ACTIONS_FRANCE:
            action = self.action_dict.get(cle)
            if action is not None:
                action.setVisible(france)
        # Section France du Fond de plan : masquée entière plutôt que vide.
        section = getattr(self, '_sous_menus_fond', {}).get('grp_fond_france')
        if section is not None:
            section.menuAction().setVisible(france)
        panel = getattr(self, 'side_panel', None)
        if panel is not None:
            # Le fond de projet international compte 3 couches, pas 6.
            panel.appliquer_territoire(
                () if france else self._ACTIONS_FRANCE,
                {} if france else {'fond_projet': 'panel_fond_projet_int'})

    def _build_language_menu(self):
        """Sous-menu Langue : cases à cocher exclusives, 'auto' en tête."""
        self.menu_langue = QMenu(i18n.tr('langue'), self.menu)
        self.menu.addMenu(self.menu_langue)
        self._groupe_langue = QActionGroup(self.menu_langue)
        self._groupe_langue.setExclusive(True)
        self._actions_langue = []
        courante = i18n.preference()
        for code, _libelle in i18n.CHOIX:
            action = self.menu_langue.addAction(i18n.libelle_choix(code))
            action.setCheckable(True)
            action.setChecked(code == courante)
            self._groupe_langue.addAction(action)
            action.triggered.connect(
                lambda _checked=False, c=code: i18n.definir(c))
            self._actions_langue.append((action, code))

    def _retranslate(self, *_args):
        """Repose tous les libellés dans la langue courante.

        Appelé en fin d'initGui et à chaque changement de langue. Les clés
        i18n portent le même nom que les clés de action_dict ; une action sans
        traduction garde le libellé français écrit dans le code.
        """
        for cle, action in self.action_dict.items():
            if cle in i18n.TR:
                action.setText(i18n.tr(cle))
        self.action_dict['toggle_panel'].setToolTip(i18n.tr('toggle_panel_tip'))
        for submenu, cle_titre in self._submenus_i18n:
            submenu.setTitle(i18n.tr(cle_titre))
        self.menu_langue.setTitle(i18n.tr('langue'))
        for action, code in self._actions_langue:
            action.setText(i18n.libelle_choix(code))
            action.setChecked(code == i18n.preference())
        panel = getattr(self, 'side_panel', None)
        if panel is not None:
            panel.retranslate()
        # Après la retraduction, qui a reposé les libellés français.
        self.appliquer_territoire()

    def unload(self):
        """Supprime la barre d'outils, les actions et les rubber bands."""
        from qgis.PyQt import sip
        self._cleanup_tools()
        # Le fournisseur part en premier : laisse au registre, il garderait des
        # algorithmes dont le module est sur le point d'etre recharge.
        if self.provider is not None:
            try:
                from qgis.core import QgsApplication
                QgsApplication.processingRegistry().removeProvider(self.provider)
            except Exception as _err:
                errlog.ignored(_err, "main.unload:provider")
            self.provider = None
        from .tools.projet_bet import cleanup_plugin_resources
        cleanup_plugin_resources(self)
        # Le dialogue StaR-Eau est non modal : il survivrait au rechargement
        # du plugin s'il n'etait pas ferme explicitement.
        dlg = getattr(self, '_stareau_dlg', None)
        if dlg is not None and not sip.isdeleted(dlg):
            dlg.close()
            dlg.deleteLater()
        self._stareau_dlg = None
        # Transfert CanaTopo : arrêter le serveur et fermer la fenêtre.
        for signal in (QgsProject.instance().readProject,
                       QgsProject.instance().cleared):
            try:
                signal.disconnect(self.fermer_transfert)
            except (TypeError, RuntimeError) as _err:
                errlog.ignored(_err, "main.unload:transfert")
        self.fermer_transfert()
        # SchemAEP : fenêtre et boîte de choix non modales, même raison
        try:
            QgsProject.instance().cleared.disconnect(self._schemaep_projet_ferme)
        except (TypeError, RuntimeError) as _err:
            errlog.ignored(_err, "main.unload:schemaep")
        from .gui.schemaep_choix_dialog import fermer as fermer_schemaep
        fermer_schemaep(self)
        try:
            i18n.signaux.langue_changee.disconnect(self._retranslate)
        except (TypeError, RuntimeError) as _err:
            errlog.ignored(_err, "main.unload:416")
        for signal in (QgsProject.instance().readProject,
                       QgsProject.instance().cleared):
            try:
                signal.disconnect(self.appliquer_territoire)
            except (TypeError, RuntimeError) as _err:
                errlog.ignored(_err, "main.unload:territoire")
        toggle_panel = self.action_dict.get('toggle_panel')
        if toggle_panel is not None:
            self.iface.removeToolBarIcon(toggle_panel)
        self.iface.removeDockWidget(self.side_panel)
        self.side_panel.deleteLater()
        for action in self.actions:
            self.iface.removePluginMenu("CanaPlan", action)
        self.actions.clear()
        # Suppression synchrone (sip.delete) pour éviter le warning de
        # widget dupliqué au rechargement : deleteLater() est asynchrone et
        # laisse l'ancien menu vivant quand le nouveau initGui s'exécute.
        try:
            if self.menu is not None and not sip.isdeleted(self.menu):
                sip.delete(self.menu)
        except Exception as _err:
            errlog.ignored(_err, "main.unload:432")
        self.menu = None

    def _cleanup_tools(self):
        """Nettoie tous les rubber bands des outils actifs."""
        # Copie : deactivate() peut retirer un outil de self.tools (Magic Box
        # actif au déchargement) et l'itération directe levait
        # « dictionary changed size during iteration ».
        for tool in list(self.tools.values()):
            if tool is not None:
                tool.deactivate()
        self.tools.clear()
        self.iface.mapCanvas().refresh()

    def _add_action(self, icon_name, text, callback, checkable=False,
                    add_to_toolbar=False, avertir=True):
        """Crée une action du plugin, référencée par le menu et le panneau.

        add_to_toolbar est conservé pour ne pas casser les appels existants :
        le plugin n'a plus de barre d'outils, le paramètre est sans effet.
        avertir : l'action passe d'abord par l'avertissement d'usage, affiché
        une seule fois (voir tools/avertissement.py).
        """
        icon_path = os.path.join(self.plugin_dir, "icon", icon_name)
        action = QAction(QIcon(icon_path), text, self.iface.mainWindow())
        action.setCheckable(checkable)
        if avertir:
            callback = self._avec_avertissement(action, callback)
        if checkable:
            action.toggled.connect(callback)
            self.tool_group.addAction(action)
        else:
            action.triggered.connect(callback)
        self.actions.append(action)
        return action

    def _avec_avertissement(self, action, callback):
        """Enveloppe `callback` : l'avertissement d'usage passe avant la
        première utilisation d'une fonction, puis plus jamais.

        Désactiver un outil (action cochable qu'on décoche) ne demande rien.
        Refusé, l'outil n'est pas lancé et son bouton se décoche.

        Le signal Qt transmet `checked` ; la fonction enveloppée ne reçoit que
        les arguments qu'elle accepte, comme lorsqu'elle était connectée
        directement.
        """
        import inspect
        try:
            params = inspect.signature(callback).parameters.values()
            if any(p.kind == p.VAR_POSITIONAL for p in params):
                maxi = None
            else:
                maxi = sum(1 for p in params
                           if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD))
        except (TypeError, ValueError):
            maxi = None

        def garde(*args):
            desactivation = action.isCheckable() and bool(args) and not args[0]
            if not desactivation:
                from .tools import avertissement
                if not avertissement.confirmer(self.iface.mainWindow()):
                    if action.isCheckable() and action.isChecked():
                        action.blockSignals(True)
                        action.setChecked(False)
                        action.blockSignals(False)
                    return None
            return callback(*(args if maxi is None else args[:maxi]))

        return garde

    def show_about_dialog(self):
        from .gui.about_dialog import AboutDialog
        dlg = AboutDialog(self.plugin_dir, self.iface.mainWindow())
        exec_dialog(dlg)

    # --- Définition des champs par type de couche ---

    LAYER_DEFINITIONS = {
        'conduite': {
            'geom': 'LineString',
            'fields': [
                ('diametre', QMetaType.Type.Double, 'Diamètre (mm)'),
                ('materiau', QMetaType.Type.QString, 'Matériau'),
                ('longueur', QMetaType.Type.Double, 'Longueur (m)'),
                ('pente', QMetaType.Type.Double, 'Pente (%)'),
            ],
        },
        'branchement': {
            'geom': 'LineString',
            'fields': [
                ('id_conduite',   QMetaType.Type.Int,    'ID conduite'),
                ('pk_debut',      QMetaType.Type.Double, 'PK piquage'),
                ('cote_piquage',  QMetaType.Type.Double, 'Cote piquage (m NGF)'),
                ('diametre',      QMetaType.Type.Double, 'Diamètre (mm)'),
                ('materiau',      QMetaType.Type.QString, 'Matériau'),
                ('longueur',      QMetaType.Type.Double, 'Longueur (m)'),
                ('pente',         QMetaType.Type.Double, 'Pente (%)'),
                ('sens',          QMetaType.Type.QString, 'Sens'),
            ],
        },
        'regard': {
            'geom': 'Point',
            'fields': [
                ('nom', QMetaType.Type.QString, 'Nom'),
                ('tn', QMetaType.Type.Double, 'TN (m)'),
                ('fe_radier', QMetaType.Type.Double, 'FE radier (m)'),
                ('diametre', QMetaType.Type.Double, 'Diamètre (mm)'),
                ('profondeur', QMetaType.Type.Double, 'Profondeur (m)'),
            ],
        },
        'tabouret': {
            'geom': 'Point',
            'fields': [
                ('nom', QMetaType.Type.QString, 'Nom'),
                ('tn', QMetaType.Type.Double, 'TN (m)'),
                ('fe_entree', QMetaType.Type.Double, 'FE entrée (m)'),
                ('diametre', QMetaType.Type.Double, 'Diamètre (mm)'),
                ('profondeur', QMetaType.Type.Double, 'Profondeur (m)'),
            ],
        },
    }

    # --- Accueil projet ---

    def _ensure_project_loaded(self):
        """Affiche le dialog d'accueil si aucun projet BET n'est actif."""
        from .tools.projet_bet import project_dir
        if project_dir():
            return
        from .tools.layer_keys import get_layer_id
        for reseau in R.RESEAUX:
            if get_layer_id('conduite', reseau):
                return
        from .gui.welcome_dialog import WelcomeDialog
        dlg = WelcomeDialog(self.iface.mainWindow())
        exec_dialog(dlg)
        choice = dlg.chosen()
        if choice == WelcomeDialog.NEW:
            self.run_nouveau_projet_assistant()
        elif choice == WelcomeDialog.OPEN:
            from .tools.projet_bet import load_projet
            load_projet(self, self.iface)

    # --- Dispatchers outils carte ---

    def _run_tool_single(self, checked, key, reseau, ToolClass, needs_iface=False):
        """Active un outil à réseau unique (EU ou EP)."""
        if not checked:
            self._deactivate_current()
            return
        self._ensure_project_loaded()
        couches = self._get_couches(reseau)
        if not couches:
            return
        canvas = self.iface.mapCanvas()
        tool = (ToolClass(canvas, self.iface, reseau, couches)
                if needs_iface else
                ToolClass(canvas, reseau=reseau, couches=couches))
        self._activate_tool(key, tool)

    def _run_tool_dual(self, checked, key, ToolClass, needs_iface=False):
        """Active un outil qui opère sur tous les réseaux à la fois (EU, EP,
        et AEP quand le projet en a un)."""
        if not checked:
            self._deactivate_current()
            return
        self._ensure_project_loaded()
        couches_eu = self._get_couches("EU")
        couches_ep = self._get_couches("EP")
        if not couches_eu or not couches_ep:
            return
        couches_aep = self._couches_si_presentes("AEP")
        canvas = self.iface.mapCanvas()
        tool = (ToolClass(canvas, self.iface, couches_eu, couches_ep,
                          couches_aep=couches_aep)
                if needs_iface else
                ToolClass(canvas, couches_eu=couches_eu, couches_ep=couches_ep,
                          couches_aep=couches_aep))
        self._activate_tool(key, tool)

    def reseaux_actifs(self):
        """Réseaux à traiter par les actions globales (étiquettes, export…).

        EU et EP sont toujours là : leurs couches se créent à la demande depuis
        la version 1.0. L'AEP ne compte que si ses couches existent déjà — sans
        quoi chaque projet d'assainissement verrait apparaître un groupe AEP
        vide au premier clic sur « Créer les étiquettes ».
        """
        actifs = list(R.GRAVITAIRES)
        if self._couches_si_presentes("AEP"):
            actifs.append("AEP")
        return actifs

    def _couches_si_presentes(self, reseau):
        """Couches du réseau si sa couche conduite existe dans le projet, sinon
        None — sans rien créer."""
        from .tools.layer_keys import get_layer_id
        layer_id = get_layer_id('conduite', reseau)
        if not layer_id or QgsProject.instance().mapLayer(layer_id) is None:
            return None
        return self._get_couches(reseau)

    # --- Résolution des couches (avec auto-création) ---

    def _get_couches(self, reseau):
        """Récupère les couches configurées pour le réseau donné (EU ou EP).
        Si une couche n'existe pas ou n'est pas configurée, elle est créée
        automatiquement comme couche mémoire et enregistrée dans la config.
        Retourne un dict {'conduite', 'branchement', 'regard', 'tabouret'}.
        """
        from .tools.layer_keys import get_layer_id, set_layer_id
        project = QgsProject.instance()
        couches = {}

        crees = []
        for role in ('conduite', 'branchement', 'regard', 'tabouret'):
            layer_id = get_layer_id(role, reseau)
            layer = project.mapLayer(layer_id) if layer_id else None

            if not layer:
                layer = self._create_layer(role, reseau)
                project.addMapLayer(layer, False)
                self._get_or_create_group(reseau).addLayer(layer)
                set_layer_id(role, reseau, layer.id())
                crees.append(role)
            else:
                self._ensure_fields(layer, role, reseau)

            couches[role] = layer

        if crees:
            # Regards et branchements au-dessus, conduites en dernier
            from .tools.ordre_couches import ranger_groupe
            ranger_groupe(reseau)
            # Projet déjà adossé à un GeoPackage : les nouvelles couches y vont
            # tout de suite, au lieu de rester en mémoire jusqu'à l'enregistrement.
            try:
                from .tools.projet_bet import rattacher_au_gpkg
                rattacher_au_gpkg({r: couches[r] for r in crees})
            except Exception as _err:
                errlog.ignored(_err, "main._get_couches:rattacher",
                               level=Qgis.MessageLevel.Warning)

        if R.est_aep(reseau):
            from .tools.style_aep import publier_variables
            publier_variables(couches)
        return couches

    def _get_or_create_group(self, reseau):
        """Retourne le groupe EU ou EP (le crée en tête de légende si absent)."""
        root = QgsProject.instance().layerTreeRoot()
        group = root.findGroup(reseau)
        if group is None:
            group = root.insertGroup(0, reseau)
        return group

    def _champs(self, role, reseau):
        """Champs d'une couche : définition commune + champs propres à l'AEP."""
        defn = self.LAYER_DEFINITIONS.get(role)
        if not defn:
            return []
        champs = list(defn['fields'])
        if role == 'branchement' and reseau in ('EU', 'EP'):
            # N° de piquage (P01…) : le piquage n'a pas d'objet, son numéro
            # vit sur le branchement. Ajouté aux couches existantes par
            # _ensure_fields. En AEP, le robinet de branchement en tient lieu.
            champs.append(('piquage', QMetaType.Type.QString, 'N° piquage'))
        if R.est_aep(reseau):
            for nom, type_nom, alias in R.CHAMPS_AEP.get(role, []):
                champs.append((nom, getattr(QMetaType.Type, type_nom), alias))
        elif reseau == 'EP':
            # Équipements EP (grille, avaloir…) : champ `type` du regard seul.
            for nom, type_nom, alias in R.CHAMPS_EP.get(role, []):
                champs.append((nom, getattr(QMetaType.Type, type_nom), alias))
        # Identifiant stable (tools/uid_objets.py), rempli et caché par _apply_style
        from .tools import uid_objets
        champs.append((uid_objets.CHAMP, QMetaType.Type.QString, uid_objets.ALIAS))
        return champs

    def _ensure_fields(self, layer, role, reseau=None):
        """Ajoute à la couche les champs manquants définis dans LAYER_DEFINITIONS."""
        champs = self._champs(role, reseau)
        if not champs:
            return
        existing = {f.name() for f in layer.fields()}
        to_add = []
        for field_name, field_type, alias in champs:
            if field_name not in existing:
                f = QgsField(field_name, field_type)
                f.setAlias(alias)
                to_add.append(f)
        if not to_add:
            return
        dp = layer.dataProvider()
        dp.addAttributes(to_add)
        layer.updateFields()

    # --- Couleurs par réseau (registre tools/reseaux.py) ---
    COLORS = {r: R.couleur(r) for r in R.RESEAUX}

    def _create_layer(self, role, reseau):
        """Crée une couche mémoire pour le rôle et le réseau donnés,
        avec la symbologie appropriée."""
        defn = self.LAYER_DEFINITIONS[role]
        # Les couches metier sont toujours dans un systeme projete, en metres :
        # celui du projet s'il l'est. Un projet QGIS neuf est en EPSG:4326 --
        # valide, donc l'ancien repli "si invalide" ne jouait pas, et les
        # couches recevaient des metres etiquetes en degres. Le repli depend
        # du territoire : Lambert 93 en France, zone UTM du chantier ailleurs.
        from .tools import territoire
        crs_str = territoire.crs_projet().authid()

        uri = f"{defn['geom']}?crs={crs_str}"
        name = f"{role}_{reseau}"
        layer = QgsVectorLayer(uri, name, "memory")

        dp = layer.dataProvider()
        fields = []
        for field_name, field_type, alias in self._champs(role, reseau):
            f = QgsField(field_name, field_type)
            f.setAlias(alias)
            fields.append(f)
        dp.addAttributes(fields)
        layer.updateFields()

        self._apply_style(layer, role, reseau)
        return layer

    def _apply_style(self, layer, role, reseau):
        """Applique la symbologie selon le role et le reseau."""
        color = self.COLORS[reseau]

        # Identifiant stable des objets : toutes les voies de création et de
        # chargement passent par ici, avant les retours anticipés ci-dessous.
        try:
            from .tools import uid_objets
            uid_objets.garantir(layer)
        except Exception as _err:
            errlog.ignored(_err, "main._apply_style:uid",
                           level=Qgis.MessageLevel.Warning)

        if role in ('regard', 'tabouret'):
            # Mode CAO du projet : symboles CanaTopo sur les points (les
            # conduites et branchements ne changent pas). Tout échec retombe
            # sur le rendu « projet » plus bas : un ouvrage ne disparaît jamais.
            from .tools import mode_affichage
            if mode_affichage.est_cao():
                try:
                    if (reseau == 'EP' and role == 'regard'
                            and layer.fields().indexOf('type') < 0):
                        self._ensure_fields(layer, role, reseau)
                    from .tools.style_cao import appliquer_style_cao
                    if appliquer_style_cao(layer, role, reseau, color):
                        layer.triggerRepaint()
                        return
                except Exception as _err:
                    errlog.ignored(_err, "main._apply_style:mode_cao",
                                   level=Qgis.MessageLevel.Warning)

        if reseau == 'EP' and role == 'regard':
            # Migration douce : une couche regard_EP d'un ancien .bet n'a pas
            # le champ `type` que les règles de rendu lisent. Toutes les voies
            # de chargement et de création passent par ici.
            if layer.fields().indexOf('type') < 0:
                try:
                    self._ensure_fields(layer, role, reseau)
                except Exception as _err:
                    errlog.ignored(_err, "main._apply_style:champ_type_ep",
                                   level=Qgis.MessageLevel.Warning)
            if layer.fields().indexOf('type') >= 0:
                from .tools.style_ep import appliquer_style_regard_ep
                appliquer_style_regard_ep(layer, color)
                return

        if R.est_aep(reseau) and role in ('regard', 'tabouret'):
            from .tools.style_aep import appliquer_style_aep
            appliquer_style_aep(layer, role, color)
            return

        if role in ('conduite', 'branchement'):
            # Epaisseur proportionnelle au diametre (mm -> m)
            symbol = QgsSymbol.defaultSymbol(QgsWkbTypes.GeometryType.LineGeometry)
            sl = QgsSimpleLineSymbolLayer(color)
            sl.setWidthUnit(Qgis.RenderUnit.MapUnits)
            sl.setDataDefinedProperty(
                QgsSymbolLayer.Property.PropertyStrokeWidth,
                QgsProperty.fromExpression('coalesce("diametre", 200) / 1000'))
            symbol.changeSymbolLayer(0, sl)

        elif role == 'regard':
            # Cercle de 1m de diametre en unites carte
            symbol = QgsSymbol.defaultSymbol(QgsWkbTypes.GeometryType.PointGeometry)
            ml = QgsSimpleMarkerSymbolLayer(Qgis.MarkerShape.Circle, 1.0)
            ml.setColor(color)
            ml.setStrokeColor(color)
            ml.setSizeUnit(Qgis.RenderUnit.MapUnits)
            symbol.changeSymbolLayer(0, ml)

        elif role == 'tabouret':
            # Carre de 0.4m x 0.4m en unites carte
            symbol = QgsSymbol.defaultSymbol(QgsWkbTypes.GeometryType.PointGeometry)
            ml = QgsSimpleMarkerSymbolLayer(Qgis.MarkerShape.Square, 0.4)
            ml.setColor(color)
            ml.setStrokeColor(color)
            ml.setSizeUnit(Qgis.RenderUnit.MapUnits)
            symbol.changeSymbolLayer(0, ml)

        else:
            return

        renderer = QgsSingleSymbolRenderer(symbol)
        layer.setRenderer(renderer)
        if role == 'branchement':
            # Petit cercle creux au départ des branchements non raccordés
            # (invisible pour les autres : activé par le champ `sens`).
            from .tools.branchement_libre import appliquer_marque
            appliquer_marque(layer, color)
        layer.triggerRepaint()

    # --- Méthodes pour les outils ---

    def _activate_tool(self, key, tool):
        """Active un outil en nettoyant l'ancien et décochant les autres boutons."""
        self._cleanup_tools()
        # Décocher tous les autres boutons sans déclencher leur signal
        sender = self.sender() if hasattr(self, 'sender') else None
        for action in self.tool_group.actions():
            if action is not sender and action.isChecked():
                action.blockSignals(True)
                action.setChecked(False)
                action.blockSignals(False)
        canvas = self.iface.mapCanvas()
        canvas.setMapTool(tool)
        self.tools[key] = tool

    def relancer_outil_actif(self):
        """Recrée l'outil coché sur les couches actuelles du projet.

        Appelé après l'enregistrement ou le chargement d'un .bet, qui
        remplacent les couches : l'outil en cours reste actif, sans que
        l'utilisateur ait à le décocher puis le recocher.
        """
        for action in self.tool_group.actions():
            if action.isChecked():
                action.toggled.emit(True)
                return

    def _deactivate_current(self):
        """Désactive l'outil courant et revient au mode navigation."""
        self._cleanup_tools()
        self.iface.mapCanvas().unsetMapTool(
            self.iface.mapCanvas().mapTool())

    def run_conduite_eu(self, checked):
        from .tools.draw_conduite_tool import DrawConduiteTool
        self._run_tool_single(checked, "conduite_eu", "EU", DrawConduiteTool)

    def run_conduite_ep(self, checked):
        from .tools.draw_conduite_tool import DrawConduiteTool
        self._run_tool_single(checked, "conduite_ep", "EP", DrawConduiteTool)

    def run_branchement_eu(self, checked):
        from .tools.draw_branchement_tool import DrawBranchementTool
        self._run_tool_single(checked, "branchement_eu", "EU", DrawBranchementTool)

    def run_branchement_ep(self, checked):
        from .tools.draw_branchement_tool import DrawBranchementTool
        self._run_tool_single(checked, "branchement_ep", "EP", DrawBranchementTool)

    def run_conduite_aep(self, checked):
        from .tools.draw_conduite_tool import DrawConduiteTool
        self._run_tool_single(checked, "conduite_aep", "AEP", DrawConduiteTool)

    def run_branchement_aep(self, checked):
        from .tools.draw_branchement_tool import DrawBranchementTool
        self._run_tool_single(checked, "branchement_aep", "AEP", DrawBranchementTool)

    def run_appareil_aep(self, checked):
        from .tools.appareil_aep_tool import AppareilAepTool
        self._run_tool_single(checked, "appareil_aep", "AEP", AppareilAepTool)

    def run_profil_aep(self, checked):
        from .tools.profil_tool import ProfilTool
        self._run_tool_single(checked, "profil_aep", "AEP", ProfilTool, needs_iface=True)

    def run_renommer_aep(self, checked):
        from .tools.renommer_tool import RenommerTool
        self._run_tool_single(checked, "renommer_aep", "AEP", RenommerTool, needs_iface=True)

    def run_coupe_aep(self, checked):
        from .tools.coupe_transversale_tool import CoupeTransversaleSingleTool
        self._run_tool_single(checked, "coupe_aep", "AEP", CoupeTransversaleSingleTool, needs_iface=True)

    def run_renseignement(self, checked):
        from .tools.renseignement_tool import RenseignementTool
        self._run_tool_dual(checked, "renseignement", RenseignementTool)

    def run_insert_regard(self, checked):
        from .tools.insert_regard_tool import InsertRegardTool
        self._run_tool_dual(checked, "insert_regard", InsertRegardTool)

    def run_delete(self, checked):
        from .tools.delete_tool import DeleteTool
        self._run_tool_dual(checked, "delete", DeleteTool)

    def run_move(self, checked):
        from .tools.move_tool import MoveTool
        self._run_tool_dual(checked, "move", MoveTool)

    def run_copy_attributes(self, checked):
        from .tools.copy_attributes_tool import CopyAttributesTool
        self._run_tool_dual(checked, "copy_attributes", CopyAttributesTool)

    def run_profil_eu(self, checked):
        from .tools.profil_tool import ProfilTool
        self._run_tool_single(checked, "profil_eu", "EU", ProfilTool, needs_iface=True)

    def run_profil_ep(self, checked):
        from .tools.profil_tool import ProfilTool
        self._run_tool_single(checked, "profil_ep", "EP", ProfilTool, needs_iface=True)

    def run_renommer_eu(self, checked):
        from .tools.renommer_tool import RenommerTool
        self._run_tool_single(checked, "renommer_eu", "EU", RenommerTool, needs_iface=True)

    def run_renommer_ep(self, checked):
        from .tools.renommer_tool import RenommerTool
        self._run_tool_single(checked, "renommer_ep", "EP", RenommerTool, needs_iface=True)

    def run_profil_groupe(self, checked):
        from .tools.profil_groupe_tool import ProfilGroupeTool
        self._run_tool_dual(checked, "profil_groupe", ProfilGroupeTool, needs_iface=True)

    def calculer_croisements(self, seuil=0.20, meme_reseau=False, tiers=False,
                             paroi=0.0, reseaux=None, carte=True):
        """Croisements entre réseaux (liste de dicts, voir tools/croisements).

        Seuls les réseaux dont les couches existent sont lus : `_get_couches`
        créerait sinon des couches vides, et un groupe AEP, au simple calcul.
        `carte` : remplace la couche mémoire « Croisements réseaux ».
        """
        from .tools import croisements as CX
        jeux = []
        for r in (reseaux or R.RESEAUX):
            couches = self._couches_si_presentes(r)
            if couches:
                jeux.append((r, couches))
        res = CX.calculer_croisements(
            jeux, seuil=seuil, meme_reseau=meme_reseau, epaisseur_paroi=paroi,
            tiers=CX.couches_tiers() if tiers else None)
        if carte:
            from .tools import territoire
            crs = jeux[0][1]['conduite'].crs() if jeux else territoire.crs_projet()
            CX.remplacer_couche(res, crs)
        return res

    def run_croisements(self):
        """Ouvre la fenêtre des croisements (tableau + couche carte)."""
        from .gui.croisements_dialog import CroisementsDialog
        ancien = getattr(self, '_croisements_dialog', None)
        if ancien is not None:
            try:
                ancien.close()
            except (RuntimeError, AttributeError) as _err:
                errlog.ignored(_err, "main.run_croisements: fermeture fenêtre précédente")
        dlg = CroisementsDialog(
            lambda seuil, meme, tiers, paroi:
                self.calculer_croisements(seuil, meme, tiers, paroi),
            self.iface.mapCanvas(), self.iface.mainWindow())
        self._croisements_dialog = dlg
        dlg.show()

    def run_coupe_transversale(self, checked):
        from .tools.coupe_transversale_tool import CoupeTransversaleTool
        self._run_tool_dual(checked, "coupe_transversale", CoupeTransversaleTool, needs_iface=True)

    def run_coupe_eu(self, checked):
        from .tools.coupe_transversale_tool import CoupeTransversaleSingleTool
        self._run_tool_single(checked, "coupe_eu", "EU", CoupeTransversaleSingleTool, needs_iface=True)

    def run_coupe_ep(self, checked):
        from .tools.coupe_transversale_tool import CoupeTransversaleSingleTool
        self._run_tool_single(checked, "coupe_ep", "EP", CoupeTransversaleSingleTool, needs_iface=True)

    def run_cubature(self, checked):
        key = 'cubature'
        if not checked:
            self._deactivate_current()
            return
        from .gui.cubature_dialog import CubatureOptionsDialog, CubatureDialog
        from .config_dialog import get_cubature_config
        from .tools.calc_cubature import calculer_cubature_reseau

        dlg = CubatureOptionsDialog(self.iface.mainWindow())
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            self.action_dict[key].setChecked(False)
            return
        opts = dlg.options()
        config = get_cubature_config()

        if opts['bfs'] or opts['axe']:
            # Seuls les réseaux déjà présents comptent : _get_couches crée des
            # couches vides à la demande, ce qui ajoutait des groupes EU et EP
            # fantômes à un projet AEP seul (et le test « not couches »
            # ne pouvait jamais échouer, il restait muet).
            couches_eu = self._couches_si_presentes("EU")
            couches_ep = self._couches_si_presentes("EP")
            couches_aep = self._couches_si_presentes("AEP")
            if not (couches_eu or couches_ep or couches_aep):
                self.action_dict[key].setChecked(False)
                from qgis.PyQt.QtWidgets import QMessageBox
                QMessageBox.information(
                    None, i18n.tr('msg_cubature_titre'),
                    i18n.tr('msg_cubature_aucun_reseau'))
                return
            from .tools.cubature_tool import CubatureTool
            tool = CubatureTool(self.iface.mapCanvas(), self.iface,
                                couches_eu, couches_ep, opts,
                                couches_aep=couches_aep)
            self._activate_tool(key, tool)
        else:
            # Calcul direct sans outil carte
            all_results = []
            reseaux = [(r, self._get_couches(r)) for r in self.reseaux_actifs()
                       if opts['perimetre'] in ('tout', r)]

            for reseau, couches in reseaux:
                if not couches:
                    continue
                results = calculer_cubature_reseau(couches, config, reseau)
                if not opts['conduites']:
                    results = [r for r in results if r.get('type') != 'Conduite']
                if not opts['branchements']:
                    results = [r for r in results if r.get('type') != 'Branchement']
                all_results.extend(results)

            if not all_results:
                self.action_dict[key].setChecked(False)
                from qgis.PyQt.QtWidgets import QMessageBox
                QMessageBox.information(
                    None, i18n.tr('msg_cubature_titre'),
                    i18n.tr('msg_aucun_element'))
                return

            # La fenêtre est un instantané : elle ne se recalcule pas tant
            # qu'elle est ouverte. On ferme donc celle du tour précédent,
            # sinon deux fenêtres coexistent et l'ancienne, périmée, reste
            # lisible — c'est elle qu'on croit voir « ne pas se mettre à
            # jour ». Même comportement que CubatureTool.
            ancien = getattr(self, '_cubature_dialog', None)
            if ancien is not None:
                try:
                    ancien.close()
                except (RuntimeError, AttributeError) as _err:
                    errlog.ignored(_err, "main.run_cubature: fermeture fenêtre précédente")

            dlg_result = CubatureDialog(all_results, config, self.iface.mainWindow())
            self._cubature_dialog = dlg_result
            dlg_result.show()
            self.action_dict[key].setChecked(False)

    def run_coupe_tranchee_composee(self):
        from .gui.coupe_tranchee_composee_dialog import CoupeTrancheeComposeeDialog
        dlg = CoupeTrancheeComposeeDialog(self.iface.mainWindow())
        dlg.show()

    def creer_etiquettes(self):
        """Configure le moteur d'étiquettes sur toutes les couches."""
        from .gui.etiquettes import apply_etiquettes, apply_label_size_all
        from .tools.calc_pentes import recalc_pentes
        from .tools.projet_bet import _read_label_size
        from qgis.PyQt.QtCore import QSettings

        # Mémorise la taille courante avant de tout recréer
        label_size = _read_label_size(QgsProject.instance(), QSettings())

        for reseau in self.reseaux_actifs():
            couches = self._get_couches(reseau)
            recalc_pentes(couches['conduite'], couches['regard'],
                          branchement_layer=couches['branchement'],
                          tabouret_layer=couches['tabouret'])
            for role in ("regard", "tabouret", "conduite", "branchement"):
                self._apply_style(couches[role], role, reseau)
                apply_etiquettes(couches[role], role, reseau)

        # Réapplique la taille mémorisée (et le seuil de dézoom qui va avec)
        if label_size:
            apply_label_size_all(self, label_size['unit'], label_size['value'],
                                 label_size.get('min_scale'))

        # Réapplique la gestion d'affichage (visibilité + champs)
        from .gui.etiquettes import apply_label_display_prefs, apply_label_fields
        from .gui.etiquette_affichage_dialog import prefs_from_dict
        stored = getattr(self, '_label_display_prefs', None)
        if stored:
            full = prefs_from_dict(stored)
            apply_label_display_prefs(self, full['visibility'],
                                      full.get('robinets'), full.get('regards_compteur'))
            if full.get('fields'):
                apply_label_fields(self, full['fields'])
        else:
            # Aucune préférence mémorisée : toutes les couches viennent d'être
            # rallumées, les filtres AEP du projet doivent suivre.
            from .gui.etiquettes import reinitialiser_filtres_aep
            reinitialiser_filtres_aep()

        toggle = self.action_dict.get('afficher_etiquettes')
        if toggle is not None:
            toggle.blockSignals(True)
            toggle.setChecked(True)
            toggle.blockSignals(False)

    def run_affichage_etiquettes(self):
        from .gui.etiquette_affichage_dialog import EtiquetteAffichageDialog, prefs_from_dict
        from .gui.etiquettes import (apply_label_display_prefs,
                                      apply_label_fields, get_label_display_prefs,
                                      get_etiquettes_robinets, get_etiquettes_regards_compteur)
        current_vis = get_label_display_prefs(self)
        # Récupère les prefs stockées en mémoire (fields) si disponibles
        stored = getattr(self, '_label_display_prefs', None) or {}
        prefs = prefs_from_dict(stored) if stored else prefs_from_dict({'visibility': current_vis})
        prefs['robinets'] = get_etiquettes_robinets()
        prefs['regards_compteur'] = get_etiquettes_regards_compteur()
        # Synchronise la visibilité courante réelle
        for reseau in self.reseaux_actifs():
            for role in ('regard', 'tabouret', 'conduite', 'branchement', 'piquage'):
                prefs['visibility'].setdefault(reseau, {})[role] = \
                    current_vis.get(reseau, {}).get(role, True)

        dlg = EtiquetteAffichageDialog(prefs=prefs, parent=self.iface.mainWindow(),
                                       reseaux=self.reseaux_actifs())
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            return
        new_prefs = dlg.get_prefs()
        self._label_display_prefs = new_prefs
        apply_label_display_prefs(self, new_prefs['visibility'],
                                  new_prefs['robinets'], new_prefs.get('regards_compteur'))
        apply_label_fields(self, new_prefs['fields'])
        self.iface.mapCanvas().refresh()

    def run_annotation(self, checked):
        if not checked:
            self._deactivate_current()
            return
        from .tools.annotation_tool import AnnotationTool
        tool = AnnotationTool(self.iface.mapCanvas(), self.iface)
        self._activate_tool("annotation", tool)

    def run_forcer_etiquettes(self, checked):
        from .gui.etiquettes import set_force_all_labels
        # plugin= : le forçage est posé couche par couche sur les seules
        # couches EU/EP, et non sur le moteur d'étiquettes du projet — sinon
        # les fonds BAN, noms de rue et PCI sont forcés eux aussi.
        set_force_all_labels(checked, self.iface.mapCanvas(), plugin=self)

    def run_taille_etiquettes(self):
        from .gui.etiquette_taille_dialog import EtiquetteTailleDialog
        from .gui.etiquettes import apply_label_size_all
        from qgis.PyQt.QtCore import QSettings
        from .gui.etiquettes import get_label_min_scale
        s          = QSettings()
        last_mode  = s.value("CanaPlan/label_size_mode",  "map_units")
        last_value = s.value("CanaPlan/label_size_value", None)
        if last_value is not None:
            try:
                last_value = float(last_value)
            except (ValueError, TypeError):
                last_value = None
        # Le seuil est lu sur les couches, pas dans QSettings : c'est une
        # propriété du projet ouvert, pas une préférence utilisateur.
        last_scale = get_label_min_scale(self)
        dlg = EtiquetteTailleDialog(last_mode, last_value, last_scale,
                                    parent=self.iface.mainWindow())
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            return
        mode, value, min_scale = dlg.get_result()
        s.setValue("CanaPlan/label_size_mode",  mode)
        s.setValue("CanaPlan/label_size_value", value)
        apply_label_size_all(self, mode, value, min_scale)

    def toggle_affichage_etiquettes(self, checked):
        """Affiche ou masque les etiquettes ; recalcule les pentes dans tous les cas."""
        from .tools.calc_pentes import recalc_pentes
        if checked:
            # Tout réafficher, compteurs, regards de comptage et robinets AEP
            # compris : leurs filtres de projet restaient sinon à 0.
            from .gui.etiquettes import reinitialiser_filtres_aep
            reinitialiser_filtres_aep()
        for reseau in self.reseaux_actifs():
            couches = self._get_couches(reseau)
            recalc_pentes(couches['conduite'], couches['regard'],
                          branchement_layer=couches['branchement'],
                          tabouret_layer=couches['tabouret'])
            from .gui.etiquettes import definir_visibilite, definir_visibilite_piquages
            for role in ("regard", "tabouret", "conduite", "branchement"):
                layer = couches[role]
                self._apply_style(layer, role, reseau)
                definir_visibilite(layer, role, checked)
            # Les piquages ont leur propre case : le bouton général les suit.
            if reseau in ('EU', 'EP'):
                definir_visibilite_piquages(reseau, checked)

    def run_fond_projet(self, options=None):
        """Ajoute le fond de projet (OSM, Ortho, BAN, Noms de rue, PCI).

        :param options: dict optionnel {'osm', 'ortho', 'ban', 'noms_voie',
            'pci_bati', 'pci_parcelles'} -> bool. Une clé absente vaut True
            (comportement historique du bouton unique : tout est chargé).
            Utilisé par l'assistant de création de projet pour ne charger
            qu'un sous-ensemble choisi par l'utilisateur.
        """
        from qgis.core import QgsRasterLayer, QgsLayerTreeLayer
        from qgis.PyQt.QtGui import QColor
        from .tools import territoire

        if not territoire.est_france():
            return self._fond_international(options)

        opt = options or {}
        def _wanted(key):
            return opt.get(key, True)

        project   = QgsProject.instance()
        tree_root = project.layerTreeRoot()
        canvas    = self.iface.mapCanvas()
        saved_extent = canvas.extent()

        project.setBackgroundColor(QColor(255, 255, 255))
        canvas.setCanvasColor(QColor(255, 255, 255))

        existing = {l.name() for l in project.mapLayers().values()}

        def add_bottom(layer):
            project.addMapLayer(layer, False)
            tree_root.insertChildNode(-1, QgsLayerTreeLayer(layer))

        # --- Rasters (immédiats, pas de téléchargement préalable) ---
        # Ordre final légende top→bottom :
        # EU/EP | BAN | Noms | Bâti | Parcelles | OSM | Ortho
        # Canvas gelé le temps de l'insertion : empêche
        # QgsLayerTreeMapCanvasBridge de recadrer sur l'étendue des rasters.
        canvas.freeze(True)
        try:
            osm_name = "OSM Desature"
            if _wanted('osm') and osm_name not in existing:
                lyr = QgsRasterLayer(
                    "crs=EPSG:2154&featureCount=10&format=image/png"
                    "&layers=faded&maxHeight=2048&maxWidth=2048"
                    "&styles=&url=https://osm.datagrandest.fr/mapcache",
                    osm_name, "wms")
                if lyr.isValid():
                    lyr.setOpacity(0.7)
                    lyr.setMaximumScale(1000)
                    lyr.setScaleBasedVisibility(True)
                    add_bottom(lyr)

            ortho_name = "Ortho IGN (BD ORTHO nationale)"
            if _wanted('ortho') and ortho_name not in existing:
                lyr = QgsRasterLayer(
                    "crs=EPSG:2154&featureCount=10&format=image/jpeg"
                    "&layers=ORTHOIMAGERY.ORTHOPHOTOS&maxHeight=2048&maxWidth=2048"
                    "&styles=&url=https://data.geopf.fr/wms-r/wms",
                    ortho_name, "wms")
                if lyr.isValid():
                    lyr.setOpacity(0.75)
                    lyr.setMinimumScale(2000)
                    lyr.setScaleBasedVisibility(True)
                    add_bottom(lyr)

            # Fond topographique (OpenTopoMap), à la demande seulement : le
            # bouton historique « tout charger » ne l'ajoute pas.
            topo_name = territoire.NOM_OPENTOPO
            if opt.get('topo', False) and topo_name not in existing:
                lyr = QgsRasterLayer(territoire.URI_OPENTOPO, topo_name, "wms")
                if lyr.isValid():
                    lyr.setOpacity(0.8)
                    add_bottom(lyr)
                else:
                    self.iface.messageBar().pushMessage(
                        i18n.tr('msg_fond_carte'),
                        i18n.tr('msg_wms_echec', nom=topo_name),
                        level=Qgis.MessageLevel.Warning, duration=6)
        finally:
            canvas.freeze(False)

        # --- Couches vecteur WFS (asynchrones) ---
        def _has_nom(f):
            p = f.get('properties', {})
            return bool(p.get('nom_voie_ban_gauche')
                        or p.get('nom_voie_ban_droite'))

        requests = []
        if _wanted('ban') and "BAN Adresses" not in existing:
            requests.append({'typename': "BAN.DATA.GOUV:ban",
                             'name': "BAN Adresses", 'prefix': 'bet_fdp_'})
        if _wanted('noms_voie') and "Noms de rue BD TOPO" not in existing:
            requests.append({'typename': "BDTOPO_V3:troncon_de_route",
                             'name': "Noms de rue BD TOPO",
                             'prefix': 'bet_fdp_', 'filter': _has_nom})
        if _wanted('pci_bati') and "PCI - Bati" not in existing:
            requests.append({'typename': "BDTOPO_V3:batiment",
                             'name': "PCI - Bati", 'prefix': 'bet_fdp_'})
        if _wanted('pci_parcelles') and "PCI - Parcelles" not in existing:
            requests.append({
                'typename': "CADASTRALPARCELS.PARCELLAIRE_EXPRESS:parcelle",
                'name': "PCI - Parcelles", 'prefix': 'bet_fdp_'})

        canvas.setExtent(saved_extent)
        canvas.refresh()

        if not requests:
            self.iface.messageBar().pushMessage(
                i18n.tr('fond_projet'), i18n.tr('msg_fond_ok'),
                level=Qgis.MessageLevel.Info, duration=6)
            return

        def style_fdp(layer, name):
            if name == "BAN Adresses":
                self._style_ban_layer(layer)
            elif name == "Noms de rue BD TOPO":
                self._style_rue_layer(layer)
            else:
                self._style_pci_layer(layer, name)

        def insert_above_rasters(layer):
            """Insère la couche au-dessus des rasters de fond (OSM/Ortho),
            pour préserver l'ordre BAN/Noms/Bâti/Parcelles | OSM | Ortho."""
            root = QgsProject.instance().layerTreeRoot()
            idx = len(root.children())
            for i, child in enumerate(root.children()):
                if child.name() in (osm_name, ortho_name, topo_name):
                    idx = i
                    break
            QgsProject.instance().addMapLayer(layer, False)
            root.insertChildNode(idx, QgsLayerTreeLayer(layer))

        self._load_wfs_async("Fond de projet", requests,
                             style_cb=style_fdp, scale_min=5000,
                             insert_cb=insert_above_rasters,
                             restore_extent=(canvas, saved_extent))

    # ------------------------------------------------------------------ fonds International

    def _fond_international(self, options=None):
        """Fond de projet hors de France : OSM, photo aérienne Esri, bâti OSM.

        :param options: mêmes clés que run_fond_projet. 'osm' charge
            OpenStreetMap, 'ortho' la photo aérienne Esri World Imagery,
            'pci_bati' (ou 'bati') le bâti OpenStreetMap. Les clés françaises
            sans équivalent ('ban', 'noms_voie', 'pci_parcelles') sont
            ignorées. Une clé absente vaut True.
        """
        from qgis.core import QgsRasterLayer, QgsLayerTreeLayer
        from qgis.PyQt.QtGui import QColor
        from .tools import territoire

        opt = options or {}
        project   = QgsProject.instance()
        tree_root = project.layerTreeRoot()
        canvas    = self.iface.mapCanvas()
        saved_extent = canvas.extent()

        project.setBackgroundColor(QColor(255, 255, 255))
        canvas.setCanvasColor(QColor(255, 255, 255))
        existing = {l.name() for l in project.mapLayers().values()}

        # Mêmes réglages d'affichage que les fonds français : le plan des rues
        # s'efface au très grand zoom, la photo n'apparaît qu'à l'échelle du
        # chantier — c'est là qu'elle est nette et utile.
        canvas.freeze(True)
        try:
            for cle, nom, uri, opacite, reglage in (
                    ('osm', territoire.NOM_OSM, territoire.URI_OSM, 0.7,
                     lambda l: l.setMaximumScale(1000)),
                    ('ortho', territoire.NOM_ESRI, territoire.URI_ESRI, 0.75,
                     lambda l: l.setMinimumScale(2000)),
                    ('topo', territoire.NOM_OPENTOPO, territoire.URI_OPENTOPO, 0.8,
                     lambda l: None)):
                if not opt.get(cle, cle != 'topo') or nom in existing:
                    continue
                lyr = QgsRasterLayer(uri, nom, "wms")
                if not lyr.isValid():
                    self.iface.messageBar().pushMessage(
                        i18n.tr('msg_fond_carte'), i18n.tr('msg_wms_echec', nom=nom),
                        level=Qgis.MessageLevel.Warning, duration=6)
                    continue
                lyr.setOpacity(opacite)
                reglage(lyr)
                lyr.setScaleBasedVisibility(True)
                project.addMapLayer(lyr, False)
                tree_root.insertChildNode(-1, QgsLayerTreeLayer(lyr))
        finally:
            canvas.freeze(False)
        canvas.setExtent(saved_extent)
        canvas.refresh()

        if not opt.get('bati', opt.get('pci_bati', True)):
            self.iface.messageBar().pushMessage(
                i18n.tr('fond_projet'), i18n.tr('msg_fond_ok'),
                level=Qgis.MessageLevel.Info, duration=6)
            return

        rasters = (territoire.NOM_OSM, territoire.NOM_ESRI, territoire.NOM_OPENTOPO)

        def insert_above_rasters(layer):
            root = QgsProject.instance().layerTreeRoot()
            idx = len(root.children())
            for i, child in enumerate(root.children()):
                if child.name() in rasters:
                    idx = i
                    break
            QgsProject.instance().addMapLayer(layer, False)
            root.insertChildNode(idx, QgsLayerTreeLayer(layer))

        self.run_bati_osm(insert_cb=insert_above_rasters, scale_min=5000)

    def run_bati_osm(self, insert_cb=None, scale_min=None):
        """Bâti OpenStreetMap sur l'emprise de la carte, dans le système du projet."""
        from qgis.core import QgsCoordinateTransform, QgsCoordinateReferenceSystem
        from .tools import territoire, osm_services

        canvas  = self.iface.mapCanvas()
        nom     = territoire.couche_bati(territoire.INTERNATIONAL)
        systeme = territoire.crs_projet()
        extent  = canvas.extent()
        emprise = QgsCoordinateTransform(
            canvas.mapSettings().destinationCrs(),
            QgsCoordinateReferenceSystem("EPSG:4326"),
            QgsProject.instance()).transformBoundingBox(extent)

        def fetch(on_done):
            return osm_services.fetch_bati_async(
                nom, emprise, systeme.authid(), nom, on_done)

        self._load_wfs_async(nom, [], style_cb=self._style_pci_layer,
                             scale_min=scale_min, insert_cb=insert_cb,
                             restore_extent=(canvas, extent), fetch=fetch)

    def run_opentopomap(self):
        from .tools import territoire
        self._add_xyz_international(territoire.NOM_OPENTOPO,
                                    territoire.URI_OPENTOPO)

    def run_monde_osm(self):
        from .tools import territoire
        self._add_xyz_international(territoire.NOM_OSM, territoire.URI_OSM)

    def run_monde_esri(self):
        from .tools import territoire
        self._add_xyz_international(territoire.NOM_ESRI, territoire.URI_ESRI)

    def run_monde_bati_osm(self):
        # Hors de tout fond de projet : la couche va en bas de légende et reste
        # visible à toutes les échelles, comme les bâtis PCI chargés à l'unité.
        self.run_bati_osm()

    def _add_xyz_international(self, nom, uri):
        from qgis.core import QgsRasterLayer
        self._remove_orphan_layer(nom)
        if any(l.name() == nom for l in QgsProject.instance().mapLayers().values()):
            return
        layer = QgsRasterLayer(uri, nom, "wms")
        if not layer.isValid():
            QMessageBox.warning(self.iface.mainWindow(), i18n.tr('msg_fond_carte'),
                                i18n.tr('msg_wms_echec', nom=nom))
            return
        self._add_raster_bottom_keep_extent(layer)

    def run_pci_bati(self):
        from .tools import territoire
        if not territoire.est_france():
            return self.run_bati_osm()
        canvas = self.iface.mapCanvas()
        self._load_wfs_async("PCI - Bâti", [
            {'typename': "BDTOPO_V3:batiment",
             'name': "PCI - Bati", 'prefix': 'bet_pci_'},
        ], style_cb=self._style_pci_layer,
           restore_extent=(canvas, canvas.extent()))

    def run_pci_parcelles(self):
        canvas = self.iface.mapCanvas()
        self._load_wfs_async("PCI - Parcelles", [
            {'typename': "CADASTRALPARCELS.PARCELLAIRE_EXPRESS:parcelle",
             'name': "PCI - Parcelles", 'prefix': 'bet_pci_'},
        ], style_cb=self._style_pci_layer,
           restore_extent=(canvas, canvas.extent()))

    # ------------------------------------------------------------------ WFS asynchrone

    def _load_wfs_async(self, title, requests, style_cb=None,
                        scale_min=None, insert_cb=None,
                        restore_extent=None, fetch=None):
        """Télécharge et ajoute des couches WFS sans bloquer l'interface.

        Le réseau et l'écriture des GeoJSON partent dans une QgsTask
        (progression dans la barre de tâches QGIS, annulable) ; les couches
        sont créées et stylées dans le thread principal à la fin.

        :param requests: liste de dicts (voir tools.wfs_utils.fetch_wfs_async)
        :param style_cb: callable(layer, name) appelé après ajout
        :param scale_min: visibilité par échelle (setMinimumScale)
        :param insert_cb: callable(layer) pour un placement personnalisé
                          dans la légende (défaut : tout en bas)
        :param restore_extent: (canvas, extent) pour reverrouiller l'étendue
                          de la carte après ajout des couches
        :param fetch: callable(on_done) remplaçant le téléchargement WFS
                          (bâti OSM à l'international) ; même format de
                          résultat que tools.wfs_utils.fetch_wfs_async
        """
        from qgis.core import QgsVectorLayer, QgsLayerTreeLayer, QgsMessageLog, Qgis
        from .tools.wfs_utils import current_bbox_l93, fetch_wfs_async

        if fetch is None:
            bbox = current_bbox_l93(self.iface.mapCanvas())
            QgsMessageLog.logMessage(
                f"{title} : bbox envoyée = {bbox}", "CanaPlan", Qgis.MessageLevel.Info)
            for req in requests:
                req['bbox'] = bbox

        iface = self.iface

        def on_done(results, errors):
            project   = QgsProject.instance()
            tree_root = project.layerTreeRoot()
            loaded, msgs, insecure = 0, list(errors), False
            if restore_extent is not None:
                restore_extent[0].freeze(True)
            try:
                for res in results:
                    insecure = insecure or res['insecure']
                    if not res['path']:
                        msgs.append(i18n.tr('msg_wfs_vide',
                                                couche=res['name']))
                        continue
                    # Une couche déjà chargée sous le même nom est mise à
                    # jour sur place (nouvelle source de données) plutôt que
                    # remplacée : elle garde sa position dans le
                    # gestionnaire de couches, son id et son style.
                    existing = next(
                        (l for l in project.mapLayers().values()
                         if l.name() == res['name']), None)
                    if existing is not None:
                        existing.setDataSource(res['path'], res['name'], "ogr")
                        if not existing.isValid():
                            msgs.append(i18n.tr('msg_wfs_invalide',
                                                    couche=res['name']))
                            continue
                        layer = existing
                    else:
                        layer = QgsVectorLayer(res['path'], res['name'], "ogr")
                        if not layer.isValid():
                            msgs.append(i18n.tr('msg_wfs_invalide',
                                                    couche=res['name']))
                            continue
                        if insert_cb is not None:
                            insert_cb(layer)
                        else:
                            project.addMapLayer(layer, False)
                            tree_root.insertChildNode(-1, QgsLayerTreeLayer(layer))
                    if style_cb is not None:
                        try:
                            style_cb(layer, res['name'])
                        except Exception as se:
                            msgs.append(f"style {res['name']} : {se}")
                    if scale_min:
                        layer.setMinimumScale(scale_min)
                        layer.setScaleBasedVisibility(True)
                    layer.triggerRepaint()
                    loaded += res['count']
            finally:
                if restore_extent is not None:
                    restore_extent[0].freeze(False)
            if insecure:
                msgs.append(i18n.tr('msg_wfs_tls'))
            msg = i18n.tr('msg_wfs_charges', nb=loaded)
            if msgs:
                msg += "  |  " + " / ".join(msgs)
            iface.messageBar().pushMessage(
                title, msg,
                level=Qgis.MessageLevel.Warning if loaded == 0 else Qgis.MessageLevel.Info, duration=6)
            if restore_extent is not None:
                rcanvas, rextent = restore_extent
                rcanvas.setExtent(rextent)
                rcanvas.refresh()

        if fetch is not None:
            if fetch(on_done) is None:
                return          # refusé d'emblée : on_done a déjà rendu compte
        else:
            fetch_wfs_async(title, requests, on_done)
        iface.messageBar().pushMessage(
            title, i18n.tr('msg_telechargement'), level=Qgis.MessageLevel.Info, duration=3)

    @staticmethod
    def _make_label_settings(field, is_expr, placement, size=8,
                             rgb=(50, 50, 50)):
        """QgsPalLayerSettings partagés par les styles de fonds vecteur."""
        from qgis.core import (
            QgsPalLayerSettings, QgsTextFormat,
        )
        from qgis.PyQt.QtGui import QColor, QFont
        pal = QgsPalLayerSettings()
        pal.fieldName    = field
        pal.isExpression = is_expr
        pal.placement    = placement
        pal.enabled      = True
        fmt = QgsTextFormat()
        fmt.setFont(QFont('Arial'))
        fmt.setSizeUnit(Qgis.RenderUnit.Points)
        fmt.setSize(size)
        fmt.setColor(QColor(*rgb))
        pal.setFormat(fmt)
        return pal

    def _style_pci_layer(self, layer, layer_name):
        from qgis.core import (
            QgsFillSymbol, QgsSingleSymbolRenderer,
            QgsVectorLayerSimpleLabeling, Qgis,
        )

        if "Parcelles" in layer_name:
            # Contour gris, intérieur transparent
            symbol = QgsFillSymbol.createSimple({
                'color':         '0,0,0,0',
                'outline_color': '80,80,80,255',
                'outline_width': '0.4',
            })
            layer.setRenderer(QgsSingleSymbolRenderer(symbol))

            # Label parcelle — 8 pt fixe, au centroïde ramené dans la parcelle.
            # Pas de placement « Horizontal » : au 1:200 une parcelle couvre
            # des décimètres de papier et QGIS y essaie des milliers de
            # positions ; un export DXF de 870 m prenait 2 min 30 (07/10/2026).
            pal = self._make_label_settings(
                '"section" || "numero"', True, Qgis.LabelPlacement.OverPoint)
            pal.centroidInside = True
            layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
            layer.setLabelsEnabled(True)
            layer.triggerRepaint()

        elif "Bati" in layer_name:
            # Gris 50 % opacité. NB : la couche s'appelle "PCI - Bati"
            # (sans accent) — l'ancien test "Bâti" ne matchait jamais.
            symbol = QgsFillSymbol.createSimple({
                'color':         '160,160,160,128',
                'outline_color': '100,100,100,200',
                'outline_width': '0.2',
            })
            layer.setRenderer(QgsSingleSymbolRenderer(symbol))

    def _style_ban_layer(self, layer):
        """Points BAN invisibles, étiquette = numéro (8 pt)."""
        from qgis.core import (
            QgsNullSymbolRenderer, QgsVectorLayerSimpleLabeling, Qgis,
        )
        layer.setRenderer(QgsNullSymbolRenderer())
        pal = self._make_label_settings(
            'numero', False, Qgis.LabelPlacement.OverPoint, rgb=(30, 30, 30))
        layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        layer.setLabelsEnabled(True)

    def _style_rue_layer(self, layer):
        """Tronçons invisibles, étiquette = nom de voie courbé (8 pt)."""
        from qgis.core import (
            QgsLineSymbol, QgsSingleSymbolRenderer,
            QgsVectorLayerSimpleLabeling, Qgis,
        )
        sym = QgsLineSymbol.createSimple({'color': '0,0,0,0',
                                          'line_style': 'no'})
        layer.setRenderer(QgsSingleSymbolRenderer(sym))
        pal = self._make_label_settings(
            'coalesce("nom_voie_ban_gauche","nom_voie_ban_droite")',
            True, Qgis.LabelPlacement.Curved, rgb=(40, 40, 120))
        layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        layer.setLabelsEnabled(True)

    # ------------------------------------------------------------------ helper WFS

    def _wfs_emprise(self, typename, layer_name,
                     wfs_url="https://data.geopf.fr/wfs/ows"):
        """Charge une couche WFS sur l'emprise courante (asynchrone),
        déposée en bas de légende."""
        self._load_wfs_async(layer_name, [{
            'typename': typename, 'name': layer_name,
            'wfs_url': wfs_url, 'prefix': 'bet_wfs_',
        }])

    # ------------------------------------------------------------------ fonds vecteur

    def run_ban_vecteur(self):
        canvas = self.iface.mapCanvas()
        self._load_wfs_async("BAN Adresses", [{
            'typename': "BAN.DATA.GOUV:ban", 'name': "BAN Adresses",
            'prefix': 'bet_ban_',
        }], style_cb=lambda layer, name: self._style_ban_layer(layer),
           restore_extent=(canvas, canvas.extent()))

    def run_nom_voie(self):
        def _has_nom(f):
            p = f.get('properties', {})
            return bool(p.get('nom_voie_ban_gauche')
                        or p.get('nom_voie_ban_droite'))

        canvas = self.iface.mapCanvas()
        self._load_wfs_async("Noms de rue BD TOPO", [{
            'typename': "BDTOPO_V3:troncon_de_route",
            'name': "Noms de rue BD TOPO",
            'prefix': 'bet_rue_', 'filter': _has_nom,
        }], style_cb=lambda layer, name: self._style_rue_layer(layer),
           restore_extent=(canvas, canvas.extent()))

    # ------------------------------------------------------------------ courbes de niveau

    def run_courbes_niveau(self):
        """Fond de plan › France › Courbes de niveau (emprise)."""
        from .gui.courbes_niveau_dialog import CourbesNiveauDialog
        dlg = CourbesNiveauDialog(self.iface.mainWindow())
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            return
        self.charger_courbes_niveau(dlg.equidistance())

    def charger_courbes_niveau(self, equidistance=None, synchrone=False):
        """Courbes de niveau sur la carte affichée, depuis les MNT de l'IGN.

        LiDAR HD 0,5 m complété par le RGE ALTI 1 m, sans lissage ; une
        maîtresse cotée toutes les 5 courbes. `equidistance` en m, None pour
        l'automatique (selon le dénivelé de l'emprise). Relancée ailleurs, la
        couche « Courbes de niveau » est mise à jour sur place, comme les autres
        fonds : elle garde sa place dans la légende et son style.

        `synchrone` : calcul dans le thread principal (API, recettes) ; rend le
        compte rendu de `courbes_niveau.calculer` et lève l'erreur au lieu de
        l'afficher. Sinon, tâche de fond et None.
        """
        from qgis.core import QgsLayerTreeLayer
        from .tools import courbes_niveau as CN
        from .tools import territoire
        from .tools.wfs_utils import current_bbox_l93

        titre = i18n.tr('cn_titre')
        canvas = self.iface.mapCanvas()
        bbox = tuple(float(v) for v in current_bbox_l93(canvas).split(",")[:4])
        cote = CN.cote_emprise(bbox)
        if cote > CN.COTE_MAX:
            texte = i18n.tr('cn_emprise_trop_grande', cote="%.0f" % cote,
                            maxi="%.0f" % CN.COTE_MAX)
            if synchrone:
                raise CN.ErreurCourbes(texte)
            self.iface.messageBar().pushMessage(
                titre, texte, level=Qgis.MessageLevel.Warning, duration=8)
            return None
        sep = "." if i18n.langue() == "en" else ","
        rasters = {"OSM Desature", "Ortho IGN (BD ORTHO nationale)",
                   territoire.NOM_OSM, territoire.NOM_ESRI}

        def inserer(layer):
            # Au-dessus des fonds raster (sinon cachées sous l'ortho), sous le
            # bâti, les parcelles et les réseaux.
            racine = QgsProject.instance().layerTreeRoot()
            idx = len(racine.children())
            for i, enfant in enumerate(racine.children()):
                if enfant.name() in rasters:
                    idx = i
                    break
            QgsProject.instance().addMapLayer(layer, False)
            racine.insertChildNode(idx, QgsLayerTreeLayer(layer))

        resultat, erreur = {}, []

        def info(res):
            resultat.update(res)
            couche = next((c for c in QgsProject.instance().mapLayers().values()
                           if c.name() == CN.NOM_COUCHE), None)
            if couche is not None:
                couche.setCustomProperty("canaplan/equidistance", res["equidistance"])
            if not res["nombre"]:
                return
            self.iface.messageBar().pushMessage(titre, i18n.tr(
                'cn_info', eq=CN.nombre_decimal(res["equidistance"], sep),
                auto=i18n.tr('cn_info_auto') if res["auto"] else "",
                m=CN.nombre_decimal(res["equidistance"] * CN.MAITRESSE_TOUTES, sep),
                source=CN.libelle_source(res["source"])),
                level=Qgis.MessageLevel.Info, duration=8)

        def fetch(on_done):
            if not synchrone:
                return CN.calculer_async(titre, bbox, equidistance, sep, on_done, info)
            try:
                res = CN.calculer(bbox, equidistance, sep)
            except Exception as exc:
                erreur.append(exc)
                on_done([], [str(exc)])
                return None
            on_done([{"name": CN.NOM_COUCHE, "path": res["chemin"],
                      "count": res["nombre"], "insecure": False}], [])
            info(res)
            return None      # déjà rendu compte : pas de « téléchargement en cours »

        self._load_wfs_async(titre, [], style_cb=self._style_courbes_layer,
                             insert_cb=inserer,
                             restore_extent=(canvas, canvas.extent()), fetch=fetch)
        if erreur:
            raise erreur[0]
        return resultat or None

    def _style_courbes_layer(self, layer, _name=None):
        """Intermédiaires brun clair fines, maîtresses brun foncé cotées.

        Rendu validé sur planche le 07/11/2026 (variante sans lissage). Le
        style lit les champs `maitresse` et `cote` écrits au calcul : il vaut
        pour toute équidistance, 0,25 m compris (cotes « 401,25 »).
        """
        from qgis.core import (QgsLineSymbol, QgsRuleBasedRenderer,
                               QgsVectorLayerSimpleLabeling)
        racine = QgsRuleBasedRenderer.Rule(None)
        for couleur, epaisseur, filtre, cle in (
                ("#C49A6C", "0.15", '"maitresse" = 0', 'cn_intermediaire'),
                ("#8B4513", "0.35", '"maitresse" = 1', 'cn_maitresse')):
            symbole = QgsLineSymbol.createSimple({
                'color': couleur, 'width': epaisseur,
                'capstyle': 'round', 'joinstyle': 'round'})
            racine.appendChild(QgsRuleBasedRenderer.Rule(
                symbole, 0, 0, filtre, i18n.tr(cle)))
        layer.setRenderer(QgsRuleBasedRenderer(racine))

        pal = self._make_label_settings('cote', False, Qgis.LabelPlacement.Line,
                                        size=6.5, rgb=(139, 69, 19))
        pal.placementFlags = Qgis.LabelLinePlacementFlag.OnLine
        pal.repeatDistance = 50
        pal.repeatDistanceUnit = Qgis.RenderUnit.Millimeters
        # Copie gardée dans une variable (jamais pal.format().buffer() enchaîné).
        fmt = pal.format()
        tampon = fmt.buffer()
        tampon.setEnabled(True)
        tampon.setSize(0.7)
        tampon.setColor(QColor(255, 255, 255))
        fmt.setBuffer(tampon)
        pal.setFormat(fmt)
        layer.setLabeling(QgsVectorLayerSimpleLabeling(pal))
        layer.setLabelsEnabled(True)
        layer.triggerRepaint()

    @staticmethod
    def _remove_orphan_layer(name):
        """Supprime du projet toute couche `name` absente de l'arbre de
        légende (résidu d'un ajout interrompu), pour ne pas bloquer un
        nouvel ajout via le test anti-doublon."""
        project = QgsProject.instance()
        root    = project.layerTreeRoot()
        for lyr in list(project.mapLayers().values()):
            if lyr.name() == name and root.findLayer(lyr.id()) is None:
                project.removeMapLayer(lyr.id())

    def _add_raster_bottom_keep_extent(self, layer):
        """Ajoute un raster en bas de légende sans dézoomer le canvas.

        Une couche WMS ne connaît son étendue réelle qu'après avoir reçu
        les capabilities du serveur (requête réseau asynchrone) ; ce retour
        tardif peut recadrer le canvas bien après notre insertion. On
        verrouille donc l'étendue pendant une courte fenêtre après l'ajout,
        pas seulement une fois, pour absorber ce recadrage différé.
        """
        from qgis.core import QgsLayerTreeLayer
        from qgis.PyQt.QtCore import QTimer
        project = QgsProject.instance()
        canvas  = self.iface.mapCanvas()
        saved_extent = canvas.extent()

        def _lock_extent(*_args):
            if canvas.extent() != saved_extent:
                canvas.blockSignals(True)
                canvas.setExtent(saved_extent)
                canvas.blockSignals(False)
                canvas.refresh()

        canvas.extentsChanged.connect(_lock_extent)

        canvas.freeze(True)
        try:
            project.addMapLayer(layer, False)
            project.layerTreeRoot().insertChildNode(-1, QgsLayerTreeLayer(layer))
        finally:
            canvas.freeze(False)
        canvas.setExtent(saved_extent)
        canvas.refresh()

        QTimer.singleShot(
            2000, lambda: canvas.extentsChanged.disconnect(_lock_extent))

    def run_ortho_ign(self):
        from qgis.core import QgsRasterLayer, QgsLayerTreeLayer
        from .tools import territoire
        if not territoire.est_france():
            return self._add_xyz_international(territoire.NOM_ESRI, territoire.URI_ESRI)
        name   = "Ortho IGN (BD ORTHO nationale)"
        source = (
            "crs=EPSG:2154&featureCount=10&format=image/jpeg"
            "&layers=ORTHOIMAGERY.ORTHOPHOTOS&maxHeight=2048&maxWidth=2048"
            "&styles=&url=https://data.geopf.fr/wms-r/wms"
        )
        self._remove_orphan_layer(name)
        project = QgsProject.instance()
        for lyr in project.mapLayers().values():
            if lyr.name() == name:
                return
        layer = QgsRasterLayer(source, name, "wms")
        if not layer.isValid():
            from qgis.PyQt.QtWidgets import QMessageBox
            QMessageBox.warning(self.iface.mainWindow(),
                                i18n.tr('msg_fond_carte'),
                                i18n.tr('msg_wms_echec', nom=name))
            return
        self._add_raster_bottom_keep_extent(layer)

    def run_osm_desature(self):
        from qgis.core import QgsRasterLayer, QgsLayerTreeLayer
        from .tools import territoire
        if not territoire.est_france():
            return self._add_xyz_international(territoire.NOM_OSM, territoire.URI_OSM)
        name   = "OSM Desature"
        source = (
            "crs=EPSG:2154&featureCount=10&format=image/png"
            "&layers=faded&maxHeight=2048&maxWidth=2048"
            "&styles=&url=https://osm.datagrandest.fr/mapcache"
        )
        self._remove_orphan_layer(name)
        project = QgsProject.instance()
        # Évite les doublons
        for lyr in project.mapLayers().values():
            if lyr.name() == name:
                return
        layer = QgsRasterLayer(source, name, "wms")
        if not layer.isValid():
            from qgis.PyQt.QtWidgets import QMessageBox
            QMessageBox.warning(self.iface.mainWindow(),
                                i18n.tr('msg_fond_carte'),
                                i18n.tr('msg_wms_echec', nom=name))
            return
        self._add_raster_bottom_keep_extent(layer)

    def run_nouveau_projet_assistant(self):
        from .gui.project_wizard_dialog import ProjectWizardDialog
        wizard = ProjectWizardDialog(self, self.iface)
        exec_dialog(wizard)

    def run_enregistrer_projet(self):
        from .tools.projet_bet import save_projet
        save_projet(self, self.iface)

    def run_enregistrer_projet_sous(self):
        from .tools.projet_bet import save_projet_sous
        save_projet_sous(self, self.iface)

    def run_charger_projet(self):
        from .tools.projet_bet import load_projet
        load_projet(self, self.iface)

    def run_projets_recents(self):
        """Ouvre la fenêtre de choix parmi les 4 derniers projets."""
        from .gui.recent_projects_dialog import RecentProjectsDialog
        from .tools.projet_bet import load_projet, recent_projects

        dlg = RecentProjectsDialog(recent_projects(), self.iface.mainWindow())
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            return
        bet_path = dlg.selected_path()
        if bet_path:
            load_projet(self, self.iface, bet_path)

    def run_imprimer(self):
        from .gui.export_dialog import ExportDialog
        from .tools.projet_bet import project_dir

        dlg_export = ExportDialog(self.iface.mainWindow(),
                                  default_dir=project_dir(),
                                  avec_aep='AEP' in self.reseaux_actifs(),
                                  nb_schemas_aep=self._nb_schemas_aep())
        if exec_dialog(dlg_export) != QDialog.DialogCode.Accepted:
            return
        choices = dlg_export.get_choices()
        # Les réglages du plan sont désormais dans la même fenêtre : plus de
        # PrintDialog à traverser avant d'exporter.
        settings = dlg_export.get_print_settings()

        if choices.get('pdf_complet'):
            self._export_tout_en_un(choices, settings, mode='pdf')
            return

        if choices.get('tout_en_un'):
            self._export_tout_en_un(choices, settings)
            return

        do_plan_pdf  = choices['plan_pdf']
        do_plan_dxf  = choices['plan_dxf']
        do_profil_eu  = choices['profil_eu']
        do_profil_ep  = choices['profil_ep']
        do_profil_aep = choices.get('profil_aep', False)
        do_profil_grp = choices['profil_groupe']
        do_cubature   = choices['cubature']
        do_coupes     = (choices['coupe_eu'] or choices['coupe_ep']
                         or choices.get('coupe_aep', False))
        do_schemas    = (choices.get('schemas_aep_pdf', False)
                         or choices.get('schemas_aep_svg', False))

        if not any([do_plan_pdf, do_plan_dxf, do_profil_eu, do_profil_ep,
                    do_profil_aep, do_profil_grp, do_cubature, do_coupes,
                    do_schemas]):
            return

        # Fenêtre de suivi : tout ce que l'export peut produire, ce qui est
        # demandé ou non, et le temps mesuré de chaque étape.
        out_dir = choices.get('output_dir')
        suivi = self._ouvrir_suivi(i18n.tr('se_titre_export'), choices,
                                   do_plan_pdf, do_plan_dxf)

        # ── Sorties automatiques (profils, cubature, coupes, schémas) ──────
        # Un seul compte rendu pour toutes : elles partagent le dossier de
        # sortie et l'utilisateur les a demandées d'un même clic.
        msgs = self._sorties_automatiques(choices, suivi)
        if msgs:
            from .tools.notification import export_termine
            export_termine(i18n.tr('msg_export_sorties_ok'), msgs[0],
                           choices.get('output_dir', ''),
                           details="\n".join(msgs) if len(msgs) > 1 else None)

        # ── Plan PDF/DXF → PrintTool ───────────────────────────────────────
        if not do_plan_pdf and not do_plan_dxf:
            suivi.fin(out_dir)
            return

        if do_plan_dxf and not do_plan_pdf:
            suivi.demarrer('plan_dxf')
            ok = self._export_dxf_direct(out_dir=out_dir,
                                         titre=settings.get('titre'))
            if ok:
                suivi.terminer('plan_dxf')
            else:
                suivi.abandonner('plan_dxf')
            suivi.fin(out_dir)
            return

        from .tools.print_tool import PrintTool

        settings['do_pdf']     = do_plan_pdf
        settings['do_dxf']     = do_plan_dxf
        settings['output_dir'] = out_dir
        settings['_suivi']     = suivi

        def fin_du_plan():
            # Pose abandonnée : les plans encore en attente le restent.
            suivi.abandonner_restantes()
            suivi.fin(out_dir)

        crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        if crs.mapUnits() != Qgis.DistanceUnit.Meters:
            from qgis.PyQt.QtWidgets import QMessageBox
            QMessageBox.warning(
                self.iface.mainWindow(), i18n.tr('msg_impression'),
                i18n.tr('msg_crs_non_metrique', crs=crs.authid()),
            )

        if settings.get('cadrage_auto'):
            self._imprimer_cadrage_auto(settings, on_finished=fin_du_plan)
            return

        for cle, demande in (('plan_pdf', do_plan_pdf), ('plan_dxf', do_plan_dxf)):
            if demande:
                suivi.poser_planches(cle)
        tool = PrintTool(self.iface.mapCanvas(), self.iface, settings,
                         on_finished=fin_du_plan)
        self._cleanup_tools()
        self.iface.mapCanvas().setMapTool(tool)
        self.tools['imprimer'] = tool

        from .tools.print_tool import _aide_pose
        self.iface.messageBar().pushMessage(
            i18n.tr('msg_impression'), _aide_pose(settings),
            level=Qgis.MessageLevel.Info, duration=0,
        )

    _PROFILS = ('profil_eu', 'profil_ep', 'profil_aep', 'profil_groupe')

    def _sorties_automatiques(self, choices, suivi):
        """Profils, cubature, coupes types, schémas : chaque sortie demandée
        est lancée et chronométrée dans la fenêtre de suivi. Rend les lignes
        de compte rendu."""
        msgs = []
        for cle in self._PROFILS:
            if not choices.get(cle):
                continue
            suivi.demarrer(cle)
            seul = dict(choices)
            seul.update({k: (k == cle) for k in self._PROFILS})
            try:
                lignes = self._export_profils_batch(seul, silencieux=True)
                suivi.terminer(cle, detail=" / ".join(lignes))
            except Exception as e:
                lignes = [i18n.tr('msg_erreur_detail', detail=e)]
                suivi.terminer(cle, ok=False, detail=str(e))
            msgs.extend(lignes)
        for cle, demande, fonction in (
                ('cubature', choices.get('cubature'), self._export_cubature_batch),
                ('coupes', (choices.get('coupe_eu') or choices.get('coupe_ep')
                            or choices.get('coupe_aep')), self._export_coupes_batch),
                ('schemas', (choices.get('schemas_aep_pdf')
                             or choices.get('schemas_aep_svg')), self._export_schemas_batch)):
            if not demande:
                continue
            suivi.demarrer(cle)
            try:
                lignes = fonction(choices)
                suivi.terminer(cle, detail=" / ".join(lignes))
            except Exception as e:
                lignes = [i18n.tr('msg_erreur_detail', detail=e)]
                suivi.terminer(cle, ok=False, detail=str(e))
            msgs.extend(lignes)
        return msgs

    def _ouvrir_suivi(self, titre, choices, plan_pdf, plan_dxf, finale=None):
        """Fenêtre de suivi : toutes les sorties possibles, demandées ou non."""
        from .gui.suivi_export import SuiviExport
        demandees = {cle for cle in self._PROFILS if choices.get(cle)}
        if choices.get('cubature'):
            demandees.add('cubature')
        if choices.get('coupe_eu') or choices.get('coupe_ep') or choices.get('coupe_aep'):
            demandees.add('coupes')
        if choices.get('schemas_aep_pdf') or choices.get('schemas_aep_svg'):
            demandees.add('schemas')
        if plan_pdf:
            demandees.add('plan_pdf')
        if plan_dxf:
            demandees.add('plan_dxf')
        if finale:
            demandees.add(finale)
        masquees = {'assemblage', 'archive'} - {finale}
        if 'AEP' not in self.reseaux_actifs():
            masquees |= {'profil_aep', 'schemas'}
        return SuiviExport(titre, demandees, self.iface.mainWindow(), masquees)

    def _export_tout_en_un(self, choices, settings, mode='zip'):
        """Raccourcis « Tout en un » : une seule livraison, deux formes.

        mode='zip' → toutes les pièces séparées dans une archive.
        mode='pdf' → les mêmes pièces assemblées en un seul PDF.

        Les sorties automatiques (profils, cubature, coupes types) partent
        d'abord dans un dossier de travail. Le cadrage du plan reste posé à la
        main sur la carte, comme pour un export normal : c'est PrintTool qui
        signale la fin, et la livraison est close à ce moment-là.
        """
        import os
        import tempfile
        from datetime import datetime
        from qgis.PyQt.QtWidgets import QMessageBox
        from qgis.core import QgsProject

        out_dir = choices.get('output_dir')
        if not out_dir or not os.path.isdir(out_dir):
            return

        # pypdf est vérifié AVANT de produire quoi que ce soit : découvrir
        # qu'on ne sait pas assembler après avoir fait poser les feuilles du
        # plan serait le pire moment pour l'annoncer.
        if mode == 'pdf':
            from .tools import dependances
            if not dependances.assurer(self.iface.mainWindow(),
                                       requis=dependances.REQUIS_PDF):
                return

        # Nom horodaté : jamais de collision avec un export précédent.
        projet_path = QgsProject.instance().fileName()
        base = (os.path.splitext(os.path.basename(projet_path))[0]
                if projet_path else "CanaPlan")
        suffixe = "complet" if mode == 'pdf' else "tout_en_un"
        base = f"{base}_{suffixe}_{datetime.now():%Y%m%d_%H%M}"

        # Le travail se fait dans le TEMP du système, jamais dans le dossier
        # de l'utilisateur : celui-ci ne doit jamais voir apparaître autre
        # chose que l'archive, même pendant la pose des feuilles.
        try:
            work_dir = tempfile.mkdtemp(prefix="canaplan_tout_en_un_")
        except OSError as e:
            QMessageBox.critical(
                self.iface.mainWindow(),
                i18n.tr('msg_pdf_complet' if mode == 'pdf' else 'msg_tout_en_un'),
                i18n.tr('msg_pdf_erreur' if mode == 'pdf' else 'msg_zip_erreur',
                        erreur=e))
            return

        # « Tout » veut dire tout : les cases du dialogue ne s'appliquent pas,
        # seuls les formats papier retenus par l'utilisateur sont repris.
        sous_choix = dict(choices)
        sous_choix.update({
            'output_dir':            work_dir,
            'profil_eu':             True,
            'profil_ep':             True,
            'profil_aep':            'AEP' in self.reseaux_actifs(),
            'profil_groupe':         False,
            'cubature':              True,
            'cubature_perimetre':    'tout',
            'cubature_conduites':    True,
            'cubature_branchements': True,
            'cubature_pdf':          True,
            # Le classeur n'a rien à faire dans un PDF ; l'archive, elle, doit
            # rester rééditable.
            'cubature_xlsx':         mode != 'pdf',
            'cubature_csv':          False,
            'cubature_remblai':      True,
            'coupe_eu':              True,
            'coupe_ep':              True,
            'coupe_aep':             'AEP' in self.reseaux_actifs(),
            # Schémas de nœuds (SchemAEP) : pages PDF partout, SVG dans
            # l'archive seulement (un SVG ne s'assemble pas dans un PDF).
            'schemas_aep_pdf':       self._nb_schemas_aep() > 0,
            'schemas_aep_svg':       self._nb_schemas_aep() > 0 and mode != 'pdf',
        })

        finale = 'assemblage' if mode == 'pdf' else 'archive'
        suivi = self._ouvrir_suivi(
            i18n.tr('msg_pdf_complet' if mode == 'pdf' else 'msg_tout_en_un'),
            sous_choix, True, mode != 'pdf', finale)
        msgs = self._sorties_automatiques(sous_choix, suivi)

        # ── Plan PDF + DXF : cadrage posé par l'utilisateur ────────────────
        from .tools.print_tool import PrintTool, _aide_pose

        settings = dict(settings)   # ne pas polluer les réglages de l'appelant
        settings['do_pdf']     = True
        # Un DXF ne s'assemble pas dans un PDF : le produire ne ferait que
        # rallonger l'export d'un fichier destiné à être jeté.
        settings['do_dxf']     = mode != 'pdf'
        settings['output_dir'] = work_dir
        # Les fichiers partent dans le TEMP et sont supprimés après archivage :
        # les ouvrir afficherait un PDF et lancerait AutoCAD sur des fichiers
        # qui n'existeront plus dans la seconde.
        settings['open_after'] = False
        settings['_suivi']     = suivi

        crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        if crs.mapUnits() != Qgis.DistanceUnit.Meters:
            QMessageBox.warning(
                self.iface.mainWindow(), i18n.tr('msg_impression'),
                i18n.tr('msg_crs_non_metrique', crs=crs.authid()),
            )

        def cloture():
            for cle in ('plan_pdf', 'plan_dxf'):
                suivi.abandonner(cle)
            suivi.demarrer(finale)
            if mode == 'pdf':
                ok = self._finaliser_pdf(work_dir, out_dir, base, msgs)
            else:
                ok = self._finaliser_zip(work_dir, out_dir, base, msgs)
            suivi.terminer(finale, ok=bool(ok))
            suivi.fin(out_dir)

        if settings.get('cadrage_auto'):
            # Le ZIP se referme de la même façon : c'est PrintTool qui
            # signale la fin, qu'il ait été nourri par des clics ou par le
            # calcul.
            self._imprimer_cadrage_auto(settings, on_finished=cloture)
            return

        suivi.poser_planches('plan_pdf')
        if mode != 'pdf':
            suivi.poser_planches('plan_dxf')
        tool = PrintTool(
            self.iface.mapCanvas(), self.iface, settings,
            on_finished=cloture,
        )
        self._cleanup_tools()
        self.iface.mapCanvas().setMapTool(tool)
        self.tools['imprimer'] = tool

        titre = 'msg_pdf_complet' if mode == 'pdf' else 'msg_tout_en_un'
        pose = 'msg_pdf_complet_pose' if mode == 'pdf' else 'msg_tout_en_un_pose'
        self.iface.messageBar().pushMessage(
            i18n.tr(titre),
            i18n.tr(pose) + "  " + _aide_pose(settings),
            level=Qgis.MessageLevel.Info, duration=0,
        )

    # Au-delà, on demande confirmation : un export de cette taille prend
    # plusieurs minutes, et le cas vient presque toujours d'une échelle trop
    # grande saisie par erreur.
    _SEUIL_PLANCHES = 20

    def _imprimer_cadrage_auto(self, settings, on_finished=None):
        """Calcule les planches, puis lance l'export sans pose manuelle.

        `on_finished` est transmis à PrintTool, et appelé aussi sur les
        abandons : sans cela, un tout en un interrompu laisserait son dossier
        de travail derrière lui.
        """
        from qgis.PyQt.QtCore import Qt, QSettings
        from qgis.PyQt.QtWidgets import QApplication, QMessageBox
        from qgis.core import QgsProject

        from .tools.cadrage_auto import calculer_planches, marge_depuis_couches
        from .tools.print_tool import PrintTool
        from .tools.projet_bet import _read_label_size

        def abandon():
            if on_finished is not None:
                on_finished()

        # ── Couches à couvrir : le réseau seul ────────────────────────────
        # Les fonds (cadastre, ortho) couvrent tout le département : les
        # inclure ferait cadrer sur eux et non sur le chantier.
        couches = []
        for reseau in self.reseaux_actifs():
            jeu = self._get_couches(reseau) or {}
            for cle in ('conduite', 'regard', 'branchement', 'tabouret'):
                couche = jeu.get(cle)
                if couche is not None:
                    couches.append(couche)

        if not couches:
            QMessageBox.warning(self.iface.mainWindow(),
                                i18n.tr('msg_impression'),
                                i18n.tr('msg_cadrage_aucun'))
            abandon()
            return

        # La marge se déduit des étiquettes réellement affichées : c'est
        # leur largeur, et non la géométrie ni la hauteur de la police, qui
        # déborde le plus des planches.
        try:
            label_size = _read_label_size(QgsProject.instance(), QSettings())
        except Exception:
            label_size = None
        marge = marge_depuis_couches(couches, settings['echelle'], label_size)

        self.iface.messageBar().pushMessage(
            i18n.tr('msg_impression'), i18n.tr('msg_cadrage_calcul'),
            level=Qgis.MessageLevel.Info, duration=3)

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            planches = calculer_planches(
                couches, settings['w_mm'], settings['h_mm'],
                settings['echelle'], marge_mm=marge)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self.iface.mainWindow(),
                                 i18n.tr('msg_impression'),
                                 i18n.tr('msg_erreur_detail', detail=e))
            abandon()
            return
        finally:
            QApplication.restoreOverrideCursor()

        if not planches:
            QMessageBox.warning(self.iface.mainWindow(),
                                i18n.tr('msg_impression'),
                                i18n.tr('msg_cadrage_aucun'))
            abandon()
            return

        if len(planches) > self._SEUIL_PLANCHES:
            rep = QMessageBox.question(
                self.iface.mainWindow(), i18n.tr('msg_impression'),
                i18n.tr('msg_cadrage_beaucoup', nb=len(planches),
                        echelle=settings['echelle']),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if rep != QMessageBox.StandardButton.Yes:
                abandon()
                return

        tool = PrintTool(self.iface.mapCanvas(), self.iface, settings,
                         on_finished=on_finished)
        self._cleanup_tools()
        self.iface.mapCanvas().setMapTool(tool)
        self.tools['imprimer'] = tool

        tool.definir_feuilles(planches)
        self.iface.messageBar().pushMessage(
            i18n.tr('msg_impression'),
            i18n.tr('msg_cadrage_pret', nb=len(planches),
                    echelle=settings['echelle']),
            level=Qgis.MessageLevel.Info, duration=5)
        tool.exporter_maintenant()

    def _finaliser_zip(self, work_dir, out_dir, base, msgs):
        """Zippe le dossier de travail, le supprime, et rend compte."""
        import os
        import shutil
        from qgis.PyQt.QtWidgets import QMessageBox

        fichiers = []
        if os.path.isdir(work_dir):
            for racine, _sous_dossiers, noms in os.walk(work_dir):
                fichiers.extend(os.path.join(racine, n) for n in noms)

        if not fichiers:
            shutil.rmtree(work_dir, ignore_errors=True)
            QMessageBox.warning(self.iface.mainWindow(),
                                i18n.tr('msg_tout_en_un'),
                                i18n.tr('msg_zip_vide'))
            return False

        zip_path = os.path.join(out_dir, base + ".zip")
        try:
            shutil.make_archive(os.path.join(out_dir, base), 'zip', work_dir)
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(),
                                 i18n.tr('msg_tout_en_un'),
                                 i18n.tr('msg_zip_erreur', erreur=e))
            return False
        finally:
            # Le dossier temporaire ne doit jamais survivre, réussite ou non.
            shutil.rmtree(work_dir, ignore_errors=True)

        msgs = list(msgs) + [i18n.tr('msg_zip_ok',
                                     fichier=os.path.basename(zip_path),
                                     nb=len(fichiers))]
        self._rapport_livraison(msgs, out_dir)
        return True

    # Ordre d'assemblage du PDF complet, et reconnaissance des pièces par leur
    # nom de fichier. Le plan n'a pas de motif : c'est PrintTool qui le nomme,
    # d'après le nom du projet. Il est donc identifié par élimination, ce qui
    # le place naturellement en tête.
    _ORDRE_PDF = (
        ('plan',     None),
        ('profil',   lambda n: n.upper().endswith('_PROFIL.PDF')),
        ('coupe',    lambda n: n.lower().startswith('coupe_type')),
        ('schemas',  lambda n: n.lower().startswith('schemas_aep')),
        ('cubature', lambda n: n.lower().startswith('cubature')),
    )

    def _classer_pdf(self, noms):
        """Trie les PDF du dossier de travail dans l'ordre d'assemblage."""
        restants = sorted(noms)
        classes = {cle: [] for cle, _ in self._ORDRE_PDF}
        for cle, motif in self._ORDRE_PDF:
            if motif is None:
                continue
            pris = [n for n in restants if motif(n)]
            classes[cle] = pris
            restants = [n for n in restants if n not in pris]
        classes['plan'] = restants     # tout ce qui n'a pas été reconnu
        ordonnes = []
        for cle, _ in self._ORDRE_PDF:
            ordonnes.extend(classes[cle])
        return ordonnes

    def _finaliser_pdf(self, work_dir, out_dir, base, msgs):
        """Assemble les PDF du dossier de travail en un seul document."""
        import os
        import shutil
        from qgis.PyQt.QtWidgets import QMessageBox

        noms = []
        if os.path.isdir(work_dir):
            noms = [n for n in os.listdir(work_dir)
                    if n.lower().endswith('.pdf')
                    and os.path.isfile(os.path.join(work_dir, n))]

        if not noms:
            shutil.rmtree(work_dir, ignore_errors=True)
            QMessageBox.warning(self.iface.mainWindow(),
                                i18n.tr('msg_pdf_complet'),
                                i18n.tr('msg_pdf_vide'))
            return False

        ordonnes = self._classer_pdf(noms)
        pdf_path = os.path.join(out_dir, base + ".pdf")
        pages = 0
        try:
            from pypdf import PdfWriter
            writer = PdfWriter()
            for nom in ordonnes:
                writer.append(os.path.join(work_dir, nom))
            pages = len(writer.pages)
            with open(pdf_path, "wb") as sortie:
                writer.write(sortie)
            writer.close()
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(),
                                 i18n.tr('msg_pdf_complet'),
                                 i18n.tr('msg_pdf_erreur', erreur=e))
            return False
        finally:
            # Le dossier temporaire ne doit jamais survivre, réussite ou non.
            shutil.rmtree(work_dir, ignore_errors=True)

        msgs = list(msgs) + [
            i18n.tr('msg_pdf_ok', fichier=os.path.basename(pdf_path),
                    nb=pages),
            i18n.tr('msg_pdf_ordre', pieces=" → ".join(ordonnes)),
        ]
        self._rapport_livraison(msgs, out_dir, titre='msg_pdf_complet',
                                principal=msgs[-2])
        return True

    def _rapport_livraison(self, msgs, out_dir, titre='msg_tout_en_un',
                           principal=None):
        """Compte rendu final dans la barre de messages, sans « OK » à
        cliquer : bouton vers le dossier de sortie, détails à la demande.
        `principal` : la ligne affichée dans la barre (défaut : la dernière,
        celle de l'archive pour le tout-en-un)."""
        from .tools.notification import export_termine
        msgs = list(msgs)
        if principal is None:
            principal = msgs[-1] if msgs else ""
        export_termine(i18n.tr(titre), principal, out_dir,
                       details="\n".join(msgs + ["", i18n.tr('msg_dossier', chemin=out_dir)]))

    def _nb_schemas_aep(self):
        """Nombre de schémas de nœuds SchemAEP du projet."""
        if not self._couches_si_presentes('AEP'):
            return 0
        from .gui.schemaep_choix_dialog import magasin
        return len(magasin(self))

    def _export_schemas_batch(self, choices):
        """Schémas de nœuds SchemAEP : schemas_aep.pdf (6 par page A4, puis
        nomenclature par nœud) et/ou un SVG par nœud dans schemas_aep/."""
        import os
        import re
        if not (choices.get('schemas_aep_pdf') or choices.get('schemas_aep_svg')):
            return []
        couches = self._couches_si_presentes('AEP')
        from .gui.schemaep_choix_dialog import magasin
        mag = magasin(self) if couches else None
        out_dir = choices.get('output_dir') or ''
        if not couches or not mag or not os.path.isdir(out_dir):
            return []
        from .tools.projet_bet import current_bet_name
        from .gui.schemaep_choix_dialog import libelle_noeud, type_noeud
        entrees = []
        from .tools.schemaep.stockage import entite
        for cle, e, _infos in mag.tous(couches):
            f = entite(couches, cle)
            if f is None:
                continue
            entrees.append((libelle_noeud(f, cle[0]), R.libelle_type(type_noeud(f, cle[0])), e))
        if not entrees:
            return []
        msgs = []
        try:
            if choices.get('schemas_aep_pdf'):
                from .gui.schemaep_sorties import pdf_schemas
                nb = pdf_schemas(os.path.join(out_dir, 'schemas_aep.pdf'),
                                 [(t, s, e['schema']) for t, s, e in entrees],
                                 current_bet_name() or '')
                msgs.append(i18n.tr('msg_schemas_pdf', nb=len(entrees), pages=nb))
            if choices.get('schemas_aep_svg'):
                from .gui.schemaep_sorties import svg_schema
                dossier = os.path.join(out_dir, 'schemas_aep')
                os.makedirs(dossier, exist_ok=True)
                pris = set()
                for titre, _s, e in entrees:
                    nom = re.sub(r'[^\w\-]+', '_', titre).strip('_') or 'noeud'
                    base, k = nom, 2
                    while nom.lower() in pris:
                        nom, k = '%s_%d' % (base, k), k + 1
                    pris.add(nom.lower())
                    with open(os.path.join(dossier, nom + '.svg'), 'w', encoding='utf-8') as h:
                        h.write(e.get('svg') or svg_schema(e['schema']))
                msgs.append(i18n.tr('msg_schemas_svg', nb=len(entrees)))
        except Exception as err:
            errlog.ignored(err, "main._export_schemas_batch")
            msgs.append(i18n.tr('msg_schemas_erreur', erreur=err))
        return msgs

    def _export_cubature_batch(self, choices):
        """Cubature de l'export groupé : calcul sur le réseau, sans carte.

        Les modes axe et BFS ne sont pas repris ici : ils supposent de
        désigner des ouvrages, ce que l'export groupé ne peut pas faire.
        Retourne les lignes de compte rendu à afficher.
        """
        import os
        from qgis.PyQt.QtWidgets import QApplication
        from qgis.PyQt.QtCore import Qt

        from .config_dialog import get_cubature_config
        from .gui.cubature_dialog import CubatureDialog
        from .tools.calc_cubature import calculer_cubature_reseau

        out_dir = choices.get('output_dir')
        if not out_dir or not os.path.isdir(out_dir):
            return []

        formats = {cle: bool(choices.get('cubature_' + cle))
                   for cle in ('pdf', 'xlsx', 'csv')}
        if not any(formats.values()):
            return []

        config    = get_cubature_config()
        perimetre = choices.get('cubature_perimetre', 'tout')
        # Cases EU / EP / AEP de la fenêtre d'export ; à défaut (tout en un,
        # API), l'ancien périmètre « tout » ou un seul réseau.
        choisis = choices.get('cubature_reseaux')

        reseaux = [(r, self._get_couches(r)) for r in self.reseaux_actifs()
                   if (r in choisis if choisis is not None
                       else perimetre in ('tout', r))]

        all_results = []
        for reseau, couches in reseaux:
            if not couches:
                continue
            results = calculer_cubature_reseau(couches, config, reseau)
            if not choices.get('cubature_conduites', True):
                results = [r for r in results if r.get('type') != 'Conduite']
            if not choices.get('cubature_branchements', True):
                results = [r for r in results if r.get('type') != 'Branchement']
            all_results.extend(results)

        if not all_results:
            return [i18n.tr('msg_cubature_export_vide')]

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            # Le dialogue porte toute la mise en page des exports ; on s'en
            # sert comme moteur de rendu, sans jamais l'afficher.
            dlg = CubatureDialog(
                all_results, config, self.iface.mainWindow(),
                show_remblai=bool(choices.get('cubature_remblai')))
            try:
                ecrits = dlg.exporter_fichiers(out_dir, **formats)
            finally:
                dlg.deleteLater()
        finally:
            QApplication.restoreOverrideCursor()

        if not ecrits:
            return [i18n.tr('msg_cubature_export_vide')]
        return [i18n.tr(
            'msg_cubature_export_ok', nb=len(all_results),
            fichiers=", ".join(os.path.basename(c) for c in ecrits))]

    def _export_coupes_batch(self, choices):
        """Coupes types EU / EP de l'export groupé.

        Retourne les lignes de compte rendu à afficher.
        """
        import os
        from qgis.PyQt.QtWidgets import QApplication
        from qgis.PyQt.QtCore import Qt

        from .config_dialog import get_cubature_config
        from .tools.coupe_type import exporter_coupe_type

        out_dir = choices.get('output_dir')
        if not out_dir or not os.path.isdir(out_dir):
            return []

        demandes = [r for r in self.reseaux_actifs()
                    if choices.get('coupe_' + r.lower())]
        if not demandes:
            return []

        config = get_cubature_config()
        msgs   = []

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for reseau in demandes:
                couches = self._get_couches(reseau)
                path = None
                if couches:
                    path, _stats = exporter_coupe_type(
                        couches, config, reseau, out_dir,
                        fmt=choices.get('coupe_fichier', 'pdf'),
                        paper=choices.get('coupe_papier', 'a4_paysage'),
                        parent=self.iface.mainWindow(),
                    )
                msgs.append(
                    i18n.tr('msg_coupe_export_ok', reseau=reseau,
                            fichier=os.path.basename(path)) if path
                    else i18n.tr('msg_coupe_export_vide', reseau=reseau))
        except Exception as e:
            msgs.append(i18n.tr('msg_erreur_detail', detail=e))
        finally:
            QApplication.restoreOverrideCursor()

        return msgs

    def _export_profils_batch(self, choices, silencieux=False):
        """Export batch des profils en long vers des PDF dans le dossier choisi.

        Retourne les lignes de compte rendu. `silencieux` les renvoie sans les
        afficher, pour que l'export tout en un n'empile pas les fenêtres.
        """
        import os
        from qgis.PyQt.QtWidgets import QApplication
        from qgis.PyQt.QtCore import Qt

        out_dir = choices.get('output_dir')
        if not out_dir or not os.path.isdir(out_dir):
            return []

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        msgs = []
        try:
            from .tools.profil_batch import export_profils_eu_ep, export_profils_groupe

            if choices['profil_eu']:
                couches_eu = self._get_couches("EU")
                n_ok, n_skip, out_path = export_profils_eu_ep(
                    couches_eu, "EU", choices['profil_eu_format'], out_dir)
                if n_ok:
                    msgs.append(i18n.tr(
                        'msg_profils_ok', reseau="EU", nb=n_ok,
                        fichier=os.path.basename(out_path)))
                else:
                    msgs.append(i18n.tr('msg_profils_vide', reseau="EU"))

            if choices['profil_ep']:
                couches_ep = self._get_couches("EP")
                n_ok, n_skip, out_path = export_profils_eu_ep(
                    couches_ep, "EP", choices['profil_ep_format'], out_dir)
                if n_ok:
                    msgs.append(i18n.tr(
                        'msg_profils_ok', reseau="EP", nb=n_ok,
                        fichier=os.path.basename(out_path)))
                else:
                    msgs.append(i18n.tr('msg_profils_vide', reseau="EP"))

            couches_aep = self._couches_si_presentes("AEP")
            if choices.get('profil_aep') and couches_aep:
                fmt = choices.get('profil_aep_format') or choices['profil_eu_format']
                n_ok, n_skip, out_path = export_profils_eu_ep(
                    couches_aep, "AEP", fmt, out_dir)
                if n_ok:
                    msgs.append(i18n.tr(
                        'msg_profils_ok', reseau="AEP", nb=n_ok,
                        fichier=os.path.basename(out_path)))
                else:
                    msgs.append(i18n.tr('msg_profils_vide', reseau="AEP"))

            if choices['profil_groupe']:
                couches_eu = self._get_couches("EU")
                couches_ep = self._get_couches("EP")
                ok, out_path = export_profils_groupe(
                    couches_eu, couches_ep, choices['profil_groupe_format'], out_dir,
                    reseau_ref=choices['profil_groupe_reseau'],
                    couches_aep=couches_aep)
                msgs.append(
                    i18n.tr('msg_profil_groupe_ok',
                            fichier=os.path.basename(out_path)) if ok
                    else i18n.tr('msg_profil_groupe_vide'))

        except Exception as e:
            msgs.append(i18n.tr('msg_erreur_detail', detail=e))
        finally:
            QApplication.restoreOverrideCursor()

        if msgs and not silencieux:
            from .tools.notification import export_termine
            export_termine(i18n.tr('msg_export_profils_ok'), msgs[-1], out_dir,
                           details="\n".join(msgs) if len(msgs) > 1 else None)
        return msgs

    def _export_dxf_direct(self, out_dir=None, titre=None):
        """Export DXF direct sans PrintDialog ni placement de feuilles.
        Utilise l'emprise visible du canvas et l'échelle de tracé 1/200.
        Si out_dir est fourni et valide, écrit dedans, après confirmation si
        le fichier existe déjà (sinon le choix du fichier est proposé).

        Le fichier porte le titre du plan saisi dans la fenêtre d'export,
        comme l'export PDF + DXF ; à défaut le titre du projet.
        """
        from qgis.core import QgsRectangle
        from .tools.projet_bet import project_dir
        from .tools import dependances

        # ezdxf & co. ne sont pas embarques : on propose de les installer au
        # moment ou l'utilisateur en a besoin, pas au demarrage. S'il refuse,
        # on renonce a l'export sans toucher au reste du plugin.
        if not dependances.assurer(self.iface.mainWindow()):
            self.iface.messageBar().pushInfo("CanaPlan", i18n.tr('dep_refus'))
            return

        from .tools.dxf_export import run_export_dxf_with_ui, nom_fichier_dxf

        canvas = self.iface.mapCanvas()
        project = QgsProject.instance()

        extent = QgsRectangle(canvas.extent())
        scale_denom = 200.0

        default_name = nom_fichier_dxf((titre or "").strip() or project.title())

        dxf_path = None
        if out_dir and os.path.isdir(out_dir):
            from qgis.PyQt.QtWidgets import QMessageBox
            cand = os.path.join(out_dir, default_name)
            # Ne jamais écraser silencieusement un fichier existant
            if not os.path.exists(cand) or QMessageBox.question(
                    self.iface.mainWindow(), i18n.tr('pt_export_dxf'),
                    i18n.tr('pt_fichier_existe', chemin=cand),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                dxf_path = cand
        if not dxf_path:
            from qgis.PyQt.QtWidgets import QFileDialog
            start_dir = project_dir() or os.path.expanduser("~")
            dxf_path, _ = QFileDialog.getSaveFileName(
                self.iface.mainWindow(),
                i18n.tr('msg_export_dxf_titre'),
                os.path.join(start_dir, default_name),
                "DXF (*.dxf)",
            )
            if not dxf_path:
                return False

        return run_export_dxf_with_ui(
            self.iface, dxf_path, extent, scale_denom,
            with_label_decorations=True, force_2d=True, open_after=False,
        )

    def run_import_dxf(self):
        # La conversion sait se replier sur OGR sans ezdxf, mais elle y perd
        # les blocs, les styles et les etiquettes : autant proposer d'abord
        # l'installation. Un refus laisse quand meme la fenetre s'ouvrir.
        from .tools import dependances
        dependances.assurer(self.iface.mainWindow())

        from .tools.dxf_convert.ui_dialog import CadToGisDialog
        dlg = CadToGisDialog(self.iface)
        exec_dialog(dlg)

    def run_export_stareau(self):
        """Ouvre le dialogue d'export StaR-Eau (CNIG/ASTEE).

        Volontairement NON modal : le controle de conformite renvoie vers des
        objets a corriger dans QGIS. Un dialogue modal empecherait justement
        de les corriger, et le bouton « Relancer le controle » ne pourrait
        jamais rien detecter de nouveau.
        """
        from qgis.PyQt import sip
        from .gui.stareau_export_dialog import StarEauExportDialog

        dlg = getattr(self, '_stareau_dlg', None)
        if dlg is not None and not sip.isdeleted(dlg):
            dlg.run_check()
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            return

        dlg = StarEauExportDialog(self.iface, self.iface.mainWindow())
        dlg.accepted.connect(self._do_export_stareau)
        self._stareau_dlg = dlg
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _do_export_stareau(self):
        """Genere le GeoPackage une fois le dialogue valide."""
        from qgis.PyQt.QtWidgets import QApplication, QMessageBox
        from qgis.PyQt.QtCore import Qt
        from .tools.stareau_export import export_stareau

        dlg = getattr(self, '_stareau_dlg', None)
        if dlg is None:
            return

        out_path = dlg.output_path()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            path, stats = export_stareau(dlg.params(), out_path)
        except Exception as e:
            QMessageBox.warning(
                self.iface.mainWindow(), "StaR-Eau",
                i18n.tr('msg_erreur_export', erreur=e))
            return
        finally:
            QApplication.restoreOverrideCursor()

        detail = ", ".join(f"{name} : {count}"
                           for name, count in stats.get('couches', {}).items())
        self.iface.messageBar().pushMessage(
            "StaR-Eau",
            i18n.tr('msg_export_stareau_ok',
                    fichier=os.path.basename(path), detail=detail),
            level=Qgis.MessageLevel.Info, duration=8)

    def run_transfert_canatopo(self):
        """Ouvre la fenêtre de transfert par QR code (une seule à la fois)."""
        from qgis.PyQt import sip
        from .gui.transfert_dialog import ouvrir

        dlg = getattr(self, '_transfert_dlg', None)
        if dlg is not None and not sip.isdeleted(dlg) and dlg.isVisible():
            dlg.showNormal()
            dlg.raise_()
            dlg.activateWindow()
            return
        self.fermer_transfert()
        self._transfert_dlg = ouvrir(self)

    def fermer_transfert(self, *_args):
        """Arrête le serveur de transfert et ferme sa fenêtre, s'il y en a."""
        from qgis.PyQt import sip
        dlg = getattr(self, '_transfert_dlg', None)
        self._transfert_dlg = None
        if dlg is not None and not sip.isdeleted(dlg):
            dlg.arreter()
            dlg.close()
            dlg.deleteLater()

    def run_import_star_dt(self):
        from .gui.star_dt_dialog import StarDtDialog
        from .tools.star_dt_import import import_star_dt
        dlg = StarDtDialog(self.iface.mainWindow())
        if exec_dialog(dlg) != QDialog.DialogCode.Accepted:
            return
        paths = dlg.file_paths()
        out = dlg.output_path()
        types = dlg.get_selected_types()
        if not paths or not types or not out:
            return
        try:
            created = import_star_dt(paths, out, selected_types=types)
        except Exception as e:
            from qgis.PyQt.QtWidgets import QMessageBox
            QMessageBox.warning(
                self.iface.mainWindow(), "Star-DT",
                i18n.tr('msg_erreur_import', erreur=e))
            return
        if created:
            self.iface.messageBar().pushMessage(
                "Star-DT",
                i18n.tr('msg_import_ok', couches=len(created),
                        fichiers=len(paths), dossier=out),
                level=Qgis.MessageLevel.Info, duration=5)
        else:
            self.iface.messageBar().pushMessage(
                "Star-DT", i18n.tr('msg_rien_a_importer'),
                level=Qgis.MessageLevel.Warning, duration=4)

    def run_magic_box(self):
        self._ensure_project_loaded()
        from .gui.magic_box_dialog import ouvrir_magic_box
        ouvrir_magic_box(self)

    def run_schemaep(self):
        """SchemAEP : schéma de pièces d'un nœud AEP (fenêtre non modale)."""
        self._ensure_project_loaded()
        from .gui.schemaep_choix_dialog import ouvrir_schemaep
        ouvrir_schemaep(self)

    def _schemaep_projet_ferme(self):
        """Projet fermé ou remplacé : ses schémas de nœuds s'en vont avec lui."""
        from .gui.schemaep_choix_dialog import fermer
        fermer(self)
        # « non chargé » : relus à la demande dans le GeoPackage du projet suivant
        self._schemas_aep = None

    def show_config_dialog(self):
        from .config_dialog import ConfigDialog
        dialog = ConfigDialog(self.iface, plugin=self)
        exec_dialog(dialog)

    def show_tableau_saisie(self):
        self._ensure_project_loaded()
        couches_eu = self._get_couches("EU")
        couches_ep = self._get_couches("EP")
        if not couches_eu or not couches_ep:
            return
        from .gui.tableau_saisie_dialog import TableauSaisieDialog
        self._tableau_saisie_dialog = TableauSaisieDialog(
            couches_eu, couches_ep, iface=self.iface, parent=self.iface.mainWindow(),
            couches_aep=self._couches_si_presentes("AEP"))
        self._tableau_saisie_dialog.show()
        self._tableau_saisie_dialog.raise_()
        self._tableau_saisie_dialog.activateWindow()