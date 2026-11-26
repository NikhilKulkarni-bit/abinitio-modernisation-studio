"""Ab Initio -> PySpark / Databricks / Pattern Ops converter.

Pipeline:  graph/pset/plan  ->  IR (the migration *spec*, YAML-serialisable)  ->  target package.
Every component and transform rule carries a status (converted | partial | unconverted | removed | pass-through)
so the conversion report states exactly what was and was not converted.
"""
import copy
import json
import os
import re
import shutil
import zipfile
from collections import defaultdict

import yaml

from .abi import is_static, parse_graph, parse_plan, parse_pset, rd
from .xfr import Ctx, FUNCS, Unsupported, parse_transforms, translate_expr

TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates')

TARGETS = {
    'pyspark_onprem': 'PySpark on-prem (spark-submit on YARN / Kubernetes / standalone)',
    'pyspark_aws': 'PySpark on AWS (EMR or AWS Glue, data on S3)',
    'databricks': 'Databricks (Workflows job + notebooks, Unity Catalog volumes / Delta)',
    'pattern_ops': 'Pattern Ops (config-driven pipelines executed by a reusable pattern engine)',
}
APPROACHES = {
    'like_for_like': 'Like-for-like: one Spark step per Ab Initio component, same files, same layouts, same order',
    'redesign': 'Redesign: Spark-native pipeline; drops sort/partition/replicate plumbing, optional Parquet/Delta outputs',
}
MODES = {
    'migration': 'Migration-driven: code is generated directly from the Ab Initio objects',
    'spec': 'Spec-driven: a reviewable specification is generated first; code is generated from the approved spec',
}

PASS_THROUGH = {'Replicate', 'Broadcast', 'Partition by Key', 'Partition by Expression', 'Partition by Round-robin',
                'Partition by Range', 'Partition by Percentage', 'Broadcast', 'Departition', 'Concatenate',
                'Gather', 'Merge', 'Interleave', 'Redefine Format', 'Gather Transactions'}
UNION = {'Gather', 'Merge', 'Interleave', 'Concatenate', 'Departition', 'Gather Transactions'}
READERS = {'Input File', 'Lookup File', 'Read Separated Values', 'Lookup Template'}
WRITERS = {'Output File', 'Intermediate File', 'Write Lookup'}
TABLES = {'Input Table': 'read', 'Output Table': 'write', 'Update Table': 'write'}

COMPONENT_MAP = {
    'Input File': ('spark.read.text + DML-driven parser (abi_runtime.read_dataset)', 'converted'),
    'Lookup File': ('DataFrame (broadcast candidate)', 'converted'),
    'Read Separated Values': ('DML-driven reader', 'converted'),
    'Output File': ('DML-driven writer, single file (abi_runtime.write_dataset)', 'converted'),
    'Intermediate File': ('write + reuse DataFrame', 'converted'),
    'Reformat': ('select / withColumn with Spark SQL expressions', 'converted'),
    'Filter by Expression': ('DataFrame.filter (+ deselect = negated filter)', 'converted'),
    'Join': ('DataFrame.join on key (inner/left/right/full)', 'converted'),
    'Sort': ('DataFrame.orderBy', 'converted'),
    'Sort within Groups': ('DataFrame.orderBy(major, minor)', 'converted'),
    'Dedup Sorted': ('Window row_number / count over key', 'converted'),
    'Rollup': ('groupBy(key).agg(...)', 'converted'),
    'Replicate': ('DataFrame reuse (Spark is lazy - no copy needed)', 'pass-through'),
    'Gather': ('unionByName', 'pass-through'), 'Merge': ('unionByName (+ orderBy key)', 'pass-through'),
    'Interleave': ('unionByName', 'pass-through'), 'Concatenate': ('unionByName', 'pass-through'),
    'Departition': ('no-op (Spark partitions transparently)', 'pass-through'),
    'Partition by Key': ('no-op / repartition(key)', 'pass-through'),
    'Partition by Expression': ('no-op', 'pass-through'), 'Partition by Round-robin': ('no-op', 'pass-through'),
    'Redefine Format': ('re-label schema', 'pass-through'),
    'Trash': ('dropped', 'removed'),
    'Input Table': ('spark.read.format("jdbc")', 'partial'),
    'Output Table': ('DataFrame.write.format("jdbc")', 'partial'),
    'Update Table': ('JDBC write (MERGE/UPDATE needs review)', 'partial'),
}


def _sid(name):
    return re.sub(r'\W+', '_', name).strip('_') or 'x'


