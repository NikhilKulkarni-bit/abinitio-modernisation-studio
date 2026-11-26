"""Low-level readers for Ab Initio sandbox files (flattened .mp/.plan text, .pset, .project.pset)."""
import collections
import os
import re

EXTS = 'mp|pset|plan|xfr|dml|ksh|sql|dbc|rset|rule|appconf|apptempl|mgi|xsd|py|sh|cfg'
KIND = {'mp': 'graph', 'plan': 'plan', 'pset': 'pset', 'xfr': 'xfr', 'dml': 'dml', 'ksh': 'ksh', 'sql': 'sql',
        'dbc': 'dbc', 'rset': 'ruleset', 'rule': 'rule', 'appconf': 'appconf', 'apptempl': 'apptempl', 'mgi': 'mgi',
        'xsd': 'xsd'}
REF_RE = re.compile(r'(\$\{?[A-Za-z_][A-Za-z0-9_]*\}?(?:/[A-Za-z0-9_.\-${}\\ ]*?)*/[A-Za-z0-9_.\-${}\\]+\.(?:' + EXTS + r'))(?![A-Za-z0-9_])')
ABS_RE = re.compile(r'(?<![A-Za-z0-9_}$.\-])((?:/[A-Za-z0-9_.\-]+)+/[A-Za-z0-9_.\-]+\.(?:' + EXTS + r'))(?![A-Za-z0-9_])')
REC_SPLIT = re.compile(r'\n(?=\{\d+\|XXG[A-Za-z_]+\|\d+\|)')
REC_HEAD = re.compile(r'\{\d+\|XXG([A-Za-z_]+)\|(\d+)\|')
PARAM_RE = re.compile(r'\{30001002\|XXparameter\|([^|]*)\|(.*?)\|(\d+)\|(\d+)\|([^|]*)\|', re.S)
DS_RE = re.compile(r'variable _interp_\("(\w+)", "\w+"\) map_dataset \d+ mapping \[record dataset_path _interp_\("((?:[^"\\]|\\.)*)", "\w+"\) create_update \d+ is_db (\d)')


def rd(p):
    with open(p, encoding='utf-8', errors='replace') as f:
        return f.read()


def ext(p):
    b = os.path.basename(p)
    return b.rsplit('.', 1)[1].lower() if '.' in b.lstrip('.') else ''


def kind_of(p):
    return KIND.get(ext(p), ext(p) or 'file')


def clean(s):
    return s.replace('\\{', '{').replace('\\}', '}').replace('\\|', '|').replace('\\\\', '\\')


def subst(s, params, depth=5):
    for _ in range(depth):
        n = re.sub(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)',
                   lambda m: params.get(m.group(1) or m.group(2), m.group(0)), s)
        if n == s:
            break
        s = n
    return s


def is_static(v):
    return 'AB_PARAMETER_ENV' not in v and '$(' not in v and '$[' not in v and not v.startswith('@')


def refs_in(text):
    t = clean(text)
    out = set(REF_RE.findall(t))
    for a in ABS_RE.findall(t):
        if not any(a in o for o in out):
            out.add(a)
    return out


def parse_records(text):
    recs = []
    for r in REC_SPLIT.split(text):
        m = REC_HEAD.match(r.lstrip())
        if m:
            recs.append((m.group(1), int(m.group(2)), r))
    return recs


def params_of(rec):
    d = collections.OrderedDict()
    for m in PARAM_RE.finditer(rec):
        name, val, flags = m.group(1), m.group(2), m.group(5)
        if name not in d:
            d[name] = (val, flags)
    return d


def rel(rec):
    m = re.match(r'\s*\{\d+\|XXG\w+\|\d+\|\d+\|\d+\|\d+\|\{(.*?)\|?\}(\d+)\|(\d+)\|\}', rec, re.S)
    return (m.group(1), int(m.group(2)), int(m.group(3))) if m else None


def comp_type(proto):
    b = os.path.basename(clean(proto).replace('\\', '/'))
    return re.sub(r'\.(mpc|mdc|mp)$', '', b).replace('_', ' ')


