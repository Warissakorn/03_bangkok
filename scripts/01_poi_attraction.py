"""Extract OSM destinations and summarize them for the existing BMR zones."""
import argparse
from collections import Counter
import csv
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from osgeo import gdal
from qgis.core import (
    NULL, QgsApplication, QgsCoordinateTransform, QgsProject, QgsSpatialIndex,
    QgsVectorLayer,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'config'))
import model_params as mp

from lib.poi_attraction import CATEGORIES


def category(feature):
    amenity = str(feature['amenity'])
    if amenity in {'school', 'college', 'university', 'kindergarten'}:
        return 'education'
    if amenity in {'hospital', 'clinic', 'doctors'}:
        return 'healthcare'
    if amenity == 'marketplace' or (
        feature['shop'] != NULL
        and str(feature['shop']) not in {'', 'no', 'vacant', 'closed', 'disused'}
    ):
        return 'retail'
    if feature['office'] != NULL and str(feature['office']) not in {
        '', 'no', 'vacant', 'closed', 'disused'
    }:
        return 'employment'
    return None


def summarize(pbf, directory):
    zones = QgsVectorLayer(str(ROOT / 'data/zones_taz/taz_bmr.gpkg'), 'zones', 'ogr')
    if not zones.isValid() or not zones.featureCount():
        raise ValueError('Missing or invalid TAZ layer. Run step 02 first.')
    zone_features = {f.id(): f for f in zones.getFeatures()}
    zone_index = QgsSpatialIndex(zones.getFeatures())
    counts = {f['zone_id']: Counter() for f in zone_features.values()}

    # Keep the standard road/rail extraction independent of this run.
    config = (ROOT / 'config/osmconf.ini').read_text(encoding='utf-8')
    config = config.replace('attributes=name,barrier,', 'attributes=name,shop,office,barrier,')
    ini = directory / 'osmconf.ini'
    ini.write_text(config, encoding='utf-8')
    gdal.UseExceptions()
    project = QgsProject.instance()
    for layer in ('multipolygons', 'points'):
        source = gdal.OpenEx(str(pbf), gdal.OF_VECTOR, open_options=['CONFIG_FILE=' + str(ini)])
        target = directory / (layer + '.gpkg')
        options = gdal.VectorTranslateOptions(
            format='GPKG', layers=[layer], spatFilter=mp.BBOX_BMR,
            where='amenity IS NOT NULL OR shop IS NOT NULL OR office IS NOT NULL',
        )
        result = gdal.VectorTranslate(str(target), source, options=options)
        result = source = None

    polygons = QgsVectorLayer(str(directory / 'multipolygons.gpkg'), 'areas', 'ogr')
    points = QgsVectorLayer(str(directory / 'points.gpkg'), 'points', 'ogr')
    if not polygons.isValid() or not points.isValid():
        raise ValueError('Invalid OSM extraction')

    areas = QgsSpatialIndex()
    area_info = {}
    for source in (polygons, points):
        transform = QgsCoordinateTransform(source.crs(), zones.crs(), project)
        for feature in source.getFeatures():
            kind = category(feature)
            if kind is None or not feature.hasGeometry():
                continue
            geometry = feature.geometry()
            geometry.transform(transform)
            name = '' if feature['name'] == NULL else ' '.join(str(feature['name']).casefold().split())
            if source is polygons:
                if not geometry.isGeosValid():
                    geometry = geometry.makeValid()
                point = geometry.pointOnSurface()
                if name:
                    feature.setGeometry(geometry)
                    areas.addFeature(feature)
                    area_info[feature.id()] = (kind, name, geometry)
            else:
                point = geometry
                if name and any(
                    area_info[fid][:2] == (kind, name) and area_info[fid][2].intersects(point)
                    for fid in areas.intersects(point.boundingBox())
                ):
                    continue
            if point.isEmpty():
                continue
            candidates = zone_index.intersects(point.boundingBox())
            matches = [
                zone_features[fid]['zone_id'] for fid in candidates
                if zone_features[fid].geometry().intersects(point)
            ]
            if matches:
                counts[min(matches)][kind] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pbf', type=Path, default=Path(mp.P02) / 'data/raw/thailand-latest.osm.pbf')
    parser.add_argument('--output', type=Path, default=ROOT / 'data/landuse/poi_attraction_bmr.csv')
    args = parser.parse_args()
    if not args.pbf.is_file():
        parser.error(f'OSM PBF not found: {args.pbf}')
    app = QgsApplication([], False)
    app.initQgis()
    with TemporaryDirectory() as directory:
        counts = summarize(args.pbf, Path(directory))
    coverage = {kind: sum(row[kind] for row in counts.values()) for kind in CATEGORIES}
    if not any(coverage.values()):
        raise ValueError('No categorized POIs fell inside the BMR zones')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream)
        writer.writerow(('zone_id', *CATEGORIES))
        for zone, row in sorted(counts.items()):
            writer.writerow((zone, *(row[kind] for kind in CATEGORIES)))
    print(f'{args.output}: {len(counts)} zones; {coverage}', flush=True)


if __name__ == '__main__':
    main()
