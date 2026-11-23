# -*- coding: utf-8 -*-
"""01_extract_osm — สกัดข้อมูล OSM สำหรับ BMR จาก thailand-latest.osm.pbf (ของโปรเจ็ค 02, อ่านอย่างเดียว)

Outputs (EPSG:4326):
  data/network/roads_bmr_4326.gpkg      ถนน unclassified+ ใน bbox BMR+buffer (มีคอลัมน์ toll)
  data/boundaries/khwaeng_raw.gpkg      ขอบเขต admin_level=8 ใน bbox กทม. (กรองเป็นแขวงใน 02_zones)
  data/transit/rail_lines_raw.gpkg      ราง rail/subway/monorail/light_rail (ตัด service yard/siding)
  data/transit/rail_routes_raw.gpkg     route relations (สายรถไฟฟ้า)
  data/transit/rail_stations_raw.gpkg   สถานี railway=station/halt
  data/landuse/{schools_poly,schools_pts,industrial}_bmr.gpkg  clip จาก 02

รันผ่าน scripts\\qpy.bat — ใช้ gdal.VectorTranslate เท่านั้น (ogrinfo อ่าน pbf ตรงๆ นับผิด)
"""
import argparse
import os, sys, time
from tempfile import TemporaryDirectory
from osgeo import gdal, ogr, osr

P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
import model_params as mp

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--pbf', default=os.path.join(mp.P02, 'data', 'raw', 'thailand-latest.osm.pbf'),
                    help='OSM PBF input')
parser.add_argument('--roads-only', action='store_true', help='Refresh just roads_bmr_4326.gpkg')
parser.add_argument('--include-local-roads', action='store_true',
                    help='Include named/referenced local streets and tagged service alleys')
args = parser.parse_args()
PBF = args.pbf
INI = os.path.join(P03, 'config', 'osmconf.ini')
if not os.path.isfile(PBF):
    parser.error(f'OSM PBF not found: {PBF}')
if not os.path.isfile(INI):
    parser.error(f'OSM config not found: {INI}')

gdal.UseExceptions()
LOG = open(os.path.join(P03, 'output', '_01.log'), 'w', encoding='utf-8')
def log(*a):
    s = ' '.join(str(x) for x in a)
    print(s); LOG.write(s + '\n'); LOG.flush()

def count_gpkg(path, name):
    ds = ogr.Open(path)
    n = ds.GetLayerByName(name).GetFeatureCount()
    ds = None
    return n

def extract_pbf(dst, osm_layer, where, bbox, name):
    """หนึ่ง pass เต็มของ pbf ต่อการเรียก (OSM driver ต้อง interleaved read)"""
    t = time.time()
    with TemporaryDirectory(dir=os.path.dirname(dst)) as temp:
        staged = os.path.join(temp, os.path.basename(dst))
        src = gdal.OpenEx(PBF, gdal.OF_VECTOR, open_options=['CONFIG_FILE=' + INI])
        opts = gdal.VectorTranslateOptions(
            format='GPKG', layers=[osm_layer], where=where,
            spatFilter=bbox, layerName=name)
        result = gdal.VectorTranslate(staged, src, options=opts)
        result = src = None
        n = count_gpkg(staged, name)
        os.replace(staged, dst)
    log(f"[{name}] {n} features ({time.time()-t:.0f}s) <- {osm_layer} WHERE {where}")
    return n

def clip_gpkg(src_path, dst_path, name, bbox4326):
    """clip gpkg ของ 02 ด้วย bbox (แปลง bbox เป็น CRS ของชั้นข้อมูลก่อน)"""
    ds = ogr.Open(src_path)
    lyr = ds.GetLayer(0)
    srs = lyr.GetSpatialRef()
    bbox = bbox4326
    if srs and not srs.IsGeographic():
        wgs = osr.SpatialReference(); wgs.ImportFromEPSG(4326)
        wgs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        tr = osr.CoordinateTransformation(wgs, srs)
        x0, y0, _ = tr.TransformPoint(bbox4326[0], bbox4326[1])
        x1, y1, _ = tr.TransformPoint(bbox4326[2], bbox4326[3])
        bbox = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    src_name = lyr.GetName()
    ds = None
    if os.path.exists(dst_path):
        os.remove(dst_path)
    opts = gdal.VectorTranslateOptions(format='GPKG', layers=[src_name],
                                       spatFilter=bbox, layerName=name)
    gdal.VectorTranslate(dst_path, src_path, options=opts)
    n = count_gpkg(dst_path, name)
    log(f"[{name}] {n} features clipped from {os.path.basename(src_path)}")
    return n

BB = mp.BBOX_BMR
BK = mp.BBOX_BKK
D = lambda *p: os.path.join(P03, 'data', *p)

