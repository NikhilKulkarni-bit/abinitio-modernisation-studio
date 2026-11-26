"""Sandbox analysis: inventory, dependencies, gaps, external projects, dataset catalogue, lineage."""
import collections
import os
import posixpath
import re

from .abi import (KIND, clean, ext, is_static, kind_of, parse_graph, parse_plan, parse_pset, project_info, rd,
                  refs_in, subst)

ROLE_BY_TYPE = {
    'Input File': 'Input', 'Read Multiple Files': 'Input', 'Read Multiple Multifiles': 'Input', 'Read JSON': 'Input',
    'Read Excel': 'Input', 'Read HDFS': 'Input', 'Read Hadoop Files': 'Input', 'Read Separated Values': 'Input',
    'Input Table': 'Input (table)', 'Unload Category': 'Input (table)', 'Input Mongo DB': 'Input (NoSQL)',
    'Lookup File': 'Lookup', 'Lookup Template': 'Lookup', 'Write Block Compressed Lookup': 'Lookup (written)',
    'Write Lookup': 'Lookup (written)', 'Intermediate File': 'Intermediate',
    'Output File': 'Output', 'Write Multiple Files': 'Output', 'Write Excel': 'Output', 'Write HDFS': 'Output',
    'Write Hadoop Files': 'Output', 'Output Table': 'Output (table)', 'Update Table': 'Output (table)',
    'Update Mongo DB': 'Output (NoSQL)', 'Continuous Update Mongo DB': 'Output (NoSQL)',
    'Subscribe': 'Input (queue)', 'Batch Subscribe': 'Input (queue)', 'RPC Subscribe': 'Input (queue)',
    'Publish': 'Output (queue)', 'RPC Publish': 'Output (queue)', 'Run SQL': 'SQL', 'Call Web Service': 'Web service',
}
DIR_SUFFIX = r'_(XFR|DML|MP|BIN|COMPONENTS|RUN|PSET|PLAN|SQL|DB|RSET|DIR|RESOURCE|SERIAL|MFS|LOOKUP|TEMP|DATA|REJECT|ERROR|LOG)$'
STD_ENV = {'AI_DML', 'AI_XFR', 'AI_MP', 'AI_BIN', 'AI_SERIAL', 'AI_MFS', 'AI_DB', 'AI_RUN', 'AI_PSET', 'AI_PLAN', 'AI_SQL',
           'AI_LOOKUP', 'AI_TEMP', 'AI_SERIAL_LOOKUP', 'AI_MFS_LOOKUP', 'AI_SERIAL_TEMP', 'AI_SERIAL_ERROR'}


class Workspace:
    """Primary sandbox plus optional extra sandboxes (common projects) used to resolve references."""

    def __init__(self, root, extra_roots=()):
        self.projects = []
        for i, r in enumerate([root, *extra_roots]):
            name, varmap, eme = project_info(r)
            self.projects.append({'name': name, 'root': os.path.abspath(r), 'varmap': varmap, 'eme': eme, 'primary': i == 0})
        self.primary = self.projects[0]

    def key(self, proj, relpath):
        return relpath if proj['primary'] else f"{proj['name']}::{relpath}"

    def abspath(self, key):
        if '::' in key:
            pn, rp = key.split('::', 1)
            proj = next(p for p in self.projects if p['name'] == pn)
        else:
            proj, rp = self.primary, key
        return os.path.join(proj['root'], rp)

    def resolve(self, ref, params=None):
        """(status, target) with status in sandbox|missing|external|builtin|dynamic."""
        r = clean(ref)
        allvars = {v for p in self.projects for v in p['varmap']}
        if params:
            r = subst(r, {k: v for k, v in params.items() if k not in allvars and is_static(v)})
        m = re.match(r'\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?(/.*)?$', r)
        if m:
            var, rest = m.group(1), (m.group(2) or '')
            if var in ('AB_HOME', 'AB_COMPONENTS'):
                return 'builtin', r
            for proj in self.projects:
                if var in proj['varmap']:
                    p = posixpath.normpath((proj['varmap'][var] + rest).lstrip('/'))
                    if '$' in p or '*' in p:
                        return 'dynamic', p
                    return ('sandbox' if os.path.exists(os.path.join(proj['root'], p)) else 'missing'), self.key(proj, p)
            return 'external', r
        if r.startswith('/'):
            for proj in self.projects:
                mm = re.search(r'/' + re.escape(proj['name']) + r'/(.*)$', r)
                if mm:
                    p = posixpath.normpath(mm.group(1).replace('\\', '/'))
                    return ('sandbox' if os.path.exists(os.path.join(proj['root'], p)) else 'missing'), self.key(proj, p)
        if '$' in r:
            return 'dynamic', r
        return 'external', r


