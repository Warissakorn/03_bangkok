# -*- coding: utf-8 -*-
"""03_network — โครงข่ายถนน BMR + ค่าผ่านทางเป็น generalized cost
- reproject 32647 และใช้แท็ก OSM กำหนดสิทธิ์เข้าถึง ทิศทาง จำนวนเลน และระดับถนน
- ค่าผ่านทาง: ใช้ toll='yes' และจับคู่ name/ref ของมอเตอร์เวย์กับ config/tolls.csv
  -> เกลี่ยค่าผ่านทาง (บาท -> นาทีด้วย VOT_GEN) ต่อ กม. ของสายทางนั้น
  -> เข้ารหัสเป็น "ความเร็วประสิทธิผล": v_eff = 1/(1/v_real + toll_min_pkm/60)
     (เก็บ speed_real_kmh และ toll_min_pkm แยกเพื่อคำนวณ congestion
      จากเวลาเดินทางจริง ส่วน speed_kmh รองรับผู้อ่านเลเยอร์เดิม)
- diagnostic: connectivity + reachability ของ motorway จาก centroid
out: data/network/network_bmr.gpkg ; log -> output/_03.log
"""
import os, sys, re, csv, traceback, random
from collections import Counter
from tempfile import TemporaryDirectory
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
sys.path.insert(0, os.path.join(P03, 'scripts'))
import model_params as mp
from lib.road_tags import (directional_lanes, is_public_motor_road, read_road_tags,
                           road_direction, road_grade, speed_kmh)
import processing
from processing.core.Processing import Processing
from qgis.core import (QgsApplication, QgsVectorLayer, QgsField, QgsVectorFileWriter,
    QgsCoordinateReferenceSystem, QgsCoordinateTransformContext)
from qgis.PyQt.QtCore import QVariant