# ── 1) ถนน unclassified+ พร้อมทางเลือกเพิ่มถนนท้องถิ่น ──
HW = ("'motorway','motorway_link','trunk','trunk_link','primary','primary_link',"
      "'secondary','secondary_link','tertiary','tertiary_link','unclassified',"
      "'road','living_street'")
road_filter = f"highway IN ({HW})"
if args.include_local_roads:
    named = "(name IS NOT NULL OR ref IS NOT NULL)"
    road_filter += (f" OR (highway='residential' AND {named}) "
                    f"OR (highway='service' AND (service='alley' OR "
                    f"({named} AND (service IS NULL OR service NOT IN "
                    "('driveway','parking_aisle','emergency_access','drive-through')))))")
n_road = extract_pbf(D('network', 'roads_bmr_4326.gpkg'), 'lines',
                     road_filter, BB, 'roads_bmr')
if args.roads_only:
    log('01_ROADS DONE')
    LOG.close()
    sys.exit(0)

# ── 2) ขอบเขต admin_level=8 (แขวง+ตำบลใกล้เคียง กรองทีหลัง) ──
n_adm = extract_pbf(D('boundaries', 'khwaeng_raw.gpkg'), 'multipolygons',
                    "boundary='administrative' AND admin_level='8'", BK, 'khwaeng_raw')

# ── 3) เส้นราง (ตัด yard/siding/spur/crossover) ──
n_rail = extract_pbf(D('transit', 'rail_lines_raw.gpkg'), 'lines',
                     "railway IN ('rail','subway','monorail','light_rail') AND "
                     "(service IS NULL OR service NOT IN ('yard','siding','spur','crossover'))",
                     BB, 'rail_lines_raw')

# ── 4) route relations ของสายราง ──
n_route = extract_pbf(D('transit', 'rail_routes_raw.gpkg'), 'multilinestrings',
                      "type='route' AND route IN ('subway','monorail','light_rail','train','railway')",
                      BB, 'rail_routes_raw')

# ── 5) สถานี ──
n_stn = extract_pbf(D('transit', 'rail_stations_raw.gpkg'), 'points',
                    "railway IN ('station','halt')", BB, 'rail_stations_raw')

# ── 6) landuse clip จาก 02 ──
LU02 = os.path.join(mp.P02, 'data', 'landuse')
n_sp = clip_gpkg(os.path.join(LU02, 'schools_poly.gpkg'), D('landuse', 'schools_poly_bmr.gpkg'), 'schools_poly_bmr', BB)
n_st = clip_gpkg(os.path.join(LU02, 'schools_pts.gpkg'),  D('landuse', 'schools_pts_bmr.gpkg'),  'schools_pts_bmr',  BB)
n_in = clip_gpkg(os.path.join(LU02, 'industrial.gpkg'),   D('landuse', 'industrial_bmr.gpkg'),   'industrial_bmr',   BB)

# ── breakdown ราง + สรุปตรวจรับ ──
ds = ogr.Open(D('transit', 'rail_lines_raw.gpkg'))
lyr = ds.ExecuteSQL("SELECT railway, COUNT(*) AS n FROM rail_lines_raw GROUP BY railway")
for f in lyr:
    log(f"  railway={f.GetField(0)}: {f.GetField(1)}")
ds.ReleaseResultSet(lyr); ds = None

ds = ogr.Open(D('transit', 'rail_routes_raw.gpkg'))
lyr = ds.GetLayerByName('rail_routes_raw')
log("route relations พบ:")
for f in lyr:
    log(f"  route={f.GetField('route') if lyr.GetLayerDefn().GetFieldIndex('route')>=0 else '?'} "
        f"name={f.GetField('name')} ref={f.GetField('ref') if lyr.GetLayerDefn().GetFieldIndex('ref')>=0 else ''}")
ds = None

ok = True
def check(label, n, lo, hi):
    global ok
    stat = 'OK' if lo <= n <= hi else 'FAIL'
    if stat == 'FAIL': ok = False
    log(f"CHECK {label}: {n} (คาด {lo}-{hi}) {stat}")

if args.include_local_roads:
    log(f'CHECK roads including residential/service: {n_road}')
else:
    check('roads', n_road, 45000, 56000)
check('admin8', n_adm, 300, 700)
check('rail_lines', n_rail, 1200, 2600)
check('stations', n_stn, 240, 380)
check('routes>=10', n_route, 10, 10**9)
log(f"landuse: schools_poly={n_sp} schools_pts={n_st} industrial={n_in}")
log("01_EXTRACT " + ("DONE" if ok else "DONE_WITH_WARNINGS"))
LOG.close()