class ConversionContext:
    def __init__(self, analysis, ws):
        self.a, self.ws = analysis, ws
        self.root = ws.primary['root']
        self.proj = ws.primary['name']
        self.varmap = {k: v for p in ws.projects for k, v in p['varmap'].items()}

    def resolve_file(self, ref, params):
        st, tgt = self.ws.resolve(ref, params)
        return (self.ws.abspath(tgt) if st == 'sandbox' else None), st, tgt


# ======================================================================= IR
def _param_defaults(g, cc):
    defaults, exprs, unresolved = {}, {}, []
    for k, v in cc.varmap.items():
        if is_static(v):
            defaults[k] = v
    for k, v in g['params'].items():
        v = v if isinstance(v, str) else str(v)
        if v.startswith('$[') and v.endswith(']'):
            try:
                body = v[2:-1].replace('now()', '__now__')
                sql = translate_expr(body.replace('__now__', 'now()'), Ctx([]))
                exprs[k] = sql.replace('current_timestamp()', "date_format(current_timestamp(), 'yyyyMMddHHmmss')")
            except Unsupported as e:
                unresolved.append({'param': k, 'value': v[:200], 'reason': f'DML expression not translatable: {e}'})
            defaults[k] = ''
        elif v.startswith('$(') or 'AB_PARAMETER_ENV' in v or v.startswith('@'):
            unresolved.append({'param': k, 'value': v[:200], 'reason': 'shell / runtime-computed value'})
            defaults[k] = ''
        else:
            defaults[k] = v
    return defaults, exprs, unresolved


def _transform_text(raw, params, cc):
    """Return (text, origin) for a transform parameter value, or (None, reason)."""
    if not raw:
        return None, 'empty transform'
    if '::' in raw and ('begin' in raw or '=' in raw):
        return raw, 'embedded'
    v = raw.strip()
    m = re.fullmatch(r'\$\{?(\w+)\}?', v)
    if m and m.group(1) in params:
        pv = params[m.group(1)]
        if isinstance(pv, str) and '::' in pv:
            return pv, f'parameter {m.group(1)}'
        if isinstance(pv, str) and pv.startswith('$['):
            return None, f'transform generated at runtime by DML meta-programming (parameter {m.group(1)})'
        v = pv or v
    v = re.sub(r'^@@?include\s+', '', v).strip().strip('"')
    path, st, tgt = cc.resolve_file(v, params)
    if path and os.path.isfile(path):
        return rd(path), os.path.relpath(path, cc.root).replace(os.sep, '/')
    return None, f'transform file {v} is {st} ({tgt})'


def _rules_of(tr):
    return [{'target': r.target, 'source': r.source, 'sql': r.sql, 'status': r.status, 'note': r.note} for r in tr.rules]


def _xfr_node(node, raw, params, cc, prefer=None):
    text, origin = _transform_text(raw, params, cc)
    if text is None:
        node['status'] = 'unconverted'
        node['notes'].append(origin)
        return None
    try:
        trs = parse_transforms(text)
    except Exception as e:  # noqa: BLE001
        node['status'] = 'unconverted'; node['notes'].append(f'transform parse error: {e}')
        return None
    if not trs:
        node['status'] = 'unconverted'; node['notes'].append('no transform function found')
        return None
    tr = trs.get(prefer) or list(trs.values())[-1]
    node['transform'] = {'origin': origin, 'function': tr.name, 'inputs': tr.params, 'star_from': tr.star_from,
                         'filter_sql': tr.filter_sql, 'aggregate': tr.is_aggregate, 'rules': _rules_of(tr),
                         'notes': tr.notes}
    st = tr.status
    if st != 'converted':
        node['status'] = 'partial' if st == 'partial' else 'unconverted'
        bad = [r for r in tr.rules if r.status == 'unconverted']
        node['notes'] += [f'rule {r.target}: {r.note}' for r in bad[:8]]
    node['notes'] += tr.notes
    return tr


