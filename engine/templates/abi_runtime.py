"""abi_runtime - small runtime shared by all code converted from Ab Initio.

Reads/writes Ab Initio style delimited and fixed-width files from DML, substitutes graph/pset parameters,
and implements the component semantics used by the generated code (reformat, join, dedup, rollup, CDC...).
"""
import argparse
import json
import os
import re
import sys
import time
import uuid

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from abi_dml import load_dml, parse_dml, spark_date_fmt  # noqa: E402

# Windows (or ABI_LOCAL_IO=1): local files are read/written by Python, so Spark needs no winutils/HADOOP_HOME.
LOCAL_IO = os.name == 'nt' or os.environ.get('ABI_LOCAL_IO') == '1'


def _read_text(spark, path, rec='\n'):
    if LOCAL_IO and '://' not in path:
        with open(path, encoding='utf-8', newline='') as f:
            data = f.read()
        lines = re.split(r'\r\n|\r|\n', data) if rec == '\n' else data.split(rec)
        if lines and lines[-1] == '':
            lines.pop()
        return spark.createDataFrame([(x,) for x in lines], 'value string')
    reader = spark.read.option('lineSep', rec) if rec != '\n' else spark.read
    return reader.text(path)


class DS:
    """A flow: DataFrame plus the DML record spec describing it (may be None)."""

    def __init__(self, df, spec=None):
        self.df, self.spec = df, spec


# ---------------------------------------------------------------- parameters
def sub(s, P, depth=6):
    if not isinstance(s, str):
        return s
    for _ in range(depth):
        n = re.sub(r'\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)',
                   lambda m: str(P.get(m.group(1) or m.group(2), m.group(0))), s)
        if n == s:
            break
        s = n
    return s


def keys(spec):
    """'{a; b descending}' / 'a,b' -> [(field, ascending)]"""
    s = (spec or '').strip().strip('{}')
    out = []
    for part in re.split(r'[;,]', s):
        part = part.strip()
        if not part:
            continue
        bits = part.split()
        out.append((bits[0], not any(b.lower().startswith('desc') for b in bits[1:])))
    return out


class Context:
    def __init__(self, spark, defaults, params=None, path_map=None, expressions=None, base_dir=None):
        self.spark = spark
        self.P = dict(defaults)
        self.P.update(params or {})
        self.path_map = path_map or {}
        self.base_dir = base_dir or HERE
        self.stats = []
        for k, sql in (expressions or {}).items():
            if (params or {}).get(k) is None:
                self.P[k] = str(spark.sql(f'SELECT {sql} AS v').first()['v'])

    def path(self, raw):
        p = sub(raw, self.P)
        for old, new in sorted(self.path_map.items(), key=lambda kv: -len(kv[0])):
            if p.startswith(old):
                p = new + p[len(old):]
                break
        if '$' in p or p.startswith('@'):
            raise ValueError(f'Unresolved parameter in path {raw!r} -> {p!r}; pass it with --param NAME=VALUE')
        return p

    def dml(self, raw):
        if raw is None or raw == '':
            return None
        v = sub(raw, self.P)
        if 'record' in v and ('end' in v or ';' in v):
            return parse_dml(v)
        cand = [v, os.path.join(self.base_dir, 'dml', os.path.basename(v)), os.path.join(HERE, 'dml', os.path.basename(v))]
        for c in cand:
            if os.path.exists(c):
                return load_dml(c)
        raise FileNotFoundError(f'DML {raw!r} -> {v!r} not found (copy it into dml/)')

    # -------------------------------------------------------------- io
    def read(self, raw_path, raw_dml, name=''):
        spec = self.dml(raw_dml)
        path = self.path(raw_path)
        df = read_dataset(self.spark, path, spec)
        self.stats.append({'component': name, 'action': 'read', 'path': path})
        return DS(df, spec)

    def write(self, ds, raw_path, raw_dml=None, name='', fmt='abinitio'):
        spec = self.dml(raw_dml) if raw_dml else ds.spec
        path = self.path(raw_path)
        n = write_dataset(ds.df, path, spec, fmt)
        self.stats.append({'component': name, 'action': 'write', 'path': path, 'records': n})
        return n


