"""Ab Initio Modernisation Studio - executive UI.

Analysis runs when a sandbox is loaded. Conversion, test data, local runs and regression each run only when
the user presses that action's button."""
import collections
import datetime
import html
import io
import json
import os
import re
import shutil
import sys
import zipfile

import pandas as pd
import streamlit as st
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import themes  # noqa: E402
from engine import analyzer, chat, convert, explorer, kb, package, profile, recon, runner, testdata  # noqa: E402

WORK = os.environ.get('STUDIO_WORK', os.path.join(os.path.expanduser('~'), 'abi_studio_work'))
os.makedirs(WORK, exist_ok=True)
TARGET_SHORT = {'pyspark_onprem': 'PySpark on-prem', 'pyspark_aws': 'PySpark on AWS', 'databricks': 'Databricks', 'pattern_ops': 'Pattern Ops'}
APPROACH_SHORT = {'like_for_like': 'Like-for-like', 'redesign': 'Redesign'}
MODE_SHORT = {'migration': 'Migration-driven', 'spec': 'Spec-driven'}
PLUMBING = convert.PASS_THROUGH | {'Sort', 'Sort within Groups', 'Checkpointed Sort'}
SS = st.session_state

st.set_page_config(page_title='Ab Initio Modernisation Studio', page_icon='◆', layout='wide', initial_sidebar_state='collapsed')
if SS.get('theme') not in themes.THEMES:
    SS.theme = st.query_params.get('theme') if st.query_params.get('theme') in themes.THEMES else themes.current()
THEME = themes.THEMES[SS.theme]
st.html(themes.css(SS.theme))


# ---------------------------------------------------------------- helpers
def bar(data, x, y, height):
    import altair as alt
    ch = alt.Chart(data).mark_bar(color=THEME['accent'], cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X(f'{x}:N', sort=None, title=None), y=alt.Y(f'{y}:Q', title=y), tooltip=[x, y]).properties(height=height)
    ch = ch.configure(background='transparent').configure_view(stroke=None).configure_axis(
        labelColor=THEME['muted'], titleColor=THEME['muted'], gridColor=THEME['line'], domainColor=THEME['line'], tickColor=THEME['line'])
    st.altair_chart(ch, width='stretch', theme=None)


def hero(title, sub, big=False):
    n, (stage, _, _) = next(((n, x) for n, x in enumerate(STAGES, 1) if SS.page in x[2]), (1, STAGES[0]))
    st.markdown(f'<div class="hero{" big" if big else ""}"><div class="eyebrow">Step {n:02d} &middot; {html.escape(stage)}</div>'
                f'<h1>{html.escape(title)}</h1><p>{html.escape(sub)}</p></div>', unsafe_allow_html=True)


def cards(items, cols=None):
    cs = st.columns(cols or len(items))
    for c, it in zip(cs, items):
        v, l = it[0], it[1]
        s = it[2] if len(it) > 2 else ''
        cls = it[3] if len(it) > 3 else ''
        c.markdown(f'<div class="card {cls}"><div class="v">{v}</div><div class="l">{html.escape(l)}</div>'
                   f'<div class="s">{html.escape(s)}</div></div>', unsafe_allow_html=True)


def df(rows, **kw):
    d = pd.DataFrame(rows)
    st.dataframe(d, hide_index=True, width='stretch', **kw)
    return d


def goto(p):
    SS.page = p
    st.rerun()


def need_analysis():
    if 'a' not in SS:
        st.info('Load and analyse a sandbox on the **Home** page first.')
        if st.button('Go to Home'):
            goto(PAGES[0])
        st.stop()
    return SS.a


def kind(p):
    return explorer.kind(p)


def safe_extract(data, dest):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for m in z.infolist():
            target = os.path.realpath(os.path.join(dest, m.filename))
            if not target.startswith(os.path.realpath(dest) + os.sep) and target != os.path.realpath(dest):
                raise ValueError(f'unsafe path in archive: {m.filename}')
        z.extractall(dest)


def find_root(d):
    best = None
    for dp, dns, fns in os.walk(d):
        dns[:] = [x for x in dns if not x.startswith('__MACOSX')]
        score = ('.project.pset' in fns) * 3 + ('.air-project-parameters' in fns) * 3 + ('mp' in dns) * 2 + ('pset' in dns) + ('dml' in dns)
        if score and (best is None or score > best[0] or (score == best[0] and len(dp) < len(best[1]))):
            best = (score, dp)
    return best[1] if best else d


def load_sandbox(root, extras, label):
    with st.status(f'Analysing {label} - reading files only, nothing is executed', expanded=True) as s:
        log = st.empty()
        msgs = []

        def prog(*m):
            msgs.append(' '.join(str(x) for x in m)); log.write(msgs[-1])
        a = analyzer.analyze(root, extras, progress=prog)
        ws = analyzer.Workspace(root, extras)
        s.update(label=f'Analysis of {a["project"]} complete', state='complete', expanded=False)
    for k in ('preview', 'spec_edits', 'spec_ok', 'conversions', 'tdata', 'runs', 'recon', 'chat'):
        SS.pop(k, None)
    SS.a, SS.ws, SS.cc, SS.root, SS.extras = a, ws, convert.ConversionContext(a, ws), root, list(extras)
    SS.loaded_at = datetime.datetime.now().strftime('%d %b %Y %H:%M')


def graph_users(a):
    u = collections.defaultdict(list)
    for s, d, r, st_ in a['edges']:
        u[d].append(s)
    return u


def dot_neigh(a, center, depth=1, up=True, down=True, limit=80):
    out, inc = collections.defaultdict(set), collections.defaultdict(set)
    for s, d, r, st_ in a['edges']:
        out[s].add((d, r, st_)); inc[d].add((s, r, st_))
    seen, frontier, edges = {center}, [center], set()
    for _ in range(depth):
        nxt = []
        for n in frontier:
            if down:
                for d, r, st_ in out[n]:
                    edges.add((n, d, r, st_))
                    if d not in seen: seen.add(d); nxt.append(d)
            if up:
                for s, r, st_ in inc[n]:
                    edges.add((s, n, r, ''))
                    if s not in seen: seen.add(s); nxt.append(s)
        frontier = nxt[:limit]
    return seen, list(edges)[:limit * 2]


COL = {'plan': '#f4b183', 'pset': '#ffe699', 'graph': '#9dc3e6', 'xfr': '#a9d18e', 'dml': '#d5c4ef', 'dbc': '#f8cbad', 'ksh': '#d9d9d9',
       'appconf': '#b4c7e7', 'apptempl': '#8faadc', 'ruleset': '#c6e0b4', 'mgi': '#eeeeee', 'external': '#f2f2f2', 'dataset': '#ffffff'}


def q(s):
    return '"' + str(s).replace('\\', '\\\\').replace('"', '\\"') + '"'


def dot_from(nodes, edges, center=None, rankdir='LR', missing=()):
    L = [f'digraph G {{ rankdir={rankdir}; bgcolor="transparent"; node [shape=box style="rounded,filled" fontname="Helvetica" fontsize=10];'
         ' edge [fontname="Helvetica" fontsize=8 color="#7a8aa0"];']
    for n in nodes:
        k = kind(n) if not str(n).startswith('file: ') else 'dataset'
        extra = ' penwidth=3 color="#0b5cad"' if n == center else ''
        if n in missing:
            extra += ' color="#b91c1c" penwidth=2 style="rounded,filled,dashed"'
        if str(n).startswith('$') or str(n).startswith('/'):
            k = 'external' if k == 'external' or str(n).startswith('$') else k
        lab = os.path.basename(str(n).replace('file: ', '')) or n
        label = q(lab)[:-1] + '\\n(' + k + ')"'
        L.append(f'{q(n)} [label={label} fillcolor="{COL.get(k, "#fff")}"{extra}];')
    for e in edges:
        s, d, r = e[0], e[1], e[2]
        style = ' style=dashed' if len(e) > 3 and e[3] in ('external', 'dynamic', 'missing') else ''
        L.append(f'{q(s)} -> {q(d)} [label={q(r)}{style}];')
    L.append('}')
    return '\n'.join(L)


IO_FILL = {'in': '#c6e0b4', 'out': '#f8cbad', 'lk': '#ffe699'}


def _ir(g, approach):
    c = SS.setdefault('_irc', {})
    k = (id(SS.a), g, approach)
    if k not in c:
        try:
            c[k] = convert.expand_selection([g], SS.cc, approach)['graphs'].get(g)
        except Exception:  # noqa: BLE001
            c[k] = None
    return c[k]


def _read_meta(key):
    try:
        p = SS.ws.abspath(key)
        if os.path.isfile(p):
            with open(p, encoding='utf-8', errors='replace') as f:
                return f.read(20000)
    except Exception:  # noqa: BLE001
        pass
    return None


def _flow_dot(gp):
    L = ['digraph G { rankdir=LR; bgcolor="transparent"; node [shape=box style="rounded,filled" fontname="Helvetica" fontsize=10];'
         ' edge [color="#7a8aa0" fontsize=8 fontname="Helvetica"];']
    for c in gp['components']:
        t = c['type']
        fill = IO_FILL['in'] if t in ('Input File', 'Input Table') else IO_FILL['lk'] if 'Lookup' in t else \
            IO_FILL['out'] if t in ('Output File', 'Output Table', 'Update Table', 'Trash') else '#9dc3e6'
        lab = f'{c["step"]}. {c["component"]}' + chr(10) + f'({t})'
        L.append(f'{q(c["component"])} [label={q(lab)} fillcolor="{fill}"];')
    for f in gp['flows']:
        if f['src'] in gp['types'] and f['dst'] in gp['types']:
            L.append(f'{q(f["src"])} -> {q(f["dst"])} [label={q(f["dport"] or "")}];')
    L.append('}')
    return '\n'.join(L)


