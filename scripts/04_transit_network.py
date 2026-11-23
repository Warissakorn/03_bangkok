# -*- coding: utf-8 -*-
"""04_transit_network — โครงข่ายรถไฟฟ้า BMR 10 สาย + connector เข้าสถานี
- จับคู่ route relations กับ config/transit_lines.csv (กรองชนิด route ต่อโหมด)
- track graph ต่อสาย (noding จริง รองรับ loop MRT น้ำเงิน) + base node ต่อสถานี
- GC = ivt + wait(headway/2) + transfer + fare/VOT (ดู lib/transit_graph.py)
- connector: centroid -> 3 สถานีใกล้สุด (เดิน <=1.5กม. ไม่งั้น feeder, เพดาน 8 กม.)
out: data/transit/{transit_graph.gpkg, transit_stations.gpkg},
     data/zones_taz/access_transit.gpkg,
     model/3_mode_choice/{linehaul_transit.npy, transit_station_ids.csv}
log -> output/_04.log
"""
import os, sys, csv, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
sys.path.insert(0, os.path.join(P03, 'scripts'))
import model_params as mp
import processing
from processing.core.Processing import Processing
from qgis.core import (QgsApplication, QgsVectorLayer, QgsField, QgsFeature, QgsGeometry,
    QgsPointXY, QgsVectorFileWriter, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext)
from qgis.PyQt.QtCore import QVariant

