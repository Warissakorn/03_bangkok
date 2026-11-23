# -*- coding: utf-8 -*-
"""09_mode_choice — MNL logit 4 โหมด pax (car/motorcycle/bus/rail_transit) + truck
- GC ถนน = ASC + wait + IVT(factor) + fare/VOT (fare จากระยะ ~ เวลา x NOMINAL_KMH)
- GC ราง = ASC + access_i + GC_transit(a,b) + egress_j (GC transit รวม wait/transfer/fare แล้ว
  ที่ VOT_GEN — segment ธุรกิจใช้เมทริกซ์เดียวกัน จดใน LIMITATIONS)
- 2-segment VOT: mix share ด้วยน้ำหนัก (1-BIZ_SHARE, BIZ_SHARE)
- motorcycle ใช้ได้เมื่อ IVT <= MC_MAX_MIN ; intrazonal = ถนนเท่านั้น
out: model/3_mode_choice/{mode_split_passenger.csv, mode_share_passenger.csv,
     mode_split_freight.csv, rail_od.csv}
log -> output/_09.log
"""
import os, sys, csv, math, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
sys.path.insert(0, os.path.join(P03, 'scripts'))
from lib.params import load
mp = load()
from qgis.core import QgsApplication, QgsVectorLayer

LOG = open(os.path.join(P03, 'output', '_09.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

def main():
    from lib.road_pipeline import publish_stage, require_stage

    road_signature = require_stage(P03, '08')
    M = lambda *p: os.path.join(P03, 'model', *p)

    road = {}
    for r in csv.DictReader(open(M('2_trip_distribution', 'od_cost_road.csv'), encoding='utf-8')):
        if r['cost_min'] != '':
            road[(int(r['orig_zone']), int(r['dest_zone']))] = float(r['cost_min'])
    GC = np.load(M('3_mode_choice', 'linehaul_transit.npy'))
    acc = {}
    al = QgsVectorLayer(os.path.join(P03, 'data', 'zones_taz', 'access_transit.gpkg') +
                        '|layername=access_transit', 'a', 'ogr')
    for f in al.getFeatures():
        acc.setdefault(f['zone_id'], []).append((int(f['gc_idx']), float(f['access_min'])))
    log('inputs: road pairs=%d, transit stations=%d, zones w/ access=%d' % (
        len(road), GC.shape[0], len(acc)))

    ASC = mp.ASC
    def gc_road(mode, t, vot):
        ivt = t * mp.IVT_FACTOR[mode]
        dist = t / 60.0 * mp.NOMINAL_KMH['road']
        fx, pk = mp.FARE[mode]
        wait = mp.BUS_WAIT_MIN if mode == 'bus' else 0.0
        return ASC[mode] + wait + ivt + (fx + pk * dist) / vot, ivt

    def gc_rail(i, j):
        ai = acc.get(i); aj = acc.get(j)
        if not ai or not aj or i == j:
            return None, None
        best = (math.inf, None)
        for a, am in ai:
            for b, bm in aj:
                if a == b: continue
                v = am + GC[a, b] + bm
                if v < best[0]: best = (v, (a, b))
        if best[1] is None or not np.isfinite(best[0]):
            return None, None
        return ASC['rail_transit'] + best[0], best[1]

    th = mp.LOGIT_THETA
    segs = [(1.0 - mp.BIZ_SHARE, mp.VOT_GEN), (mp.BIZ_SHARE, mp.VOT_BIZ)]
    totals = {}; rail_od = {}
    n_pairs = 0
    with open(M('3_mode_choice', 'mode_split_passenger.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['orig_zone', 'dest_zone', 'mode', 'trips'])
        for r in csv.DictReader(open(M('2_trip_distribution', 'od_passenger_ii.csv'),
                                     encoding='utf-8')):
            i, j = int(r['orig_zone']), int(r['dest_zone'])
            trips = float(r['trips'])
            if trips <= 0: continue
            t = road.get((i, j))
            if t is None: continue
            grail, stpair = gc_rail(i, j)
            fl = {}
            for wseg, vot in segs:
                g = {}
                for m in ('car', 'motorcycle', 'bus'):
                    gm, ivt = gc_road(m, t, vot)
                    if m == 'motorcycle' and ivt > mp.MC_MAX_MIN: continue
                    g[m] = gm
                if grail is not None:
                    g['rail_transit'] = grail
                mn = min(g.values())
                ex = {m: math.exp(-th * (c - mn)) for m, c in g.items()}
                s = sum(ex.values())
                for m, e in ex.items():
                    fl[m] = fl.get(m, 0.0) + trips * wseg * e / s
            for m, v in fl.items():
                if v > 0.01:
                    w.writerow([i, j, m, round(v, 2)])
                    totals[m] = totals.get(m, 0.0) + v
            if fl.get('rail_transit', 0) > 0.01 and stpair:
                rail_od[stpair] = rail_od.get(stpair, 0.0) + fl['rail_transit']
            n_pairs += 1
    tot = sum(totals.values())
    log('=== passenger mode share (%d pairs) ===' % n_pairs)
    for m, v in sorted(totals.items(), key=lambda x: -x[1]):
        log('  %-13s %12s  %5.1f%%' % (m, format(int(v), ','), 100 * v / tot))
    with open(M('3_mode_choice', 'mode_share_passenger.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['mode', 'trips', 'share_pct'])
        for m, v in sorted(totals.items(), key=lambda x: -x[1]):
            w.writerow([m, round(v), round(100 * v / tot, 2)])
    with open(M('3_mode_choice', 'rail_od.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['gc_a', 'gc_b', 'trips'])
        for (a, b), v in sorted(rail_od.items()):
            w.writerow([a, b, round(v, 2)])
    log('rail_od pairs=%d trips=%.0f' % (len(rail_od), sum(rail_od.values())))

    # freight: truck เท่านั้น
    with open(M('3_mode_choice', 'mode_split_freight.csv'), 'w', newline='',
              encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['orig_zone', 'dest_zone', 'mode', 'trips'])
        tf = 0.0
        for r in csv.DictReader(open(M('2_trip_distribution', 'od_freight_ii.csv'),
                                     encoding='utf-8')):
            w.writerow([r['orig_zone'], r['dest_zone'], 'truck', r['trips']])
            tf += float(r['trips'])
    log('freight truck trips=%.0f' % tf)
    rail_share = 100 * totals.get('rail_transit', 0) / max(tot, 1)
    log('CHECK rail share ก่อน fit = %.1f%% (เป้า ~8%%; factor 3 => 2.7-24%%) %s' % (
        rail_share, 'OK' if 2.7 <= rail_share <= 24 else 'WARN'))
    publish_stage(P03, '09', road_signature)
    log('09_MODECHOICE DONE')


if __name__ == '__main__':
    app = QgsApplication([], False)
    app.initQgis()
    try:
        main()
    except Exception:
        log('ERR', traceback.format_exc())
        raise
    finally:
        LOG.close()
        app.exitQgis()
