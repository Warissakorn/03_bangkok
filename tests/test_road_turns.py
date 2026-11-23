from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from lib import passign
from lib.road_arcs import RoadArcs
from lib.road_equilibrium import equilibrate_road
from lib.road_pipeline import repair_zone_ties
from lib.road_turns import TurnTopology, make_turn_topology


class RoadTurnTests(unittest.TestCase):

    def setUp(self):
        arcs = [(0, 1, 0), (1, 2, 1), (2, 3, 2), (1, 4, 3), (4, 3, 4)]
        self.arcs = arcs
        self.graph = SimpleNamespace(
            nN=5, nE=5, Eu=np.array([u for u, _, _ in arcs]),
            Ev=np.array([v for _, v, _ in arcs]), Eoneway=np.ones(5, dtype=int),
            Eway_ids=np.array([11, 22, 33, 44, 55]),
            nxy=np.array([[0, 0], [100, 0], [200, 0], [300, 0], [100, 100]]),
        )
        self.costs = np.array([1, 1, 1, 4, 4], dtype=float)

    def test_via_way_blocks_sequence_without_blocking_origin_inside(self):
        controls = {'signals': [], 'restrictions': [{
            'id': 42, 'restriction': 'no_straight_on', 'from': [11], 'to': [33],
            'via': [{'type': 'way', 'id': 22, 'coordinates': [[100, 0], [200, 0]]}],
        }]}
        turn, qa = make_turn_topology(self.graph, controls, lambda xy: xy)
        self.assertEqual(qa['restrictions_mapped'], 1)
        self.assertEqual(qa['relation_ids']['mapped'], [42])
        np.testing.assert_allclose(turn.od(self.costs, [0, 1], [2, 3]), [[2, 9], [1, 2]])
        g = self.graph
        passign.init(g.Eu, g.Ev, g.Eoneway, {}, g.nN, g.nE, True, turn)
        flows, fixed = passign._work((self.costs, [0, 1], [{0: {2: 4, 3: 10}, 1: {3: 7}}], True))
        np.testing.assert_array_equal(flows[0], [14, 11, 7, 10, 10])
        self.assertEqual(fixed, 0)

    def test_only_turn_and_signal_cost(self):
        graph = self.graph
        turn = TurnTopology(graph, self.arcs, [((0, 1), True)], {1: 0.75})
        costs = [1, 1, 1, .1, .1]
        np.testing.assert_allclose(turn.od(costs, [0, 1], [3]), [[3.75], [0.2]])
        passign.init(graph.Eu, graph.Ev, graph.Eoneway, {}, 5, 5, True, turn)
        flows, delay = passign._work((costs, [0], [{0: {3: 10}}], True))
        np.testing.assert_array_equal(flows[0], [10, 10, 10, 0, 0])
        self.assertEqual(delay, 7.5)

    def test_isolated_connector_is_only_moved_within_configured_distance(self):
        matrix, _ = RoadArcs([0, 2], [1, 3], [0, 1], 4).build([1, 1])
        graph = SimpleNamespace(csr=matrix, nxy=np.array([[0, 0], [50, 0], [80, 0], [200, 0]]))
        points = [SimpleNamespace(x=lambda x=x: x, y=lambda: 0) for x in (0, 80, 200)]
        repaired = repair_zone_ties(graph, points, [0, 2, 3], 100)
        self.assertEqual(repaired, {1: (1, 30.0)})

    def test_frank_wolfe_balances_two_parallel_paths(self):
        g = SimpleNamespace(Ec=np.array([1., 1.]), Etravel_min=np.array([1., 1.]),
                            Etoll_min=np.zeros(2), Ecap_hr=np.array([10., 10.]))
        def assign(cost):
            flows = np.zeros(2)
            flows[np.argmin(cost)] = 20
            return [flows], 0.0
        (flow,), gap = equilibrate_road(g, assign, .15, 4, 6, .001, lambda *_: None)
        np.testing.assert_allclose(flow, [10, 10])
        self.assertLess(gap, .001)


if __name__ == '__main__':
    unittest.main()