def _definitions(types, key):
    for t in sorted(set(types)):
        d = profile.definition(t)
        with st.expander(f'{t} — component definition' + ('' if d else ' (not in reference file)')):
            if d:
                st.markdown(f'**{d["name"]}** · <span class="defcat">{html.escape(d["category"])}</span>', unsafe_allow_html=True)
                st.write(d['text'])
                st.caption('Source: components_definition.txt')
            else:
                st.caption('This component type is not described in components_definition.txt.')


def _graph_tabs(gp, key):
    t = st.tabs(['Component flow', 'Components, mapping & definitions', 'Datasets', 'Transforms & metadata', 'Parameters'])
    with t[0]:
        if gp['components']:
            st.graphviz_chart(_flow_dot(gp), width='stretch')
            st.caption('Top-level components in execution order. Green = input, amber = lookup, orange = output, blue = processing.')
        else:
            st.caption('No components found.')
    with t[1]:
        df(gp['components'])
        st.markdown('**Component definitions** — click a component type to open its definition')
        _definitions([c['type'] for c in gp['components']], key)
    with t[2]:
        if gp['datasets']:
            df([{k: c[k] for k in ('component', 'role', 'access', 'resolved_path', 'path_status', 'dml')} for c in gp['datasets']])
        else:
            st.caption('No file or table datasets.')
    with t[3]:
        _metadata(gp, key)
    with t[4]:
        if gp['params']:
            df([{'parameter': k, 'value': str(v)[:300]} for k, v in gp['params'].items()])
        else:
            st.caption('No parameters.')


def _metadata(p, key):
    rows = [dict(m) for m in p['metadata']]
    seen = {m['object'] for m in rows}
    for c in p['datasets']:
        d = c.get('dml')
        if d and d not in seen:
            seen.add(d)
            rows.append({'object': d, 'type': 'dml', 'relation': f'record format of {c["component"]}', 'status': c.get('path_status', ''), 'used by': c['object']})
    if not rows:
        st.caption('No XFR, DML, DBC or subgraph references.')
        return
    df(rows)
    files = [m['object'] for m in rows if m['status'] == 'sandbox' and m['object'].endswith(('.xfr', '.dml', '.dbc', '.sql'))]
    if files:
        st.markdown('**Open a transform / record format**')
        for fobj in sorted(set(files))[:25]:
            with st.expander(fobj):
                txt = _read_meta(fobj)
                st.code(txt if txt is not None else 'File not readable.', language=None)


def object_profile(a, obj, key, approach='like_for_like'):
    p = profile.profile(a, obj, lambda g: _ir(g, approach))
    if not p:
        txt = _read_meta(obj) if obj.endswith(('.xfr', '.dml', '.dbc', '.sql', '.ksh')) else None
        if txt is not None:
            with st.expander(f'Open {obj}'):
                st.code(txt, language=None)
        else:
            st.caption('Profiles are available for graphs, psets and plans.')
        return
    nx = sum(m['type'] == 'xfr' for m in p['metadata'])
    nd = len({m['object'] for m in p['metadata'] if m['type'] == 'dml'} | {c['dml'] for c in p['datasets'] if c.get('dml')})
    with st.container(key=f'prof_{key}'):
        st.markdown(p['summary'])
    cards([(p['ncomponents'], 'Components'), (p['ninputs'], 'Inputs', '', 'good'), (p['nlookups'], 'Lookups'), (p['noutputs'], 'Outputs'),
           (nx, 'XFR files'), (nd, 'DML record formats')])
    if p['kind'] == 'plan':
        st.markdown('**Plan tasks**')
        df(p['tasks'])
        if p['graphs']:
            g = st.selectbox('Show component flow for graph', p['graphs'], key=f'{key}_pg')
            gp = profile.graph_profile(a, g, _ir(g, approach))
            runs = {t['runs'] for t in p['tasks'] if t['graph'] == g} | {g}
            gp['datasets'] = [c for c in p['datasets'] if c['graph'] == g] or gp['datasets']
            gp['metadata'] = [m for m in p['metadata'] if m['used by'] in runs] or gp['metadata']
            _graph_tabs(gp, f'{key}_{g}')
        with st.expander('Datasets and metadata across all tasks'):
            if p['datasets']:
                df([{k: c[k] for k in ('object', 'component', 'role', 'resolved_path', 'dml')} for c in p['datasets']])
            _metadata(p, f'{key}_all')
    else:
        _graph_tabs(p, key)


def workbook(a):
    if SS.get('wb_for') == id(a):
        return SS.wb
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine='openpyxl') as xw:
        pd.DataFrame(sorted(a['inventory'].items(), key=lambda x: -x[1]), columns=['type', 'count']).to_excel(xw, sheet_name='Inventory', index=False)
        pd.DataFrame([{'graph': g, 'components': len(v['comps']), 'flows': v['nflows'], 'version': v['version'], 'author': v['author'],
                       'datasets': len(v['datasets']), 'tables': len(v['tables'])} for g, v in a['graphs'].items()]).to_excel(xw, sheet_name='Graphs', index=False)
        pd.DataFrame([{'graph': g, 'component': c['name'], 'type': c['type']} for g, v in a['graphs'].items() for c in v['comps']]).to_excel(xw, sheet_name='Components', index=False)
        pd.DataFrame([{'pset': p, 'prototype': v['proto'], 'parameters': len(v['params'])} for p, v in a['psets'].items()]).to_excel(xw, sheet_name='Psets', index=False)
        pd.DataFrame([{'plan': p, 'task': t['name'], 'type': t['type'], 'target': t['target']} for p, v in a['plans'].items() for t in v['tasks']]).to_excel(xw, sheet_name='Plan_Tasks', index=False)
        pd.DataFrame(a['edges'], columns=['from', 'to', 'relation', 'status']).to_excel(xw, sheet_name='Dependencies', index=False)
        pd.DataFrame(a['missing'], columns=['from', 'missing', 'relation']).to_excel(xw, sheet_name='Missing', index=False)
        pd.DataFrame(a['orphans'], columns=['object', 'type', 'reason', 'mentioned_by']).to_excel(xw, sheet_name='Unreferenced', index=False)
        pd.DataFrame([{**g, 'objects': ', '.join(g['objects'])} for g in a['needed']['groups']]).to_excel(xw, sheet_name='External_Needed', index=False)
        pd.DataFrame([{'variable': k, 'object': o, 'reference': r} for k, v in a['ext_detail'].items() for o, r in v]).to_excel(xw, sheet_name='External_Refs', index=False)
        pd.DataFrame(a['catalogue']).to_excel(xw, sheet_name='Datasets', index=False)
        pd.DataFrame(a['lineage'], columns=['producer', 'consumer', 'file']).to_excel(xw, sheet_name='File_Lineage', index=False)
        pd.DataFrame(sorted(a['versions'].items()), columns=['co_op_version', 'graphs']).to_excel(xw, sheet_name='Versions', index=False)
    SS.wb, SS.wb_for = bio.getvalue(), id(a)
    return SS.wb


def dfx(rows):
    return pd.DataFrame(rows).to_csv(index=False).encode()


def strategy_rows(a):
    rows = []
    known = set(convert.COMPONENT_MAP) | convert.PASS_THROUGH | convert.UNION | convert.READERS | convert.WRITERS | set(convert.TABLES)
    users = graph_users(a)
    for g, v in a['graphs'].items():
        types = [c['type'] for c in v['comps']]
        n = len(types) or 1
        sup = sum(t in known for t in types)
        plumb = sum(t in PLUMBING for t in types)
        unknown = sorted({t for t in types if t not in known})
        pct = round(100 * sup / n)
        if pct < 70:
            rec, why = 'Like-for-like first', f'{len(unknown)} component types need manual work; prove behaviour before redesign'
        elif plumb / n >= 0.25:
            rec, why = 'Redesign candidate', f'{plumb} of {len(types)} components are sort/partition plumbing Spark does not need'
        else:
            rec, why = 'Like-for-like', 'mostly business logic; a 1:1 conversion is quickest to prove'
        rows.append({'graph': g, 'components': len(types), 'library coverage %': pct, 'plumbing components': plumb,
                     'psets / plans using it': len([u for u in users[g] if not u.endswith('.ksh')]),
                     'recommendation': rec, 'why': why, 'types needing manual work': ', '.join(unknown[:6])})
    return rows


# ---------------------------------------------------------------- top bar and journey
PAGES = ['Home', 'Sandbox analysis', 'External dependencies', 'Lineage', 'Dataset catalogue', 'Migration strategy',
         'Migration workbench', 'Conversion results', 'Test data & run', 'Regression', 'Knowledge base', 'Assistant']
STAGES = [('Discover', 'Load the sandbox', ['Home']),
          ('Analyse', 'Inventory, gaps, lineage', ['Sandbox analysis', 'External dependencies', 'Lineage', 'Dataset catalogue']),
          ('Plan', 'Approach and target', ['Migration strategy']),
          ('Convert', 'Generate and review code', ['Migration workbench', 'Conversion results']),
          ('Validate', 'Test data and regression', ['Test data & run', 'Regression']),
          ('Assist', 'Knowledge and Q&A', ['Knowledge base', 'Assistant'])]
PAGE_LABEL = {'Home': 'Start', 'Test data & run': 'Test data & run'}
if SS.get('page') not in PAGES:
    SS.page = PAGES[0]
