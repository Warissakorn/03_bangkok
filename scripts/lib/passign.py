# -*- coding: utf-8 -*-
# Based on projects/02_thailand_transport/scripts/lib (2026-07-09).
"""passign — AON assignment แบบขนาน (multiprocessing) สำหรับ equilibrium ที่ช้า
แนวคิด: flow ของแต่ละ origin เป็นอิสระและบวกกันได้ -> แบ่ง origins ไปหลาย process
แล้วรวม flow -> ผลลัพธ์ 'เท่ากับ' assign_multi/assign_pairs แบบ serial ทุกประการ
โมดูลนี้ตั้งใจ **ไม่ import qgis** เพื่อให้ worker (spawn บน Windows) เบา/เร็ว
ใช้ได้กับกราฟ directed/undirected เดียวกับ lib.transport_graph.Graph
"""
import numpy as np
from scipy.sparse.csgraph import dijkstra
from .road_arcs import RoadArcs, edge_lookup

# ---- globals ต่อ worker (ตั้งครั้งเดียวตอน Pool init) ----
_S = {}


def init(Eu, Ev, Eoneway, edge_of, nN, nE, directed, turn_model=None):
    # edge_of remains an initializer argument for existing callers.
    _S['arcs'] = RoadArcs(Eu, Ev, Eoneway, nN)
    _S['nN'] = int(nN)
    _S['nE'] = int(nE)
    _S['directed'] = bool(directed)
    _S['turn_model'] = turn_model


def _work(task):
    """task = (costs, origins, dem_list) ; dem_list = list ของ K dict {dest: val}
    (จำกัดเฉพาะ origins ในชิ้นนี้) -> คืน list ของ K flow arrays (nE,)"""
    costs, origins, dem_list, *options = task
    measure_delay = bool(options and options[0])
    turn_model = _S['turn_model']
    delay_of = {}
    if measure_delay and turn_model and np.any(turn_model.delays):
        csr, edge_ids, delays = turn_model.build(costs, with_delays=True)
        rows = np.repeat(np.arange(csr.shape[0]), np.diff(csr.indptr))
        nonzero = delays > 0
        delay_of = dict(zip(zip(rows[nonzero], csr.indices[nonzero]), delays[nonzero]))
    else:
        csr, edge_ids = (turn_model.build(costs) if turn_model else _S['arcs'].build(costs))
    edge_of = edge_lookup(csr, edge_ids)
    pcuminutes_delay = 0.0
    nE = _S['nE']; directed = _S['directed'] or turn_model is not None
    K = len(dem_list)
    flows = [np.zeros(nE) for _ in range(K)]
    B = 40   # batch dijkstra ภายใน worker (คุมหน่วยความจำ pred = B x nN x 4 ไบต์)
    for s0 in range(0, len(origins), B):
        srcs = origins[s0:s0 + B]
        dmat, pred = dijkstra(csr, directed=directed, indices=srcs,
                              return_predecessors=True)
        for bi, on in enumerate(srcs):
            ds, ps = dmat[bi], pred[bi].tolist()
            by_stream = [stream.get(on, {}) for stream in dem_list]
            destinations = sorted(set().union(*by_stream))
            if turn_model:
                states, distances = turn_model.best_destinations(ds, destinations)
            else:
                states, distances = destinations, ds[destinations]
            reachable = {dn: int(sn) for dn, sn, dist in zip(destinations, states, distances)
                         if np.isfinite(dist)}
            # Retain just the branches used by these demands. Add an ancestor
            # before its descendants so zero-cost ties still load correctly.
            visited = {on}
            order = []
            for node in reachable.values():
                branch = []
                while node not in visited and ps[node] >= 0:
                    visited.add(node)
                    branch.append(node)
                    node = ps[node]
                order.extend(reversed(branch))
            used = [(node, ps[node], edge_of[ps[node], node], delay_of.get((ps[node], node), 0.0))
                    for node in reversed(order)]
            for flow, demand in zip(flows, by_stream):
                if not demand:
                    continue
                acc = {reachable[dn]: v for dn, v in demand.items() if dn in reachable}
                for node, parent, edge, delay in used:
                    if (load := acc.get(node, 0.0)):
                        flow[edge] += load
                        pcuminutes_delay += delay * load if delay else 0.0
                        acc[parent] = acc.get(parent, 0.0) + load

    return (flows, pcuminutes_delay) if measure_delay else flows


def run_assign(pool, nchunks, costs, demands, measure_delay=False):
    """ฝั่ง parent: แบ่ง origins (union ของทุก demand) เป็น nchunks (round-robin เพื่อ
    บาลานซ์ภาระ) -> pool.map -> รวม flow. demands = list ของ K dict {orig:{dest:val}}
    คืน list ของ K flow arrays (เท่ากับ transport_graph.assign_multi ทุกประการ)"""
    costs = np.asarray(costs, dtype=float)
    origins = sorted(set().union(*[set(d.keys()) for d in demands]))
    if not origins:
        empty = [np.zeros(costs.size) for _ in demands]
        return (empty, 0.0) if measure_delay else empty
    chunks = [origins[i::nchunks] for i in range(nchunks)]
    tasks = []
    for ch in chunks:
        if not ch:
            continue
        chset = set(ch)
        dem_sub = [{o: d[o] for o in ch if o in d} for d in demands]
        tasks.append((costs, ch, dem_sub, measure_delay))
    results = pool.map(_work, tasks)
    pcuminutes_delay = 0.0
    if measure_delay:
        results, delays = zip(*results)
        pcuminutes_delay = sum(delays)
    K = len(demands)
    flows = []
    for ki in range(K):
        acc = np.zeros(results[0][ki].shape[0])
        for r in results:
            acc += r[ki]
        flows.append(acc)
    return (flows, pcuminutes_delay) if measure_delay else flows
