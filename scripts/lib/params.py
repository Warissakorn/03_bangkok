# -*- coding: utf-8 -*-
"""params — โหลด model_params + override ด้วย calibrated_params (ถ้ามี จากขั้น 11)"""

def load():
    import model_params as mp
    try:
        import calibrated_params as cp
        for k in dir(cp):
            if not k.startswith('_'):
                setattr(mp, k, getattr(cp, k))
        mp.CALIBRATED = True
    except ImportError:
        mp.CALIBRATED = False
    return mp
