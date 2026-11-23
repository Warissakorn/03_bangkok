"""Extract turn restrictions and traffic signals from the OSM road network source.

Run after 03_network.py with the same Thailand PBF used to extract the roads.
The extractor requires the osmium Python package (pyosmium) and runs without QGIS.
Output coordinates are in EPSG:4326, ordered longitude then latitude. An entry
with a null restriction is retained for review and must not control routing.
"""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[1]
NETWORK = ROOT / 'data/network/network_bmr.gpkg'
SUPPORTED_RESTRICTIONS = {
    'no_left_turn', 'no_right_turn', 'no_straight_on', 'no_u_turn',
    'no_entry', 'no_exit',
    'only_left_turn', 'only_right_turn', 'only_straight_on', 'only_u_turn',
}


def file_sha256(path):
    digest = sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def model_way_ids(network):
    if not network.is_file():
        raise ValueError(f'Road network not found: {network}')
    with closing(sqlite3.connect(network.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT DISTINCT osm_id FROM network_bmr WHERE osm_id IS NOT NULL')
        ways = {int(way_id) for (way_id,) in rows}
    if not ways:
        raise ValueError(f'No OSM road IDs found in {network}')
    return ways


def restriction_reason(tags, member_types, from_ids, to_ids, via, network_ways):
    value = tags.get('restriction')
    if tags.get('except') or any(key.startswith('restriction:') for key in tags):
        return 'conditional_or_vehicle_specific'
    if value not in SUPPORTED_RESTRICTIONS:
        return 'unsupported_restriction'
    if (member_types['from'] != {'w'} or member_types['to'] != {'w'}
            or not ((value == 'no_entry' and len(to_ids) == 1)
                    or (value == 'no_exit' and len(from_ids) == 1)
                    or (len(from_ids) == 1 and len(to_ids) == 1))):
        return 'invalid_from_or_to'
    if not (member_types['via'] == {'w'}
            or (member_types['via'] == {'n'} and len(via) == 1)):
        return 'unsupported_via_members'
    if any(item['coordinates'] is None for item in via):
        return 'missing_via_coordinates'
    all_ways = set(from_ids) | set(to_ids)
    all_ways.update(item['id'] for item in via if item['type'] == 'way')
    if not all_ways <= network_ways:
        return 'missing_network_way'
    return None


def extract_controls(pbf, network, bbox):
    """Return the versioned control data and counts for the supplied road layer."""
    try:
        import osmium
        from osmium.filter import IdFilter, TagFilter
    except ImportError as exc:
        raise RuntimeError(
            'Install the osmium Python package before extracting road controls.'
        ) from exc

    pbf, network = Path(pbf), Path(network)
    x0, y0, x1, y1 = bbox

    def in_bbox(point):
        return x0 <= point[0] <= x1 and y0 <= point[1] <= y1

    network_ways = model_way_ids(network)
    matched_ways = set()
    relations = {}
    via_nodes = set()
    via_ways = set()
    restriction_filter = TagFilter(('type', 'restriction'))
    for obj in osmium.FileProcessor(pbf, osmium.osm.RELATION).with_filter(restriction_filter):
        members = [(m.type, m.ref, m.role) for m in obj.members]
        if not any(t == 'w' and role in ('from', 'to') and way in network_ways
                   for t, way, role in members):
            continue
        relations[obj.id] = (dict(obj.tags), members)
        via_nodes.update(i for t, i, role in members if role == 'via' and t == 'n')
        via_ways.update(i for t, i, role in members if role == 'via' and t == 'w')

    signals = {}
    signal_filter = TagFilter(('highway', 'traffic_signals'))
    for node in osmium.FileProcessor(pbf, osmium.osm.NODE).with_filter(signal_filter):
        point = [node.location.lon, node.location.lat]
        if in_bbox(point):
            signals[node.id] = {
                'id': node.id, 'coordinates': point,
                'tags': dict(node.tags), 'way_ids': [],
            }

    via_way_nodes = {}
    way_filter = IdFilter(network_ways | via_ways)
    for way in osmium.FileProcessor(pbf, osmium.osm.WAY).with_filter(way_filter):
        if way.id in network_ways:
            matched_ways.add(way.id)
            for node_id in {n.ref for n in way.nodes if n.ref in signals}:
                signals[node_id]['way_ids'].append(way.id)
        if way.id in via_ways:
            nodes = [n.ref for n in way.nodes]
            via_way_nodes[way.id] = nodes
            via_nodes.update(nodes)
    if not matched_ways:
        raise ValueError('None of the network OSM way IDs occurs in the supplied PBF')

    locations = {}
    if via_nodes:
        for node in osmium.FileProcessor(pbf, osmium.osm.NODE).with_filter(IdFilter(via_nodes)):
            locations[node.id] = [node.location.lon, node.location.lat]

    restrictions = []
    unsupported = Counter()
    outside_bbox = 0
    for relation_id, (tags, members) in sorted(relations.items()):
        member_types = defaultdict(set)
        from_ids, to_ids, via = [], [], []
        for member_type, ref, role in members:
            member_types[role].add(member_type)
            if role == 'from' and member_type == 'w':
                from_ids.append(ref)
            elif role == 'to' and member_type == 'w':
                to_ids.append(ref)
            elif role == 'via' and member_type == 'n':
                via.append({'type': 'node', 'id': ref, 'coordinates': locations.get(ref)})
            elif role == 'via' and member_type == 'w':
                nodes = via_way_nodes.get(ref, [])
                coordinates = [locations.get(node) for node in nodes]
                via.append({
                    'type': 'way', 'id': ref, 'nodes': nodes,
                    'coordinates': coordinates
                    if len(coordinates) >= 2 and all(p is not None for p in coordinates)
                    else None,
                })

        points = []
        for item in via:
            if item['coordinates'] is None:
                continue
            if item['type'] == 'node':
                points.append(item['coordinates'])
            else:
                points.extend(item['coordinates'])
        if points and not any(in_bbox(p) for p in points):
            outside_bbox += 1
            continue
        reason = restriction_reason(tags, member_types, from_ids, to_ids, via, matched_ways)
        entry = {
            'id': relation_id, 'restriction': None if reason else tags['restriction'],
            'from': from_ids, 'to': to_ids, 'via': via,
            'tags': tags, 'members': members,
        }
        if reason:
            unsupported[reason] += 1
            entry['unsupported_reason'] = reason
        restrictions.append(entry)

    for signal in signals.values():
        signal['way_ids'].sort()
    stats = {
        'network_ways': len(network_ways),
        'network_ways_in_pbf': len(matched_ways),
        'relations_near_network': len(relations),
        'relations_outside_bbox': outside_bbox,
        'restrictions': len(restrictions),
        'restrictions_with_supported_tags': len(restrictions) - sum(unsupported.values()),
        'unsupported_by_reason': dict(sorted(unsupported.items())),
        'signals_in_bbox': len(signals),
        'signals_on_model_ways': sum(bool(s['way_ids']) for s in signals.values()),
    }
    return {
        'schema_version': 1,
        'source': {
            'pbf_file': pbf.name, 'pbf_sha256': file_sha256(pbf),
            'network_file': network.name, 'network_sha256': file_sha256(network),
            'bbox': list(bbox),
        },
        'restrictions': restrictions,
        'signals': [signals[i] for i in sorted(signals)],
        'stats': stats,
    }


def write_controls(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Replace sidecar only after the entire extraction and serialization succeeds.
    tmp = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                               prefix=path.name + '.', suffix='.tmp', delete=False) as out:
            tmp = Path(out.name)
            json.dump(data, out, ensure_ascii=False, separators=(',', ':'))
            out.write('\n')
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def main():
    sys.path.insert(0, str(ROOT / 'config'))
    import model_params

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pbf', type=Path, default=
                        Path(model_params.P02) / 'data/raw/thailand-latest.osm.pbf')
    parser.add_argument('--network', type=Path, default=NETWORK)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--bbox', type=float, nargs=4, metavar=('WEST', 'SOUTH', 'EAST', 'NORTH'),
                        default=model_params.BBOX_BMR)
    args = parser.parse_args()
    if not args.pbf.is_file():
        parser.error(f'OSM PBF not found: {args.pbf}')
    west, south, east, north = args.bbox
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        parser.error('--bbox must be WEST SOUTH EAST NORTH in degrees')
    network = args.network.resolve()
    output = args.output or network.with_name('road_controls.json')
    if output.resolve() in (network, args.pbf.resolve()):
        parser.error('--output must differ from both source files')
    data = extract_controls(args.pbf, network, args.bbox)
    write_controls(output, data)
    print(f'Wrote {output}')
    print(json.dumps(data['stats'], indent=2))
    if data['stats']['network_ways_in_pbf'] != data['stats']['network_ways']:
        print('WARNING: Some road IDs are missing from the PBF. Verify the source snapshot.',
              file=sys.stderr)


if __name__ == '__main__':
    main()
