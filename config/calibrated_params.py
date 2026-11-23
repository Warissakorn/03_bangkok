# -*- coding: utf-8 -*-
"""ค่า calibrated ของ BMR (สร้างโดย 11_calibrate.py)
beta: grid search vs AADT 111 สถานีใน BMR (R2 หลัง k-scale รายสตรีม)
rate/FF: least-squares k -> 1 ; ASC: iterative fit เข้าเป้า mode share BMR
(เป้า mode share เป็น author-defined จากรายงาน สนข./OTP — ดู DATA_SOURCES)"""
GRAVITY_BETA_PAX = 0.0100
GRAVITY_BETA_FRG = 0.0500
TRIP_RATE_PAX = 0.475200   # 0.0792 x k_int_pax 6.0000
FREIGHT_FACTOR = 0.170900  # k_int_frg/k_int_pax = 1.0000
EXT_SCALE_PAX = 1.5775   # ชดเชย under-calibration โมเดลประเทศ (clip 1-3)
EXT_SCALE_FRG = 1.0000
ASC = {'car': 0, 'motorcycle': 25.21, 'bus': 20.18, 'rail_transit': -35.84, 'truck': 0}
