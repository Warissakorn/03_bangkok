# -*- coding: utf-8 -*-
"""transit_graph — กราฟรถไฟฟ้า BMR (โมดูลใหม่ของโปรเจ็ค 03; lib เดิม FROZEN)

โครงสร้างกราฟ (คิดทุกอย่างเป็นนาที-เทียบเท่า, ค่าโดยสารแปลงด้วย VOT):
  node = track node ต่อสาย (แยก id ต่อสาย — รางร่วมไม่ใช่จุดเปลี่ยนสาย) + base node ต่อสถานี
  edge ราง (ต่อสาย)   : cost = ivt + fare_per_km/VOT ต่อ กม.
  edge ขึ้นรถ (base->track): cost = headway/2 + TRANSFER_PENALTY + fare_base/VOT
  edge ลงรถ (track->base): cost = 0
  edge เดินเปลี่ยนสถานี (base<->base <=300ม.): cost = dist/WALK_KMH
เส้นทางสถานี->สถานี = dijkstra => เปลี่ยนสายจ่าย alight(0)+walk+board โดยอัตโนมัติ
หมายเหตุ: fare cap ไม่ถูกใช้ในการ route (โอเวอร์ประมาณทริปยาว) — จดใน LIMITATIONS
ivt ระหว่างสถานีมาจาก track graph จริง (noding ด้วย _noded_edges ของ lib เดิม)
=> รองรับสายวนซ้ำ (MRT น้ำเงินช่วงท่าพระ) โดยไม่ต้องเรียง chainage
"""
import csv, re
import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra, connected_components
from qgis.core import QgsGeometry, QgsPointXY
from lib.transport_graph import _extract_polyline, _noded_edges


def load_lines(csv_path):
    lines = []
    with open(csv_path, encoding='utf-8') as fh:
        for r in csv.DictReader(fh):
            r['pat'] = re.compile(r['match_pattern'], re.I)
            for k in ('speed_kmh', 'headway_peak_min', 'fare_base_thb',
                      'fare_per_km_thb', 'fare_cap_thb'):
                r[k] = float(r[k])
            r['n_stations_expect'] = int(r['n_stations_expect'])
            lines.append(r)
    return lines


def _feat_text(f, fields):
    idx = {fld.name() for fld in f.fields()}
    return ' '.join(str(f[k]) for k in fields if k in idx and f[k])


# ชนิด route relation ที่ยอมรับต่อโหมดของสาย (กันรถรางประวัติศาสตร์ route=railway
# ชื่อ "รถรางสายสีลม" ไป match กับ BTS สีลม และกัน SRT intercity/ขบวนรถไฟ)
ROUTE_TYPES = {'subway': ('subway',), 'monorail': ('monorail',),
               'rail': ('train',), 'light_rail': ('light_rail',)}


def match_geometry(lines, routes_layer, ways_layer, log):
    """คืน {line_id: [polyline(list ของ QgsPointXY)]} (CRS ตาม layer ที่ส่งเข้า = 32647)
    หลัก: route relations (ชนิด route ต้องตรงโหมด); fallback: ways ที่ name/ref ตรง pattern"""
    parts = {ln['line_id']: [] for ln in lines}
    n_rel = {ln['line_id']: 0 for ln in lines}
    rt_idx = routes_layer.fields().indexOf('route')
    for f in routes_layer.getFeatures():
        txt = _feat_text(f, ['name', 'ref', 'network', 'operator'])
        rt = str(f['route']) if rt_idx >= 0 else ''
        for ln in lines:
            if rt in ROUTE_TYPES.get(ln['mode'], ()) and ln['pat'].search(txt):
                g = f.geometry()
                if g.isMultipart():
                    for pl in g.asMultiPolyline():
                        if len(pl) >= 2: parts[ln['line_id']].append(pl)
                else:
                    pl = g.asPolyline()
                    if len(pl) >= 2: parts[ln['line_id']].append(pl)
                n_rel[ln['line_id']] += 1
                break
    for ln in lines:
        lid = ln['line_id']
        if parts[lid]:
            log(f"  {lid}: {n_rel[lid]} relations, {len(parts[lid])} parts")
        else:
            # fallback: ประกอบจาก ways (railway= ต้องตรงโหมด)
            nw = 0
            rw_idx = ways_layer.fields().indexOf('railway')
            for f in ways_layer.getFeatures():
                txt = _feat_text(f, ['name', 'ref'])
                rw = str(f['railway']) if rw_idx >= 0 else ''
                if txt and rw == ln['mode'] and ln['pat'].search(txt):
                    pl = _extract_polyline(f.geometry())
                    if len(pl) >= 2:
                        parts[lid].append(pl); nw += 1
            log(f"  {lid}: relation ไม่พบ -> ways fallback {nw} ways "
                + ('OK' if nw else 'FAIL'))
    return parts