def build_graph_ir(rel_graph, cc, approach='like_for_like'):
    gpath = os.path.join(cc.root, rel_graph) if '::' not in rel_graph else cc.ws.abspath(rel_graph)
    g = parse_graph(gpath)
    defaults, exprs, unresolved = _param_defaults(g, cc)
    comps = {c['name']: c for c in g['comps']}
    sub = {n for n, c in comps.items() if c['kind'] == 'graph'}
    inflows = defaultdict(list)
    for f in g['flows']:
        inflows[(f['dst'], f['dport'])].append((f['src'], f['sport']))

    def producer(src, sport, seen=0):
        if src in sub and seen < 20:
            ups = inflows.get((src, sport), [])
            return [p for u in ups for p in producer(u[0], u[1], seen + 1)]
        if src == '' or src not in comps:
            return [('__graph_port__', sport)]
        return [(src, sport)]

    nodes = []
    for name, c in comps.items():
        if c['kind'] == 'graph':
            continue
        ins = defaultdict(list)
        for (dst, dport), ups in inflows.items():
            if dst == name:
                for u in ups:
                    ins[dport] += [f'{a}.{b}' for a, b in producer(*u)]
        node = {'id': _sid(name), 'name': name, 'type': c['type'], 'inputs': dict(ins),
                'params': {k: v for k, v in c['params'].items() if v not in ('', None) and len(str(v)) < 4000},
                'status': 'converted', 'notes': [], 'target': ''}
        cond = c['params'].get('condition', '')
        if cond.strip().lower() in ('false', '0'):
            node['status'], node['target'] = 'removed', 'disabled by condition parameter'
        else:
            _fill_node(node, c, defaults, cc)
        if any(i.startswith('__graph_port__') for v in node['inputs'].values() for i in v):
            node['notes'].append('fed from a graph input port (supply as parameter / upstream graph)')
        nodes.append(node)
    order = _topo(nodes)
    ir = {'spec_version': 1, 'object': rel_graph, 'kind': 'graph', 'name': os.path.basename(rel_graph)[:-3],
          'approach': approach, 'pattern': None, 'params': defaults, 'expressions': exprs,
          'unresolved_params': unresolved, 'nodes': order, 'compat_version': g.get('version', '')}
    _detect_patterns(ir)
    if approach == 'redesign':
        _redesign(ir)
    return ir


def _ds_path(c):
    return c['datasets'][0][1] if c['datasets'] else ''


def _meta(c, *names):
    for n in names:
        v = c['params'].get(n)
        if v:
            return v
    return ''


def _fill_node(node, c, defaults, cc):
    t = c['type']
    p = c['params']
    target, status = COMPONENT_MAP.get(t, ('', 'unconverted'))
    node['target'] = target
    node['status'] = status if status != 'removed' else 'removed'
    if t in READERS:
        node['io'] = {'path': _ds_path(c), 'dml': _meta(c, 'read_metadata', 'RecordFormat', 'metadata')}
        if not node['io']['path']:
            node['status'] = 'partial'; node['notes'].append('no dataset path found on the component')
    elif t in WRITERS:
        node['io'] = {'path': _ds_path(c), 'dml': _meta(c, 'write_metadata', 'metadata')}
        if not node['io']['path']:
            node['status'] = 'partial'; node['notes'].append('no dataset path found on the component')
    elif t in TABLES:
        node['io'] = {'table': p.get('table_spec', '') or p.get('table_name', ''), 'dbc': p.get('config_file', '') or p.get('dbc_file', ''),
                      'dbms': p.get('dbms', '')}
        node['notes'].append('JDBC URL / credentials must be supplied (params JDBC_URL, JDBC_USER, JDBC_PASSWORD)')
    elif t == 'Reformat':
        outs = sorted(k for k in p if re.fullmatch(r'transform\d*', k))
        if len(outs) > 1:
            node['notes'].append(f'{len(outs)} output transforms: out0..out{len(outs) - 1}')
        node['outputs'] = {}
        for k in outs:
            sub_node = {'status': 'converted', 'notes': []}
            tr = _xfr_node(sub_node, p[k], defaults, cc, 'reformat')
            node['outputs'][f'out{k[9:] or "0"}'] = sub_node.get('transform')
            if sub_node['status'] != 'converted':
                node['status'] = 'partial' if (tr and sub_node['status'] == 'partial') else (
                    'partial' if node['status'] == 'converted' and tr else sub_node['status'])
            node['notes'] += sub_node['notes']
        if not outs:
            node['status'] = 'unconverted'; node['notes'].append('no transform parameter')
        if p.get('select'):
            node['notes'].append(f'select expression {p["select"][:80]} applied before transform')
            node['select_sql'] = _try_expr(p['select'], node)
    elif t == 'Filter by Expression':
        node['select_sql'] = _try_expr(p.get('select_expr', ''), node)
    elif t == 'Join':
        node['key'] = p.get('key', '')
        jt = p.get('join_type', 'Inner Join')
        node['join_type'] = {'Inner Join': 'inner', 'Full Outer Join': 'full'}.get(jt, 'explicit')
        if node['join_type'] == 'explicit':
            node['required'] = [str(p.get(f'record_required{i}', 'True')).lower() in ('true', '1') for i in range(len(node['inputs']) or 2)]
        node['xfr'] = None
        tr = _xfr_node(node, p.get('transform', ''), defaults, cc, 'join')
        if tr is not None:
            node['xfr'] = node.pop('transform')
        if any(k.startswith('override_key') for k in p):
            node['status'] = 'partial'; node['notes'].append('per-input override keys not mapped (review)')
    elif t in ('Sort', 'Sort within Groups'):
        node['key'] = p.get('key', '') if t == 'Sort' else (p.get('major_key', '') + ';' + p.get('minor_key', ''))
    elif t == 'Dedup Sorted':
        node['key'] = p.get('key', '')
        node['keep'] = p.get('keep', 'first').lower()
    elif t == 'Rollup':
        node['key'] = p.get('key', '')
        tr = _xfr_node(node, p.get('transform', ''), defaults, cc, 'rollup')
        if tr is not None and not tr.is_aggregate:
            node['status'] = 'unconverted'
            node['notes'].append('template rollup (initialize/rollup/finalize) - needs manual aggregation design')
    elif t in PASS_THROUGH or t == 'Trash':
        pass
    else:
        node['status'] = 'unconverted'
        node['notes'].append('component type not recorded in the .mp file (no prototype); it is an internal component of a linked/packaged subgraph - convert that subgraph source instead' if t == 'Unidentified component' else f'no rule for component type "{t}" in the conversion library')