# ---------------------------------------------------------------- file formats
def _cast(col, f):
    t = f['type']
    if t == 'string':
        return col
    s = F.trim(col)
    s = F.when(s == '', None).otherwise(s)
    if t == 'decimal':
        return s.cast(f'decimal(38,{f["scale"] if f.get("scale") is not None else 10})')
    if t == 'integer':
        return s.cast('bigint')
    if t == 'real':
        return s.cast('double')
    if t == 'date':
        return F.to_date(s, spark_date_fmt(f.get('fmt') or 'YYYYMMDD'))
    if t == 'datetime':
        return F.to_timestamp(s, spark_date_fmt(f.get('fmt') or 'YYYY-MM-DD HH24:MI:SS'))
    return col


def _fmt(col, f):
    t = f['type']
    if t == 'date':
        out = F.date_format(col, spark_date_fmt(f.get('fmt') or 'YYYYMMDD'))
    elif t == 'datetime':
        out = F.date_format(col, spark_date_fmt(f.get('fmt') or 'YYYY-MM-DD HH24:MI:SS'))
    elif t == 'decimal':
        s = col.cast('string')
        out = F.when(s.contains('.'), F.regexp_replace(F.regexp_replace(s, '0+$', ''), r'\.$', '')).otherwise(s)
        if f.get('scale') is not None:
            out = col.cast(f'decimal(38,{f["scale"]})').cast('string')
    else:
        out = col.cast('string')
    out = F.coalesce(out, F.lit(''))
    if f.get('width') and f.get('delimiter') is None:
        out = F.rpad(out, f['width'], ' ') if t in ('string', 'date', 'datetime') else F.lpad(out, f['width'], ' ')
    return out


def _fields(spec):
    return [vars(x) if not isinstance(x, dict) else x for x in spec.fields]


def read_dataset(spark, path, spec):
    if spec is None:
        raise ValueError(f'No DML for {path}; cannot read')
    flds = _fields(spec)
    if spec.layout == 'fixed':
        raw = _read_text(spark, path)
        cols, pos = [], 1
        for f in flds:
            cols += _typed_and_raw(F.substring('value', pos, f['width']), f)
            pos += f['width']
        return raw.select(*cols)
    delims = [f['delimiter'] for f in flds]
    rec = delims[-1] if delims and delims[-1] else '\n'
    raw = _read_text(spark, path, rec)
    inner = delims[:-1]
    if inner and len(set(inner)) == 1:
        parts = F.split(F.col('value'), re.escape(inner[0]), -1)
        cols = [c for i, f in enumerate(flds) for c in _typed_and_raw(parts.getItem(i), f)]
    else:
        pat = '^' + ''.join('(.*?)' + re.escape(d) for d in inner) + '(.*)$'
        cols = [c for i, f in enumerate(flds) for c in _typed_and_raw(F.regexp_extract('value', pat, i + 1), f)]
    return raw.select(*cols)


RAW = '__raw__'


def _typed_and_raw(col, f):
    """Typed column plus (for non-string fields) the original text, so values that pass through
    unchanged are written back byte-for-byte (e.g. leading zeros in decimals), as Ab Initio does."""
    if f['type'] == 'string':
        return [col.alias(f['name'])]
    return [_cast(col, f).alias(f['name']), col.alias(RAW + f['name'])]


def data_columns(df):
    return [c for c in df.columns if not c.startswith(RAW)]


def _spec_for(df, spec):
    if spec is not None:
        return spec
    from abi_dml import Field, Record
    names = data_columns(df)
    return Record([Field(n, 'string', delimiter='|' if i < len(names) - 1 else '\n') for i, n in enumerate(names)])


def write_dataset(df, path, spec, fmt='abinitio'):
    spec = _spec_for(df, spec)
    flds = _fields(spec)
    cols = set(df.columns)
    sel = [F.col(f'`{f["name"]}`') if f['name'] in cols else F.lit(None) for f in flds]
    if fmt in ('parquet', 'delta'):
        df.select(*[c.alias(f['name']) for c, f in zip(sel, flds)]).write.mode('overwrite').format(fmt).save(path)
        return df.count()
    parts = []
    for c, f in zip(sel, flds):
        txt = _fmt(c, f)
        if RAW + f['name'] in cols and f['type'] != 'string':
            raw = F.col(f'`{RAW}{f["name"]}`')
            txt = F.when(_cast(raw, f).eqNullSafe(c), raw).otherwise(txt)
        parts.append(txt)
        if f.get('delimiter') is not None and f is not flds[-1]:
            parts.append(F.lit(f['delimiter']))
    last = flds[-1].get('delimiter') if flds else '\n'
    line = F.concat(*parts) if parts else F.lit('')
    out = df.select(line.alias('value')).cache()
    n = out.count()
    _write_single_text(out, path, last if last is not None else '')
    out.unpersist()
    return n


