# -*- coding: utf-8 -*-
"""02_zones — ระบบโซน BMR 431 โซน (แขวง กทม. 180 + ตำบลปริมณฑล 251)
- แขวง: OSM admin_level=8 (khwaeng_raw.gpkg) filter 'แขวง%' + fixgeometries + centroid ใน กทม.
- ตำบล: GADM ADM_3 ของ 5 จังหวัดปริมณฑล
- district_id ของโมเดลประเทศ (enumerate ADM_2 sort GID_2 แบบเดียวกับ 08a ของ 02) — ใช้ตอน
  disaggregate external demand
- centroid ถ่วงน้ำหนักประชากร WorldPop (window เฉพาะ BMR) + snap เข้าถนน tertiary+
out: data/zones_taz/taz_bmr.gpkg (431), data/zones_taz/taz_centroids_bmr.gpkg
รันผ่าน qpy.bat ; log -> output/_02.log
"""
import os, sys, traceback, numpy as np
from osgeo import gdal, ogr
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
import model_params as mp
import processing
from processing.core.Processing import Processing
from qgis.core import (QgsApplication, QgsVectorLayer, QgsField, QgsFeature, QgsGeometry, QgsPointXY,
    QgsSpatialIndex, QgsVectorFileWriter, QgsCoordinateReferenceSystem, QgsCoordinateTransformContext,
    QgsProject, QgsCoordinateTransform, QgsFeatureRequest)
from qgis.PyQt.QtCore import QVariant

