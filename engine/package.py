"""Write a converted package (code + configs + spec + report + run steps) for a selection of objects."""
import csv
import datetime
import io
import json
import os
import re
import shutil
import zipfile

import yaml

from .convert import (APPROACHES, MODES, TARGETS, TEMPLATES, _sid, expand_selection, gen_graph_code, gen_plan_code)


def coverage(sel):
    comps = [n for g in sel['graphs'].values() for n in g['nodes']]
    by = {}
    for n in comps:
        by[n['status']] = by.get(n['status'], 0) + 1
    rules = [r for g in sel['graphs'].values() for n in g['nodes']
             for tr in ([n.get('transform'), n.get('xfr')] + list((n.get('outputs') or {}).values())) if tr for r in tr['rules']]
    rby = {}
    for r in rules:
        rby[r['status']] = rby.get(r['status'], 0) + 1
    ok = by.get('converted', 0) + by.get('pass-through', 0) + by.get('removed', 0)
    return {'components': len(comps), 'by_status': by, 'pct_components': round(100 * ok / len(comps), 1) if comps else 100.0,
            'rules': len(rules), 'rules_by_status': rby,
            'pct_rules': round(100 * rby.get('converted', 0) / len(rules), 1) if rules else 100.0}


def object_status(g):
    st = {n['status'] for n in g['nodes']}
    if 'unconverted' in st:
        return 'partial' if st - {'unconverted'} else 'unconverted'
    return 'partial' if 'partial' in st or g['unresolved_params'] else 'converted'


def mapping_rows(sel):
    rows = []
    for gp, g in sel['graphs'].items():
        for n in g['nodes']:
            rows.append({'object': gp, 'component': n['name'], 'ab_initio_type': n['type'],
                         'target_construct': n.get('target') or '-', 'status': n['status'],
                         'redesign': n.get('redesign', ''), 'notes': ' | '.join(n['notes'])[:500]})
    return rows


def rule_rows(sel):
    rows = []
    for gp, g in sel['graphs'].items():
        for n in g['nodes']:
            trs = [('transform', n.get('transform')), ('join', n.get('xfr'))] + list((n.get('outputs') or {}).items())
            for port, tr in trs:
                for r in (tr or {}).get('rules', []):
                    rows.append({'object': gp, 'component': n['name'], 'port': port, 'target_field': r['target'],
                                 'ab_initio_rule': r['source'][:300], 'spark_sql': r['sql'] or '', 'status': r['status'], 'note': r['note']})
    return rows


