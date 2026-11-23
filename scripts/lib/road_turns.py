"""Routing state for OSM motor-vehicle turn restrictions and fixed signal delay."""

from collections import defaultdict
from math import isfinite

import numpy as np
from scipy.sparse.csgraph import dijkstra

from .road_arcs import RoadArcs


class TurnTopology:
    """Expand only the route states needed to remember a restricted approach.

    Physical nodes retain their IDs and are valid origins. Destinations can be
    reached in any state at their physical node. Each transition retains the
    physical edge ID for traffic loading and for changes in travel time.
    """

    def __init__(self, graph, arcs, rules, delays):
        self.n_nodes = graph.nN
        self.stats = {}
        outgoing = defaultdict(list)
        for aid, (u, _v, _edge) in enumerate(arcs):
            outgoing[u].append(aid)
        prefixes = set()
        prohibited = defaultdict(set)
        required = defaultdict(set)
        for sequence, only in rules:
            for i in range(1, len(sequence)):
                prefix, next_arc = sequence[:i], sequence[i]
                prefixes.add(prefix)
                if only:
                    required[prefix].add(next_arc)
                elif i == len(sequence) - 1:
                    prohibited[prefix].add(next_arc)

        # A state records the longest active suffix; all shorter active suffixes
        # still constrain a turn, including overlapping restrictions.
        base = self.n_nodes
        ordered = sorted(prefixes, key=lambda p: (len(p), p))
        state_ids = {p: base + i for i, p in enumerate(ordered)}
        states_at = defaultdict(list)
        for prefix, sid in state_ids.items():
            states_at[arcs[prefix[-1]][1]].append(sid)
        self.states_at = dict(states_at)
        rows, cols, edges, costs = [], [], [], []

        def next_state(prefix, aid, node):
            seq = prefix + (aid,)
            for i in range(len(seq)):
                if (state := state_ids.get(seq[i:])) is not None:
                    return state
            return node

        def add(src, aid, prefix):
            _u, v, edge = arcs[aid]
            rows.append(src)
            cols.append(next_state(prefix, aid, v))
            edges.append(edge)
            costs.append(delays.get(aid, 0.0))

        for aid, (u, _v, _e) in enumerate(arcs):
            add(u, aid, ())
        for prefix, sid in state_ids.items():
            node = arcs[prefix[-1]][1]
            tails = [prefix[i:] for i in range(len(prefix)) if prefix[i:] in prefixes]
            for aid in outgoing[node]:
                if any(aid in prohibited[t] or (t in required and aid not in required[t]) for t in tails):
                    continue
                add(sid, aid, prefix)

        self.edge_ids = np.asarray(edges, dtype=np.int64)
        self.delays = np.asarray(costs, dtype=float)
        self.n_states = base + len(ordered)
        self.arcs = RoadArcs(np.asarray(rows), np.asarray(cols), np.ones(len(rows), dtype=bool), self.n_states)

    def build(self, physical_costs, with_delays=False):
        matrix, transition_ids = self.arcs.build(np.asarray(physical_costs)[self.edge_ids] + self.delays)
        selected = self.edge_ids[transition_ids]
        if with_delays:
            return matrix, selected, self.delays[transition_ids]
        return matrix, selected

    def best_destinations(self, distance, nodes):
        """Return the minimum-cost state and distance at each requested physical node."""
        nodes = np.asarray(nodes, dtype=np.int64)
        best = nodes.copy()
        values = distance[nodes].copy()
        for i, node in enumerate(nodes):
            for state in self.states_at.get(node, ()):
                if distance[state] < values[i]:
                    best[i], values[i] = state, distance[state]
        return best, values

    def od(self, costs, origins, destinations, batch=120):
        matrix, _ = self.build(costs)
        destinations = np.asarray(destinations, dtype=np.int64)
        result = np.empty((len(origins), len(destinations)))
        for start in range(0, len(origins), batch):
            block = dijkstra(matrix, directed=True, indices=origins[start:start + batch])
            values = block[:, destinations].copy()
            for j, node in enumerate(destinations):
                states = self.states_at.get(node)
                if states:
                    values[:, j] = np.minimum(values[:, j], block[:, states].min(axis=1))
            result[start:start + len(block)] = values
        return result


def _relation_paths(relation, by_way, outgoing, incoming, arcs, nearest):
    from_ways, to_ways = relation['from'], relation['to']
    vias = relation['via']
    if not from_ways or not to_ways or not vias:
        return []
    incoming_arcs = [a for way in from_ways for a in by_way.get(way, ())]
    outgoing_arcs = {a for way in to_ways for a in by_way.get(way, ())}
    if len(vias) == 1 and vias[0]['type'] == 'node':
        via = vias[0]['coordinates']
        from_nodes = {arcs[a][1] for a in incoming_arcs}
        to_nodes = {arcs[a][0] for a in outgoing_arcs}
        node = nearest(via, from_nodes & to_nodes)
        if node is None:
            return []
        result = []
        for a in incoming[node]:
            if a not in incoming_arcs:
                continue
            for b in outgoing[node]:
                if b not in outgoing_arcs:
                    continue
                if relation['restriction'] in {'no_u_turn', 'only_u_turn'} and set(from_ways) & set(to_ways):
                    if arcs[a][0] != arcs[b][1]:
                        continue
                result.append((a, b))
        return result

    if any(v['type'] != 'way' or not v.get('coordinates') for v in vias):
        return []
    # A via-way must be traversed from one mapped endpoint to the other.
    # This supports via-ways split into several graph arcs and avoids following
    # just a partial segment when a similarly named road joins midway.
    via_paths = []
    for via in vias:
        candidates = by_way.get(via['id'], ())
        nodes = {n for a in candidates for n in arcs[a][:2]}
        first = nearest(via['coordinates'][0], nodes)
        last = nearest(via['coordinates'][-1], nodes)
        if first is None or last is None or first == last:
            return []
        paths = []
        members = set(candidates)
        for start, finish in ((first, last), (last, first)):
            queue = [(start, (), frozenset({start}))]
            while queue:
                node, path, visited = queue.pop()
                if node == finish:
                    paths.append((start, finish, path))
                    continue
                for aid in outgoing[node]:
                    target = arcs[aid][1]
                    if aid in members and target not in visited:
                        queue.append((target, path + (aid,), visited | {target}))
                if len(paths) > 16 or len(queue) > 32:
                    return []
        via_paths.append(paths)

    partial = [(arcs[a][1], (a,)) for a in incoming_arcs]
    for paths in via_paths:
        partial = [(end, seq + path) for node, seq in partial
                   for start, end, path in paths if start == node]
        if not partial or len(partial) > 64:
            return []
    return [seq + (aid,) for node, seq in partial for aid in outgoing[node] if aid in outgoing_arcs]


