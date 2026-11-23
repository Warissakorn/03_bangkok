# -*- coding: utf-8 -*-
"""06_trip_generation — P/A ของ 431 โซน (convention ฐานเดียวกับ 02: RATE=2.0, FF=0.10
แล้วค่อย scale ด้วยค่า calibrated ตอน gravity/assignment)
- pop จาก taz_bmr (WorldPop), โรงเรียน (นับจุด), อุตสาหกรรม (พื้นที่ตัด)
- special generators (author-defined): สุวรรณภูมิ/ดอนเมือง/คลองเตย เพิ่ม A_pax
- แตก external I-E/E-I (จาก 05, ระดับอำเภอ/terminal) ลงเป็นรายโซน:
  dist -> โซนของอำเภอนั้นตามสัดส่วน P (IE) / A (EI); term -> โซนที่จุดตกอยู่
out: model/1_trip_generation/zone_tripgen.csv (+.gpkg),
     model/0_external/{ext_zone_ie.csv, ext_zone_ei.csv, ext_ee_pass.csv}
log -> output/_06.log
"""
import os, sys, csv, traceback
import numpy as np
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'config'))
sys.path.insert(0, os.path.join(P03, 'scripts'))
import model_params as mp
import processing
from processing.core.Processing import Processing
from qgis.core import (QgsApplication, QgsVectorLayer, QgsField, QgsVectorFileWriter,
    QgsCoordinateReferenceSystem, QgsCoordinateTransformContext, QgsGeometry, QgsPointXY)
from qgis.PyQt.QtCore import QVariant

LOG = open(os.path.join(P03, 'output', '_06.log'), 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(str(x) for x in a) + '\n'); LOG.flush()
BASE_RATE, BASE_FF = 2.0, 0.10

