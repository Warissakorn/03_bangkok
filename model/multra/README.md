# แบบจำลองถนนกรุงเทพฯ–ปริมณฑลใน MULTRA

`bangkok-midweek-0700.traffic.json.gz` เป็นโครงการ MULTRA Macro สำหรับวันพุธ–พฤหัสบดี เวลา 07:00–07:15 สร้างจากโครงข่ายและ OD ที่ commit `5f531374ab0c2167c5ddef420f0620a8804c98d2` ของ 03_bangkok รุ่น MULTRA ที่ใช้คือ `78ed481ea3ca22b48d702dac369989252edb2b7b`

แตกไฟล์ก่อนเปิดใน MULTRA Desktop หรือรันจากโฟลเดอร์โครงการด้วย MULTRA CLI

```sh
gzip -dc model/multra/bangkok-midweek-0700.traffic.json.gz > bangkok-midweek-0700.traffic.json
multra-cli --project bangkok-midweek-0700.traffic.json \
  --macro matrix:midweek_0700 --csv bangkok-midweek-0700.csv \
  > bangkok-midweek-0700.json
```

## สร้างโครงการสำหรับช่วงอื่น

ใช้ Python ของ QGIS ที่มี SciPy และระบุพาธไปยังโฟลเดอร์ต้นฉบับหรือโฟลเดอร์ที่แตกจากชุดโปรแกรม MULTRA ซึ่งมี `data/vehicle-types/car.json`

```sh
QT_QPA_PLATFORM=offscreen /usr/bin/python3 scripts/15_multra_road.py \
  ../multra friday_1715 friday-1715.traffic.json
```

บน Windows ใช้ `scripts\qpy.bat scripts\15_multra_road.py ..\multra friday_1715 friday-1715.traffic.json` ระบุรหัสกลุ่ม `earlyweek`, `midweek`, `friday` หรือ `holiday` ตามด้วย `_HHMM` ที่นาที 00, 15, 30 หรือ 45 แล้วใช้รหัสเดียวกันหลัง `matrix:` ในคำสั่ง Macro

## ข้อมูลและการตีความ

- ใช้ topology และทิศทางจากกราฟถนนเดิม พิกัด UTM 47N (EPSG:32647) ความเร็วและความจุจากกราฟของขั้นที่ 14 รหัส `road-N-f` และ `road-N-r` ระบุลำดับ edge แบบเริ่มที่ 0 และทิศตามแนวเส้นหรือย้อนแนวเส้น
- ความต้องการเดินทางใช้ชุด OD ถนนเดิม รวมผู้โดยสาร สินค้า และการเดินทางข้ามขอบเขต แปลงเป็น PCU ต่อ 15 นาที จุดเชื่อม OD รวมตามโหนดที่ผูกไว้ใน `ties.csv` ตัดการเดินทางภายในโหนดเดียวกันออก สำหรับ 07:00–07:15 ส่งออก OD ที่เชื่อมถึงกัน 168,740.510 PCU และตัด OD ที่ไม่มีเส้นทาง 777.232 PCU
- แต่ละทิศทางของถนนแสดงด้วยหนึ่งช่องจราจรสมมูลโดยใช้ค่าความจุของ edge ต้นทางสำหรับแต่ละทิศที่เปิดให้รถวิ่ง รถสมมูลหนึ่งคันแทนหนึ่ง PCU ในผลรวม Macro เส้น `node-*` เป็นจุดเชื่อม OD สังเคราะห์ ควรกรองออกเมื่อสรุปผลเฉพาะถนนจริง
- ใช้ Frank–Wolfe และ BPR ของ MULTRA ผลเป็นอัตรา PCU/ชั่วโมง ให้หารด้วย 4 เพื่อได้ PCU ต่อช่วง 15 นาที แบบจำลองเป็นการจัดสรรแบบสถิตและยังไม่ได้สอบเทียบกับข้อมูลภาคสนามใน MULTRA ไม่มีรายละเอียดสัญญาณไฟ ช่องเลี้ยว หรือข้อห้ามเลี้ยวรายทางแยก ความหน่วงเฉพาะแยกและคิวสะสมข้ามช่วงอยู่นอกขอบเขต
