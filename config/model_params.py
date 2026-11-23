# -*- coding: utf-8 -*-
"""พารามิเตอร์กลางของแบบจำลอง BMR (โปรเจ็ค 03_bangkok) — single source of truth
ค่าตั้งต้น seed จากค่า calibrated ของโมเดลประเทศ (02_thailand_transport/config/calibrated_params.py)
แล้วปรับใหม่ในขั้น 11 (calibration กับ AADT 117 สถานีใน BMR + ridership รถไฟฟ้า)
หน่วย: เวลา=นาที, ระยะ=กม., ความเร็ว=กม./ชม., เงิน=บาท
"""
import os
P02 = os.environ.get("BMR_P02", r"C:\Users\nutta\Desktop\Qgis\projects\02_thailand_transport")   # โมเดลประเทศ (อ่านอย่างเดียว)
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))     # root โปรเจ็คนี้

# ── CRS / ขอบเขต ──────────────────────────────────────
CRS_DATA   = "EPSG:4326"
CRS_METRIC = "EPSG:32647"  # UTM 47N
# GADM NAME_1 ของ 6 จังหวัด BMR (สะกดตาม gadm41_THA.gpkg)
BMR_PROVINCES = ['Bangkok Metropolis','Nonthaburi','Samut Prakan',
                 'Pathum Thani','Nakhon Pathom','Samut Sakhon']
BBOX_BMR = (99.73, 13.32, 101.06, 14.37)   # bbox BMR + buffer ~10 กม. (4326)
BBOX_BKK = (100.32, 13.49, 100.94, 13.96)  # bbox กทม. (สำหรับแขวง)

# ── ขั้น 6: Trip Generation (seed จากประเทศ; rescale ในขั้น 11) ──
TRIP_RATE_PAX_BASE = 2.0     # ฐานก่อน scale (convention เดียวกับ 02)
TRIP_RATE_PAX = 0.0792       # ค่า calibrated ประเทศ = network-visible interzonal demand
FREIGHT_FACTOR = 0.1709
W_PAX_ATTR  = {'pop': 0.7, 'school': 0.3}
W_FRG_PROD  = {'ind': 0.8, 'pop': 0.2}
W_FRG_ATTR  = {'ind': 0.5, 'pop': 0.5}

# ── ขั้น 3: ความเร็ว/ความจุโครงข่ายถนน ────────────────
SPEED_ROAD_DEFAULT = {
    'motorway':100,'trunk':80,'primary':60,'secondary':50,'tertiary':45,
    'unclassified':40,'residential':30,'living_street':20,'road':40}
# หมายเหตุ: ช้ากว่าค่าประเทศ (ในเมืองสัญญาณไฟ/ทางแยกถี่) ยกเว้น motorway/ทางด่วน
CAP_PER_LANE = {  # PCU/ชม./ช่องจราจร (HCM-style เดียวกับ 02)
    'motorway':2000,'trunk':1800,'primary':1600,'secondary':1400,'tertiary':1200,
    'unclassified':1000,'residential':800,'living_street':500,'road':1000}
DEFAULT_LANES = 2
ROAD_MAX_TIE_REPAIR_M = 500.0  # ย้ายจุดผูกโซนเฉพาะเมื่อทางเชื่อมหลักอยู่ใกล้
ROAD_SIGNAL_DELAY_SECONDS = 0.0  # ตั้งเมื่อมีข้อมูลเวลารอสัญญาณไฟที่ตรวจสอบได้

# ── ค่าผ่านทาง (ทางด่วน/มอเตอร์เวย์) ──────────────────
TOLL_DEFAULT_THB = 40.0      # edge ที่ toll=yes แต่ไม่ match tolls.csv

# ── รถไฟฟ้า (transit) ─────────────────────────────────
WALK_KMH = 4.5
WALK_DETOUR = 1.3
MAX_WALK_KM = 1.5            # เกินนี้ใช้ feeder (วิน จยย./รถเมล์/สองแถว)
FEEDER_KMH = 15.0
MAX_ACCESS_KM = 8.0          # เกินนี้ถือว่าโหมดรางใช้ไม่ได้จากโซนนั้น
TRANSFER_PENALTY_MIN = 5.0   # ต่อการเปลี่ยนสาย (บวกกับ wait=headway/2)
N_ACCESS_STATIONS = 3        # centroid เชื่อม 3 สถานีใกล้สุด
STATION_SNAP_M = 300.0       # snap สถานีเข้าเส้นทาง / interchange ระยะเดิน