class TransitNet:
    """กราฟ transit รวมทุกสาย + สถานี (หน่วย cost = นาที-เทียบเท่า)"""
    def __init__(self):
        self.nxy = []          # (x,y) ต่อ node
        self.Eu = []; self.Ev = []; self.Ec = []; self.Ekind = []; self.Eline = []
        self.Eg = []           # geometry ต่อ edge (track = แนวรางจริง, อื่น = เส้นตรง)
        self.st_xy = []        # (x,y) ต่อสถานี
        self.st_name = []
        self.st_lines = []     # set ของ line_id ต่อสถานี
        self.st_base = []      # node id ของ base node ต่อสถานี
        self.line_edge_idx = {}  # line_id -> list ของ edge index (ราง) สำหรับ loading

    def add_edge(self, u, v, c, kind, line='', geom=None):
        self.Eu.append(u); self.Ev.append(v); self.Ec.append(c)
        self.Ekind.append(kind); self.Eline.append(line)
        if geom is None:
            geom = QgsGeometry.fromPolylineXY(
                [QgsPointXY(*self.nxy[u]), QgsPointXY(*self.nxy[v])])
        self.Eg.append(geom)

    def finalize(self):
        self.nN = len(self.nxy); self.nE = len(self.Eu)
        Eu = np.asarray(self.Eu); Ev = np.asarray(self.Ev); Ec = np.asarray(self.Ec, float)
        rows = np.concatenate([Eu, Ev]); cols = np.concatenate([Ev, Eu])
        data = np.concatenate([Ec, Ec])
        self.csr = csr_matrix((data, (rows, cols)), shape=(self.nN, self.nN))
        # edge lookup ทั้งสองทิศ -> edge index (ivt เท่ากันสองทาง)
        self.edge_of = {}
        for e in range(self.nE):
            self.edge_of[(self.Eu[e], self.Ev[e])] = e
            self.edge_of[(self.Ev[e], self.Eu[e])] = e


