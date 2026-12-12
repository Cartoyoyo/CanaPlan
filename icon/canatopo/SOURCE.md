
# Symboles du mode d'affichage « CAO »

Origine : application CanaTopo, même auteur que CanaPlan
(GitHub Cartoyoyo/CanaTopo, `app/symboles/svg/`). Dessins viewBox 40 x 40,
traits en `currentColor`.

Conversion pour QGIS : `currentColor` remplacé par les paramètres SVG de QGIS
(`stroke="param(outline)"`, `fill="param(fill)"`, `stroke-width="param(outline-width)"`
sur l'élément racine) ; les attributs `style="..."` sont ramenés en attributs de
présentation, que QGIS sait paramétrer. QGIS teint ainsi chaque symbole à la
couleur du réseau. Le dessin n'est pas modifié (les remplissages blancs `#fff`
du poteau et de la bouche d'incendie restent blancs).

| Fichier | Réseau | Usage (champ `type`) |
|---|---|---|
| eu_01.svg | EU, EP | regard (1 m) et tabouret (0,4 m, taille minimale à l'écran) |
| ep_01.svg | EP | `grille_avaloir` |
| ep_03.svg | EP | `caniveau_grille` |
| ep_05.svg | EP | `grille_circulaire` |
| ep_06.svg | EP | `avaloir` |
| ep_07.svg | EP | `avaloir_selectif` |
| aep_01.svg | AEP | `vanne` |
| aep_02.svg | AEP | `ventouse` (ancre : pied du Y, 19,9 / 38) |
| aep_03.svg | AEP | `vidange` (ancre : centre du rond, 20 / 7,4) |
| aep_04.svg | AEP | `poteau_incendie` |
| aep_05.svg | AEP | `bouche_incendie` |
| aep_06.svg | AEP | `reducteur_pression` |
| aep_07.svg | AEP | `compteur` (nœud de conduite) |
| aep_08.svg | AEP | terminal `regard_compteur` |

Mise en oeuvre : `tools/style_cao.py`.
