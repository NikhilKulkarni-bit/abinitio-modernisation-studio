"""Migration knowledge base: curated articles + articles generated from the conversion library."""
import math
import os
import re
from collections import Counter

KB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'kb')


def _generated():
    from .convert import APPROACHES, COMPONENT_MAP, MODES, TARGETS
    from .xfr import FUNCS
    L = ['# Component mapping library', '', 'How each Ab Initio component is converted. Status: converted = generated automatically, '
         'pass-through = not needed in Spark, partial = generated but needs review, removed = dropped.', '',
         '| Ab Initio component | Spark / target construct | status |', '|---|---|---|']
    L += [f'| {k} | {v[0]} | {v[1]} |' for k, v in sorted(COMPONENT_MAP.items())]
    L += ['', 'Any other component type is reported as **unconverted** with the reason; nothing is guessed.']
    comp = '\n'.join(L)
    F = ['# DML function mapping (XFR -> Spark SQL)', '', 'Ab Initio DML functions translated automatically inside transforms.', '',
         '| Ab Initio function | Spark SQL |', '|---|---|']
    for k in sorted(FUNCS):
        try:
            F.append(f'| {k} | `{FUNCS[k]([f"a{i}" for i in range(1, 6)])}` |')
        except Exception:  # noqa: BLE001
            F.append(f'| {k} | (special form) |')
    F += ['', 'Also translated: arithmetic, comparisons, and/or/not, if/else expressions, string literals, casts, field references '
          '(in0.x, in.x), `force_error` validation. Lookups (`lookup`, `vld_lookup_by_key`), vectors, loops, `read_file`, '
          'meta-programming (`record_info_item`, `allocate_with_defaults`) and `while` are reported as unconverted.']
    T = ['# Targets, approaches and modes', '']
    T += ['## Targets'] + [f'- **{k}** - {v}' for k, v in TARGETS.items()]
    T += ['', '## Approaches'] + [f'- **{k}** - {v}' for k, v in APPROACHES.items()]
    T += ['', '## Modes'] + [f'- **{k}** - {v}' for k, v in MODES.items()]
    from .profile import definitions
    D = ['# Ab Initio component reference', '', 'Definitions of Ab Initio components (source: components_definition.txt).', '']
    cat = None
    for d in sorted(definitions().values(), key=lambda x: (x['category'], x['name'])):
        if d['category'] != cat:
            cat = d['category']; D += ['', f'## {cat or "Other"}']
        D.append(f'- {d["text"]}')
    return [('component-reference', '\n'.join(D)), ('component-mapping', comp), ('function-mapping', '\n'.join(F)), ('targets-approaches-modes', '\n'.join(T))]


def articles():
    arts = []
    if os.path.isdir(KB_DIR):
        for fn in sorted(os.listdir(KB_DIR)):
            if fn.endswith('.md'):
                arts.append((fn[:-3], open(os.path.join(KB_DIR, fn), encoding='utf-8').read()))
    return arts + _generated()


def title(text):
    m = re.search(r'^#\s+(.+)$', text, re.M)
    return m.group(1).strip() if m else ''


def sections(arts=None):
    out = []
    for slug, text in arts or articles():
        t = title(text)
        parts = re.split(r'(?m)^(?=##\s)', text)
        for p in parts:
            h = re.search(r'^##\s+(.+)$', p, re.M)
            out.append({'article': slug, 'title': t, 'section': h.group(1).strip() if h else t, 'text': p.strip()})
    return out


_W = re.compile(r'[a-z0-9_]+')
STOP = set('the a an of to and or is are in on for what which how do does it this that with by be can i we you my our as at from'.split())


def _toks(s):
    return [w for w in _W.findall(s.lower()) if w not in STOP]


def search(query, k=5, secs=None):
    secs = secs or sections()
    docs = [Counter(_toks(s['section'] + ' ' + s['section'] + ' ' + s['text'])) for s in secs]
    N = len(docs)
    df = Counter(w for d in docs for w in d)
    q = _toks(query)
    scored = []
    for s, d in zip(secs, docs):
        sc = sum((1 + math.log(d[w])) * math.log(1 + N / df[w]) for w in q if d[w])
        if sc:
            scored.append((sc, s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:k]]
