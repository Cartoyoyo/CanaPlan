# -*- coding: utf-8 -*-
"""Cadres (fond + contour) et lignes de rappel des étiquettes dans le DXF,
pour TOUTES les couches dont l'étiquetage les active.

QgsDxfExport écrit le texte des étiquettes (MTEXT) mais ni leur fond, ni
leur contour, ni leur ligne de rappel. Deux sources sont croisées :

  - le DXF lui-même dit OÙ est chaque texte (point d'insertion, point
    d'attache, rotation) : c'est le placement réel de l'export ;
  - le moteur d'étiquetage de QGIS dit COMMENT il est habillé : un rendu
    « à blanc » des seules couches concernées, à la même échelle et à la
    même résolution que l'export, donne la taille exacte du texte, le fond
    (forme, marges, coins arrondis, décalage), les couleurs, les épaisseurs
    et le point d'accroche de chaque ligne de rappel, quelle que soit
    l'unité (mm, points, unités carte).

Le rendu à blanc ne refait donc pas le placement de tout le plan : au
1:200, les étiquettes de parcelles (placement horizontal dans des polygones
de plusieurs décimètres sur le papier) coûtent à elles seules des minutes.

Ordre de tracé, comme dans QGIS : ligne de rappel, puis fond, puis contour,
puis le texte, déplacé en fin de dessin pour rester au-dessus.

Toutes les couches sont traitées, regards et tabourets compris : ce module
remplace dxf_postprocess.add_label_decorations (07/10/2026), qui retrouvait
l'ouvrage par son nom et perdait les rappels des étiquettes AEP.
"""

import math
import re

from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QImage, QPainter
from qgis.core import (
    Qgis, QgsExpressionContext, QgsExpressionContextUtils,
    QgsMapRendererCustomPainterJob, QgsMapSettings, QgsMessageLog,
    QgsPalLayerSettings, QgsProject, QgsRectangle, QgsRenderContext,
    QgsRuleBasedLabeling, QgsTextBackgroundSettings,
)

from . import errlog
# Met libs/ (ezdxf) sur le sys.path, comme pour les autres post-traitements
from . import dxf_postprocess  # noqa: F401

_LOG_TAG = "CanaPlan/DXF"

# Résolution de QgsDxfExport : les métriques de police en dépendent, le
# rendu à blanc doit utiliser la même, sinon les rectangles dérivent.
_DPI = 96.0


# Segments par quart de cercle (coins arrondis) et par ellipse
_ARC_SEGMENTS = 6
_ELLIPSE_SEGMENTS = 48

# Un MTEXT n'est rattaché à une étiquette QGIS de même texte qu'à moins de
# N fois la taille de l'étiquette (deux conduites « PVC Ø200 » voisines).
_MATCH_RADIUS = 10.0

_RE_SPACES = re.compile(r'\s+')


def _log(msg, level=Qgis.MessageLevel.Info):
    QgsMessageLog.logMessage(msg, _LOG_TAG, level)


def _norm(text):
    """Texte comparable entre QGIS et le MTEXT : espaces fusionnés par ligne."""
    lines = (text or '').replace('\r', '').split('\n')
    return '\n'.join(_RE_SPACES.sub(' ', l).strip() for l in lines).strip()


def _to_map(axes, local):
    """Coordonnées locales (le long du texte, vers le haut du texte) → carte."""
    (ox, oy), ux, uy = axes[0], axes[1], axes[2]
    return [(ox + ux[0] * a + uy[0] * b, oy + ux[1] * a + uy[1] * b)
            for a, b in local]


# ─────────────────────────────────────────────────────────────────────────────
#  1. Comment QGIS habille-t-il les étiquettes ?
# ─────────────────────────────────────────────────────────────────────────────

def _all_settings(labeling):
    """Tous les réglages d'un étiquetage, règles imbriquées comprises."""
    if labeling is None:
        return []
    if isinstance(labeling, QgsRuleBasedLabeling):
        out, todo = [], list(labeling.rootRule().children())
        while todo:
            rule = todo.pop()
            todo.extend(rule.children())
            if rule.settings() is not None:
                out.append(rule.settings())
        return out
    try:
        return [labeling.settings()]
    except Exception as _err:
        errlog.ignored(_err, "dxf_label_frames._all_settings")
        return []


def _is_curved(pal):
    P = Qgis.LabelPlacement
    return pal.placement in (P.Curved, P.PerimeterCurved)


