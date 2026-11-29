# -*- coding: utf-8 -*-
"""QR code de la fonction « Transfert CanaTopo » (protocole 1).

L'encodeur est segno, embarqué dans tools/vendor/.
"""
from .vendor import segno


def matrice(texte):
    """Matrice du QR code de ``texte``, sans marge : True = module noir.

    Correction d'erreur M au minimum, jamais de Micro QR.
    """
    qr = segno.make_qr(texte, error="m")
    return [[bool(module) for module in ligne]
            for ligne in qr.matrix_iter(scale=1, border=0)]


def image(texte, module_px=8, marge=4):
    """QImage noir sur blanc du QR code de ``texte``.

    ``module_px`` : côté d'un module en pixels ; ``marge`` : largeur de la
    zone blanche autour du code, en modules.
    """
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QImage, QPainter

    modules = matrice(texte)
    cote = (len(modules) + 2 * marge) * module_px
    resultat = QImage(cote, cote, QImage.Format.Format_RGB32)
    resultat.fill(Qt.GlobalColor.white)
    peintre = QPainter(resultat)
    try:
        for y, ligne in enumerate(modules):
            for x, noir in enumerate(ligne):
                if noir:
                    peintre.fillRect((x + marge) * module_px,
                                     (y + marge) * module_px,
                                     module_px, module_px,
                                     Qt.GlobalColor.black)
    finally:
        peintre.end()
    return resultat