SS.setdefault('kb_url', os.environ.get('STUDIO_KB_URL', ''))
with st.container(key='topbar'):
    c1, c2, c3, c4, c5 = st.columns([4.2, 3.0, 1.6, 1.1, 1.1], vertical_alignment='center')
    c1.markdown('<div class="brand"><span class="mark">Capgemini<b>.</b></span><span class="sep"></span>'
                '<span class="prod"><small>Financial Services &middot; Insights &amp; Data</small>Ab Initio Modernisation Studio</span></div>',
                unsafe_allow_html=True)
    if 'a' in SS:
        c2.markdown(f'<span class="chip">Sandbox <b>{html.escape(SS.a["project"])}</b> &middot; analysed {html.escape(str(SS.loaded_at))}</span>',
                    unsafe_allow_html=True)
    else:
        c2.markdown('<span class="chip">No sandbox loaded</span>', unsafe_allow_html=True)
    if SS.kb_url:
        c3.link_button('Knowledge base ↗', SS.kb_url, width='stretch')
    elif c3.button('Knowledge base', key='tb_kb', width='stretch'):
        goto('Knowledge base')
    with c4.popover('Theme', width='stretch'):
        st.radio('Theme', list(themes.THEMES), key='theme', format_func=lambda k: themes.THEMES[k]['label'],
                 on_change=lambda: st.query_params.update(theme=SS.theme))
    with c5.popover('Settings', width='stretch'):
        SS.kb_url = st.text_input('Enterprise knowledge base URL (e.g. Confluence space)', SS.kb_url)
        llm = 'Azure OpenAI' if os.environ.get('AZURE_OPENAI_ENDPOINT') else 'OpenAI' if os.environ.get('OPENAI_API_KEY') else 'offline (no LLM key set)'
        st.caption(f'Assistant mode: {llm}')
        st.caption(f'Work folder: {WORK}')
        if 'a' in SS and SS.extras:
            st.caption('Extra sandboxes: ' + ', '.join(os.path.basename(x) for x in SS.extras))
done = {'Discover': 'a' in SS, 'Analyse': 'a' in SS, 'Plan': bool(SS.get('conversions')), 'Convert': bool(SS.get('conversions')),
        'Validate': bool(SS.get('recon')), 'Assist': False}
cur = next(x for x in STAGES if SS.page in x[2])
with st.container(key='journey'):
    for n, (c, (stage, desc, pages)) in enumerate(zip(st.columns(len(STAGES)), STAGES), 1):
        with c:
            mark = '✓' if done[stage] and stage != cur[0] else f'{n:02d}'
            if st.button(f'{mark}\u2002{stage}', key=f'stage_{n}', type='primary' if stage == cur[0] else 'secondary', width='stretch'):
                if stage != cur[0]:
                    goto(pages[0])
            st.markdown(f'<div class="jdesc">{html.escape(desc)}</div>', unsafe_allow_html=True)
if len(cur[2]) > 1:
    with st.container(key='subnav'):
        for c, p in zip(st.columns([1.4] * len(cur[2]) + [8 - 1.4 * len(cur[2])]), cur[2]):
            if c.button(PAGE_LABEL.get(p, p), key=f'sub_{p}', type='primary' if p == SS.page else 'secondary', width='stretch') and p != SS.page:
                goto(p)
page = SS.page


# ---------------------------------------------------------------- pages
def p_home():
    hero('Modernization – Migrating from Ab Initio',
         'See the whole estate, convert it to Spark, Databricks or Pattern Ops, '
         'and prove every record matches before you switch over.', big=True)
    tiles = [('01 · Read-only discovery', 'Know the estate before you touch it', 'Every graph, plan, pset, transform and record format inventoried, with external projects, missing files and hard-coded paths called out.'),
             ('02 · Explainable conversion', 'Nothing hidden, nothing invented', 'Choose objects, target and approach. Every component is reported as converted, partial or not converted, with the reason.'),
             ('03 · Proven equivalence', 'Same data in, same data out', 'Generate one test data set for both platforms, run both, and reconcile the outputs record by record and field by field.')]
    for c, (k, t, d) in zip(st.columns(3), tiles):
        c.markdown(f'<div class="tile"><div class="k">{k}</div><div class="t">{t}</div><div class="d">{d}</div></div>', unsafe_allow_html=True)
    st.write('')
    with st.expander('Load a sandbox' + (' (replace current)' if 'a' in SS else ''), expanded='a' not in SS):
        c1, c2 = st.columns(2)
        with c1:
            up = st.file_uploader('Ab Initio sandbox (.zip of the whole sandbox folder)', type=['zip'], key='up_main')
            ex = st.file_uploader('Optional: extra sandboxes / common projects it depends on (.zip, one per project)', type=['zip'],
                                  accept_multiple_files=True, key='up_extra')
        with c2:
            local = st.text_input('...or a sandbox folder already on this machine', placeholder='/path/to/sandbox')
            local_ex = st.text_input('Extra sandbox folders (comma separated)', placeholder='/path/to/common_project')
            st.caption('Files are only read. Graphs, plans and scripts are never executed during analysis.')
        if st.button('Analyse sandbox', type='primary', disabled=not (up or local)):
            stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
            base = os.path.join(WORK, 'sandboxes', stamp)
            if up:
                d = os.path.join(base, 'main'); os.makedirs(d)
                safe_extract(up.getvalue(), d)
                root, label = find_root(d), up.name
            else:
                root, label = os.path.abspath(local.strip()), local.strip()
                if not os.path.isdir(root):
                    st.error(f'Folder not found: {root}'); st.stop()
            extras = []
            for i, f in enumerate(ex or []):
                d = os.path.join(base, f'extra_{i}'); os.makedirs(d)
                safe_extract(f.getvalue(), d); extras.append(find_root(d))
            extras += [os.path.abspath(x.strip()) for x in local_ex.split(',') if x.strip() and os.path.isdir(x.strip())]
            load_sandbox(root, extras, label)
            st.rerun()
    if 'a' not in SS:
        return
    a = SS.a
    inv = a['inventory']
    st.markdown(f'<div class="sec">Sandbox {html.escape(a["project"])} at a glance</div>', unsafe_allow_html=True)
    cards([(len(a['graphs']), 'Graphs (.mp)'), (len(a['plans']), 'Plans'), (inv.get('pset', 0), 'Psets'), (inv.get('xfr', 0), 'Transforms (.xfr)'),
           (inv.get('dml', 0), 'Record formats (.dml)'), (inv.get('ksh', 0), 'Shell scripts (.ksh)'),
           (sum(inv.values()), 'Files in total')])
    st.write('')
    ncomp = sum(len(g['comps']) for g in a['graphs'].values())
    cards([(f'{ncomp:,}', 'Components inside graphs'), (f'{len(a["edges"]):,}', 'Dependency links'),
           (f'{len(a["catalogue"]):,}', 'Dataset usages catalogued'), (len(a['lineage']), 'File producer→consumer pairs'),
           (len(a['needed']['groups']), 'External projects / paths needed', 'other sandboxes or hard-coded locations', 'warn'),
           (len(a['missing']), 'Missing referenced files', 'referenced but not in sandbox', 'bad'),
           (len(a['orphans']), 'Unreferenced objects', 'nothing in the sandbox points to them', 'warn')])
    st.write('')
    c1, c2 = st.columns([3, 2])
    with c1:
        st.markdown('<div class="sec">Key findings</div>', unsafe_allow_html=True)
        users = graph_users(a)
        top = sorted(a['graphs'], key=lambda g: -len([u for u in users[g] if u.endswith('.pset')]))[:3]
        sb = [g for g in a['needed']['groups'] if g['kind'] == 'sandbox']
        hc = [g for g in a['needed']['groups'] if g['kind'] == 'hard-coded path']
        F = [f'**{len(a["graphs"])} graphs** with **{ncomp:,} components**, orchestrated by **{len(a["plans"])} plans** and **{inv.get("pset", 0)} psets**.',
             f'Most reused graphs: ' + ', '.join(f'`{os.path.basename(g)}` ({len([u for u in users[g] if u.endswith(".pset")])} psets)' for g in top) + '.',
             f'**{len(sb)} other sandboxes / common projects** are referenced and not included: ' + ', '.join(g['needed'].split('"')[1] if '"' in g['needed'] else g['needed'] for g in sb[:6]) + '.',
             f'**{sum(g["references"] for g in hc)} hard-coded path references** ({", ".join(g["needed"].replace("Hard-coded path under ", "") for g in hc[:4])}) must be parameterised in the target.',
             f'**{len(a["missing"])} references** point to files that are not in the sandbox.',
             f'Graphs were saved with **{len([v for v in a["versions"] if v != "unknown"])} different Co>Operating System versions** ({", ".join(sorted(v for v in a["versions"] if v != "unknown")[:6])}).',
             f'Only **{len(a["lineage"])} file links** can be traced statically; other paths are built at runtime.']
        for f in F:
            st.markdown('- ' + f)
    with c2:
        st.markdown('<div class="sec">Object mix</div>', unsafe_allow_html=True)
        mix = pd.DataFrame(sorted(((k, v) for k, v in inv.items() if v >= 2 and k not in ('(none)',)), key=lambda x: -x[1]), columns=['type', 'files'])
        bar(mix, 'type', 'files', 300)
    st.download_button('⬇ Download full analysis workbook (Excel)', workbook(a), f'{a["project"]}_analysis.xlsx')


