# -*- coding: utf-8 -*-
"""14_time_periods — assignment 6 ช่วงเวลาเร่งด่วน (วันธรรมดา/เสาร์/อาทิตย์ x เช้า/เย็น)

หลัก: demand รายชั่วโมง = day_factor x (s_out x D + s_ret x Dᵀ) จาก OD รายวัน calibrated
- เช้า: ทิศบ้าน->กิจกรรม (s_out) หนัก, เย็นสลับ (transpose)
- external มีทิศในตัว (ie=ออก, ei=เข้า) -> เช้า ei หนัก, เย็น ie หนัก (share ราย period)
- ไม่ใช้ K_FACTOR — demand เป็นรายชั่วโมงตรง (BPR ใช้ capacity รายชั่วโมง)
- mode split คงที่จากโมเดลรายวัน (ไม่ re-run mode choice ราย period — จดใน LIMITATIONS)
- factor ทุกตัวใน config/time_periods.csv เป็น author-defined (ไม่มีข้อมูลนับรายชั่วโมงใน repo)
out: model/4_trip_assignment/period_{PID}.gpkg (vol_hr, voc),
     model/4_trip_assignment/transit_period_{PID}.gpkg,
     output/report/tables/{T7_time_periods.csv, T7b_transit_periods.csv},
     output/report/figures/{F7_wd_am.png, F8_wd_pm.png}
log -> output/_14.log ; รันผ่าน qpy.bat (background ~3-4 ชม. ที่ 4 workers)
"""
import os, sys, csv, json, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'scripts'))
sys.path.insert(0, os.path.join(P03, 'config'))
STATS_JSON = os.path.join(P03, 'output', '_period_stats.json')  # checkpoint ราย period

LOG = None
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

def scale_dem(dem, k):
    return {o: {d: v * k for d, v in dd.items()} for o, dd in dem.items()} if k > 0 else {}

def transpose_dem(dem):
    out = {}
    for o, dd in dem.items():
        for d, v in dd.items():
            out.setdefault(d, {})[o] = out.get(d, {}).get(o, 0.0) + v
    return out

def merge_dem(*dems):
    out = {}
    for dem in dems:
        for o, dd in dem.items():
            t = out.setdefault(o, {})
            for d, v in dd.items():
                t[d] = t.get(d, 0.0) + v
    return out

def make_layout(project, title, layers, extent, out_png, legend_layers=None, dpi=300):
    from qgis.core import (QgsPrintLayout, QgsLayoutItemMap, QgsLayoutItemLegend,
        QgsLayoutItemScaleBar, QgsLayoutItemLabel, QgsLayoutPoint, QgsLayoutSize,
        QgsUnitTypes, QgsLayoutExporter, QgsLegendStyle)
    from qgis.PyQt.QtGui import QFont
    lay = QgsPrintLayout(project); lay.initializeDefaults()
    lay.pageCollection().page(0).setPageSize('A4', 1)
    mp_ = QgsLayoutItemMap(lay); mp_.setRect(20, 20, 20, 20)
    mp_.setLayers(layers); mp_.zoomToExtent(extent)
    mp_.attemptMove(QgsLayoutPoint(10, 22, QgsUnitTypes.LayoutMillimeters))
    mp_.attemptResize(QgsLayoutSize(190, 235, QgsUnitTypes.LayoutMillimeters))
    mp_.setFrameEnabled(True); lay.addLayoutItem(mp_)
    ti = QgsLayoutItemLabel(lay); ti.setText(title)
    ti.setFont(QFont('Tahoma', 14)); ti.adjustSizeToText()
    ti.attemptMove(QgsLayoutPoint(10, 8, QgsUnitTypes.LayoutMillimeters)); lay.addLayoutItem(ti)
    lg = QgsLayoutItemLegend(lay); lg.setLinkedMap(mp_); lg.setAutoUpdateModel(False)
    root = lg.model().rootGroup(); root.clear()
    for l in (legend_layers or layers): root.addLayer(l)
    lg.setStyleFont(QgsLegendStyle.SymbolLabel, QFont('Tahoma', 8))
    lg.attemptMove(QgsLayoutPoint(12, 205, QgsUnitTypes.LayoutMillimeters))
    lg.setBackgroundEnabled(True); lay.addLayoutItem(lg)
    sb = QgsLayoutItemScaleBar(lay); sb.setLinkedMap(mp_); sb.applyDefaultSize()
    sb.setStyle('Single Box'); sb.setUnits(QgsUnitTypes.DistanceKilometers)
    sb.setUnitLabel('กม.'); sb.setUnitsPerSegment(20); sb.setNumberOfSegments(2)
    sb.attemptMove(QgsLayoutPoint(120, 250, QgsUnitTypes.LayoutMillimeters)); lay.addLayoutItem(sb)
    exp = QgsLayoutExporter(lay)
    st = QgsLayoutExporter.ImageExportSettings(); st.dpi = dpi
    exp.exportToImage(out_png, st)
    log('figure:', os.path.basename(out_png))

