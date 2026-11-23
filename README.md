# 03_bangkok — แบบจำลองขนส่งกรุงเทพฯ-ปริมณฑล (BMR)

Subarea multimodal 4-step model ของ BMR 6 จังหวัด พัฒนาต่อยอดจากโมเดลประเทศ
(`../02_thailand_transport`) — โซนละเอียดระดับ**แขวง/ตำบล 431 โซน** + **รถไฟฟ้า 10 สาย**
+ **ทางด่วนคิดค่าผ่านทาง** + external demand สกัดจาก OD ประเทศแบบ cordon (74 สถานี)

เปิดแผนที่: `bangkok_transport.qgz` (สร้างด้วย `scripts/build_project.py`)

## Pipeline (รันผ่าน `scripts\qpy.bat` ทีละตัว หรือ `scripts\chain_run.bat` สำหรับ 06→12)

| # | สคริปต์ | ทำอะไร | log |
|---|---|---|---|
| 01 | 01_extract_osm.py | สกัดถนน/แขวง/รถไฟฟ้า/สถานีจาก pbf ของ 02 | _01.log |
| 02 | 02_zones.py | TAZ 431 (แขวง 180 + ตำบล 251) + centroid ถ่วงประชากร | _02.log |
| 03 | 03_network.py | โครงข่ายถนน + ค่าผ่านทางเป็น generalized cost | _03.log |
| 04 | 04_transit_network.py | กราฟรถไฟฟ้า 10 สาย + connector | _04.log |
| 05 | 05_external_stations.py | **cordon extraction จากโมเดลประเทศ (~2-3 ชม.)** | _05.log |
| 06 | 06_trip_generation.py | P/A 431 โซน + แตก external ลงโซน | _06.log |
| 07 | 07_od_cost.py | เมทริกซ์เวลาถนน 431+74 | _07.log |
| 08 | 08_distribution.py | gravity I-I | _08.log |
| 09 | 09_mode_choice.py | MNL 4 โหมด (รวม rail_transit) | _09.log |
| 10 | 10_assignment.py | MSA 4 components + โหลดรถไฟฟ้า + validation | _10.log |
| 11 | 11_calibrate.py | β grid + k-scale + ASC fit → calibrated_params.py | _11.log |
| 08-09 | (รันซ้ำ) | ด้วยค่า calibrated | |
| 12 | 12_final_assignment.py | final run + validation | _12.log |
| 13 | 13_report_outputs.py | T1-T6 + F1-F6 → output/report/ | _13.log |
| — | build_project.py | ประกอบ bangkok_transport.qgz | _build.log |

## เอกสาร

- `docs/METHODOLOGY.md` — สมการ/กลไกทุกขั้น (track graph, cordon trace, toll GC)
- `docs/DATA_SOURCES.md` — ที่มาข้อมูล + ตาราง author-defined ทั้งหมด
- `docs/LIMITATIONS.md` — ข้อจำกัดตรงไปตรงมา + แนวทางแก้
- `docs/CALIBRATION.md` — ผลสอบเทียบ (สร้างหลัง final run)

## หลักออกแบบที่สืบทอดจาก 02

- engine `scripts/lib/transport_graph.py`, `lib/passign.py` = **copy แช่แข็ง** จาก 02
  (ส่วนขยายใหม่อยู่ `lib/transit_graph.py`, `lib/cordon.py`)
- ทุกสคริปต์เขียน log + success marker ก่อน exitQgis (teardown segfault ไม่กระทบผล)
- additivity: Σ flow components = total เป๊ะ (≤0.01%) — ใช้ตรวจทุก assignment

## ทดลองปรับแรงดึงดูดเที่ยวผู้โดยสารด้วย OSM POI

ขั้นทดลองนี้ประยุกต์การสกัดและจัดหมวด POI จากงานของ Notelaers และคณะ (2024) โดยนับสถานที่สี่กลุ่ม ได้แก่ ที่ทำงาน ค้าปลีก สุขภาพ และการศึกษา สำหรับโซนจากขั้น 02 วัตถุ OSM แบบพื้นที่ใช้จุดภายในพื้นที่ และตัดจุดที่อยู่ในพื้นที่ของสถานที่ชื่อและหมวดเดียวกัน [บทความ](https://doi.org/10.1007/s44290-024-00020-y)

1. เตรียมสำเนาโครงการสองชุดสำหรับผลฐานและผลทดลอง พร้อมข้อมูลเดิมจากขั้น 01–05 และ 07 ตั้งค่า `P02` ให้ทั้งสองชุดใช้ไฟล์ AADT เดียวกัน
2. ในชุดทดลอง สกัด POI เมื่อมี `taz_bmr.gpkg` แล้ว ใช้ PBF ปีฐานเดียวกับโครงข่ายเมื่อหาได้ ระบุไฟล์ด้วย `--pbf` หรือใช้ไฟล์ปริยายภายใต้ `P02`

   ```bat
   call scripts\qpy.bat scripts\01_poi_attraction.py --pbf "D:\data\thailand-latest.osm.pbf"
   ```

3. ใน Command Prompt ของชุดทดลอง ตั้งค่าด้านล่าง ชุดฐานใช้ `set "BMR_POI_CSV="`

   ```bat
   set "BMR_POI_CSV=%CD%\data\landuse\poi_attraction_bmr.csv"
   set "BMR_POI_SHARE=0.30"
   ```

   ค่า 0.30 เป็นสมมติฐานทดลอง โค้ดกระจายแรงดึงดูดส่วนทั่วไป 30% ตามสัดส่วน POI รายโซน โดยให้น้ำหนักรวมเท่ากันในแต่ละหมวดที่มีข้อมูล แล้วคงยอด `A_pax` รวมและค่าเสริมของจุดดึงดูดพิเศษไว้ การกระจายเที่ยวภายนอกยังใช้สัดส่วนฝั่งฐาน ควรตรวจความครบถ้วนของ POI และประมาณน้ำหนักใหม่เมื่อมีข้อมูล OD ท้องถิ่น

4. ในแต่ละชุด รัน `06 → 08 → 09 → 12 → 13` ผ่าน `qpy.bat` โดยใช้พารามิเตอร์เดิมและตรวจ marker สำเร็จใน log ของแต่ละขั้น ไฟล์ `zone_tripgen.csv` แสดงค่า `A_pax` ที่ใช้จริง
5. เทียบผลทั้งสองชุดบนสถานี AADT ที่ตรงกันด้วยคำสั่งด้านล่าง สคริปต์ใช้ PCU/วันโดยไม่ปรับตัวคูณผลโมเดลหลังรัน เมื่อมีจุดนับอิสระ ให้ใช้จุดเหล่านั้นตรวจผลเพิ่มเติม

   ```bat
   python scripts\compare_poi_assignment.py "D:\baseline\model\5_calibration\scatter_bmr.csv" "D:\poi\model\5_calibration\scatter_bmr.csv"
   ```
