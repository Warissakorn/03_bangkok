#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Parse BMA junction counts and compare them against step 14 road assignment.

The September 2569 workbook at the BMA intersection archive is a reference
input. Other worksheets must use the same BMA table layout and Thai date format.

Parse runs with openpyxl. Compare runs with QGIS, numpy and scipy.
"""
import argparse
from collections import Counter
import csv
from datetime import date
import json
from math import hypot, isfinite, sqrt
from pathlib import Path
import re
from statistics import mean


MONTHS = ('ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.',
          'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.')
DATE_LABEL = re.compile(
    r'\((\d{1,2})\s*(' + '|'.join(map(re.escape, MONTHS)) + r')\s*(\d{4}|\d{2})\)\s*$'
)
TIME_LABEL = re.compile(r'(\d{1,2})[.:](\d{2})\s*[-–]\s*(\d{1,2})[.:](\d{2})')
COUNT_FIELDS = ('car', 'van_pickup', 'large_bus', 'small_bus', 'truck', 'three_wheeler')
OBS_FIELDS = ('site', 'junction', 'survey_date', 'lat', 'lon', 'road', 'period', 'hours',
              'source_row', *COUNT_FIELDS, 'vehicles')
RESULT_FIELDS = (*OBS_FIELDS, 'scenario', 'status', 'match_distance_m', 'edges_a', 'edges_b',
                 'obs_pcu_hr_truck_1_5', 'obs_pcu_hr_truck_2_5', 'model_side_a', 'model_side_b',
                 'model_pcu_hr', 'side_difference_pcu_hr')
ALIASES = {
    'สาทร': ('สาทรเหนือ', 'สาทรใต้'),
    'ราชดำเนิน': ('ราชดำเนินกลาง',),
    'สุชสวัสดิ์': ('สุขสวัสดิ์',),
    'สมเด็จพระเจ้าพระยา': ('สมเด็จเจ้าพระยา',),
    'ธูปเตมีย์': ('ธูปะเตมีย์',),
    'สุทธิสาร': ('สุทธิสารวินิจฉัย',),
    'สุขุมวิท 105(ลาซาล)': ('ลาซาล',),
    'ซอยม.กรุงเทพ': ('มหาวิทยาลัยกรุงเทพ',),
    'บ้านกล้วยใต้': ('สุขุมวิท 40',),
}


def parse_date(label):
    match = DATE_LABEL.search(str(label))
    if match is None:
        raise ValueError(f'Unsupported survey date: {label!r}')
    day, month, year = match.groups()
    year = int(year) + (2500 if len(year) == 2 else 0)
    if year < 2500:
        raise ValueError(f'Expected a Thai Buddhist Era survey date: {label!r}')
    return str(label)[:match.start()].strip(), date(year - 543, MONTHS.index(month) + 1, int(day))


def hourly_count(row, truck_weight):
    values = [float(row[k]) for k in COUNT_FIELDS]
    if any(not isfinite(v) or v < 0 or int(v) != v for v in values):
        raise ValueError('Vehicle counts must be nonnegative integers')
    if sum(values) != float(row['vehicles']):
        raise ValueError('Vehicle classes do not sum to the reported total')
    duration = float(row['hours'])
    if not isfinite(duration) or duration <= 0:
        raise ValueError('Count duration must be positive')
    weights = (1, 1, 2.5, 1.5, truck_weight, 0.33)
    return sum(v * w for v, w in zip(values, weights)) / duration


def write_csv(path, fieldnames, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def read_workbook(path, sheet_name):
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    seen_sites = set()
    observed = []
    current = None
    road = None
    try:
        sheet = workbook[sheet_name] if sheet_name else workbook.active
        for index, record in enumerate(sheet.iter_rows(min_col=1, max_col=14, values_only=True), 1):
            site, label, street, window = record[:4]
            try:
                if isinstance(site, int):
                    if site in seen_sites:
                        raise ValueError(f'Duplicate site ID {site}')
                    seen_sites.add(site)
                    junction, surveyed = parse_date(label)
                    lat, lon = map(float, re.findall(r'\d+\.\d+', str(record[13])))
                    if not (10 <= lat <= 17 and 97 <= lon <= 106):
                        raise ValueError(f'Unexpected latitude/longitude {lat}, {lon}')
                    current = {'site': site, 'junction': junction, 'survey_date': surveyed.isoformat(),
                               'lat': lat, 'lon': lon}
                    road = None
                if current is None:
                    continue
                if street:
                    road = str(street).strip()
                peak = {'เร่งด่วนเช้า': 'AM', 'เร่งด่วนเย็น': 'PM'}.get(str(window).split('(')[0].strip())
                if peak is None:
                    continue
                match = TIME_LABEL.search(str(window))
                if match is None or not road:
                    raise ValueError('Peak data requires a recognized time window and road name')
                hour_a, min_a, hour_b, min_b = map(int, match.groups())
                if (hour_a, min_a, hour_b, min_b) != {
                    'AM': (7, 0, 9, 0), 'PM': (17, 0, 19, 0)
                }[peak]:
                    raise ValueError(f'Unsupported peak time window {window!r}')
                group = ('EW', 'EW', 'MW', 'MW', 'FR', 'HD', 'HD')[surveyed.weekday()]
                row = dict(current, road=road, period=f'{group}_{peak}', hours=2, source_row=index,
                           **dict(zip(COUNT_FIELDS, record[4:10])), vehicles=record[10])
                hourly_count(row, 1.5)
                observed.append(row)
            except (ValueError, TypeError) as exc:
                raise ValueError(f'{sheet.title} row {index}: {exc}') from exc
    finally:
        workbook.close()
    if not observed or {r['site'] for r in observed} != seen_sites:
        raise ValueError('Every workbook site must have peak-hour observations')
    return observed


def read_counts(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not set(OBS_FIELDS) <= set(reader.fieldnames or ()):
            raise ValueError('Use the normalized CSV generated by the parse command')
        rows = list(reader)
    seen = set()
    site_metadata = {}
    for row in rows:
        key = row['site'], row['road'], row['period']
        if key in seen:
            raise ValueError(f'Duplicate observation {key}')
        seen.add(key)
        if not re.fullmatch(r'(EW|MW|FR|HD)_(AM|PM)', row['period']):
            raise ValueError(f'Invalid model period {row["period"]!r}')
        hourly_count(row, 1.5)
        meta = tuple(row[k] for k in ('junction', 'survey_date', 'lat', 'lon'))
        if site_metadata.setdefault(row['site'], meta) != meta:
            raise ValueError(f'Inconsistent site metadata {row["site"]}')
    if not rows:
        raise ValueError('No peak-hour observations in CSV')
    return rows


def normalize(name):
    return re.sub(r'[^\w\u0e00-\u0e7f]', '', re.sub(r'^(ถนน|ซอย)', '', str(name).strip())).casefold()


def geometry_key(geometry):
    from qgis.core import QgsGeometry, QgsPointXY

    points = geometry.asPolyline()
    if len(points) < 2:
        raise ValueError('Expected a single nonempty road LineString')
    start, end = points[0], points[-1]
    if (start.x(), start.y()) > (end.x(), end.y()):
        geometry = QgsGeometry.fromPolylineXY([QgsPointXY(p) for p in reversed(points)])
    return bytes(geometry.asWkb())


def network_metrics(graph):
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    two_way = ~graph.Eoneway.astype(bool)
    origins = np.concatenate((graph.Eu, graph.Ev[two_way]))
    destinations = np.concatenate((graph.Ev, graph.Eu[two_way]))
    arcs = coo_matrix((np.ones(len(origins)), (origins, destinations)),
                      shape=(graph.nN, graph.nN)).tocsr()
    stats = {'physical_nodes': graph.nN, 'physical_edges': graph.nE, 'directed_arcs': len(origins),
             'parallel_node_pairs': int(np.sum(arcs.data > 1))}
    for connection in ('weak', 'strong'):
        count, labels = connected_components(arcs, directed=True, connection=connection)
        stats[f'{connection}_components'] = int(count)
        stats[f'largest_{connection}_component_nodes'] = int(np.bincount(labels).max()) if count else 0
    return stats


class MatchNetwork:
    def __init__(self, network):
        from lib.transport_graph import build_road_graph
        from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform,
                               QgsFeature, QgsProject, QgsSpatialIndex, QgsVectorLayer)

        self.layer = QgsVectorLayer(f'{network}|layername=network_bmr', 'BMR roads', 'ogr')
        if not self.layer.isValid() or self.layer.crs().authid() != 'EPSG:32647':
            raise ValueError(f'Expected BMR network layer with EPSG:32647 in {network}')
        self.graph = build_road_graph(self.layer, directed=True)
        if not self.graph.nE:
            raise ValueError(f'No road edges in {network}')
        self.source = {f.id(): f for f in self.layer.getFeatures()}
        self.source_index = QgsSpatialIndex(self.layer.getFeatures())
        self.graph_index = QgsSpatialIndex()
        self.graph_keys = []
        for edge, geometry in enumerate(self.graph.Eg):
            feature = QgsFeature(edge)
            feature.setGeometry(geometry)
            self.graph_index.addFeature(feature)
            self.graph_keys.append(geometry_key(geometry))
        self.key_counts = Counter(self.graph_keys)
        self.transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem('EPSG:4326'),
                                               self.layer.crs(), QgsProject.instance())

    def match(self, row, offset):
        from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle

        road = row['road']
        if re.search(r'ทางเข้า\s*[-–]\s*ออก\s*ประตู', row['junction']):
            return 'gate_count', None, None, None
        point = self.transform.transform(QgsPointXY(float(row['lon']), float(row['lat'])))
        center = QgsGeometry.fromPointXY(point)
        x, y = point.x(), point.y()
        search = max(90, offset + 50)
        names = {normalize(name) for name in ALIASES.get(road, (road,))}
        candidates = []
        for fid in self.source_index.intersects(QgsRectangle(x-search, y-search, x+search, y+search)):
            feature = self.source[fid]
            if not str(feature['highway']).endswith('_link') and normalize(feature['name']) in names:
                geometry = feature.geometry()
                if not geometry.isEmpty():
                    candidates.append((geometry.distance(center), fid, geometry))
        if not candidates:
            return 'no_named_road', None, None, None
        distance, _, line = min(candidates, key=lambda item: item[:2])
        if distance > 45:
            return 'named_road_too_far', distance, None, None
        if line.isMultipart():
            parts = [QgsGeometry.fromPolylineXY(part) for part in line.asMultiPolyline() if len(part) > 1]
            if not parts:
                return 'unresolved_heading', distance, None, None
            line = min(parts, key=lambda part: part.distance(center))
        anchor = line.lineLocatePoint(center)
        left = line.interpolate(max(0, anchor - 12)).asPoint()
        right = line.interpolate(min(line.length(), anchor + 12)).asPoint()
        dx, dy = right.x() - left.x(), right.y() - left.y()
        length = hypot(dx, dy)
        if length < 3:
            return 'unresolved_heading', distance, None, None
        dx, dy = dx / length, dy / length

        sides = []
        for shift in (-offset, offset):
            cx, cy = x + dx * shift, y + dy * shift
            cut = QgsGeometry.fromPolylineXY([
                QgsPointXY(cx - dy * 35, cy + dx * 35), QgsPointXY(cx + dy * 35, cy - dx * 35)
            ])
            picked = []
            for edge in self.graph_index.intersects(cut.boundingBox()):
                geometry = self.graph.Eg[edge]
                if geometry.crosses(cut):
                    cross = geometry.intersection(cut)
                    if not cross.isEmpty() and any(g.distance(cross) < 0.1 for _, _, g in candidates):
                        picked.append(edge)
            sides.append(sorted(picked))
        a, b = sides
        if not a or len(a) != len(b) or len(a) > 2:
            return 'incomplete_or_asymmetric_cross_sections', distance, a, b
        graph = self.graph
        if len(a) == 1:
            sides_directions = [int(graph.Eoneway[e]) for e in (a[0], b[0])]
            if sides_directions == [1, 1]:
                headings = [(graph.nxy[graph.Ev[e]] - graph.nxy[graph.Eu[e]]) @ [dx, dy]
                            for e in (a[0], b[0])]
                if headings[0] * headings[1] <= 0:
                    return 'ambiguous_carriageways', distance, a, b
            elif sides_directions[0] != sides_directions[1]:
                return 'ambiguous_carriageways', distance, a, b
        for side in sides:
            if len(side) == 2:
                headings = [(graph.nxy[graph.Ev[e]] - graph.nxy[graph.Eu[e]]) @ [dx, dy] for e in side]
                if not all(graph.Eoneway[edge] for edge in side) or headings[0] * headings[1] >= 0:
                    return 'ambiguous_carriageways', distance, a, b
            if any(self.key_counts[self.graph_keys[e]] > 1 for e in side):
                return 'duplicate_edge_geometry', distance, a, b
        return 'matched', distance, a, b

    def flow(self, folder, period, selected):
        from qgis.core import QgsVectorLayer

        path = folder / f'period_{period}.gpkg'
        if not path.exists():
            return None
        layer = QgsVectorLayer(f'{path}|layername=period_{period}', period, 'ogr')
        if not layer.isValid() or layer.crs() != self.layer.crs() or 'vol_hr' not in layer.fields().names():
            raise ValueError(f'Invalid step 14 road flow layer: {path}')
        values = {}
        for feature in layer.getFeatures():
            key = geometry_key(feature.geometry())
            if key not in self.key_counts:
                raise ValueError(f'Road flow geometry does not belong to the supplied graph: {path}')
            if key in selected:
                if key in values:
                    raise ValueError(f'Duplicate flow features found on a matched road in {path}')
                value = float(feature['vol_hr'])
                if value < 0 or not isfinite(value):
                    raise ValueError(f'Invalid hourly PCU flow in {path}')
                values[key] = value
        return values


def compare_scenario(name, network_path, folder, rows, offset):
    network = MatchNetwork(network_path)
    matched = {}
    selected = set()
    for row in rows:
        key = row['site'], row['road']
        if key not in matched:
            status, distance, a, b = network.match(row, offset)
            matched[key] = status, distance, a, b
            if status == 'matched':
                selected.update(network.graph_keys[e] for e in a + b)
    periods = sorted({r['period'] for r in rows if matched[r['site'], r['road']][0] == 'matched'})
    flows = {period: network.flow(folder, period, selected) for period in periods}

    derived = []
    for row in rows:
        status, distance, a, b = matched[row['site'], row['road']]
        result = dict(row, scenario=name, status=status, match_distance_m=distance,
                      edges_a=' '.join(map(str, a or [])), edges_b=' '.join(map(str, b or [])),
                      obs_pcu_hr_truck_1_5=hourly_count(row, 1.5),
                      obs_pcu_hr_truck_2_5=hourly_count(row, 2.5))
        if status == 'matched':
            flow = flows[row['period']]
            if flow is None:
                result['status'] = 'missing_period'
            else:
                values = [sum(flow.get(network.graph_keys[e], 0.0) for e in side) for side in (a, b)]
                result.update(model_side_a=values[0], model_side_b=values[1],
                              model_pcu_hr=mean(values), side_difference_pcu_hr=abs(values[0]-values[1]))
        derived.append(result)
    return derived, network_metrics(network.graph)


def score(rows, obs_field):
    if not rows:
        return {'n': 0}
    modeled = [r['model_pcu_hr'] for r in rows]
    observed = [r[obs_field] for r in rows]
    errors = [m - o for m, o in zip(modeled, observed)]
    geh = [sqrt(2 * e**2 / (m + o)) if m + o else 0.0
           for e, m, o in zip(errors, modeled, observed)]
    return {'n': len(rows), 'mae': mean(map(abs, errors)), 'rmse': sqrt(mean(e**2 for e in errors)),
            'bias': mean(errors), 'geh_below_5': sum(g < 5 for g in geh)}


def summarize(results, networks, offset):
    each = {name: [r for r in results if r['scenario'] == name] for name in networks}
    covered = {name: {(r['site'], r['road'], r['period']) for r in rows if r['status'] == 'matched'}
               for name, rows in each.items()}
    common = set.intersection(*covered.values())
    summaries = {}
    for name, rows in each.items():
        paired = [r for r in rows if (r['site'], r['road'], r['period']) in common]
        sites = []
        for site in dict.fromkeys(r['site'] for r in rows):
            site_rows = [r for r in rows if r['site'] == site]
            matched = [r for r in site_rows if r['status'] == 'matched']
            geometric = [r for r in site_rows if r['status'] in ('matched', 'missing_period')]
            sites.append({
                'site': site, 'name': site_rows[0]['junction'],
                'all_roads': len({r['road'] for r in site_rows}),
                'observations': len(site_rows),
                'roads_with_cross_sections': len({r['road'] for r in geometric}),
                'compared_roads': len({r['road'] for r in matched}),
                'statuses': Counter(r['status'] for r in site_rows),
                'metrics': score(matched, 'obs_pcu_hr_truck_1_5'),
            })
        summaries[name] = {
            'network': networks[name], 'matched_observations': len(covered[name]), 'sites': sites,
            'matched_sites': sum(s['compared_roads'] > 0 for s in sites),
            'matched_roads': sum(s['compared_roads'] for s in sites),
            'roads_with_cross_sections': sum(s['roads_with_cross_sections'] for s in sites),
            'observation_statuses': Counter(r['status'] for r in rows),
            'matched_metrics': {field: score([r for r in rows if r['status'] == 'matched'], field)
                                for field in ('obs_pcu_hr_truck_1_5', 'obs_pcu_hr_truck_2_5')},
            'common_metrics': {field: score(paired, field)
                               for field in ('obs_pcu_hr_truck_1_5', 'obs_pcu_hr_truck_2_5')},
            'common_metrics_by_period': {
                period: score([r for r in paired if r['period'] == period], 'obs_pcu_hr_truck_1_5')
                for period in sorted({r['period'] for r in paired})
            },
        }
    return {
        'transect_offset_m': offset, 'common_observations': len(common),
        'common_roads': len({(s, r) for s, r, _ in common}),
        'methods': [
            'Two cross-sections by road name; each modeled value averages both sides.',
            'Compared periods use the survey weekday and the daily AM or PM model group.',
            'Observed PCU per hour is estimated from two-hour classified counts.',
            'Vehicle weights are 1, 1, 2.5, 1.5, 1.5 or 2.5 for trucks, and 0.33 for three-wheelers.',
            'Survey coverage does not separately identify motorcycles or exact count directions.',
            'Network component metrics use physical nodes and directed arcs before turn restrictions.',
            'A matched graph edge omitted from a valid Step 14 flow layer is treated as zero.',
            'A geometry match verifies graph shape. Regenerate assignments for any routing-cost or demand change.',
        ],
        'scenarios': summaries,
    }


def load_previous(folder, rows, offset):
    """Read validated observations produced against an earlier graph version."""
    summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
    if summary['transect_offset_m'] != offset:
        raise ValueError(f'Transect offset differs in {folder}')
    networks = {name: item['network'] for name, item in summary['scenarios'].items()}
    observation_key = tuple(OBS_FIELDS)
    keys = {tuple(row[k] for k in observation_key) for row in rows}
    seen = {name: set() for name in networks}
    with (folder / 'comparison.csv').open(encoding='utf-8-sig', newline='') as stream:
        results = list(csv.DictReader(stream))
    for row in results:
        key = tuple(row[k] for k in observation_key)
        scenario = row['scenario']
        if scenario not in seen or key not in keys or key in seen[scenario]:
            raise ValueError(f'Observation or scenario mismatch in {folder}')
        seen[scenario].add(key)
        row['obs_pcu_hr_truck_1_5'] = hourly_count(row, 1.5)
        row['obs_pcu_hr_truck_2_5'] = hourly_count(row, 2.5)
        if row['status'] == 'matched':
            model = float(row['model_pcu_hr'])
            if not isfinite(model) or model < 0:
                raise ValueError(f'Invalid hourly PCU in {folder}')
            row['model_pcu_hr'] = model
    if any(found != keys for found in seen.values()):
        raise ValueError(f'Incomplete observation set in {folder}')
    return results, networks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    parse = commands.add_parser('parse', help='Normalize a BMA count workbook')
    parse.add_argument('workbook', type=Path)
    parse.add_argument('csv', type=Path)
    parse.add_argument('--sheet')
    compare = commands.add_parser('compare', help='Compare one or more Step 14 assignments')
    compare.add_argument('counts', type=Path)
    compare.add_argument('output_dir', type=Path)
    compare.add_argument('--scenario', nargs=3, action='append', default=[],
                         metavar=('NAME', 'NETWORK_GPKG', 'ASSIGNMENT_DIR'))
    compare.add_argument('--include', action='append', type=Path, default=[],
                         metavar='PRIOR_OUTPUT_DIR', help='Include QA results from an earlier graph version')
    compare.add_argument('--offset-m', type=float, default=40)
    args = parser.parse_args()
    if args.command == 'parse':
        rows = read_workbook(args.workbook, args.sheet)
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        write_csv(args.csv, OBS_FIELDS, rows)
        print(f'{len(rows)} observations written to {args.csv}')
        return
    if not 0 < args.offset_m <= 150:
        parser.error('--offset-m must be positive and at most 150 m')
    if not (args.scenario or args.include):
        parser.error('Provide at least one --scenario or --include')
    if len({name for name, _, _ in args.scenario}) != len(args.scenario):
        parser.error('Scenario names must be unique')

    rows = read_counts(args.counts)
    networks = {}
    results = []
    for prior in args.include:
        previous, previous_networks = load_previous(prior, rows, args.offset_m)
        if networks.keys() & previous_networks.keys():
            raise ValueError('Included scenario names must be unique')
        results.extend(previous)
        networks.update(previous_networks)
    if args.scenario:
        from qgis.core import QgsApplication

        app = QgsApplication([], False)
        app.initQgis()
        # Leave QgsApplication alive until process exit to avoid teardown issues with providers.
    for name, network, folder in args.scenario:
        if name in networks:
            raise ValueError(f'Scenario name already exists: {name}')
        computed, networks[name] = compare_scenario(name, Path(network), Path(folder), rows, args.offset_m)
        results.extend(computed)
    summary = summarize(results, networks, args.offset_m)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(args.output_dir / 'comparison.csv', RESULT_FIELDS, results)
    (args.output_dir / 'summary.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'{len(rows)} observations per scenario, {summary["common_observations"]} matched in all scenarios. '
          f'Results written to {args.output_dir}')


if __name__ == '__main__':
    main()
