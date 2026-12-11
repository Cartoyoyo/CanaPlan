# Symboles des équipements du réseau EP

Origine : application CanaTopo, même auteur que CanaPlan
(`app/symboles/svg/ep_NN.svg`, groupe « ep »). Dessins refaits à la main,
viewBox 40 x 40, traits en `currentColor`.

Conversion pour QGIS : `currentColor` remplacé par les paramètres SVG de QGIS
(`stroke="param(outline)"`, `stroke-width="param(outline-width)"`,
`fill="param(fill)"` pour les remplissages de cuvette). QGIS teint ainsi
le symbole à la couleur du réseau EP. Le dessin n'est pas modifié.

| Fichier | Source CanaTopo | Type CanaPlan (champ `type`) |
|---|---|---|
| EP_GRILLE_AVALOIR.svg | ep_01 Grille à 4 barreaux | `grille_avaloir` |
| EP_AVALOIR.svg | ep_06 Avaloir à cuvette | `avaloir` |
| EP_CANIVEAU_GRILLE.svg | ep_03 Caniveau à grille | `caniveau_grille` |
| EP_AVALOIR_SELECTIF.svg | ep_07 Avaloir sélectif | `avaloir_selectif` |
| EP_GRILLE_CIRCULAIRE.svg | ep_05 Grille circulaire | `grille_circulaire` |

Tailles au sol (unités carte = mètres) : voir `tools/reseaux.py`,
`EP_EQUIPEMENT_TYPES`.
