"""Regression tests for BMA count units and comparisons on a common cohort."""
from datetime import date
import importlib.util
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parents[1] / 'scripts' / '15_validate_road_counts.py'
SPEC = importlib.util.spec_from_file_location('validate_road_counts', SOURCE)
QA = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(QA)


class RoadCountTests(unittest.TestCase):
    def test_thai_date(self):
        self.assertEqual(QA.parse_date('สุโขทัย\n(30 ก.ย.69)'), ('สุโขทัย', date(2026, 9, 30)))
        self.assertEqual(QA.parse_date('คอกวัว (4 ก.ย. 2569)'), ('คอกวัว', date(2026, 9, 4)))

    def test_hourly_conversion_and_class_total(self):
        row = dict(car=20, van_pickup=10, large_bus=4, small_bus=2, truck=6, three_wheeler=4,
                   vehicles=46, hours=2)
        self.assertAlmostEqual(QA.hourly_count(row, 1.5), 26.66)
        self.assertAlmostEqual(QA.hourly_count(row, 2.5), 29.66)
        with self.assertRaisesRegex(ValueError, 'reported total'):
            QA.hourly_count(dict(row, vehicles=36), 1.5)

    def test_only_common_matched_rows_contribute_to_common_score(self):
        common = {'site': '1', 'junction': 'road 1', 'road': 'road',
                  'period': 'FR_PM', 'obs_pcu_hr_truck_1_5': 100, 'obs_pcu_hr_truck_2_5': 100}
        rows = [dict(common, scenario='A', model_pcu_hr=120, status='matched'),
                dict(common, scenario='B', model_pcu_hr=110, status='matched'),
                dict(common, scenario='A', period='EW_AM', model_pcu_hr=500, status='matched'),
                dict(common, scenario='B', period='EW_AM', status='missing_period')]
        report = QA.summarize(rows, {'A': {}, 'B': {}}, 40)
        self.assertEqual(report['common_observations'], 1)
        a = report['scenarios']['A']
        self.assertEqual(a['common_metrics']['obs_pcu_hr_truck_1_5']['mae'], 20)
        self.assertEqual(a['matched_metrics']['obs_pcu_hr_truck_1_5']['mae'], 210)


if __name__ == '__main__':
    unittest.main()
