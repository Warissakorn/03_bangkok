# -*- coding: utf-8 -*-
# Based on projects/02_thailand_transport/scripts/lib (2026-07-09).
"""transport_graph — shared library ของแบบจำลอง (แทนโค้ดซ้ำใน 08b/09*/10*/11/12)
- build_road_graph(): กราฟถนน noding ถูกต้อง (T-junction) + รองรับ one-way (directed)
- build_simple_graph(): กราฟราง/น้ำ/อากาศ (undirected)
- od_cost_matrix(), assign_pairs(), msa_equilibrium(): scipy dijkstra
- gravity_furness(), geh(), fit_stats(): แกนคำนวณโมเดล
ใช้ใน QGIS python (qpy.bat) — ต้องมี numpy + scipy
"""
import math
import numpy as np
from collections import defaultdict
from scipy.sparse.csgraph import dijkstra
from qgis.core import (QgsVectorLayer, QgsField, QgsFeature, QgsGeometry, QgsPointXY,
    QgsVectorFileWriter, QgsCoordinateTransformContext)
from qgis.PyQt.QtCore import QVariant
import os, csv as _csv
from .road_arcs import RoadArcs, edge_lookup
from .road_tags import directional_lanes, read_road_tags, road_direction


class Graph:
    """กราฟเครือข่าย: node coords + edge arrays + csr (directed หรือไม่ก็ได้)"""
    def __init__(self, nxy, Eu, Ev, Ec, Eg, Eoneway=None):
        self.nxy = np.asarray(nxy, dtype=float).reshape(-1, 2)
        self.Eu = np.asarray(Eu, dtype=np.intp)
        self.Ev = np.asarray(Ev, dtype=np.intp)
        self.Ec = np.asarray(Ec, dtype=float)     # ต้นทุนต่อ edge (นาที)
        self.Eg = Eg                              # geometry ต่อ edge
        self.Eoneway = (np.asarray(Eoneway) if Eoneway is not None
                        else np.zeros(len(Eu), dtype=int))
        self.nN = len(self.nxy); self.nE = len(self.Eu)
        self.directed = bool(self.Eoneway.any())
        self._arcs = RoadArcs(self.Eu, self.Ev, self.Eoneway, self.nN)
        self.rebuild_csr(self.Ec)

    def rebuild_csr(self, costs):
        """สร้าง csr ใหม่ด้วยต้นทุนที่กำหนด (ใช้ตอน equilibrium อัปเดตเวลา)"""
        self.csr, self.csr_edge_ids = self._arcs.build(costs)
        self.edge_of = edge_lookup(self.csr, self.csr_edge_ids)
        return self.csr

    def nearest(self, x, y=None):
        if y is None:  # QgsPointXY
            x, y = x.x(), x.y()
        dx = self.nxy[:, 0] - x; dy = self.nxy[:, 1] - y
        return int(np.argmin(dx*dx + dy*dy))


def _extract_polyline(g):
    if g.isMultipart():
        return [p for part in g.asMultiPolyline() for p in part]
    return g.asPolyline()


