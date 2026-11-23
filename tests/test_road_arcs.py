"""Regression tests for road topology and cost-dependent parallel edges."""

from pathlib import Path
import sys
import unittest

import numpy as np
from scipy.sparse.csgraph import dijkstra

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from lib import passign
from lib.road_arcs import RoadArcs, edge_lookup

try:
    from qgis.core import QgsApplication, QgsFeature, QgsGeometry, QgsVectorLayer
except ImportError:
    QgsApplication = None


class RoadArcTests(unittest.TestCase):

    def test_parallel_minimum_and_tie_are_deterministic(self):
        arcs = RoadArcs([0, 0, 1], [1, 1, 2], [0, 1, 1], 3)
        for costs, expected_edge in [([3, 2, 1], 1), ([1, 4, 1], 0), ([2, 2, 1], 0)]:
            csr, edges = arcs.build(costs)
            self.assertEqual(csr[0, 1], min(costs[:2]))
            self.assertEqual(csr[1, 0], costs[0])
            self.assertEqual(edge_lookup(csr, edges)[(0, 1)], expected_edge)
            self.assertEqual(dijkstra(csr, indices=0)[2], min(costs[:2]) + 1)

    def test_parallel_worker_loads_selected_edge(self):
        passign.init([0, 0, 1], [1, 1, 2], [0, 1, 1], {(0, 1): 0}, 3, 3, True)
        demand = [{0: {2: 7}, 1: {0: 3}}]
        for costs, expected in [([4, 2, 1], [3, 7, 7]), ([1, 2, 1], [10, 0, 7])]:
            flow, = passign._work((costs, [0, 1], demand))
            np.testing.assert_array_equal(flow, expected)

    def test_signed_reverse_and_empty(self):
        csr, edges = RoadArcs([0], [1], [-1], 2).build([2])
        self.assertEqual(edge_lookup(csr, edges), {(1, 0): 0})
        self.assertTrue(np.isinf(dijkstra(csr, indices=0)[1]))
        csr, edges = RoadArcs([], [], [], 3).build([])
        self.assertEqual(csr.shape, (3, 3))
        self.assertEqual(edges.size, 0)
        flow, = passign.run_assign(None, 1, [2], [{}])
        np.testing.assert_array_equal(flow, [0.0])


@unittest.skipIf(QgsApplication is None, 'requires headless QGIS')
class RoadGraphTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication([], False)
        cls.app.initQgis()

    def graph(self, rows, geometry_type='LineString'):
        from lib.transport_graph import build_road_graph
        uri = f'{geometry_type}?crs=EPSG:32647'
        for field in ('osm_id:string', 'oneway:string', 'grade_i:integer', 'speed_kmh:double',
                      'speed_real_kmh:double', 'toll_min_pkm:double', 'lanes:string',
                      'capacity:double', 'lanes_forward_i:integer', 'lanes_backward_i:integer'):
            uri += '&field=' + field
        layer = QgsVectorLayer(uri, 'roads', 'memory')
        features = []
        for geometry, attrs in rows:
            f = QgsFeature(layer.fields())
            f.setGeometry(QgsGeometry.fromWkt(geometry))
            f.setAttributes(attrs)
            features.append(f)
        ok, _ = layer.dataProvider().addFeatures(features)
        self.assertTrue(ok)
        return build_road_graph(layer)

    def test_reverse_geometry_and_cost_components(self):
        graph = self.graph([('LINESTRING (0 0, 1000 0)',
                              ['42', '-1', 0, 30, 60, 1, '2', 1200, 0, 2])])
        self.assertEqual(graph.Eway_ids.tolist(), [42])
        self.assertEqual(graph.Eosm_dir.tolist(), [-1])
        self.assertEqual(graph.Eg[0].asPolyline()[0].x(), 1000)
        np.testing.assert_allclose(graph.Etravel_min, [1])
        np.testing.assert_allclose(graph.Etoll_min, [1])
        np.testing.assert_allclose(graph.Ec, [2])
        np.testing.assert_allclose(graph.Ecap_forward_hr, [2400])
        np.testing.assert_allclose(graph.Ecap_backward_hr, [0])

    def test_grade_crossing_stays_disconnected_but_transition_connects(self):
        attrs = ['42', 'no', 1, 40, 40, 0, '2', 900, 1, 1]
        ground = ['43', 'no', 0, 40, 40, 0, '2', 900, 1, 1]
        graph = self.graph([
            ('LINESTRING (-10 0, 0 0, 10 0)', attrs),
            ('LINESTRING (0 -10, 0 0, 0 10)', ground),
            ('LINESTRING (10 0, 20 0)', ground),
        ])
        initial = graph.nearest(-10, 0)
        distances = dijkstra(graph.csr, indices=initial)
        self.assertTrue(np.isinf(distances[graph.nearest(0, 10)]))
        self.assertTrue(np.isfinite(distances[graph.nearest(20, 0)]))

    def test_multi_part_has_no_invented_connector_and_ring_has_edges(self):
        attrs = ['42', 'yes', 0, 40, 40, 0, '1', 900, 1, 0]
        graph = self.graph([
            ('MULTILINESTRING ((0 0, 10 0), (20 0, 30 0))', attrs),
            ('MULTILINESTRING ((40 0, 40 10, 50 10, 50 0, 40 0))', attrs),
        ], 'MultiLineString')
        self.assertEqual(graph.nE, 4)
        self.assertTrue(np.isinf(dijkstra(graph.csr, indices=graph.nearest(0, 0))[graph.nearest(20, 0)]))

    def test_cordon_trace_uses_same_parallel_edge_as_routing(self):
        from lib.cordon import ExtAccum, trace_pass
        from lib.transport_graph import Graph, assign_pairs
        graph = Graph([(0, 0), (1, 0)], [0, 0], [1, 1], [1, 2], [None, None], [1, 1])
        demand = {0: {1: 10}}
        np.testing.assert_array_equal(assign_pairs(graph, demand, costs=[3, 1]), [0, 10])
        events = {(0, 0, 1): ('out', 0), (1, 0, 1): ('out', 1)}
        accum = trace_pass(graph, [3, 1], [demand], events, [True, False], ExtAccum(1))
        self.assertEqual(accum.ie, [{(0, 1): 10}])


if __name__ == '__main__':
    unittest.main()
