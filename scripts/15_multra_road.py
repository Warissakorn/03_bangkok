"""Export the BMR road network and a 15-minute demand period to MULTRA."""
import argparse
import csv
import json
import os
from collections import defaultdict
from importlib import import_module
from pathlib import Path

from scipy.sparse.csgraph import breadth_first_order
from qgis.core import QgsApplication, QgsVectorLayer

from lib.params import load
from lib.transport_graph import build_road_graph

ROOT = Path(__file__).resolve().parent.parent
PERIODS = import_module("14_time_periods")


def rows(path):
    with (ROOT / path).open(encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def profile(period_id):
    peaks = list(rows("config/time_periods.csv"))
    fields = ("day_factor", "pax_out", "pax_ret", "frg_share", "ie_share", "ei_share", "ee_share")
    for peak in peaks:
        for field in fields:
            peak[field] = float(peak[field])
    return {p["period_id"]: p for p in PERIODS.quarter_periods(peaks)}[period_id]


def demand(period, ties, params):
    od = defaultdict(float)
    factor = period["day_factor"] / 4

    def add(o, d, pcu, share):
        a, b = ties[int(o)], ties[int(d)]
        if a != b:
            od[a, b] += pcu * share * factor

    for row in rows("model/3_mode_choice/mode_split_passenger.csv"):
        mode = row["mode"]
        if mode in ("car", "motorcycle", "bus"):
            pcu = float(row["trips"]) * params.PCU[mode] / params.OCC[mode]
            o, d = row["orig_zone"], row["dest_zone"]
            add(o, d, pcu, period["pax_out"])
            add(d, o, pcu, period["pax_ret"])
    for row in rows("model/3_mode_choice/mode_split_freight.csv"):
        pcu = float(row["trips"]) * params.FAC_FRG_ROAD
        o, d = row["orig_zone"], row["dest_zone"]
        add(o, d, pcu, period["frg_share"] / 2)
        add(d, o, pcu, period["frg_share"] / 2)
    for name, path, orig, dest in (
        ("ie", "ext_zone_ie", "zone_id", "station"),
        ("ei", "ext_zone_ei", "station", "zone_id"),
        ("ee", "ext_ee", "st_in", "st_out"),
    ):
        for row in rows(f"model/0_external/{path}.csv"):
            add(row[orig], row[dest], float(row["pax_pcu"]) * getattr(params, "EXT_SCALE_PAX", 1),
                period[f"{name}_share"])
            add(row[orig], row[dest], float(row["frg_pcu"]) * getattr(params, "EXT_SCALE_FRG", 1),
                period["frg_share"])
    return od


def point(xy):
    return {"x": float(xy[0]), "y": float(xy[1])}


def export(graph, od, period_id):
    links, connectors, zones, zone_connectors = [], [], [], []
    types = {}
    incoming, outgoing = defaultdict(list), defaultdict(list)

    def link(name, coords, start, end, speed, capacity):
        coords = [p for i, p in enumerate(coords) if i == 0 or p != coords[i - 1]]
        key = (speed, capacity)
        if key not in types:
            types[key] = dict(id=f"type-{len(types) + 1}", name=f"{speed:g} km/h, {capacity:g} PCU/h",
                              freeSpeed=speed / 3.6, capacityPerLane=capacity, vdfId="bpr",
                              source="03_bangkok network_bmr; capacity of the aggregate link")
        item = dict(id=name, geometry=list(map(point, coords)), lanes=[dict(id=f"{name}-lane", width=3.5)],
                    linkType=types[key]["id"])
        links.append(item)
        if start is not None:
            outgoing[start].append(item)
        if end is not None:
            incoming[end].append(item)
        return item

    for i, (a, b) in enumerate(zip(graph.Eu, graph.Ev)):
        coords = [(p.x(), p.y()) for p in graph.Eg[i].asPolyline()]
        coords[0], coords[-1] = tuple(graph.nxy[a]), tuple(graph.nxy[b])
        args = max(3.0, graph.Espd[i]), graph.Ecap_hr[i]
        link(f"road-{i}-f", coords, a, b, *args)
        if not graph.Eoneway[i]:
            link(f"road-{i}-r", coords[::-1], b, a, *args)

    destinations = defaultdict(list)
    for (a, b), volume in od.items():
        if volume > 0:
            destinations[a].append((b, volume))
    served = {}
    for a, targets in destinations.items():
        reachable = set(breadth_first_order(graph.csr, a, return_predecessors=False))
        served.update({(a, b): v for b, v in targets if b in reachable})
    if not served:
        raise ValueError("No reachable demand for the selected period")
    nodes = sorted({n for pair in served for n in pair})
    for n in nodes:
        x, y = graph.nxy[n]
        zone = f"node-{n}"
        zones.append(dict(id=zone, name=zone, attributes={},
                          polygon=[[x - 2, y - 2], [x + 2, y - 2], [x, y + 2]]))
        for direction, offset in (("origin", -1), ("destination", 1)):
            centre, tip = (x, y), (x + offset, y)
            name = f"{zone}-{direction}"
            if direction == "origin":
                link(name, [tip, centre], None, n, 40.0, 1e9)
            else:
                link(name, [centre, tip], n, None, 40.0, 1e9)
            zone_connectors.append(dict(id=f"access-{name}", direction=direction,
                                        linkId=name, zoneId=zone, share=1.0))

    for n, ins in incoming.items():
        x, y = graph.nxy[n]
        for a in ins:
            for b in outgoing[n]:
                if a["id"] == f"node-{n}-origin" and b["id"] == f"node-{n}-destination":
                    continue
                connectors.append({
                    "id": f"turn-{len(connectors) + 1}",
                    "from": {"linkId": a["id"], "laneId": a["lanes"][0]["id"]},
                    "to": {"linkId": b["id"], "laneId": b["lanes"][0]["id"]},
                    "geometry": [point((x, y)), point((x + 0.001, y)), point((x, y))],
                })
    hhmm = period_id.rsplit("_", 1)[1]
    start = int(hhmm[:2]) * 3600 + int(hhmm[2:]) * 60
    document = {
        "schemaVersion": 51, "format": "TrafficSim", "revision": 0, "nextId": 1,
        "background": dict(metresPerPixel=1, opacity=0.5, pngBase64="", rotation=0, x=0, y=0),
        "network": dict(id="bangkok-road", drivingSide="left", links=links, connectors=connectors, signalHeads=[]),
        "definition": dict(duration=86400, timeStep=0.5, inputs=[], routes=[], signalPrograms=[],
                           linkTypes=list(types.values()), macroSettings=dict(targetGap=0.001, maxIterations=100)),
        "zones": zones, "zoneConnectors": zone_connectors,
        "odMatrices": [dict(id=period_id, compositionId="bmr-pcu",
                            startTime=start, endTime=start + 900,
                            zoneIds=[z["id"] for z in zones],
                            cells=[[round(served.get((a, b), 0), 6) for b in nodes] for a in nodes])],
    }
    print(f"{len(links)} links, {len(connectors)} turns, {len(zones)} OD nodes")
    print(f"{sum(served.values()):.3f} PCU assigned demand; "
          f"{sum(v for pair, v in od.items() if pair not in served):.3f} PCU with no path")
    return document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("multra", type=Path, help="Path to the MULTRA source or binary distribution")
    parser.add_argument("period", help="For example, midweek_0700")
    parser.add_argument("output", type=Path, help="Destination .traffic.json file")
    args = parser.parse_args()
    p = profile(args.period)
    app = QgsApplication([], False)
    app.initQgis()
    layer = QgsVectorLayer(str(ROOT / "data/network/network_bmr.gpkg") + "|layername=network_bmr", "BMR", "ogr")
    if not layer.isValid() or layer.crs().authid() != "EPSG:32647":
        raise ValueError("Expected the BMR road network in EPSG:32647")
    graph = build_road_graph(layer, directed=True)
    ties = {int(r["id"]): int(r["node"]) for r in rows("model/2_trip_distribution/ties.csv")}
    document = export(graph, demand(p, ties, load()), args.period)
    vehicles = args.multra / "data/vehicle-types"
    car = json.loads((vehicles / "car.json").read_text(encoding="utf-8"))
    car["pcu"] = {"value": 1.0, "source": "One equivalent vehicle represents one PCU"}
    document["definition"]["vehicleTypes"] = [car]
    document["definition"]["compositions"] = [
        dict(id="bmr-pcu", types=[dict(vehicleTypeId="car", share=1.0)])
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(document, stream, separators=(",", ":"), allow_nan=False)
        stream.write("\n")
    os.replace(temporary, args.output)


if __name__ == "__main__":
    main()