def _background(pal):
    """Copie du fond d'étiquette.

    pal.format() renvoie un QgsTextFormat TEMPORAIRE et background() une
    référence à l'intérieur : enchaîner les deux laisse une référence vers
    un objet déjà libéré → violation d'accès (plantage QGIS du 07/10/2026).
    On garde le format dans une variable et on copie le fond.
    """
    fmt = pal.format()
    return QgsTextBackgroundSettings(fmt.background())


def _is_dressed(pal):
    co = pal.callout()
    return (not _is_curved(pal)
            and (_background(pal).enabled()
                 or (co is not None and co.enabled())))


def layers_to_dress(layers):
    """Couches dont au moins un réglage d'étiquette a un fond ou un rappel."""
    out = []
    for lyr in layers:
        if not lyr.labelsEnabled():
            continue
        if any(_is_dressed(s) for s in _all_settings(lyr.labeling())):
            out.append(lyr)
    return out


def _labeling_results(layers, extent, scale, crs):
    """Rendu à blanc (peintre 1×1 px, symboles non dessinés) : seul le
    moteur d'étiquetage travaille. Toutes les étiquettes sont posées
    (UseAllLabels) : on ne cherche que leur habillage, pas leur place."""
    project = QgsProject.instance()
    w = max(1, int(round(extent.width() / scale * 1000.0 / 25.4 * _DPI)))
    h = max(1, int(round(extent.height() / scale * 1000.0 / 25.4 * _DPI)))
    ms = QgsMapSettings()
    ms.setLayers(layers)
    ms.setDestinationCrs(crs)
    ms.setTransformContext(project.transformContext())
    ms.setOutputDpi(_DPI)
    ms.setOutputSize(QSize(w, h))
    ms.setExtent(extent)
    ms.setFlag(Qgis.MapSettingsFlag.DrawLabeling, True)
    # Pas d'image intermédiaire pleine taille (opacité, effets) : à 1:200
    # sur une grande emprise elle ferait des dizaines de milliers de pixels.
    ms.setFlag(Qgis.MapSettingsFlag.ForceVectorOutput, True)
    ms.setFlag(Qgis.MapSettingsFlag.SkipSymbolRendering, True)
    eng = ms.labelingEngineSettings()
    eng.setFlag(Qgis.LabelingFlag.UseAllLabels, True)
    ms.setLabelingEngineSettings(eng)

    img = QImage(1, 1, QImage.Format.Format_ARGB32)
    painter = QPainter(img)
    try:
        job = QgsMapRendererCustomPainterJob(ms, painter)
        job.start()
        job.waitForFinished()
    finally:
        painter.end()
    return job.takeLabelingResults(), QgsRenderContext.fromMapSettings(ms)


def _label_axes(lp):
    """Repère du texte : coin bas-gauche, axe du texte, axe vertical, w, h."""
    geom = getattr(lp, 'labelGeometry', None)
    if geom is not None and not geom.isEmpty() and not geom.isMultipart():
        ring = geom.asPolygon()[0] if geom.asPolygon() else None
        if ring and len(ring) >= 4:
            p0, p1, p3 = ring[0], ring[1], ring[3]
            w = math.hypot(p1.x() - p0.x(), p1.y() - p0.y())
            h = math.hypot(p3.x() - p0.x(), p3.y() - p0.y())
            if w > 0 and h > 0:
                ux = ((p1.x() - p0.x()) / w, (p1.y() - p0.y()) / w)
                uy = ((p3.x() - p0.x()) / h, (p3.y() - p0.y()) / h)
                return (p0.x(), p0.y()), ux, uy, w, h
    r = lp.labelRect
    return ((r.xMinimum(), r.yMinimum()), (1.0, 0.0), (0.0, 1.0),
            r.width(), r.height())


def _map_units(ctx, value, unit, map_unit_scale=None):
    try:
        if map_unit_scale is not None:
            return ctx.convertToMapUnits(value, unit, map_unit_scale)
        return ctx.convertToMapUnits(value, unit)
    except Exception as _err:
        errlog.ignored(_err, "dxf_label_frames._map_units")
        return 0.0


def _rgb_alpha(color, opacity=1.0):
    rgb = (color.red() << 16) | (color.green() << 8) | color.blue()
    return rgb, max(0.0, min(1.0, color.alphaF() * opacity))


