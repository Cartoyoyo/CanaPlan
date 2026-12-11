# -*- coding: utf-8 -*-
"""Traductions de la coupe type de tranchée (fenêtre ⓘ de l'onglet Cubature).

Rangées dans leur propre fichier, comme i18n_croisements : i18n.py les fusionne
en fin de module. Les sigles Dext, L, L', TN, EU, EP, AEP ne se traduisent pas.
"""


def _t(fr, en, es, pt, de):
    return {'fr': fr, 'en': en, 'es': es, 'pt': pt, 'de': de}


TR_TRANCHEE = {
    'coupe_titre_70': _t(
        "Coupe type de tranchée - fascicule 70-I (figures 16 et 18)",
        "Typical trench section - fascicule 70-I (figures 16 and 18)",
        "Sección tipo de zanja - fascículo 70-I (figuras 16 y 18)",
        "Corte tipo de vala - fascículo 70-I (figuras 16 e 18)",
        "Typischer Grabenquerschnitt - Fascicule 70-I (Abb. 16 und 18)"),
    'coupe_titre_71': _t(
        "Coupe type de tranchée - fascicule 71 (figures 2 et 4)",
        "Typical trench section - fascicule 71 (figures 2 and 4)",
        "Sección tipo de zanja - fascículo 71 (figuras 2 y 4)",
        "Corte tipo de vala - fascículo 71 (figuras 2 e 4)",
        "Typischer Grabenquerschnitt - Fascicule 71 (Abb. 2 und 4)"),
    'coupe_dext': _t("Dext (mm) :", "Dext (mm):", "Dext (mm):",
                     "Dext (mm):", "Dext (mm):"),
    'coupe_prof': _t("Profondeur h (m) :", "Depth h (m):", "Profundidad h (m):",
                     "Profundidade h (m):", "Tiefe h (m):"),
    'coupe_tn': _t("TN", "Ground", "TN", "TN", "Gelände"),
    'coupe_blindage': _t("blindage", "shoring", "entibación",
                         "escoramento", "Verbau"),
    'coupe_lit': _t("lit de pose", "bedding", "cama de apoyo",
                    "leito de assentamento", "Rohrbettung"),
    'coupe_enrobage': _t("enrobage", "surround", "envolvente",
                         "envolvimento", "Umhüllung"),
    'coupe_remblai': _t("remblai", "backfill", "relleno",
                        "aterro", "Verfüllung"),
    'coupe_res_blinde': _t(
        "Largeur entre blindages = Dext + L = {dext} + {l} = {entre} m ; "
        "excavation = {entre} + 2 × {ep} = {total} m",
        "Width between shoring = Dext + L = {dext} + {l} = {entre} m; "
        "excavation = {entre} + 2 × {ep} = {total} m",
        "Anchura entre entibaciones = Dext + L = {dext} + {l} = {entre} m; "
        "excavación = {entre} + 2 × {ep} = {total} m",
        "Largura entre escoramentos = Dext + L = {dext} + {l} = {entre} m; "
        "escavação = {entre} + 2 × {ep} = {total} m",
        "Breite zwischen den Verbauplatten = Dext + L = {dext} + {l} = {entre} m; "
        "Aushub = {entre} + 2 × {ep} = {total} m"),
    'coupe_res_non': _t(
        "Tranchée non blindée : largeur du fond = Dext + L' = {dext} + {l} = {total} m",
        "Unshored trench: bottom width = Dext + L' = {dext} + {l} = {total} m",
        "Zanja sin entibar: anchura del fondo = Dext + L' = {dext} + {l} = {total} m",
        "Vala sem escoramento: largura do fundo = Dext + L' = {dext} + {l} = {total} m",
        "Unverbauter Graben: Sohlbreite = Dext + L' = {dext} + {l} = {total} m"),
    'coupe_note': _t(
        "Tranchée blindée au-delà de {h} m ; en deçà : largeur du fond = Dext + L' sans blindage.",
        "Shored trench beyond {h} m; below that: bottom width = Dext + L' with no shoring.",
        "Zanja entibada a partir de {h} m; por debajo: anchura del fondo = Dext + L' sin entibación.",
        "Vala escorada acima de {h} m; abaixo: largura do fundo = Dext + L' sem escoramento.",
        "Verbauter Graben ab {h} m; darunter: Sohlbreite = Dext + L' ohne Verbau."),
    'coupe_schema_hint': _t(
        "Schéma de principe, hors échelle pour la profondeur.",
        "Schematic only; depth is not to scale.",
        "Esquema de principio; la profundidad no está a escala.",
        "Esquema de princípio; a profundidade não está à escala.",
        "Prinzipskizze; die Tiefe ist nicht maßstäblich."),
}
