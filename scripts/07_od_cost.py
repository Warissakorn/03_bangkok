# -*- coding: utf-8 -*-
"""07_od_cost — เมทริกซ์เวลาเดินทางถนน (431 โซน + สถานี external)
กราฟจาก network_bmr (speed_kmh = ความเร็วประสิทธิผลรวมค่าผ่านทางแล้ว)
out: model/2_trip_distribution/od_cost_road.csv (orig_id,dest_id,cost_min),
     model/2_trip_distribution/ties.csv (id,node,reach)
log -> output/_07.log
"""
import os, sys, csv, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
sys.path.insert(0, os.path.join(P03, 'scripts'))
import model_params as mp
from qgis.core import QgsApplication, QgsVectorLayer

LOG = open(os.path.join(P03, 'output', '_07.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

def main():
    from lib.road_pipeline import load_bmr_graph, publish_stage
    from lib.transport_graph import od_cost_matrix, robust_tie
    net = QgsVectorLayer(os.path.join(P03, 'data', 'network', 'network_bmr.gpkg') +
                         '|layername=network_bmr', 'n', 'ogr')
    G = load_bmr_graph(P03, net, mp, log)
    log('graph: %d nodes %d edges' % (G.nN, G.nE))

    cen = QgsVectorLayer(os.path.join(P03, 'data', 'zones_taz', 'taz_centroids_bmr.gpkg') +
                         '|layername=taz_centroids_bmr', 'c', 'ogr')
    zc = sorted([(f['zone_id'], f.geometry().asPoint()) for f in cen.getFeatures()])
    ext = QgsVectorLayer(os.path.join(P03, 'data', 'external', 'external_stations.gpkg') +
                         '|layername=external_stations', 'e', 'ogr')
    ec = sorted([(f['sid'], f.geometry().asPoint()) for f in ext.getFeatures()])
    ids = [z for z, _ in zc] + [s for s, _ in ec]
    pts = [p for _, p in zc] + [p for _, p in ec]
    log('ties: zones=%d ext=%d' % (len(zc), len(ec)))
    nodes, reach = robust_tie(G, pts)
    bad = int((np.asarray(reach) < 0.9).sum())
    log('robust_tie done (repaired/low-reach=%d)' % bad)

    if G.turn_model:
        cost = G.turn_model.od(G.Ec, nodes, nodes)
    else:
        cost = od_cost_matrix(G, nodes)
    # Report final two-way reach after snapping, using the routed cost matrix.
    reach = np.minimum(np.isfinite(cost).mean(axis=1), np.isfinite(cost).mean(axis=0))
    n_inf = int((~np.isfinite(cost)).sum())
    log('od_cost: %dx%d, inf=%d (%.2f%%)' % (len(ids), len(ids), n_inf,
                                             100 * n_inf / cost.size))
    D = lambda f: os.path.join(P03, 'model', '2_trip_distribution', f)
    with open(D('ties.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['id', 'node', 'reach'])
        for k, i in enumerate(ids):
            w.writerow([i, nodes[k], round(float(reach[k]), 3)])
    with open(D('od_cost_road.csv'), 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['orig_zone', 'dest_zone', 'cost_min'])
        for a in range(len(ids)):
            for b in range(len(ids)):
                v = cost[a, b]
                w.writerow([ids[a], ids[b], round(float(v), 2) if np.isfinite(v) else ''])
    # sanity: เวลาเฉลี่ยภายในโซนเมือง
    ZN = len(zc)
    zz = cost[:ZN, :ZN]
    fin = zz[np.isfinite(zz) & (zz > 0)]
    log('CHECK internal cost: median=%.1f p90=%.1f นาที (%.1f%% finite)' % (
        np.median(fin), np.percentile(fin, 90), 100 * np.isfinite(zz).mean()))
    publish_stage(P03, '07', G.road_signature)
    log('07_ODCOST DONE')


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
