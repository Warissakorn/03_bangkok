"""Load the BMR graph with its controls and track dependent routing outputs."""

import csv
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np


STAGE_OUTPUTS = {
    '07': ('model/2_trip_distribution/ties.csv', 'model/2_trip_distribution/od_cost_road.csv'),
    '08': ('model/2_trip_distribution/od_passenger_ii.csv', 'model/2_trip_distribution/od_freight_ii.csv'),
    '09': ('model/3_mode_choice/mode_split_passenger.csv', 'model/3_mode_choice/mode_split_freight.csv',
           'model/3_mode_choice/rail_od.csv'),
}


def sha256(path):
    with open(path, 'rb') as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
        return result.hexdigest()


def write_json(path, payload):
    path = Path(path)
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        json.dump(payload, stream, indent=2, sort_keys=True, ensure_ascii=False)
        stream.write('\n')
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_bmr_graph(root, layer, params, log):
    from qgis.core import (
        QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY, QgsProject,
    )
    from .road_turns import make_turn_topology
    from .transport_graph import build_road_graph

    if not layer.isValid():
        raise ValueError('Invalid network_bmr layer. Run step 03 first.')
    root = Path(root)
    network = root / 'data/network/network_bmr.gpkg'
    controls = root / 'data/network/road_controls.json'
    network_hash = sha256(network)
    delay = float(params.ROAD_SIGNAL_DELAY_SECONDS)
    graph = build_road_graph(layer, directed=True)
    graph.turn_model = None
    controls_hash = None
    if controls.is_file():
        data = json.loads(controls.read_text(encoding='utf-8'))
        if data.get('schema_version') != 1:
            raise ValueError('Unsupported road_controls.json schema. Run 03_road_controls.py again.')
        if data['source']['network_sha256'] != network_hash:
            raise ValueError('Road controls belong to an older network. Run 03_road_controls.py again.')
        controls_hash = sha256(controls)
        transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem('EPSG:4326'),
                                           layer.crs(), QgsProject.instance())

        def project(coords):
            point = transform.transform(QgsPointXY(*coords))
            return point.x(), point.y()

        graph.turn_model, stats = make_turn_topology(graph, data, project, delay)
        log('road controls:', {k: v for k, v in stats.items() if k != 'relation_ids'},
            'signal delay seconds:', delay)
        write_json(root / 'output/_road_controls_qa.json', stats)
    elif delay:
        raise ValueError('Signal delay requires road_controls.json from 03_road_controls.py.')
    else:
        log('road controls: missing road_controls.json, use 03_road_controls.py to enable')
    # Geometry order and routing inputs can change independently of row count.
    signature = hashlib.sha256(
        json.dumps([3, network_hash, controls_hash, delay]).encode()
    )
    for values in (graph.nxy, graph.Eu, graph.Ev, graph.Eoneway, graph.Ec):
        signature.update(values.tobytes())
    graph.road_signature = signature.hexdigest()
    return graph


def stage_files(stage):
    inputs = {
        '07': ('data/zones_taz/taz_centroids_bmr.gpkg', 'data/external/external_stations.gpkg'),
        '08': ('output/_road_stage_07.json', 'model/1_trip_generation/zone_tripgen.csv',
               'model/0_external/ext_zone_ie.csv', 'model/0_external/ext_zone_ei.csv',
               'config/model_params.py', 'config/calibrated_params.py'),
        '09': ('output/_road_stage_08.json', 'model/3_mode_choice/linehaul_transit.npy',
               'data/zones_taz/access_transit.gpkg'),
    }
    return STAGE_OUTPUTS[stage] + inputs[stage]


def stage_hash(root, rel):
    path = root / rel
    if not path.is_file():
        if rel == 'config/calibrated_params.py':
            return None
        raise ValueError(f'Required road model input is missing: {path}')
    return sha256(path)


def publish_stage(root, stage, road_signature):
    root = Path(root)
    files = {rel: stage_hash(root, rel) for rel in stage_files(stage)}
    write_json(root / f'output/_road_stage_{stage}.json',
               {'road_signature': road_signature, 'outputs': files})


def require_stage(root, stage, road_signature=None):
    root = Path(root)
    previous = {'08': '07', '09': '08'}.get(stage)
    if previous is not None:
        road_signature = require_stage(root, previous, road_signature)
    path = root / f'output/_road_stage_{stage}.json'
    if path.is_file():
        record = json.loads(path.read_text(encoding='utf-8'))
        inputs = record.get('outputs', {})
        sig = record.get('road_signature')
        if (bool(sig) and (road_signature is None or sig == road_signature)
                and all(rel in inputs and inputs[rel] == stage_hash(root, rel)
                        for rel in stage_files(stage))):
            return sig
    raise ValueError(f'Road model outputs from step {stage} are stale or missing. Run 07 → 08 → 09.')


def read_ties(root, graph, require_demand=False):
    if require_demand:
        require_stage(root, '09', graph.road_signature)
    else:
        require_stage(root, '07', graph.road_signature)
    with (Path(root) / STAGE_OUTPUTS['07'][0]).open(encoding='utf-8') as stream:
        return {int(row['id']): int(row['node']) for row in csv.DictReader(stream)}


def congested_road_cost(graph, flow, alpha, beta):
    """Apply BPR to physical driving time and retain the monetary toll term."""
    relative_load = np.maximum(flow, 0) / np.maximum(graph.Ecap_hr, 1)
    return graph.Etravel_min * (1 + alpha * np.power(relative_load, beta)) + graph.Etoll_min


def repair_zone_ties(graph, points, nodes, max_distance):
    """Move isolated zone connectors to a nearby two-way-reachable graph component."""
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    if not np.isfinite(max_distance) or max_distance < 0:
        raise ValueError('ROAD_MAX_TIE_REPAIR_M must be finite and non-negative')
    if not points or not max_distance:
        return {}
    _, components = connected_components(graph.csr, directed=True, connection='strong')
    core_label = int(np.bincount(components).argmax())
    core = np.flatnonzero(components == core_label)
    isolated = [i for i in range(len(points)) if components[nodes[i]] != core_label]
    if not isolated:
        return {}
    tree = cKDTree(graph.nxy[core])
    xy = [(points[i].x(), points[i].y()) for i in isolated]
    distances, candidates = tree.query(xy)
    return {i: (int(core[j]), float(d)) for i, j, d in zip(isolated, candidates, distances)
            if d <= max_distance}