def p_analysis():
    a = need_analysis()
    hero('Sandbox analysis', f'{a["project"]} - every object, component and reference found in the files')
    t = st.tabs(['Inventory', 'Graphs', 'Psets', 'Plans', 'Component types', 'Gaps & unreferenced', 'Versions & hard-coding', 'All dependencies'])
    with t[0]:
        c1, c2 = st.columns([1, 2])
        with c1:
            df(sorted(({'type': k, 'files': v} for k, v in a['inventory'].items()), key=lambda x: -x['files']))
        with c2:
            bd = pd.DataFrame(a['bydir']).fillna(0).astype(int)
            bd.index.name = 'type'
            st.markdown('**Files by folder**')
            st.dataframe(bd, width='stretch')
    with t[1]:
        users = graph_users(a)
        rows = [{'graph': g, 'components': len(v['comps']), 'flows': v['nflows'], 'subgraphs': len(v['subgraphs']),
                 'datasets': len(v['datasets']), 'tables': len(v['tables']),
                 'used by psets': len([u for u in users[g] if u.endswith('.pset')]), 'used by plans': len([u for u in users[g] if u.endswith('.plan')]),
                 'deployed script': 'yes' if any(u.endswith('.ksh') for u in users[g]) else '', 'version': v['version'], 'author': v['author']}
                for g, v in sorted(a['graphs'].items())]
        flt = st.text_input('Filter graphs', key='gflt')
        df([r for r in rows if flt.lower() in r['graph'].lower()])
        g = st.selectbox('Graph detail', sorted(a['graphs']), key='gdet')
        v = a['graphs'][g]
        c1, c2 = st.columns(2)
        with c1:
            st.markdown('**Components**')
            df([{'component': c['name'], 'type': c['type']} for c in v['comps']], height=300)
        with c2:
            st.markdown('**Graph parameters**')
            df([{'parameter': k, 'value': str(x)[:200]} for k, x in v['params'].items()], height=300)
        st.markdown('**Component flow (top level)**')
        fl = [f for f in v['flows'] if not f.get('graph')][:150]
        names = sorted({f['src'] for f in fl} | {f['dst'] for f in fl})
        types = {c['name']: c['type'] for c in v['comps']}
        L = ['digraph G { rankdir=LR; bgcolor="transparent"; node [shape=box style="rounded,filled" fillcolor="#e8f1fb" fontname="Helvetica" fontsize=10]; edge [fontsize=8 color="#7a8aa0"];']
        L += [f'{q(n)} [label={q(n + chr(10) + types.get(n, ""))}];' for n in names]
        L += [f'{q(f["src"])} -> {q(f["dst"])} [label={q(f["sport"] + "→" + f["dport"])}];' for f in fl]
        if fl:
            st.graphviz_chart('\n'.join(L) + '}', width='stretch')
        else:
            st.caption('No top-level flows recorded for this graph.')
    with t[2]:
        tgt = {s: d for s, d, r, _ in a['edges'] if s.endswith('.pset') and (d.endswith('.mp') or d.endswith('.plan'))}
        df([{'pset': p, 'runs': tgt.get(p, v['proto']), 'parameters': len(v['params'])} for p, v in sorted(a['psets'].items())])
        p = st.selectbox('Pset parameters', sorted(a['psets']), key='pdet')
        df([{'parameter': k, 'value': str(x)[:300]} for k, x in a['psets'][p]['params'].items()])
    with t[3]:
        df([{'plan': p, 'tasks': len(v['tasks']), 'ordering links': len(v['edges'])} for p, v in sorted(a['plans'].items())])
        p = st.selectbox('Plan tasks', sorted(a['plans']), key='pldet')
        df([{'task': t_['name'], 'type': t_['type'], 'runs': t_['target']} for t_ in a['plans'][p]['tasks']])
        if not a['plans'][p]['edges']:
            st.caption('No ordering links between tasks: they run in parallel.')
    with t[4]:
        ct = pd.DataFrame(sorted(a['comp_types'].items(), key=lambda x: -x[1]), columns=['component type', 'count'])
        bar(ct.head(30), 'component type', 'count', 380)
        df(ct)
    with t[5]:
        st.markdown('**Referenced but missing from the sandbox**')
        df([{'referenced by': s, 'missing file': d, 'relation': r} for s, d, r in a['missing']])
        st.markdown('**Unreferenced objects** (nothing points to them; check scheduler usage before removing)')
        df([{'object': o, 'type': k, 'reason': r, 'mentioned by': m} for o, k, r, m in a['orphans']])
    with t[6]:
        df([{'Co>Op version': k, 'graphs': v} for k, v in sorted(a['versions'].items())])
        st.markdown('**Hard-coded locations**')
        df([{'location': g['needed'], 'references': g['references'], 'objects': ', '.join(g['objects'][:12])}
            for g in a['needed']['groups'] if g['kind'] == 'hard-coded path'])
    with t[7]:
        d = pd.DataFrame(a['edges'], columns=['from', 'to', 'relation', 'status'])
        c1, c2 = st.columns(2)
        stf = c1.multiselect('Status', sorted(d.status.unique()), key='dst')
        txt = c2.text_input('Search', key='dsr')
        if stf: d = d[d.status.isin(stf)]
        if txt: d = d[d['from'].str.contains(txt, case=False) | d['to'].str.contains(txt, case=False)]
        st.dataframe(d, hide_index=True, width='stretch')
    st.download_button('⬇ Download analysis workbook (Excel)', workbook(a), f'{a["project"]}_analysis.xlsx')


def p_external():
    a = need_analysis()
    hero('External dependencies', 'Other sandboxes, common projects and locations this sandbox is looking for')
    g = a['needed']['groups']
    sb = [x for x in g if x['kind'] == 'sandbox']
    cards([(len(sb), 'Other sandboxes / common projects', 'referenced through project parameters', 'warn'),
           (sum(x['references'] for x in g if x['kind'] == 'hard-coded path'), 'Hard-coded path references', '', 'warn'),
           (len(a['missing']), 'Missing files', 'not found in this sandbox', 'bad'),
           (len(a['needed'].get('resolved_by_extra') or []), 'Resolved by extra sandboxes', 'upload more on Home', 'good')])
    st.write('')
    st.markdown('<div class="sec">What else is needed</div>', unsafe_allow_html=True)
    df([{'needed': x['needed'], 'kind': x['kind'], 'via parameters': x['parameters'], 'references': x['references'],
         'used by objects': len(x['objects']), 'examples': ', '.join(x['objects'][:5])} for x in g])
    st.info('To resolve sandbox references, upload those projects as **extra sandboxes** on the Home page and re-analyse. '
            'Hard-coded paths are kept as-is and can be remapped at run time with `--path-map`.')
    st.markdown('<div class="sec">Every external reference, by variable / location</div>', unsafe_allow_html=True)
    for k, v in sorted(a['ext_detail'].items(), key=lambda x: -len(x[1])):
        with st.expander(f'{k}  -  {len(v)} references'):
            df([{'object': o, 'reference': r} for o, r in v])
    st.markdown('<div class="sec">Missing files</div>', unsafe_allow_html=True)
    df([{'referenced by': s, 'missing file': d, 'relation': r} for s, d, r in a['missing']])
    if a['needed'].get('resolved_by_extra'):
        st.markdown('<div class="sec">Resolved by the extra sandboxes you supplied</div>', unsafe_allow_html=True)
        df(a['needed']['resolved_by_extra'])


