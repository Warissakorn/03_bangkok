# -*- coding: utf-8 -*-
"""11_calibrate — สอบเทียบ BMR (แบบ 13 ของ 02)
A) grid search beta (pax 7 x frg 3) — assign AON ครั้งเดียว 12 demands (linearity:
   flow(bp,bf) = pax_flow[bp] + frg_flow[bf] + ext คงที่) เทียบ AADT ใน BMR
   -> เลือก beta ด้วย R2 ของ total หลัง k-scale รายสตรีม; k -> TRIP_RATE/FREIGHT_FACTOR
B) ASC fit: mode choice ซ้ำ 6 รอบ ปรับ ASC_m += (1/theta) ln(share_model/share_target)
   เข้าเป้า bmr_mode_share_targets.csv (car = ฐาน ASC 0)
out: config/calibrated_params.py, model/5_calibration/{calibration_search.csv,
     mode_share_calibrated.csv}
log -> output/_11.log ; รันผ่าน qpy.bat (background)
"""
import os, sys, csv, math, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'scripts'))
sys.path.insert(0, os.path.join(P03, 'config'))

LOG = None
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()
BASE_RATE, BASE_FF = 2.0, 0.10
GRID_BP = [0.01, 0.02, 0.035, 0.05, 0.08, 0.12]
GRID_BF = [0.005, 0.008, 0.02, 0.05]
SNAP_SPD_MIN = 48.0   # snap AADT เฉพาะ edge ความเร็ว >= (กันติดถนนเล็กขนานทางหลวง;
                      # 48 = สูงกว่า tertiary 45 แต่ต่ำกว่าทางด่วนที่โดน toll ลด v_eff)

