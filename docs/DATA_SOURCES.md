# แหล่งข้อมูล — โมเดลขนส่ง BMR (03_bangkok)

โมเดลนี้เป็น **subarea model** ที่พัฒนาต่อยอดจากโมเดลประเทศ (`02_thailand_transport`)
ข้อมูลดิบส่วนใหญ่อ่านจากโปรเจ็ค 02 **แบบ read-only** — ไม่ดาวน์โหลดซ้ำ

## 1. ข้อมูลจากโปรเจ็ค 02 (อ่านอย่างเดียว)

| ข้อมูล | ไฟล์ (ใน 02) | ใช้ทำ |
|---|---|---|
| OSM Thailand (Geofabrik) | `data/raw/thailand-latest.osm.pbf` (309MB) | ถนน/แขวง/รถไฟฟ้า/สถานี (สกัดใหม่ด้วย `config/osmconf.ini` ของ 03 ที่เพิ่ม `toll`, route relations) |
| WorldPop 2020 constrained 100m | `data/raw/tha_pop_2020_100m.tif` | ประชากรต่อโซน + centroid ถ่วงน้ำหนัก |
| GADM v4.1 | `data/boundaries/gadm41_THA.gpkg` | ADM_1 (ขอบเขต BMR/cordon), ADM_2 (district_id), ADM_3 (ตำบลปริมณฑล 251) |
| โครงข่ายประเทศ | `data/network/network_clean.gpkg` | กราฟประเทศใน script 05 (cordon extraction) |
| Trip gen อำเภอ 928 | `model/1_trip_generation/district_tripgen.csv` | reproduce demand ประเทศ |
| พารามิเตอร์ calibrated ประเทศ | `config/calibrated_params.py` | seed ทุกค่า + FAC/SHARE ในการสร้าง 7 components |
| AADT กปถ./ทล. ประมาณการ 2569 | `data/calibration/aadt_current.csv` + `model/5_calibration/aadt_points.gpkg` | สอบเทียบ (เฉพาะสถานีที่อยู่ใน BMR) |
| Landuse (OSM) | `data/landuse/{schools_poly,schools_pts,industrial}.gpkg` | attraction (clip เป็น BMR) |

## 2. ข้อมูลที่สกัดใหม่จาก OSM pbf (script 01)

| ชั้นข้อมูล | เงื่อนไข | จำนวน (2026-07-09) |
|---|---|---|
| `roads_bmr_4326.gpkg` | highway = motorway…unclassified/road/living_street (ไม่รวม residential), bbox 99.73,13.32,101.06,14.37 | 50,304 |
| `khwaeng_raw.gpkg` | boundary=administrative, admin_level=8, bbox กทม. | 288 (แขวงจริง 180) |
| `rail_lines_raw.gpkg` | railway ∈ rail/subway/monorail/light_rail (ตัด yard/siding/spur) | 1,131 |
| `rail_routes_raw.gpkg` | type=route, route ∈ subway/monorail/light_rail/train/railway | 59 relations |
| `rail_stations_raw.gpkg` | railway ∈ station/halt | 305 |

**ข้อสังเกตแขวง:** GADM ไม่มีแขวงของ กทม. (ADM_3 = 50 เขตซ้ำ) — ใช้ OSM admin_level=8
แทน (**แขวงชื่อซ้ำคนละเขตมีจริง**: บางมด×2, บางจาก×2 — dedup ด้วย (ชื่อ, เขต))

## 3. ตาราง author-defined (ผู้สร้างโมเดลกำหนดจากข้อมูลเผยแพร่ — ไม่มีแหล่ง machine-readable)

| ไฟล์ | เนื้อหา | ที่มา/ความไม่แน่นอน |
|---|---|---|
| `config/transit_lines.csv` | 10 สาย: ความเร็ว, headway ชั่วโมงเร่งด่วน, ค่าโดยสาร (ฐาน/ต่อกม./เพดาน) | ตารางเดินรถ+ประกาศค่าโดยสารผู้ให้บริการ (BTSC/BEM/MRTA/SRTET/NBM/EBM/KT) ณ ~2567-2568; ค่าโดยสารกำหนดเป็นเชิงเส้นต่อ กม. (เพดานไม่ใช้ตอน routing) |
| `config/tolls.csv` | ค่าผ่านทาง 9 สายทาง (รถ 4 ล้อ) | ประกาศ กทพ./ทล.; ระบบเก็บตามระยะ (บูรพาวิถี/M7/M9) ใช้ค่าเฉลี่ย; M9 ตะวันออกไม่ match pattern แต่ถูกคิดผ่าน tag `toll=yes` ที่อัตราเฉลี่ย 0.237 นาที/กม. (~ใกล้อัตราจริง) |
| `config/rail_ridership_targets.csv` | ผู้โดยสารรายวัน 8 กลุ่มสาย | ตัวเลขเผยแพร่ผู้ให้บริการ/ข่าว ~2567 — ความไม่แน่นอนสูง (±10-20%) |
| `data/calibration/bmr_mode_share_targets.csv` | mode share BMR 4 โหมด | ประมาณจากรายงานสำรวจการเดินทาง สนข./OTP — **ไม่มีฉบับ machine-readable ใน repo** |
| `model_params.py: OCC` | ผู้โดยสาร/คัน (car 1.5, mc 1.2, bus 40) | ค่าแนวปฏิบัติ |
| `model_params.py: SPECIAL_ATTR` | attraction เพิ่ม สุวรรณภูมิ/ดอนเมือง/คลองเตย | ชดเชย access-trip ของโหมดอากาศ/เรือ ที่ถูกตัดจาก I-I ของโมเดลประเทศ |
| `config/time_periods.csv` | profile 8 ช่วงเร่งด่วน (day_factor, สัดส่วนชั่วโมงเร่งด่วน out/ret, external) | รูปแบบจราจรเมืองทั่วไป (เช้า ~9%, เย็น ~10-11%, ศุกร์เย็นหนักสุด, วันหยุดแบน) — **ไม่มีข้อมูลนับรายชั่วโมงใน repo**; DOH มีรายงานรายชั่วโมงเผยแพร่บางสถานีถ้าต้องการยกระดับ |

## 4. ระบบพิกัด / ปีฐาน

- คำนวณทั้งหมดใน **EPSG:32647** (WGS84 / UTM 47N); ข้อมูลดิบ EPSG:4326
- ปีฐานสอบเทียบ = **2569** (ตาม AADT ประมาณการของ 02); ประชากร WorldPop 2020,
  ค่าโดยสาร/headway ~2567-2568 — ความเหลื่อมเวลาเป็นข้อจำกัดที่จดไว้ใน LIMITATIONS.md
- ประชากร BMR จาก WorldPop = **21.6 ล้าน** สูงกว่าทะเบียนราษฎร์ (~11 ล้าน) และประมาณการ
  ประชากรจริง (~15-17 ล้าน) — สเกลสุดท้ายถูกดูดซับโดย k-calibration ของ TRIP_RATE