def p_lineage():
    a = need_analysis()
    hero('Lineage', 'File lineage (who writes and who reads each file) and object lineage (who calls or uses what)')
    t = st.tabs(['Interactive explorer', 'File lineage', 'Object profile & dependencies', 'Plan orchestration'])
    with t[0]:
        st.caption('Click a node to expand what it uses and what uses it. Two tabs inside: object dependencies and dataset lineage. Works offline.')
        st.iframe(explorer.html(a), height=860)
    with t[1]:
        lin = pd.DataFrame(a['lineage'], columns=['producer', 'consumer', 'file'])
        c1, c2 = st.columns([2, 1])
        txt = c1.text_input('Search producer, consumer or file', key='lsr')
        mx = c2.slider('Max pairs in diagram', 10, 200, 60, key='lmx')
        f = lin[lin.apply(lambda r: txt.lower() in ' '.join(r).lower(), axis=1)] if txt else lin
        cards([(len(lin), 'Producer→consumer pairs'), (lin.file.nunique(), 'Shared files'), (len(set(lin.producer) | set(lin.consumer)), 'Graphs involved')])
        nodes, edges = set(), []
        for p, c, fl in f.head(mx).itertuples(index=False):
            fid = 'file: ' + fl
            nodes |= {p, c, fid}
            edges += [(p, fid, 'writes'), (fid, c, 'reads')]
        if edges:
            st.graphviz_chart(dot_from(sorted(nodes), list(dict.fromkeys(edges))), width='stretch')
        st.dataframe(f, hide_index=True, width='stretch')
        st.download_button('⬇ File lineage (CSV)', f.to_csv(index=False).encode(), 'file_lineage.csv')
    with t[2]:
        objs = sorted(set(a['graphs']) | set(a['psets']) | set(a['plans']) | {s for s, *_ in a['edges']} | {d for _, d, _, s in a['edges'] if s == 'sandbox'})
        c1, c2, c3 = st.columns([3, 1, 1])
        o = c1.selectbox('Object', objs, index=objs.index('plan/poc_cdc.plan') if 'plan/poc_cdc.plan' in objs else 0, key='odep')
        depth = c2.slider('Depth', 1, 4, 2, key='odd')
        dirn = c3.radio('Direction', ['both', 'uses (downstream)', 'used by (upstream)'], key='odir')
        st.markdown('<div class="sec">What this object does</div>', unsafe_allow_html=True)
        object_profile(a, o, 'lin')
        st.markdown('<div class="sec">Dependencies</div>', unsafe_allow_html=True)
        show_ksh = st.checkbox('Include deployed .ksh scripts', key='oksh')
        nodes, edges = dot_neigh(a, o, depth, up=dirn != 'uses (downstream)', down=dirn != 'used by (upstream)')
        if not show_ksh:
            edges = [e for e in edges if not (e[0].endswith('.ksh') or e[1].endswith('.ksh')) or o in e[:2]]
            nodes = {n for e in edges for n in e[:2]} | {o}
        miss = {d for _, d, _ in a['missing']}
        st.graphviz_chart(dot_from(sorted(nodes), edges, o, missing=miss), width='stretch')
        c1, c2 = st.columns(2)
        with c1:
            st.markdown('**Uses**')
            df([{'object': d, 'relation': r, 'status': s_} for s, d, r, s_ in a['edges'] if s == o])
        with c2:
            st.markdown('**Used by**')
            df([{'object': s, 'relation': r} for s, d, r, _ in a['edges'] if d == o])
        ds = [c for c in a['catalogue'] if c['object'] == o or c['graph'] == o]
        if ds:
            st.markdown('**Datasets read / written**')
            df([{k: c[k] for k in ('component', 'role', 'resolved_path', 'path_status', 'dml')} for c in ds])
    with t[3]:
        if not a['plans']:
            st.info('No plans in this sandbox.')
            return
        p = st.selectbox('Plan', sorted(a['plans']), key='orch')
        pl = a['plans'][p]
        L = ['digraph G { rankdir=LR; bgcolor="transparent"; node [shape=box style="rounded,filled" fontname="Helvetica" fontsize=10]; edge [color="#7a8aa0" fontsize=8];',
             f'{q(p)} [fillcolor="{COL["plan"]}" label={q(os.path.basename(p) + chr(10) + "(plan)")}];']
        rel = {s: d for s, d, r, st_ in a['edges'] if s.endswith('.pset') and d.endswith('.mp')}
        uses = collections.defaultdict(list)
        for s, d, r, st_ in a['edges']:
            if s.endswith('.mp') and not d.endswith('.ksh'):
                uses[s].append((d, st_))
        for tk in pl['tasks']:
            if tk['type'] == 'plan':
                continue
            tid = f'task:{tk["name"]}'
            L.append(f'{q(tid)} [shape=ellipse fillcolor="#fff" label={q(tk["name"] + chr(10) + tk["type"])}];')
            L.append(f'{q(p)} -> {q(tid)};')
            tgt = tk['target']
            m = next((x for x in list(a['psets']) + list(a['graphs']) if tgt.endswith('/' + x) or tgt == x), None)
            if not m:
                if tgt:
                    L.append(f'{q(tgt)} [fillcolor="#f2f2f2" label={q(os.path.basename(tgt))}]; {q(tid)} -> {q(tgt)};')
                continue
            L.append(f'{q(m)} [fillcolor="{COL[kind(m)]}" label={q(os.path.basename(m) + chr(10) + "(" + kind(m) + ")")}]; {q(tid)} -> {q(m)} [label="runs"];')
            gph = rel.get(m, m if m.endswith('.mp') else None)
            if gph and gph != m:
                L.append(f'{q(gph)} [fillcolor="{COL["graph"]}" label={q(os.path.basename(gph) + chr(10) + "(graph)")}]; {q(m)} -> {q(gph)} [label="pset of"];')
            for d, st_ in (uses.get(gph) or [])[:12]:
                L.append(f'{q(d)} [fillcolor="{COL.get(kind(d), "#fff")}" label={q(os.path.basename(d))}]; {q(gph)} -> {q(d)} [style={"dashed" if st_ != "sandbox" else "solid"}];')
        for e in pl['edges']:
            L.append(f'{q("task:" + str(e[0]))} -> {q("task:" + str(e[1]))} [color="#b45309" label="then"];')
        st.graphviz_chart('\n'.join(L) + '}', width='stretch')
        if not pl['edges']:
            st.caption('No ordering links in this plan: all tasks start together.')


def p_datasets():
    a = need_analysis()
    hero('Dataset catalogue', 'Every file, table, queue and service each graph reads or writes, classified by role')
    d = pd.DataFrame(a['catalogue'])
    rl = d.role.str.lower()
    rc = rl.value_counts()
    cards([(int(rc.get(k, 0)), k.capitalize()) for k in ['input', 'lookup', 'output', 'intermediate']] +
          [(int(rl.str.contains('table').sum()), 'Database tables'), (int(rl.str.contains('queue').sum()), 'Queues'),
           (int(rl.str.contains('nosql|web|sql', regex=True).sum()), 'NoSQL / SQL / web service')])
    st.write('')
    c1, c2, c3, c4 = st.columns([2, 2, 2, 3])
    roles = c1.multiselect('Role', sorted(d.role.unique()), key='crole')
    pst = c2.multiselect('Path status', sorted(d.path_status.astype(str).unique()), key='cpst')
    ctyp = c3.multiselect('Component type', sorted(d.component_type.astype(str).unique()), key='cct')
    txt = c4.text_input('Search object / path / table', key='csr')
    f = d
    if roles: f = f[f.role.isin(roles)]
    if pst: f = f[f.path_status.astype(str).isin(pst)]
    if ctyp: f = f[f.component_type.astype(str).isin(ctyp)]
    if txt:
        f = f[f.astype(str).apply(lambda r: txt.lower() in ' '.join(r).lower(), axis=1)]
    st.caption(f'{len(f):,} of {len(d):,} dataset usages')
    st.dataframe(f, hide_index=True, width='stretch', height=480)
    c1, c2 = st.columns(2)
    c1.download_button('⬇ Catalogue (CSV)', f.to_csv(index=False).encode(), 'dataset_catalogue.csv')
    st.markdown('<div class="sec">Unique files and who uses them</div>', unsafe_allow_html=True)
    u = d[d.resolved_path.astype(str) != ''].groupby('resolved_path').agg(
        roles=('role', lambda x: ', '.join(sorted(set(x)))), writers=('role', lambda x: int(x.str.lower().str.startswith('output').sum())),
        readers=('role', lambda x: int(x.str.lower().str.match('input|lookup').sum())),
        objects=('object', lambda x: ', '.join(sorted(set(x))[:6]))).reset_index().sort_values('readers', ascending=False)
    st.dataframe(u, hide_index=True, width='stretch', height=360)


def p_strategy():
    a = need_analysis()
    hero('Migration strategy', 'Choose how to migrate: like-for-like or redesign, migration-driven or spec-driven')
    c1, c2 = st.columns(2)
    c1.markdown('<div class="card"><div class="v" style="font-size:20px">Like-for-like</div><div class="l">One Spark step per Ab Initio component; '
                'same files, layouts and order. Fastest to prove with record-level regression. Best first wave.</div></div>', unsafe_allow_html=True)
    c2.markdown('<div class="card"><div class="v" style="font-size:20px">Redesign</div><div class="l">Spark-native pipeline: sort / partition / '
                'replicate plumbing removed, Parquet / Delta outputs optional, recognised patterns (CDC) as reusable templates. Lower run cost.</div></div>', unsafe_allow_html=True)
    st.write('')
    c1, c2 = st.columns(2)
    c1.markdown('<div class="card"><div class="v" style="font-size:20px">Migration-driven</div><div class="l">Code generated directly from the Ab Initio '
                'objects. Quickest route when the logic is already trusted.</div></div>', unsafe_allow_html=True)
    c2.markdown('<div class="card"><div class="v" style="font-size:20px">Spec-driven</div><div class="l">A reviewable specification (YAML + functional '
                'spec) is produced first; SMEs review or edit it; code is generated from the approved spec. Suits regulated processes.</div></div>', unsafe_allow_html=True)
    st.write('')
    rows = strategy_rows(a)
    d = pd.DataFrame(rows)
    rc = d.recommendation.value_counts()
    cards([(int(rc.get('Like-for-like', 0)), 'Like-for-like', 'business-logic heavy', 'good'),
           (int(rc.get('Redesign candidate', 0)), 'Redesign candidates', 'heavy sort / partition plumbing'),
           (int(rc.get('Like-for-like first', 0)), 'Like-for-like first', 'manual work needed before redesign', 'warn'),
           (f'{round(d["library coverage %"].mean())}%', 'Average component-library coverage')])
    st.caption('Recommendation rule: coverage < 70% → like-for-like first; ≥ 25% plumbing components → redesign candidate; otherwise like-for-like. '
               'Coverage = share of a graph\'s components whose type has a conversion rule in the library.')
    rf = st.multiselect('Show', sorted(d.recommendation.unique()), key='srec')
    st.dataframe(d[d.recommendation.isin(rf)] if rf else d, hide_index=True, width='stretch', height=420)
    if st.button('Use these choices in the Migration workbench →', type='primary'):
        goto('Migration workbench')


def _preview(objs, approach):
    sel = convert.expand_selection(objs, SS.cc, approach)
    return {'objects': objs, 'approach': approach, 'sel': sel, 'cov': package.coverage(sel),
            'map': package.mapping_rows(sel), 'rules': package.rule_rows(sel)}