def _background_local(ctx, bg, tw, th):
    """Contour du fond en coordonnées locales du texte (origine : coin
    bas-gauche du texte, a le long du texte, b vers le haut du texte)."""
    sw = _map_units(ctx, bg.size().width(), bg.sizeUnit(), bg.sizeMapUnitScale())
    sh = _map_units(ctx, bg.size().height(), bg.sizeUnit(), bg.sizeMapUnitScale())
    st = bg.sizeType()
    if st == QgsTextBackgroundSettings.SizeType.SizeFixed:
        bw = sw if sw > 0 else tw
        bh = sh if sh > 0 else th
    elif st == QgsTextBackgroundSettings.SizeType.SizePercent:
        bw = tw * bg.size().width() / 100.0
        bh = th * bg.size().height() / 100.0
    else:  # SizeBuffer : marge ajoutée de chaque côté du texte
        bw, bh = tw + 2 * sw, th + 2 * sh

    shape = bg.type()
    S = QgsTextBackgroundSettings.ShapeType
    if shape in (S.ShapeSquare, S.ShapeCircle):
        bw = bh = max(bw, bh)

    # Centre du texte + décalage éventuel du fond (y QGIS vers le bas)
    ca = tw / 2 + _map_units(ctx, bg.offset().x(), bg.offsetUnit(),
                             bg.offsetMapUnitScale())
    cb = th / 2 - _map_units(ctx, bg.offset().y(), bg.offsetUnit(),
                             bg.offsetMapUnitScale())

    pts = []
    if shape in (S.ShapeEllipse, S.ShapeCircle):
        for i in range(_ELLIPSE_SEGMENTS):
            t = 2 * math.pi * i / _ELLIPSE_SEGMENTS
            pts.append((bw / 2 * math.cos(t), bh / 2 * math.sin(t)))
    else:
        r = 0.0
        if bg.radii().width() > 0 or bg.radii().height() > 0:
            r = min(_map_units(ctx, bg.radii().width(), bg.radiiUnit(),
                               bg.radiiMapUnitScale()),
                    _map_units(ctx, bg.radii().height(), bg.radiiUnit(),
                               bg.radiiMapUnitScale()))
            r = max(0.0, min(r, bw / 2, bh / 2))
        hw, hh = bw / 2, bh / 2
        if r <= 0:
            pts = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
        else:
            for (kx, ky, a0) in ((hw - r, -hh + r, -90), (hw - r, hh - r, 0),
                                 (-hw + r, hh - r, 90), (-hw + r, -hh + r, 180)):
                for i in range(_ARC_SEGMENTS + 1):
                    t = math.radians(a0 + 90.0 * i / _ARC_SEGMENTS)
                    pts.append((kx + r * math.cos(t), ky + r * math.sin(t)))
    return [(ca + a, cb + b) for a, b in pts]


def _settings_for(lyr, lp):
    labeling = lyr.labeling()
    if labeling is None:
        return None
    try:
        return labeling.settings(getattr(lp, 'providerID', '') or '')
    except Exception as _err:
        errlog.ignored(_err, "dxf_label_frames._settings_for")
        return None


_HALI = {'left': -1, 'center': 0, 'right': 1}


def _hali_dd(lyr, pal, fid):
    """Alignement imposé par la donnée : avec une position définie par la
    donnée (étiquette épinglée, lbl_x / lbl_y), « Suivre le placement »
    aligne les lignes sur l'alignement horizontal défini par la donnée
    (Hali). Rend -1 / 0 / 1, ou None quand QGIS suit le côté de l'entité."""
    P = QgsPalLayerSettings.Property
    dd = pal.dataDefinedProperties()
    if not (dd.isActive(P.Hali) and dd.isActive(P.PositionX)):
        return None
    feat = lyr.getFeature(fid)
    if not feat.isValid():
        return None
    ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(lyr))
    ctx.setFeature(feat)
    x, ok = dd.valueAsDouble(P.PositionX, ctx)
    if not ok:
        return None   # pas épinglée : QGIS choisit selon le côté
    hali, _ok = dd.valueAsString(P.Hali, ctx)
    return _HALI.get((hali or '').strip().lower())


