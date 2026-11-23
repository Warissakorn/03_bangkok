# -*- coding: utf-8 -*-
"""12_final_assignment — รัน assignment ด้วยค่า calibrated (wrapper ของ 10)
ต้องรันหลัง 11 + rerun 08/09 (chain_run.bat จัดลำดับให้) — 10 ตรวจพบ
config/calibrated_params.py อัตโนมัติ ; validation อยู่ใน run() ของ 10 แล้ว
log -> output/_12.log
"""
import os, sys, traceback, importlib.util
P03 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(P03, 'scripts'))
sys.path.insert(0, os.path.join(P03, 'config'))

if __name__ == '__main__':
    import multiprocessing as _mpmain
    _mpmain.freeze_support()
    spec = importlib.util.spec_from_file_location(
        'assign10', os.path.join(P03, 'scripts', '10_assignment.py'))
    m10 = importlib.util.module_from_spec(spec)
    sys.modules['assign10'] = m10
    spec.loader.exec_module(m10)      # __name__ != '__main__' -> ไม่รันเอง
    m10.LOG = open(os.path.join(P03, 'output', '_12.log'), 'w', encoding='utf-8')
    try:
        m10.run('final')
    except Exception:
        m10.log('ERR', traceback.format_exc())
        raise
    finally:
        m10.LOG.close()
