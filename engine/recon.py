"""Generic record-level reconciliation of Ab Initio vs converted outputs (pure Python, DML driven).

Record level: exact-line multiset comparison (order ignored, duplicates counted).
Key level   : keys only in Ab Initio, only in target, and keys whose field values differ (typed compare:
              decimals numerically, dates as dates, strings exactly)."""
import collections
import datetime
import decimal
import os
import re

from .dml import load_dml, parse_dml
from .testdata import py_date_fmt


def split_records(text, rec):
    flds = rec.fields
    if rec.layout == 'fixed' or all(f.delimiter is None for f in flds):
        width = sum(f.width or 0 for f in flds)
        lines = text.splitlines() if '\n' in text else [text[i:i + width] for i in range(0, len(text), width or 1)]
        out = []
        for ln in lines:
            if not ln:
                continue
            pos, vals = 0, []
            for f in flds:
                vals.append(ln[pos:pos + (f.width or 0)]); pos += f.width or 0
            out.append((ln, vals))
        return out
    last = flds[-1].delimiter or '\n'
    inner = [f.delimiter for f in flds[:-1]]
    recs = [r for r in text.split(last)]
    if recs and recs[-1] == '':
        recs = recs[:-1]
    out = []
    for r in recs:
        vals, rest = [], r
        for d in inner:
            if d and d in rest:
                v, rest = rest.split(d, 1)
            else:
                v, rest = rest, ''
            vals.append(v)
        vals.append(rest)
        out.append((r, vals))
    return out


def norm(v, f):
    s = v.strip() if f.type != 'string' else v
    if f.type in ('decimal', 'integer', 'real'):
        try:
            return ('n', decimal.Decimal(s)) if s != '' else ('null',)
        except decimal.InvalidOperation:
            return ('raw', v)
    if f.type in ('date', 'datetime'):
        try:
            return ('d', datetime.datetime.strptime(s, py_date_fmt(f.fmt or ('YYYYMMDD' if f.type == 'date' else 'YYYY-MM-DD HH24:MI:SS'))))
        except ValueError:
            return ('raw', v)
    return ('s', v)


def reconcile_file(ai_path, tgt_path, rec, key_fields=None, max_details=200):
    ai = split_records(open(ai_path, newline='', encoding='utf-8').read(), rec) if os.path.exists(ai_path) else None
    tg = split_records(open(tgt_path, newline='', encoding='utf-8').read(), rec) if os.path.exists(tgt_path) else None
    res = {'abinitio_file': ai_path, 'target_file': tgt_path}
    if ai is None or tg is None:
        res.update(status='MISSING FILE', detail='Ab Initio output not uploaded' if ai is None else 'target output missing')
        return res, []
    ca, ct = collections.Counter(r for r, _ in ai), collections.Counter(r for r, _ in tg)
    only_a, only_t = ca - ct, ct - ca
    names = [f.name for f in rec.fields]
    kf = [k for k in (key_fields or [names[0]]) if k in names] or [names[0]]
    ki = [names.index(k) for k in kf]

    def keyed(rows):
        m = collections.defaultdict(list)
        for raw, vals in rows:
            m[tuple(norm(vals[i], rec.fields[i]) for i in ki)].append(vals)
        return m

    ka, kt = keyed([x for x in ai if x[0] in only_a]), keyed([x for x in tg if x[0] in only_t])
    details, field_diff_keys, typed_equal = [], 0, 0
    for k in sorted(set(ka) | set(kt), key=str):
        a, t = ka.get(k, []), kt.get(k, [])
        keyval = ','.join(str(x[-1]) for x in k)
        for va, vt in zip(a, t):
            diffs = [(rec.fields[i].name, va[i], vt[i]) for i in range(len(names)) if norm(va[i], rec.fields[i]) != norm(vt[i], rec.fields[i])]
            if diffs:
                field_diff_keys += 1
                for fn, x, y in diffs:
                    details.append({'type': 'field differs', 'key': keyval, 'field': fn, 'abinitio': x, 'target': y})
            else:
                typed_equal += 1
                details.append({'type': 'same value, different text', 'key': keyval, 'field': '', 'abinitio': '|'.join(va), 'target': '|'.join(vt)})
        for va in a[len(t):]:
            details.append({'type': 'only in Ab Initio', 'key': keyval, 'field': '', 'abinitio': '|'.join(va), 'target': ''})
        for vt in t[len(a):]:
            details.append({'type': 'only in target', 'key': keyval, 'field': '', 'abinitio': '', 'target': '|'.join(vt)})
    res.update(abinitio_records=sum(ca.values()), target_records=sum(ct.values()),
               matched_records=sum((ca & ct).values()), only_abinitio=sum(1 for d in details if d['type'] == 'only in Ab Initio'),
               only_target=sum(1 for d in details if d['type'] == 'only in target'), keys_with_field_diffs=field_diff_keys,
               text_only_diffs=typed_equal, key=','.join(kf))
    res['status'] = 'MATCH' if not only_a and not only_t else 'DIFFERENCES'
    return res, details[:max_details]


def load_spec(dml_ref, dml_dirs=()):
    if dml_ref and dml_ref.lstrip().startswith('record'):
        return parse_dml(dml_ref)
    for cand in [dml_ref] + [os.path.join(d, os.path.basename(dml_ref or '')) for d in dml_dirs]:
        if cand and os.path.isfile(cand):
            return load_dml(cand)
    return None


def reconcile_pairs(pairs, dml_dirs=()):
    """pairs: list of dicts {name, abinitio, target, dml, key}. Returns (summary rows, details rows)."""
    summary, details = [], []
    for p in pairs:
        rec = load_spec(p['dml'], dml_dirs)
        if rec is None or rec.issues:
            summary.append({'output': p['name'], 'status': 'NO LAYOUT', 'detail': f'cannot load DML {p["dml"]}'})
            continue
        keys = [k.strip() for k in re.split(r'[,;{}\s]+', p.get('key') or '') if k.strip()]
        s, d = reconcile_file(p['abinitio'], p['target'], rec, keys)
        s['output'] = p['name']
        summary.append(s)
        details += [dict(x, output=p['name']) for x in d]
    return summary, details
