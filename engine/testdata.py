"""Deterministic test-data generation for converted graphs/psets/plans (pure Python, no Spark)."""
import datetime
import os
import random
import re
import zipfile

from .dml import load_dml, parse_dml

READERS = {'Input File', 'Lookup File', 'Read Separated Values', 'Input Table', 'Read Multiple Files'}


def sub(s, P, depth=8):
    s = s or ''
    for _ in range(depth):
        n = re.sub(r'\$\{(\w+)\}|\$(\w+)', lambda m: str(P.get(m.group(1) or m.group(2), m.group(0))), s)
        if n == s:
            break
        s = n
    return s


def py_date_fmt(fmt):
    out = fmt or 'YYYYMMDD'
    for a, b in (('YYYY', '%Y'), ('HH24', '%H'), ('MI', '%M'), ('SS', '%S'), ('YY', '%y'), ('MM', '%m'), ('DD', '%d')):
        out = out.replace(a, b)
    return out


def _value(f, i, rnd, variant=0):
    t = f.type
    if t == 'date':
        d = datetime.date(1960, 1, 1) + datetime.timedelta(days=(i * 37 + variant * 11) % 20000)
        return d.strftime(py_date_fmt(f.fmt))
    if t == 'datetime':
        d = datetime.datetime(2020, 1, 1) + datetime.timedelta(seconds=(i * 3637 + variant * 61) % 10 ** 8)
        return d.strftime(py_date_fmt(f.fmt or 'YYYY-MM-DD HH24:MI:SS'))
    if t in ('decimal', 'integer'):
        if f.scale:
            v = f'{(i * 13 + variant * 7) % 100000}.{(i + variant) % 10 ** f.scale:0{f.scale}d}'
        else:
            v = str((i * 13 + variant * 7) % 100000)
        return v[:f.width] if f.width and not f.delimiter else v
    if t == 'real':
        return f'{((i * 13 + variant) % 10000) / 7:.4f}'
    words = ['Pune', 'London', 'Mumbai', 'Leeds', 'Delhi', 'Paris', 'Chennai', 'Madrid']
    v = f'{f.name[:6]}_{rnd.choice(words)}_{(i + variant) % 97}'
    return v[:f.width] if f.width and not f.delimiter else v


def _key_value(f, i):
    if f.type in ('decimal', 'integer', 'real'):
        return str(100000 + i)
    if f.type == 'date':
        return (datetime.date(2000, 1, 1) + datetime.timedelta(days=i)).strftime(py_date_fmt(f.fmt))
    return f'K{100000 + i}'


def render(rec, values):
    out = []
    for f, v in zip(rec.fields, values):
        v = '' if v is None else str(v)
        if f.delimiter is None and f.width:
            v = v.ljust(f.width)[:f.width] if f.type in ('string', 'date', 'datetime') else v.rjust(f.width)[:f.width]
        out.append(v + (f.delimiter or ''))
    line = ''.join(out)
    return line if rec.fields and rec.fields[-1].delimiter else line + '\n'


def rows(rec, n, seed, key_fields=(), offset=0, variant=0):
    rnd = random.Random(seed)
    res = []
    for i in range(offset, offset + n):
        res.append([_key_value(f, i) if f.name in key_fields else _value(f, i, rnd, variant) for f in rec.fields])
    return res


def cdc_case_rows(rec, key_fields, n, seed):
    """History/current pair covering: unchanged, changed (one field), new, history-only, duplicate key, empty field."""
    base = rows(rec, n, seed, key_fields)
    nonkey = [j for j, f in enumerate(rec.fields) if f.name not in key_fields] or [0]
    hist = [list(r) for r in base[: int(n * 0.9)]]
    curr = []
    cases = {'unchanged': 0, 'changed': 0, 'new': 0, 'history_only': 0, 'duplicate_key': 0, 'empty_field': 0}
    for i, r in enumerate(base):
        if i >= int(n * 0.9):
            curr.append(list(r)); cases['new'] += 1
        elif i % 10 == 9:
            cases['history_only'] += 1
        elif i % 10 in (3, 6):
            c = list(r); j = nonkey[i % len(nonkey)]
            c[j] = _value(rec.fields[j], i, random.Random(seed + i), variant=5)
            if c[j] == r[j]:
                c[j] = 'X' + c[j] if rec.fields[j].type == 'string' else str(c[j])[:-1] + ('1' if str(c[j])[-1:] != '1' else '2')
            curr.append(c); cases['changed'] += 1
        else:
            curr.append(list(r)); cases['unchanged'] += 1
    if curr and len(nonkey):
        dup = list(curr[0]); dup[nonkey[-1]] = 'dup_' + str(dup[nonkey[-1]]) if rec.fields[nonkey[-1]].type == 'string' else dup[nonkey[-1]]
        curr.append(dup); cases['duplicate_key'] += 1
        stringy = [j for j in nonkey if rec.fields[j].type == 'string']
        if stringy and len(curr) > 2:
            curr[2][stringy[0]] = ''; cases['empty_field'] += 1
    return hist, curr, cases