def collect_label_frames(layers, extent, scale, crs=None):
    """Habillage de chaque étiquette des couches concernées :
    {'text', 'probe', 'tw', 'th', 'bg_local', 'fill', 'stroke', 'stroke_w',
     'anchors': [(x, y)], 'callout_style': ((rgb, alpha), largeur),
     'align_mode'}.
    """
    project = QgsProject.instance()
    crs = crs or project.crs()
    dressed = layers_to_dress(layers)
    if not dressed:
        return []
    if extent is None or extent.isEmpty():
        extent = QgsRectangle()
        for lyr in dressed:
            extent.combineExtentWith(lyr.extent())
    by_id = {l.id(): l for l in dressed}

    res, ctx = _labeling_results(dressed, extent, scale, crs)

    # Point d'accroche côté entité de chaque ligne de rappel
    anchors = {}
    for c in res.calloutsWithinRectangle(extent):
        if c.layerID in by_id:
            d = c.destination()
            anchors.setdefault((c.layerID, c.featureId), []).append((d.x(), d.y()))

    frames = []
    for lp in res.allLabels():
        lyr = by_id.get(lp.layerID)
        if lyr is None or lp.isUnplaced or lp.isDiagram:
            continue
        pal = _settings_for(lyr, lp)
        if pal is None or not _is_dressed(pal):
            continue
        bg = _background(pal)
        co = pal.callout()
        axes = _label_axes(lp)
        tw, th = axes[3], axes[4]
        item = {'text': _norm(lp.labelText), 'probe': axes,
                'tw': tw, 'th': th, 'bg_local': None, 'anchors': [],
                'align_mode': pal.multilineAlign,
                'align_dd': (_hali_dd(lyr, pal, lp.featureId)
                             if pal.multilineAlign == Qgis.LabelMultiLineAlignment.FollowPlacement
                             else None)}
        if bg.enabled():
            item['bg_local'] = _background_local(ctx, bg, tw, th)
            item['fill'] = _rgb_alpha(bg.fillColor(), bg.opacity())
            item['stroke'] = _rgb_alpha(bg.strokeColor(), bg.opacity())
            item['stroke_w'] = _map_units(ctx, bg.strokeWidth(),
                                          bg.strokeWidthUnit(),
                                          bg.strokeWidthMapUnitScale())
        if co is not None and co.enabled():
            col, wid = (0, 1.0), 0.0
            sym = co.lineSymbol() if hasattr(co, 'lineSymbol') else None
            if sym is not None:
                col = _rgb_alpha(sym.color(), sym.opacity())
                sl = sym.symbolLayer(0) if sym.symbolLayerCount() else None
                if sl is not None and hasattr(sl, 'widthUnit'):
                    wid = _map_units(ctx, sl.width(), sl.widthUnit(),
                                     sl.widthMapUnitScale())
            item['callout_style'] = (col, wid)
            item['anchors'] = anchors.get((lp.layerID, lp.featureId), [])
        frames.append(item)
    return frames


# ─────────────────────────────────────────────────────────────────────────────
#  2. Où l'export a-t-il posé chaque texte ?
# ─────────────────────────────────────────────────────────────────────────────

def _mtext_index(msp):
    from .dxf_postprocess import _mtext_to_plain
    index = {}
    for mt in msp.query('MTEXT'):
        key = _norm(_mtext_to_plain(mt.text or ''))
        index.setdefault(key, []).append(mt)
    return index