LOG = open(os.path.join(P03, 'output', '_03.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

# (free-flow speed กม./ชม., capacity PCU/ชม./เลน) — ช้ากว่าประเทศ (บริบทเมือง) ยกเว้นทางด่วน
DEFAULT = {
    'motorway': (100, 2000), 'motorway_link': (60, 1500),
    'trunk': (80, 1800), 'trunk_link': (45, 1400),
    'primary': (60, 1600), 'primary_link': (40, 1200),
    'secondary': (50, 1400), 'secondary_link': (35, 1000),
    'tertiary': (45, 1000), 'tertiary_link': (30, 800),
    'unclassified': (40, 800), 'road': (40, 800), 'living_street': (20, 400),
    'residential': (30, 800), 'service': (20, 500),
}

def tag_text(value):
    text = '' if value is None else str(value).strip()
    return '' if text.lower() == 'null' else text

def main():
    # ── ตาราง toll ──
    facs = []
    with open(os.path.join(P03, 'config', 'tolls.csv'), encoding='utf-8') as fh:
        for r in csv.DictReader(fh):
            facs.append((r['facility_id'], re.compile(r['match_pattern'], re.I),
                         float(r['toll_thb_car'])))
    log('toll facilities:', len(facs))

    src = QgsVectorLayer(os.path.join(P03, 'data', 'network', 'roads_bmr_4326.gpkg') +
                         '|layername=roads_bmr', 'r', 'ogr')
    assert src.isValid()
    log('raw roads:', src.featureCount())
    rep = processing.run('native:reprojectlayer',
        {'INPUT': src, 'TARGET_CRS': QgsCoordinateReferenceSystem('EPSG:32647'),
         'OUTPUT': 'memory:net'})['OUTPUT']

    # ── pass 1: จับคู่ facility + รวมความยาว ──
    fld = {n: rep.fields().indexOf(n) for n in ['maxspeed', 'name', 'ref', 'toll']}
    fac_len = {fid: 0.0 for fid, _, _ in facs}
    feat_fac = {}
    toll_unmatched = set()
    road_attrs = {}
    excluded = []
    directions = Counter()
    for f in rep.getFeatures():
        tags = read_road_tags(f)
        if not is_public_motor_road(tags) or f.geometry().length() <= 0:
            excluded.append(f.id())
            continue
        direction = road_direction(tags)
        directions[direction] += 1
        forward, backward = directional_lanes(tags, direction, mp.DEFAULT_LANES)
        road_attrs[f.id()] = (direction, forward, backward, road_grade(tags))
        toll = tag_text(f['toll']).lower() if fld['toll'] >= 0 else ''
        toll_tag = toll in ('yes', 'true', '1')
        if toll in ('no', 'false', '0'):
            continue
        # Names on parallel surface roads can match an expressway's name.
        if not toll_tag and f['highway'] not in ('motorway', 'motorway_link'):
            continue
        name = tag_text(f['name']) if fld['name'] >= 0 else ''
        refs = tag_text(f['ref']).split(';') if fld['ref'] >= 0 else []
        labels = [label.strip() for label in (name, *refs) if label.strip()]
        hit = None
        for fid, pat, _ in facs:
            if any(pat.search(label) for label in labels):
                hit = fid
                break
        if hit:
            feat_fac[f.id()] = hit
            # Approximate a single traversal length when the two
            # carriageways are represented by separate one-way OSM ways.
            length_km = f.geometry().length() / 1000.0
            fac_len[hit] += length_km * (0.5 if direction else 1.0)
        elif toll_tag:
            toll_unmatched.add(f.id())
    if not road_attrs:
        raise ValueError('No usable roads in input')
    log('excluded private/closed/empty ways:', len(excluded))
    log('direction counts:', dict(sorted(directions.items())))
    fac_thb = {fid: thb for fid, _, thb in facs}
    fac_pkm = {}
    for fid in fac_len:
        if fac_len[fid] > 0:
            fac_pkm[fid] = (fac_thb[fid] / mp.VOT_GEN) / fac_len[fid]  # นาที/กม.
            log(f"  {fid}: {fac_len[fid]:.1f} km, toll {fac_thb[fid]:.0f} THB "
                f"-> {fac_pkm[fid]:.3f} min/km")
        else:
            log(f"  {fid}: MATCH 0 km (pattern ไม่เจอ)")
    avg_pkm = (float(np.mean(list(fac_pkm.values()))) if fac_pkm else
               (mp.TOLL_DEFAULT_THB / mp.VOT_GEN) / 15.0)
    log(f"unmatched toll=yes: {len(toll_unmatched)} features -> ใช้ค่าเฉลี่ย {avg_pkm:.3f} min/km")

    # ── pass 2: ใส่ attribute ──
    rep.startEditing()
    if excluded:
        rep.deleteFeatures(excluded)
    fields = [('length_m', QVariant.Double), ('speed_kmh', QVariant.Double),
              ('speed_real_kmh', QVariant.Double), ('travel_min', QVariant.Double),
              ('capacity', QVariant.Int), ('oneway_i', QVariant.Int),
              ('lanes_forward_i', QVariant.Int), ('lanes_backward_i', QVariant.Int),
              ('grade_i', QVariant.Int), ('toll_min_pkm', QVariant.Double),
              ('facility_id', QVariant.String)]
    for n, t in fields:
        if rep.fields().indexOf(n) == -1:
            rep.addAttribute(QgsField(n, t))
    rep.updateFields()
    fi = {n: rep.fields().indexOf(n) for n, _ in fields}
    n_toll = 0
    for f in rep.getFeatures():
        hw = f['highway']; L = f.geometry().length()
        default_speed, cap = DEFAULT.get(hw, (40, 800))
        v = speed_kmh(f['maxspeed'] if fld['maxspeed'] >= 0 else None, default_speed)
        owi, forward, backward, grade = road_attrs[f.id()]
        fac = feat_fac.get(f.id())
        pkm = fac_pkm.get(fac, 0.0) if fac else (avg_pkm if f.id() in toll_unmatched else 0.0)
        v_eff = 1.0 / (1.0 / max(v, 5) + pkm / 60.0) if pkm > 0 else v
        if pkm > 0: n_toll += 1
        tmin = (L / 1000.0) / max(v, 5) * 60.0
        vals = {'length_m': round(L, 1), 'speed_kmh': round(v_eff, 2),
                'speed_real_kmh': v, 'travel_min': round(tmin, 4), 'capacity': cap,
                'oneway_i': owi, 'lanes_forward_i': forward, 'lanes_backward_i': backward,
                'grade_i': grade, 'toll_min_pkm': round(pkm, 4), 'facility_id': fac or ''}
        for k, val in vals.items():
            rep.changeAttributeValue(f.id(), fi[k], val)
    if not rep.commitChanges():
        raise RuntimeError('Could not prepare road layer: ' + '; '.join(rep.commitErrors()))
    log('toll-coded features:', n_toll)

    OUT = os.path.join(P03, 'data', 'network', 'network_bmr.gpkg')
    o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = 'GPKG'; o.layerName = 'network_bmr'
    with TemporaryDirectory(dir=os.path.dirname(OUT)) as temp:
        staged = os.path.join(temp, os.path.basename(OUT))
        result = QgsVectorFileWriter.writeAsVectorFormatV3(rep, staged, QgsCoordinateTransformContext(), o)
        if result[0] != QgsVectorFileWriter.NoError:
            raise RuntimeError(f'Could not write road GPKG: {result}')
        os.replace(staged, OUT)
    log('wrote network_bmr:', rep.featureCount())

    # ── diagnostic: connectivity + motorway reachability ──
    from lib.transport_graph import build_road_graph
    from scipy.sparse.csgraph import connected_components, dijkstra
    net = QgsVectorLayer(OUT + '|layername=network_bmr', 'n', 'ogr')
    G = build_road_graph(net, directed=True)
    log(f"graph: {G.nN} nodes, {G.nE} edges, directed={G.directed}")
    ncomp, labels = connected_components(G.csr, directed=True, connection='weak')
    sizes = np.bincount(labels)
    main_share = sizes.max() / G.nN
    log(f"CHECK weak components: {ncomp}, largest {main_share*100:.1f}% "
        f"{'OK' if main_share >= 0.95 else 'WARN'}")

    cen = QgsVectorLayer(os.path.join(P03, 'data', 'zones_taz', 'taz_centroids_bmr.gpkg') +
                         '|layername=taz_centroids_bmr', 'c', 'ogr')
    pts = [f.geometry().asPoint() for f in cen.getFeatures()]
    random.seed(1); sample = random.sample(pts, min(30, len(pts)))
    ties = [G.nearest(p) for p in sample]
    dmat = dijkstra(G.csr, directed=True, indices=ties)
    hw_all = np.array([1 if m else 0 for m in
                       [G.Espd[e] >= 90 for e in range(G.nE)]])  # motorway-speed edges
    mask_mw = np.where(hw_all > 0)[0]
    if len(mask_mw):
        reach = np.isfinite(dmat[:, G.Eu[mask_mw]]).mean(axis=0)   # ต่อ edge: สัดส่วน centroid ที่ถึง
        pct = (reach >= 0.9).mean() * 100
        log(f"CHECK motorway edges ({len(mask_mw)}) reachable จาก >=90% ของ 30 centroids: "
            f"{pct:.1f}% {'OK' if pct >= 95 else 'WARN'}")
    else:
        log('CHECK motorway edges: none found WARN')
    log('03_NETWORK DONE')

if __name__ == '__main__':
    app = QgsApplication([], False)
    app.initQgis()
    Processing.initialize()
    try:
        main()
    except Exception:
        log('ERR', traceback.format_exc())
        raise
    finally:
        LOG.close()
        # Release layers created by main before shutting down QGIS providers.
        app.exitQgis()