def _noded_edges(feats):
    """feats: list of (rounded_verts, pts, cost_per_km_factor_or_speed, oneway)
    คืน node/edge arrays โดย split ที่จุดตัดจริง (endpoint หรือ vertex ร่วม >=2 เส้น)"""
    vcount = defaultdict(int)
    for rv, _, _, _ in feats:
        for k in rv: vcount[k] += 1
    nodeset = set()
    for rv, _, _, _ in feats:
        nodeset.add(rv[0]); nodeset.add(rv[-1])
        # A ring with only one junction still needs a second routing node.
        if rv[0] == rv[-1]:
            distinct = [k for k in rv[1:-1] if k != rv[0]]
            if distinct:
                nodeset.add(distinct[len(distinct) // 2])
    for k, c in vcount.items():
        if c >= 2: nodeset.add(k)
    node_id = {}; nxy = []
    Eu = []; Ev = []; Elen = []; Emeta = []; Eg = []; Eow = []
    for rv, pl, meta, ow in feats:
        idxs = [i for i, k in enumerate(rv) if k in nodeset]
        for a, b in zip(idxs[:-1], idxs[1:]):
            ka, kb = rv[a], rv[b]
            if ka == kb: continue
            for k, p in ((ka, pl[a]), (kb, pl[b])):
                if k not in node_id:
                    node_id[k] = len(nxy); nxy.append((p.x(), p.y()))
            sub = pl[a:b+1]
            if ow < 0:
                ka, kb = kb, ka
                sub.reverse()
            gs = QgsGeometry.fromPolylineXY(sub)
            Eu.append(node_id[ka]); Ev.append(node_id[kb])
            Elen.append(gs.length()); Emeta.append(meta); Eg.append(gs); Eow.append(abs(ow))
    return nxy, Eu, Ev, Elen, Emeta, Eg, Eow


def _separate_grades(feats):
    """Create separate vertices at coincident roads on different levels."""
    grades_at = defaultdict(set)
    endpoints_at = defaultdict(int)
    interior = set()
    for vertices, _, meta, _ in feats:
        for i, vertex in enumerate(vertices):
            grades_at[vertex].add(meta['grade'])
            if i in (0, len(vertices) - 1):
                endpoints_at[vertex] += 1
            else:
                interior.add(vertex)
    # A road can change grade where two endpoints meet with no crossing way.
    separate = {
        vertex for vertex, grades in grades_at.items()
        if len(grades) > 1 and (endpoints_at[vertex] != 2 or vertex in interior)
    }
    return [
        ([(*v, meta['grade']) if v in separate else v for v in vertices], points, meta, way)
        for vertices, points, meta, way in feats
    ]


def _road_number(f, field_indexes, name, default=0.0):
    index = field_indexes.get(name, -1)
    try:
        value = float(f[index]) if index >= 0 else default
    except (TypeError, ValueError):
        return default
    return value if math.isfinite(value) else default


def build_road_graph(layer, directed=True, min_speed=3.0, round_dp=1, default_lanes=2):
    """Build a road graph with physical edge IDs and generalized travel costs."""
    field_indexes = {field.name(): i for i, field in enumerate(layer.fields())}
    feats = []
    for feature in layer.getFeatures():
        geometry = feature.geometry()
        parts = geometry.asMultiPolyline() if geometry.isMultipart() else [geometry.asPolyline()]
        tags = read_road_tags(feature)
        direction = road_direction(tags) if directed else 0
        old_speed = max(_road_number(feature, field_indexes, 'speed_kmh', 40.0), min_speed)
        real_speed = _road_number(feature, field_indexes, 'speed_real_kmh')
        travel_min_per_km = 60.0 / max(real_speed, min_speed) if real_speed > 0 else 60.0 / old_speed
        if real_speed > 0:
            implicit_toll = 60.0 / old_speed - travel_min_per_km
            toll_min_per_km = max(0, _road_number(feature, field_indexes, 'toll_min_pkm', implicit_toll))
        else:
            toll_min_per_km = 0.0
        capacity_per_lane = _road_number(feature, field_indexes, 'capacity', 800.0)
        if capacity_per_lane <= 0:
            capacity_per_lane = 800.0
        forward, backward = directional_lanes(tags, direction, default_lanes)
        # Prepared fields describe the original OSM geometry orientation.
        if directed:
            forward = _road_number(feature, field_indexes, 'lanes_forward_i', forward)
            backward = _road_number(feature, field_indexes, 'lanes_backward_i', backward)
        if direction < 0:
            forward, backward = backward, forward
        model_forward, model_backward = (forward, 0) if direction else (forward, backward)
        raw_lanes = _road_number(feature, field_indexes, 'lanes')
        total_lanes = model_forward + model_backward
        if direction == 0 and raw_lanes == 1:
            total_lanes = 1
        # The legacy network has total lanes only. Keep their aggregate supply.
        if 'lanes_forward_i' not in field_indexes and raw_lanes > 0:
            total_lanes = raw_lanes
        meta = {
            'travel': travel_min_per_km,
            'toll': toll_min_per_km,
            'capacity': capacity_per_lane * total_lanes,
            'capacity_fwd': capacity_per_lane * model_forward,
            'capacity_rev': capacity_per_lane * model_backward,
            'way_id': int(_road_number(feature, field_indexes, 'osm_id')),
            'direction': -1 if direction < 0 else 1,
            'grade': int(_road_number(feature, field_indexes, 'grade_i')),
        }
        for points in parts:
            if len(points) < 2:
                continue
            vertices = [(round(p.x(), round_dp), round(p.y(), round_dp)) for p in points]
            feats.append((vertices, points, meta, direction))
    if 'grade_i' in field_indexes:
        feats = _separate_grades(feats)
    nxy, Eu, Ev, Elen, Emeta, Eg, Eow = _noded_edges(feats)
    length_m = np.asarray(Elen)
    travel = np.asarray([m['travel'] for m in Emeta])
    toll = np.asarray([m['toll'] for m in Emeta])
    Ec = length_m / 1000.0 * (travel + toll)
    G = Graph(nxy, Eu, Ev, Ec, Eg, Eow)
    G.Elen = length_m
    G.Espd = 60.0 / (travel + toll)
    G.Etravel_min = length_m / 1000.0 * travel
    G.Etoll_min = length_m / 1000.0 * toll
    G.Ecap_hr = np.asarray([m['capacity'] for m in Emeta])
    G.Ecap_forward_hr = np.asarray([m['capacity_fwd'] for m in Emeta])
    G.Ecap_backward_hr = np.asarray([m['capacity_rev'] for m in Emeta])
    G.Eway_ids = np.asarray([m['way_id'] for m in Emeta], dtype=np.int64)
    G.Eosm_dir = np.asarray([m['direction'] for m in Emeta], dtype=np.int8)
    return G


def build_simple_graph(layer, costmode='time', costfield=None, round_dp=1):
    """กราฟราง/น้ำ (costmode='time' ใช้ speed_kmh) หรือ air/sea (costmode='field')"""
    feats = []
    for f in layer.getFeatures():
        g = f.geometry(); pl = _extract_polyline(g)
        if len(pl) < 2: continue
        rv = [(round(p.x(), round_dp), round(p.y(), round_dp)) for p in pl]
        meta = (f[costfield] if costmode == 'field' else (f['speed_kmh'] or 40.0))
        feats.append((rv, pl, float(meta), 0))
    nxy, Eu, Ev, Elen, Emeta, Eg, _ = _noded_edges(feats)
    if costmode == 'field':
        Ec = Emeta
    else:
        Ec = [(L/1000.0)/max(s, 3.0)*60.0 for L, s in zip(Elen, Emeta)]
    return Graph(nxy, Eu, Ev, Ec, Eg)


# ---------------- routing / assignment ----------------

def od_cost_matrix(G, tie_nodes, batch=150):
    """เวลาเดินทางระหว่าง tie_nodes ทุกคู่ -> (Z,Z) numpy (inf = เข้าไม่ถึง)"""
    tn = np.asarray(tie_nodes); Z = len(tn)
    cost = np.full((Z, Z), np.inf)
    for s0 in range(0, Z, batch):
        dmat = dijkstra(G.csr, directed=G.directed, indices=tn[s0:s0+batch])
        cost[s0:s0+batch, :] = dmat[:, tn]
    return cost


def assign_pairs(G, demand, batch=120, costs=None):
    """AON assignment: demand = {origin_node: {dest_node: pcu}} -> flow ต่อ edge
    costs: ถ้าให้มา จะ rebuild csr ชั่วคราว (เช่นตอน equilibrium)"""
    if costs is not None: G.rebuild_csr(costs)
    flow = np.zeros(G.nE)
    origins = sorted(demand.keys())
    for s0 in range(0, len(origins), batch):
        srcs = origins[s0:s0+batch]
        dmat, pred = dijkstra(G.csr, directed=G.directed, indices=srcs,
                              return_predecessors=True)
        for bi, on in enumerate(srcs):
            ds = dmat[bi]; ps = pred[bi]
            acc = np.zeros(G.nN)
            for dn, v in demand[on].items(): acc[dn] += v
            if acc.sum() <= 0: continue
            for node in np.argsort(ds)[::-1]:
                if not np.isfinite(ds[node]): continue
                p = ps[node]
                if p < 0: continue
                e = G.edge_of.get((p, node))
                if e is not None:
                    flow[e] += acc[node]; acc[p] += acc[node]
    return flow


def assign_multi(G, demands, batch=120):
    """AON หลาย demand matrix ใน routing sweep เดียว (เส้นทางคงที่ ต่างกันแค่ปริมาณ)
    demands: list ของ {origin_node: {dest_node: value}} -> list ของ flow arrays"""
    K = len(demands)
    flows = [np.zeros(G.nE) for _ in range(K)]
    all_origins = sorted(set().union(*[set(d.keys()) for d in demands]))
    for s0 in range(0, len(all_origins), batch):
        srcs = all_origins[s0:s0+batch]
        dmat, pred = dijkstra(G.csr, directed=G.directed, indices=srcs,
                              return_predecessors=True)
        for bi, on in enumerate(srcs):
            ds = dmat[bi]; ps = pred[bi]
            order = np.argsort(ds)[::-1]
            for ki in range(K):
                dd = demands[ki].get(on)
                if not dd: continue
                acc = np.zeros(G.nN)
                for dn, v in dd.items(): acc[dn] += v
                if acc.sum() <= 0: continue
                for node in order:
                    if not np.isfinite(ds[node]): continue
                    p = ps[node]
                    if p < 0: continue
                    e = G.edge_of.get((p, node))
                    if e is not None:
                        flows[ki][e] += acc[node]; acc[p] += acc[node]
    return flows


def robust_tie(G, pts, sample_targets=None, min_reach=0.9, n_cand=6):
    """หา node ผูกต่อจุด โดยเลือก candidate ใกล้สุดที่เข้าถึงเครือข่ายส่วนใหญ่ได้
    (กัน centroid ติด stub ที่ one-way ตัดขาด) — ทดสอบด้วย dijkstra ไปยัง sample_targets"""
    ties = []
    nxy = G.nxy
    for p in pts:
        x, y = (p.x(), p.y()) if hasattr(p, 'x') else (p[0], p[1])
        dx = nxy[:, 0]-x; dy = nxy[:, 1]-y
        cand = np.argsort(dx*dx + dy*dy)[:n_cand]
        ties.append(cand)
    # ตรวจ candidate แรกทั้งชุดพร้อมกัน แล้วซ่อมเฉพาะตัวที่แย่
    first = np.array([c[0] for c in ties])
    targets = first if sample_targets is None else np.asarray(sample_targets)
    dmat = dijkstra(G.csr, directed=G.directed, indices=first)
    reach = np.isfinite(dmat[:, targets]).mean(axis=1)
    out = first.copy()
    for i in np.where(reach < min_reach)[0]:
        for c in ties[i][1:]:
            d = dijkstra(G.csr, directed=G.directed, indices=[c])[0]
            if np.isfinite(d[targets]).mean() >= min_reach:
                out[i] = c; break
    return out.tolist(), reach


def msa_equilibrium(G, demand, cap, t0, n_iter=25, alpha=0.15, beta=4.0, log=None):
    """MSA user-equilibrium: t = t0*(1+alpha*(v/cap)^beta) ; คืน flow เฉลี่ยลู่เข้า"""
    x = assign_pairs(G, demand, costs=t0)
    if log: log("  eq iter 1 (free-flow) maxflow=%.0f" % x.max())
    for n in range(2, n_iter+1):
        t = t0*(1.0 + alpha*np.power(np.maximum(x, 0)/np.maximum(cap, 1), beta))
        y = assign_pairs(G, demand, costs=t)
        x = x + (1.0/n)*(y - x)
        if log and (n % 5 == 0 or n == n_iter):
            gap = np.abs(y-x).sum()/max(x.sum(), 1)
            log("  eq iter %d gap=%.4f maxflow=%.0f" % (n, gap, x.max()))
    G.rebuild_csr(t0)  # คืนสถานะ free-flow
    return x


# ---------------- model core ----------------

def gravity_furness(P, A, cost, beta, n_iter=150, intrazonal_factor=0.5):
    """doubly-constrained gravity, f=exp(-beta*c); intrazonal c = factor*nearest"""
    Z = len(P)
    cc = np.array(cost, dtype=float)
    for i in range(Z):
        row = cc[i].copy(); row[i] = np.inf
        nn = np.nanmin(np.where(np.isfinite(row), row, np.inf))
        cc[i, i] = intrazonal_factor*nn if np.isfinite(nn) else 15.0
    f = np.where(np.isfinite(cc), np.exp(-beta*np.where(np.isfinite(cc), cc, 0)), 0.0)
    P = np.asarray(P, float); A = np.asarray(A, float)
    A2 = A*(P.sum()/max(A.sum(), 1e-9))
    a = np.ones(Z); b = np.ones(Z)
    for _ in range(n_iter):
        a = 1.0/np.maximum((f*(b*A2)).sum(1), 1e-12)
        b = 1.0/np.maximum((f.T*(a*P)).sum(1), 1e-12)
    return (a[:, None]*P[:, None])*(b[None, :]*A2[None, :])*f


def geh(m, c):
    return math.sqrt(2*(m-c)**2/(m+c)) if (m+c) > 0 else 0.0


def fit_stats(modeled, observed):
    """คืน dict: k (LS through origin), geh5/geh10 (%), median_geh, r2, rmse — คำนวณหลัง scale k"""
    m = np.asarray(modeled, float); o = np.asarray(observed, float)
    k = float((m*o).sum()/max((m*m).sum(), 1e-12))
    cal = k*m
    g = np.array([geh(a, b) for a, b in zip(cal, o)])
    ssres = ((o-cal)**2).sum(); sstot = ((o-o.mean())**2).sum()
    return {'k': k, 'n': len(m),
            'geh5': float((g < 5).mean()*100), 'geh10': float((g < 10).mean()*100),
            'median_geh': float(np.median(g)),
            'r2': float(1-ssres/max(sstot, 1e-12)),
            'rmse': float(math.sqrt(ssres/len(m)))}


# ---------------- I/O helpers ----------------

def read_mode_od(csv_path, modes_weight, zidx, Z):
    """อ่าน mode_split csv -> OD matrix รวมโหมดตามน้ำหนัก (เช่น PCU)"""
    od = np.zeros((Z, Z))
    with open(csv_path, encoding='utf-8') as fh:
        for r in _csv.DictReader(fh):
            w = modes_weight.get(r['mode'])
            if w:
                i = zidx.get(int(r['orig_zone'])); j = zidx.get(int(r['dest_zone']))
                if i is not None and j is not None:
                    od[i][j] += float(r['trips'])*w
    return od


def write_flow_gpkg(G, flows_dict, out_path, layer_name):
    """flows_dict: {field: flow_array}; เขียนเฉพาะ edge ที่มี flow > 0"""
    lyr = QgsVectorLayer("LineString?crs=EPSG:32647", layer_name, "memory")
    dp = lyr.dataProvider()
    names = list(flows_dict.keys())
    dp.addAttributes([QgsField(n, QVariant.Double) for n in names])
    lyr.updateFields()
    arrays = [flows_dict[n] for n in names]
    feats = []
    for e in range(G.nE):
        tot = sum(a[e] for a in arrays)
        if tot <= 0: continue
        ft = QgsFeature(lyr.fields()); ft.setGeometry(G.Eg[e])
        ft.setAttributes([round(float(a[e]), 1) for a in arrays])
        feats.append(ft)
    dp.addFeatures(feats)
    if os.path.exists(out_path): os.remove(out_path)
    o = QgsVectorFileWriter.SaveVectorOptions()
    o.driverName = "GPKG"; o.layerName = layer_name
    result = QgsVectorFileWriter.writeAsVectorFormatV3(lyr, out_path, QgsCoordinateTransformContext(), o)
    if result[0] != QgsVectorFileWriter.NoError:
        raise RuntimeError(f'Could not write {out_path}: {result[1]}')
    return len(feats)
