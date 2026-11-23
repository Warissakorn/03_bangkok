# -*- coding: utf-8 -*-
"""ประกอบ bangkok_transport.qgz (รันผ่าน qpy.bat, headless)
กลุ่มเลเยอร์ (บน->ล่าง): ผลลัพธ์ / flow components / รถไฟฟ้า / โครงข่าย+external /
trip gen / โซนฐาน  — สไตล์ตามแบบ build_project.py ของ 02
log -> output/_build.log
"""
import os, csv, traceback
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from qgis.core import (QgsApplication, QgsProject, QgsVectorLayer,
    QgsCoordinateReferenceSystem, QgsGraduatedSymbolRenderer, QgsClassificationJenks,
    QgsClassificationQuantile, QgsGradientColorRamp, QgsFillSymbol, QgsLineSymbol,
    QgsMarkerSymbol, QgsCategorizedSymbolRenderer, QgsRendererCategory)
from qgis.PyQt.QtGui import QColor

LOG = open(os.path.join(P03, 'output', '_build.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

try:
    app = QgsApplication([], False); app.initQgis()
    p = QgsProject.instance(); p.clear()
    p.setCrs(QgsCoordinateReferenceSystem('EPSG:32647'))
    root = p.layerTreeRoot()

    def add(group, rel, ln, title, vis=True):
        l = QgsVectorLayer(os.path.join(P03, rel) + '|layername=' + ln, title, 'ogr')
        if not l.isValid(): log('INVALID', title); return None
        p.addMapLayer(l, False); node = group.addLayer(l)
        node.setItemVisibilityChecked(vis)
        return l
    def line(l, c, w):
        l.renderer().setSymbol(QgsLineSymbol.createSimple({'color': c, 'width': w}))
    def mark(l, c, s, ow='0.3'):
        l.renderer().setSymbol(QgsMarkerSymbol.createSimple(
            {'name': 'circle', 'color': c, 'outline_color': 'white',
             'outline_width': ow, 'size': s}))
    def fillout(l, c, w):
        l.renderer().setSymbol(QgsFillSymbol.createSimple(
            {'color': '0,0,0,0', 'outline_color': c, 'outline_width': w}))
    def grad(l, fld, c0, c1):
        r = QgsGraduatedSymbolRenderer(fld)
        r.setSourceSymbol(QgsFillSymbol.createSimple(
            {'color': '#ccc', 'outline_color': '#fff', 'outline_width': '0.1'}))
        r.setClassificationMethod(QgsClassificationJenks()); r.updateClasses(l, 5)
        r.updateColorRamp(QgsGradientColorRamp(QColor(c0), QColor(c1)))
        l.setRenderer(r)
    def grad_line(l, fld, c0, c1, widths):
        r = QgsGraduatedSymbolRenderer(fld)
        r.setSourceSymbol(QgsLineSymbol.createSimple({'color': '#888', 'width': '0.2'}))
        r.setClassificationMethod(QgsClassificationQuantile())
        r.updateClasses(l, len(widths))
        r.updateColorRamp(QgsGradientColorRamp(QColor(c0), QColor(c1)))
        for i, rng in enumerate(r.ranges()):
            s = rng.symbol().clone(); s.setWidth(widths[min(i, len(widths) - 1)])
            r.updateRangeSymbol(i, s)
        l.setRenderer(r)
    def cat_line(l, fld, cmap, width='0.9'):
        cats = [QgsRendererCategory(k, QgsLineSymbol.createSimple(
            {'color': c, 'width': width}), k) for k, c in cmap.items()]
        l.setRenderer(QgsCategorizedSymbolRenderer(fld, cats))

    lcolor = {}
    for r in csv.DictReader(open(os.path.join(P03, 'config', 'transit_lines.csv'),
                                 encoding='utf-8')):
        lcolor[r['line_id']] = r['color']

    g_res = root.addGroup('★ ผลลัพธ์หลัก (จราจร + รถไฟฟ้า)')
    g_per = root.addGroup('ช่วงเวลาเร่งด่วน 8 ชุด (PCU/ชม.)')
    g_fc = root.addGroup('Flow components (คน/สินค้า/external)')
    g_tr = root.addGroup('รถไฟฟ้า 10 สาย')
    g_net = root.addGroup('โครงข่ายถนน / สถานี external')
    g_tg = root.addGroup('Trip Generation')
    g_zone = root.addGroup('โซน TAZ / ฐาน')

    fin = add(g_res, r'model\4_trip_assignment\assigned_bmr.gpkg', 'assigned_bmr',
              '★ ปริมาณจราจรถนน calibrated (PCU/วัน)', True)
    if fin: grad_line(fin, 'vol_pcu', '#ffd54f', '#b71c1c', [0.12, 0.3, 0.6, 1.0, 1.6, 2.6])
    tl = add(g_res, r'model\4_trip_assignment\transit_loading.gpkg', 'transit_loading',
             '★ ผู้โดยสารรถไฟฟ้า (คน/วัน/ช่วง)', True)
    if tl: grad_line(tl, 'vol_day', '#b39ddb', '#4a148c', [0.4, 0.9, 1.5, 2.2, 3.0])

    periods = [(r['period_id'], r['name_th']) for r in csv.DictReader(
        open(os.path.join(P03, 'config', 'time_periods.csv'), encoding='utf-8'))]
    for pid, ttl in periods:
        l = add(g_per, r'model\4_trip_assignment\period_%s.gpkg' % pid,
                'period_%s' % pid, 'ถนน %s' % ttl, False)
        if l: grad_line(l, 'vol_hr', '#ffd54f', '#b71c1c', [0.12, 0.3, 0.6, 1.0, 1.6, 2.6])
        lt = add(g_per, r'model\4_trip_assignment\transit_period_%s.gpkg' % pid,
                 'transit_period_%s' % pid, 'รถไฟฟ้า %s' % ttl, False)
        if lt: grad_line(lt, 'vol_hr', '#b39ddb', '#4a148c', [0.4, 0.9, 1.5, 2.2, 3.0])

    fcomp = [('flowb_d2d_pax', 'ถนนภายใน-ผู้โดยสาร', '#ffa726'),
             ('flowb_d2d_frg', 'ถนนภายใน-สินค้า', '#bf360c'),
             ('flowb_ext_pax', 'external-ผู้โดยสาร (I-E/E-I/E-E)', '#5c6bc0'),
             ('flowb_ext_frg', 'external-สินค้า', '#283593')]
    for fn, title, col in fcomp:
        l = add(g_fc, r'model\4_trip_assignment\%s.gpkg' % fn, fn, title, False)
        if l: grad_line(l, 'vol_pcu', col, col, [0.15, 0.4, 0.7, 1.1, 1.7, 2.6])

    tg_ = add(g_tr, r'data\transit\transit_graph.gpkg', 'transit_graph',
              'เส้นทางรถไฟฟ้า (ตามสี)', True)
    if tg_: cat_line(tg_, 'line_id', lcolor)
    ts = add(g_tr, r'data\transit\transit_stations.gpkg', 'transit_stations',
             'สถานีรถไฟฟ้า', True)
    if ts: mark(ts, '#4a148c', '1.2')

    net = add(g_net, r'data\network\network_bmr.gpkg', 'network_bmr',
              'โครงข่ายถนน BMR', False)
    if net: line(net, '#b0bec5', '0.15')
    ex = add(g_net, r'data\external\external_stations.gpkg', 'external_stations',
             'สถานี external (cordon)', True)
    if ex: mark(ex, '#e65100', '2.6')

    tgen = add(g_tg, r'model\1_trip_generation\zone_tripgen.gpkg', 'zone_tripgen',
               'P_pax ต่อโซน', False)
    if tgen: grad(tgen, 'P_pax', '#fff3e0', '#e65100')

    taz = add(g_zone, r'data\zones_taz\taz_bmr.gpkg', 'taz_bmr', 'โซน 431 (แขวง/ตำบล)', True)
    if taz: fillout(taz, '#78909c', '0.2')
    cen = add(g_zone, r'data\zones_taz\taz_centroids_bmr.gpkg', 'taz_centroids_bmr',
              'centroid ถ่วงประชากร', False)
    if cen: mark(cen, '#37474f', '0.9')
    ac = add(g_zone, r'data\zones_taz\access_transit.gpkg', 'access_transit',
             'connector เข้าสถานี', False)
    if ac: line(ac, '#9575cd', '0.25')

    out = os.path.join(P03, 'bangkok_transport.qgz')
    p.write(out)
    log('SAVED', out)
    app.exitQgis(); log('DONE')
except Exception:
    log('ERR', traceback.format_exc())