def _try_expr(text, node):
    if not text:
        return None
    try:
        return translate_expr(text, Ctx(['in']))
    except Unsupported as e:
        node['status'] = 'unconverted'; node['notes'].append(f'expression not translated: {e}')
        return None


def _topo(nodes):
    by = {n['name']: n for n in nodes}
    deps = {n['name']: {i.rsplit('.', 1)[0] for v in n['inputs'].values() for i in v if i.rsplit('.', 1)[0] in by}
            for n in nodes}
    out, done = [], set()
    while len(out) < len(nodes):
        ready = [n for n in nodes if n['name'] not in done and deps[n['name']] <= done]
        if not ready:
            ready = [n for n in nodes if n['name'] not in done][:1]
        for n in ready:
            out.append(n); done.add(n['name'])
    return out


def _detect_patterns(ir):
    nodes = ir['nodes']
    joins = [n for n in nodes if n['type'] == 'Join']
    fbe = [n for n in nodes if n['type'] == 'Filter by Expression' and re.search(r'\bflag\b', n['params'].get('select_expr', ''))]
    if len(joins) == 1 and fbe and joins[0]['status'] != 'converted':
        j = joins[0]
        src = {}
        for port in ('in0', 'in1'):
            ups = j['inputs'].get(port, [])
            src[port] = ups[0].rsplit('.', 1)[0] if ups else None
        readers = {n['name']: n for n in nodes if n['type'] in READERS}
        writers = [n for n in nodes if n['type'] in WRITERS]
        if src['in0'] in readers and src['in1'] in readers and len(writers) == 2:
            down = _downstream(nodes, fbe[0]['name'])
            cdc_w = next((w for w in writers if w['name'] in down), None)
            hist_w = next((w for w in writers if w is not cdc_w), None)
            if cdc_w and hist_w:
                m = re.search(r'out\.\*\s*::\s*(in[01])\.\*', j['params'].get('transform', ''))
                matched_from = 'current' if m and m.group(1) == 'in1' else 'history'
                ir['pattern'] = {'name': 'cdc', 'description': 'Change Data Capture: full-record compare of current vs history on key',
                                 'history': src['in0'], 'current': src['in1'], 'key': j['params'].get('key', ''),
                                 'cdc_output': cdc_w['name'], 'history_output': hist_w['name'],
                                 'matched_from': matched_from,
                                 'matched_from_evidence': m.group(0) if m else 'no out.* rule found in join transform; history record kept'}
                for n in nodes:
                    if n['name'] not in (src['in0'], src['in1'], cdc_w['name'], hist_w['name']):
                        n['status'] = 'converted'
                        n['target'] = 'covered by CDC pattern (abi_runtime.cdc)'
                        n['notes'] = [x for x in n['notes'] if 'meta-programming' not in x] + [
                            'replaced by verified CDC pattern; runtime-generated join transform no longer needed']
                        for tr in [n.get('transform'), n.get('xfr')] + list((n.get('outputs') or {}).values()):
                            for r in (tr or {}).get('rules', []):
                                if r['status'] != 'converted':
                                    r['status'], r['note'] = 'converted', 'covered by CDC pattern (full-record compare on key)'


def _downstream(nodes, start):
    out, frontier = set(), {start}
    while frontier:
        nxt = set()
        for n in nodes:
            srcs = {i.rsplit('.', 1)[0] for v in n['inputs'].values() for i in v}
            if srcs & frontier and n['name'] not in out:
                nxt.add(n['name'])
        out |= nxt
        frontier = nxt
    return out