def main():
    app = QgsApplication([], False); app.initQgis(); Processing.initialize()
    taz = QgsVectorLayer(os.path.join(P03, 'data', 'zones_taz', 'taz_bmr.gpkg') +
                         '|layername=taz_bmr', 'z', 'ogr')
    zones = {f['zone_id']: f for f in taz.getFeatures()}
    NZ = len(zones); log('zones:', NZ)
    pop = {z: (zones[z]['pop'] or 0.0) for z in zones}
    d_of = {z: zones[z]['district_id'] for z in zones}

    # ── โรงเรียน ──
    LU = lambda f: os.path.join(P03, 'data', 'landuse', f)
    spoly = processing.run('native:fixgeometries', {'INPUT': QgsVectorLayer(
        LU('schools_poly_bmr.gpkg') + '|layername=schools_poly_bmr', 'sp', 'ogr'),
        'OUTPUT': 'memory:'})['OUTPUT']
    scen = processing.run('native:centroids', {'INPUT': spoly, 'OUTPUT': 'memory:'})['OUTPUT']
    spts = QgsVectorLayer(LU('schools_pts_bmr.gpkg') + '|layername=schools_pts_bmr', 'st', 'ogr')
    def cnt(points):
        res = processing.run('native:countpointsinpolygon',
            {'POLYGONS': taz, 'POINTS': points, 'FIELD': 'NP', 'OUTPUT': 'memory:'})['OUTPUT']
        return {f['zone_id']: (f['NP'] or 0) for f in res.getFeatures()}
    c1 = cnt(scen); c2 = cnt(spts)
    sch = {z: c1.get(z, 0) + c2.get(z, 0) for z in zones}

    # ── อุตสาหกรรม ──
    ind_src = processing.run('native:fixgeometries', {'INPUT': QgsVectorLayer(
        LU('industrial_bmr.gpkg') + '|layername=industrial_bmr', 'ind', 'ogr'),
        'OUTPUT': 'memory:'})['OUTPUT']
    ind_src = processing.run('native:reprojectlayer', {'INPUT': ind_src,
        'TARGET_CRS': QgsCoordinateReferenceSystem('EPSG:32647'), 'OUTPUT': 'memory:'})['OUTPUT']
    inter = processing.run('native:intersection', {'INPUT': ind_src, 'OVERLAY': taz,
                                                   'OUTPUT': 'memory:'})['OUTPUT']
    ind = {z: 0.0 for z in zones}
    for f in inter.getFeatures():
        ind[f['zone_id']] = ind.get(f['zone_id'], 0.0) + f.geometry().area() / 1e6

    # ── P/A (ฐาน RATE=2.0, FF=0.10 เหมือน 02) ──
    Spop = sum(pop.values()) or 1; Ssch = sum(sch.values()) or 1; Sind = sum(ind.values()) or 1
    SP = Spop * BASE_RATE; T_F = BASE_FF * SP
    # special attraction (author-defined)
    strip = lambda s: str(s).replace('ตำบล', '').replace('แขวง', '').strip()
    bonus = {}
    for z in zones:
        nm = strip(zones[z]['name'])
        for key, val in mp.SPECIAL_ATTR.items():
            if nm == strip(key):
                bonus[z] = bonus.get(z, 0.0) + val
                log('special attractor: zone %d %s +%.0f' % (z, zones[z]['name'], val))
    SB = sum(bonus.values())
    rows = {}
    for z in zones:
        ps = pop[z] / Spop; ss = sch[z] / Ssch; isr = ind[z] / Sind
        P_pax = pop[z] * BASE_RATE
        A_pax = (SP - SB) * (mp.W_PAX_ATTR['pop'] * ps + mp.W_PAX_ATTR['school'] * ss) \
                + bonus.get(z, 0.0)
        P_frg = T_F * (mp.W_FRG_PROD['ind'] * isr + mp.W_FRG_PROD['pop'] * ps)
        A_frg = T_F * (mp.W_FRG_ATTR['ind'] * isr + mp.W_FRG_ATTR['pop'] * ps)
        rows[z] = [round(pop[z]), sch[z], round(ind[z], 3),
                   round(P_pax, 1), round(A_pax, 1), round(P_frg, 1), round(A_frg, 1)]
    # Keep external EI allocation identical to the baseline in the POI experiment.
    baseline_attraction = {z: row[4] for z, row in rows.items()}
    poi_csv = os.environ.get('BMR_POI_CSV')
    if poi_csv:
        from lib.poi_attraction import blend_attraction

        share = float(os.environ.get('BMR_POI_SHARE', '0.30'))
        attraction = blend_attraction(poi_csv, baseline_attraction, bonus, share)
        for z, value in attraction.items():
            rows[z][4] = value
        log(f'POI attraction: source={poi_csv} share={share:.3f} total={sum(attraction.values()):.1f}')

    out_csv = os.path.join(P03, 'model', '1_trip_generation', 'zone_tripgen.csv')
    with open(out_csv, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['zone_id', 'pop', 'n_school', 'ind_km2', 'P_pax', 'A_pax', 'P_frg', 'A_frg'])
        for z in sorted(rows): w.writerow([z] + rows[z])
    log('tripgen: pop=%.0f school=%d ind=%.1f P_pax=%.0f T_F=%.0f' % (
        Spop, sum(sch.values()), Sind, SP, T_F))

    # ── แตก external ลงโซน ──
    P_pax_z = {z: rows[z][3] for z in rows}; A_pax_z = baseline_attraction
    P_frg_z = {z: rows[z][5] for z in rows}; A_frg_z = {z: rows[z][6] for z in rows}
    dist_zones = {}
    for z in zones: dist_zones.setdefault(d_of[z], []).append(z)
    zgeom = {z: zones[z].geometry() for z in zones}
    def zone_of_point(x, y):
        p = QgsGeometry.fromPointXY(QgsPointXY(x, y))
        for z, g in zgeom.items():
            if g.contains(p): return z
        # ใกล้สุด (terminal อาจอยู่นอกโซนเล็กน้อย)
        return min(zgeom, key=lambda z: zgeom[z].distance(p))

    E = lambda f: os.path.join(P03, 'model', '0_external', f)
    def split_ext(src, dst, Pw_pax, Pw_frg):
        out = {}   # (zone, station) -> [pax, frg]
        n_term = n_dist = n_miss = 0
        for r in csv.DictReader(open(src, encoding='utf-8')):
            st = int(r['station']); vp = float(r['pax_pcu']); vf = float(r['frg_pcu'])
            if r['kind'] == 'dist':
                did = int(r['key'])
                zs = dist_zones.get(did)
                if not zs:      # อำเภอนอก BMR (ไม่ควรเกิด) — ข้าม
                    n_miss += 1; continue
                wp = np.array([max(Pw_pax[z], 1e-9) for z in zs]); wp /= wp.sum()
                wf = np.array([max(Pw_frg[z], 1e-9) for z in zs]); wf /= wf.sum()
                for k, z in enumerate(zs):
                    r2 = out.setdefault((z, st), [0.0, 0.0])
                    r2[0] += vp * wp[k]; r2[1] += vf * wf[k]
                n_dist += 1
            else:
                z = zone_of_point(float(r['x']), float(r['y']))
                r2 = out.setdefault((z, st), [0.0, 0.0])
                r2[0] += vp; r2[1] += vf
                n_term += 1
        with open(dst, 'w', newline='', encoding='utf-8') as fh:
            w = csv.writer(fh); w.writerow(['zone_id', 'station', 'pax_pcu', 'frg_pcu'])
            for (z, st), (vp, vf) in sorted(out.items()):
                if vp + vf > 1e-3:
                    w.writerow([z, st, round(vp, 3), round(vf, 3)])
        tp = sum(v[0] for v in out.values()); tf = sum(v[1] for v in out.values())
        log('%s: dist_rows=%d term_rows=%d miss=%d | pax=%.0f frg=%.0f PCU/วัน' % (
            os.path.basename(dst), n_dist, n_term, n_miss, tp, tf))
        return tp, tf
    split_ext(E('ext_ie.csv'), E('ext_zone_ie.csv'), P_pax_z, P_frg_z)
    split_ext(E('ext_ei.csv'), E('ext_zone_ei.csv'), A_pax_z, A_frg_z)

    # ── gpkg สำหรับแผนที่ ──
    tg = QgsVectorLayer(taz.source(), 'tg', 'ogr')
    tg2 = processing.run('native:reprojectlayer', {'INPUT': tg,
        'TARGET_CRS': QgsCoordinateReferenceSystem('EPSG:32647'), 'OUTPUT': 'memory:'})['OUTPUT']
    tg2.startEditing()
    for n in ['P_pax', 'A_pax', 'P_frg', 'A_frg']:
        if tg2.fields().indexOf(n) == -1:
            tg2.addAttribute(QgsField(n, QVariant.Double))
    tg2.updateFields()
    fi = {n: tg2.fields().indexOf(n) for n in ['P_pax', 'A_pax', 'P_frg', 'A_frg']}
    for f in tg2.getFeatures():
        z = f['zone_id']
        for k, n in enumerate(['P_pax', 'A_pax', 'P_frg', 'A_frg']):
            tg2.changeAttributeValue(f.id(), fi[n], float(rows[z][3 + k]))
    tg2.commitChanges()
    outg = os.path.join(P03, 'model', '1_trip_generation', 'zone_tripgen.gpkg')
    if os.path.exists(outg): os.remove(outg)
    o = QgsVectorFileWriter.SaveVectorOptions(); o.driverName = 'GPKG'; o.layerName = 'zone_tripgen'
    QgsVectorFileWriter.writeAsVectorFormatV3(tg2, outg, QgsCoordinateTransformContext(), o)
    log('06_TRIPGEN DONE')
    app.exitQgis()

try:
    main()
except Exception:
    log('ERR', traceback.format_exc())
