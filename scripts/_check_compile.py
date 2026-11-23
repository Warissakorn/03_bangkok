import py_compile, glob, os, sys
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = []
files = glob.glob('scripts/*.py') + glob.glob('scripts/lib/*.py')
for f in files:
    try:
        py_compile.compile(f, doraise=True)
    except Exception as e:
        bad.append((f, str(e)))
for f, e in bad:
    print('FAIL', f, e)
print('COMPILE', 'OK' if not bad else 'BAD', len(files))
