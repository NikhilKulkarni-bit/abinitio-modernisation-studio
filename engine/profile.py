"""Plain-language profile of a graph, pset or plan: what it does, component flow, datasets and metadata it uses,
plus Ab Initio component definitions read from kb/components_definition.txt."""
import collections
import os
import re

DEF_FILE = os.environ.get('STUDIO_COMPONENT_DEFS') or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'kb', 'components_definition.txt')
ALIAS = {'DEDUP SORTED': 'DEDUP', 'WRITE EXCEL': 'WRITE EXCEL SPREADSHEET', 'READ EXCEL': 'READ EXCEL SPREADSHEET'}
_NAME = re.compile(r"^([A-Z0-9][A-Z0-9 >/&()\-_.'+:]*[A-Z0-9)])\s+(?=[a-z(\"“])")
_DEFS = None


def _norm(s):
    return re.sub(r'[^A-Z0-9]', '', s.upper())


def definitions():
    """{normalised name: {'name', 'category', 'text'}} parsed from the component reference file."""
    global _DEFS
    if _DEFS is not None:
        return _DEFS
    _DEFS = {}
    if not os.path.exists(DEF_FILE):
        return _DEFS
    cat, sub = '', ''
    lines = [x.strip() for x in open(DEF_FILE, encoding='utf-8', errors='replace')]
    for i, line in enumerate(lines):
        if not line:
            continue
        m = _NAME.match(line)
        if m and len(m.group(1)) > 2:
            k = _norm(m.group(1))
            if k not in _DEFS:
                extra = []
                for nxt in lines[i + 1:i + 6]:
                    if not nxt:
                        continue
                    if _NAME.match(nxt) or (len(nxt) < 70 and not nxt.endswith(('.', ':'))):
                        break
                    extra.append(nxt)
                    break
                _DEFS[k] = {'name': m.group(1), 'category': ' / '.join(x for x in (cat, sub) if x), 'text': ' '.join([line] + extra)}
        elif len(line) < 70 and not line.endswith(('.', ':')) and not line.startswith('GD'):
            if line.lower().endswith('components'):
                cat, sub = line, ''
            else:
                sub = line
    return _DEFS


def definition(ctype):
    d = definitions()
    u = (ctype or '').upper()
    return d.get(_norm(ALIAS.get(u, u)))


VERB = {'Join': 'joins flows', 'Rollup': 'aggregates records (rollup)', 'Scan': 'computes running totals (scan)',
        'Scan with Rollup': 'computes running totals and aggregates', 'Reformat': 'derives and reformats fields',
        'Filter by Expression': 'filters records', 'Sort': 'sorts records', 'Sort within Groups': 'sorts within groups',
        'Dedup Sorted': 'removes duplicates', 'Normalize': 'splits records (normalize)', 'Denormalize Sorted': 'combines records (denormalize)',
        'Merge': 'merges sorted flows', 'Concatenate': 'appends flows', 'Gather': 'gathers partitions', 'Replicate': 'copies a flow to several branches',
        'Lookup File': 'looks up reference data', 'Partition by Key': 'partitions by key', 'Partition by Key and Sort': 'partitions and sorts by key',
        'Partition by Round-robin': 'partitions round-robin', 'Partition by Expression': 'partitions by expression', 'Broadcast': 'broadcasts a flow',
        'Run Program': 'runs an external program', 'Update Table': 'updates a database table', 'Output Table': 'loads a database table',
        'Input Table': 'unloads a database table', 'Generate Records': 'generates records', 'Create Data': 'creates data',
        'Meta Pivot': 'pivots fields to rows', 'Assign Keys': 'assigns surrogate keys', 'Assign New Keys': 'assigns new surrogate keys',
        'Redefine Format': 'reinterprets the record format', 'Write Multiple Files': 'writes several files', 'Read JSON': 'parses JSON',
        'Read XML': 'parses XML', 'Validate Records': 'validates records', 'Fuse': 'fuses flows record by record', 'Interleave': 'interleaves flows'}
KEYPARAM = {'Join': 'key', 'Rollup': 'key', 'Scan': 'key', 'Sort': 'key', 'Dedup Sorted': 'key', 'Partition by Key': 'key',
            'Partition by Key and Sort': 'key', 'Sort within Groups': 'major_key', 'Filter by Expression': 'select_expr', 'Merge': 'key'}
