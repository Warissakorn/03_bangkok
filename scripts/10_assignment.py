# -*- coding: utf-8 -*-
"""10_assignment — multi-path per-component MSA (แบบ 14 ของ 02) + โหลดรถไฟฟ้า
4 components ถนน (daily -> peak xK):
  1 d2d_pax_ii : mode_split car/mc/bus -> PCU ด้วย OCC+PCU
  2 d2d_frg_ii : od_freight x FAC_FRG_ROAD
  3 ext_pax    : I-E + E-I + E-E (PCU จาก 05/06 โดยตรง)
  4 ext_frg
additivity: sum(components) = total เป๊ะ (linear ทุกรอบ)
รถไฟฟ้า: AON rail_od.csv บน TransitNet -> โหลดต่อ edge + boardings ต่อสาย
out: model/4_trip_assignment/{assigned_bmr.gpkg, flowb_*.gpkg,
     transit_loading.gpkg, line_boardings.csv}
log -> output/_10.log ; รันผ่าน qpy.bat (background)
สคริปต์นี้ import ค่า calibrated จาก config/calibrated_params.py ถ้ามี (หลังขั้น 11)
"""
import os, sys, csv, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'scripts'))
sys.path.insert(0, os.path.join(P03, 'config'))

LOG = None
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

def load_params():
    from lib.params import load
    mp = load()
    return mp, mp.CALIBRATED

def build_demands(mp, ties):
    """คืน (names, daily_demand_dicts) — node-keyed"""
    M = lambda *p: os.path.join(P03, 'model', *p)
    node = ties
    def add(dem, o, d, v):
        if v <= 0 or o == d: return
        no, nd = node.get(o), node.get(d)
        if no is None or nd is None or no == nd: return
        dem.setdefault(no, {})[nd] = dem.get(no, {}).get(nd, 0.0) + v
    d2d_pax = {}
    w_pcu = {m: mp.PCU[m] / mp.OCC[m] for m in ('car', 'motorcycle', 'bus')}
    for r in csv.DictReader(open(M('3_mode_choice', 'mode_split_passenger.csv'), encoding='utf-8')):
        w = w_pcu.get(r['mode'])
        if w:
            add(d2d_pax, int(r['orig_zone']), int(r['dest_zone']), float(r['trips']) * w)
    d2d_frg = {}
    for r in csv.DictReader(open(M('3_mode_choice', 'mode_split_freight.csv'), encoding='utf-8')):
        add(d2d_frg, int(r['orig_zone']), int(r['dest_zone']),
            float(r['trips']) * mp.FAC_FRG_ROAD)
    sp = getattr(mp, 'EXT_SCALE_PAX', 1.0); sf = getattr(mp, 'EXT_SCALE_FRG', 1.0)
    ext_pax = {}; ext_frg = {}
    for r in csv.DictReader(open(M('0_external', 'ext_zone_ie.csv'), encoding='utf-8')):
        add(ext_pax, int(r['zone_id']), int(r['station']), float(r['pax_pcu']) * sp)
        add(ext_frg, int(r['zone_id']), int(r['station']), float(r['frg_pcu']) * sf)
    for r in csv.DictReader(open(M('0_external', 'ext_zone_ei.csv'), encoding='utf-8')):
        add(ext_pax, int(r['station']), int(r['zone_id']), float(r['pax_pcu']) * sp)
        add(ext_frg, int(r['station']), int(r['zone_id']), float(r['frg_pcu']) * sf)
    for r in csv.DictReader(open(M('0_external', 'ext_ee.csv'), encoding='utf-8')):
        add(ext_pax, int(r['st_in']), int(r['st_out']), float(r['pax_pcu']) * sp)
        add(ext_frg, int(r['st_in']), int(r['st_out']), float(r['frg_pcu']) * sf)
    return (['flowb_d2d_pax', 'flowb_d2d_frg', 'flowb_ext_pax', 'flowb_ext_frg'],
            [d2d_pax, d2d_frg, ext_pax, ext_frg])