def make_turn_topology(graph, controls, project_coordinates, signal_delay_seconds=0, snap_m=20):
    """Bind controls to directed physical arcs using OSM way IDs and geometry."""
    if not isfinite(signal_delay_seconds) or signal_delay_seconds < 0:
        raise ValueError('ROAD_SIGNAL_DELAY_SECONDS must be finite and non-negative')
    arcs = []
    by_way = defaultdict(list)
    outgoing, incoming = defaultdict(list), defaultdict(list)
    osm_direction = getattr(graph, 'Eosm_dir', np.ones(graph.nE, dtype=int))
    arc_directions = []
    for edge, (u, v, one_way, way) in enumerate(zip(graph.Eu, graph.Ev, graph.Eoneway, graph.Eway_ids)):
        directions = [(int(u), int(v), int(osm_direction[edge]))]
        if not one_way:
            directions.append((int(v), int(u), -int(osm_direction[edge])))
        for start, stop, direction in directions:
            aid = len(arcs)
            arcs.append((start, stop, edge))
            arc_directions.append(direction)
            by_way[int(way)].append(aid)
            outgoing[start].append(aid)
            incoming[stop].append(aid)

    def nearest(coords, candidates):
        if not candidates or not coords:
            return None
        xy = np.asarray(project_coordinates(coords))
        candidates = sorted(candidates)
        distance = np.linalg.norm(graph.nxy[candidates] - xy, axis=1)
        j = np.argmin(distance)
        if distance[j] > snap_m:
            return None
        return candidates[j]

    rules = set()
    mapped_ids, unmapped_ids, unsupported_ids = [], [], []
    stats = dict(restrictions_mapped=0, restrictions_unmapped=0, restrictions_unsupported=0,
                 signals_mapped=0, signals_unmapped=0)
    for relation in controls['restrictions']:
        restriction = relation['restriction']
        if not restriction or not restriction.startswith(('no_', 'only_')):
            stats['restrictions_unsupported'] += 1
            unsupported_ids.append(relation['id'])
            continue
        paths = _relation_paths(relation, by_way, outgoing, incoming, arcs, nearest)
        if not paths:
            stats['restrictions_unmapped'] += 1
            unmapped_ids.append(relation['id'])
            continue
        stats['restrictions_mapped'] += 1
        mapped_ids.append(relation['id'])
        rules.update((seq, restriction.startswith('only_')) for seq in paths)

    delays = defaultdict(float)
    if signal_delay_seconds:
        from qgis.core import QgsGeometry, QgsPointXY

        for signal in controls['signals']:
            xy = project_coordinates(signal['coordinates'])
            point = QgsGeometry.fromPointXY(QgsPointXY(*xy))
            candidates = {a for w in signal['way_ids'] for a in by_way.get(w, ())}
            direction = {'forward': 1, 'backward': -1}.get(signal['tags'].get('traffic_signals:direction'))
            if direction is not None:
                candidates = {a for a in candidates if arc_directions[a] == direction}
            eligible = []
            for aid in candidates:
                start, stop, edge = arcs[aid]
                distance = graph.Eg[edge].distance(point)
                if 0 <= distance <= snap_m:
                    # At a common endpoint prefer the incoming edge in each direction.
                    source_dist = np.linalg.norm(graph.nxy[start] - xy)
                    target_dist = np.linalg.norm(graph.nxy[stop] - xy)
                    eligible.append((round(distance, 3), source_dist < 1 and target_dist >= 1, aid))
            # A signal node is charged once per OSM direction along the closest way.
            if not eligible:
                stats['signals_unmapped'] += 1
                continue
            edge = arcs[min(eligible)[2]][2]
            way = graph.Eway_ids[edge]
            same_way = [item for item in eligible if graph.Eway_ids[arcs[item[2]][2]] == way]
            for d in {arc_directions[item[2]] for item in same_way}:
                best = min(item for item in same_way if arc_directions[item[2]] == d)[2]
                delays[best] = max(delays[best], signal_delay_seconds / 60.0)
            stats['signals_mapped'] += 1

    topology = TurnTopology(graph, arcs, rules, delays) if rules or delays else None
    stats['signals_with_delay'] = len(delays)
    stats['routing_states'] = topology.n_states if topology else graph.nN
    stats['relation_ids'] = {'mapped': mapped_ids, 'unmapped': unmapped_ids, 'unsupported': unsupported_ids}
    return topology, stats
