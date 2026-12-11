# -*- coding: utf-8 -*-
"""Traductions de l'outil Croisements entre réseaux (fr, en, es, pt, de).

Rangées dans leur propre fichier, comme i18n_aep : i18n.py les fusionne en fin
de module. Les sigles EU / EP / AEP / DN / CSV ne se traduisent pas.
"""


def _t(fr, en, es, pt, de):
    return {'fr': fr, 'en': en, 'es': es, 'pt': pt, 'de': de}


TR_CROISEMENTS = {
    # Action (menu et panneau : même clé que action_dict)
    'croisements': _t(
        "Croisements entre réseaux",
        "Network crossings",
        "Cruces entre redes",
        "Cruzamentos entre redes",
        "Netzkreuzungen"),
    'crx_titre': _t(
        "Croisements entre réseaux - distances verticales",
        "Network crossings - vertical clearances",
        "Cruces entre redes - distancias verticales",
        "Cruzamentos entre redes - distâncias verticais",
        "Netzkreuzungen - vertikale Abstände"),
    'crx_couche': _t(
        "Croisements réseaux", "Network crossings", "Cruces de redes",
        "Cruzamentos de redes", "Netzkreuzungen"),
    # Étiquette de carte : « EU/AEP Δz = 0,35 m »
    'crx_etiquette': _t(
        "{a}/{b} Δz = {dz} m", "{a}/{b} Δz = {dz} m", "{a}/{b} Δz = {dz} m",
        "{a}/{b} Δz = {dz} m", "{a}/{b} Δz = {dz} m"),
    'crx_etiquette_inconnue': _t(
        "{a}/{b} Δz = ?", "{a}/{b} Δz = ?", "{a}/{b} Δz = ?",
        "{a}/{b} Δz = ?", "{a}/{b} Δz = ?"),
    'crx_statut_conflit': _t(
        "Conflit", "Conflict", "Conflicto", "Conflito", "Konflikt"),
    'crx_statut_insuffisant': _t(
        "Insuffisant", "Insufficient", "Insuficiente", "Insuficiente",
        "Unzureichend"),
    'crx_statut_ok': _t("OK", "OK", "OK", "OK", "OK"),
    'crx_statut_inconnue': _t(
        "Cote inconnue", "Level unknown", "Cota desconocida",
        "Cota desconhecida", "Höhe unbekannt"),
    'crx_role_conduite': _t(
        "conduite", "pipe", "conducción", "conduta", "Leitung"),
    'crx_role_branchement': _t(
        "branchement", "service connection", "acometida", "ramal",
        "Hausanschluss"),
    'crx_role_tiers': _t(
        "réseau tiers", "third-party network", "red de terceros",
        "rede de terceiros", "Fremdnetz"),
    # Colonnes du tableau et du CSV
    'crx_col_n': _t("N°", "No.", "N.º", "N.º", "Nr."),
    'crx_col_statut': _t("Statut", "Status", "Estado", "Estado", "Status"),
    'crx_col_dz': _t(
        "Δz libre (m)", "Clearance Δz (m)", "Δz libre (m)", "Δz livre (m)",
        "Freier Abstand Δz (m)"),
    'crx_col_ecart_fe': _t(
        "Écart fils d'eau (m)", "Invert difference (m)",
        "Diferencia de soleras (m)", "Diferença de soleiras (m)",
        "Sohlendifferenz (m)"),
    'crx_col_dessus': _t(
        "Ouvrage du dessus", "Upper pipe", "Obra superior", "Obra superior",
        "Obere Leitung"),
    'crx_col_dessous': _t(
        "Ouvrage du dessous", "Lower pipe", "Obra inferior", "Obra inferior",
        "Untere Leitung"),
    'crx_col_fe': _t("FE (m)", "Invert (m)", "Solera (m)", "Soleira (m)",
                     "Sohle (m)"),
    'crx_col_gen_inf': _t(
        "Génér. inf. (m)", "Bottom (m)", "Generatriz inf. (m)",
        "Geratriz inf. (m)", "Unterkante (m)"),
    'crx_col_gen_sup': _t(
        "Génér. sup. (m)", "Top (m)", "Generatriz sup. (m)",
        "Geratriz sup. (m)", "Oberkante (m)"),
    'crx_col_dn': _t("DN (mm)", "DN (mm)", "DN (mm)", "DN (mm)", "DN (mm)"),
    'crx_col_x': _t("X", "X", "X", "X", "X"),
    'crx_col_y': _t("Y", "Y", "Y", "Y", "Y"),
    'crx_col_raison': _t("Remarque", "Note", "Nota", "Nota", "Hinweis"),
    'crx_raison_cote_manquante': _t(
        "cote manquante", "missing level", "cota ausente", "cota em falta",
        "Höhe fehlt"),
    'crx_raison_dn_manquant': _t(
        "DN manquant", "missing DN", "DN ausente", "DN em falta", "DN fehlt"),
    'crx_raison_tiers': _t(
        "réseau tiers sans cote", "third-party network without level",
        "red de terceros sin cota", "rede de terceiros sem cota",
        "Fremdnetz ohne Höhe"),
    # Barre d'options
    'crx_seuil': _t(
        "Distance minimale (m) :", "Minimum clearance (m):",
        "Distancia mínima (m):", "Distância mínima (m):",
        "Mindestabstand (m):"),
    'crx_paroi': _t(
        "Épaisseur de paroi (m) :", "Wall thickness (m):",
        "Espesor de pared (m):", "Espessura da parede (m):",
        "Wandstärke (m):"),
    'crx_meme_reseau': _t(
        "Aussi dans un même réseau (conduite × branchement d'une autre branche)",
        "Also within one network (pipe × service connection of another branch)",
        "También dentro de una red (conducción × acometida de otra rama)",
        "Também na mesma rede (conduta × ramal de outro ramo)",
        "Auch innerhalb eines Netzes (Leitung × Anschluss eines anderen Strangs)"),
    'crx_tiers': _t(
        "Inclure les réseaux tiers DT-DICT (sans cote)",
        "Include third-party DT-DICT networks (no level)",
        "Incluir redes de terceros DT-DICT (sin cota)",
        "Incluir redes de terceiros DT-DICT (sem cota)",
        "Fremdnetze DT-DICT einbeziehen (ohne Höhe)"),
    'crx_recalculer': _t(
        "Recalculer", "Recalculate", "Recalcular", "Recalcular", "Neu berechnen"),
    'crx_resume': _t(
        "{n} croisement(s) : {conflit} conflit(s), {insuffisant} insuffisant(s), "
        "{ok} OK, {inconnue} sans cote. Double-clic : zoom sur le croisement.",
        "{n} crossing(s): {conflit} conflict(s), {insuffisant} insufficient, "
        "{ok} OK, {inconnue} without level. Double-click: zoom to the crossing.",
        "{n} cruce(s): {conflit} conflicto(s), {insuffisant} insuficiente(s), "
        "{ok} OK, {inconnue} sin cota. Doble clic: zoom al cruce.",
        "{n} cruzamento(s): {conflit} conflito(s), {insuffisant} insuficiente(s), "
        "{ok} OK, {inconnue} sem cota. Duplo clique: zoom no cruzamento.",
        "{n} Kreuzung(en): {conflit} Konflikt(e), {insuffisant} unzureichend, "
        "{ok} OK, {inconnue} ohne Höhe. Doppelklick: auf die Kreuzung zoomen."),
    'crx_note_seuil': _t(
        "Le seuil de distance minimale est une valeur courante, à confirmer "
        "selon votre cahier des charges. Le diamètre est le DN : sans "
        "épaisseur de paroi, le résultat est un majorant.",
        "The minimum clearance is a common value, to be confirmed against "
        "your specifications. The diameter is the DN: without wall thickness, "
        "the result is an upper bound.",
        "La distancia mínima es un valor habitual, a confirmar según su "
        "pliego. El diámetro es el DN: sin espesor de pared, el resultado es "
        "un valor máximo.",
        "A distância mínima é um valor corrente, a confirmar segundo o seu "
        "caderno de encargos. O diâmetro é o DN: sem espessura de parede, o "
        "resultado é um majorante.",
        "Der Mindestabstand ist ein üblicher Wert, anhand Ihres "
        "Leistungsverzeichnisses zu bestätigen. Der Durchmesser ist die DN: "
        "ohne Wandstärke ist das Ergebnis ein Höchstwert."),
    'crx_export_csv': _t(
        "Exporter CSV", "Export CSV", "Exportar CSV", "Exportar CSV",
        "CSV exportieren"),
    'crx_enregistrer_csv': _t(
        "Enregistrer les croisements (CSV)", "Save crossings (CSV)",
        "Guardar los cruces (CSV)", "Guardar os cruzamentos (CSV)",
        "Kreuzungen speichern (CSV)"),
    'crx_err_csv': _t(
        "Erreur d'export CSV", "CSV export error", "Error de exportación CSV",
        "Erro de exportação CSV", "CSV-Exportfehler"),
    'crx_aucun': _t(
        "Aucun croisement entre réseaux trouvé.",
        "No crossing between networks found.",
        "No se encontró ningún cruce entre redes.",
        "Nenhum cruzamento entre redes encontrado.",
        "Keine Kreuzung zwischen Netzen gefunden."),
}