def run(tag, out_prefix=''):
    """แกนหลัก — เรียกซ้ำได้จาก 12 (tag ใส่ในรายงาน)"""
    from qgis.core import QgsApplication, QgsVectorLayer
    import processing
    from processing.core.Processing import Processing
    from lib.transport_graph import build_road_graph, write_flow_gpkg
    from lib import transit_graph as tg
    import lib.passign as passign
    import multiprocessing as _mp2
    mp, calibrated = load_params()
    app = QgsApplication([], False); app.initQgis(); Processing.initialize()
    log('params calibrated:', calibrated)

    net = QgsVectorLayer(os.path.join(P03, 'data', 'network', 'network_bmr.gpkg') +
                         '|layername=network_bmr', 'n', 'ogr')
    G = build_road_graph(net, directed=True)
    t0 = G.Ec.copy(); cap_hr = G.Ecap_hr.copy()
    log('graph: %d nodes %d edges' % (G.nN, G.nE))
    ties = {}
    for r in csv.DictReader(open(os.path.join(P03, 'model', '2_trip_distribution',
                                              'ties.csv'), encoding='utf-8')):
        ties[int(r['id'])] = int(r['node'])
    names, dems = build_demands(mp, ties)
    for nm, d in zip(names, dems):
        tot = sum(v for dd in d.values() for v in dd.values())
        log('  %s: %.0f PCU/วัน (%d origins)' % (nm, tot, len(d)))
    peak = [{o: {d: v * mp.K_FACTOR for d, v in dd.items()} for o, dd in dem.items()}
            for dem in dems]

    pool = _mp2.Pool(mp.N_WORKERS, initializer=passign.init,
                     initargs=(G.Eu, G.Ev, G.Eoneway, G.edge_of, G.nN, G.nE, G.directed))
    def total_of(xs):
        s = np.zeros(G.nE)
        for a in xs: s += a
        return s
    xk = passign.run_assign(pool, mp.N_WORKERS, t0, peak)
    tot = total_of(xk)
    log('iter 1 maxpeak=%.0f' % tot.max())
    for n in range(2, mp.EQ_ITER + 1):
        t = t0 * (1.0 + mp.BPR_ALPHA * np.power(np.maximum(tot, 0) /
                                                np.maximum(cap_hr, 1), mp.BPR_BETA))
        yk = passign.run_assign(pool, mp.N_WORKERS, t, peak)
        xk = [xk[i] + (1.0 / n) * (yk[i] - xk[i]) for i in range(len(xk))]
        tot = total_of(xk)
        gap = np.abs(total_of(yk) - tot).sum() / max(tot.sum(), 1)
        log('iter %d gap=%.4f maxpeak=%.0f' % (n, gap, tot.max()))
    pool.close(); pool.join()

    flows = [x / mp.K_FACTOR for x in xk]
    total = total_of(flows)
    M4 = lambda f: os.path.join(P03, 'model', '4_trip_assignment', out_prefix + f)
    for nm, fl in zip(names, flows):
        nl = write_flow_gpkg(G, {'vol_pcu': fl}, M4(nm + '.gpkg'), nm)
        log('%s: links=%d รวม %.0f PCU-link' % (nm, nl, fl.sum()))
    voc = tot / np.maximum(cap_hr, 1)
    write_flow_gpkg(G, {'vol_pcu': total, 'vol_peak': tot, 'voc': voc},
                    M4('assigned_bmr.gpkg'), 'assigned_bmr')
    addv = 100 * abs(sum(f.sum() for f in flows) - total.sum()) / max(total.sum(), 1)
    log('CHECK additivity diff = %.6f%% %s' % (addv, 'OK' if addv <= 0.01 else 'FAIL'))

    # (ตรวจ expressway flow ใน validation ด้านล่าง — ใช้ field highway จริง
    #  เฉพาะใน BMR; Espd ใช้ไม่ได้เพราะเป็นความเร็วประสิทธิผลที่ toll กดต่ำ)

    # ── โหลดรถไฟฟ้า ──
    prm = {'VOT_GEN': mp.VOT_GEN, 'WALK_KMH': mp.WALK_KMH, 'WALK_DETOUR': mp.WALK_DETOUR,
           'TRANSFER_PENALTY_MIN': mp.TRANSFER_PENALTY_MIN, 'STATION_SNAP_M': mp.STATION_SNAP_M}
    TN, lines = tg.build_project_transit(P03, prm, log)
    ids = [s for s in range(len(TN.st_base)) if TN.st_base[s] >= 0]
    dem_t = {}
    for r in csv.DictReader(open(os.path.join(P03, 'model', '3_mode_choice', 'rail_od.csv'),
                                 encoding='utf-8')):
        a, b = int(r['gc_a']), int(r['gc_b'])
        if a < len(ids) and b < len(ids):
            dem_t[(ids[a], ids[b])] = dem_t.get((ids[a], ids[b]), 0.0) + float(r['trips'])
    flow_t, board = tg.assign_transit(TN, dem_t)
    lcolor = {ln['line_id']: ln['color'] for ln in lines}
    from qgis.core import (QgsVectorLayer as QVL, QgsField, QgsFeature,
                           QgsVectorFileWriter, QgsCoordinateTransformContext)
    from qgis.PyQt.QtCore import QVariant
    lyr = QVL('LineString?crs=EPSG:32647', 'transit_loading', 'memory')
    dp = lyr.dataProvider()
    dp.addAttributes([QgsField('line_id', QVariant.String), QgsField('color', QVariant.String),
                      QgsField('vol_day', QVariant.Double)])
    lyr.updateFields()
    fs = []
    for e in range(TN.nE):
        if TN.Ekind[e] != 'track' or flow_t[e] <= 0: continue
        f = QgsFeature(lyr.fields()); f.setGeometry(TN.Eg[e])
        f.setAttributes([TN.Eline[e], lcolor.get(TN.Eline[e], '#888'),
                         round(float(flow_t[e]), 1)])
        fs.append(f)
    dp.addFeatures(fs)
    outp = M4('transit_loading.gpkg')
    if os.path.exists(outp): os.remove(outp)
    o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = 'GPKG'
    o.layerName = 'transit_loading'
    QgsVectorFileWriter.writeAsVectorFormatV3(lyr, outp, QgsCoordinateTransformContext(), o)
    with open(M4('line_boardings.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['line_id', 'boardings_day'])
        for lid in sorted(board):
            w.writerow([lid, round(board[lid])])
    log('transit: loaded edges=%d, boardings รวม=%.0f/วัน' % (
        len(fs), sum(board.values())))
    for lid in sorted(board):
        log('  %s: %.0f' % (lid, board[lid]))

    # ── validation vs AADT (สถานี DOH ใน BMR จาก 02) ──
    from qgis.core import (QgsSpatialIndex, QgsGeometry, QgsPointXY, QgsProject,
                           QgsCoordinateTransform, QgsCoordinateReferenceSystem)
    from lib.transport_graph import fit_stats
    aadt = QVL(os.path.join(mp.P02, 'model', '5_calibration', 'aadt_points.gpkg') +
               '|layername=aadt_points', 'a', 'ogr')
    taz = QVL(os.path.join(P03, 'data', 'zones_taz', 'taz_bmr.gpkg') +
              '|layername=taz_bmr', 'z', 'ogr')
    bmr = QgsGeometry.unaryUnion([f.geometry() for f in taz.getFeatures()])
    eidx = QgsSpatialIndex()
    for e in range(G.nE):
        f = QgsFeature(e + 1); f.setGeometry(G.Eg[e]); eidx.addFeature(f)
    F_pax = flows[0] + flows[2]; F_frg = flows[1] + flows[3]
    rows = []; mt = []; ot = []; mpx = []; opx = []; mf = []; of_ = []
    n_in = 0
    SNAP_SPD_MIN = 48.0   # snap เฉพาะถนนสายหลัก (สอดคล้อง 11_calibrate)
    for f in aadt.getFeatures():
        p = f.geometry()
        if not bmr.intersects(p): continue
        n_in += 1
        best = None; bd = 1e18
        for fid in eidx.nearestNeighbor(p.asPoint(), 25):
            if G.Espd[fid - 1] < SNAP_SPD_MIN: continue
            d = G.Eg[fid - 1].distance(p)
            if d < bd: bd = d; best = fid - 1
        if best is None or bd > mp.SNAP_TOL_M or total[best] <= 0: continue
        rows.append([f['route'], f['km'], round(bd, 0), round(f['aadt']),
                     round(f['pax_pcu']), round(f['frg_pcu']),
                     round(total[best], 1), round(F_pax[best], 1), round(F_frg[best], 1),
                     round(p.asPoint().x(), 1), round(p.asPoint().y(), 1)])
        mt.append(total[best]); ot.append(f['pax_pcu'] + f['frg_pcu'])
        mpx.append(F_pax[best]); opx.append(f['pax_pcu'])
        mf.append(F_frg[best]); of_.append(f['frg_pcu'])
    M5 = lambda f: os.path.join(P03, 'model', '5_calibration', f)
    with open(M5('scatter_bmr.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['route', 'km', 'snap_m', 'obs_aadt_veh', 'obs_pax_pcu', 'obs_frg_pcu',
                    'model_total_pcu', 'model_pax_pcu', 'model_frg_pcu', 'x', 'y'])
        w.writerows(rows)
    if mt:
        st_t = fit_stats(mt, ot); st_p = fit_stats(mpx, opx); st_f = fit_stats(mf, of_)
        rep = ('=== BMR assignment (%s) vs AADT 2569 | in-BMR=%d snapped=%d ===\n'
               'TOTAL : k=%.4g GEH<5=%.1f%% GEH<10=%.1f%% medGEH=%.1f R2=%.3f RMSE=%.0f\n'
               'PAX   : k=%.4g GEH<5=%.1f%% GEH<10=%.1f%% medGEH=%.1f R2=%.3f RMSE=%.0f\n'
               'FRG   : k=%.4g GEH<5=%.1f%% GEH<10=%.1f%% medGEH=%.1f R2=%.3f RMSE=%.0f\n' % (
                   tag, n_in, len(rows),
                   st_t['k'], st_t['geh5'], st_t['geh10'], st_t['median_geh'], st_t['r2'], st_t['rmse'],
                   st_p['k'], st_p['geh5'], st_p['geh10'], st_p['median_geh'], st_p['r2'], st_p['rmse'],
                   st_f['k'], st_f['geh5'], st_f['geh10'], st_f['median_geh'], st_f['r2'], st_f['rmse']))
        open(M5('calibration_report_bmr.txt'), 'w', encoding='utf-8').write(rep)
        log(rep)

    # ── expressway ต้องมี flow (โจทย์หลักที่แก้จากโมเดลประเทศ) ──
    mw_edges = set()
    hw_i = net.fields().indexOf('highway')
    for f in net.getFeatures():
        if str(f['highway']) not in ('motorway', 'motorway_link'): continue
        g = f.geometry()
        pm = g.interpolate(g.length() / 2.0)
        best = None; bd = 1e18
        for fid in eidx.nearestNeighbor(pm.asPoint(), 4):
            d = G.Eg[fid - 1].distance(pm)
            if d < bd: bd = d; best = fid - 1
        if best is not None and bd <= 30.0:
            mw_edges.add(best)
    mw_in = [e for e in mw_edges if bmr.intersects(G.Eg[e])]
    if mw_in:
        vols = np.array([total[e] for e in mw_in])
        pos = float((vols > 0).mean()) * 100
        log('CHECK expressway/motorway ใน BMR: edges=%d, flow>0 = %.1f%%, '
            'mean=%.0f median=%.0f PCU/วัน %s' % (
                len(mw_in), pos, vols.mean(), np.median(vols),
                'OK' if pos >= 80 else 'WARN'))
    else:
        log('CHECK expressway ใน BMR: ไม่พบ edges WARN')

    # ── screenline เจ้าพระยา (จุดคร่าวๆ ตามลำน้ำ; ตัวเลขรายงาน ไม่มีเป้าเทียบ) ──
    wp = [(100.494, 13.910), (100.513, 13.827), (100.490, 13.770),
          (100.514, 13.718), (100.530, 13.660), (100.590, 13.590)]
    ct = QgsCoordinateTransform(QgsCoordinateReferenceSystem('EPSG:4326'),
                                QgsCoordinateReferenceSystem('EPSG:32647'),
                                QgsProject.instance())
    sl = QgsGeometry.fromPolylineXY([ct.transform(QgsPointXY(x, y)) for x, y in wp])
    cross_v = 0.0; cross_n = 0
    for fid in eidx.intersects(sl.boundingBox()):
        e = fid - 1
        if G.Eg[e].intersects(sl) and total[e] > 0:
            cross_v += total[e]; cross_n += 1
    log('screenline เจ้าพระยา: %d links, %.0f PCU/วัน (สองทิศรวม)' % (cross_n, cross_v))

    log('10_ASSIGN %s WRITTEN' % tag)
    app.exitQgis(); log('DONE')

if __name__ == '__main__':
    import multiprocessing as _mpmain
    _mpmain.freeze_support()
    LOG = open(os.path.join(P03, 'output', '_10.log'), 'w', encoding='utf-8')
    try:
        run('v1')
    except Exception:
        log('ERR', traceback.format_exc())