def _walk_files(root):
    out = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in ('__MACOSX',)]
        for f in fn:
            out.append(os.path.relpath(os.path.join(dp, f), root).replace(os.sep, '/'))
    return sorted(out)


def analyze(root, extra_roots=(), progress=None):
    ws = Workspace(root, extra_roots)
    say = progress or (lambda *_: None)
    files = _walk_files(root)
    extra_files = {p['name']: _walk_files(p['root']) for p in ws.projects[1:]}
    inventory = collections.Counter(); bydir = collections.defaultdict(collections.Counter)
    for p in files:
        e = ext(p) or '(none)'
        inventory[e] += 1
        bydir[p.split('/')[0] if '/' in p else '(root)'][e] += 1
    here = os.getcwd()
    os.chdir(root)
    try:
        say('Parsing graphs')
        graphs = {}
        for p in files:
            if ext(p) == 'mp':
                try:
                    graphs[p] = parse_graph(p)
                except Exception as e:  # keep going on odd files
                    graphs[p] = dict(path=p, error=str(e), comps=[], flows=[], datasets=[], params={}, all_params={},
                                     subgraphs=[], linked=[], refs=[], dbcs=[], tables=[], version='', root_name='', author='', nflows=0)
        say('Parsing plans and psets')
        plans = {p: parse_plan(p) for p in files if ext(p) == 'plan'}
        psets = {p: parse_pset(p) for p in files if ext(p) == 'pset' and not os.path.basename(p).startswith('.')}
        say('Resolving dependencies')
        edges = set()

        def add(src, ref, relname, params=None):
            st, tgt = ws.resolve(ref, params)
            if st != 'builtin' and tgt != src:
                edges.add((src, tgt, relname, st))

        def relname_for(tgt):
            return 'uses ' + KIND.get(ext(tgt), ext(tgt))

        for p, g in graphs.items():
            for l in set(g['linked']):
                add(p, l, 'subgraph', g['params'])
            for r in g['refs']:
                if r not in g['linked']:
                    add(p, r, relname_for(ws.resolve(r, g['params'])[1]), g['params'])
        for p, pl in plans.items():
            for t in pl['tasks']:
                if t['target']:
                    add(p, t['target'], 'runs ' + KIND.get(ext(clean(t['target'])), 'task'))
            for r in pl['refs']:
                add(p, r, relname_for(ws.resolve(r)[1]))
        for p, ps in psets.items():
            if ps['proto']:
                add(p, ps['proto'], 'instantiates')
            for r in ps['refs']:
                if r != ps['proto']:
                    add(p, r, relname_for(ws.resolve(r)[1]), ps['params'])
        deployed = {}
        texts = {}
        for p in files:
            e = ext(p)
            if e in ('ksh', 'xfr', 'dml', 'appconf', 'apptempl', 'sql', 'rset', 'rule', 'mgi') or (p.startswith('bin/') and not e):
                t = rd(p); texts[p] = t
                if e == 'ksh':
                    m = re.search(r'Deployed execution script for (graph|plan) (\S+)', t)
                    if m:
                        deployed[p] = m.group(2)
                        nm = m.group(2).replace('%20', ' ')
                        cand = [g for g in graphs if os.path.basename(g)[:-3] == nm] or \
                               [g for g in graphs if graphs[g]['root_name'] == nm] or \
                               [g for g in plans if os.path.basename(g)[:-5] == m.group(2)]
                        edges.add((p, cand[0] if cand else f'(not in sandbox) {m.group(2)}', 'deployed script of',
                                   'sandbox' if cand else 'missing'))
                        continue
                for r in refs_in(t):
                    add(p, r, ('includes ' if e in ('xfr', 'dml') else 'uses ') + KIND.get(ext(ws.resolve(r)[1]), ext(r)))
        edges = sorted(edges)
        say('Finding gaps')
        indeg = collections.Counter(d for s, d, r, st in edges if st == 'sandbox' and not r.startswith('deployed'))
        alltext = {p: (texts.get(p) or rd(p)) for p in files
                   if ext(p) in ('mp', 'plan', 'pset', 'ksh', 'appconf', 'apptempl', 'xfr', 'dml') or p.startswith('bin/')}
        orphans = []
        for p in files:
            e = ext(p)
            if e not in ('mp', 'pset', 'xfr', 'dml', 'plan', 'dbc') or indeg[p]:
                continue
            b = os.path.basename(p)
            ment = [q for q, t in alltext.items() if q != p and q not in deployed and b in t]
            orphans.append((p, KIND.get(e, e), 'name mentioned (dynamic/indirect)' if ment else 'no reference found',
                            ', '.join(sorted(ment)[:5])))
        missing = [(s, d, r) for s, d, r, st in edges if st == 'missing']
        ext_detail = collections.defaultdict(set)
        for s, d, r, st in edges:
            if st == 'external':
                var = re.match(r'\$\{?([A-Za-z_][A-Za-z0-9_]*)', d)
                key = ('$' + var.group(1)) if var else ('/' + d.split('/')[1] if d.startswith('/') else d)
                ext_detail[key].add((s, d))
        needed = _needed_projects(ext_detail, edges, ws)
        hardcoded = sorted({s for s, d, r, st in edges if d.startswith('/')} |
                           {p for p, ps in psets.items() if any(v.startswith('/') for v in ps['params'].values())})
        say('Building dataset catalogue and lineage')
        catalogue = _dataset_catalogue(graphs, psets, ws)
        lineage = _lineage(catalogue)
    finally:
        os.chdir(here)
    versions = collections.Counter(g.get('version') or 'unknown' for g in graphs.values())
    comp_types = collections.Counter(c['type'] for g in graphs.values() for c in g['comps'] if c['kind'] != 'graph')
    return dict(project=ws.primary['name'], eme=ws.primary['eme'], root=ws.primary['root'],
                projects=[{k: p[k] for k in ('name', 'root', 'eme', 'primary')} for p in ws.projects],
                extra_files=extra_files, varmap=ws.primary['varmap'],
                inventory=dict(inventory), bydir={k: dict(v) for k, v in bydir.items()},
                graphs=graphs, plans=plans, psets=psets, edges=edges, orphans=orphans, missing=missing,
                external={k: len(v) for k, v in ext_detail.items()},
                ext_detail={k: sorted(v) for k, v in ext_detail.items()}, needed=needed, hardcoded=hardcoded,
                catalogue=catalogue, lineage=lineage, deployed=deployed, files=files,
                versions=dict(versions), comp_types=dict(comp_types))


