"""Redistribute a share of discretionary attraction using local POI indicators."""
import csv
from math import isfinite

CATEGORIES = ('employment', 'retail', 'healthcare', 'education')


def blend_attraction(path, baseline, special, share):
    if not isfinite(share) or not 0 < share <= 1:
        raise ValueError('BMR_POI_SHARE must be in (0, 1]')
    with open(path, encoding='utf-8-sig', newline='') as stream:
        counts = {}
        for row in csv.DictReader(stream):
            zone = int(row['zone_id'])
            if zone in counts:
                raise ValueError(f'Duplicate POI zone: {zone}')
            counts[zone] = [int(row[kind]) for kind in CATEGORIES]
    if counts.keys() != baseline.keys() or any(
        count < 0 for row in counts.values() for count in row
    ):
        raise ValueError('POI CSV must contain exactly one nonnegative row per model zone')

    totals = [sum(column) for column in zip(*counts.values())]
    active = [i for i, total in enumerate(totals) if total]
    if not active:
        raise ValueError('POI counts are empty')
    # Equal regional mass per available category is an experimental assumption.
    # Work in tenths of a trip to preserve the exact total in the output CSV.
    weights = {
        zone: sum(row[i] / totals[i] for i in active) / len(active)
        for zone, row in counts.items()
    }
    base_units = {z: round(value * 10) for z, value in baseline.items()}
    special_units = {z: round(special.get(z, 0) * 10) for z in baseline}
    ordinary = {z: base_units[z] - special_units[z] for z in baseline}
    total = sum(ordinary.values())
    if min(ordinary.values()) < 0 or total <= 0:
        raise ValueError('Baseline must have positive discretionary attraction')
    target = {z: (1 - share) * n + share * total * weights[z] for z, n in ordinary.items()}
    units = {z: int(value) for z, value in target.items()}
    remaining = total - sum(units.values())
    for zone in sorted(units, key=lambda z: (units[z] - target[z], z))[:remaining]:
        units[zone] += 1
    return {z: (units[z] + special_units[z]) / 10 for z in units}