SKIP_PARAMS = ('Layout', 'eme_dataset_mapping')


def parse_graph(path):
    """Graph structure: params, components (all nesting levels), flows, datasets, refs."""
    text = rd(path)
    recs = parse_records(text)
    by_id = {i: (t, r) for t, i, r in recs if '_' not in t}
    rels = [(t, rel(r)) for t, i, r in recs if t.count('_') >= 2]
    root = next((i for t, i, r in recs if t == 'graph'), None)
    gparams = params_of(by_id[root][1].split('}}@')[0]) if root else {}
    pvals = {k: clean(v[0]) for k, v in gparams.items()}
    children = collections.defaultdict(list)
    vname, port, flow_src, flow_dst, flow_graph = {}, {}, {}, {}, {}
    for t, r in rels:
        if not r:
            continue
        if t == 'graph_vertex_vertex':
            children[r[1]].append(r[2]); vname[r[2]] = r[0]
        elif t in ('vertex_oport_oport', 'vertex_iport_iport'):
            port[r[2]] = (r[1], r[0])
        elif t == 'oport_dst_flow':
            flow_src[r[2]] = r[1]
        elif t == 'iport_src_flow':
            flow_dst[r[2]] = r[1]
        elif t == 'graph_flow_flow':
            flow_graph[r[2]] = r[1]
    comps, subgraphs, linked, fullname = [], [], [], {root: ''}

    def walk(gid, depth, prefix):
        for c in children.get(gid, []):
            t, r = by_id.get(c, ('?', ''))
            ps = params_of(r.split('}}@')[0] if t == 'graph' else r)
            proto = clean(ps['!prototype_path'][0]) if '!prototype_path' in ps else ''
            name = prefix + vname.get(c, str(c))
            fullname[c] = name
            ctype = comp_type(proto) if proto else comp_type(clean(ps['mpname'][0])) if ps.get('mpname') else (
                'Embedded subgraph' if t == 'graph' else t)
            if ctype == 'pvertex':
                m = re.search(r'\|([^|{}]*)\|Ab Initio Software\|', r)
                ctype = 'Unidentified component'
                if m and m.group(1).strip():
                    ps.setdefault('description', [m.group(1).strip()])
            dsets = [(d, clean(p), isdb == '1') for d, p, isdb in DS_RE.findall(r)] if t != 'graph' else []
            cparams = {k: clean(v[0]) for k, v in ps.items() if not k.startswith(('!', '_')) and k not in SKIP_PARAMS}
            comps.append({'name': name, 'type': ctype, 'proto': proto, 'depth': depth, 'kind': t,
                          'parent': prefix.rstrip('/'), 'params': cparams, 'datasets': dsets})
            if proto and not re.match(r'\$\{?AB_(HOME|COMPONENTS)', proto) and not re.match(r'[A-Za-z]:', proto) and proto.endswith('.mp'):
                linked.append(proto)
            if t == 'graph' or children.get(c):
                subgraphs.append(name); walk(c, depth + 1, name + '/')
    if root:
        walk(root, 0, '')
        has_parent = {c for cs in children.values() for c in cs}
        for t, i, r in recs:
            if t == 'graph' and i != root and i not in has_parent and i not in fullname and children.get(i):
                fullname[i] = ''
                walk(i, 0, '')
    flows = []
    for f, sp in flow_src.items():
        o, i = port.get(sp), port.get(flow_dst.get(f))
        if not o or not i:
            continue
        flows.append({'src': fullname.get(o[0], str(o[0])), 'sport': o[1].split('|')[-1], 'sport_id': sp,
                      'dst': fullname.get(i[0], str(i[0])), 'dport': i[1].split('|')[-1], 'dport_id': flow_dst[f],
                      'graph': fullname.get(flow_graph.get(f), '')})
    datasets = [(d, clean(p), isdb == '1') for d, p, isdb in DS_RE.findall(text)]
    ver = re.search(r'!ab_compatibility\|([^|]+)\|', text)
    gname_m = re.search(r'\}\}@0\|@0\|0\|0\|0\|0\|0\|0\|([^|]*)\|([^|]*)\|', text)
    return dict(path=path, root_name=gname_m.group(1) if gname_m else '', author=gname_m.group(2) if gname_m else '',
                version=ver.group(1) if ver else '',
                params={k: v for k, v in pvals.items() if not k.startswith(('_', '!')) and 'H' not in gparams[k][1]},
                all_params=pvals, comps=comps, subgraphs=subgraphs, linked=linked,
                flows=flows, nflows=sum(1 for f in flows if f['graph'] == ''), datasets=datasets,
                dbcs=sorted(set(clean(x) for x in re.findall(r'XXparameter\|dbc_file\|([^|]+)\|', text))),
                tables=sorted(set(clean(x) for x in re.findall(r'XXparameter\|table\|([^|]+)\|', text))),
                refs=sorted(refs_in(text)))