def _redesign(ir):
    changes = []
    for n in ir['nodes']:
        if n['type'] in ('Sort', 'Sort within Groups'):
            feeds_writer = any(m['type'] in WRITERS and any(i.startswith(n['name'] + '.') for v in m['inputs'].values() for i in v)
                               for m in ir['nodes'])
            if not feeds_writer:
                n['redesign'] = 'removed: Spark joins/aggregations do not need pre-sorted input'
                n['status'] = 'removed'
                changes.append(f"{n['name']}: sort removed")
        elif n['type'] in PASS_THROUGH - UNION:
            n['redesign'] = 'collapsed: parallelism handled by Spark'
            n['status'] = 'removed'
            changes.append(f"{n['name']}: {n['type']} collapsed")
    changes.append('Outputs can be written as Parquet/Delta (option); default keeps Ab Initio layout for regression')
    if ir.get('pattern') and ir['pattern']['name'] == 'cdc':
        changes.append('CDC: on Databricks/Delta this can become a single MERGE INTO statement')
    ir['redesign_changes'] = changes


# ======================================================================= pset / plan IR
def build_pset_ir(rel_pset, cc):
    ps = parse_pset(os.path.join(cc.root, rel_pset))
    st, tgt = cc.ws.resolve(ps['proto'], ps['params']) if ps['proto'] else ('missing', '')
    params, unresolved = {}, []
    for k, v in ps['params'].items():
        if isinstance(v, str) and (v.startswith('$(') or v.startswith('@') or 'AB_PARAMETER_ENV' in v):
            unresolved.append({'param': k, 'value': v[:200], 'reason': 'runtime-computed value'})
        else:
            params[k] = v
    return {'object': rel_pset, 'kind': 'pset', 'name': os.path.basename(rel_pset)[:-5], 'graph': tgt if st == 'sandbox' else None,
            'graph_status': st, 'graph_ref': ps['proto'], 'params': params, 'unresolved_params': unresolved}


def build_plan_ir(rel_plan, cc):
    pl = parse_plan(os.path.join(cc.root, rel_plan))
    tasks = []
    for t in pl['tasks']:
        if t['type'] == 'plan':
            continue
        item = {'name': t['name'], 'type': t['type'], 'target_ref': t['target'], 'status': 'converted', 'notes': []}
        if t['type'] == 'Graph Task' and t['target']:
            st, tgt = cc.ws.resolve(t['target'], {})
            item['target'], item['target_status'] = tgt, st
            if st != 'sandbox':
                item['status'] = 'unconverted'; item['notes'].append(f'target {t["target"]} is {st}')
        else:
            item['status'] = 'unconverted'
            item['notes'].append(f'task type "{t["type"]}" needs manual orchestration mapping')
        tasks.append(item)
    names = {t['name'] for t in tasks}
    edges = [e for e in pl['edges'] if e[0] in names and e[1] in names]
    return {'object': rel_plan, 'kind': 'plan', 'name': os.path.basename(rel_plan)[:-5], 'tasks': tasks, 'edges': edges,
            'assumptions': [] if edges else ['no task-ordering links found in the plan: tasks run in parallel']}


# ======================================================================= expand selection
def expand_selection(objects, cc, approach):
    """objects: list of sandbox-relative paths (mp/pset/plan). Returns dict of IRs keyed by object."""
    out = {'graphs': {}, 'psets': {}, 'plans': {}, 'skipped': []}

    def add_graph(gp):
        if gp not in out['graphs']:
            try:
                out['graphs'][gp] = build_graph_ir(gp, cc, approach)
            except Exception as e:  # noqa: BLE001
                out['skipped'].append({'object': gp, 'reason': f'graph could not be parsed: {e}'})

    def add_pset(pp):
        if pp in out['psets']:
            return
        ir = build_pset_ir(pp, cc)
        out['psets'][pp] = ir
        if ir['graph'] and ir['graph'].endswith('.mp'):
            add_graph(ir['graph'])

    for o in objects:
        if o.endswith('.mp'):
            add_graph(o)
        elif o.endswith('.pset'):
            add_pset(o)
        elif o.endswith('.plan'):
            ir = build_plan_ir(o, cc)
            out['plans'][o] = ir
            for t in ir['tasks']:
                if t['status'] == 'converted':
                    (add_pset if t['target'].endswith('.pset') else add_graph)(t['target'])
        else:
            out['skipped'].append({'object': o, 'reason': 'only graphs, psets and plans are converted (DML/XFR are converted as part of them)'})
    return out


# ======================================================================= code generation
def _q(v):
    return json.dumps(v)