def p_workbench():
    a = need_analysis()
    hero('Migration workbench', 'Pick approach, mode, objects and technology. Nothing is converted until you press Convert.')
    st.markdown('<div class="sec">1 · Approach and mode</div>', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    approach = c1.radio('Approach', list(convert.APPROACHES), format_func=lambda k: convert.APPROACHES[k], key='w_appr')
    mode = c2.radio('Mode', list(convert.MODES), format_func=lambda k: convert.MODES[k], key='w_mode')
    st.markdown('<div class="sec">2 · Objects to convert</div>', unsafe_allow_html=True)
    c1, c2 = st.columns([1, 3])
    scope = c1.radio('Scope', ['One object', 'Multiple objects', 'All objects'], key='w_scope')
    types = c1.multiselect('Object types', ['plan', 'pset', 'graph'], default=['plan', 'pset', 'graph'], key='w_types')
    pool = sorted([o for o in list(a['plans']) + list(a['psets']) + list(a['graphs']) if kind(o) in types])
    with c2:
        if scope == 'One object':
            objs = [st.selectbox('Object', pool, index=pool.index('plan/poc_cdc.plan') if 'plan/poc_cdc.plan' in pool else 0, key='w_one')] if pool else []
        elif scope == 'Multiple objects':
            objs = st.multiselect('Objects', pool, key='w_many')
        else:
            objs = pool
            st.info(f'All {len(objs)} {"/".join(types)} objects selected.')
        st.caption('A plan brings in the psets and graphs it runs; a pset brings in its graph.')
    if objs and scope != 'All objects':
        st.markdown('<div class="sec">About the selected object</div>', unsafe_allow_html=True)
        po = objs[0] if len(objs) == 1 else st.selectbox('Describe', objs, key='w_desc')
        object_profile(a, po, 'wb', approach)
    st.markdown('<div class="sec">3 · Target technology</div>', unsafe_allow_html=True)
    c1, c2 = st.columns([1, 2])
    default_t = c1.selectbox('Default target', list(convert.TARGETS), format_func=lambda k: TARGET_SHORT[k], key='w_tgt')
    c1.caption(convert.TARGETS[default_t])
    per = c2.toggle('Choose a different technology per object', key='w_per', disabled=len(objs) < 2)
    tmap = {o: default_t for o in objs}
    if per and objs:
        ed = c2.data_editor(pd.DataFrame({'object': objs, 'technology': [TARGET_SHORT[default_t]] * len(objs)}), hide_index=True,
                            width='stretch', key=f'w_ed_{len(objs)}_{default_t}', disabled=['object'],
                            column_config={'technology': st.column_config.SelectboxColumn(options=list(TARGET_SHORT.values()), required=True)})
        inv = {v: k for k, v in TARGET_SHORT.items()}
        tmap = dict(zip(ed.object, (inv[x] for x in ed.technology)))
    st.markdown('<div class="sec">4 · Review the mapping (no code written)</div>', unsafe_allow_html=True)
    if st.button('View mapping for the selected objects', disabled=not objs):
        with st.spinner('Mapping components and rules...'):
            SS.preview = _preview(objs, approach)
            SS.pop('spec_edits', None); SS.spec_ok = False
    pv = SS.get('preview')
    stale = pv and (pv['objects'] != objs or pv['approach'] != approach)
    if pv and not stale:
        cv = pv['cov']; b = cv['by_status']
        cards([(len(pv['sel']['graphs']), 'Graphs in scope'), (len(pv['sel']['psets']), 'Psets'), (len(pv['sel']['plans']), 'Plans'),
               (f'{cv["pct_components"]}%', 'Components covered', f'{cv["components"]} components', 'good'),
               (b.get('partial', 0), 'Partial (review)', '', 'warn'), (b.get('unconverted', 0), 'Unconverted', '', 'bad'),
               (f'{cv["pct_rules"]}%', 'Transform rules translated', f'{cv["rules"]} rules')])
        t = st.tabs(['Component mapping', 'Transform rule mapping', 'Pattern / redesign notes'])
        with t[0]:
            m = pd.DataFrame(pv['map'])
            sf = st.multiselect('Status', sorted(m.status.unique()) if len(m) else [], key='w_ms')
            st.dataframe(m[m.status.isin(sf)] if sf else m, hide_index=True, width='stretch', height=380)
            st.download_button('⬇ Component mapping (CSV)', m.to_csv(index=False).encode(), 'mapping_components.csv')
        with t[1]:
            r = pd.DataFrame(pv['rules'])
            st.dataframe(r, hide_index=True, width='stretch', height=380)
            if len(r):
                st.download_button('⬇ Rule mapping (CSV)', r.to_csv(index=False).encode(), 'mapping_rules.csv')
        with t[2]:
            for gp, g in pv['sel']['graphs'].items():
                if g.get('pattern') or g.get('redesign_changes'):
                    st.markdown(f'**{gp}**')
                    if g.get('pattern'):
                        st.write(f'Pattern detected: **{g["pattern"]["name"].upper()}** - {g["pattern"]["description"]}')
                    for c in g.get('redesign_changes', []):
                        st.write('- ' + str(c))
            for s in pv['sel']['skipped']:
                st.warning(f'{s["object"]}: {s["reason"]}')
    elif stale:
        st.caption('Selection changed - view the mapping again.')
    if mode == 'spec':
        st.markdown('<div class="sec">5 · Specification review (spec-driven)</div>', unsafe_allow_html=True)
        if not (pv and not stale):
            st.info('View the mapping first; the specification is built from it.')
        else:
            SS.setdefault('spec_edits', {})
            g = st.selectbox('Specification for graph', list(pv['sel']['graphs']), key='w_specg')
            ir = pv['sel']['graphs'][g]
            c1, c2 = st.columns(2)
            with c1:
                st.markdown('**Functional specification**')
                st.markdown(package.functional_spec(ir))
            with c2:
                st.markdown('**Technical specification (editable YAML)**')
                txt = st.text_area('YAML', SS.spec_edits.get(g) or yaml.safe_dump(ir, sort_keys=False, width=140), height=520, key=f'w_yaml_{g}',
                                   label_visibility='collapsed')
                if st.button('Save edits to this spec'):
                    try:
                        yaml.safe_load(txt); SS.spec_edits[g] = txt; st.success('Saved.')
                    except yaml.YAMLError as e:
                        st.error(f'Invalid YAML: {e}')
            SS.spec_ok = st.checkbox('Specification reviewed and approved', value=SS.get('spec_ok', False))
            st.download_button('⬇ All specifications (zip)', _spec_zip(pv), 'specifications.zip')
    st.markdown(f'<div class="sec">{6 if mode == "spec" else 5} · Convert</div>', unsafe_allow_html=True)
    ready = bool(objs) and (mode != 'spec' or (pv and not stale and SS.get('spec_ok')))
    groups = collections.defaultdict(list)
    for o in objs:
        groups[tmap[o]].append(o)
    st.write('Will generate: ' + ('; '.join(f'**{TARGET_SHORT[t]}** - {len(v)} object(s)' for t, v in groups.items()) or 'nothing selected'))
    if st.button('Convert', type='primary', disabled=not ready):
        SS.setdefault('conversions', [])
        override = {g: yaml.safe_load(t) for g, t in (SS.get('spec_edits') or {}).items()} if mode == 'spec' else None
        prog = st.progress(0.0)
        for i, (t, os_) in enumerate(groups.items()):
            with st.spinner(f'Generating {TARGET_SHORT[t]} for {len(os_)} object(s)...'):
                pkg = package.write_package(a, SS.cc, os_, t, approach, mode, out_dir=os.path.join(WORK, 'packages'), spec_override=override)
            pkg.update(objects=os_, target=t, approach=approach, mode=mode, when=datetime.datetime.now().strftime('%H:%M:%S'))
            SS.conversions.append(pkg)
            prog.progress((i + 1) / len(groups))
        st.success(f'{len(groups)} package(s) generated.')
        goto('Conversion results')


def _spec_zip(pv):
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, 'w') as z:
        for gp, g in pv['sel']['graphs'].items():
            n = convert._sid(g['name'])
            z.writestr(f'{n}.yaml', SS.get('spec_edits', {}).get(gp) or yaml.safe_dump(g, sort_keys=False, width=140))
            z.writestr(f'{n}.md', package.functional_spec(g))
    return bio.getvalue()


def _pick_conversion(label='Conversion run'):
    cs = SS.get('conversions') or []
    if not cs:
        st.info('No conversion yet. Choose objects and press **Convert** in the Migration workbench.')
        if st.button('Open Migration workbench'):
            goto('Migration workbench')
        return None
    i = st.selectbox(label, range(len(cs)), index=len(cs) - 1,
                     format_func=lambda i: f'#{i + 1} {cs[i]["when"]} - {TARGET_SHORT[cs[i]["target"]]}, {APPROACH_SHORT[cs[i]["approach"]]}, '
                                           f'{MODE_SHORT[cs[i]["mode"]]} - {", ".join(os.path.basename(o) for o in cs[i]["objects"][:3])}'
                                           f'{"..." if len(cs[i]["objects"]) > 3 else ""}')
    return cs[i]