def _mtext_axes(mt, tw, th):
    """Repère réel du texte dans le DXF : la rotation et le point d'attache
    du MTEXT, les dimensions mesurées par QGIS."""
    t = math.radians(float(mt.dxf.get('rotation', 0.0) or 0.0))
    ux = (math.cos(t), math.sin(t))
    uy = (-math.sin(t), math.cos(t))
    ap = int(mt.dxf.get('attachment_point', 7) or 7)
    ka = ((ap - 1) % 3) / 2.0           # 0 gauche, 0,5 centre, 1 droite
    kb = 1.0 - ((ap - 1) // 3) / 2.0    # 1 haut, 0,5 milieu, 0 bas
    ix, iy = mt.dxf.insert.x, mt.dxf.insert.y
    ox = ix - ux[0] * ka * tw - uy[0] * kb * th
    oy = iy - ux[1] * ka * tw - uy[1] * kb * th
    return (ox, oy), ux, uy, tw, th


def _match_mtext(candidates, fr):
    """MTEXT de même texte le plus proche de l'étiquette QGIS."""
    (px, py), _ux, _uy, tw, th = fr['probe']
    best, best_d = None, None
    for mt in candidates:
        (ox, oy) = _mtext_axes(mt, tw, th)[0]
        d = math.hypot(ox - px, oy - py)
        if best_d is None or d < best_d:
            best, best_d = mt, d
    if best is not None and best_d <= _MATCH_RADIUS * max(tw, th):
        return best
    return None


def _nearest_on_rect(axes, pt):
    """Point du bord du rectangle de texte le plus proche de pt (accroche
    « point le plus proche » des lignes de rappel QGIS), ou None si pt est
    dans le rectangle."""
    (ox, oy), ux, uy, tw, th = axes
    a = (pt[0] - ox) * ux[0] + (pt[1] - oy) * ux[1]
    b = (pt[0] - ox) * uy[0] + (pt[1] - oy) * uy[1]
    if 0 <= a <= tw and 0 <= b <= th:
        return None
    a = min(max(a, 0.0), tw)
    b = min(max(b, 0.0), th)
    return _to_map(axes, [(a, b)])[0]


def _alignment(mode, axes, anchors):
    """Alignement des lignes : -1 gauche, 0 centre, 1 droite.

    « Suivre le placement » : texte à droite de l'entité → aligné à gauche,
    et inversement ; l'entité est l'accroche de la ligne de rappel.
    """
    A = Qgis.LabelMultiLineAlignment
    if mode == A.Center:
        return 0
    if mode == A.Right:
        return 1
    if mode == A.FollowPlacement and anchors:
        (ox, oy), ux, uy, tw, th = axes
        cx = ox + ux[0] * tw / 2 + uy[0] * th / 2
        cy = oy + ux[1] * tw / 2 + uy[1] * th / 2
        fx, fy = anchors[0]
        along = (cx - fx) * ux[0] + (cy - fy) * ux[1]
        if abs(along) < tw / 4:
            return 0
        return -1 if along > 0 else 1
    return -1


_RE_FONT = re.compile(r'\\f([^;|]*)((?:\|[^;]*)?);')
_RE_HEIGHT = re.compile(r'\\H[0-9.]+;')
_RE_FLAG = re.compile(r'\|([bi])([01])')

# Interligne MTEXT d'AutoCAD : 5/3 × hauteur × facteur
_MTEXT_PITCH = 5.0 / 3.0
_CAD_FONT = 'Arial'
_CAD_FONT_FILE = 'arial.ttf'
_font_cache = {}


def _cad_font():
    """Police de mesure (hauteur de majuscule = 1), ou None sans ezdxf.fonts."""
    if 'f' not in _font_cache:
        try:
            from ezdxf.fonts import fonts
            _font_cache['f'] = fonts.make_font(_CAD_FONT_FILE, 1.0)
        except Exception as _err:
            errlog.ignored(_err, "dxf_label_frames._cad_font")
            _font_cache['f'] = None
    return _font_cache['f']


def _fit_mtext(mt, axes, align=-1):
    """Ramène le MTEXT dans le rectangle de texte mesuré par QGIS.

    QGIS écrit la taille de police (\\H) là où AutoCAD lit une hauteur de
    majuscule : sans correction le texte sort ~1,4 fois plus grand qu'à
    l'écran et déborde du cadre. On impose Arial (présente partout ; la
    police QGIS est souvent absente du poste CAO), on mesure chaque ligne
    avec ses métriques réelles, on réduit la hauteur jusqu'à ce que la plus
    longue tienne, puis on aligne le bloc et on reprend l'interligne QGIS.
    """
    font = _cad_font()
    raw = mt.text or ''
    m = re.search(r'\\H([0-9.]+);', raw)
    h0 = float(m.group(1)) if m else float(mt.dxf.get('char_height', 0) or 0)
    (ox, oy), ux, uy, tw, th = axes
    if font is None or h0 <= 0 or tw <= 0 or th <= 0:
        return
    # Lignes telles qu'affichées, espaces d'alignement compris (« TN   : »)
    from .dxf_postprocess import _RE_MTEXT_PARAM_CODES, _RE_MTEXT_TOGGLE
    shown = _RE_MTEXT_TOGGLE.sub('', _RE_MTEXT_PARAM_CODES.sub('', raw))
    shown = (shown.replace('\\P', '\n').replace('\\~', ' ')
             .replace('{', '').replace('}', '').replace('\\\\', '\\'))
    lines = shown.split('\n')
    widest = max((font.text_width(l) for l in lines), default=0.0)
    pitch = th / max(1, len(lines))
    h = h0
    if widest > 0:
        h = min(h, tw / widest)
    h = min(h, pitch)  # une majuscule ne dépasse pas sa ligne

    def _font(match):
        flags = dict(_RE_FLAG.findall(match.group(2) or ''))
        return f"\\f{_CAD_FONT}|b{flags.get('b', '0')}|i{flags.get('i', '0')};"
    raw = _RE_FONT.sub(_font, raw)
    raw = _RE_HEIGHT.sub(f"\\\\H{h:.4f};", raw)
    mt.text = raw
    mt.dxf.char_height = h
    mt.dxf.width = 0.0  # pas de retour à la ligne automatique
    # Point d'attache au milieu du bord gauche / centre / bord droit
    mt.dxf.attachment_point = {-1: 4, 0: 5, 1: 6}[align]
    k = (align + 1) / 2.0
    mt.dxf.insert = (ox + ux[0] * tw * k + uy[0] * th / 2,
                     oy + ux[1] * tw * k + uy[1] * th / 2)
    mt.dxf.line_spacing_style = 2  # exact
    mt.dxf.line_spacing_factor = max(0.25, min(4.0, pitch / (_MTEXT_PITCH * h)))


def _attribs(layer, rgb_alpha, width=None):
    rgb, alpha = rgb_alpha
    a = {'layer': layer, 'true_color': rgb}
    if width is not None and width > 0:
        a['const_width'] = width
    return a, alpha


# ─────────────────────────────────────────────────────────────────────────────
#  3. Écriture
# ─────────────────────────────────────────────────────────────────────────────

def add_label_frames(dxf_path, frames):
    """Ajoute fonds, contours et lignes de rappel ; retourne le nombre
    d'étiquettes habillées."""
    import ezdxf

    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    index = _mtext_index(msp)

    n_done = n_missing = 0
    for fr in frames:
        mt = _match_mtext(index.get(fr['text'], []), fr)
        if mt is None:
            # Étiquette que l'export n'a pas posée (collision, hors emprise)
            n_missing += 1
            continue
        index[fr['text']].remove(mt)
        layer = mt.dxf.layer
        axes = _mtext_axes(mt, fr['tw'], fr['th'])

        if fr['anchors']:
            col, wid = fr['callout_style']
            for anchor in fr['anchors']:
                start = _nearest_on_rect(axes, anchor)
                if start is None:
                    continue
                attrs, alpha = _attribs(layer, col, wid)
                ent = msp.add_lwpolyline([start, anchor], dxfattribs=attrs)
                if alpha < 1.0:
                    ent.transparency = 1.0 - alpha

        local = fr['bg_local']
        if local:
            ring = _to_map(axes, local)
            rgb, alpha = fr['fill']
            if alpha > 0:
                hatch = msp.add_hatch(dxfattribs={'layer': layer,
                                                  'true_color': rgb})
                hatch.paths.add_polyline_path(ring, is_closed=True)
                if alpha < 1.0:
                    hatch.transparency = 1.0 - alpha
            if fr['stroke_w'] > 0 and fr['stroke'][1] > 0:
                attrs, alpha = _attribs(layer, fr['stroke'], fr['stroke_w'])
                ent = msp.add_lwpolyline(ring, close=True, dxfattribs=attrs)
                if alpha < 1.0:
                    ent.transparency = 1.0 - alpha

        n_done += 1
        if not local:
            # Rappel seul (conduites épinglées) : le texte reste tel que
            # QgsDxfExport l'a écrit.
            continue
        # Le texte repasse au-dessus du cadre (ordre de tracé = ordre
        # d'écriture), recalé dans le rectangle que QGIS lui réserve.
        new = mt.copy()
        align = fr.get('align_dd')
        if align is None:
            align = _alignment(fr['align_mode'], axes, fr['anchors'])
        _fit_mtext(new, axes, align)
        msp.add_entity(new)
        msp.delete_entity(mt)

    doc.saveas(dxf_path)
    _log(f"Cadres d'étiquettes : {n_done} habillée(s), "
         f"{n_missing} non posée(s) par l'export.")
    return n_done


def decorer_etiquettes(dxf_path, layers, extent, scale, crs=None):
    """Point d'entrée : relève l'habillage QGIS puis l'applique au DXF."""
    frames = collect_label_frames(layers, extent, float(scale), crs)
    if not frames:
        return 0
    return add_label_frames(dxf_path, frames)
