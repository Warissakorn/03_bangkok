# -*- coding: utf-8 -*-
"""cordon — subarea extraction จากโมเดลประเทศ (โมดูลใหม่ของโปรเจ็ค 03)

หลักการ: ต่อ origin หนึ่งจุด dijkstra ให้ predecessor tree แล้ว "พับ" เหตุการณ์
ข้าม cordon (เข้า/ออก) ตามเส้นทางด้วย pointer doubling (O(N log N) ต่อ origin,
เป็น numpy ล้วน — เร็วกว่า loop ตามลำดับระยะทางแบบ Python มาก):
  first_in/first_out = edge ข้ามครั้งแรกบนเส้นทาง (ใช้กับ I-E: สถานีออก)
  last_in/last_out   = edge ข้ามครั้งสุดท้าย (ใช้กับ E-I: สถานีเข้า, E-E: เข้า+ออก)
การจำแนก OD (o=origin node, d=dest node):
  in->in   = I-I  ทิ้ง (แทนด้วยโมเดล BMR) — แต่ถ้าเส้นทางแวะออกนอก (excursion)
             นับ crossing ไว้ตรวจความสอดคล้อง
  in->out  = I-E  สถานี = first_out[d]
  out->in  = E-I  สถานี = last_in[d]
  out->out = E-E ผ่าน ถ้า first_in>=0 และ last_out>=0 (เข้าแล้วออก) ไม่งั้น bypass ทิ้ง
ข้อจำกัด: เส้นทางที่ข้าม cordon >2 ครั้ง (ออก-เข้า-ออก) นับเฉพาะครั้งแรก/สุดท้าย
— ปริมาณน้อย ตรวจด้วย tolerance ±5% (ดู LIMITATIONS)
MSA = ค่าเฉลี่ยของ AON ทุกรอบ -> trace ทุกรอบแล้วเฉลี่ยด้วยน้ำหนักเท่ากัน
ให้ผลสอดคล้องกับ flow ที่ลู่เข้าแบบ near-exact
"""
import numpy as np
from scipy.sparse.csgraph import dijkstra


def find_cordon_edges(G, inside):
    """คืน list ของ (edge_idx, u, v, direction) ที่ปลายสองข้างอยู่คนละฝั่ง
    direction ต่อคู่ทิศ: (a,b) ข้าม 'in' ถ้า inside[b] และไม่ inside[a]"""
    out = []
    for e in range(G.nE):
        u, v = int(G.Eu[e]), int(G.Ev[e])
        if inside[u] == inside[v]:
            continue
        # ทิศ u->v
        out.append((e, u, v, 'in' if inside[v] else 'out'))
        if not G.Eoneway[e]:
            out.append((e, v, u, 'in' if inside[u] else 'out'))
    return out


def cluster_stations(cross, G, feat_attr, major_speed=55.0, cluster_m=500.0):
    """จัดกลุ่มจุดข้ามเป็นสถานี external
    cross: จาก find_cordon_edges; feat_attr(e) -> (name, ref, highway) ของ edge
    คืน (stations, event) โดย stations = list dict, event = {(edge,a,b):(typ, s_idx)}"""
    # จุดข้าม = กึ่งกลาง edge
    uniq_e = sorted({c[0] for c in cross})
    exy = {}
    for e in uniq_e:
        u, v = int(G.Eu[e]), int(G.Ev[e])
        exy[e] = ((G.nxy[u][0] + G.nxy[v][0]) / 2.0, (G.nxy[u][1] + G.nxy[v][1]) / 2.0)
    major = [e for e in uniq_e if G.Espd[e] >= major_speed]
    minor = [e for e in uniq_e if e not in set(major)]
    # greedy cluster เฉพาะ major
    stations = []
    e2st = {}
    for e in major:
        x, y = exy[e]
        hit = None
        for s in stations:
            if (s['x'] - x) ** 2 + (s['y'] - y) ** 2 <= cluster_m ** 2:
                hit = s; break
        if hit is None:
            nm, ref, hw = feat_attr(e)
            hit = {'sid': 9001 + len(stations), 'x': x, 'y': y,
                   'name': nm or ref or hw or 'crossing', 'highway': hw, 'edges': []}
            stations.append(hit)
        hit['edges'].append(e); e2st[e] = hit['sid']
    # minor พับเข้า major ใกล้สุด (ถ้าไม่มี major เลย สร้างจาก minor แรก)
    if not stations and minor:
        e = minor[0]; x, y = exy[e]
        nm, ref, hw = feat_attr(e)
        stations.append({'sid': 9001, 'x': x, 'y': y, 'name': nm or 'crossing',
                         'highway': hw, 'edges': []})
    sxy = np.array([[s['x'], s['y']] for s in stations])
    for e in minor:
        x, y = exy[e]
        k = int(np.argmin(((sxy - [x, y]) ** 2).sum(axis=1)))
        stations[k]['edges'].append(e); e2st[e] = stations[k]['sid']
    sid2idx = {s['sid']: i for i, s in enumerate(stations)}
    event = {}
    for e, a, b, typ in cross:
        event[(e, a, b)] = (typ, sid2idx[e2st[e]])
    return stations, event