def p_results():
    need_analysis()
    hero('Conversion results', 'What was converted, what needs review, what was not converted, and how to run it')
    pkg = _pick_conversion()
    if not pkg:
        return
    r = pkg['report']
    objs = r['objects']
    sc = collections.Counter(o['status'] for o in objs)
    cv = r['coverage']; b = cv['by_status']
    cards([(sc.get('converted', 0), 'Objects fully converted', '', 'good'), (sc.get('partial', 0), 'Objects partially converted', 'need review', 'warn'),
           (sc.get('unconverted', 0) + sc.get('not converted', 0), 'Objects not converted', '', 'bad'),
           (f'{cv["pct_components"]}%', 'Component coverage', f'{b.get("converted", 0)} converted · {b.get("pass-through", 0)} pass-through · {b.get("removed", 0)} removed'),
           (f'{cv["pct_rules"]}%', 'Transform rules translated', f'{cv["rules"]} rules')])
    st.caption(f'{r["target_label"]} · {r["approach_label"]} · {r["mode_label"]}')
    t = st.tabs(['Objects', 'Not converted / review', 'Mapping', 'Generated code', 'Run steps', 'Downloads'])
    with t[0]:
        df([{'object': o['object'], 'kind': o['kind'], 'status': o['status'], 'pattern': o.get('pattern') or '',
             'components / tasks': str(o.get('components') or o.get('tasks') or ''), 'unconverted items': len(o.get('unconverted', [])),
             'partial items': len(o.get('partial', [])), 'unresolved parameters': len(o.get('unresolved_params') or [])} for o in objs])
    with t[1]:
        un = [dict(object=o['object'], **u) for o in objs for u in o.get('unconverted', [])]
        pa = [dict(object=o['object'], **u) for o in objs for u in o.get('partial', [])]
        st.markdown(f'**Not converted ({len(un)})** - no verified rule exists; these need manual implementation')
        if un:
            df(un)
        else:
            st.success('Everything selected was converted.')
        st.markdown(f'**Partially converted ({len(pa)})** - generated, a reviewer must confirm')
        if pa:
            df(pa)
        else:
            st.caption('None.')
        up = [{'object': o['object'], 'parameter': str(p)} for o in objs for p in (o.get('unresolved_params') or [])]
        st.markdown(f'**Parameters computed at run time in Ab Initio ({len(up)})** - pass them with `--param NAME=VALUE`')
        if up:
            df(up)
        else:
            st.caption('None.')
        mr = [dict(object=o['object'], **m) for o in objs for m in (o.get('missing_refs') or [])]
        if mr:
            st.markdown('**Missing references**'); df(mr)
        rd = [{'object': o['object'], 'change': str(c)} for o in objs for c in (o.get('redesign_changes') or [])]
        if rd:
            st.markdown('**Redesign changes**'); df(rd)
        asm = [{'plan': o['object'], 'assumption': str(x)} for o in objs for x in (o.get('assumptions') or [])]
        if asm:
            st.markdown('**Plan assumptions**'); df(asm)
    with t[2]:
        m = pd.DataFrame(package.mapping_rows(pkg['selection']))
        st.dataframe(m, hide_index=True, width='stretch', height=420)
        rr = pd.DataFrame(package.rule_rows(pkg['selection']))
        if len(rr):
            st.markdown('**Transform rules**'); st.dataframe(rr, hide_index=True, width='stretch', height=300)
    with t[3]:
        files = sorted(os.path.relpath(os.path.join(dp, f), pkg['dir']).replace(os.sep, '/') for dp, _, fs in os.walk(pkg['dir']) for f in fs)
        pref = [f for f in files if f.startswith(('plans/', 'graphs/', 'pipelines/', 'databricks/', 'aws/'))]
        fsel = st.selectbox('File', pref + [f for f in files if f not in pref], key='r_file')
        txt = open(os.path.join(pkg['dir'], fsel), errors='replace', encoding='utf-8').read()
        lang = {'.py': 'python', '.yaml': 'yaml', '.yml': 'yaml', '.json': 'json', '.md': 'markdown', '.csv': 'text'}.get(os.path.splitext(fsel)[1], 'text')
        st.code(txt[:60000], language=lang, line_numbers=True)
    with t[4]:
        st.markdown(pkg['steps'])
    with t[5]:
        st.download_button('⬇ Complete package (zip)', open(pkg['zip'], 'rb').read(), os.path.basename(pkg['zip']), type='primary')
        st.download_button('⬇ Conversion report (Markdown)', open(os.path.join(pkg['dir'], 'CONVERSION_REPORT.md'), 'rb').read(), 'CONVERSION_REPORT.md')
        st.download_button('⬇ Run steps (Markdown)', pkg['steps'].encode(), 'RUN_STEPS.md')
        for n in ('mapping_components.csv', 'mapping_rules.csv'):
            pth = os.path.join(pkg['dir'], n)
            if os.path.exists(pth):
                st.download_button(f'⬇ {n}', open(pth, 'rb').read(), n)


def _run_params(sel):
    """Parameters Ab Initio computes from the clock are pinned so both sides use the same value (editable)."""
    today = datetime.date.today().strftime('%Y%m%d')
    out = {}
    for g in sel['graphs'].values():
        for k, v in (g.get('expressions') or {}).items():
            if k not in out and re.search(r'current_(timestamp|date)', str(v)):
                out[k] = today
        for k, v in g['params'].items():
            if k not in out and isinstance(v, str) and 'now()' in v:
                out[k] = today
    return '\n'.join(f'{k}={v}' for k, v in out.items())