def build_transit_net(line_parts, lines, stations_layer, prm, log):
    """สร้างกราฟรวม: prm ต้องมี VOT_GEN, WALK_KMH, TRANSFER_PENALTY_MIN, STATION_SNAP_M"""
    TN = TransitNet()
    # ── สถานี ──
    for f in stations_layer.getFeatures():
        p = f.geometry().asPoint()
        TN.st_xy.append((p.x(), p.y()))
        idx = {fld.name() for fld in f.fields()}
        TN.st_name.append(str(f['name']) if 'name' in idx and f['name'] else '?')
        TN.st_lines.append(set())
    S = len(TN.st_xy)
    st_xy = np.asarray(TN.st_xy)

    # ── track graph ต่อสาย: ทุก vertex เป็น node บนกริด 25 ม. ──
    # (OSM รางขาไป-กลับเป็นเส้นคู่ขนานห่าง ~10-20 ม. ไม่แชร์ vertex — กริด 25 ม.
    #  merge ให้เป็นแนวเดียว; vertex ถี่ทำให้สถานี snap เจอแน่ใน 300 ม.)
    GRID = 25.0
    lcfg = {ln['line_id']: ln for ln in lines}
    for lid, parts in line_parts.items():
        if not parts: continue
        ln = lcfg[lid]
        node_key = {}; lxy = []; ledges = {}
        for pl in parts:
            prev = None
            for p in pl:
                k = (round(p.x() / GRID), round(p.y() / GRID))
                if k not in node_key:
                    node_key[k] = len(lxy); lxy.append((p.x(), p.y()))
                cur = node_key[k]
                if prev is not None and cur != prev:
                    a, b = (prev, cur) if prev < cur else (cur, prev)
                    L = ((lxy[a][0] - lxy[b][0]) ** 2 + (lxy[a][1] - lxy[b][1]) ** 2) ** 0.5
                    if (a, b) not in ledges or L < ledges[(a, b)]:
                        ledges[(a, b)] = L
                prev = cur
        # เชื่อมชิ้นที่ยังแยก (เช่นรางคู่ห่าง >25ม.): จับคู่ node ใกล้สุดข้าม component
        nn = len(lxy)
        if nn:
            from scipy.sparse import csr_matrix as _csr
            axy = np.asarray(lxy)
            for _try in range(20):
                if not ledges: break
                r = np.array([a for a, b in ledges]); c = np.array([b for a, b in ledges])
                m = _csr((np.ones(len(r)), (r, c)), shape=(nn, nn))
                ncomp, lab = connected_components(m, directed=False)
                if ncomp <= 1: break
                # หา component คู่ใกล้สุด
                sizes = np.bincount(lab)
                main = int(np.argmax(sizes))
                best = (1e18, None, None)
                for other in range(ncomp):
                    if other == main: continue
                    ia = np.where(lab == main)[0]; ib = np.where(lab == other)[0]
                    d2 = ((axy[ia][:, None, :] - axy[ib][None, :, :]) ** 2).sum(-1)
                    k = np.unravel_index(np.argmin(d2), d2.shape)
                    if d2[k] < best[0]:
                        best = (d2[k], int(ia[k[0]]), int(ib[k[1]]))
                if best[1] is None or best[0] > 300.0 ** 2:
                    break
                a, b = (best[1], best[2]) if best[1] < best[2] else (best[2], best[1])
                ledges[(a, b)] = best[0] ** 0.5
        off = len(TN.nxy)
        TN.nxy.extend(lxy)
        ivt_pkm = 60.0 / max(ln['speed_kmh'], 5)                    # นาที/กม.
        fare_pkm = ln['fare_per_km_thb'] / prm['VOT_GEN']           # นาที-เทียบเท่า/กม.
        idxs = []
        for (a, b), L in ledges.items():
            km = L / 1000.0
            gs = QgsGeometry.fromPolylineXY([QgsPointXY(*lxy[a]), QgsPointXY(*lxy[b])])
            TN.add_edge(off + a, off + b, km * (ivt_pkm + fare_pkm), 'track', lid, gs)
            idxs.append(len(TN.Eu) - 1)
        TN.line_edge_idx[lid] = idxs
        # ── ผูกสถานีเข้าสาย: สถานีที่อยู่ใน SNAP ของ track node ใดๆ ──
        txy = np.asarray(lxy)
        board_c = (ln['headway_peak_min'] / 2.0 + prm['TRANSFER_PENALTY_MIN']
                   + ln['fare_base_thb'] / prm['VOT_GEN'])
        n_st = 0
        for s in range(S):
            d2 = ((txy - st_xy[s]) ** 2).sum(axis=1)
            j = int(np.argmin(d2))
            if d2[j] <= prm['STATION_SNAP_M'] ** 2:
                TN.st_lines[s].add(lid)
                # base node สร้างทีหลัง — เก็บ (s, track node, board_c) ไว้ก่อน
                TN.__dict__.setdefault('_pend', []).append((s, off + j, board_c, lid))
                n_st += 1
        log(f"  {lid}: track {len(idxs)} edges, สถานีผูก {n_st} "
            f"(คาด {ln['n_stations_expect']}) "
            + ('OK' if abs(n_st - ln['n_stations_expect']) <= 2 else 'WARN'))

    # ── base nodes เฉพาะสถานีที่ผูกได้อย่างน้อย 1 สาย ──
    active = [s for s in range(S) if TN.st_lines[s]]
    TN.st_base = [-1] * S
    for s in active:
        TN.st_base[s] = len(TN.nxy)
        TN.nxy.append(tuple(st_xy[s]))
    for (s, tnode, board_c, lid) in TN.__dict__.get('_pend', []):
        b = TN.st_base[s]
        TN.add_edge(b, tnode, board_c, 'board', lid)   # ขึ้น (คิด wait+fare_base)
        TN.add_edge(tnode, b, 0.0, 'alight', lid)      # ลง (ฟรี) — csr เป็น undirected
    # หมายเหตุ: csr undirected ทำให้ board/alight สมมาตร -> ใช้ค่า min(0, board)?
    # แก้: สร้าง edge เดียว base<->track ด้วย cost = board_c/2 ทั้งขึ้นและลง
    # (ทริปหนึ่งครั้งจ่าย board_c/2 ตอนขึ้น + board_c/2 ตอนลง = board_c ต่อการใช้สายพอดี
    #  และการเปลี่ยนสายจ่าย board_c/2+board_c'/2 + walk — ยอมรับได้ จดใน docs)

    # ── เดินเชื่อมระหว่างสถานี (interchange) ──
    axy = np.asarray([st_xy[s] for s in active])
    walk_pkm = 60.0 / prm['WALK_KMH']
    n_walk = 0
    for i in range(len(active)):
        d = np.sqrt(((axy - axy[i]) ** 2).sum(axis=1))
        for j in np.where((d > 0) & (d <= prm['STATION_SNAP_M']))[0]:
            if j > i:
                si, sj = active[i], active[int(j)]
                TN.add_edge(TN.st_base[si], TN.st_base[sj],
                            (d[int(j)] / 1000.0) * walk_pkm * prm.get('WALK_DETOUR', 1.3),
                            'walk', '')
                n_walk += 1
    log(f"  interchange walk edges: {n_walk}")
    TN.finalize()
    return TN


