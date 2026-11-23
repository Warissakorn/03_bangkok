# -*- coding: utf-8 -*-
"""03_network — โครงข่ายถนน BMR + ค่าผ่านทางเป็น generalized cost
- reproject 32647, ใส่ speed/capacity/oneway ตาม convention ของ 02
- ค่าผ่านทาง: จับคู่ toll='yes' หรือ name/ref ตรง config/tolls.csv
  -> เกลี่ยค่าผ่านทาง (บาท -> นาทีด้วย VOT_GEN) ต่อ กม. ของสายทางนั้น
  -> เข้ารหัสเป็น "ความเร็วประสิทธิผล": v_eff = 1/(1/v_real + toll_min_pkm/60)
     (คงถูกต้องเมื่อ noding split edge เพราะทั้งสองเทอมเป็นต่อ-กม.;
      BPR จะคูณ toll ด้วย congestion factor เล็กน้อย — จดใน LIMITATIONS)
- diagnostic: connectivity + reachability ของ motorway จาก centroid
out: data/network/network_bmr.gpkg ; log -> output/_03.log
"""
import os, sys, re, csv, traceback, random
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
sys.path.insert(0, os.path.join(P03, 'scripts'))
import model_params as mp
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
}

def parse_speed(maxspeed, hw):
    if maxspeed:
        s = str(maxspeed).strip().lower().replace('km/h', '').replace('kmh', '').strip()
        try: return float(s.split()[0])
        except Exception: pass
    return DEFAULT.get(hw, (40, 800))[0]

def main():
    app = QgsApplication([], False); app.initQgis(); Processing.initialize()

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
    fld = {n: rep.fields().indexOf(n) for n in ['highway', 'maxspeed', 'oneway', 'name', 'ref', 'toll']}
    fac_len = {fid: 0.0 for fid, _, _ in facs}
    feat_fac = {}      # fid_feature -> facility_id
    toll_unmatched = []
    for f in rep.getFeatures():
        nm = ' '.join(str(f[k]) for k in ['name', 'ref'] if fld[k] >= 0 and f[k])
        toll_tag = (str(f['toll']).lower() == 'yes') if fld['toll'] >= 0 else False
        hit = None
        for fid, pat, thb in facs:
            if nm and pat.search(nm):
                hit = fid; break
        if hit:
            feat_fac[f.id()] = hit
            fac_len[hit] += f.geometry().length() / 1000.0
        elif toll_tag:
            toll_unmatched.append(f.id())
    fac_thb = {fid: thb for fid, _, thb in facs}
    fac_pkm = {}
    for fid in fac_len:
        if fac_len[fid] > 0:
            fac_pkm[fid] = (fac_thb[fid] / mp.VOT_GEN) / fac_len[fid]  # นาที/กม.
            log(f"  {fid}: {fac_len[fid]:.1f} km, toll {fac_thb[fid]:.0f} THB "
                f"-> {fac_pkm[fid]:.3f} min/km")
        else:
            log(f"  {fid}: MATCH 0 km (pattern ไม่เจอ)")
    avg_pkm = (np.mean([v for v in fac_pkm.values()]) if fac_pkm else
               (mp.TOLL_DEFAULT_THB / mp.VOT_GEN) / 15.0)
    log(f"unmatched toll=yes: {len(toll_unmatched)} features -> ใช้ค่าเฉลี่ย {avg_pkm:.3f} min/km")

    # ── pass 2: ใส่ attribute ──
    rep.startEditing()
    for n, t in [('length_m', QVariant.Double), ('speed_kmh', QVariant.Double),
                 ('speed_real_kmh', QVariant.Double), ('travel_min', QVariant.Double),
                 ('capacity', QVariant.Int), ('oneway_i', QVariant.Int),
                 ('toll_min_pkm', QVariant.Double), ('facility_id', QVariant.String)]:
        if rep.fields().indexOf(n) == -1:
            rep.addAttribute(QgsField(n, t))
    rep.updateFields()
    fi = {n: rep.fields().indexOf(n) for n in
          ['length_m', 'speed_kmh', 'speed_real_kmh', 'travel_min', 'capacity',
           'oneway_i', 'toll_min_pkm', 'facility_id']}
    n_toll = 0
    unmatched_set = set(toll_unmatched)
    for f in rep.getFeatures():
        hw = f['highway']; L = f.geometry().length()
        v = parse_speed(f['maxspeed'] if fld['maxspeed'] >= 0 else None, hw)
        cap = DEFAULT.get(hw, (40, 800))[1]
        ow = f['oneway'] if fld['oneway'] >= 0 else None
        owi = 1 if str(ow).lower() in ('yes', 'true', '1', '-1') else 0
        fac = feat_fac.get(f.id())
        pkm = fac_pkm.get(fac, 0.0) if fac else (avg_pkm if f.id() in unmatched_set else 0.0)
        v_eff = 1.0 / (1.0 / max(v, 5) + pkm / 60.0) if pkm > 0 else v
        if pkm > 0: n_toll += 1
        tmin = (L / 1000.0) / max(v, 5) * 60.0
        vals = {'length_m': round(L, 1), 'speed_kmh': round(v_eff, 2),
                'speed_real_kmh': v, 'travel_min': round(tmin, 4), 'capacity': cap,
                'oneway_i': owi, 'toll_min_pkm': round(pkm, 4), 'facility_id': fac or ''}
        for k, val in vals.items():
            rep.changeAttributeValue(f.id(), fi[k], val)
    rep.commitChanges()
    log('toll-coded features:', n_toll)

    OUT = os.path.join(P03, 'data', 'network', 'network_bmr.gpkg')
    if os.path.exists(OUT): os.remove(OUT)
    o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = 'GPKG'; o.layerName = 'network_bmr'
    QgsVectorFileWriter.writeAsVectorFormatV3(rep, OUT, QgsCoordinateTransformContext(), o)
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
    app.exitQgis()

try:
    main()
except Exception:
    log('ERR', traceback.format_exc())