def p_testdata():
    a = need_analysis()
    hero('Test data & run', 'Generate the same input files for Ab Initio and the converted code, then run the converted process')
    src = st.radio('Generate test data for', ['A converted package', 'Objects (no conversion needed)'], horizontal=True, key='t_src')
    pkg = None
    if src == 'A converted package':
        pkg = _pick_conversion()
        if not pkg:
            return
        sel = pkg['selection']
    else:
        pool = sorted(list(a['plans']) + list(a['psets']) + list(a['graphs']))
        objs = st.multiselect('Objects', pool, default=['plan/poc_cdc.plan'] if 'plan/poc_cdc.plan' in pool else None, key='t_objs')
        if not objs:
            return
        sel = convert.expand_selection(objs, SS.cc, 'like_for_like')
    c1, c2, c3 = st.columns(3)
    n = c1.number_input('Records per file', 10, 100000, 200, step=50, key='t_n')
    seed = c2.number_input('Seed (same seed = same data)', 0, 10 ** 6, 42, key='t_seed')
    params_txt = c3.text_area('Run parameters (NAME=VALUE, one per line)', _run_params(sel), height=90, key=f't_par_{id(sel)}')
    params = dict(l.split('=', 1) for l in params_txt.splitlines() if '=' in l)
    dml_dirs = [os.path.join(p['root'], 'dml') for p in SS.ws.projects]
    if st.button('Generate test data', type='primary'):
        out = os.path.join(WORK, 'testdata', datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
        with st.spinner('Generating...'):
            res = testdata.generate(sel, out, int(n), int(seed), dml_dirs)
        res.update(sel=sel, pkg=pkg, params=params)
        SS.tdata = res
    td = SS.get('tdata')
    if not td:
        st.caption('Nothing generated yet.')
        return
    cards([(len(td['manifest']), 'Files generated'), (sum(m['records'] for m in td['manifest']), 'Records'),
           (len({m['run'] for m in td['manifest']}), 'Runs covered'), (len(td['issues']), 'Inputs not generated', '', 'warn' if td['issues'] else 'good')])
    df([{k: m[k] for k in ('run', 'component', 'role', 'file', 'abinitio_path', 'records', 'key')} for m in td['manifest']])
    for i in td['issues']:
        st.warning(i)
    cases = [dict(run=m['run'], **c) for m in td['manifest'] if m.get('cases') and m['role'] == 'current' for c in (m['cases'] if isinstance(m['cases'], list) else [{'case': k, 'records': v} for k, v in m['cases'].items()])]
    if cases:
        with st.expander('CDC test cases covered'):
            df(cases)
    c1, c2 = st.columns([1, 2])
    c1.download_button('⬇ Download test data for Ab Initio (zip)', open(td['zip'], 'rb').read(), os.path.basename(td['zip']), type='primary')
    with c2.expander('How to run Ab Initio with this data'):
        st.markdown(open(os.path.join(td['dir'], 'TEST_DATA_README.md'), encoding='utf-8').read())
    if td['manifest']:
        f = st.selectbox('Preview file', [m['file'] for m in td['manifest']], key='t_prev')
        st.code(open(os.path.join(td['dir'], f), errors='replace', encoding='utf-8').read()[:4000], language='text')
    st.markdown('<div class="sec">Run the converted process on this data</div>', unsafe_allow_html=True)
    p = td.get('pkg')
    if not p:
        st.info('Test data was generated without a conversion. Convert the objects, then generate from the package to run here.')
        return
    if p['target'] not in ('pyspark_onprem', 'pattern_ops', 'pyspark_aws'):
        st.info(f'{TARGET_SHORT[p["target"]]} code runs in that platform (see Run steps). For a local proof, convert the same objects to PySpark on-prem.')
        return
    st.caption('Runs locally with Spark in local mode. Every original Ab Initio input and output directory is mapped to a private work folder, '
               'so no original path is touched.')
    if st.button('Run converted process', type='primary'):
        wd = os.path.join(WORK, 'runs', datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
        pairs = runner.output_pairs(p['selection'], td['params'], wd, os.path.join(wd, '_abinitio'), dml_dirs)
        with st.spinner('Running on Spark (local mode)...'):
            res = runner.run_package(p, td, wd, td['params'], target='pattern_ops' if p['target'] == 'pattern_ops' else 'pyspark_onprem',
                                     extra_dirs=[os.path.dirname(x['abinitio_path']) for x in pairs])
        SS.setdefault('runs', []).append({'dir': wd, 'results': res, 'pairs': pairs, 'pkg': p, 'td': td,
                                          'when': datetime.datetime.now().strftime('%H:%M:%S')})
    runs = SS.get('runs') or []
    if runs:
        rn = runs[-1]
        df([{'run': r['run'], 'kind': r['kind'], 'status': r['status'], 'seconds': r['summary'].get('seconds', ''), 'exit code': r['exit_code']} for r in rn['results']])
        for r in rn['results']:
            if r['status'] != 'succeeded':
                with st.expander(f'Log: {r["run"]}'):
                    st.code(r['command'] + '\n\n' + r['log_tail'])
        outs = [x for x in rn['pairs'] if os.path.exists(x['target'])]
        st.markdown(f'**Outputs produced ({len(outs)})**')
        df([{'file': x['name'], 'Ab Initio path': x['abinitio_path'], 'records': sum(1 for _ in open(x['target'], errors='replace', encoding='utf-8'))} for x in outs])
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, 'w') as z:
            for x in outs:
                z.write(x['target'], x['name'])
        st.download_button('⬇ Converted outputs (zip)', bio.getvalue(), 'converted_outputs.zip')
        if st.button('Continue to Regression →'):
            goto('Regression')


def p_regression():
    a = need_analysis()
    hero('Regression', 'Upload Ab Initio outputs from the same test data; reconcile them record by record with the converted outputs')
    st.caption('Ab Initio itself runs on your Ab Initio server - this studio has no Co>Operating System. Upload what that run produced.')
    t = st.tabs(['Reconcile a converted run', 'Ad-hoc file comparison'])
    with t[0]:
        runs = SS.get('runs') or []
        if not runs:
            st.info('Run a converted process on the **Test data & run** page first.')
        else:
            i = st.selectbox('Converted run', range(len(runs)), index=len(runs) - 1, format_func=lambda i: f'#{i + 1} {runs[i]["when"]} - {runs[i]["dir"]}')
            rn = runs[i]
            st.markdown('**Expected Ab Initio outputs** (match is by file name)')
            df([{'file': x['name'], 'Ab Initio path': x['abinitio_path'], 'key': x['key'], 'layout': os.path.basename(x['dml'])} for x in rn['pairs']])
            ups = st.file_uploader('Ab Initio output files (individual files or a zip)', accept_multiple_files=True, key=f'g_up_{i}')
            ai_dir = os.path.join(rn['dir'], '_abinitio')
            if ups:
                os.makedirs(ai_dir, exist_ok=True)
                for u in ups:
                    if u.name.lower().endswith('.zip'):
                        safe_extract(u.getvalue(), ai_dir)
                        for dp, _, fs in os.walk(ai_dir):
                            for f in fs:
                                if dp != ai_dir:
                                    shutil.move(os.path.join(dp, f), os.path.join(ai_dir, f))
                    else:
                        open(os.path.join(ai_dir, os.path.basename(u.name)), 'wb').write(u.getvalue())
            have = set(os.listdir(ai_dir)) if os.path.isdir(ai_dir) else set()
            st.caption(f'{len([x for x in rn["pairs"] if x["name"] in have])} of {len(rn["pairs"])} expected files uploaded.')
            if st.button('Reconcile', type='primary', disabled=not have):
                dml_dirs = [os.path.join(p['root'], 'dml') for p in SS.ws.projects]
                pairs = [dict(x, abinitio=os.path.join(ai_dir, x['name'])) for x in rn['pairs']]
                SS.recon = dict(zip(('summary', 'details'), recon.reconcile_pairs(pairs, dml_dirs)), run=rn['dir'])
            _show_recon(rn['dir'])
    with t[1]:
        c1, c2 = st.columns(2)
        fa = c1.file_uploader('Ab Initio output file', key='g_fa')
        ft = c2.file_uploader('Converted (target) output file', key='g_ft')
        dmls = {(os.path.relpath(os.path.join(dp, f), SS.root).replace(os.sep, '/') if p['primary'] else f'{p["name"]}::{f}'): os.path.join(dp, f)
                for p in SS.ws.projects for dp, _, fs in os.walk(p['root']) for f in fs if f.endswith('.dml')}
        c1, c2 = st.columns(2)
        dml = dmls.get(c1.selectbox('Record format (DML)', sorted(dmls), key='g_dml'))
        key = c2.text_input('Key fields (comma separated; blank = first field)', key='g_key')
        if st.button('Compare files', disabled=not (fa and ft)):
            d = os.path.join(WORK, 'adhoc', datetime.datetime.now().strftime('%Y%m%d_%H%M%S')); os.makedirs(d)
            pa_, pt_ = os.path.join(d, 'abinitio_' + fa.name), os.path.join(d, 'target_' + ft.name)
            open(pa_, 'wb').write(fa.getvalue()); open(pt_, 'wb').write(ft.getvalue())
            SS.recon = dict(zip(('summary', 'details'), recon.reconcile_pairs([{'name': fa.name, 'abinitio': pa_, 'target': pt_, 'dml': dml, 'key': key}])), run=d)
            _show_recon(d)


def _show_recon(run_dir):
    rc = SS.get('recon')
    if not rc or rc.get('run') != run_dir:
        return
    s = rc['summary']
    ok = all(x.get('status') == 'MATCH' for x in s)
    st.markdown(f'<div class="card {"good" if ok else "bad"}"><div class="v">{"PASS" if ok else "FAIL"}</div>'
                f'<div class="l">{sum(x.get("status") == "MATCH" for x in s)} of {len(s)} outputs match exactly</div></div>', unsafe_allow_html=True)
    st.write('')
    miss = [x['output'] for x in s if x.get('status') == 'MISSING FILE']
    if miss:
        st.warning(f'Regression incomplete: {len(miss)} expected output(s) not reconciled because the file is missing - ' + ', '.join(miss))
    df(s)
    if rc['details']:
        st.markdown('**Differences**')
        d = pd.DataFrame(rc['details'])
        st.dataframe(d, hide_index=True, width='stretch', height=360)
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine='openpyxl') as xw:
        pd.DataFrame(s).to_excel(xw, sheet_name='Summary', index=False)
        pd.DataFrame(rc['details'] or [{'result': 'no differences'}]).to_excel(xw, sheet_name='Differences', index=False)
    st.download_button('⬇ Reconciliation report (Excel)', bio.getvalue(), 'reconciliation_report.xlsx')


def p_kb():
    hero('Knowledge base', 'Dedicated Ab Initio → Spark migration knowledge: methodology, patterns, component and function mappings, run guides')
    c1, c2 = st.columns([3, 1])
    if SS.kb_url:
        c2.link_button('Open enterprise knowledge base ↗', SS.kb_url, width='stretch')
    else:
        c2.caption('Set the enterprise knowledge base link in the sidebar Settings.')
    qy = c1.text_input('Search the knowledge base', placeholder='e.g. rollup, CDC, Databricks, path-map, regression', key='k_q')
    secs = kb.sections()
    if qy:
        hits = kb.search(qy, k=6, secs=secs)
        if not hits:
            st.caption('No matching articles.')
        for h in hits:
            with st.expander(f'{h["title"]} › {h["section"]}', expanded=True):
                st.markdown(h['text'])
    st.markdown('<div class="sec">Browse</div>', unsafe_allow_html=True)
    arts = {kb.title(t) or slug: t for slug, t in kb.articles()}
    sel_ = st.selectbox('Article', list(arts), key='k_art')
    st.markdown(arts[sel_])


def p_chat():
    a = need_analysis()
    hero('Assistant', 'Ask anything about this sandbox, its lineage, the conversion or the migration approach')
    llm = 'Azure OpenAI' if os.environ.get('AZURE_OPENAI_ENDPOINT') else 'OpenAI' if os.environ.get('OPENAI_API_KEY') else None
    st.caption(f'Answers come from the sandbox analysis and the knowledge base{f", phrased by {llm}" if llm else " (offline mode)"}.')
    SS.setdefault('chat', [])
    sug = ['How many graphs, psets and plans are there?', 'Which other sandboxes are needed?', 'What uses mp/poc_cdc.mp?',
           'Which objects are unreferenced?', 'How is Rollup converted?', 'How do I run on Databricks?']
    cs = st.columns(3) * ((len(sug) + 2) // 3)
    clicked = None
    for c, s in zip(cs, sug):
        if c.button(s, key='sug_' + s, width='stretch'):
            clicked = s
    for m in SS.chat:
        with st.chat_message(m['role']):
            st.markdown(m['content'])
    qy = st.chat_input('Ask about the sandbox, lineage, conversion...') or clicked
    if qy:
        SS.chat.append({'role': 'user', 'content': qy})
        with st.chat_message('user'):
            st.markdown(qy)
        conv = (SS.get('conversions') or [None])[-1]
        ans, _ = chat.answer(qy, a, conv, history=SS.chat[:-1])
        SS.chat.append({'role': 'assistant', 'content': ans})
        with st.chat_message('assistant'):
            st.markdown(ans)
    if SS.chat and st.button('Clear conversation'):
        SS.chat = []; st.rerun()


{'Home': p_home, 'Sandbox analysis': p_analysis, 'External dependencies': p_external, 'Lineage': p_lineage, 'Dataset catalogue': p_datasets,
 'Migration strategy': p_strategy, 'Migration workbench': p_workbench, 'Conversion results': p_results, 'Test data & run': p_testdata,
 'Regression': p_regression, 'Knowledge base': p_kb, 'Assistant': p_chat}[page]()
st.markdown('<div class="foot"><span>Capgemini &middot; Ab Initio Modernisation Studio</span>'
            '<span>Analysis is read-only. Conversion, test data, runs and regression start only when you press their button.</span></div>',
            unsafe_allow_html=True)
