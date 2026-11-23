"""Compare unscaled road assignment values at AADT sites common to two runs."""
import argparse
import csv
from math import sqrt
from pathlib import Path
from statistics import median


def read_sites(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        sites = {}
        for row in csv.DictReader(stream):
            key = tuple(row[field] for field in ('route', 'km', 'x', 'y'))
            if key in sites:
                raise ValueError(f'Duplicate site in {path}: {key}')
            observed = float(row['obs_pax_pcu']) + float(row['obs_frg_pcu'])
            sites[key] = (observed, float(row['model_total_pcu']))
        return sites


def metrics(values):
    errors = [modeled - observed for observed, modeled in values]
    geh = [
        sqrt(2 * (modeled - observed) ** 2 / (modeled + observed))
        if modeled + observed else 0.0
        for observed, modeled in values
    ]
    return {
        'n': len(values),
        'geh_lt_5_pct': 100 * sum(g < 5 for g in geh) / len(values),
        'median_geh': median(geh),
        'rmse_pcu_day': sqrt(sum(error ** 2 for error in errors) / len(values)),
        'mean_bias_pcu_day': sum(errors) / len(values),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path, help='Baseline scatter_bmr.csv')
    parser.add_argument('poi', type=Path, help='POI scatter_bmr.csv')
    args = parser.parse_args()
    baseline, poi = read_sites(args.baseline), read_sites(args.poi)
    common = sorted(baseline.keys() & poi.keys())
    if not common:
        parser.error('No common AADT sites')
    if any(baseline[key][0] != poi[key][0] for key in common):
        parser.error('Observed volumes differ across runs at common sites')
    print(f'Common sites: {len(common)}; baseline only: {len(baseline) - len(common)}; '
          f'POI only: {len(poi) - len(common)}')
    for label, sites in [('Baseline', baseline), ('POI', poi)]:
        result = metrics([sites[key] for key in common])
        print(label, ', '.join(f'{key}={value:.3f}' for key, value in result.items()))


if __name__ == '__main__':
    main()