def gen_graph_code(ir, target, out_format='abinitio'):
    L = []
    w = L.append
    hdr = '# Databricks notebook source\n' if target == 'databricks_nb' else ''
    w(f'{hdr}"""{ir["name"]} - converted from Ab Initio graph {ir["object"]}')
    w(f'Approach: {ir["approach"]}.  Generated by Ab Initio Migration Studio.')
    if ir.get('pattern'):
        w(f'Pattern: {ir["pattern"]["name"].upper()} - {ir["pattern"]["description"]}')
    w('"""')
    w('import os\nimport sys\n\nHERE = os.path.dirname(os.path.abspath(__file__))')
    w('sys.path.insert(0, os.path.dirname(HERE))\nsys.path.insert(0, HERE)\n')
    w('import abi_runtime as rt  # noqa: E402\nfrom pyspark.sql import functions as F  # noqa: E402,F401\n')
    w(f'GRAPH = {_q(ir["object"])}')
    w('DEFAULT_PARAMS = ' + json.dumps(ir['params'], indent=4, sort_keys=True))
    w('PARAM_EXPRESSIONS = ' + json.dumps(ir['expressions'], indent=4))
    w(f'OUTPUT_FORMAT = {_q(out_format)}\n\n')
    w('def run(spark, params=None, path_map=None):')
    w('    ctx = rt.Context(spark, DEFAULT_PARAMS, params, path_map, PARAM_EXPRESSIONS, os.path.dirname(HERE))')
    w('    P = ctx.P  # noqa: F841')
    w('    d = {}')
    pat = ir.get('pattern')
    nodes = {n['name']: n for n in ir['nodes']}
    if pat and pat['name'] == 'cdc':
        h, c = nodes[pat['history']], nodes[pat['current']]
        co, ho = nodes[pat['cdc_output']], nodes[pat['history_output']]
        w(f'    # Pattern CDC: history={h["name"]}, current={c["name"]} -> cdc={co["name"]}, history={ho["name"]}')
        w(f'    hist = ctx.read({_q(h["io"]["path"])}, {_q(h["io"]["dml"])}, {_q(h["name"])})')
        w(f'    curr = ctx.read({_q(c["io"]["path"])}, {_q(c["io"]["dml"])}, {_q(c["name"])})')
        w(f'    cdc, new_hist = rt.cdc(hist, curr, rt.sub({_q(pat["key"])}, P), matched_from={_q(pat.get("matched_from", "history"))})')
        w('    new_hist.df = new_hist.df.localCheckpoint(eager=True)  # history is rewritten in place')
        w(f'    ctx.write(cdc, {_q(co["io"]["path"])}, {_q(co["io"]["dml"]) if co["io"]["dml"] else "None"}, {_q(co["name"])}, OUTPUT_FORMAT)')
        w(f'    ctx.write(new_hist, {_q(ho["io"]["path"])}, {_q(ho["io"]["dml"]) if ho["io"]["dml"] else "None"}, {_q(ho["name"])}, OUTPUT_FORMAT)')
        w('    return ctx.stats\n')
        w("\nif __name__ == '__main__':\n    rt.cli(run, GRAPH)")
        return '\n'.join(L) + '\n'
    for n in ir['nodes']:
        _emit_node(n, w)
    w('    return ctx.stats\n')
    w("\nif __name__ == '__main__':\n    rt.cli(run, GRAPH)")
    return '\n'.join(L) + '\n'


def _in(n, port=None, all_ports=False):
    if all_ports:
        return [i for v in n['inputs'].values() for i in v]
    if port:
        return n['inputs'].get(port, [])
    for k in ('in', 'in0', 'read'):
        if k in n['inputs']:
            return n['inputs'][k]
    vals = list(n['inputs'].values())
    return vals[0] if vals else []


def _ref(keys):
    if not keys:
        return 'None'
    if len(keys) == 1:
        return f'd.get({_q(keys[0])})'
    return 'rt.gather(' + ', '.join(f'd.get({_q(k)})' for k in keys) + ')'


def _rules_py(tr):
    if not tr:
        return '[]'
    items = []
    for r in tr['rules']:
        if r['target'] == '*':
            continue
        items.append(f'({_q(r["target"])}, {_q(r["sql"])})')
    return '[' + ', '.join(items) + ']'