def _fold_events(ps, event_arr_a, event_arr_b, event_typ, event_st, nN, max_iter=25):
    """pointer doubling: คืน (fi, fo, li, lo) station-idx ต่อ node (-1 = ไม่มี)
    ps = predecessor array ของ origin เดียว (จาก scipy dijkstra, -9999 = root/ถึงไม่ได้)"""
    fi = np.full(nN, -1, np.int32); fo = np.full(nN, -1, np.int32)
    li = np.full(nN, -1, np.int32); lo = np.full(nN, -1, np.int32)
    # เหตุการณ์เริ่มต้น: node b ที่ ps[b] == a ของ event (a,b)
    hitb = event_arr_b[ps[event_arr_b] == event_arr_a]
    typs = event_typ[ps[event_arr_b] == event_arr_a]
    sts = event_st[ps[event_arr_b] == event_arr_a]
    m_in = typs == 1
    fi[hitb[m_in]] = sts[m_in]; li[hitb[m_in]] = sts[m_in]
    fo[hitb[~m_in]] = sts[~m_in]; lo[hitb[~m_in]] = sts[~m_in]
    jump = ps.astype(np.int64).copy()
    jump[jump < 0] = -1
    for _ in range(max_iter):
        valid = jump >= 0
        if not valid.any():
            break
        jj = np.where(valid, jump, 0)
        up_fi = fi[jj]; up_fo = fo[jj]; up_li = li[jj]; up_lo = lo[jj]
        fi = np.where(valid & (up_fi >= 0), up_fi, fi)   # first: ฝั่งต้นทางชนะ
        fo = np.where(valid & (up_fo >= 0), up_fo, fo)
        li = np.where(valid & (li < 0), up_li, li)       # last: ฝั่งปลายทางชนะ
        lo = np.where(valid & (lo < 0), up_lo, lo)
        jump = np.where(valid, jump[jj], -1)
    return fi, fo, li, lo


class ExtAccum:
    """สะสมเมทริกซ์ I-E / E-I / E-E (หน่วยเดียวกับ demand ที่ส่งเข้า)"""
    def __init__(self, n_comp):
        self.ie = [{} for _ in range(n_comp)]   # (inside_node, st) -> v
        self.ei = [{} for _ in range(n_comp)]
        self.ee = [{} for _ in range(n_comp)]   # (st_in, st_out) -> v
        self.stats = {'ii': 0.0, 'ie': 0.0, 'ei': 0.0, 'ee': 0.0,
                      'bypass': 0.0, 'unreach': 0.0, 'lost': 0.0}
        self.station_cross = {}                 # st -> ปริมาณข้ามรวม (ตรวจสอบ)

    def _cross(self, st, v):
        if st >= 0:
            self.station_cross[st] = self.station_cross.get(st, 0.0) + v


def trace_pass(G, costs, demands, event, inside, accum, batch=40):
    """หนึ่งรอบ trace ที่ costs ปัจจุบัน (เรียกทุก MSA iteration แล้วเฉลี่ยภายนอก)
    demands: list ของ {origin_node: {dest_node: v}} (หน่วย peak PCU)
    เพิ่มผลเข้า accum (ผู้เรียกหารด้วยจำนวนรอบเอง)"""
    csr = G.rebuild_csr(costs)
    K = len(demands)
    origins = sorted(set().union(*[set(d.keys()) for d in demands]))
    ev_items = []
    for key, value in event.items():
        if len(key) == 2:
            ev_items.append((key, value))
        else:
            edge, a, b = key
            if G.edge_of.get((a, b)) == edge:
                ev_items.append(((a, b), value))
    ea = np.array([k[0] for k, _ in ev_items], np.int64)
    eb = np.array([k[1] for k, _ in ev_items], np.int64)
    et = np.array([1 if v[0] == 'in' else 0 for _, v in ev_items], np.int32)
    es = np.array([v[1] for _, v in ev_items], np.int32)
    for s0 in range(0, len(origins), batch):
        srcs = origins[s0:s0 + batch]
        dmat, pred = dijkstra(csr, directed=G.directed, indices=srcs,
                              return_predecessors=True)
        for bi, on in enumerate(srcs):
            ps = pred[bi]
            fi, fo, li, lo = _fold_events(ps, ea, eb, et, es, G.nN)
            ino = bool(inside[on])
            for ki in range(K):
                dd = demands[ki].get(on)
                if not dd:
                    continue
                for dn, v in dd.items():
                    if v <= 0:
                        continue
                    if not np.isfinite(dmat[bi][dn]):
                        accum.stats['unreach'] += v; continue
                    ind = bool(inside[dn])
                    if ino and ind:
                        accum.stats['ii'] += v
                        # excursion ออกแล้วกลับเข้า: นับ crossing ไว้ตรวจสอบ
                        if fo[dn] >= 0 and li[dn] >= 0:
                            accum._cross(int(fo[dn]), v); accum._cross(int(li[dn]), v)
                    elif ino and not ind:
                        st = int(fo[dn])
                        if st < 0:
                            accum.stats['lost'] += v; continue
                        key = (on, st)
                        accum.ie[ki][key] = accum.ie[ki].get(key, 0.0) + v
                        accum.stats['ie'] += v; accum._cross(st, v)
                    elif not ino and ind:
                        st = int(li[dn])
                        if st < 0:
                            accum.stats['lost'] += v; continue
                        key = (st, dn)
                        accum.ei[ki][key] = accum.ei[ki].get(key, 0.0) + v
                        accum.stats['ei'] += v; accum._cross(st, v)
                    else:
                        s_in, s_out = int(fi[dn]), int(lo[dn])
                        if s_in >= 0 and s_out >= 0:
                            key = (s_in, s_out)
                            accum.ee[ki][key] = accum.ee[ki].get(key, 0.0) + v
                            accum.stats['ee'] += v
                            accum._cross(s_in, v); accum._cross(s_out, v)
                        else:
                            accum.stats['bypass'] += v
    return accum
