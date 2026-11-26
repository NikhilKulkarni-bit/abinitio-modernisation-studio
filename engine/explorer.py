"""Builds the self-contained interactive dependency / lineage explorer (no external JS/CSS)."""
import json
import os
import re

ASSET = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'assets', 'explorer_template.html')
KINDS = {'.plan': 'plan', '.pset': 'pset', '.mp': 'graph', '.xfr': 'xfr', '.dml': 'dml', '.dbc': 'dbc', '.ksh': 'ksh',
         '.appconf': 'appconf', '.apptempl': 'apptempl', '.rset': 'ruleset', '.rule': 'ruleset', '.mgi': 'mgi'}


def kind(p):
    return KINDS.get(os.path.splitext(p)[1].lower(), 'external')


def ext_bucket(d, st):
    ext = d.rsplit('.', 1)[-1] if '.' in os.path.basename(d) else 'file'
    if st == 'dynamic':
        return f'runtime-built *.{ext}'
    m = re.match(r'\$\{?([A-Za-z_][A-Za-z0-9_]*)', d)
    if m:
        return f'${m.group(1)}/*.{ext}'
    m = re.match(r'/(home|disk2)/([^/]+)', d)
    if m:
        return f'/{m.group(1)}/{m.group(2)}/... *.{ext}'
    return d


def build_data(a):
    nodes, edges = {}, {}

    def add(n, k, st='sandbox', full=None):
        if n not in nodes:
            nodes[n] = {'id': n, 'k': k, 'st': st, 'refs': []}
        if full and full != n and full not in nodes[n]['refs'] and len(nodes[n]['refs']) < 30:
            nodes[n]['refs'].append(full)

    for s, d, r, st in a['edges']:
        add(s, kind(s))
        if st in ('external', 'dynamic'):
            d2 = ext_bucket(d, st); add(d2, 'external', st, d)
        else:
            d2 = d; add(d2, kind(d), 'missing' if st == 'missing' else 'sandbox')
        edges[(s, d2, r)] = 1
    for o in list(a['graphs']) + list(a['psets']) + list(a['plans']):
        add(o, kind(o))
    dep = {'nodes': list(nodes.values()), 'edges': [list(e) for e in edges]}
    ln, le = {}, set()
    for w, r, d in a['lineage']:
        for o in (w, r):
            ln.setdefault(o, {'id': o, 'k': kind(o)})
        did = 'file: ' + d
        ln.setdefault(did, {'id': did, 'k': 'dataset'})
        le.add((w, did, 'writes')); le.add((did, r, 'reads'))
    if not ln:
        ln['file: (no shared files found)'] = {'id': 'file: (no shared files found)', 'k': 'dataset'}
    if not any(n['k'] == 'plan' for n in dep['nodes']):
        dep['nodes'].append({'id': '(no plans)', 'k': 'plan', 'st': 'sandbox', 'refs': []})
    return {'dep': dep, 'lin': {'nodes': list(ln.values()), 'edges': [list(e) for e in sorted(le)], 'pairs': len(a['lineage'])}}


def html(a):
    t = open(ASSET, encoding='utf-8').read()
    return t.replace('__DATA__', json.dumps(build_data(a)).replace('</', '<\\/'))
