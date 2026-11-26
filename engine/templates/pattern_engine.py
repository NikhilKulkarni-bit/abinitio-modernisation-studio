"""Pattern Ops engine: executes a pipeline specification (YAML) produced by the migration studio.

    python pattern_engine.py pipelines/<graph>.yaml [--config config/<pset>.json] [--path-map OLD=NEW] [--param K=V]

Each pipeline is a list of steps whose `type` selects a reusable pattern implementation in abi_runtime.
Changing behaviour = editing YAML, not code.
"""
import argparse
import json
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import abi_runtime as rt  # noqa: E402

UNION = {'Gather', 'Merge', 'Interleave', 'Concatenate', 'Departition', 'Gather Transactions'}


def _rules(tr):
    return [(r['target'], r['sql']) for r in (tr or {}).get('rules', []) if r['target'] != '*']


def execute(spark, spec, params=None, path_map=None, out_format='abinitio'):
    ctx = rt.Context(spark, spec['params'], params, path_map, spec.get('expressions'), HERE)
    P, d = ctx.P, {}

    def ref(keys):
        keys = [k for k in keys if k in d]
        return None if not keys else d[keys[0]] if len(keys) == 1 else rt.gather(*[d[k] for k in keys])

    def first_in(n):
        for k in ('in', 'in0', 'read'):
            if k in n['inputs']:
                return ref(n['inputs'][k])
        return ref([i for v in n['inputs'].values() for i in v])

    pat = spec.get('pattern')
    nodes = {n['name']: n for n in spec['nodes']}
    if pat and pat['name'] == 'cdc':
        h, c = nodes[pat['history']]['io'], nodes[pat['current']]['io']
        hist, curr = ctx.read(h['path'], h['dml'], pat['history']), ctx.read(c['path'], c['dml'], pat['current'])
        cdc, new_hist = rt.cdc(hist, curr, rt.sub(pat['key'], P), matched_from=pat.get('matched_from', 'history'))
        new_hist.df = new_hist.df.localCheckpoint(eager=True)
        for ds, nm in ((cdc, pat['cdc_output']), (new_hist, pat['history_output'])):
            io = nodes[nm]['io']
            ctx.write(ds, io['path'], io['dml'] or None, nm, out_format)
        return ctx.stats
    for n in spec['nodes']:
        t, nm = n['type'], n['name']
        if n['status'] == 'removed' or t == 'Trash':
            continue
        if 'io' in n and 'path' in n['io'] and not n['inputs']:
            d[nm + '.read'] = ctx.read(n['io']['path'], n['io']['dml'], nm)
        elif 'io' in n and 'path' in n['io']:
            ctx.write(ref([i for v in n['inputs'].values() for i in v]), n['io']['path'], n['io']['dml'] or None, nm, out_format)
        elif t == 'Reformat':
            src = first_in(n)
            for port, tr in (n.get('outputs') or {}).items():
                if tr and tr.get('filter_sql'):
                    ok, rej = rt.validate(src, tr['filter_sql'])
                    d[nm + '.reject' + port[3:]] = rej
                    d[nm + '.' + port] = rt.reformat(ok, _rules(tr), star=tr.get('star_from') is not None)
                else:
                    d[nm + '.' + port] = rt.reformat(src, _rules(tr), star=(tr or {}).get('star_from') is not None) if tr else src
            d[nm + '.out'] = d.get(nm + '.out0')
        elif t == 'Filter by Expression' and n.get('select_sql'):
            d[nm + '.out'], d[nm + '.deselect'] = rt.filter_by_expression(first_in(n), n['select_sql'])
        elif t == 'Join':
            ports = sorted(k for k in n['inputs'] if k.startswith('in'))
            x = n.get('xfr') or {}
            d[nm + '.out'] = rt.join([ref(n['inputs'][p]) for p in ports], rt.sub(n['key'], P),
                                     'inner' if n['join_type'] == 'explicit' else n['join_type'], _rules(x),
                                     star_from=x.get('star_from'), required=n.get('required'))
        elif t in ('Sort', 'Sort within Groups') and not n.get('redesign'):
            d[nm + '.out'] = rt.sort(first_in(n), rt.sub(n['key'], P))
        elif t == 'Dedup Sorted':
            d[nm + '.out'] = rt.dedup(first_in(n), rt.sub(n['key'], P), n.get('keep', 'first'))
        elif t == 'Rollup' and n['status'] != 'unconverted' and n.get('transform'):
            d[nm + '.out'] = rt.rollup(first_in(n), rt.sub(n['key'], P), _rules(n['transform']))
        else:
            src = ref([i for v in n['inputs'].values() for i in v]) if t in UNION else first_in(n)
            for p in ('out', 'out0', 'out1', 'out2', 'out3'):
                d[nm + '.' + p] = src
    return ctx.stats


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('pipeline')
    ap.add_argument('--config')
    ap.add_argument('--param', action='append', default=[])
    ap.add_argument('--path-map', action='append', default=[])
    ap.add_argument('--master')
    ap.add_argument('--format', default='abinitio', choices=['abinitio', 'parquet', 'delta'])
    a = ap.parse_args()
    spec = yaml.safe_load(open(a.pipeline, encoding='utf-8'))
    params = json.load(open(a.config, encoding='utf-8'))['params'] if a.config else {}
    params.update(dict(p.split('=', 1) for p in a.param))
    spark = rt.spark_session(spec['name'], a.master)
    try:
        res = {'pipeline': a.pipeline, 'status': 'succeeded', 'steps': execute(spark, spec, params, dict(p.split('=', 1) for p in a.path_map), a.format)}
        code = 0
    except Exception as e:  # noqa: BLE001
        res, code = {'pipeline': a.pipeline, 'status': 'failed', 'error': str(e)[:2000]}, 1
    print(json.dumps(res, indent=2, default=str))
    spark.stop()
    sys.exit(code)