def _needed_projects(ext_detail, edges, ws):
    """Group unresolved references into the sandboxes / environments the user still has to provide."""
    groups = collections.OrderedDict()
    for key, items in sorted(ext_detail.items(), key=lambda kv: -len(kv[1])):
        var = key[1:] if key.startswith('$') else ''
        if var:
            base = re.sub(DIR_SUFFIX, '', var)
            if var in STD_ENV or var.startswith('AI_'):
                what, kind = 'Standard environment (stdenv) / AI_* parameters', 'environment'
            elif var in ('HOME', 'SANDBOX', 'SANDBOX_PATH', '_ab_invoke_project_loc') or var.startswith('_ab'):
                what, kind = 'Runtime / user environment variable', 'runtime'
            elif base == ws.primary['name']:
                what, kind = f'Parameter of this project not defined in .project.pset ({base})', 'parameter'
            elif base != var or var.endswith('_DIR'):
                what, kind = f'Common project / sandbox "{base}"', 'sandbox'
            else:
                what, kind = 'Parameter defined outside this sandbox', 'parameter'
        else:
            what, kind = f'Hard-coded path under {key}', 'hard-coded path'
        g = groups.setdefault(what, {'needed': what, 'kind': kind, 'parameters': set(), 'references': 0,
                                     'objects': set(), 'examples': []})
        if var:
            g['parameters'].add('$' + var)
        g['references'] += len(items)
        for s, d in items:
            g['objects'].add(s)
            if len(g['examples']) < 8 and d not in g['examples']:
                g['examples'].append(d)
    out = []
    for g in groups.values():
        out.append({**g, 'parameters': ', '.join(sorted(g['parameters'])), 'objects': sorted(g['objects']),
                    'objects_count': len(g['objects'])})
    resolved = [ {'project': p['name'], 'references_resolved': sum(1 for s, d, r, st in edges if d.startswith(p['name'] + '::'))}
                 for p in ws.projects[1:]]
    return {'groups': out, 'resolved_by_extra': resolved}


