"""First-run questions (scripts/intake.py) on a synthetic sheet drawn in a style the built-in
reader doesn't know ('TOP OF CASTING 108.40', 'FL N = 103.10', 'FL OUT S = 102.95').
Checks: it asks, the answers make the set readable, and a WRONG answer is caught.
Run: python tests/test_intake.py"""
import os, sys, json, tempfile
import pymupdf
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
import callouts as C, intake as I

fails = []
def check(name, cond):
    print(('PASS ' if cond else 'FAIL ') + name)
    if not cond: fails.append(name)

tmp = tempfile.mkdtemp()
pdf = os.path.join(tmp, 'style.pdf')
doc = pymupdf.open(); p = doc.new_page(width=1224, height=792); y = 80
for name, rim, a, b in [('STMH-1', '108.40', '103.10', '102.95'), ('STMH-2', '107.90', '102.40', '102.25'),
                        ('STMH-1', '108.40', '103.10', '102.95'), ('STMH-3', '107.10', '101.80', '101.62')]:
    p.insert_text((100, y), f'{name}\nTOP OF CASTING {rim}\nFL N = {a}\nFL OUT S = {b}', fontsize=9); y += 120
doc.save(pdf)

C.load_profile(None); C.EXTRA_INV[:] = []; C.EXTRA_RIM[:] = []
_, sl, _ = C.read(pdf)
check('without a profile nothing is read (unknown style)', len(sl) == 0)

qs = I.scan(pdf)
tpls = {q['template'] for q in qs}
check('asks about all three unknown formats', {'TOP OF CASTING {EL}', 'FL {DIR} = {EL}', 'FL OUT {DIR} = {EL}'} <= tpls)
check('at most 5 questions', len(qs) <= 5)

ans = {q['id']: {'TOP OF CASTING {EL}': 'rim', 'FL {DIR} = {EL}': 'invert', 'FL OUT {DIR} = {EL}': 'invert'}[q['template']] for q in qs}
prof = I.answer(qs, ans); pf = os.path.join(tmp, 'p.json'); json.dump(prof, open(pf, 'w'))
s, pp, iss = C.run(pdf, os.path.join(tmp, 'o'), profile=pf)
m = {x['name']: x for x in s}
check('3 structures read with the profile', len(s) == 3)
check('STMH-1 rim green (printed twice, agrees)', m['STMH-1']['fields']['rim']['conf'] == 'HIGH' and m['STMH-1']['fields']['rim']['value'] == '108.40')
check('STMH-1 OUT invert read with direction S', any(iv['io'] == 'OUT' and iv['dir'] == 'S' and iv['value'] == '102.95' for iv in m['STMH-1']['inverts']))
check('STMH-2 printed once -> not green', m['STMH-2']['fields']['rim']['conf'] != 'HIGH')

bad = {q['id']: {'TOP OF CASTING {EL}': 'invert', 'FL {DIR} = {EL}': 'rim', 'FL OUT {DIR} = {EL}': 'invert'}[q['template']] for q in qs}
bf = os.path.join(tmp, 'b.json'); json.dump(I.answer(qs, bad), open(bf, 'w'))
_, _, iss2 = C.run(pdf, os.path.join(tmp, 'o2'), profile=bf)
check('wrong answer (rim<->invert) is flagged HIGH "Invert above rim"', sum(1 for i in iss2 if i['kind'] == 'Invert above rim') >= 3)

C.load_profile(None)
print('\nRESULT:', 'FAIL ' + str(fails) if fails else 'PASS')