LOG = open(os.path.join(P03, 'output', '_02.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()

GADM = os.path.join(mp.P02, 'data', 'boundaries', 'gadm41_THA.gpkg')
RING = [p for p in mp.BMR_PROVINCES if p != 'Bangkok Metropolis']
BACKBONE = ('motorway','motorway_link','trunk','trunk_link','primary','primary_link',
            'secondary','secondary_link','tertiary','tertiary_link')
UTM = QgsCoordinateReferenceSystem('EPSG:32647')
WGS = QgsCoordinateReferenceSystem('EPSG:4326')

def write_gpkg(layer, path, name):
    if os.path.exists(path): os.remove(path)
    o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = 'GPKG'; o.layerName = name
    QgsVectorFileWriter.writeAsVectorFormatV3(layer, path, QgsCoordinateTransformContext(), o)

def main():
    app = QgsApplication([], False); app.initQgis(); Processing.initialize()

    # ── mapping GID_2 -> district_id ของโมเดลประเทศ (ตาม 08a เป๊ะ) ──
    adm2 = QgsVectorLayer(GADM + '|layername=ADM_ADM_2', 'adm2', 'ogr')
    gids = sorted(f['GID_2'] for f in adm2.getFeatures())
    gid2did = {g: i for i, g in enumerate(gids, 1)}
    log('ADM_2 total:', len(gids))

    # ── 1) แขวง กทม. จาก OSM ──
    raw = QgsVectorLayer(os.path.join(P03, 'data', 'boundaries', 'khwaeng_raw.gpkg') +
                         '|layername=khwaeng_raw', 'kw', 'ogr')
    fixed = processing.run('native:fixgeometries', {'INPUT': raw, 'OUTPUT': 'memory:'})['OUTPUT']
    bkk1 = QgsVectorLayer(GADM + '|layername=ADM_ADM_1', 'a1', 'ogr')
    bkk_geom = None
    for f in bkk1.getFeatures():
        if f['NAME_1'] == 'Bangkok Metropolis':
            bkk_geom = f.geometry()
            break
    assert bkk_geom is not None
    # khet ของแต่ละแขวง (centroid-within ADM_2 กทม.)
    khets = [(f['GID_2'], f.geometry()) for f in adm2.getFeatures()
             if f['NAME_1'] == 'Bangkok Metropolis']
    def khet_of(g):
        c = g.centroid()
        for gid, kg in khets:
            if kg.contains(c): return gid
        # fallback: ใกล้สุด
        return min(khets, key=lambda x: x[1].distance(c))[0]

    kws = []
    seen = set()   # dedup ด้วย (ชื่อ, เขต) — กทม.มีแขวงชื่อซ้ำคนละเขตจริง
    for f in fixed.getFeatures():   # (บางมด: ทุ่งครุ/จอมทอง, บางจาก: พระโขนง/ภาษีเจริญ)
        nm = f['name']
        if not nm or not str(nm).startswith('แขวง'):
            continue
        g = f.geometry()
        if g.isEmpty() or not bkk_geom.contains(g.centroid()):
            continue
        key = (nm, khet_of(g))
        if key in seen:            # กัน dup relation/closed-way ของแขวงเดียวกันจริง
            log('  dup ข้าม:', nm)
            continue
        seen.add(key)
        kws.append((nm, g))
    kws.sort(key=lambda x: x[0])
    log('khwaeng:', len(kws))

    # ── 2) ตำบลปริมณฑล จาก GADM ADM_3 ──
    adm3 = QgsVectorLayer(GADM + '|layername=ADM_ADM_3', 'adm3', 'ogr')
    tbs = []
    for f in adm3.getFeatures():
        if f['NAME_1'] in RING:
            tbs.append((f['GID_3'], f['NAME_3'], f['NL_NAME_3'], f['NAME_1'], f['GID_2'], f.geometry()))
    tbs.sort(key=lambda x: x[0])
    log('tambon ring:', len(tbs))

    # ── 3) รวมเป็น taz_bmr (4326 ก่อน แล้วค่อย reproject) ──
    mem = QgsVectorLayer('MultiPolygon?crs=EPSG:4326', 'taz', 'memory')
    dp = mem.dataProvider()
    dp.addAttributes([QgsField('zone_id', QVariant.Int), QgsField('zone_type', QVariant.String),
                      QgsField('name', QVariant.String), QgsField('prov', QVariant.String),
                      QgsField('district_id', QVariant.Int)])
    mem.updateFields()
    zid = 0
    for nm, g in kws:
        zid += 1
        f = QgsFeature(mem.fields()); f.setGeometry(g)
        f.setAttributes([zid, 'khwaeng', nm, 'Bangkok Metropolis', gid2did[khet_of(g)]])
        dp.addFeature(f)
    n_kw = zid
    for gid3, nm, nl, prov, gid2, g in tbs:
        zid += 1
        f = QgsFeature(mem.fields()); f.setGeometry(g)
        f.setAttributes([zid, 'tambon', (nl or nm), prov, gid2did[gid2]])
        dp.addFeature(f)
    NZ = zid
    log('zones total:', NZ)

    # temp 4326 สำหรับ rasterize
    tmp4326 = os.path.join(P03, 'output', '_taz4326.gpkg')
    write_gpkg(mem, tmp4326, 'taz4326')

    taz_utm = processing.run('native:reprojectlayer',
        {'INPUT': mem, 'TARGET_CRS': UTM, 'OUTPUT': 'memory:'})['OUTPUT']

    # ── 4) pop-weighted centroid (window WorldPop เฉพาะ BMR) ──
    pop = gdal.Open(os.path.join(mp.P02, 'data', 'raw', 'tha_pop_2020_100m.tif'))
    gt = pop.GetGeoTransform(); W = pop.RasterXSize; H = pop.RasterYSize
    nodata = pop.GetRasterBand(1).GetNoDataValue()
    BB = mp.BBOX_BMR
    col0 = max(0, int((BB[0] - gt[0]) / gt[1])); col1 = min(W, int((BB[2] - gt[0]) / gt[1]) + 1)
    row0 = max(0, int((BB[3] - gt[3]) / gt[5])); row1 = min(H, int((BB[1] - gt[3]) / gt[5]) + 1)
    W2, H2 = col1 - col0, row1 - row0
    gt2 = (gt[0] + col0 * gt[1], gt[1], 0.0, gt[3] + row0 * gt[5], 0.0, gt[5])
    log('raster window:', W2, 'x', H2)
    ztif = os.path.join(P03, 'output', '_zone.tif')
    zr = gdal.GetDriverByName('GTiff').Create(ztif, W2, H2, 1, gdal.GDT_Int32)
    zr.SetGeoTransform(gt2); zr.SetProjection(pop.GetProjection())
    zr.GetRasterBand(1).SetNoDataValue(0)
    src = ogr.Open(tmp4326)
    gdal.RasterizeLayer(zr, [1], src.GetLayer(0), options=['ATTRIBUTE=zone_id'])
    zr.FlushCache()
    p = pop.GetRasterBand(1).ReadAsArray(col0, row0, W2, H2).astype(np.float64)
    z = zr.GetRasterBand(1).ReadAsArray().astype(np.int32)
    if nodata is not None: p[p == nodata] = 0
    p[p < 0] = 0
    NA = NZ + 1
    lons = (gt2[0] + 0.5 * gt2[1]) + np.arange(W2) * gt2[1]
    lats = (gt2[3] + 0.5 * gt2[5]) + np.arange(H2) * gt2[5]
    LON = np.broadcast_to(lons, (H2, W2)).ravel()
    LAT = np.broadcast_to(lats[:, None], (H2, W2)).ravel()
    zf = z.ravel(); pf = p.ravel(); m = (zf > 0) & (pf > 0)
    spop = np.bincount(zf[m], weights=pf[m], minlength=NA)
    spx = np.bincount(zf[m], weights=pf[m] * LON[m], minlength=NA)
    spy = np.bincount(zf[m], weights=pf[m] * LAT[m], minlength=NA)
    zr = None; src = None
    log('pop BMR total = %.0f' % spop.sum())

    # เขียน pop กลับเข้า taz_utm
    taz_utm.startEditing()
    taz_utm.addAttribute(QgsField('pop', QVariant.Double)); taz_utm.updateFields()
    pi = taz_utm.fields().indexOf('pop')
    for f in taz_utm.getFeatures():
        taz_utm.changeAttributeValue(f.id(), pi, float(spop[f['zone_id']]))
    taz_utm.commitChanges()
    write_gpkg(taz_utm, os.path.join(P03, 'data', 'zones_taz', 'taz_bmr.gpkg'), 'taz_bmr')

    # ── 5) snap centroid เข้าถนน tertiary+ ──
    roads = QgsVectorLayer(os.path.join(P03, 'data', 'network', 'roads_bmr_4326.gpkg') +
                           '|layername=roads_bmr', 'r', 'ogr')
    req = QgsFeatureRequest().setFilterExpression("highway IN ('%s')" % "','".join(BACKBONE))
    bb_utm = processing.run('native:reprojectlayer',
        {'INPUT': QgsVectorLayer(roads.source(), 'rb', 'ogr'), 'TARGET_CRS': UTM,
         'OUTPUT': 'memory:'})['OUTPUT']
    bbf = [f for f in bb_utm.getFeatures(QgsFeatureRequest().setFilterExpression(
        "highway IN ('%s')" % "','".join(BACKBONE)))]
    bidx = QgsSpatialIndex(); bidx.addFeatures(bbf); bmap = {f.id(): f for f in bbf}
    log('backbone feats:', len(bbf))
    ct = QgsCoordinateTransform(WGS, UTM, QgsProject.instance())
    geomc = {f['zone_id']: f.geometry().centroid().asPoint() for f in taz_utm.getFeatures()}
    cen = QgsVectorLayer('Point?crs=EPSG:32647', 'cen', 'memory'); cdp = cen.dataProvider()
    cdp.addAttributes([QgsField('zone_id', QVariant.Int), QgsField('pop', QVariant.Double),
                       QgsField('snap_m', QVariant.Double)])
    cen.updateFields()
    n_fb = 0
    for zid_ in range(1, NA):
        if spop[zid_] > 0:
            pm = ct.transform(QgsPointXY(spx[zid_] / spop[zid_], spy[zid_] / spop[zid_]))
        else:
            pm = QgsPointXY(geomc[zid_]); n_fb += 1
        bd = 1e18; bpt = pm
        for fid in bidx.nearestNeighbor(pm, 5):
            dd, mpt, _, _ = bmap[fid].geometry().closestSegmentWithContext(pm)
            if dd < bd: bd = dd; bpt = mpt
        f = QgsFeature(cen.fields())
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(bpt)))
        f.setAttributes([zid_, float(spop[zid_]), float(bd ** 0.5)])
        cdp.addFeature(f)
    write_gpkg(cen, os.path.join(P03, 'data', 'zones_taz', 'taz_centroids_bmr.gpkg'),
               'taz_centroids_bmr')
    log('centroids:', cen.featureCount(), '| geometric fallback:', n_fb)

    # ── 6) ตรวจรับ ──
    ok = True
    if n_kw != 180:
        ok = False; log('CHECK khwaeng=180: FAIL ->', n_kw)
    else:
        log('CHECK khwaeng=180: OK')
    # พื้นที่แขวงรวม vs กทม. GADM
    a_kw = sum(g.area() for f in taz_utm.getFeatures() if f['zone_type'] == 'khwaeng'
               for g in [f.geometry()])
    d = processing.run('native:reprojectlayer', {'INPUT': bkk1, 'TARGET_CRS': UTM,
                                                 'OUTPUT': 'memory:'})['OUTPUT']
    a_bkk = sum(f.geometry().area() for f in d.getFeatures()
                if f['NAME_1'] == 'Bangkok Metropolis')
    ratio = a_kw / a_bkk
    log('CHECK area khwaeng/BKK = %.4f %s' % (ratio, 'OK' if 0.98 <= ratio <= 1.02 else 'FAIL'))
    if not 0.98 <= ratio <= 1.02: ok = False
    tot = spop.sum()
    log('CHECK pop 15-17M: %.0f %s' % (tot, 'OK' if 13e6 <= tot <= 18e6 else 'WARN'))
    if NZ != 431: ok = False; log('CHECK zones=431: FAIL ->', NZ)
    else: log('CHECK zones=431: OK')

    for c in [tmp4326, ztif]:
        try: os.remove(c)
        except Exception: pass
    log('02_ZONES ' + ('DONE' if ok else 'DONE_WITH_WARNINGS'))
    app.exitQgis()

try:
    main()
except Exception:
    log('ERR', traceback.format_exc())