LOG = open(os.path.join(P03, 'output', '_04.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()
UTM = QgsCoordinateReferenceSystem('EPSG:32647')

def write_gpkg(layer, path, name):
    if os.path.exists(path): os.remove(path)
    o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = 'GPKG'; o.layerName = name
    QgsVectorFileWriter.writeAsVectorFormatV3(layer, path, QgsCoordinateTransformContext(), o)

def reproj(src):
    return processing.run('native:reprojectlayer',
        {'INPUT': src, 'TARGET_CRS': UTM, 'OUTPUT': 'memory:'})['OUTPUT']

def main():
    app = QgsApplication([], False); app.initQgis(); Processing.initialize()
    from lib import transit_graph as tg

    lines = tg.load_lines(os.path.join(P03, 'config', 'transit_lines.csv'))
    T = lambda f: os.path.join(P03, 'data', 'transit', f)
    routes = reproj(QgsVectorLayer(T('rail_routes_raw.gpkg') + '|layername=rail_routes_raw', 'r', 'ogr'))
    ways = reproj(QgsVectorLayer(T('rail_lines_raw.gpkg') + '|layername=rail_lines_raw', 'w', 'ogr'))
    stns = reproj(QgsVectorLayer(T('rail_stations_raw.gpkg') + '|layername=rail_stations_raw', 's', 'ogr'))
    log('inputs: routes=%d ways=%d stations=%d' % (
        routes.featureCount(), ways.featureCount(), stns.featureCount()))

    log('จับคู่สาย:')
    parts = tg.match_geometry(lines, routes, ways, log)

    prm = {'VOT_GEN': mp.VOT_GEN, 'WALK_KMH': mp.WALK_KMH, 'WALK_DETOUR': mp.WALK_DETOUR,
           'TRANSFER_PENALTY_MIN': mp.TRANSFER_PENALTY_MIN, 'STATION_SNAP_M': mp.STATION_SNAP_M}
    log('สร้างกราฟ:')
    TN = tg.build_transit_net(parts, lines, stns, prm, log)
    TN = tg.fix_board_symmetry(TN)
    log(f"graph: {TN.nN} nodes, {TN.nE} edges")
    tg.check_connectivity(TN, log)

    # ── GC สถานี-สถานี ──
    ids, gc = tg.station_gc_matrix(TN)
    np.save(os.path.join(P03, 'model', '3_mode_choice', 'linehaul_transit.npy'), gc)
    with open(os.path.join(P03, 'model', '3_mode_choice', 'transit_station_ids.csv'),
              'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh); w.writerow(['gc_idx', 'station_idx', 'name', 'x', 'y', 'lines'])
        for k, s in enumerate(ids):
            w.writerow([k, s, TN.st_name[s], round(TN.st_xy[s][0], 1),
                        round(TN.st_xy[s][1], 1), ';'.join(sorted(TN.st_lines[s]))])
    fin = np.isfinite(gc[~np.eye(len(ids), dtype=bool)])
    log(f"GC matrix: {len(ids)} สถานี, finite {fin.mean()*100:.1f}%, "
        f"median {np.median(gc[np.isfinite(gc) & (gc > 0)]):.1f} นาที-เทียบเท่า")

    # ── sanity: หมอชิต -> สยาม ──
    def find(namepart):
        for k, s in enumerate(ids):
            if namepart in TN.st_name[s]: return k
        return None
    a, b = find('หมอชิต'), find('สยาม')
    if a is not None and b is not None:
        v = gc[a, b]
        log(f"CHECK GC หมอชิต->สยาม = {v:.1f} นาที-เทียบเท่า (คาด 20-50) "
            + ('OK' if 20 <= v <= 50 else 'WARN'))
    else:
        log('CHECK GC หมอชิต->สยาม: หาสถานีไม่พบ WARN')

    # ── layer แสดงผล: track edges ──
    lcolor = {ln['line_id']: ln['color'] for ln in lines}
    lyr = QgsVectorLayer('LineString?crs=EPSG:32647', 'transit_graph', 'memory')
    dp = lyr.dataProvider()
    dp.addAttributes([QgsField('line_id', QVariant.String), QgsField('kind', QVariant.String),
                      QgsField('color', QVariant.String), QgsField('gc_min', QVariant.Double)])
    lyr.updateFields()
    fs = []
    for e in range(TN.nE):
        if TN.Ekind[e] != 'track': continue
        f = QgsFeature(lyr.fields()); f.setGeometry(TN.Eg[e])
        f.setAttributes([TN.Eline[e], TN.Ekind[e], lcolor.get(TN.Eline[e], '#888888'),
                         round(float(TN.Ec[e]), 3)])
        fs.append(f)
    dp.addFeatures(fs)
    write_gpkg(lyr, T('transit_graph.gpkg'), 'transit_graph')
    log('transit_graph.gpkg:', len(fs), 'track edges')

    # ── สถานี active ──
    sl = QgsVectorLayer('Point?crs=EPSG:32647', 'transit_stations', 'memory')
    sdp = sl.dataProvider()
    sdp.addAttributes([QgsField('station_idx', QVariant.Int), QgsField('name', QVariant.String),
                       QgsField('lines', QVariant.String)])
    sl.updateFields()
    fs = []
    for s in ids:
        f = QgsFeature(sl.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(*TN.st_xy[s])))
        f.setAttributes([s, TN.st_name[s], ';'.join(sorted(TN.st_lines[s]))])
        fs.append(f)
    sdp.addFeatures(fs)
    write_gpkg(sl, T('transit_stations.gpkg'), 'transit_stations')
    log('transit_stations.gpkg:', len(fs))

    # ── access connectors: centroid -> N สถานีใกล้สุด ──
    cen = QgsVectorLayer(os.path.join(P03, 'data', 'zones_taz', 'taz_centroids_bmr.gpkg') +
                         '|layername=taz_centroids_bmr', 'c', 'ogr')
    sxy = np.asarray([TN.st_xy[s] for s in ids])
    al = QgsVectorLayer('LineString?crs=EPSG:32647', 'access_transit', 'memory')
    adp = al.dataProvider()
    adp.addAttributes([QgsField('zone_id', QVariant.Int), QgsField('gc_idx', QVariant.Int),
                       QgsField('station', QVariant.String), QgsField('access_km', QVariant.Double),
                       QgsField('access_min', QVariant.Double), QgsField('amode', QVariant.String)])
    al.updateFields()
    fs = []; n_zone = 0
    for f in cen.getFeatures():
        p = f.geometry().asPoint(); zid = f['zone_id']
        d = np.sqrt(((sxy - np.array([p.x(), p.y()])) ** 2).sum(axis=1)) / 1000.0  # กม.ตรง
        near = np.argsort(d)[:mp.N_ACCESS_STATIONS]
        added = False
        for k in near:
            km = d[k] * mp.WALK_DETOUR
            if km > mp.MAX_ACCESS_KM: continue
            amode = 'walk' if km <= mp.MAX_WALK_KM else 'feeder'
            spd = mp.WALK_KMH if amode == 'walk' else mp.FEEDER_KMH
            amin = km / spd * 60.0
            ft = QgsFeature(al.fields())
            ft.setGeometry(QgsGeometry.fromPolylineXY(
                [QgsPointXY(p), QgsPointXY(*sxy[int(k)])]))
            ft.setAttributes([int(zid), int(k), TN.st_name[ids[int(k)]],
                              round(km, 3), round(amin, 2), amode])
            fs.append(ft); added = True
        if added: n_zone += 1
    adp.addFeatures(fs)
    write_gpkg(al, os.path.join(P03, 'data', 'zones_taz', 'access_transit.gpkg'), 'access_transit')
    log(f"access_transit: {len(fs)} connectors, {n_zone} โซนเข้าถึงราง (จาก 431)")
    log('04_TRANSIT DONE')
    app.exitQgis()

try:
    main()
except Exception:
    log('ERR', traceback.format_exc())
