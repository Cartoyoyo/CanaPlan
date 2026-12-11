# tools/i18n_ep.py
"""Traductions des équipements du réseau EP (grilles, avaloirs, caniveaux),
fusionnées dans i18n.TR. Les codes de type (grille_avaloir…) sont des valeurs
stockées telles quelles, jamais traduites : seules leurs étiquettes
`ep_t_<code>` le sont. Clé spéciale `ep_t_regard` : regard de visite (type
vide)."""

TR_EP = {
    'ep_t_regard': {
        'fr': "Regard", 'en': "Manhole", 'es': "Pozo de registro",
        'pt': "Poço de visita", 'de': "Schacht",
    },
    'ep_t_grille_avaloir': {
        'fr': "Grille avaloir", 'en': "Gully grating", 'es': "Rejilla sumidero",
        'pt': "Grelha de sarjeta", 'de': "Straßeneinlauf-Rost",
    },
    'ep_t_grille_circulaire': {
        'fr': "Grille circulaire", 'en': "Circular grating",
        'es': "Rejilla circular", 'pt': "Grelha circular",
        'de': "Runder Rost",
    },
    'ep_t_avaloir': {
        'fr': "Avaloir (bouche d'égout)", 'en': "Gully (storm drain inlet)",
        'es': "Sumidero (boca de alcantarilla)",
        'pt': "Sumidouro (boca de lobo)", 'de': "Straßeneinlauf",
    },
    'ep_t_avaloir_selectif': {
        'fr': "Avaloir sélectif", 'en': "Selective gully",
        'es': "Sumidero selectivo", 'pt': "Sumidouro seletivo",
        'de': "Selektiver Straßeneinlauf",
    },
    'ep_t_caniveau_grille': {
        'fr': "Caniveau à grille", 'en': "Channel drain with grating",
        'es': "Canaleta con rejilla", 'pt': "Caleira com grelha",
        'de': "Rinne mit Rost",
    },
}
