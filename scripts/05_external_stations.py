# -*- coding: utf-8 -*-
"""05_external_stations — cordon + subarea extraction จากโมเดลประเทศ (อ่าน 02 อย่างเดียว)
1) reproduce demand ประเทศตาม 02/scripts/14_final_assignment.py เป๊ะ
   (district_tripgen -> scale calibrated -> gravity -> 7 components -> xK peak)
2) MSA 8 รอบ (passign 6 workers) — ทุกรอบ trace การข้าม cordon ที่เวลาเดียวกับ assignment
   (MSA = ค่าเฉลี่ย AON ทุกรอบ -> เมทริกซ์ external = ค่าเฉลี่ย trace ทุกรอบ)
3) สถานี external = จุดตัด cordon ของถนน major (cluster 500ม.; minor พับเข้าใกล้สุด)
4) เช็คความสอดคล้อง: ปริมาณข้ามต่อสถานีจาก trace vs flow ลู่เข้าบน cordon edges <= ±5%
out: data/external/external_stations.gpkg,
     model/0_external/{ext_ie.csv, ext_ei.csv, ext_ee.csv, ext_stats.txt}
log -> output/_05.log ; รันผ่าน qpy.bat (background ~1.5-3 ชม.)
"""
import os, sys, csv, traceback
import numpy as np

P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P02 = r"C:\Users\nutta\Desktop\Qgis\projects\02_thailand_transport"
# unguarded เพื่อให้ spawn worker import lib.passign ได้ (บทเรียนจาก 02)
sys.path.insert(0, os.path.join(P03, 'scripts'))
sys.path.insert(0, os.path.join(P03, 'config'))

LOG = None
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

K_FACTOR = 0.09
EQ_ITER = 8
ALPHA, BETA_BPR = 0.15, 4.0
BASE_RATE, BASE_FF = 2.0, 0.10
# จำนวน workers อ่านจาก config (model_params.N_WORKERS) ใน main()