def _write_single_text(df, path, rec_delim):
    if LOCAL_IO and '://' not in path:
        sep = rec_delim if rec_delim not in ('\n', '') else '\n'
        rows = [row[0] for row in df.collect()]
        os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
        with open(path, 'w', encoding='utf-8', newline='') as f:
            for v in rows:
                f.write((v or '') + sep)
        return
    spark = df.sparkSession
    tmp = path.rstrip('/') + f'.__tmp_{uuid.uuid4().hex[:8]}'
    w = df.coalesce(1).write.mode('overwrite')
    if rec_delim not in ('\n', ''):
        w = w.option('lineSep', rec_delim)
    w.text(tmp)
    jvm = spark._jvm
    conf = spark._jsc.hadoopConfiguration()
    src_dir = jvm.org.apache.hadoop.fs.Path(tmp)
    fs = src_dir.getFileSystem(conf)
    part = [s.getPath() for s in fs.listStatus(src_dir) if s.getPath().getName().startswith('part-')]
    dst = jvm.org.apache.hadoop.fs.Path(path)
    if fs.exists(dst):
        fs.delete(dst, True)
    if part:
        fs.rename(part[0], dst)
    else:
        fs.create(dst).close()
    fs.delete(src_dir, True)


# ---------------------------------------------------------------- components
def reformat(ds, rules, star=True, out_spec=None, keep_all=True):
    """rules: list of (target, spark_sql or None). None => unconverted -> NULL placeholder."""
    df = ds.df
    exprs = {t: (F.expr(sql) if sql else F.lit(None)) for t, sql in rules if t != '*'}
    if star:
        base = [F.col(f'`{c}`') for c in df.columns if c not in exprs]
        res = df.select(*base, *[e.alias(t) for t, e in exprs.items()])
    else:
        res = df.select(*[e.alias(t) for t, e in exprs.items()])
    if out_spec is not None:
        names = [f.name for f in out_spec.fields]
        res = res.select(*[F.col(f'`{n}`') if n in res.columns else F.lit(None).alias(n) for n in names])
    return DS(res, out_spec or ds.spec)


def validate(ds, keep_sql):
    ok = ds.df.filter(F.expr(keep_sql))
    rej = ds.df.filter(~F.expr(keep_sql))
    return DS(ok, ds.spec), DS(rej, ds.spec)


def filter_by_expression(ds, sql):
    cond = F.coalesce(F.expr(sql).cast('boolean'), F.lit(False))
    return DS(ds.df.filter(cond), ds.spec), DS(ds.df.filter(~cond), ds.spec)


def gather(*dss):
    dss = [d for d in dss if d is not None]
    df = dss[0].df
    for d in dss[1:]:
        df = df.unionByName(d.df, allowMissingColumns=True)
    return DS(df, dss[0].spec)


def sort(ds, key):
    ks = keys(key)
    return DS(ds.df.orderBy(*[F.col(k).asc() if a else F.col(k).desc() for k, a in ks]), ds.spec)


def dedup(ds, key, keep='first'):
    ks = [k for k, _ in keys(key)]
    df = ds.df.withColumn('__seq', F.monotonically_increasing_id())
    w = Window.partitionBy(*ks)
    if keep.startswith('unique'):
        res = df.withColumn('__n', F.count('*').over(w)).filter('__n = 1').drop('__n')
    else:
        order = F.col('__seq').asc() if keep == 'first' else F.col('__seq').desc()
        res = df.withColumn('__r', F.row_number().over(w.orderBy(order))).filter('__r = 1').drop('__r')
    return DS(res.drop('__seq'), ds.spec)


def rollup(ds, key, aggs, out_spec=None):
    ks = [k for k, _ in keys(key)]
    agg_exprs = [F.expr(sql).alias(t) for t, sql in aggs if t not in ks and sql]
    res = ds.df.groupBy(*ks).agg(*agg_exprs) if agg_exprs else ds.df.select(*ks).distinct()
    return DS(res, out_spec)