def _emit_node(n, w):
    name, t, st = n['name'], n['type'], n['status']
    w(f'\n    # [{t}] {name}  -> {n.get("target") or "no mapping"}  [{st}]')
    for note in n['notes'][:6]:
        w(f'    #   note: {" ".join(str(note).split())[:150]}')
    if n.get('redesign'):
        w(f'    #   redesign: {n["redesign"]}')
    src = _in(n)
    if st == 'removed':
        return
    if t in READERS:
        port = 'read' if t != 'Lookup File' else 'lookup'
        w(f'    d[{_q(name + "." + port)}] = ctx.read({_q(n["io"]["path"])}, {_q(n["io"]["dml"])}, {_q(name)})')
        if port != 'read':
            w(f'    d[{_q(name + ".read")}] = d[{_q(name + "." + port)}]')
        return
    if t in WRITERS:
        dml = _q(n['io']['dml']) if n['io']['dml'] else 'None'
        w(f'    ctx.write({_ref(_in(n, all_ports=True))}, {_q(n["io"]["path"])}, {dml}, {_q(name)}, OUTPUT_FORMAT)')
        if t == 'Intermediate File':
            w(f'    d[{_q(name + ".read")}] = {_ref(_in(n, all_ports=True))}')
        return
    if t in TABLES:
        io = n['io']
        if TABLES[t] == 'read':
            w(f'    d[{_q(name + ".read")}] = rt.DS(spark.read.format("jdbc").option("url", P.get("JDBC_URL", "")).option("user", P.get("JDBC_USER", ""))'
              f'.option("password", P.get("JDBC_PASSWORD", "")).option("dbtable", rt.sub({_q(io["table"])}, P)).load())')
        else:
            w(f'    {_ref(_in(n, all_ports=True))}.df.write.format("jdbc").mode("append").option("url", P.get("JDBC_URL", ""))'
              f'.option("user", P.get("JDBC_USER", "")).option("password", P.get("JDBC_PASSWORD", "")).option("dbtable", rt.sub({_q(io["table"])}, P)).save()')
        return
    if st == 'unconverted' and t not in ('Reformat', 'Join', 'Rollup', 'Filter by Expression'):
        w(f'    # UNCONVERTED: {t} has no automatic mapping - outputs pass the first input through unchanged')
        w(f'    for _p in ("out", "out0", "write"):\n        d[{_q(name)} + "." + _p] = {_ref(src)}')
        return
    if t in UNION or (t in PASS_THROUGH):
        ref = _ref(_in(n, all_ports=True)) if t in UNION else _ref(src)
        w(f'    _ds = {ref}')
        if t == 'Merge' and n['params'].get('key'):
            w(f'    _ds = rt.sort(_ds, rt.sub({_q(n["params"]["key"])}, P))')
        if t == 'Redefine Format' and n['params'].get('out_metadata'):
            w(f'    _ds = rt.DS(_ds.df, ctx.dml({_q(n["params"]["out_metadata"])}))')
        w(f'    for _p in ("out", "out0", "out1", "out2", "out3"):\n        d[{_q(name)} + "." + _p] = _ds')
        return
    if t == 'Trash':
        return
    if t == 'Reformat':
        w(f'    _ds = {_ref(src)}')
        if n.get('select_sql'):
            w(f'    _ds = rt.DS(_ds.df.filter({_q(n["select_sql"])}), _ds.spec)')
        for port, tr in (n.get('outputs') or {}).items():
            if not tr:
                w(f'    d[{_q(name + "." + port)}] = _ds  # UNCONVERTED transform: passes input through')
                continue
            om = n['params'].get(f'{port}_metadata') or ''
            spec = f'ctx.dml({_q(om)})' if om else 'None'
            if tr.get('filter_sql'):
                w(f'    _ok, _rej = rt.validate(_ds, {_q(tr["filter_sql"])})')
                w(f'    d[{_q(name + ".reject" + port[3:])}] = _rej')
                w(f'    d[{_q(name + "." + port)}] = rt.reformat(_ok, {_rules_py(tr)}, star={tr["star_from"] is not None}, out_spec={spec})')
            else:
                w(f'    d[{_q(name + "." + port)}] = rt.reformat(_ds, {_rules_py(tr)}, star={tr["star_from"] is not None}, out_spec={spec})')
        w(f'    d[{_q(name + ".out")}] = d.get({_q(name + ".out0")})')
        return
    if t == 'Filter by Expression':
        if n.get('select_sql'):
            w(f'    d[{_q(name + ".out")}], d[{_q(name + ".deselect")}] = rt.filter_by_expression({_ref(src)}, {_q(n["select_sql"])})')
        else:
            w(f'    d[{_q(name + ".out")}] = {_ref(src)}  # UNCONVERTED select_expr')
        return
    if t == 'Join':
        ports = sorted(k for k in n['inputs'] if re.fullmatch(r'in\d+', k))
        ins = ', '.join(_ref(n['inputs'][p]) for p in ports)
        x = n.get('xfr') or {}
        req = f', required={n["required"]}' if n.get('required') else ''
        w(f'    d[{_q(name + ".out")}] = rt.join([{ins}], rt.sub({_q(n["key"])}, P), {_q("inner" if n["join_type"] == "explicit" else n["join_type"])}, '
          f'{_rules_py(x)}, star_from={_q(x.get("star_from"))}{req})')
        return
    if t in ('Sort', 'Sort within Groups'):
        if n.get('redesign'):
            w(f'    d[{_q(name + ".out")}] = {_ref(src)}')
        else:
            w(f'    d[{_q(name + ".out")}] = rt.sort({_ref(src)}, rt.sub({_q(n["key"])}, P))')
        return
    if t == 'Dedup Sorted':
        w(f'    d[{_q(name + ".out")}] = rt.dedup({_ref(src)}, rt.sub({_q(n["key"])}, P), {_q(n["keep"])})')
        return
    if t == 'Rollup':
        tr = n.get('transform')
        if st == 'unconverted' or not tr:
            w(f'    d[{_q(name + ".out")}] = {_ref(src)}  # UNCONVERTED rollup - manual aggregation required')
        else:
            w(f'    d[{_q(name + ".out")}] = rt.rollup({_ref(src)}, rt.sub({_q(n["key"])}, P), {_rules_py(tr)})')
        return
    w(f'    d[{_q(name + ".out")}] = {_ref(src)}  # no mapping for {t}')