def main():
    import importlib.util
    from qgis.core import (QgsApplication, QgsVectorLayer, QgsSpatialIndex, QgsFeature,
                           QgsGeometry, QgsPointXY, QgsField, QgsVectorFileWriter,
                           QgsCoordinateReferenceSystem, QgsCoordinateTransformContext)
    import processing
    from processing.core.Processing import Processing
    from qgis.PyQt.QtCore import QVariant
    from lib.transport_graph import build_road_graph, od_cost_matrix, gravity_furness, robust_tie
    from lib import cordon as cd
    import lib.passign as passign
    import model_params as mp3

    # calibrated params ของ 02 (โหลดจาก path ตรง กันชนกับ config ของ 03)
    spec = importlib.util.spec_from_file_location(
        'cp02', os.path.join(P02, 'config', 'calibrated_params.py'))
    cp = importlib.util.module_from_spec(spec); spec.loader.exec_module(cp)

    app = QgsApplication([], False); app.initQgis(); Processing.initialize()

    net = QgsVectorLayer(P02 + r"\data\network\network_clean.gpkg|layername=network_clean", 'n', 'ogr')
    G = build_road_graph(net, directed=True)
    log('graph: nodes=%d edges=%d' % (G.nN, G.nE))
    t0 = G.Ec.copy(); cap_hr = G.Ecap_hr.copy()

    import multiprocessing as _mp
    NW = mp3.N_WORKERS
    pool = _mp.Pool(NW, initializer=passign.init,
                    initargs=(G.Eu, G.Ev, G.Eoneway, G.edge_of, G.nN, G.nE, G.directed))
    log('pool: %d workers' % NW)

    # ── BMR polygon + inside[] ──
    adm1 = QgsVectorLayer(P02 + r"\data\boundaries\gadm41_THA.gpkg|layername=ADM_ADM_1", 'a1', 'ogr')
    rep = processing.run('native:reprojectlayer',
        {'INPUT': adm1, 'TARGET_CRS': QgsCoordinateReferenceSystem('EPSG:32647'),
         'OUTPUT': 'memory:'})['OUTPUT']
    geoms = [f.geometry() for f in rep.getFeatures() if f['NAME_1'] in mp3.BMR_PROVINCES]
    assert len(geoms) == 6, len(geoms)
    bmr = QgsGeometry.unaryUnion(geoms)
    bmr.prepareGeometry() if hasattr(bmr, 'prepareGeometry') else None
    from qgis.core import QgsGeometryEngine  # prepared engine เร็วกว่า contains ตรง
    eng = QgsGeometry.createGeometryEngine(bmr.constGet()); eng.prepareGeometry()
    inside = np.zeros(G.nN, bool)
    from qgis.core import QgsPoint
    for i in range(G.nN):
        inside[i] = eng.contains(QgsPoint(G.nxy[i][0], G.nxy[i][1]))
    log('nodes inside BMR: %d / %d (%.1f%%)' % (inside.sum(), G.nN, 100 * inside.mean()))

    # ── cordon edges -> สถานี ──
    cross = cd.find_cordon_edges(G, inside)
    log('cordon directed crossings:', len(cross))
    fidx = QgsSpatialIndex(net.getFeatures())
    fmap = {f.id(): f for f in net.getFeatures()}
    def feat_attr(e):
        u, v = int(G.Eu[e]), int(G.Ev[e])
        pm = QgsPointXY((G.nxy[u][0] + G.nxy[v][0]) / 2, (G.nxy[u][1] + G.nxy[v][1]) / 2)
        best, bd = None, 1e18
        for fid in fidx.nearestNeighbor(pm, 3):
            d = fmap[fid].geometry().distance(QgsGeometry.fromPointXY(pm))
            if d < bd: bd, best = d, fmap[fid]
        if best is None: return (None, None, None)
        gv = lambda k: (str(best[k]) if best.fields().indexOf(k) >= 0 and best[k] else None)
        return (gv('name'), gv('ref'), gv('highway'))
    stations, event = cd.cluster_stations(cross, G, feat_attr)
    log('external stations:', len(stations))
    for s in stations:
        log('  %d %s (%s) edges=%d' % (s['sid'], s['name'], s['highway'], len(s['edges'])))

    # ── demand ประเทศ (ตาม 14 เป๊ะ) ──
    cen = QgsVectorLayer(P02 + r"\data\zones_taz\district_centroids.gpkg|layername=district_centroids", 'c', 'ogr')
    dc = sorted([(f['district_id'], f.geometry().asPoint()) for f in cen.getFeatures()])
    dids = [d[0] for d in dc]; Z = len(dids); didx = {d: i for i, d in enumerate(dids)}
    cnode, reach = robust_tie(G, [p for _, p in dc])
    log('ties done (repaired=%d)' % int((np.asarray(reach) < 0.9).sum()))

    def term_nodes(gpkg, ln):
        t = processing.run('native:reprojectlayer',
            {'INPUT': QgsVectorLayer(P02 + '\\' + gpkg + '|layername=' + ln, 't', 'ogr'),
             'TARGET_CRS': QgsCoordinateReferenceSystem('EPSG:32647'),
             'OUTPUT': 'memory:'})['OUTPUT']
        tp = np.array([[f.geometry().asPoint().x(), f.geometry().asPoint().y()]
                       for f in t.getFeatures()])
        out = []
        for did, p in dc:
            d = (tp[:, 0] - p.x()) ** 2 + (tp[:, 1] - p.y()) ** 2
            k = int(np.argmin(d)); out.append(G.nearest(tp[k][0], tp[k][1]))
        return out
    rail_n = term_nodes(r"data\multimodal\rail_stations.gpkg", 'rail_stations')
    air_n = term_nodes(r"data\multimodal\airports_pts.gpkg", 'airports_pts')
    port_n = term_nodes(r"data\multimodal\ports.gpkg", 'ports')
    sea_n = term_nodes(r"data\multimodal\seaport_nodes.gpkg", 'seaport_nodes')
    log('terminal nodes tied')

    P = {'pax': np.zeros(Z), 'frg': np.zeros(Z)}; A = {'pax': np.zeros(Z), 'frg': np.zeros(Z)}
    for r in csv.DictReader(open(P02 + r"\model\1_trip_generation\district_tripgen.csv", encoding='utf-8')):
        i = didx[int(r['district_id'])]
        P['pax'][i] = float(r['P_pax']); A['pax'][i] = float(r['A_pax'])
        P['frg'][i] = float(r['P_frg']); A['frg'][i] = float(r['A_frg'])
    s_pax = cp.TRIP_RATE_PAX / BASE_RATE
    s_frg = s_pax * (cp.FREIGHT_FACTOR / BASE_FF)
    P['pax'] *= s_pax; A['pax'] *= s_pax; P['frg'] *= s_frg; A['frg'] *= s_frg
    log('scaled tripgen: pax=%.0f frg=%.0f' % (P['pax'].sum(), P['frg'].sum()))

    cost = od_cost_matrix(G, cnode)
    T_pax = gravity_furness(P['pax'], A['pax'], cost, cp.BETA_PAX)
    T_frg = gravity_furness(P['frg'], A['frg'], cost, cp.BETA_FRG)
    log('gravity done: pax=%.0f frg=%.0f' % (T_pax.sum(), T_frg.sum()))

    shp, shf = cp.SHARE_PAX, cp.SHARE_FRG
    def d2d(T, fac):
        dem = {}
        for i in range(Z):
            row = T[i] * fac; d = dem.setdefault(cnode[i], {})
            for j in range(Z):
                if row[j] > 0 and i != j:
                    d[cnode[j]] = d.get(cnode[j], 0.0) + row[j]
        return dem
    def ae(T, tnodes, share, pcu):
        dem = {}; oi = T.sum(1) * share * pcu; ii = T.sum(0) * share * pcu
        for i in range(Z):
            if oi[i] > 0:
                dem.setdefault(cnode[i], {}).setdefault(tnodes[i], 0.0)
                dem[cnode[i]][tnodes[i]] += oi[i]
            if ii[i] > 0:
                dem.setdefault(tnodes[i], {}).setdefault(cnode[i], 0.0)
                dem[tnodes[i]][cnode[i]] += ii[i]
        return dem
    comp = [
        ('d2d_pax', d2d(T_pax, cp.FAC_PAX_ROAD)),
        ('d2d_frg', d2d(T_frg, cp.FAC_FRG_ROAD)),
        ('ae_rail_pax', ae(T_pax, rail_n, shp.get('rail', 0), 1.0)),
        ('ae_rail_frg', ae(T_frg, rail_n, shf.get('rail', 0), 2.0)),
        ('ae_air_pax', ae(T_pax, air_n, shp.get('air', 0), 1.0)),
        ('ae_water_pax', ae(T_pax, port_n, shp.get('water', 0), 1.0)),
        ('ae_water_frg', ae(T_frg, sea_n, shf.get('water', 0), 2.0)),
    ]
    PAX_COMP = {0, 2, 4, 5}
    def scale_dem(dem, k):
        return {o: {d: v * k for d, v in dd.items()} for o, dd in dem.items()}
    peak_dems = [scale_dem(dem, K_FACTOR) for _, dem in comp]
    log('demand built: %d components' % len(comp))

    # ── MSA + trace ทุกรอบ ──
    accum = cd.ExtAccum(len(comp))
    def total_of(xs):
        s = np.zeros(G.nE)
        for a in xs: s += a
        return s
    xk = passign.run_assign(pool, NW, t0, peak_dems)
    cd.trace_pass(G, t0, peak_dems, event, inside, accum)
    tot = total_of(xk)
    log('iter 1 maxpeak=%.0f | trace ie=%.0f ei=%.0f ee=%.0f' % (
        tot.max(), accum.stats['ie'], accum.stats['ei'], accum.stats['ee']))
    for n in range(2, EQ_ITER + 1):
        t = t0 * (1.0 + ALPHA * np.power(np.maximum(tot, 0) / np.maximum(cap_hr, 1), BETA_BPR))
        yk = passign.run_assign(pool, NW, t, peak_dems)
        cd.trace_pass(G, t, peak_dems, event, inside, accum)
        xk = [xk[i] + (1.0 / n) * (yk[i] - xk[i]) for i in range(len(xk))]
        tot = total_of(xk)
        gap = np.abs(total_of(yk) - tot).sum() / max(tot.sum(), 1)
        log('iter %d gap=%.4f maxpeak=%.0f' % (n, gap, tot.max()))
    pool.close(); pool.join()

    # ── เฉลี่ยรอบ + แปลงเป็นรายวัน ──
    W = 1.0 / (EQ_ITER * K_FACTOR)   # peak-สะสม 8 รอบ -> รายวันเฉลี่ย
    node2d = {}                      # node -> [district index] (อาจแชร์ node)
    for i in range(Z):
        node2d.setdefault(cnode[i], []).append(i)
    n_share = sum(1 for v in node2d.values() if len(v) > 1)
    log('cnode ที่แชร์กันหลายอำเภอ:', n_share)
    term_nodes_set = set()
    for arr in [rail_n, air_n, port_n, sea_n]:
        term_nodes_set.update(arr)
    sid_of = {i: s['sid'] for i, s in enumerate(stations)}

    def agg(mats):
        """รวม components -> {key: [pax, frg]} (รายวัน)"""
        out = {}
        for ki, m in enumerate(mats):
            col = 0 if ki in PAX_COMP else 1
            for key, v in m.items():
                r = out.setdefault(key, [0.0, 0.0])
                r[col] += v * W
        return out
    ie = agg(accum.ie); ei = agg(accum.ei); ee = agg(accum.ee)

    def ident_rows(node, vp, vf, weights):
        """แตกค่าที่ node เป็นรายอำเภอ (ถ้าแชร์ node แบ่งตามน้ำหนัก P/A)
        ถ้าไม่ใช่ cnode -> terminal ('term')"""
        if node in node2d:
            idxs2 = node2d[node]
            wp = np.array([max(weights['pax'][i], 1e-9) for i in idxs2]); wp /= wp.sum()
            wf = np.array([max(weights['frg'][i], 1e-9) for i in idxs2]); wf /= wf.sum()
            return [('dist', dids[i], vp * wp[k], vf * wf[k])
                    for k, i in enumerate(idxs2)]
        return [('term', node, vp, vf)]

    E = lambda f: os.path.join(P03, 'model', '0_external', f)
    with open(E('ext_ie.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['kind', 'key', 'x', 'y', 'station', 'pax_pcu', 'frg_pcu'])
        for (on, st), (vp, vf) in sorted(ie.items()):
            x, y = G.nxy[on]
            for kind, key, p_, f_ in ident_rows(on, vp, vf, P):
                w.writerow([kind, key, round(x, 1), round(y, 1), sid_of[st],
                            round(p_, 3), round(f_, 3)])
    with open(E('ext_ei.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['kind', 'key', 'x', 'y', 'station', 'pax_pcu', 'frg_pcu'])
        for (st, dn), (vp, vf) in sorted(ei.items()):
            x, y = G.nxy[dn]
            for kind, key, p_, f_ in ident_rows(dn, vp, vf, A):
                w.writerow([kind, key, round(x, 1), round(y, 1), sid_of[st],
                            round(p_, 3), round(f_, 3)])
    with open(E('ext_ee.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['st_in', 'st_out', 'pax_pcu', 'frg_pcu'])
        for (si, so), (vp, vf) in sorted(ee.items()):
            w.writerow([sid_of[si], sid_of[so], round(vp, 3), round(vf, 3)])
    st = accum.stats
    log('daily PCU: ii(drop)=%.0f ie=%.0f ei=%.0f ee=%.0f bypass=%.0f unreach=%.0f lost=%.0f'
        % tuple(st[k] * W for k in ['ii', 'ie', 'ei', 'ee', 'bypass', 'unreach', 'lost']))

    # ── เช็คความสอดคล้องต่อสถานี (trace vs flow ลู่เข้า) ──
    lines_rep = []
    npass = nfail = 0
    for i, s in enumerate(stations):
        model = sum(float(xk[k][e]) for k in range(len(comp)) for e in s['edges'])
        trace = accum.station_cross.get(i, 0.0) / EQ_ITER
        if model < 50:   # สถานีเล็กมาก ข้าม tolerance
            lines_rep.append('  %d %s: model=%.0f trace=%.0f (เล็ก ข้าม)' %
                             (s['sid'], s['name'], model, trace))
            continue
        d = abs(trace - model) / model * 100
        okf = d <= 5.0
        npass += okf; nfail += (not okf)
        lines_rep.append('  %d %s: model=%.0f trace=%.0f diff=%.2f%% %s' %
                         (s['sid'], s['name'], model, trace, d, 'OK' if okf else 'FAIL'))
    log('CHECK cordon consistency: pass=%d fail=%d (±5%%)' % (npass, nfail))
    for L in lines_rep: log(L)
    with open(E('ext_stats.txt'), 'w', encoding='utf-8') as fh:
        fh.write('daily PCU: ' + ' '.join('%s=%.0f' % (k, st[k] * W) for k in st) + '\n')
        fh.write('consistency pass=%d fail=%d\n' % (npass, nfail))
        fh.write('\n'.join(lines_rep))

    # ── external_stations.gpkg ──
    lyr = QgsVectorLayer('Point?crs=EPSG:32647', 'external_stations', 'memory')
    dp = lyr.dataProvider()
    dp.addAttributes([QgsField('sid', QVariant.Int), QgsField('name', QVariant.String),
                      QgsField('highway', QVariant.String), QgsField('n_edges', QVariant.Int),
                      QgsField('cross_daily', QVariant.Double)])
    lyr.updateFields()
    fs = []
    for i, s in enumerate(stations):
        f = QgsFeature(lyr.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(s['x'], s['y'])))
        f.setAttributes([s['sid'], s['name'], s['highway'], len(s['edges']),
                         round(accum.station_cross.get(i, 0.0) * W, 1)])
        fs.append(f)
    dp.addFeatures(fs)
    outp = os.path.join(P03, 'data', 'external', 'external_stations.gpkg')
    if os.path.exists(outp): os.remove(outp)
    o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = 'GPKG'
    o.layerName = 'external_stations'
    QgsVectorFileWriter.writeAsVectorFormatV3(lyr, outp, QgsCoordinateTransformContext(), o)
    log('external_stations.gpkg:', len(fs))
    log('05_EXTERNAL WRITTEN')   # marker ก่อน exitQgis
    app.exitQgis(); log('DONE')

if __name__ == '__main__':
    import multiprocessing as _mpmain
    _mpmain.freeze_support()
    LOG = open(os.path.join(P03, 'output', '_05.log'), 'w', encoding='utf-8')
    try:
        main()
    except Exception:
        log('ERR', traceback.format_exc())
