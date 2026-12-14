"""First run on a new firm's drawings: find level callouts the reader can't parse yet, ask the user
how to read them (a few questions, each with a real example from the drawing), and save the
answers as a style profile that callouts.py loads with --profile.

Answers only teach the reader WHERE a level is written. Whether a value turns green is still
decided by the two-witness check, so a wrong answer can add blanks or ambers, never a false green.

    python scripts/intake.py scan   PLANS.pdf  questions.json        # writes up to 5 questions
    python scripts/intake.py answer questions.json answers.json style.json
    python scripts/intake.py check  PLANS.pdf  style.json             # read-back of 3 structures to confirm
    python scripts/callouts.py PLANS.pdf OUTDIR --profile style.json

answers.json: {"q1": "invert", "q2": "rim", "q3": "skip", ...}
  invert      - an invert level (IN/OUT and direction read from the line if written there)
  invert-in   - an invert, always the incoming pipe
  invert-out  - an invert, always the outgoing pipe
  rim         - rim / top / grate level
  skip        - not a level we need
"""
import json, os, re, sys, collections
import pymupdf
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import callouts as C  # noqa: E402

NUM = re.compile(r'-?\d{1,5}\.\d{1,3}')
DIA = re.compile(r'\d{1,3}\s*(?:"|”|IN\b)', re.I)
DIRW = r'(?:NE|NW|SE|SW|N|S|E|W)'
NOISE = re.compile(r'\bSTA\b|\+\d\d|%|\bLF\b|\bL\.F\.|SLOPE|SCALE|DATE|SHEET|NO\.|@', re.I)
LEVEL_WORDS = re.compile(r'\bI\.?E\.?\b|INV|RIM|TOP|CASTING|COVER|GRATE|T\.?C\b|FL\b|FLOW ?LINE|ELEV|EL\b|=', re.I)


def template(line):
    """'IE=104.52'' -> 'IE={EL}'  ;  '12" PVC IE (N) 104.52' -> '{DIA} PVC IE ({DIR}) {EL}'"""
    t = re.sub(r"\s*(?:'|FT\.?)\s*$", '', line.strip(), flags=re.I)
    t = NUM.sub('{EL}', t, count=1)
    t = DIA.sub('{DIA}', t, count=1)
    t = re.sub(r'\(\s*' + DIRW + r'\s*\)', '({DIR})', t)
    t = re.sub(r'(?<=\s)' + DIRW + r'(?=\s*[=:]|\s*$)', '{DIR}', t)
    return re.sub(r'\s+', ' ', t)


def to_regex(tpl, io=None):
    """template -> anchored regex with the named groups callouts.read() expects"""
    parts = re.split(r'(\{EL\}|\{DIA\}|\{DIR\})', tpl)
    rx = ''
    for p in parts:
        if p == '{EL}': rx += r'(?P<el>-?\d{1,5}\.\d{1,3})'
        elif p == '{DIA}': rx += r'(?P<dia>\d{1,3})\s*(?:"|”|IN\b)'
        elif p == '{DIR}': rx += r'(?P<dir>' + DIRW + ')'
        else:
            lit = re.escape(p)
            lit = re.sub(r'\\ ', r'\\s*', lit)
            # IN / OUT written on the line become the io group
            lit = re.sub(r'(?<![A-Za-z])(IN|OUT)(?![A-Za-z])', r'(?P<io>IN|OUT)', lit, count=1) if io is None else lit
            rx += lit
    return '^' + rx + r'\s*$'


def scan(pdf, pages=None, max_q=5):
    doc = pymupdf.open(pdf)
    seen = collections.defaultdict(list)
    for pi, page in enumerate(doc):
        if pages and pi + 1 not in pages: continue
        for b in page.get_text('dict')['blocks']:
            if b.get('type') != 0: continue
            for ln in b['lines']:
                line = ''.join(sp['text'] for sp in ln['spans']).strip()
                if not line or len(line) > 45 or not NUM.search(line): continue
                if C.classify(line)[0] != 'other': continue           # already readable
                if NOISE.search(line) or not LEVEL_WORDS.search(line): continue
                if C.PIPE.search(line) or C.PIPE_NOSLOPE.search(line): continue
                seen[template(line)].append(dict(page=pi + 1, text=line))
    qs = []
    for tpl, ex in sorted(seen.items(), key=lambda kv: -len(kv[1])):
        if len(ex) < 2: continue    # one-off text is not a drafting style
        qs.append(dict(id=f'q{len(qs)+1}', template=tpl, count=len(ex),
                       examples=[e['text'] for e in ex[:3]], pages=sorted({e['page'] for e in ex})[:6],
                       question=f'{len(ex)} lines on this set look like "{ex[0]["text"]}" and I can\'t read them yet. What is the number?',
                       options=['invert', 'invert-in', 'invert-out', 'rim', 'skip']))
        if len(qs) >= max_q: break
    return qs


def answer(questions, answers):
    prof = dict(inv_patterns=[], rim_patterns=[], pipe_patterns=[], answered=[])
    for q in questions:
        a = (answers.get(q['id']) or 'skip').lower()
        prof['answered'].append(dict(example=q['examples'][0], answer=a))
        if a == 'skip': continue
        if a == 'rim':
            prof['rim_patterns'].append(dict(regex=to_regex(q['template']).replace('(?P<io>IN|OUT)', '(?:IN|OUT)'), example=q['examples'][0]))
            continue
        io = {'invert-in': 'IN', 'invert-out': 'OUT'}.get(a)
        rx = to_regex(q['template'], io)
        for e in q['examples']:   # the pattern must read the very examples it was built from
            if not re.match(rx, re.sub(r"\s*(?:'|FT\.?)\s*$", '', e.strip(), flags=re.I), re.I):
                raise SystemExit(f'pattern for {q["id"]} does not read its own example: {e!r}')
        prof['inv_patterns'].append(dict(regex=rx, example=q['examples'][0], fixed_io=io))
    return prof


if __name__ == '__main__':
    a = sys.argv[1:]
    if a and a[0] == 'scan':
        qs = scan(a[1])
        json.dump(qs, open(a[2], 'w', encoding='utf-8'), indent=1)
        if not qs: print('every level callout on this set is already readable - no questions')
        for q in qs: print(f"{q['id']}: {q['question']}  (pages {q['pages']})  -> {q['options']}")
    elif a and a[0] == 'check':
        # read-back: show what the answers make of 3 structures so the user can say 'yes that's right'
        C.load_profile(a[2])
        doc, sl, pl = C.read(a[1])
        for s in sl[:3]:
            print(f"{s['name']} (page {s['page']}): rim {s['rim']}  |  " +
                  '; '.join(f"INV {iv['io'] or '?'} {iv['dir'] or ''} {iv['el']}" for iv in s['inverts']))
        print(f"{len(sl)} structure labels read with this profile.")
    elif a and a[0] == 'answer':
        prof = answer(json.load(open(a[1], encoding='utf-8')), json.load(open(a[2], encoding='utf-8')))
        json.dump(prof, open(a[3], 'w', encoding='utf-8'), indent=1)
        print(f"profile: {len(prof['inv_patterns'])} invert + {len(prof['rim_patterns'])} rim formats -> {a[3]}")
    else:
        print(__doc__)