IO_TYPES = {'Input File', 'Output File', 'Lookup File', 'Intermediate File', 'Input Table', 'Output Table', 'Trash'}


def _short(v, n=60):
    v = re.sub(r'\s+', ' ', str(v)).strip()
    return v if len(v) <= n else v[:n - 1] + '…'


def _order(names, flows):
    indeg = {n: 0 for n in names}
    nxt = collections.defaultdict(list)
    for f in flows:
        if f['src'] in indeg and f['dst'] in indeg:
            nxt[f['src']].append(f['dst']); indeg[f['dst']] += 1
    q = [n for n in names if indeg[n] == 0]
    out = []
    while q:
        n = q.pop(0); out.append(n)
        for m in nxt[n]:
            indeg[m] -= 1
            if indeg[m] == 0:
                q.append(m)
    return out + [n for n in names if n not in out]


def _meta(a, obj):
    rows = []
    for s, d, r, st in a['edges']:
        if s == obj and not d.endswith('.ksh'):
            k = os.path.splitext(d)[1].lstrip('.') or 'other'
            rows.append({'object': d, 'type': {'mp': 'graph / subgraph'}.get(k, k), 'relation': r, 'status': st, 'used by': obj})
    return rows


def graph_for_pset(a, p):
    for s, d, r, st in a['edges']:
        if s == p and d.endswith('.mp'):
            return d
    return None


def graph_profile(a, g, ir=None):
    v = a['graphs'].get(g)
    if not v:
        return None
    top = [c for c in v['comps'] if c['depth'] == 0]
    flows = [f for f in v['flows'] if not f.get('graph')]
    order = _order([c['name'] for c in top], flows)
    by = {c['name']: c for c in top}
    nodes = {n['name']: n for n in (ir or {}).get('nodes', [])}
    comps = []
    for i, n in enumerate(order, 1):
        c = by[n]
        kp = KEYPARAM.get(c['type'])
        nd = nodes.get(n) or {}
        comps.append({'step': i, 'component': n, 'type': c['type'],
                      'detail': f'{kp}: {_short(c["params"].get(kp))}' if kp and c['params'].get(kp) else '',
                      'target construct': nd.get('target') or '', 'conversion status': nd.get('status') or ''})
    ds = [x for x in a['catalogue'] if x['graph'] == g and not x['via_pset']]
    ins = [x for x in ds if x['role'].startswith('Input')]
    lks = [x for x in ds if x['role'].startswith('Lookup')]
    outs = [x for x in ds if x['access'] == 'write']
    steps, seen = [], set()
    for c in comps:
        if c['type'] in IO_TYPES or c['type'] not in VERB or c['type'] in seen:
            continue
        seen.add(c['type'])
        steps.append(VERB[c['type']] + (f' ({c["detail"]})' if c['detail'] and c['type'] in ('Join', 'Rollup', 'Filter by Expression', 'Dedup Sorted') else ''))
    name = os.path.basename(g)
    nm = lambda xs: ', '.join(sorted({x['component'] for x in xs})[:4]) + ('…' if len({x['component'] for x in xs}) > 4 else '')
    s = f'**{name}** reads {len(ins)} input{"s" if len(ins) != 1 else ""}' + (f' ({nm(ins)})' if ins else '')
    if lks:
        s += f', uses {len(lks)} lookup{"s" if len(lks) != 1 else ""} ({nm(lks)})'
    s += f' and writes {len(outs)} output{"s" if len(outs) != 1 else ""}' + (f' ({nm(outs)})' if outs else '') + '.'
    if steps:
        s += ' Along the way it ' + ', '.join(steps[:6]) + (' and more' if len(steps) > 6 else '') + '.'
    pat = (ir or {}).get('pattern')
    if pat:
        s += f' Pattern recognised: **{pat["name"].upper()}** ({pat["description"]}).'
    ps = sorted({s for s, d, r, st in a['edges'] if d == g and s.endswith('.pset')})
    if ps:
        s += f' It is run through {len(ps)} pset{"s" if len(ps) != 1 else ""} ({", ".join(os.path.basename(x) for x in ps[:4])}{"…" if len(ps) > 4 else ""}), ' \
             'which supply the file paths and record formats.'
    nsub = len([c for c in v['comps'] if c['kind'] == 'graph' or c['type'] == 'Embedded subgraph'])
    if nsub:
        s += f' It contains {nsub} subgraph{"s" if nsub != 1 else ""}.'
    return {'object': g, 'kind': 'graph', 'summary': s, 'components': comps, 'flows': flows, 'types': {c['name']: c['type'] for c in top},
            'datasets': ds, 'metadata': _meta(a, g), 'params': v['params'], 'ninputs': len(ins), 'nlookups': len(lks), 'noutputs': len(outs),
            'ncomponents': len(v['comps'])}