def main():
    from qgis.core import (QgsApplication, QgsVectorLayer, QgsSpatialIndex, QgsFeature,
                           QgsGeometry)
    from lib.transport_graph import build_road_graph, gravity_furness, fit_stats
    from lib import transit_graph  # noqa (ensure importable)
    import lib.passign as passign
    import multiprocessing as _mp2
    import model_params as mp    # ฐานเสมอ (ไม่ override)
    app = QgsApplication([], False); app.initQgis()
    M = lambda *p: os.path.join(P03, 'model', *p)

    # ── inputs ──
    net = QgsVectorLayer(os.path.join(P03, 'data', 'network', 'network_bmr.gpkg') +
                         '|layername=network_bmr', 'n', 'ogr')
    G = build_road_graph(net, directed=True)
    t0 = G.Ec.copy()
    log('graph: %d nodes %d edges' % (G.nN, G.nE))
    ties = {}
    for r in csv.DictReader(open(M('2_trip_distribution', 'ties.csv'), encoding='utf-8')):
        ties[int(r['id'])] = int(r['node'])
    tg = {}
    for r in csv.DictReader(open(M('1_trip_generation', 'zone_tripgen.csv'), encoding='utf-8')):
        tg[int(r['zone_id'])] = r
    zids = sorted(tg); Z = len(zids); zidx = {z: i for i, z in enumerate(zids)}
    cost = np.full((Z, Z), np.inf)
    for r in csv.DictReader(open(M('2_trip_distribution', 'od_cost_road.csv'), encoding='utf-8')):
        i = zidx.get(int(r['orig_zone'])); j = zidx.get(int(r['dest_zone']))
        if i is not None and j is not None and r['cost_min'] != '':
            cost[i, j] = float(r['cost_min'])

    s_pax = mp.TRIP_RATE_PAX / BASE_RATE
    s_frg = s_pax * (mp.FREIGHT_FACTOR / BASE_FF)
    P = {'pax': np.zeros(Z), 'frg': np.zeros(Z)}; A = {'pax': np.zeros(Z), 'frg': np.zeros(Z)}
    for z, r in tg.items():
        i = zidx[z]
        P['pax'][i] = float(r['P_pax']) * s_pax; A['pax'][i] = float(r['A_pax']) * s_pax
        P['frg'][i] = float(r['P_frg']) * s_frg; A['frg'][i] = float(r['A_frg']) * s_frg
    for src, tgt in [('ext_zone_ie.csv', 'P'), ('ext_zone_ei.csv', 'A')]:
        for r in csv.DictReader(open(M('0_external', src), encoding='utf-8')):
            i = zidx.get(int(r['zone_id']))
            if i is None: continue
            d = P if tgt == 'P' else A
            d['pax'][i] = max(d['pax'][i] - float(r['pax_pcu']) / mp.FAC_PAX_ROAD, 0)
            d['frg'][i] = max(d['frg'][i] - float(r['frg_pcu']) / mp.FAC_FRG_ROAD, 0)
    log('P_pax net=%.0f P_frg net=%.0f' % (P['pax'].sum(), P['frg'].sum()))

    # fac_pax (PCU ถนนต่อทริปรวม) จาก v1 mode share
    fac_pax = mp.FAC_PAX_ROAD
    try:
        tt = {r['mode']: float(r['trips']) for r in csv.DictReader(
            open(M('3_mode_choice', 'mode_share_passenger.csv'), encoding='utf-8'))}
        tot_tr = sum(tt.values())
        fac_pax = sum(tt.get(m, 0) * mp.PCU[m] / mp.OCC[m]
                      for m in ('car', 'motorcycle', 'bus')) / max(tot_tr, 1)
        log('fac_pax จาก v1 = %.4f PCU/trip' % fac_pax)
    except Exception:
        log('fac_pax fallback = FAC_PAX_ROAD')

    # ── demands สำหรับ grid ──
    znode = [ties[z] for z in zids]
    def to_dem(T, fac):
        dem = {}
        for i in range(Z):
            row = T[i] * fac; d = dem.setdefault(znode[i], {})
            for j in range(Z):
                if row[j] > 0.01 and i != j and znode[j] != znode[i]:
                    d[znode[j]] = d.get(znode[j], 0.0) + row[j]
        return dem
    dems = []
    for bp in GRID_BP:
        dems.append(to_dem(gravity_furness(P['pax'], A['pax'], cost, bp), fac_pax))
    for bf in GRID_BF:
        dems.append(to_dem(gravity_furness(P['frg'], A['frg'], cost, bf), mp.FAC_FRG_ROAD))
    ext_pax = {}; ext_frg = {}
    def add(dem, o, d, v):
        if v <= 0: return
        no, nd = ties.get(o), ties.get(d)
        if no is None or nd is None or no == nd: return
        dem.setdefault(no, {})[nd] = dem.get(no, {}).get(nd, 0.0) + v
    for r in csv.DictReader(open(M('0_external', 'ext_zone_ie.csv'), encoding='utf-8')):
        add(ext_pax, int(r['zone_id']), int(r['station']), float(r['pax_pcu']))
        add(ext_frg, int(r['zone_id']), int(r['station']), float(r['frg_pcu']))
    for r in csv.DictReader(open(M('0_external', 'ext_zone_ei.csv'), encoding='utf-8')):
        add(ext_pax, int(r['station']), int(r['zone_id']), float(r['pax_pcu']))
        add(ext_frg, int(r['station']), int(r['zone_id']), float(r['frg_pcu']))
    for r in csv.DictReader(open(M('0_external', 'ext_ee.csv'), encoding='utf-8')):
        add(ext_pax, int(r['st_in']), int(r['st_out']), float(r['pax_pcu']))
        add(ext_frg, int(r['st_in']), int(r['st_out']), float(r['frg_pcu']))
    dems += [ext_pax, ext_frg]
    log('grid demands: %d (pax %d + frg %d + ext 2)' % (len(dems), len(GRID_BP), len(GRID_BF)))

    pool = _mp2.Pool(mp.N_WORKERS, initializer=passign.init,
                     initargs=(G.Eu, G.Ev, G.Eoneway, G.edge_of, G.nN, G.nE, G.directed))
    fls = passign.run_assign(pool, mp.N_WORKERS, t0, dems)   # AON free-flow (จัดอันดับ)
    pool.close(); pool.join()
    fl_pax = fls[:len(GRID_BP)]; fl_frg = fls[len(GRID_BP):len(GRID_BP) + len(GRID_BF)]
    fx_pax, fx_frg = fls[-2], fls[-1]

    # ── AADT ใน BMR ──
    aadt = QgsVectorLayer(os.path.join(mp.P02, 'model', '5_calibration', 'aadt_points.gpkg') +
                          '|layername=aadt_points', 'a', 'ogr')
    taz = QgsVectorLayer(os.path.join(P03, 'data', 'zones_taz', 'taz_bmr.gpkg') +
                         '|layername=taz_bmr', 'z', 'ogr')
    bmr = QgsGeometry.unaryUnion([f.geometry() for f in taz.getFeatures()])
    eidx = QgsSpatialIndex()
    for e in range(G.nE):
        if G.Espd[e] < SNAP_SPD_MIN: continue   # เฉพาะถนนสายหลัก
        f = QgsFeature(e + 1); f.setGeometry(G.Eg[e]); eidx.addFeature(f)
    snap = []   # (edge, obs_pax, obs_frg)
    for f in aadt.getFeatures():
        p = f.geometry()
        if not bmr.intersects(p): continue
        best = None; bd = 1e18
        for fid in eidx.nearestNeighbor(p.asPoint(), 12):
            d = G.Eg[fid - 1].distance(p)
            if d < bd: bd = d; best = fid - 1
        if best is not None and bd <= mp.SNAP_TOL_M:
            snap.append((best, float(f['pax_pcu']), float(f['frg_pcu'])))
    log('AADT snapped in BMR (class-constrained): %d' % len(snap))
    se = np.array([s[0] for s in snap])
    opx = np.array([s[1] for s in snap]); ofg = np.array([s[2] for s in snap])
    ot = opx + ofg

    # ── grid evaluate ──
    # fit 2 พารามิเตอร์ต่อสตรีม: obs ≈ k_int·internal + k_ext·external
    # k_ext clip [1,3] (โมเดลประเทศ under-calibrate k=1.49 — ยอม scale ขึ้นแบบมีขอบ)
    # k_int clip [0.3,6] แล้ว re-fit หลัง clip k_ext
    def fit2(int_f, ext_f, obs):
        A = np.stack([int_f, ext_f], axis=1)
        k, *_ = np.linalg.lstsq(A, obs, rcond=None)
        ke = float(np.clip(k[1], 1.0, 3.0))
        ki = float(np.clip((int_f * (obs - ke * ext_f)).sum() /
                           max((int_f ** 2).sum(), 1e-9), 0.3, 6.0))
        return ki, ke
    rows = []
    best = None
    for bi, bp in enumerate(GRID_BP):
        for fi, bf in enumerate(GRID_BF):
            ipx = fl_pax[bi][se]; ifg = fl_frg[fi][se]
            k_p, ke_p = fit2(ipx, fx_pax[se], opx)
            k_f, ke_f = fit2(ifg, fx_frg[se], ofg)
            st = fit_stats(k_p * ipx + ke_p * fx_pax[se] +
                           k_f * ifg + ke_f * fx_frg[se], ot)
            rows.append([bp, bf, k_p, k_f, ke_p, ke_f,
                         st['r2'], st['median_geh'], st['geh5']])
            if best is None or st['r2'] > best[6]:
                best = rows[-1]
    with open(M('5_calibration', 'calibration_search.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['beta_pax', 'beta_frg', 'k_pax', 'k_frg', 'ke_pax', 'ke_frg',
                    'r2', 'median_geh', 'geh5'])
        for r in rows: w.writerow([round(x, 4) for x in r])
    bp, bf, k_p, k_f, ke_p, ke_f = best[:6]
    log('BEST: beta_pax=%.3f beta_frg=%.3f k_int=(%.3f,%.3f) k_ext=(%.2f,%.2f) '
        'R2=%.3f medGEH=%.1f' % (bp, bf, k_p, k_f, ke_p, ke_f, best[6], best[7]))
    RATE_CAL = mp.TRIP_RATE_PAX * k_p
    FF_CAL = mp.FREIGHT_FACTOR * (k_f / max(k_p, 1e-9))

    # ── B) ASC fit เข้าเป้า mode share ──
    targets = {}
    for r in csv.DictReader(open(os.path.join(P03, 'data', 'calibration',
                                              'bmr_mode_share_targets.csv'), encoding='utf-8')):
        targets[r['mode']] = float(r['share'])
    T = gravity_furness(P['pax'] * k_p, A['pax'] * k_p, cost, bp)
    GCm = np.load(M('3_mode_choice', 'linehaul_transit.npy'))
    acc = {}
    al = QgsVectorLayer(os.path.join(P03, 'data', 'zones_taz', 'access_transit.gpkg') +
                        '|layername=access_transit', 'ac', 'ogr')
    for f in al.getFeatures():
        acc.setdefault(f['zone_id'], []).append((int(f['gc_idx']), float(f['access_min'])))
    # precompute rail GC ต่อคู่ (i,j)
    rail_gc = {}
    for zi in zids:
        ai = acc.get(zi)
        if not ai: continue
        for zj in zids:
            if zi == zj: continue
            aj = acc.get(zj)
            if not aj: continue
            b = min((am + GCm[a_, b_] + bm for a_, am in ai for b_, bm in aj if a_ != b_),
                    default=np.inf)
            if np.isfinite(b): rail_gc[(zi, zj)] = b
    log('rail GC pairs: %d' % len(rail_gc))
    ASC = dict(mp.ASC)
    th = mp.LOGIT_THETA
    segs = [(1.0 - mp.BIZ_SHARE, mp.VOT_GEN), (mp.BIZ_SHARE, mp.VOT_BIZ)]
    shares = {}
    for it in range(6):
        tot_m = {m: 0.0 for m in mp.MODES_PAX}
        for i in range(Z):
            for j in range(Z):
                trips = T[i, j]
                if trips <= 0.5: continue
                t = cost[i, j]
                if not np.isfinite(t): continue
                grail = rail_gc.get((zids[i], zids[j]))
                for wseg, vot in segs:
                    g = {}
                    for m in ('car', 'motorcycle', 'bus'):
                        ivt = t * mp.IVT_FACTOR[m]
                        if m == 'motorcycle' and ivt > mp.MC_MAX_MIN: continue
                        dist = t / 60.0 * mp.NOMINAL_KMH['road']
                        fx, pk = mp.FARE[m]
                        wait = mp.BUS_WAIT_MIN if m == 'bus' else 0.0
                        g[m] = ASC[m] + wait + ivt + (fx + pk * dist) / vot
                    if grail is not None and i != j:
                        g['rail_transit'] = ASC['rail_transit'] + grail
                    mn = min(g.values())
                    ex = {m: math.exp(-th * (c - mn)) for m, c in g.items()}
                    s = sum(ex.values())
                    for m, e_ in ex.items():
                        tot_m[m] += trips * wseg * e_ / s
        tot = sum(tot_m.values())
        shares = {m: v / tot for m, v in tot_m.items()}
        log('ASC iter %d: ' % (it + 1) + ' '.join(
            '%s=%.1f%%' % (m, 100 * shares.get(m, 0)) for m in mp.MODES_PAX))
        done = True
        for m in mp.MODES_PAX:
            if m == 'car': continue
            tgt = targets.get(m, 0.0)
            mod = shares.get(m, 1e-6)
            if tgt > 0 and abs(mod - tgt) / tgt > 0.02:
                ASC[m] += (1.0 / th) * math.log(max(mod, 1e-6) / tgt)
                done = False
        if done: break
    log('ASC final: ' + str({m: round(v, 1) for m, v in ASC.items()}))
    with open(M('5_calibration', 'mode_share_calibrated.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['mode', 'share_model', 'share_target'])
        for m in mp.MODES_PAX:
            w.writerow([m, round(shares.get(m, 0), 4), targets.get(m, '')])

    # ── เขียน calibrated_params.py ──
    with open(os.path.join(P03, 'config', 'calibrated_params.py'), 'w',
              encoding='utf-8') as fh:
        fh.write('# -*- coding: utf-8 -*-\n')
        fh.write('"""ค่า calibrated ของ BMR (สร้างโดย 11_calibrate.py)\n')
        fh.write('beta: grid search vs AADT %d สถานีใน BMR (R2 หลัง k-scale รายสตรีม)\n' % len(snap))
        fh.write('rate/FF: least-squares k -> 1 ; ASC: iterative fit เข้าเป้า mode share BMR\n')
        fh.write('(เป้า mode share เป็น author-defined จากรายงาน สนข./OTP — ดู DATA_SOURCES)"""\n')
        fh.write('GRAVITY_BETA_PAX = %.4f\n' % bp)
        fh.write('GRAVITY_BETA_FRG = %.4f\n' % bf)
        fh.write('TRIP_RATE_PAX = %.6f   # %.4f x k_int_pax %.4f\n' % (RATE_CAL, mp.TRIP_RATE_PAX, k_p))
        fh.write('FREIGHT_FACTOR = %.6f  # k_int_frg/k_int_pax = %.4f\n' % (FF_CAL, k_f / max(k_p, 1e-9)))
        fh.write('EXT_SCALE_PAX = %.4f   # ชดเชย under-calibration โมเดลประเทศ (clip 1-3)\n' % ke_p)
        fh.write('EXT_SCALE_FRG = %.4f\n' % ke_f)
        fh.write('ASC = %r\n' % {m: round(v, 2) for m, v in ASC.items()})
    log('wrote config/calibrated_params.py')
    log('11_CALIBRATE WRITTEN')
    app.exitQgis(); log('DONE')

if __name__ == '__main__':
    import multiprocessing as _mpmain
    _mpmain.freeze_support()
    LOG = open(os.path.join(P03, 'output', '_11.log'), 'w', encoding='utf-8')
    try:
        main()
    except Exception:
        log('ERR', traceback.format_exc())