def _meta_of(comp, params, ws):
    for k in ('read_metadata', 'write_metadata', 'metadata', 'out_metadata', 'in_metadata'):
        v = comp['params'].get(k)
        if v:
            v = subst(v, params)
            if v.strip().startswith(('record', 'begin', 'include', 'type')) or '\n' in v:
                return 'embedded DML', v
            st, tgt = ws.resolve(v, params)
            return tgt, v
    return '', ''


def _dataset_catalogue(graphs, psets, ws):
    rows = []
    proj = ws.primary['name']
    contexts = [(g, g, graphs[g]['params']) for g in graphs]
    for p, ps in psets.items():
        st, g = ws.resolve(ps['proto']) if ps['proto'] else ('', '')
        if st == 'sandbox' and g in graphs:
            contexts.append((p, g, {**graphs[g]['params'], **ps['params']}))
    for owner, g, params in contexts:
        sp = {k: v for k, v in params.items() if is_static(v)}
        for c in graphs[g]['comps']:
            role = ROLE_BY_TYPE.get(c['type'])
            dsets = c.get('datasets') or []
            if not role and not dsets:
                continue
            dml, dml_raw = _meta_of(c, sp, ws)
            for d, raw, isdb in (dsets or [('', c['params'].get('table', '') or c['params'].get('filename', ''), False)]):
                rr = role or ('Output' if d == 'write' else 'Input')
                if d == 'read' and rr.startswith('Output'):
                    continue
                if d == 'write' and (rr.startswith('Input') or rr == 'Lookup'):
                    continue
                res = subst(raw, sp).strip()
                dyn = re.search(r'\$\{?(?!' + re.escape(proj) + r'_|AI_)[A-Za-z_]', res)
                status = 'static' if res and not dyn and is_static(res) else 'runtime-built'
                rows.append({'object': owner, 'graph': g, 'via_pset': owner != g, 'component': c['name'],
                             'component_type': c['type'], 'role': rr, 'access': d or ('read' if rr.startswith(('Input', 'Lookup')) else 'write'),
                             'path_in_graph': raw, 'resolved_path': res, 'path_status': status, 'is_db': isdb,
                             'table': c['params'].get('table', ''), 'dbc': c['params'].get('dbc_file', ''),
                             'dml': dml, 'dml_param': dml_raw})
    return rows


def _lineage(catalogue):
    writers = collections.defaultdict(set); readers = collections.defaultdict(set)
    for r in catalogue:
        res = r['resolved_path']
        if r['path_status'] != 'static' or not res or res == '/dev/null' or '/' not in res:
            continue
        (writers if r['access'] == 'write' else readers)[res].add(r['object'])
    out = []
    for ds in sorted(set(writers) & set(readers)):
        for w in sorted(writers[ds]):
            for rd_ in sorted(readers[ds]):
                if w != rd_:
                    out.append((w, rd_, ds))
    return out