def join(inputs, key, join_type='inner', rules=(), star_from=None, out_spec=None, required=None):
    """inputs: list of DS (in0, in1, ...). Key fields are matched by name on every input."""
    ks = [k for k, _ in keys(key)]
    aliased = [d.df.alias(f'in{i}') for i, d in enumerate(inputs)]
    df = aliased[0]
    for i, right in enumerate(aliased[1:], start=1):
        cond = [F.col(f'in0.`{k}`') == F.col(f'in{i}.`{k}`') for k in ks]
        how = join_type
        if required is not None:
            r0, r1 = required[0], required[i]
            how = 'inner' if r0 and r1 else 'left' if r0 else 'right' if r1 else 'full'
        df = df.join(right, cond, how)
    cols = []
    exprs = {t: sql for t, sql in rules if t != '*'}
    if star_from is not None:
        src = inputs[int(star_from[2:])].df.columns
        cols += [F.col(f'{star_from}.`{c}`').alias(c) for c in src if c not in exprs]
    for t, sql in exprs.items():
        cols.append((F.expr(sql) if sql else F.lit(None)).alias(t))
    if not cols:
        cols = [F.coalesce(*[F.col(f'in{i}.`{k}`') for i in range(len(inputs))]).alias(k) for k in ks]
    spec = out_spec or (inputs[int(star_from[2:])].spec if star_from else None)
    return DS(df.select(*cols), spec)


def cdc(hist, curr, key, compare=None, matched_from='history'):
    """Change-data-capture pattern: returns (cdc, new_history).

    A current record is 'changed' when any compared field differs from history (null-safe).
    matched_from: which side's record is kept for unchanged keys (the join's `out.* :: inN.*`).
    cdc = changed + new; new_history = unchanged history + changed/new current + history-only."""
    ks = [k for k, _ in keys(key)]
    fields = compare or data_columns(curr.df)
    h, c = hist.df.alias('h'), curr.df.alias('c')
    j = c.join(h, [F.col(f'c.`{k}`') == F.col(f'h.`{k}`') for k in ks], 'full')
    in_c = F.coalesce(*[F.col(f'c.`{k}`').isNotNull() for k in ks])
    in_h = F.coalesce(*[F.col(f'h.`{k}`').isNotNull() for k in ks])
    same = F.lit(True)
    for f in fields:
        same = same & F.col(f'c.`{f}`').eqNullSafe(F.col(f'h.`{f}`'))
    flagged = j.withColumn('__in_c', in_c).withColumn('__in_h', in_h).withColumn('__same', same)
    take_c = [F.col(f'c.`{x}`').alias(x) for x in curr.df.columns]
    take_h = [F.col(f'h.`{x}`').alias(x) for x in hist.df.columns]
    changed_or_new = flagged.filter('__in_c AND (NOT __in_h OR NOT __same)').select(*take_c)
    unchanged = flagged.filter('__in_c AND __in_h AND __same').select(*(take_c if matched_from == 'current' else take_h))
    hist_only = flagged.filter('__in_h AND NOT __in_c').select(*take_h)
    new_hist = unchanged.unionByName(changed_or_new).unionByName(hist_only)
    return DS(changed_or_new, curr.spec), DS(new_hist, hist.spec)


# ---------------------------------------------------------------- entry point
def spark_session(name, master=None):
    b = SparkSession.builder.appName(name)
    if master:
        b = b.master(master)
        if master.startswith('local'):
            b = b.config('spark.driver.bindAddress', '127.0.0.1').config('spark.driver.host', 'localhost')
    b = b.config('spark.sql.session.timeZone', 'UTC').config('spark.ui.showConsoleProgress', 'false')
    return b.getOrCreate()


def cli(run, name):
    ap = argparse.ArgumentParser(description=f'Run converted Ab Initio object {name}')
    ap.add_argument('--config', help='JSON file with parameter values (converted pset)')
    ap.add_argument('--param', action='append', default=[], help='NAME=VALUE (repeatable)')
    ap.add_argument('--path-map', action='append', default=[], help='OLD_PREFIX=NEW_PREFIX (repeatable)')
    ap.add_argument('--master')
    ap.add_argument('--summary', help='write run summary JSON here')
    a = ap.parse_args()
    params = {}
    if a.config:
        with open(a.config, encoding='utf-8') as f:
            params.update(json.load(f).get('params', {}))
    params.update(dict(p.split('=', 1) for p in a.param))
    pm = dict(p.split('=', 1) for p in a.path_map)
    spark = spark_session(name, a.master)
    t0 = time.time()
    try:
        stats = run(spark, params, pm)
        res = {'object': name, 'status': 'succeeded', 'seconds': round(time.time() - t0, 1), 'steps': stats}
        code = 0
    except Exception as e:  # noqa: BLE001
        res = {'object': name, 'status': 'failed', 'error': str(e)[:2000]}
        code = 1
    print(json.dumps(res, indent=2, default=str))
    if a.summary:
        with open(a.summary, 'w', encoding='utf-8') as f:
            json.dump(res, f, indent=2, default=str)
    spark.stop()
    sys.exit(code)
