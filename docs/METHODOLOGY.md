# ระเบียบวิธี — โมเดลขนส่ง BMR (03_bangkok)

Subarea 4-step model ของกรุงเทพฯ-ปริมณฑล 6 จังหวัด ต่อยอดจากโมเดลประเทศ
(ตามแนวทาง `02/docs/FORECASTING_GUIDE.md` §4) — โซน 431 (แขวง 180 + ตำบล 251) +
สถานี external 74 จุดที่ cordon

## 0. โครงข่าย

**ถนน** (script 01, 03, 03_road_controls): OSM unclassified ขึ้นไป และเพิ่มถนนท้องถิ่นได้
ด้วย `--include-local-roads` กราฟแบ่งช่วงถนนที่จุดร่วมตามระดับทาง และเก็บทิศทางเดินรถ
รวมถึงทิศย้อนแนวพิกัด การหาเส้นทางเลือกช่วงที่ต้นทุนต่ำสุดเมื่อมีถนนเชื่อมโหนดคู่เดียวกัน
ข้อจำกัดการเลี้ยวที่จับคู่ได้ใช้สถานะของช่วงถนนก่อนหน้า รวมถึงลำดับช่วงถนนผ่านแยกแบบ via-way

**ค่าผ่านทางและความแออัด** รวมกันเป็นต้นทุนเทียบเท่านาที
```
toll_minutes = (toll_THB / VOT_GEN) × edge_distance / facility_distance
link_cost = free_flow_time × (1 + alpha × (volume / capacity)^beta) + toll_minutes
```
เวลารอสัญญาณไฟคงที่เป็นต้นทุนเพิ่มของทิศทางที่จับคู่ได้เมื่อกำหนด
`ROAD_SIGNAL_DELAY_SECONDS` ค่าตั้งต้นเป็นศูนย์จนมีข้อมูลประกอบ

**รถไฟฟ้า** (script 04, `lib/transit_graph.py`): 10 สายจาก OSM route relations
(กรองชนิด route ต่อโหมด กันรถรางประวัติศาสตร์/SRT intercity) — track graph ต่อสาย
ใช้ทุก vertex บนกริด 25 ม. (merge รางขาไป-กลับที่ห่าง 10-20 ม.) ivt ระหว่างสถานี =
dijkstra บนรางจริง (รองรับ loop สายสีน้ำเงิน):
```
node: (track ต่อสาย) + base ต่อสถานี
edge ราง        cost = km × (60/ความเร็ว + fare_per_km/VOT)
edge ขึ้น-ลง    cost = (headway/2 + transfer_penalty + fare_base/VOT)/2 ต่อฝั่ง
                (ใช้สายหนึ่งครั้ง = จ่ายเต็ม 1 ชุดพอดี; เปลี่ยนสาย = ค่าเฉลี่ยของ 2 สาย)
edge เดินเชื่อมสถานี <=300 ม.  cost = ระยะ×detour/ความเร็วเดิน
```
connector โซน→สถานี: 3 สถานีใกล้สุด, เดิน 4.5 กม./ชม. (≤1.5 กม.) ไม่งั้น feeder
15 กม./ชม., เพดาน 8 กม.

## 1. External demand (script 05, `lib/cordon.py`)

Reproduce demand ประเทศเป๊ะ (tripgen อำเภอ 928 → scale calibrated → gravity →
7 components → ×K) แล้วรัน **MSA 8 รอบแบบเดียวกับ script 14 ของ 02** — ทุกรอบ trace
เส้นทางข้าม cordon ด้วย predecessor tree + pointer doubling:
```
first_out[d] = สถานีออกแรกบนเส้นทาง (ใช้กับ I-E)
last_in[d]   = สถานีเข้าสุดท้าย (E-I) ; first_in+last_out (E-E ผ่าน)
```
MSA = ค่าเฉลี่ยของ AON ทุกรอบ → เมทริกซ์ external = ค่าเฉลี่ย trace 8 รอบ →
สอดคล้องกับ flow ลู่เข้าบน cordon edge (ตรวจ ±5% ต่อสถานี)
I-I ของประเทศถูก**ทิ้ง** (แทนด้วยโมเดล BMR); ระดับอำเภอ→โซนแตกตามสัดส่วน P/A;
terminal (สนามบิน/ท่าเรือ) → โซนที่จุดตก

## 2. Trip Generation (script 06)

Convention ฐานเดียวกับ 02 (RATE=2.0, FF=0.10 แล้ว scale ด้วยค่า calibrated):
```
P_pax = pop × 2.0
A_pax = (ΣP−ΣB) × (0.7 pop_share + 0.3 school_share) + B_พิเศษ
P_frg = 0.10ΣP × (0.8 ind_share + 0.2 pop_share) ; A_frg = (0.5, 0.5)
```
หัก external margin กันนับซ้ำ (ขั้น 08): `P_int = max(P×s − IE_PCU/FAC_PAX_ROAD, 0)`