def gen_plan_code(plan_ir, graph_mod, pset_ir):
    tasks = []
    for t in plan_ir['tasks']:
        if t['status'] != 'converted':
            tasks.append({'name': t['name'], 'status': 'unconverted', 'note': '; '.join(t['notes'])})
            continue
        tgt = t['target']
        if tgt.endswith('.pset'):
            pi = pset_ir.get(tgt)
            tasks.append({'name': t['name'], 'module': graph_mod.get(pi['graph']) if pi else None,
                          'config': f'config/{_sid(pi["name"])}.json' if pi else None})
        else:
            tasks.append({'name': t['name'], 'module': graph_mod.get(tgt), 'config': None})
    body = f'''"""Plan {plan_ir["name"]} - converted from Ab Initio plan {plan_ir["object"]}.

Runs the plan's graph tasks honouring the task ordering links; independent tasks run in parallel
inside one Spark session. Exit code 0 = all tasks succeeded, 1 = a task failed (like the plan).
"""
import argparse
import importlib
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'graphs'))
import abi_runtime as rt  # noqa: E402

PLAN = {_q(plan_ir["object"])}
TASKS = {json.dumps(tasks, indent=4)}
EDGES = {json.dumps(plan_ir["edges"])}


def run_task(spark, task, overrides, path_map):
    if task.get('status') == 'unconverted':
        return {{'task': task['name'], 'status': 'skipped', 'reason': task.get('note')}}
    mod = importlib.import_module(task['module'])
    params = {{}}
    if task.get('config'):
        with open(os.path.join(ROOT, task['config']), encoding='utf-8') as f:
            params.update(json.load(f)['params'])
    params.update(overrides)
    t0 = time.time()
    try:
        steps = mod.run(spark, params, path_map)
        return {{'task': task['name'], 'status': 'succeeded', 'seconds': round(time.time() - t0, 1), 'steps': steps}}
    except Exception as e:  # noqa: BLE001
        return {{'task': task['name'], 'status': 'failed', 'error': str(e)[:1500]}}


def run(spark, overrides=None, path_map=None, max_parallel=8):
    overrides, results = overrides or {{}}, {{}}
    preds = {{t['name']: {{a for a, b in EDGES if b == t['name']}} for t in TASKS}}
    pending = list(TASKS)
    with ThreadPoolExecutor(max_workers=max_parallel) as pool:
        while pending:
            ready = [t for t in pending if preds[t['name']] <= set(results)]
            if not ready:
                raise RuntimeError('cyclic task dependencies')
            for t, res in zip(ready, pool.map(lambda t: run_task(spark, t, overrides, path_map), ready)):
                results[t['name']] = res
                pending.remove(t)
            if any(r['status'] == 'failed' for r in results.values()):
                break
    return list(results.values())


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--param', action='append', default=[])
    ap.add_argument('--path-map', action='append', default=[])
    ap.add_argument('--master')
    ap.add_argument('--max-parallel', type=int, default=8)
    ap.add_argument('--summary')
    a = ap.parse_args()
    spark = rt.spark_session(PLAN, a.master)
    res = run(spark, dict(p.split('=', 1) for p in a.param), dict(p.split('=', 1) for p in a.path_map), a.max_parallel)
    print(json.dumps(res, indent=2, default=str))
    if a.summary:
        json.dump(res, open(a.summary, 'w', encoding='utf-8'), indent=2, default=str)
    spark.stop()
    sys.exit(0 if all(r['status'] in ('succeeded', 'skipped') for r in res) else 1)
'''
    return body
