# -*- coding: utf-8 -*-
"""Code tiers embarqué dans CanaPlan (pur Python uniquement).

segno 1.6.6 — encodeur de QR code, licence BSD 3 clauses (segno/LICENSE),
(c) Lars Heuer, https://github.com/heuer/segno
Source : segno-1.6.6-py3-none-any.whl, PyPI, SHA-256
28c7d081ed0cf935e0411293a465efd4d500704072cdb039778a2ab8736190c7

Modifications de CanaPlan (analyse de sécurité) : dans encoder.py, les deux
« assert » sont remplacés par des ValueError ; dans writers.py, escape et
quoteattr sont définies sur place au lieu d'être prises dans xml.sax.
Retirés car jamais importés par le reste du
paquet : cli.py, helpers.py, les stubs *.pyi, py.typed et la page de manuel.
Seule la génération de la matrice est utilisée (tools/transfert_qr.py) :
matrix_iter(verbose=True) et les exports qui en dépendent contiennent un
« from segno import encoder » absolu et ne fonctionnent pas depuis ce dossier.
"""