## 3. Distribution (script 08)

Doubly-constrained gravity, `f = exp(−β·cost_นาที)` — β เมืองสอบเทียบใน grid
0.02-0.15 (ค่าประเทศ 0.025 เป็น intercity ใช้ไม่ได้); intrazonal cost = 0.5×เพื่อนบ้านใกล้สุด

## 4. Mode Choice (script 09)

MNL: car / motorcycle (IVT≤90 นาที) / bus (IVT×1.15 + รอ 10) / **rail_transit**
```
GC_rail(i,j) = ASC + min เหนือคู่สถานี [access_i + GC_transit(a,b) + egress_j]
P_m = exp(−θ·GC_m)/Σ ; 2-segment VOT (ทั่วไป 180 + ธุรกิจ 600 บาท/ชม. mix 88/12)
```
external matrices เป็น PCU คงที่ ข้าม distribution/mode choice (มาตรฐาน subarea)

## 5. Assignment (script 10/12)

Frank–Wolfe ลงปริมาณรวมสี่องค์ประกอบ ได้แก่ d2d_pax (car/mc/bus → PCU ด้วย OCC),
d2d_frg (×FAC_FRG_ROAD), ext_pax และ ext_frg ใช้ peak = รายวัน×K(0.09)
และ BPR α=0.15 β=4 กับเวลาเดินทาง ขณะที่ค่าผ่านทางและเวลารอคงที่
แต่ละรอบหาเส้นทางต้นทุนต่ำสุดและหา step size จากการเปลี่ยนต้นทุนรวม เป้าตั้งต้นของ
relative cost gap คือ 2% โดยจำกัดที่ 24 รอบตรวจ ผลรวมองค์ประกอบเท่ากับปริมาณรวม
รถไฟฟ้า: AON `rail_od` บน transit graph → โหลดต่อช่วง + boardings ต่อสาย

## 6. Calibration (script 11)

- **β grid** (pax 7 × frg 3) — AON ครั้งเดียว 12 demands (linearity) เทียบ AADT
  ในเขต BMR → เลือกด้วย R² หลัง k-scale รายสตรีม
- **k-scale**: `k = Σ(m·o)/Σ(m²)` แยก pax/frg → `TRIP_RATE ×= k_pax`,
  `FF ×= k_frg/k_pax`
- **ASC fit**: `ASC_m += (1/θ) ln(share_model/share_target)` ซ้ำ ≤6 รอบ (car = ฐาน)
- ตรวจ boardings รายสายกับเป้าเผยแพร่ (±25%) ใน T2b

## 7. มิติเวลา — 8 ช่วงเร่งด่วน (script 14)

4 กลุ่มวัน (ต้นสัปดาห์ จ-อ / กลางสัปดาห์ พ-พฤ / ปลายสัปดาห์ ศ / วันหยุด ส-อา) × เช้า/เย็น
```
D_period = day_factor × (s_out × D + s_ret × Dᵀ)     (รายชั่วโมง PCU)
```
- ทิศทาง: เช้า s_out (บ้าน→กิจกรรม) หนัก, เย็นสลับผ่าน transpose;
  external มีทิศในตัว (I-E=ออก, E-I=เข้า) → เช้า E-I หนัก, เย็น I-E หนัก,
  ศุกร์เย็น I-E สูงสุด (ออกต่างจังหวัด)
- ไม่ใช้ K_FACTOR — demand เป็นรายชั่วโมงตรง, Frank–Wolfe + BPR ต่อช่วง (ความแออัด
  เช้า-เย็นคนละทิศจริง), รถไฟฟ้าโหลดราย period ด้วยสัดส่วนเดียวกัน
- **factor ทั้งหมดใน `config/time_periods.csv` เป็น author-defined** (ไม่มีข้อมูลนับ
  รายชั่วโมง/รายวันสำหรับประมาณ factor โดยตรง; AADT เป็นค่าเฉลี่ยรายปี) — mode split คงที่จากรายวัน
- ตรวจ: additivity ต่อช่วง, Σ(day_factor ถ่วงจำนวนวัน)/7 ≈ 1.003

## 8. เกณฑ์ตรวจรับ

additivity ≤0.01% · ทางด่วน/มอเตอร์เวย์ flow > 0 · cordon สอดคล้อง ±5% ·
GEH<5 ≥85% (เป้าทางการ — รายงานตามจริง) · boardings ±25% · mode share ±0.5 จุด