def fix_board_symmetry(TN):
    """csr เป็น undirected: แปลง board(c)/alight(0) ที่ซ้ำกันเป็น edge เดียว c/2
    เรียกก่อน finalize ไม่ได้ (ต้อง rebuild) — จึง rebuild ที่นี่"""
    seen = {}
    for e in range(TN.nE):
        if TN.Ekind[e] in ('board', 'alight'):
            key = (min(TN.Eu[e], TN.Ev[e]), max(TN.Eu[e], TN.Ev[e]), TN.Eline[e])
            seen.setdefault(key, []).append(e)
    keep = np.ones(TN.nE, bool)
    for key, es in seen.items():
        cost = sum(TN.Ec[e] for e in es) / 2.0   # (board_c + 0)/2
        e0 = es[0]
        TN.Ec[e0] = cost; TN.Ekind[e0] = 'board'
        for e in es[1:]:
            keep[e] = False
    TN.Eu = [u for e, u in enumerate(TN.Eu) if keep[e]]
    TN.Ev = [v for e, v in enumerate(TN.Ev) if keep[e]]
    TN.Ec = [c for e, c in enumerate(TN.Ec) if keep[e]]
    TN.Ekind = [k for e, k in enumerate(TN.Ekind) if keep[e]]
    TN.Eline = [l for e, l in enumerate(TN.Eline) if keep[e]]
    TN.Eg = [g for e, g in enumerate(TN.Eg) if keep[e]]
    # rebuild line_edge_idx (track index เลื่อน)
    old2new = np.cumsum(keep) - 1
    for lid in TN.line_edge_idx:
        TN.line_edge_idx[lid] = [int(old2new[e]) for e in TN.line_edge_idx[lid] if keep[e]]
    TN.finalize()
    return TN