def parse_plan(path):
    text = rd(path)
    tasks, edges = [], []
    for t, i, r in parse_records(text):
        if t in ('task', 'conditionaltask', 'plan'):
            ps = params_of(r)
            nm = re.search(r'\}\}@([^|@]*)\|@@\{0\|\}', r)
            proto = clean(ps['!prototype_path'][0]) if '!prototype_path' in ps else ''
            tgt = ''
            for k in ('ab_task_graph', 'ab_task_plan', 'ab_graph', 'ab_plan', 'ab_task_program', 'ab_executable', 'ab_task_script_path'):
                if k in ps and not ps[k][0].startswith('@'):
                    tgt = clean(ps[k][0]); break
            tparams = {k: clean(v[0]) for k, v in ps.items() if k.startswith('ab_') and not v[0].startswith('@')}
            tasks.append({'id': i, 'name': nm.group(1) if nm else '', 'type': comp_type(proto).replace('.task', '') if proto else t,
                          'target': tgt, 'params': tparams})
        if t == 'task_prior_task':
            m = re.search(r'\{0\|(.*?)\|\.5', r)
            if m:
                edges.append(m.group(1))
    pairs = []
    for e in edges:
        q = re.findall(r'"([^"]*)"', e)
        if len(q) == 2:
            pairs.append(q)
    return dict(path=path, tasks=[x for x in tasks if x['name'] or x['target']], edges=edges, order=pairs,
                refs=sorted(refs_in(text)))


def parse_pset(path):
    proto, base, vals = '', '', {}
    for l in rd(path).splitlines():
        f = l.split('|')
        if len(f) < 5:
            continue
        if f[0] == '!prototype':
            proto = f[4]
        elif f[0] == '!base':
            base = f[4]
        elif not f[0].startswith('!'):
            vals[f[0]] = '|'.join(f[4:])
    return dict(path=path, proto=proto, base=base, params=vals, refs=sorted(refs_in(rd(path))))


def project_info(root):
    """Project name and parameter -> relative dir map from .project.pset."""
    pp = os.path.join(root, '.project.pset')
    name, varmap, eme = os.path.basename(os.path.normpath(root)), {}, ''
    if os.path.exists(pp):
        lines = [l.split('|') for l in rd(pp).splitlines()]
        for f in lines:
            if len(f) >= 5 and f[0] == 'PREFIX' and f[4]:
                name = f[4]
            if len(f) >= 5 and f[0] == '!rel_loc_param' and f[4].endswith('_REL_LOC'):
                name = f[4][:-8]
        dirvar = name + '_DIR'
        for f in lines:
            if len(f) >= 5 and f[4].startswith('$' + dirvar + '/'):
                varmap[f[0]] = f[4][len(dirvar) + 2:]
            elif len(f) >= 5 and f[4] == '$' + dirvar:
                varmap[f[0]] = ''
        varmap[dirvar] = ''
    sp = os.path.join(root, '.sandbox.pset')
    if os.path.exists(sp):
        m = re.search(r'!eme_project_path\|[^|]*\|\|\|(\S+)', rd(sp))
        eme = m.group(1) if m else ''
    varmap.setdefault('PROJECT_DIR', '')
    return name, varmap, eme