def write_package(analysis, cc, objects, target, approach='like_for_like', mode='migration', out_dir='.', out_format='abinitio',
                  spec_override=None):
    sel = expand_selection(objects, cc, approach)
    if spec_override:
        for k, v in spec_override.items():
            if k in sel['graphs']:
                sel['graphs'][k] = v
    for g in sel['graphs'].values():
        _prune_pattern_params(g)
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    pkg_name = f'{cc.proj}_{target}_{approach}_{stamp}'
    root = os.path.join(out_dir, pkg_name)
    for d in ('graphs', 'config', 'plans', 'dml', 'spec'):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    shutil.copy(os.path.join(TEMPLATES, 'abi_runtime.py'), root)
    shutil.copy(os.path.join(TEMPLATES, 'abi_dml.py'), root)
    for proj in cc.ws.projects:
        for dp, _, fs in os.walk(proj['root']):
            for f in fs:
                if f.endswith('.dml'):
                    shutil.copy(os.path.join(dp, f), os.path.join(root, 'dml', f))
    graph_mod = {}
    for gp, g in sel['graphs'].items():
        mod = _sid(g['name'])
        graph_mod[gp] = mod
        with open(os.path.join(root, 'spec', f'{mod}.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump(g, f, sort_keys=False, width=140)
        with open(os.path.join(root, 'spec', f'{mod}.md'), 'w', encoding='utf-8') as f:
            f.write(functional_spec(g))
        if target != 'pattern_ops':
            with open(os.path.join(root, 'graphs', f'{mod}.py'), 'w', encoding='utf-8') as f:
                f.write(gen_graph_code(g, target, out_format))
    for pp, p in sel['psets'].items():
        with open(os.path.join(root, 'config', f'{_sid(p["name"])}.json'), 'w', encoding='utf-8') as f:
            json.dump({'pset': pp, 'graph': p['graph'], 'params': p['params'], 'unresolved_params': p['unresolved_params']}, f, indent=2)
    for pl, p in sel['plans'].items():
        with open(os.path.join(root, 'plans', f'{_sid(p["name"])}.py'), 'w', encoding='utf-8') as f:
            f.write(gen_plan_code(p, graph_mod, sel['psets']))
    if target == 'pattern_ops':
        _pattern_ops(root, sel, graph_mod)
    if target == 'pyspark_aws':
        _aws(root, sel, graph_mod)
    if target == 'databricks':
        _databricks(root, sel, graph_mod)
    report = build_report(analysis, sel, target, approach, mode, graph_mod)
    with open(os.path.join(root, 'conversion_report.json'), 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2, default=str)
    with open(os.path.join(root, 'CONVERSION_REPORT.md'), 'w', encoding='utf-8') as f:
        f.write(report_md(report))
    steps = run_steps(target, sel, graph_mod, pkg_name)
    with open(os.path.join(root, 'RUN_STEPS.md'), 'w', encoding='utf-8') as f:
        f.write(steps)
    for name, rows in (('mapping_components.csv', mapping_rows(sel)), ('mapping_rules.csv', rule_rows(sel))):
        with open(os.path.join(root, name), 'w', newline='', encoding='utf-8') as f:
            if rows:
                w = csv.DictWriter(f, fieldnames=list(rows[0]))
                w.writeheader(); w.writerows(rows)
    with open(os.path.join(root, 'requirements.txt'), 'w', encoding='utf-8') as f:
        f.write('pyspark>=3.3\npyyaml\n')
    zpath = root + '.zip'
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED) as z:
        for dp, _, fs in os.walk(root):
            for fn in fs:
                full = os.path.join(dp, fn)
                z.write(full, os.path.join(pkg_name, os.path.relpath(full, root)))
    return {'dir': root, 'zip': zpath, 'report': report, 'steps': steps, 'selection': sel, 'graph_mod': graph_mod}


def _prune_pattern_params(g):
    pat = g.get('pattern')
    if not pat or not g['unresolved_params']:
        return
    nodes = {n['name']: n for n in g['nodes']}
    used = json.dumps([nodes[pat[k]].get('io') for k in ('history', 'current', 'cdc_output', 'history_output')] + [pat['key']])
    keep = [u for u in g['unresolved_params'] if re.search(r'\$\{?' + re.escape(u['param']) + r'\b', used)]
    dropped = [u['param'] for u in g['unresolved_params'] if u not in keep]
    g['unresolved_params'] = keep
    if dropped:
        g.setdefault('redesign_changes', []).append(
            f'{pat["name"].upper()} pattern implementation does not use parameter(s) {", ".join(dropped)} (join DML / transform replaced by the pattern)')


def functional_spec(g):
    L = [f'# Functional specification - {g["name"]}', '', f'Source: `{g["object"]}`  |  approach: {g["approach"]}', '']
    if g.get('pattern'):
        p = g['pattern']
        L += ['## Pattern', f'**{p["name"].upper()}** - {p["description"]}. History input `{p["history"]}`, current input `{p["current"]}`, '
              f'key `{p["key"]}`; outputs `{p["cdc_output"]}` (changed + new) and `{p["history_output"]}` (rewritten history).', '']
    L += ['## Parameters', '| name | default |', '|---|---|']
    L += [f'| {k} | `{str(v)[:80]}` |' for k, v in g['params'].items() if not k.isupper()]
    if g['unresolved_params']:
        L += ['', '**Runtime-computed parameters (must be supplied):**'] + [f'- `{u["param"]}`: {u["reason"]}' for u in g['unresolved_params']]
    L += ['', '## Steps']
    for i, n in enumerate(g['nodes'], 1):
        L.append(f'{i}. **{n["name"]}** ({n["type"]}) -> {n.get("target") or "no mapping"} - *{n["status"]}*')
        if n.get('io'):
            L.append(f'   - dataset: `{n["io"].get("path") or n["io"].get("table")}` layout `{n["io"].get("dml") or "from upstream"}`')
        for tr in [n.get('transform'), n.get('xfr')] + list((n.get('outputs') or {}).values()):
            for r in (tr or {}).get('rules', [])[:40]:
                L.append(f'   - `{r["target"]}` = `{(r["sql"] or "UNCONVERTED: " + r["note"])[:160]}`')
        for note in n['notes'][:4]:
            L.append(f'   - note: {note}')
    if g.get('redesign_changes'):
        L += ['', '## Redesign decisions'] + [f'- {c}' for c in g['redesign_changes']]
    return '\n'.join(L) + '\n'


def build_report(analysis, sel, target, approach, mode, graph_mod):
    objs = []
    for gp, g in sel['graphs'].items():
        un = [n for n in g['nodes'] if n['status'] == 'unconverted']
        pa = [n for n in g['nodes'] if n['status'] == 'partial']
        ext = [{'ref': r, 'target': d} for s, d, r in analysis.get('missing', []) if s == gp][:20] if analysis else []
        objs.append({'object': gp, 'kind': 'graph', 'module': graph_mod[gp], 'status': object_status(g),
                     'pattern': (g.get('pattern') or {}).get('name'), 'components': len(g['nodes']),
                     'unconverted': [{'component': n['name'], 'type': n['type'], 'reason': '; '.join(n['notes'])[:400]} for n in un],
                     'partial': [{'component': n['name'], 'type': n['type'], 'reason': '; '.join(n['notes'])[:400]} for n in pa],
                     'unresolved_params': g['unresolved_params'], 'missing_refs': ext,
                     'redesign_changes': g.get('redesign_changes', [])})
    for pp, p in sel['psets'].items():
        objs.append({'object': pp, 'kind': 'pset', 'status': 'converted' if p['graph'] else 'unconverted',
                     'graph': p['graph'], 'unresolved_params': p['unresolved_params'],
                     'unconverted': [] if p['graph'] else [{'component': '-', 'type': 'pset', 'reason': f'graph {p["graph_ref"]} is {p["graph_status"]}'}]})
    for pl, p in sel['plans'].items():
        un = [t for t in p['tasks'] if t['status'] != 'converted']
        objs.append({'object': pl, 'kind': 'plan', 'status': 'converted' if not un else 'partial',
                     'tasks': len(p['tasks']), 'edges': p['edges'], 'assumptions': p['assumptions'],
                     'unconverted': [{'component': t['name'], 'type': t['type'], 'reason': '; '.join(t['notes'])} for t in un]})
    for s in sel['skipped']:
        objs.append({'object': s['object'], 'kind': 'other', 'status': 'not converted', 'unconverted': [{'component': '-', 'type': '-', 'reason': s['reason']}]})
    return {'generated': datetime.datetime.now().isoformat(timespec='seconds'), 'target': target, 'target_label': TARGETS[target],
            'approach': approach, 'approach_label': APPROACHES[approach], 'mode': mode, 'mode_label': MODES[mode],
            'coverage': coverage(sel), 'objects': objs}


def report_md(r):
    c = r['coverage']
    L = ['# Conversion report', '', f'- Target: **{r["target_label"]}**', f'- Approach: {r["approach_label"]}', f'- Mode: {r["mode_label"]}',
         f'- Components: {c["components"]} ({c["pct_components"]}% converted or not needed) - {c["by_status"]}',
         f'- Transform rules: {c["rules"]} ({c["pct_rules"]}% converted) - {c["rules_by_status"]}', '', '| object | kind | status | unconverted items |', '|---|---|---|---|']
    for o in r['objects']:
        L.append(f'| {o["object"]} | {o["kind"]} | {o["status"]} | {len(o.get("unconverted", []))} |')
    L += ['', '## What remains unconverted']
    for o in r['objects']:
        for u in o.get('unconverted', []):
            L.append(f'- `{o["object"]}` / {u["component"]} ({u["type"]}): {u["reason"]}')
        for u in o.get('unresolved_params', []):
            L.append(f'- `{o["object"]}` parameter `{u["param"]}`: {u["reason"]} - supply with `--param {u["param"]}=...`')
        for a in o.get('assumptions', []):
            L.append(f'- `{o["object"]}` assumption: {a}')
    return '\n'.join(L) + '\n'


def run_steps(target, sel, graph_mod, pkg):
    plans = [_sid(p['name']) for p in sel['plans'].values()]
    psets = [(_sid(p['name']), graph_mod.get(p['graph'])) for p in sel['psets'].values() if p['graph']]
    graphs = list(graph_mod.values())
    ex_plan = f'plans/{plans[0]}.py' if plans else None
    ex_graph = f'graphs/{psets[0][1]}.py --config config/{psets[0][0]}.json' if psets else (f'graphs/{graphs[0]}.py' if graphs else '')
    L = [f'# Run steps - {TARGETS[target]}', '', f'Package: `{pkg}`', '']
    common = ['## 1. Prerequisites', '- Java 8/11/17 and Python 3.9+', '- `pip install -r requirements.txt` (PySpark 3.3+ and PyYAML)', '',
              '## 2. Point the job at your data',
              'Paths keep their Ab Initio values. Remap them at run time, e.g. `--path-map /disk2/home/ravikaku/input=/data/in`.',
              'Runtime-computed parameters listed in CONVERSION_REPORT.md must be passed with `--param NAME=VALUE`.', '']
    if target == 'pyspark_onprem':
        L += common + ['## 3. Run', '```bash', 'zip -r app.zip abi_runtime.py abi_dml.py graphs dml']
        if ex_plan:
            L.append(f'spark-submit --master yarn --py-files app.zip --files config/*.json {ex_plan} --path-map OLD=NEW')
        L += [f'spark-submit --master yarn --py-files app.zip {ex_graph} --path-map OLD=NEW', '# local test without a cluster:',
              f'python {ex_plan or ex_graph.split(" ")[0]} --master "local[*]" --path-map OLD=NEW', '```', '',
              '## 4. Schedule', 'Replace the Ab Initio plan/graph call in Control-M / Autosys / cron with the spark-submit command. Exit code 0 = success, 1 = failure.']
    elif target == 'pyspark_aws':
        L += common + ['## 3. Upload', '```bash', 'aws s3 sync . s3://<bucket>/abi-migration/' + pkg + '/', 'aws s3 sync <input dir> s3://<bucket>/data/in/', '```',
                       '## 4a. Amazon EMR', '```bash', 'aws emr add-steps --cluster-id <j-XXXX> --steps file://aws/emr_steps.json', '```',
                       '`aws/emr_steps.json` contains one spark-submit step per plan/pset; edit the bucket name first.', '',
                       '## 4b. AWS Glue (4.0+)', 'Create a Spark job with script `aws/glue_job.py`, `--extra-py-files` = the uploaded `app.zip`, and job parameters `--OBJECT`, `--CONFIG`, `--PATH_MAP`.', '',
                       '## 5. Orchestrate', 'Use Step Functions / MWAA (Airflow) to call the EMR step or Glue job where the Ab Initio plan was scheduled.']
    elif target == 'databricks':
        L += ['## 1. Import', '- Workspace > Import the package folder (or `databricks workspace import-dir . /Shared/' + pkg + '`).',
              '- Put input files in a Unity Catalog volume, e.g. `/Volumes/<catalog>/<schema>/abi_in/`.', '',
              '## 2. Deploy the job', '```bash', 'databricks bundle deploy   # uses databricks.yml', 'databricks bundle run ' + (plans[0] if plans else (graphs[0] if graphs else 'job')), '```',
              'Or create a Workflows job from `databricks/job_*.json` (Jobs API 2.1). Task ordering follows the plan.', '',
              '## 3. Parameters', 'Notebooks in `databricks/notebooks/` expose `path_map` and `params` widgets (JSON).', '',
              '## 4. Redesign option', 'Set OUTPUT_FORMAT="delta" in the graph module to write Delta tables instead of Ab Initio-layout files.']
    else:
        L += common + ['## 3. Run a pipeline', '```bash', 'python pattern_engine.py pipelines/<graph>.yaml --config config/<pset>.json --path-map OLD=NEW --master "local[*]"', '```',
                       '## 4. Change behaviour', 'Edit the YAML (keys, rules, paths) - no code change needed. Patterns live in abi_runtime.py and are reused by every pipeline.',
                       '', '## 5. Plans', '`pipelines/plan_<name>.yaml` lists tasks and order; run each task with the command above, or the generated plan driver where provided.']
    L += ['', '## Verify', '- Compare outputs with Ab Initio using the Regression page of the studio (record-level recon).',
          '- See CONVERSION_REPORT.md for anything that was not converted.']
    return '\n'.join(L) + '\n'


def _pattern_ops(root, sel, graph_mod):
    os.makedirs(os.path.join(root, 'pipelines'), exist_ok=True)
    shutil.copy(os.path.join(TEMPLATES, 'pattern_engine.py'), root)
    for gp, g in sel['graphs'].items():
        with open(os.path.join(root, 'pipelines', f'{graph_mod[gp]}.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump(g, f, sort_keys=False, width=140)
    for p in sel['plans'].values():
        tasks = []
        for t in p['tasks']:
            tgt = t.get('target', '')
            ps = sel['psets'].get(tgt)
            tasks.append({'task': t['name'], 'pipeline': f'pipelines/{graph_mod.get(ps["graph"] if ps else tgt, "?")}.yaml',
                          'config': f'config/{_sid(ps["name"])}.json' if ps else None, 'status': t['status']})
        with open(os.path.join(root, 'pipelines', f'plan_{_sid(p["name"])}.yaml'), 'w', encoding='utf-8') as f:
            yaml.safe_dump({'plan': p['object'], 'tasks': tasks, 'order': p['edges']}, f, sort_keys=False)


def _aws(root, sel, graph_mod):
    os.makedirs(os.path.join(root, 'aws'), exist_ok=True)
    steps = []
    for p in sel['plans'].values():
        steps.append({'Name': p['name'], 'ActionOnFailure': 'CONTINUE', 'Type': 'Spark',
                      'Args': ['--deploy-mode', 'cluster', '--py-files', 's3://<bucket>/abi-migration/app.zip',
                               f's3://<bucket>/abi-migration/plans/{_sid(p["name"])}.py', '--path-map', '/disk2/home/ravikaku/input=s3://<bucket>/data/in']})
    for p in sel['psets'].values():
        if p['graph']:
            steps.append({'Name': p['name'], 'ActionOnFailure': 'CONTINUE', 'Type': 'Spark',
                          'Args': ['--deploy-mode', 'cluster', '--py-files', 's3://<bucket>/abi-migration/app.zip',
                                   f's3://<bucket>/abi-migration/graphs/{graph_mod[p["graph"]]}.py', '--config', f'config/{_sid(p["name"])}.json']})
    json.dump(steps, open(os.path.join(root, 'aws', 'emr_steps.json'), 'w', encoding='utf-8'), indent=2)
    open(os.path.join(root, 'aws', 'glue_job.py'), 'w', encoding='utf-8').write('''"""AWS Glue entry point: runs one converted graph or plan."""
import importlib
import json
import sys

from awsglue.utils import getResolvedOptions
from pyspark.context import SparkContext
from pyspark.sql import SparkSession

args = getResolvedOptions(sys.argv, ['OBJECT', 'CONFIG', 'PATH_MAP'])
spark = SparkSession(SparkContext.getOrCreate())
mod = importlib.import_module(args['OBJECT'])          # e.g. graphs.poc_cdc or plans.poc_cdc
params = json.load(open(args['CONFIG'], encoding='utf-8'))['params'] if args['CONFIG'] not in ('', 'none') else {}
pm = dict(p.split('=', 1) for p in args['PATH_MAP'].split(',') if p)
res = mod.run(spark, params, pm)
print(json.dumps(res, default=str))
''')


def _databricks(root, sel, graph_mod):
    nb = os.path.join(root, 'databricks', 'notebooks')
    os.makedirs(nb, exist_ok=True)
    for gp, mod in graph_mod.items():
        open(os.path.join(nb, f'run_{mod}.py'), 'w', encoding='utf-8').write(f'''# Databricks notebook source
# MAGIC %md ## {mod} - converted from `{gp}`

# COMMAND ----------
import json, os, sys
dbutils.widgets.text("params", "{{}}")
dbutils.widgets.text("path_map", "{{}}")
root = os.path.dirname(os.path.dirname(os.getcwd()))
sys.path.insert(0, root); sys.path.insert(0, os.path.join(root, "graphs"))
import {mod} as job
print(job.run(spark, json.loads(dbutils.widgets.get("params")), json.loads(dbutils.widgets.get("path_map"))))
''')
    jobs = {}
    for p in sel['plans'].values():
        tasks = []
        for t in p['tasks']:
            ps = sel['psets'].get(t.get('target', ''))
            gmod = graph_mod.get(ps['graph'] if ps else t.get('target', ''))
            if not gmod:
                continue
            params = json.dumps(ps['params']) if ps else '{}'
            tasks.append({'task_key': _sid(t['name']), 'notebook_task': {'notebook_path': f'databricks/notebooks/run_{gmod}', 'base_parameters': {'params': params, 'path_map': '{}'}},
                          'depends_on': [{'task_key': _sid(a)} for a, b in p['edges'] if b == t['name']]})
        jobs[_sid(p['name'])] = {'name': p['name'], 'tasks': tasks}
        json.dump(jobs[_sid(p['name'])], open(os.path.join(root, 'databricks', f'job_{_sid(p["name"])}.json'), 'w', encoding='utf-8'), indent=2)
    bundle = {'bundle': {'name': 'abi_migration'}, 'resources': {'jobs': jobs}, 'targets': {'dev': {'default': True}}}
    yaml.safe_dump(bundle, open(os.path.join(root, 'databricks.yml'), 'w', encoding='utf-8'), sort_keys=False)