def _keys_from(expr, rec):
    names = [k.strip().split()[0] for k in re.sub(r'[{}]', '', expr or '').replace(';', ',').split(',') if k.strip()]
    names = [k for k in names if any(f.name == k for f in rec.fields)]
    return names or [rec.fields[0].name]


def generate(selection, out_dir, n=200, seed=42, dml_dirs=()):
    """Generate inputs for every pset (or bare graph) in a conversion selection.

    Returns a manifest: one entry per generated file with the original Ab Initio path, so the same
    files can be copied to the Ab Initio server and used by the converted code (via --path-map)."""
    os.makedirs(out_dir, exist_ok=True)
    runs = [(p['name'], p['graph'], p['params']) for p in selection['psets'].values() if p['graph']]
    covered = {g for _, g, _ in runs}
    runs += [(g['name'], gp, {}) for gp, g in selection['graphs'].items() if gp not in covered]
    manifest, issues = [], []
    for k, (run_name, gp, overrides) in enumerate(runs):
        g = selection['graphs'][gp]
        P = dict(g['params']); P.update(overrides)
        readers = [x for x in g['nodes'] if x['type'] in READERS and x.get('io', {}).get('path')]
        pat = g.get('pattern')

        def spec_of(node):
            raw = sub(node['io'].get('dml') or '', P)
            if raw.lstrip().startswith('record'):
                return parse_dml(raw)
            for cand in [raw] + [os.path.join(d, os.path.basename(raw)) for d in dml_dirs]:
                if cand and os.path.isfile(cand):
                    return load_dml(cand)
            return None

        def target(node):
            path = sub(node['io']['path'], P)
            return path, os.path.basename(path) or f'{run_name}_{node["name"]}.dat'

        if pat and pat['name'] == 'cdc':
            nodes = {x['name']: x for x in g['nodes']}
            h, c = nodes[pat['history']], nodes[pat['current']]
            rec = spec_of(c) or spec_of(h)
            if rec is None or rec.issues:
                issues.append(f'{run_name}: layout of {pat["current"]} cannot be resolved' + (f' ({rec.issues[:2]})' if rec else ''))
                continue
            kf = _keys_from(sub(pat['key'], P), rec)
            hist, curr, cases = cdc_case_rows(rec, kf, n, seed + k)
            for node, data, role in ((h, hist, 'history'), (c, curr, 'current')):
                orig, fname = target(node)
                with open(os.path.join(out_dir, fname), 'w', newline='', encoding='utf-8') as f:
                    f.writelines(render(rec, r) for r in data)
                manifest.append({'run': run_name, 'graph': gp, 'component': node['name'], 'role': role, 'file': fname,
                                 'abinitio_path': orig, 'records': len(data), 'key': ','.join(kf), 'cases': cases})
            continue
        for node in readers:
            rec = spec_of(node)
            orig, fname = target(node)
            if '$' in orig:
                issues.append(f'{run_name}/{node["name"]}: path {orig} has unresolved parameters - supply them first')
                continue
            if rec is None or rec.issues or not rec.fields:
                issues.append(f'{run_name}/{node["name"]}: record layout not resolvable or unsupported for generation')
                continue
            kf = [rec.fields[0].name]
            data = rows(rec, n, seed + k, kf)
            with open(os.path.join(out_dir, fname), 'w', newline='', encoding='utf-8') as f:
                f.writelines(render(rec, r) for r in data)
            manifest.append({'run': run_name, 'graph': gp, 'component': node['name'], 'role': node['type'], 'file': fname,
                             'abinitio_path': orig, 'records': len(data), 'key': kf[0]})
    with open(os.path.join(out_dir, 'TEST_DATA_README.md'), 'w', encoding='utf-8') as f:
        f.write(readme(manifest, issues))
    zpath = out_dir.rstrip('/') + '.zip'
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
        for fn in sorted(os.listdir(out_dir)):
            z.write(os.path.join(out_dir, fn), fn)
    return {'manifest': manifest, 'issues': issues, 'dir': out_dir, 'zip': zpath}


def readme(manifest, issues):
    dirs = sorted({os.path.dirname(m['abinitio_path']) for m in manifest})
    L = ['# Test data for Ab Initio and converted runs', '',
         'Same files feed both sides. On the Ab Initio server:', '',
         f'1. Back up the current contents of: {", ".join(dirs) or "(none)"} (history files are rewritten in place).',
         '2. Copy each file below to its Ab Initio path.', '3. Run the plan / graph (GDE, `air sandbox run`, or Control>Center).',
         '4. Collect the output files and upload them on the Regression page.', '', '| run | component | role | file | Ab Initio path | records |', '|---|---|---|---|---|---|']
    L += [f'| {m["run"]} | {m["component"]} | {m["role"]} | {m["file"]} | `{m["abinitio_path"]}` | {m["records"]} |' for m in manifest]
    if issues:
        L += ['', '## Not generated'] + [f'- {i}' for i in issues]
    return '\n'.join(L) + '\n'