def quarter_periods(peaks):
    """Build normalized hourly-equivalent demand rates for 96 equal intervals."""
    import math
    groups = {}
    for p in peaks:
        groups.setdefault(p['day_group'], {})[p['peak']] = p
    with open(os.path.join(P03, 'config', 'quarter_profile.csv'), encoding='utf-8') as fh:
        anchors = list(csv.DictReader(fh))
    if [int(r['hour']) for r in anchors] != list(range(24)):
        raise ValueError('quarter_profile.csv must contain hours 0 through 23 in order')
    shapes = np.array([[float(r[k]) for k in ('am_weight', 'pm_weight')] for r in anchors])
    if not np.isfinite(shapes).all() or (shapes < 0).any():
        raise ValueError('Invalid profile weights')
    hours = np.arange(96) / 4 + 0.125
    am, pm = [np.interp(hours, np.arange(24), col, period=24) for col in shapes.T]
    result = []
    for group, pair in groups.items():
        morning, evening = pair['AM'], pair['PM']
        if morning['day_factor'] != evening['day_factor']:
            raise ValueError('Inconsistent day factor: ' + group)
        keys = ('pax_out', 'pax_ret', 'frg_share', 'ie_share', 'ei_share', 'ee_share')
        rates = {k: am * morning[k] + pm * evening[k] for k in keys}
        for bundle in [('pax_out', 'pax_ret')] + [(k,) for k in keys[2:]]:
            total = sum(rates[k].sum() for k in bundle)
            if not math.isfinite(total) or total <= 0:
                raise ValueError('Empty daily demand profile: ' + group)
            for k in bundle:
                rates[k] *= 4 / total
        for i in range(96):
            hhmm = '%02d%02d' % (i // 4, i % 4 * 15)
            result.append(dict(day_group=group, period_id=group + '_' + hhmm,
                               name_th=group + ' ' + hhmm, day_factor=morning['day_factor'],
                               **{k: rates[k][i] for k in keys}))
    return result


def main():
    from qgis.core import (QgsApplication, QgsVectorLayer, QgsProject, QgsGeometry,
        QgsPointXY, QgsProject, QgsCoordinateTransform, QgsCoordinateReferenceSystem,
        QgsSpatialIndex, QgsFeature, QgsGraduatedSymbolRenderer, QgsClassificationQuantile,
        QgsGradientColorRamp, QgsLineSymbol)
    from qgis.PyQt.QtGui import QColor
    import processing
    from processing.core.Processing import Processing
    from lib.transport_graph import build_road_graph, write_flow_gpkg
    from lib import transit_graph as tg
    from lib.params import load
    import lib.passign as passign
    import multiprocessing as _mp2
    mp = load()
    app = QgsApplication([], False); app.initQgis(); Processing.initialize()
    log('params calibrated:', mp.CALIBRATED)
    M = lambda *p: os.path.join(P03, 'model', *p)
    RT = os.path.join(P03, 'output', 'report', 'tables')
    RF = os.path.join(P03, 'output', 'report', 'figures')

    periods = list(csv.DictReader(open(os.path.join(P03, 'config', 'time_periods.csv'),
                                       encoding='utf-8')))
    for p in periods:
        for k in ('day_factor', 'pax_out', 'pax_ret', 'frg_share',
                  'ie_share', 'ei_share', 'ee_share'):
            p[k] = float(p[k])
    quarter = '--15min' in sys.argv
    checkpoint = STATS_JSON
    if quarter:
        periods = quarter_periods(periods)
        batch = os.environ.get('BMR_QUARTER_BATCH')
        if batch:
            periods = [p for p in periods if p['period_id'][:-2] == batch]
            if len(periods) != 4:
                raise ValueError('Expected four quarters for ' + batch)
        checkpoint = os.path.join(P03, 'output', '_quarter_stats.json')
        RT = os.path.join(RT, '15min')
        os.makedirs(RT, exist_ok=True)
    duration = 0.25 if quarter else 1
    log('periods:', len(periods))

    # ── กราฟ + ties ──
    net = QgsVectorLayer(os.path.join(P03, 'data', 'network', 'network_bmr.gpkg') +
                         '|layername=network_bmr', 'n', 'ogr')
    G = build_road_graph(net, directed=True)
    t0 = G.Ec.copy(); cap_hr = G.Ecap_hr.copy()
    log('graph: %d nodes %d edges' % (G.nN, G.nE))
    ties = {}
    for r in csv.DictReader(open(M('2_trip_distribution', 'ties.csv'), encoding='utf-8')):
        ties[int(r['id'])] = int(r['node'])

    # ── demand รายวัน (node-keyed) ──
    def add(dem, o, d, v):
        if v <= 0 or o == d: return
        no, nd = ties.get(o), ties.get(d)
        if no is None or nd is None or no == nd: return
        dem.setdefault(no, {})[nd] = dem.get(no, {}).get(nd, 0.0) + v
    d2d_pax = {}
    w_pcu = {m: mp.PCU[m] / mp.OCC[m] for m in ('car', 'motorcycle', 'bus')}
    for r in csv.DictReader(open(M('3_mode_choice', 'mode_split_passenger.csv'),
                                 encoding='utf-8')):
        w = w_pcu.get(r['mode'])
        if w: add(d2d_pax, int(r['orig_zone']), int(r['dest_zone']), float(r['trips']) * w)
    d2d_frg = {}
    for r in csv.DictReader(open(M('3_mode_choice', 'mode_split_freight.csv'),
                                 encoding='utf-8')):
        add(d2d_frg, int(r['orig_zone']), int(r['dest_zone']),
            float(r['trips']) * mp.FAC_FRG_ROAD)
    sp = getattr(mp, 'EXT_SCALE_PAX', 1.0); sf = getattr(mp, 'EXT_SCALE_FRG', 1.0)
    ie_pax = {}; ie_frg = {}; ei_pax = {}; ei_frg = {}; ee_pax = {}; ee_frg = {}
    for r in csv.DictReader(open(M('0_external', 'ext_zone_ie.csv'), encoding='utf-8')):
        add(ie_pax, int(r['zone_id']), int(r['station']), float(r['pax_pcu']) * sp)
        add(ie_frg, int(r['zone_id']), int(r['station']), float(r['frg_pcu']) * sf)
    for r in csv.DictReader(open(M('0_external', 'ext_zone_ei.csv'), encoding='utf-8')):
        add(ei_pax, int(r['station']), int(r['zone_id']), float(r['pax_pcu']) * sp)
        add(ei_frg, int(r['station']), int(r['zone_id']), float(r['frg_pcu']) * sf)
    for r in csv.DictReader(open(M('0_external', 'ext_ee.csv'), encoding='utf-8')):
        add(ee_pax, int(r['st_in']), int(r['st_out']), float(r['pax_pcu']) * sp)
        add(ee_frg, int(r['st_in']), int(r['st_out']), float(r['frg_pcu']) * sf)
    d2d_pax_T = transpose_dem(d2d_pax)
    d2d_frg_T = transpose_dem(d2d_frg)
    tot = lambda d: sum(v for dd in d.values() for v in dd.values())
    log('daily: d2d_pax=%.0f d2d_frg=%.0f ie=%.0f ei=%.0f ee=%.0f (pax PCU)' % (
        tot(d2d_pax), tot(d2d_frg), tot(ie_pax), tot(ei_pax), tot(ee_pax)))

    # ── transit รายวัน ──
    prm = {'VOT_GEN': mp.VOT_GEN, 'WALK_KMH': mp.WALK_KMH, 'WALK_DETOUR': mp.WALK_DETOUR,
           'TRANSFER_PENALTY_MIN': mp.TRANSFER_PENALTY_MIN,
           'STATION_SNAP_M': mp.STATION_SNAP_M}
    TN, tlines = tg.build_project_transit(P03, prm, log)
    ids = [s for s in range(len(TN.st_base)) if TN.st_base[s] >= 0]
    rail_d = {}
    for r in csv.DictReader(open(M('3_mode_choice', 'rail_od.csv'), encoding='utf-8')):
        a, b = int(r['gc_a']), int(r['gc_b'])
        if a < len(ids) and b < len(ids):
            rail_d[(ids[a], ids[b])] = rail_d.get((ids[a], ids[b]), 0.0) + float(r['trips'])
    rail_d_T = {(b, a): v for (a, b), v in rail_d.items()}

    pool = _mp2.Pool(mp.N_WORKERS, initializer=passign.init,
                     initargs=(G.Eu, G.Ev, G.Eoneway, G.edge_of, G.nN, G.nE, G.directed))

    # screenline เจ้าพระยา
    wp = [(100.494, 13.910), (100.513, 13.827), (100.490, 13.770),
          (100.514, 13.718), (100.530, 13.660), (100.590, 13.590)]
    ct = QgsCoordinateTransform(QgsCoordinateReferenceSystem('EPSG:4326'),
                                QgsCoordinateReferenceSystem('EPSG:32647'),
                                QgsProject.instance())
    sl = QgsGeometry.fromPolylineXY([ct.transform(QgsPointXY(x, y)) for x, y in wp])
    eidx = QgsSpatialIndex()
    for e in range(G.nE):
        f = QgsFeature(e + 1); f.setGeometry(G.Eg[e]); eidx.addFeature(f)
    sl_edges = [fid - 1 for fid in eidx.intersects(sl.boundingBox())
                if G.Eg[fid - 1].intersects(sl)]

    # ── loop ราย period (resume: ข้ามช่วงที่มี checkpoint + gpkg แล้ว) ──
    stats = {}
    if os.path.exists(checkpoint):
        stats = json.load(open(checkpoint, encoding='utf-8'))
        log('resume: checkpoint มีอยู่ %d ช่วง' % len(stats))
    for p in periods:
        pid = p['period_id']; df = p['day_factor']
        gp = M('4_trip_assignment', 'period_%s.gpkg' % pid)
        gt = M('4_trip_assignment', 'transit_period_%s.gpkg' % pid)
        do_road = not os.path.exists(gp)
        if pid in stats and not do_road and os.path.exists(gt):
            log('=== %s: เสร็จแล้ว (checkpoint) ข้าม ===' % pid)
            continue
        log('=== %s (%s) ===' % (pid, p['name_th']))
        pax_p = merge_dem(scale_dem(d2d_pax, df * p['pax_out']),
                          scale_dem(d2d_pax_T, df * p['pax_ret']))
        frg_p = merge_dem(scale_dem(d2d_frg, df * p['frg_share'] * 0.5),
                          scale_dem(d2d_frg_T, df * p['frg_share'] * 0.5))
        ext_pax_p = merge_dem(scale_dem(ie_pax, df * p['ie_share']),
                              scale_dem(ei_pax, df * p['ei_share']),
                              scale_dem(ee_pax, df * p['ee_share']))
        ext_frg_p = merge_dem(scale_dem(ie_frg, df * p['frg_share']),
                              scale_dem(ei_frg, df * p['frg_share']),
                              scale_dem(ee_frg, df * p['frg_share']))
        dems = [pax_p, frg_p, ext_pax_p, ext_frg_p]
        dtot = [tot(d) for d in dems]
        log('  demand PCU/hr: pax=%.0f frg=%.0f ext_pax=%.0f ext_frg=%.0f' % tuple(dtot))
        if do_road or quarter:
            xk = passign.run_assign(pool, mp.N_WORKERS, t0, dems)
            totf = np.zeros(G.nE)
            for x in xk: totf += x
            for n in range(2, mp.EQ_ITER + 1):
                t = t0 * (1.0 + mp.BPR_ALPHA * np.power(
                    np.maximum(totf, 0) / np.maximum(cap_hr, 1), mp.BPR_BETA))
                yk = passign.run_assign(pool, mp.N_WORKERS, t, dems)
                xk = [xk[i] + (1.0 / n) * (yk[i] - xk[i]) for i in range(len(xk))]
                totf = np.zeros(G.nE)
                for x in xk: totf += x
            addv = 100 * abs(sum(x.sum() for x in xk) - totf.sum()) / max(totf.sum(), 1)
            voc = totf / np.maximum(cap_hr, 1)
            fields = {'vol_hr': totf, 'voc': voc}
            if quarter:
                fields.update(vol_15min=totf * duration,
                              time_min=t0 * (1 + mp.BPR_ALPHA * voc ** mp.BPR_BETA))
            nlk = write_flow_gpkg(G, fields,
                                  M('4_trip_assignment', 'period_%s.gpkg' % pid),
                                  'period_%s' % pid)
            vkt = float((totf * G.Elen / 1000.0).sum())
            slv = float(sum(totf[e] for e in sl_edges))
            n_cong = int((voc > 0.9).sum())
        else:
            # road เสร็จจาก run ก่อน (ไม่มี checkpoint) — อ่านสถิติจาก gpkg
            log('  road มีแล้ว — อ่านสถิติจาก gpkg (additivity ยืนยันใน log run ก่อน)')
            lyr = QgsVectorLayer(gp + '|layername=period_%s' % pid, 'p', 'ogr')
            nlk = lyr.featureCount()
            vkt = 0.0; slv = 0.0; n_cong = 0
            slbb = sl.boundingBox()
            for f in lyr.getFeatures():
                v = f['vol_hr'] or 0.0
                g = f.geometry()
                vkt += v * g.length() / 1000.0
                if (f['voc'] or 0) > 0.9: n_cong += 1
                if g.boundingBox().intersects(slbb) and g.intersects(sl):
                    slv += v
            addv = 0.0
        log('  links=%d additivity=%.4f%% VKT=%.0f screenline=%.0f PCU/hr voc>0.9=%d'
            % (nlk, addv, vkt, slv, n_cong))

        # transit — สัดส่วนเดียวกับ pax ถนน: out ใช้ทิศเดิม, ret ใช้ transpose
        rail_p = {}
        for (a, b), v in rail_d.items():
            rail_p[(a, b)] = rail_p.get((a, b), 0.0) + v * df * p['pax_out']
        for (a, b), v in rail_d_T.items():
            rail_p[(a, b)] = rail_p.get((a, b), 0.0) + v * df * p['pax_ret']
        flow_t, board = tg.assign_transit(TN, rail_p)
        from qgis.core import (QgsVectorLayer as QVL, QgsField, QgsFeature as QF,
                               QgsVectorFileWriter, QgsCoordinateTransformContext)
        from qgis.PyQt.QtCore import QVariant
        lyr = QVL('LineString?crs=EPSG:32647', 't', 'memory')
        dp = lyr.dataProvider()
        dp.addAttributes([QgsField('line_id', QVariant.String),
                          QgsField('vol_hr', QVariant.Double)])
        if quarter:
            dp.addAttributes([QgsField('pax_15min', QVariant.Double)])
        lyr.updateFields()
        fs = []
        for e in range(TN.nE):
            if TN.Ekind[e] != 'track' or flow_t[e] <= 0: continue
            f = QF(lyr.fields()); f.setGeometry(TN.Eg[e])
            attrs = [TN.Eline[e], round(float(flow_t[e]), 1)]
            if quarter:
                attrs.append(float(flow_t[e]) * duration)
            f.setAttributes(attrs)
            fs.append(f)
        dp.addFeatures(fs)
        outp = M('4_trip_assignment', 'transit_period_%s.gpkg' % pid)
        if os.path.exists(outp): os.remove(outp)
        o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = 'GPKG'
        o.layerName = 'transit_period_%s' % pid
        write_result = QgsVectorFileWriter.writeAsVectorFormatV3(lyr, outp,
                                                  QgsCoordinateTransformContext(), o)
        if write_result[0] != QgsVectorFileWriter.NoError or not os.path.isfile(gp):
            raise RuntimeError('Failed to write assignment for ' + pid)
        log('  transit boardings=%.0f/hr' % sum(board.values()))
        stats[pid] = {'name': p['name_th'], 'demand': round(sum(dtot) * duration, 4 if quarter else 0),
                      'vkt': round(vkt * duration, 4 if quarter else 0), 'links': nlk, 'screenline': round(slv * duration, 4 if quarter else 0),
                      'n_cong': n_cong, 'boardings': round(sum(board.values()) * duration, 4 if quarter else 0),
                      'additivity': round(addv, 4),
                      'board': {k: round(v * duration, 4 if quarter else 1) for k, v in board.items()}}
        with open(checkpoint + '.tmp', 'w', encoding='utf-8') as fh:
            json.dump(stats, fh, ensure_ascii=False)   # checkpoint หลังทุกช่วง
        os.replace(checkpoint + '.tmp', checkpoint)
    pool.close(); pool.join()

    # ── T7 / T7b (จาก checkpoint ครบทุกช่วง) ──
    with open(os.path.join(RT, 'T7_time_periods.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh)
        headers = ['period', 'ชื่อ', 'demand_pcu_hr', 'vkt_pcu_km_hr', 'links_flow',
                    'screenline_chaophraya_pcu_hr', 'links_voc_gt_0.9',
                    'transit_boardings_hr', 'additivity_pct']
        w.writerow([h.replace('_hr', '_15min') for h in headers] if quarter else headers)
        for p in periods:
            s = stats[p['period_id']]
            w.writerow([p['period_id'], s['name'], s['demand'], s['vkt'], s['links'],
                        s['screenline'], s['n_cong'], s['boardings'], s['additivity']])
    lids = sorted({l for s in stats.values() for l in s['board']})
    with open(os.path.join(RT, 'T7b_transit_periods.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['line_id'] + [p['period_id'] for p in periods])
        for l in lids:
            w.writerow([l] + [round(stats[p['period_id']]['board'].get(l, 0.0), 4 if quarter else 0)
                              for p in periods])
    log('T7/T7b written')
    if quarter:
        app.exitQgis()
        return

    # ── F7/F8: วันธรรมดา เช้า vs เย็น ──
    proj = QgsProject.instance()
    proj.setCrs(QgsCoordinateReferenceSystem('EPSG:32647'))
    taz = QgsVectorLayer(os.path.join(P03, 'data', 'zones_taz', 'taz_bmr.gpkg') +
                         '|layername=taz_bmr', 'โซน', 'ogr')
    proj.addMapLayer(taz, False)
    from qgis.core import QgsFillSymbol
    taz.renderer().setSymbol(QgsFillSymbol.createSimple(
        {'color': '0,0,0,0', 'outline_color': '#cfd8dc', 'outline_width': '0.15'}))
    def grad_line(l, fld):
        r = QgsGraduatedSymbolRenderer(fld)
        r.setSourceSymbol(QgsLineSymbol.createSimple({'color': '#888', 'width': '0.2'}))
        r.setClassificationMethod(QgsClassificationQuantile()); r.updateClasses(l, 6)
        r.updateColorRamp(QgsGradientColorRamp(QColor('#ffd54f'), QColor('#b71c1c')))
        widths = [0.12, 0.3, 0.6, 1.0, 1.6, 2.6]
        for i, rng in enumerate(r.ranges()):
            s = rng.symbol().clone(); s.setWidth(widths[min(i, 5)])
            r.updateRangeSymbol(i, s)
        l.setRenderer(r)
    for pid, fig, ttl in [
            ('MW_AM', 'F7_mw_am.png', 'F7 จราจร ชม.เร่งด่วนเช้า กลางสัปดาห์ (PCU/ชม.)'),
            ('MW_PM', 'F8_mw_pm.png', 'F8 จราจร ชม.เร่งด่วนเย็น กลางสัปดาห์ (PCU/ชม.)'),
            ('FR_PM', 'F9_fr_pm.png', 'F9 จราจร ชม.เร่งด่วนเย็นวันศุกร์ (PCU/ชม.)')]:
        l = QgsVectorLayer(M('4_trip_assignment', 'period_%s.gpkg' % pid) +
                           '|layername=period_%s' % pid, 'จราจร %s' % pid, 'ogr')
        proj.addMapLayer(l, False); grad_line(l, 'vol_hr')
        make_layout(proj, ttl, [l, taz], taz.extent(), os.path.join(RF, fig),
                    legend_layers=[l])
    log('14_PERIODS WRITTEN')
    app.exitQgis(); log('DONE')

if __name__ == '__main__':
    import multiprocessing as _mpmain
    _mpmain.freeze_support()
    LOG = open(os.path.join(P03, 'output', '_14.log'), 'w', encoding='utf-8')
    try:
        main()
    except Exception:
        log('ERR', traceback.format_exc())
        raise
