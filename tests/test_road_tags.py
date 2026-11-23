"""Regression cases for OSM attributes that previously changed routing meaning."""

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from lib.road_tags import directional_lanes, is_public_motor_road, road_direction, road_grade, speed_kmh


class RoadTagsTest(unittest.TestCase):
    def test_reverse_oneway_overrides_legacy_flag(self):
        self.assertEqual(road_direction({'oneway': '-1', 'oneway_i': 1}), -1)

    def test_explicit_two_way_overrides_roundabout_and_motorway_defaults(self):
        self.assertEqual(road_direction({'junction': 'roundabout', 'oneway': 'no'}), 0)
        self.assertEqual(road_direction({'highway': 'motorway', 'oneway': 'no'}), 0)
        self.assertEqual(road_direction({'junction': 'roundabout'}), 1)
        self.assertEqual(road_direction({'highway': 'motorway'}), 1)
        self.assertEqual(road_direction({'junction': 'circular'}), 0)

    def test_motor_vehicle_override_is_more_specific(self):
        self.assertEqual(road_direction({'oneway': 'yes', 'oneway:motor_vehicle': 'no'}), 0)
        self.assertTrue(is_public_motor_road({'access': 'private', 'motor_vehicle': 'yes'}))
        self.assertFalse(is_public_motor_road({'access': 'yes', 'motorcar': 'private'}))
        self.assertTrue(is_public_motor_road({'access': 'destination'}))

    def test_directional_lanes_exclude_shared_turn_lane(self):
        self.assertEqual(directional_lanes({'lanes': '5', 'lanes:both_ways': '1'}, 0), (2, 2))
        self.assertEqual(directional_lanes({'lanes': '5', 'lanes:forward': '3'}, 0), (3, 2))
        self.assertEqual(directional_lanes({'lanes': '3'}, -1), (0, 3))
        self.assertEqual(directional_lanes({'lanes': '1'}, 0), (1, 1))

    def test_explicit_grade_gives_way_to_no_heuristic(self):
        self.assertEqual(road_grade({'layer': '-2', 'bridge': 'yes'}), -2)
        self.assertEqual(road_grade({'layer': '0', 'bridge': 'yes'}), 0)
        self.assertEqual(road_grade({'bridge': 'viaduct'}), 1)
        self.assertEqual(road_grade({'tunnel': 'building_passage'}), -1)

    def test_speed_units_and_fallback(self):
        self.assertAlmostEqual(speed_kmh('30 mph', 40), 48.28032)
        self.assertEqual(speed_kmh('60 km/h', 40), 60)
        self.assertEqual(speed_kmh('walk', 40), 40)
        self.assertEqual(speed_kmh('0', 40), 40)


if __name__ == '__main__':
    unittest.main()
