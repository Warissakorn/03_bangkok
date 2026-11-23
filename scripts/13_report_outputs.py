# -*- coding: utf-8 -*-
"""13_report_outputs — ตาราง T1-T6 + รูป F1-F6 (A4 300dpi) -> output/report/
T1 tripgen รายจังหวัด | T2 mode share vs เป้า | T2b boardings รายสาย vs เป้า
T3 calibration search | T4 พารามิเตอร์+ที่มา | T5 สถิติ assignment | T6 V/C top-30
F1 พื้นที่ศึกษา | F2 โครงข่ายถนน+ราง | F3 tripgen | F4 ปริมาณจราจร | F5 โหลดรถไฟฟ้า | F6 GEH
log -> output/_13.log ; รันผ่าน qpy.bat
"""
import os, sys, csv, math, shutil, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'scripts'))
sys.path.insert(0, os.path.join(P03, 'config'))
from lib.params import load
M = lambda *p: os.path.join(P03, 'model', *p)
RT = os.path.join(P03, 'output', 'report', 'tables')
RF = os.path.join(P03, 'output', 'report', 'figures')
LOG = open(os.path.join(P03, 'output', '_13.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

def geh(m, c): return math.sqrt(2 * (m - c) ** 2 / (m + c)) if (m + c) > 0 else 0.0

def make_layout(project, title, layers, extent, out_png, legend_layers=None, dpi=300):
    from qgis.core import (QgsPrintLayout, QgsLayoutItemMap, QgsLayoutItemLegend,
        QgsLayoutItemScaleBar, QgsLayoutItemLabel, QgsLayoutPoint, QgsLayoutSize,
        QgsUnitTypes, QgsLayoutExporter, QgsLegendStyle)
    from qgis.PyQt.QtGui import QFont
    lay = QgsPrintLayout(project); lay.initializeDefaults()
    page = lay.pageCollection().page(0); page.setPageSize('A4', 1)
    mp_ = QgsLayoutItemMap(lay); mp_.setRect(20, 20, 20, 20)
    mp_.setLayers(layers); mp_.zoomToExtent(extent)
    mp_.attemptMove(QgsLayoutPoint(10, 22, QgsUnitTypes.LayoutMillimeters))
    mp_.attemptResize(QgsLayoutSize(190, 235, QgsUnitTypes.LayoutMillimeters))
    mp_.setFrameEnabled(True); lay.addLayoutItem(mp_)
    ti = QgsLayoutItemLabel(lay); ti.setText(title)
    ti.setFont(QFont('Tahoma', 15)); ti.adjustSizeToText()
    ti.attemptMove(QgsLayoutPoint(10, 8, QgsUnitTypes.LayoutMillimeters)); lay.addLayoutItem(ti)
    lg = QgsLayoutItemLegend(lay); lg.setLinkedMap(mp_); lg.setAutoUpdateModel(False)
    root = lg.model().rootGroup(); root.clear()
    for l in (legend_layers or layers): root.addLayer(l)
    lg.setStyleFont(QgsLegendStyle.SymbolLabel, QFont('Tahoma', 8))
    lg.attemptMove(QgsLayoutPoint(12, 200, QgsUnitTypes.LayoutMillimeters))
    lg.setBackgroundEnabled(True); lay.addLayoutItem(lg)
    sb = QgsLayoutItemScaleBar(lay); sb.setLinkedMap(mp_); sb.applyDefaultSize()
    sb.setStyle('Single Box'); sb.setUnits(QgsUnitTypes.DistanceKilometers)
    sb.setUnitLabel('กม.'); sb.setUnitsPerSegment(20); sb.setNumberOfSegments(2)
    sb.attemptMove(QgsLayoutPoint(120, 250, QgsUnitTypes.LayoutMillimeters)); lay.addLayoutItem(sb)
    na = QgsLayoutItemLabel(lay); na.setText('▲\nN'); na.setFont(QFont('Tahoma', 13))
    na.adjustSizeToText(); na.attemptMove(QgsLayoutPoint(185, 26, QgsUnitTypes.LayoutMillimeters))
    lay.addLayoutItem(na)
    cr = QgsLayoutItemLabel(lay)
    cr.setText('CRS: EPSG:32647 (WGS84/UTM 47N) · โมเดล BMR (03_bangkok) · ข้อมูล: DATA_SOURCES.md')
    cr.setFont(QFont('Tahoma', 7)); cr.adjustSizeToText()
    cr.attemptMove(QgsLayoutPoint(10, 262, QgsUnitTypes.LayoutMillimeters)); lay.addLayoutItem(cr)
    exp = QgsLayoutExporter(lay)
    st = QgsLayoutExporter.ImageExportSettings(); st.dpi = dpi
    exp.exportToImage(out_png, st)
    log('figure:', os.path.basename(out_png))

def main():
    from qgis.core import (QgsApplication, QgsProject, QgsVectorLayer, QgsFeature,
        QgsGeometry, QgsPointXY, QgsField, QgsGraduatedSymbolRenderer,
        QgsClassificationQuantile, QgsClassificationJenks, QgsGradientColorRamp,
        QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol, QgsCategorizedSymbolRenderer,
        QgsRendererCategory, QgsCoordinateReferenceSystem)
    from qgis.PyQt.QtGui import QColor
    from qgis.PyQt.QtCore import QVariant
    mp = load()
    app = QgsApplication([], False); app.initQgis()
    os.makedirs(RT, exist_ok=True); os.makedirs(RF, exist_ok=True)
    proj = QgsProject.instance(); proj.setCrs(QgsCoordinateReferenceSystem('EPSG:32647'))
    def V(path, ln, title):
        l = QgsVectorLayer(path + '|layername=' + ln, title, 'ogr')
        if l.isValid(): proj.addMapLayer(l, False)
        else: log('INVALID layer:', path, ln)
        return l

    taz = V(os.path.join(P03, 'data', 'zones_taz', 'taz_bmr.gpkg'), 'taz_bmr', 'โซน')
    z2prov = {f['zone_id']: f['prov'] for f in taz.getFeatures()}

    # ── T1 tripgen รายจังหวัด (scale calibrated) ──
    s_pax = mp.TRIP_RATE_PAX / 2.0; s_frg = s_pax * (mp.FREIGHT_FACTOR / 0.10)
    agg = {}
    for r in csv.DictReader(open(M('1_trip_generation', 'zone_tripgen.csv'), encoding='utf-8')):
        pv = z2prov.get(int(r['zone_id']), '?')
        a = agg.setdefault(pv, [0, 0, 0.0, 0.0, 0.0])
        a[0] += float(r['pop']); a[1] += int(float(r['n_school'])); a[2] += float(r['ind_km2'])
        a[3] += float(r['P_pax']) * s_pax; a[4] += float(r['P_frg']) * s_frg
    with open(os.path.join(RT, 'T1_tripgen_by_province.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['province', 'pop', 'schools', 'ind_km2', 'P_pax_cal', 'P_frg_cal'])
        for pv in sorted(agg):
            a = agg[pv]
            w.writerow([pv, round(a[0]), a[1], round(a[2], 1), round(a[3]), round(a[4])])
    log('T1 done')

    # ── T2 mode share ──
    targets = os.path.join(P03, 'data', 'calibration', 'bmr_mode_share_targets.csv')
    with open(targets, encoding='utf-8') as fh:
        target_by_mode = {row['mode']: row['share'] for row in csv.DictReader(fh)}
    with open(M('3_mode_choice', 'mode_share_passenger.csv'), encoding='utf-8') as src, \
            open(os.path.join(RT, 'T2_mode_share.csv'), 'w', newline='', encoding='utf-8') as dst:
        writer = csv.writer(dst)
        writer.writerow(['mode', 'share_model', 'share_target'])
        for row in csv.DictReader(src):
            mode = row['mode']
            writer.writerow([mode, float(row['share_pct']) / 100, target_by_mode[mode]])
    # ── T2b boardings vs เป้า ──
    board = {r['line_id']: float(r['boardings_day']) for r in csv.DictReader(
        open(M('4_trip_assignment', 'line_boardings.csv'), encoding='utf-8'))}
    with open(os.path.join(RT, 'T2b_rail_boardings.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['group', 'lines', 'model_boardings', 'target', 'diff_pct', 'source'])
        for r in csv.DictReader(open(os.path.join(P03, 'config',
                'rail_ridership_targets.csv'), encoding='utf-8')):
            lines_g = r['lines'].split(';')
            mb = sum(board.get(l, 0.0) for l in lines_g)
            tgt = float(r['ridership_daily'])
            w.writerow([r['group_id'], r['lines'], round(mb), round(tgt),
                        round(100 * (mb - tgt) / tgt, 1), r['source']])
    log('T2/T2b done')

    # ── T3 ──
    shutil.copy(M('5_calibration', 'calibration_search.csv'),
                os.path.join(RT, 'T3_calibration_search.csv'))
    # ── T4 พารามิเตอร์+ที่มา ──
    prov_rows = [
        ('GRAVITY_BETA_PAX', mp.GRAVITY_BETA_PAX, 'calibrated: grid vs AADT BMR'),
        ('GRAVITY_BETA_FRG', mp.GRAVITY_BETA_FRG, 'calibrated: grid vs AADT BMR'),
        ('TRIP_RATE_PAX', mp.TRIP_RATE_PAX, 'calibrated: k-scale (network-visible demand)'),
        ('FREIGHT_FACTOR', mp.FREIGHT_FACTOR, 'calibrated: k-scale'),
        ('ASC', str(mp.ASC), 'calibrated: fit เข้าเป้า mode share (เป้า author-defined)'),
        ('LOGIT_THETA', mp.LOGIT_THETA, 'จากโมเดลประเทศ (uncalibrated ใน BMR)'),
        ('VOT_GEN/BIZ/BIZ_SHARE', '%s/%s/%s' % (mp.VOT_GEN, mp.VOT_BIZ, mp.BIZ_SHARE),
         'จากโมเดลประเทศ (2-segment)'),
        ('K_FACTOR', mp.K_FACTOR, 'สมมติฐานแนวปฏิบัติ (จดข้อจำกัด peak spreading)'),
        ('BPR', '%s/%s' % (mp.BPR_ALPHA, mp.BPR_BETA), 'ค่ามาตรฐาน HCM'),
        ('PCU', str(mp.PCU), 'มาตรฐาน'),
        ('OCC (คน/คัน)', str(mp.OCC), 'author-defined'),
        ('SPECIAL_ATTR', str(mp.SPECIAL_ATTR), 'author-defined (สนามบิน/ท่าเรือ)'),
        ('tolls.csv', '9 สายทาง', 'author-defined จากประกาศ กทพ./ทล. (ค่าเฉลี่ยต่อสาย)'),
        ('transit_lines.csv', '10 สาย', 'author-defined จากตารางเดินรถ/ค่าโดยสารผู้ให้บริการ'),
        ('rail_ridership_targets.csv', '8 กลุ่ม', 'author-defined จากตัวเลขเผยแพร่ ~2567'),
        ('bmr_mode_share_targets.csv', '4 โหมด', 'author-defined จากรายงาน สนข./OTP'),
        ('WorldPop pop BMR', '21.6M', 'WorldPop 2020 constrained (สูงกว่าทะเบียน ~11M — จดข้อจำกัด)'),
    ]
    with open(os.path.join(RT, 'T4_parameters.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['parameter', 'value', 'ที่มา'])
        w.writerows(prov_rows)
    log('T3/T4 done')

    # ── T5 สถิติ assignment + T6 V/C ──
    asg = V(M('4_trip_assignment', 'assigned_bmr.gpkg'), 'assigned_bmr', 'จราจร')
    vkt = 0.0; vht = 0.0; nlink = 0; voc_rows = []
    for f in asg.getFeatures():
        L = f.geometry().length() / 1000.0
        v = f['vol_pcu'] or 0
        vkt += v * L; nlink += 1
        voc_rows.append((f['voc'] or 0, v, round(L, 2)))
    voc_rows.sort(reverse=True)
    rep = open(M('5_calibration', 'calibration_report_bmr.txt'), encoding='utf-8').read() \
        if os.path.exists(M('5_calibration', 'calibration_report_bmr.txt')) else ''
    with open(os.path.join(RT, 'T5_assignment_stats.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['metric', 'value'])
        w.writerow(['links_with_flow', nlink])
        w.writerow(['VKT_pcu_km_per_day', round(vkt)])
        for ln in rep.strip().split('\n'):
            w.writerow(['report', ln])
    with open(os.path.join(RT, 'T6_voc_top30.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['voc_peak', 'vol_pcu_day', 'len_km'])
        for r in voc_rows[:30]: w.writerow([round(r[0], 3), round(r[1]), r[2]])
    log('T5/T6 done | VKT=%.0f' % vkt)

    # ── styles ──
    def grad_line(l, fld, c0, c1, widths):
        r = QgsGraduatedSymbolRenderer(fld)
        r.setSourceSymbol(QgsLineSymbol.createSimple({'color': '#888', 'width': '0.2'}))
        r.setClassificationMethod(QgsClassificationQuantile()); r.updateClasses(l, len(widths))
        r.updateColorRamp(QgsGradientColorRamp(QColor(c0), QColor(c1)))
        for i, rng in enumerate(r.ranges()):
            s = rng.symbol().clone(); s.setWidth(widths[min(i, len(widths) - 1)])
            r.updateRangeSymbol(i, s)
        l.setRenderer(r)
    def grad_fill(l, fld, c0, c1):
        r = QgsGraduatedSymbolRenderer(fld)
        r.setSourceSymbol(QgsFillSymbol.createSimple(
            {'color': '#ccc', 'outline_color': '#fff', 'outline_width': '0.1'}))
        r.setClassificationMethod(QgsClassificationJenks()); r.updateClasses(l, 5)
        r.updateColorRamp(QgsGradientColorRamp(QColor(c0), QColor(c1)))
        l.setRenderer(r)
    def cat_line(l, fld, cmap, width='1.0'):
        cats = [QgsRendererCategory(k, QgsLineSymbol.createSimple(
            {'color': c, 'width': width}), k) for k, c in cmap.items()]
        l.setRenderer(QgsCategorizedSymbolRenderer(fld, cats))
    def mark(l, c, s):
        l.renderer().setSymbol(QgsMarkerSymbol.createSimple(
            {'name': 'circle', 'color': c, 'outline_color': 'white',
             'outline_width': '0.3', 'size': s}))
    def fillout(l, c, w):
        l.renderer().setSymbol(QgsFillSymbol.createSimple(
            {'color': '0,0,0,0', 'outline_color': c, 'outline_width': w}))

    lcolor = {}
    for r in csv.DictReader(open(os.path.join(P03, 'config', 'transit_lines.csv'),
                                 encoding='utf-8')):
        lcolor[r['line_id']] = r['color']

    ext = V(os.path.join(P03, 'data', 'external', 'external_stations.gpkg'),
            'external_stations', 'สถานี external')
    tstn = V(os.path.join(P03, 'data', 'transit', 'transit_stations.gpkg'),
             'transit_stations', 'สถานีรถไฟฟ้า')
    tgraph = V(os.path.join(P03, 'data', 'transit', 'transit_graph.gpkg'),
               'transit_graph', 'เส้นทางรถไฟฟ้า')
    net = V(os.path.join(P03, 'data', 'network', 'network_bmr.gpkg'),
            'network_bmr', 'ถนน')
    tload = V(M('4_trip_assignment', 'transit_loading.gpkg'), 'transit_loading',
              'โหลดรถไฟฟ้า (คน/วัน)')
    tgen = V(M('1_trip_generation', 'zone_tripgen.gpkg'), 'zone_tripgen', 'Trip gen')
    ext_full = taz.extent()

    # F1 พื้นที่ศึกษา
    fillout(taz, '#455a64', '0.3'); mark(ext, '#e65100', '2.4'); mark(tstn, '#6a1b9a', '1.0')
    make_layout(proj, 'F1 พื้นที่ศึกษา BMR: 431 โซน + สถานี external + สถานีรถไฟฟ้า',
                [ext, tstn, taz], ext_full, os.path.join(RF, 'F1_study_area.png'))
    # F2 โครงข่าย
    net.renderer().setSymbol(QgsLineSymbol.createSimple({'color': '#b0bec5', 'width': '0.15'}))
    cat_line(tgraph, 'line_id', lcolor, '0.9')
    make_layout(proj, 'F2 โครงข่ายถนน (unclassified ขึ้นไป) + รถไฟฟ้า 10 สาย',
                [tgraph, tstn, net], ext_full, os.path.join(RF, 'F2_network.png'),
                legend_layers=[tgraph])
    # F3 tripgen
    grad_fill(tgen, 'P_pax', '#fff3e0', '#e65100')
    make_layout(proj, 'F3 Trip Generation P_pax (ฐาน) ต่อโซน',
                [tgen], ext_full, os.path.join(RF, 'F3_tripgen.png'))
    # F4 ปริมาณจราจร
    grad_line(asg, 'vol_pcu', '#ffd54f', '#b71c1c', [0.12, 0.3, 0.6, 1.0, 1.6, 2.6])
    fillout(taz, '#cfd8dc', '0.15')
    make_layout(proj, 'F4 ปริมาณจราจรถนน (PCU/วัน, calibrated)',
                [asg, taz], ext_full, os.path.join(RF, 'F4_assigned.png'),
                legend_layers=[asg])
    # F5 โหลดรถไฟฟ้า
    grad_line(tload, 'vol_day', '#b39ddb', '#4a148c', [0.4, 0.9, 1.5, 2.2, 3.0])
    make_layout(proj, 'F5 ปริมาณผู้โดยสารรถไฟฟ้า (คน/วัน/ช่วง)',
                [tload, tstn, taz], ext_full, os.path.join(RF, 'F5_transit_loading.png'),
                legend_layers=[tload])
    # F6 GEH map จาก scatter
    gl = QgsVectorLayer('Point?crs=EPSG:32647', 'GEH รายสถานี', 'memory')
    dp = gl.dataProvider()
    dp.addAttributes([QgsField('geh', QVariant.Double)]); gl.updateFields()
    fs = []
    sc = M('5_calibration', 'scatter_bmr.csv')
    if os.path.exists(sc):
        for r in csv.DictReader(open(sc, encoding='utf-8')):
            g = geh(float(r['model_total_pcu']), float(r['obs_pax_pcu']) + float(r['obs_frg_pcu']))
            f = QgsFeature(gl.fields())
            f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(float(r['x']), float(r['y']))))
            f.setAttributes([round(g, 2)]); fs.append(f)
        dp.addFeatures(fs)
        proj.addMapLayer(gl, False)
        r = QgsGraduatedSymbolRenderer('geh')
        r.setSourceSymbol(QgsMarkerSymbol.createSimple(
            {'name': 'circle', 'color': '#ccc', 'outline_color': 'white', 'size': '2.2'}))
        r.setClassificationMethod(QgsClassificationQuantile()); r.updateClasses(gl, 5)
        r.updateColorRamp(QgsGradientColorRamp(QColor('#2e7d32'), QColor('#b71c1c')))
        gl.setRenderer(r)
        make_layout(proj, 'F6 GEH รายสถานี AADT (เขียว=ดี แดง=แย่)',
                    [gl, asg, taz], ext_full, os.path.join(RF, 'F6_geh_map.png'),
                    legend_layers=[gl])
    log('13_REPORT DONE')
    app.exitQgis()

try:
    main()
except Exception:
    log('ERR', traceback.format_exc())