def station_gc_matrix(TN):
    """GC สถานี->สถานี (นาที-เทียบเท่า) เฉพาะสถานี active; คืน (ids, mat)"""
    ids = [s for s in range(len(TN.st_base)) if TN.st_base[s] >= 0]
    bases = np.array([TN.st_base[s] for s in ids])
    dmat = dijkstra(TN.csr, directed=False, indices=bases)
    return ids, dmat[:, bases]


def assign_transit(TN, demand_pairs):
    """AON โหลด demand สถานี->สถานี ลงกราฟ transit
    demand_pairs: {(s_i, s_j): trips} (station index) -> flow ต่อ edge + boardings ต่อสาย"""
    flow = np.zeros(TN.nE)
    board_line = {}
    by_o = {}
    for (si, sj), v in demand_pairs.items():
        if TN.st_base[si] < 0 or TN.st_base[sj] < 0 or v <= 0: continue
        by_o.setdefault(si, {})[sj] = by_o.setdefault(si, {}).get(sj, 0) + v
    for si, dests in by_o.items():
        src = TN.st_base[si]
        d, pred = dijkstra(TN.csr, directed=False, indices=src,
                           return_predecessors=True)
        for sj, v in dests.items():
            node = TN.st_base[sj]
            if not np.isfinite(d[node]): continue
            while pred[node] >= 0:
                p = pred[node]
                e = TN.edge_of.get((p, node))
                if e is not None:
                    flow[e] += v
                    if TN.Ekind[e] == 'board':
                        board_line[TN.Eline[e]] = board_line.get(TN.Eline[e], 0) + v
                node = p
    # หลัง fix_board_symmetry ทุกการใช้สายผ่าน board edge 2 ครั้ง (เข้า+ออก) -> หาร 2
    board_line = {k: v / 2.0 for k, v in board_line.items()}
    return flow, board_line


def build_project_transit(p03, prm, log):
    """สร้าง TransitNet จากไฟล์ของโปรเจ็ค (ใช้ใน script 10/12 — ให้ index ตรงกับที่
    04 เขียนไว้เพราะ input เดียวกัน deterministic; ถ้าแก้ 04 ต้องแก้ที่นี่ให้ตรง)"""
    import os
    import processing
    from qgis.core import QgsVectorLayer, QgsCoordinateReferenceSystem
    UTM = QgsCoordinateReferenceSystem('EPSG:32647')
    def reproj(src):
        return processing.run('native:reprojectlayer',
            {'INPUT': src, 'TARGET_CRS': UTM, 'OUTPUT': 'memory:'})['OUTPUT']
    T = lambda f: os.path.join(p03, 'data', 'transit', f)
    lines = load_lines(os.path.join(p03, 'config', 'transit_lines.csv'))
    routes = reproj(QgsVectorLayer(T('rail_routes_raw.gpkg') + '|layername=rail_routes_raw', 'r', 'ogr'))
    ways = reproj(QgsVectorLayer(T('rail_lines_raw.gpkg') + '|layername=rail_lines_raw', 'w', 'ogr'))
    stns = reproj(QgsVectorLayer(T('rail_stations_raw.gpkg') + '|layername=rail_stations_raw', 's', 'ogr'))
    parts = match_geometry(lines, routes, ways, log)
    TN = build_transit_net(parts, lines, stns, prm, log)
    return fix_board_symmetry(TN), lines


def check_connectivity(TN, log):
    ncomp, labels = connected_components(TN.csr, directed=False)
    bases = np.array([b for b in TN.st_base if b >= 0])
    lab = labels[bases]
    main = np.bincount(lab).max() / max(len(bases), 1)
    log(f"  transit components: {ncomp}, สถานีใน component หลัก {main*100:.1f}% "
        + ('OK' if main >= 0.95 else 'WARN'))
    return main