def profile(a, obj, ir_for=None):
    """ir_for(graph) -> conversion IR or None (adds mapping and pattern)."""
    ir = (lambda g: ir_for(g) if ir_for else None)
    if obj in a['graphs']:
        return graph_profile(a, obj, ir(obj))
    if obj in a['psets']:
        g = graph_for_pset(a, obj)
        gp = graph_profile(a, g, ir(g)) if g else None
        ps = a['psets'][obj]
        s = f'**{os.path.basename(obj)}** is a parameter set that runs **{os.path.basename(g) if g else ps["proto"] or "an unresolved graph"}** ' \
            f'with {len(ps["params"])} parameter value{"s" if len(ps["params"]) != 1 else ""}.'
        if gp:
            s += ' ' + gp['summary']
        out = dict(gp or {'components': [], 'flows': [], 'types': {}, 'metadata': [], 'ninputs': 0, 'nlookups': 0, 'noutputs': 0, 'ncomponents': 0})
        ds = [x for x in a['catalogue'] if x['object'] == obj] or (gp or {}).get('datasets', [])
        out.update(object=obj, kind='pset', summary=s, graph=g, datasets=ds, params=ps['params'],
                   metadata=_meta(a, obj) + (gp['metadata'] if gp else []))
        return out
    if obj in a['plans']:
        pl = a['plans'][obj]
        tasks = [t for t in pl['tasks'] if t['type'] != 'plan']
        known = list(a['psets']) + list(a['graphs'])
        chain, ds, meta, comps = [], [], _meta(a, obj), 0
        for t in tasks:
            m = next((x for x in known if t['target'].endswith('/' + x) or t['target'] == x), None)
            g = m if m in a['graphs'] else graph_for_pset(a, m) if m else None
            chain.append({'task': t['name'], 'type': t['type'], 'runs': m or t['target'] or '-', 'graph': g or '-'})
            if m in a['psets']:
                ds += [x for x in a['catalogue'] if x['object'] == m]
                meta += _meta(a, m)
            if g:
                meta += _meta(a, g)
                comps += len(a['graphs'][g]['comps'])
        gs = sorted({c['graph'] for c in chain if c['graph'] != '-'})
        order = 'in the order set by its task links' if pl['edges'] else 'all at the same time (no ordering links)'
        s = f'**{os.path.basename(obj)}** is a plan with {len(tasks)} task{"s" if len(tasks) != 1 else ""}, run {order}. ' \
            f'It calls {len({c["runs"] for c in chain})} pset/graph object(s) built on {len(gs)} graph(s): ' + ', '.join(os.path.basename(x) for x in gs[:5]) + '.'
        if len(gs) == 1:
            gp = graph_profile(a, gs[0], ir(gs[0]))
            s += (' Each task runs the same graph: ' + gp['summary']) if gp else ''
        uniq = {(m['object'], m['used by']): m for m in meta}
        return {'object': obj, 'kind': 'plan', 'summary': s, 'tasks': chain, 'graphs': gs, 'datasets': ds, 'metadata': list(uniq.values()),
                'components': [], 'flows': [], 'types': {}, 'params': {}, 'ncomponents': comps,
                'ninputs': len([x for x in ds if x['role'].startswith('Input')]), 'nlookups': len([x for x in ds if x['role'].startswith('Lookup')]),
                'noutputs': len([x for x in ds if x['access'] == 'write'])}
    return None
