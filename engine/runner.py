"""Run a generated package locally (Spark local mode) on generated test data, then build recon pairs."""
import json
import os
import shutil
import subprocess
import sys

from .convert import _sid
from .testdata import sub

WRITERS = {'Output File', 'Intermediate File', 'Write Lookup'}


def _runs(sel, graph_mod, plan_first=True):
    runs = []
    for p in sel['plans'].values():
        runs.append({'kind': 'plan', 'name': p['name'], 'script': f'plans/{_sid(p["name"])}.py', 'config': None})
    in_plan = {t.get('target') for p in sel['plans'].values() for t in p['tasks']}
    for pp, p in sel['psets'].items():
        if p['graph'] and pp not in in_plan:
            runs.append({'kind': 'pset', 'name': p['name'], 'script': f'graphs/{graph_mod[p["graph"]]}.py',
                         'config': f'config/{_sid(p["name"])}.json', 'graph': p['graph']})
    with_pset = {p['graph'] for p in sel['psets'].values()}
    for gp, g in sel['graphs'].items():
        if gp not in with_pset:
            runs.append({'kind': 'graph', 'name': g['name'], 'script': f'graphs/{graph_mod[gp]}.py', 'config': None, 'graph': gp})
    return runs


def run_package(pkg, manifest, work_dir, params=None, master='local[*]', target='pyspark_onprem', python=sys.executable, timeout=1800,
                extra_dirs=()):
    """Copies the generated inputs into work_dir, maps every original Ab Initio input directory onto it, runs every plan/pset/graph."""
    os.makedirs(work_dir, exist_ok=True)
    for m in manifest['manifest']:
        shutil.copy(os.path.join(manifest['dir'], m['file']), os.path.join(work_dir, m['file']))
    dirs = sorted({os.path.dirname(m['abinitio_path']) for m in manifest['manifest'] if os.path.dirname(m['abinitio_path'])}
                  | {d for d in extra_dirs if d and '$' not in d}, key=len, reverse=True)
    pm = []
    for d in dirs:
        pm += ['--path-map', f'{d}={work_dir}'.replace(os.sep, '/')]
    pa = []
    for k, v in (params or {}).items():
        pa += ['--param', f'{k}={v}']
    sel, root = pkg['selection'], pkg['dir']
    results = []
    for r in _runs(sel, pkg['graph_mod']):
        if target == 'pattern_ops' and r['kind'] != 'plan':
            cmd = [python, 'pattern_engine.py', f'pipelines/{pkg["graph_mod"][r["graph"]]}.yaml'] + (['--config', r['config']] if r['config'] else [])
        elif target == 'pattern_ops':
            continue
        else:
            cmd = [python, r['script']] + (['--config', r['config']] if r['config'] and r['kind'] != 'plan' else [])
        cmd += pm + pa + ['--master', master]
        env = dict(os.environ, PYSPARK_PYTHON=python, PYSPARK_DRIVER_PYTHON=python, PYTHONUTF8='1')
        try:
            p = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=timeout, env=env)
            out = p.stdout
            js = out[out.find('{'):] if '{' in out else ''
            try:
                summary = json.loads(js)
            except ValueError:
                summary = {}
            results.append({'run': r['name'], 'kind': r['kind'], 'command': ' '.join(cmd), 'exit_code': p.returncode,
                            'status': 'succeeded' if p.returncode == 0 else 'failed', 'summary': summary,
                            'log_tail': (p.stderr or '')[-3000:]})
        except subprocess.TimeoutExpired:
            results.append({'run': r['name'], 'kind': r['kind'], 'command': ' '.join(cmd), 'exit_code': -1, 'status': 'timeout', 'summary': {}, 'log_tail': ''})
    return results


def output_pairs(sel, params, target_dir, abinitio_dir, dml_dirs=()):
    """One recon pair per writer of every pset/graph run: Ab Initio file vs converted file (matched by file name)."""
    pairs, seen = [], set()
    runs = [(p['name'], p['graph'], p['params']) for p in sel['psets'].values() if p['graph']]
    covered = {g for _, g, _ in runs}
    runs += [(g['name'], gp, {}) for gp, g in sel['graphs'].items() if gp not in covered]
    for run_name, gp, ov in runs:
        g = sel['graphs'][gp]
        P = dict(g['params']); P.update(ov); P.update(params or {})
        readers = [n for n in g['nodes'] if n.get('io', {}).get('dml') and not n['inputs']]
        pat = g.get('pattern') or {}
        key = sub(pat.get('key', ''), P)
        for n in g['nodes']:
            if n['type'] not in WRITERS or not n.get('io', {}).get('path'):
                continue
            path = sub(n['io']['path'], P)
            fn = os.path.basename(path)
            if fn in seen or '$' in fn:
                continue
            seen.add(fn)
            dml = sub(n['io'].get('dml') or (readers[0]['io']['dml'] if readers else ''), P)
            pairs.append({'name': fn, 'run': run_name, 'component': n['name'], 'abinitio': os.path.join(abinitio_dir, fn),
                          'target': os.path.join(target_dir, fn), 'dml': dml, 'key': key, 'abinitio_path': path})
    return pairs
