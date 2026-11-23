# -*- coding: utf-8 -*-
"""08_distribution — gravity I-I ของ BMR (431 โซน)
- scale P/A ฐานด้วยค่า calibrated (convention 02: s_pax=TRIP_RATE_PAX/2.0)
- หัก external margin กันนับซ้ำ: P_int = max(P - IE/FAC, 0), A_int = max(A - EI/FAC, 0)
  (แปลง PCU->trips ด้วย FAC_*_ROAD ของประเทศ — ค่าประมาณ จดใน LIMITATIONS)
- gravity beta เมือง (seed 0.06/0.02; grid ในขั้น 11)
out: model/2_trip_distribution/{od_passenger_ii.csv, od_freight_ii.csv}
log -> output/_08.log
"""
import os, sys, csv, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
sys.path.insert(0, os.path.join(P03, 'scripts'))
from lib.params import load
mp = load()

LOG = open(os.path.join(P03, 'output', '_08.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()
BASE_RATE, BASE_FF = 2.0, 0.10

def main():
    from lib.road_pipeline import publish_stage, require_stage

    road_signature = require_stage(P03, '07')
    from lib.transport_graph import gravity_furness
    M = lambda *p: os.path.join(P03, 'model', *p)
    tg = {}
    for r in csv.DictReader(open(M('1_trip_generation', 'zone_tripgen.csv'), encoding='utf-8')):
        tg[int(r['zone_id'])] = r
    zids = sorted(tg); Z = len(zids); zidx = {z: i for i, z in enumerate(zids)}
    s_pax = mp.TRIP_RATE_PAX / BASE_RATE
    s_frg = s_pax * (mp.FREIGHT_FACTOR / BASE_FF)
    P = {'pax': np.zeros(Z), 'frg': np.zeros(Z)}; A = {'pax': np.zeros(Z), 'frg': np.zeros(Z)}
    for z, r in tg.items():
        i = zidx[z]
        P['pax'][i] = float(r['P_pax']) * s_pax; A['pax'][i] = float(r['A_pax']) * s_pax
        P['frg'][i] = float(r['P_frg']) * s_frg; A['frg'][i] = float(r['A_frg']) * s_frg
    log('scaled: P_pax=%.0f P_frg=%.0f' % (P['pax'].sum(), P['frg'].sum()))

    # external margins (PCU -> trips)
    sp = getattr(mp, 'EXT_SCALE_PAX', 1.0); sf = getattr(mp, 'EXT_SCALE_FRG', 1.0)
    IE = {'pax': np.zeros(Z), 'frg': np.zeros(Z)}; EI = {'pax': np.zeros(Z), 'frg': np.zeros(Z)}
    for r in csv.DictReader(open(M('0_external', 'ext_zone_ie.csv'), encoding='utf-8')):
        i = zidx.get(int(r['zone_id']))
        if i is None: continue
        IE['pax'][i] += float(r['pax_pcu']) * sp / mp.FAC_PAX_ROAD
        IE['frg'][i] += float(r['frg_pcu']) * sf / mp.FAC_FRG_ROAD
    for r in csv.DictReader(open(M('0_external', 'ext_zone_ei.csv'), encoding='utf-8')):
        i = zidx.get(int(r['zone_id']))
        if i is None: continue
        EI['pax'][i] += float(r['pax_pcu']) * sp / mp.FAC_PAX_ROAD
        EI['frg'][i] += float(r['frg_pcu']) * sf / mp.FAC_FRG_ROAD
    for k in ('pax', 'frg'):
        clipP = float(np.minimum(P[k], IE[k]).sum()); clipA = float(np.minimum(A[k], EI[k]).sum())
        log('%s: IE=%.0f (หักจริง %.0f) EI=%.0f (หักจริง %.0f)' % (
            k, IE[k].sum(), clipP, EI[k].sum(), clipA))
        P[k] = np.maximum(P[k] - IE[k], 0.0)
        A[k] = np.maximum(A[k] - EI[k], 0.0)

    # cost matrix (เฉพาะโซนภายใน)
    cost = np.full((Z, Z), np.inf)
    for r in csv.DictReader(open(M('2_trip_distribution', 'od_cost_road.csv'), encoding='utf-8')):
        i = zidx.get(int(r['orig_zone'])); j = zidx.get(int(r['dest_zone']))
        if i is not None and j is not None and r['cost_min'] != '':
            cost[i, j] = float(r['cost_min'])
    log('cost loaded: finite %.1f%%' % (100 * np.isfinite(cost).mean()))

    for stream, beta in [('passenger', mp.GRAVITY_BETA_PAX), ('freight', mp.GRAVITY_BETA_FRG)]:
        k = 'pax' if stream == 'passenger' else 'frg'
        T = gravity_furness(P[k], A[k], cost, beta)
        intra = 100 * np.trace(T) / max(T.sum(), 1)
        # เวลาเฉลี่ยถ่วง trips (เฉพาะ interzonal)
        m = np.isfinite(cost) & (T > 0)
        m[np.eye(Z, dtype=bool)] = False
        mean_t = float((T[m] * cost[m]).sum() / max(T[m].sum(), 1))
        log('%s: total=%.0f intra=%.1f%% mean_t=%.1f นาที %s' % (
            stream, T.sum(), intra, mean_t,
            'OK' if intra < 25 and 15 <= mean_t <= 60 else 'WARN'))
        with open(M('2_trip_distribution', 'od_%s_ii.csv' % stream), 'w',
                  newline='', encoding='utf-8') as fh:
            w = csv.writer(fh); w.writerow(['orig_zone', 'dest_zone', 'trips'])
            for i in range(Z):
                for j in range(Z):
                    if T[i, j] > 0.01:
                        w.writerow([zids[i], zids[j], round(float(T[i, j]), 2)])
    publish_stage(P03, '08', road_signature)
    log('08_GRAVITY DONE')

if __name__ == '__main__':
    try:
        main()
    except Exception:
        log('ERR', traceback.format_exc())
        raise
    finally:
        LOG.close()