# ── ขั้น 8: Distribution (gravity, exp deterrence) ────
GRAVITY_BETA_PAX = 0.06      # ระยะเมือง: ทริปลดครึ่งทุก ~12 นาที (grid 0.02-0.15 ในขั้น 11)
GRAVITY_BETA_FRG = 0.02
GRAVITY_MAX_ITER = 300
GRAVITY_TOL = 1e-3

# ── ขั้น 9: Mode Choice (MNL) ─────────────────────────
# 2-segment VOT ตามประเทศ: general 180 บาท/ชม. + business 600 บาท/ชม.
VOT_GEN, VOT_BIZ, BIZ_SHARE = 3.0, 10.0, 0.12   # บาท/นาที
MC_MAX_MIN = 90
FARE = {  # บาท/คน: (fixed, per_km) — rail_transit ใช้ตาราง transit_lines.csv แทน
    'car':        (0.0, 1.5),
    'motorcycle': (0.0, 1.0),
    'bus':        (0.0, 0.5),
    'truck':      (0.0, 4.0),
}
BUS_WAIT_MIN = 10.0
IVT_FACTOR = {'car':1.0,'motorcycle':1.0,'bus':1.15,'truck':1.2}
ASC = {'car':0,'motorcycle':5,'bus':25,'rail_transit':10,'truck':0}  # seed; fit ในขั้น 11
LOGIT_THETA = 0.020
MODES_PAX = ['car','motorcycle','bus','rail_transit']
MODES_FRG = ['truck']
NOMINAL_KMH = {'road':35}    # ความเร็วเฉลี่ยในเมืองสำหรับแปลงเวลา→ระยะ (คิดค่าน้ำมัน)

# ── ขั้น 10: Assignment ───────────────────────────────
PCU = {'car':1.0,'motorcycle':0.33,'bus':2.5,'truck_small':1.5,'truck_large':2.5}
# ผู้โดยสาร/คัน (author-defined): แปลง person-trips -> PCU รายโหมด
OCC = {'car':1.5,'motorcycle':1.2,'bus':40.0}
# attraction พิเศษ (author-defined, หน่วย base-trips เทียบ A_pax): สนามบิน/ท่าเรือ
SPECIAL_ATTR = {'ตำบลราชาเทวะ': 150000.0,   # สุวรรณภูมิ
                'แขวงสนามบิน': 80000.0,      # ดอนเมือง
                'แขวงคลองเตย': 30000.0}      # ท่าเรือคลองเตย
BPR_ALPHA, BPR_BETA = 0.15, 4.0
K_FACTOR = 0.09              # peak-hour/daily (เดียวกับประเทศ; จดข้อจำกัด peak spreading)
ROAD_EQ_ITER = int(os.environ.get("BMR_ROAD_EQ_ITER", "24"))
ROAD_EQ_GAP = 0.02            # relative generalized-cost gap
EQ_ITER = 8                  # MSA iterations (ตาม 14 ของ 02)
N_WORKERS = 4                # passign pool — ลดจาก 6 เพื่อเหลือ CPU/RAM ให้งานอื่น
                             # (เครื่อง 12 threads / RAM 7.7GB; รันที่ BelowNormal priority)

# สัดส่วน PCU ถนนต่อทริป (จากประเทศ — ใช้แปลง demand pax→PCU; ปรับขั้น 11)
FAC_PAX_ROAD = 0.9789
FAC_FRG_ROAD = 1.7596
# ตัวคูณ external demand (สอบเทียบขั้น 11; ชดเชย under-calibration ของโมเดลประเทศ
# ที่ k=1.49 — clip ไว้ [1,3] กัน overfit)
EXT_SCALE_PAX = 1.0
EXT_SCALE_FRG = 1.0

# ── ขั้น 11: Calibration ──────────────────────────────
AADT_YEAR = 2569             # ใช้ aadt_current.csv (ประมาณการ 2569) ของ 02
GEH_TARGET = 5.0
GEH_PASS_PCT = 0.85
SNAP_TOL_M = 1000.0          # snap สถานี AADT เข้า link
