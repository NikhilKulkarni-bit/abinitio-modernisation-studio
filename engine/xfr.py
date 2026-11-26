"""Ab Initio DML transform (XFR) -> Spark SQL expression transpiler.

Translates the commonly used subset of the DML expression language. Anything outside that subset raises
Unsupported, which the converter records as an unconverted rule instead of guessing.
"""
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .dml import spark_date_fmt


class Unsupported(Exception):
    pass


TOK = re.compile(r'''\s*(?:
    (?P<num>\d+\.\d*|\.\d+|\d+)
  | (?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
  | (?P<op>::|==|!=|<=|>=|&&|\|\||<>|[-+*/%<>!(),.\[\]=;:{}?])
  | (?P<id>[A-Za-z_][A-Za-z0-9_]*)
)''', re.X)


def tokenize(s):
    out, i = [], 0
    s = s.rstrip()
    while i < len(s):
        m = TOK.match(s, i)
        if not m or m.end() == i:
            if s[i:].strip() == '':
                break
            raise Unsupported(f'unexpected text: {s[i:i+20]!r}')
        i = m.end()
        k = m.lastgroup
        out.append((k, m.group(k)))
    return out


def _sql_str(v):
    return "'" + v.replace('\\', '\\\\').replace("'", "\\'") + "'"


def _lit(raw):
    body = raw[1:-1]
    try:
        body = body.encode('latin-1', 'backslashreplace').decode('unicode_escape')
    except Exception:
        pass
    return _sql_str(body)


# name -> (spark template using {0},{1}..., or callable(args)->str)
FUNCS = {
    'string_concat': lambda a: f"concat({', '.join(a)})",
    'string_substring': lambda a: f"substring({a[0]}, {a[1]}, {a[2]})",
    'string_length': lambda a: f"length({a[0]})",
    'length_of': lambda a: f"length({a[0]})",
    'string_lrtrim': lambda a: f"trim({a[0]})",
    'string_ltrim': lambda a: f"ltrim({a[0]})",
    'string_trim': lambda a: f"rtrim({a[0]})",
    'string_upcase': lambda a: f"upper({a[0]})",
    'string_downcase': lambda a: f"lower({a[0]})",
    'string_index': lambda a: f"instr({a[0]}, {a[1]})",
    'string_replace': lambda a: f"replace({a[0]}, {a[1]}, {a[2]})",
    'string_lpad': lambda a: f"lpad({a[0]}, {a[1]}, {a[2] if len(a) > 2 else repr(' ')})",
    'string_pad': lambda a: f"rpad({a[0]}, {a[1]}, {a[2] if len(a) > 2 else repr(' ')})",
    'string_prefix': lambda a: f"substring({a[0]}, 1, {a[1]})",
    'string_suffix': lambda a: f"right({a[0]}, {a[1]})",
    'string_is_alphabetic': lambda a: f"({a[0]} RLIKE '^[A-Za-z]*$')",
    'string_is_numeric': lambda a: f"({a[0]} RLIKE '^[0-9]*$')",
    're_replace': lambda a: f"regexp_replace({a[0]}, {a[1]}, {a[2]})",
    're_get_match': lambda a: f"nullif(regexp_extract({a[0]}, {a[1]}, 0), '')",
    're_index': lambda a: f"(CASE WHEN {a[0]} RLIKE {a[1]} THEN 1 ELSE 0 END)",
    'is_null': lambda a: f"({a[0]} IS NULL)",
    'is_defined': lambda a: f"({a[0]} IS NOT NULL)",
    'is_valid': lambda a: f"({a[0]} IS NOT NULL)",
    'is_blank': lambda a: f"(trim({a[0]}) = '')",
    'first_defined': lambda a: f"coalesce({', '.join(a)})",
    'decimal_strip': lambda a: f"regexp_replace(trim({a[0]}), '^(-?)0+(?=\\\\d)', '$1')",
    'decimal_round': lambda a: f"round({a[0]}, {a[1] if len(a) > 1 else 0})",
    'decimal_truncate': lambda a: f"(floor({a[0]} * pow(10, {a[1]})) / pow(10, {a[1]}))",
    'math_abs': lambda a: f"abs({a[0]})",
    'math_log': lambda a: f"ln({a[0]})",
    'math_sqrt': lambda a: f"sqrt({a[0]})",
    'now': lambda a: "current_timestamp()",
    'now1': lambda a: "current_timestamp()",
    'today': lambda a: "current_date()",
    'date_add_days': lambda a: f"date_add({a[0]}, {a[1]})",
    'date_difference_days': lambda a: f"datediff({a[0]}, {a[1]})",
    'date_day_of_month': lambda a: f"dayofmonth({a[0]})",
    'date_month': lambda a: f"month({a[0]})",
    'date_year': lambda a: f"year({a[0]})",
    'datetime_add': lambda a: f"(cast({a[0]} AS timestamp) + make_interval(0,0,0,{a[1]},{a[2] if len(a) > 2 else 0},{a[3] if len(a) > 3 else 0},{a[4] if len(a) > 4 else 0}))",
    'force_error': lambda a: f"raise_error({a[0]})",
    'this_partition': lambda a: "0",
    'number_of_partitions': lambda a: "1",
    'random': lambda a: f"cast(floor(rand() * {a[0]}) AS bigint)",
    'string_char': lambda a: f"char({a[0]})",
    'string_compare': lambda a: f"(CASE WHEN {a[0]} < {a[1]} THEN -1 WHEN {a[0]} > {a[1]} THEN 1 ELSE 0 END)",
    'sum': lambda a: f"sum({a[0]})", 'count': lambda a: f"count({a[0] if a else '*'})",
    'min': lambda a: f"min({a[0]})", 'max': lambda a: f"max({a[0]})", 'avg': lambda a: f"avg({a[0]})",
    'first': lambda a: f"first({a[0]})", 'last': lambda a: f"last({a[0]})",
}
AGG_FUNCS = {'sum', 'count', 'min', 'max', 'avg', 'first', 'last'}
PARTIAL_FUNCS = {'random': 'random numbers differ from Ab Initio sequence',
                 'this_partition': 'serial semantics assumed', 'now': 'evaluated per Spark query, not per graph run'}


class Expr:
    """Pratt parser over DML expressions producing Spark SQL."""
    PREC = {'||': 1, 'or': 1, '&&': 2, 'and': 2, '==': 3, '!=': 3, '<>': 3, '<': 4, '>': 4, '<=': 4, '>=': 4,
            '+': 5, '-': 5, '*': 6, '/': 6, '%': 6}

    def __init__(self, toks, ctx):
        self.t, self.i, self.ctx = toks, 0, ctx

    def peek(self, k=0):
        return self.t[self.i + k] if self.i + k < len(self.t) else (None, None)

    def take(self, val=None):
        tok = self.peek()
        if val is not None and tok[1] != val:
            raise Unsupported(f'expected {val!r} got {tok[1]!r}')
        self.i += 1
        return tok

    def parse(self, rbp=0):
        left = self.nud()
        while True:
            k, v = self.peek()
            op = v if k in ('op', 'id') else None
            if op not in self.PREC or self.PREC[op] <= rbp:
                return left
            self.take()
            right = self.parse(self.PREC[op])
            sop = {'&&': 'AND', 'and': 'AND', '||': 'OR', 'or': 'OR', '==': '=', '<>': '!='}.get(op, op)
            if op == '+' and (self.ctx.is_str(left) or self.ctx.is_str(right)):
                left = f'concat({left}, {right})'
            else:
                left = f'({left} {sop} {right})'

    def nud(self):
        k, v = self.take()
        if k == 'num':
            return v
        if k == 'str':
            return self.ctx.mark_str(_lit(v))
        if v == '(':
            if self.peek()[0] == 'id' and self.peek()[1] in ('decimal', 'integer', 'string', 'date', 'datetime', 'real', 'utf8', 'unsigned') and self._looks_cast():
                typ = self._type()
                self.take(')')
                return self._cast(typ, self.parse(7))
            e = self.parse()
            self.take(')')
            return f'({e})'
        if v in ('!', 'not'):
            return f'(NOT {self.parse(7)})'
        if v == '-':
            return f'(-{self.parse(7)})'
        if v == 'if':
            self.take('(')
            c = self.parse()
            self.take(')')
            a = self.parse()
            if self.peek()[1] != 'else':
                return f'(CASE WHEN {c} THEN {a} END)'
            self.take('else')
            b = self.parse()
            return f'(CASE WHEN {c} THEN {a} ELSE {b} END)'
        if v in ('NULL', 'null'):
            return 'NULL'
        if k == 'id':
            if self.peek()[1] == '(':
                return self._call(v)
            name = v
            while self.peek()[1] == '.' and self.peek(1)[0] == 'id':
                self.take(); name += '.' + self.take()[1]
            if self.peek()[1] == '[':
                raise Unsupported(f'vector indexing on {name}')
            return self.ctx.ref(name)
        raise Unsupported(f'unexpected token {v!r}')

    def _looks_cast(self):
        depth, j = 0, self.i
        while j < len(self.t):
            tv = self.t[j][1]
            if tv == '(':
                depth += 1
            elif tv == ')':
                if depth == 0:
                    nxt = self.t[j + 1] if j + 1 < len(self.t) else (None, None)
                    return nxt[0] in ('id', 'num', 'str') or nxt[1] == '('
                depth -= 1
            j += 1
        return False

    def _type(self):
        parts = []
        depth = 0
        while True:
            k, v = self.peek()
            if v == ')' and depth == 0:
                break
            if v == '(':
                depth += 1
            if v == ')':
                depth -= 1
            parts.append(v); self.take()
        return ' '.join(parts)

    def _cast(self, typ, e):
        base = typ.split()[0] if not typ.startswith(('utf8', 'unsigned')) else typ.split()[1]
        if base == 'decimal':
            m = re.search(r'(\d+)\s*[.,]\s*(\d+)', typ)
            return f'cast({e} AS decimal(38,{m.group(2) if m else 10}))'
        if base == 'integer':
            return f'cast({e} AS bigint)'
        if base == 'real':
            return f'cast({e} AS double)'
        if base == 'string':
            return self.ctx.mark_str(f'cast({e} AS string)')
        if base in ('date', 'datetime'):
            m = re.search(r'"([^"]*)"', typ)
            fmt = spark_date_fmt(m.group(1)) if m else ('yyyyMMdd' if base == 'date' else 'yyyy-MM-dd HH:mm:ss')
            fn = 'to_date' if base == 'date' else 'to_timestamp'
            return f"(CASE WHEN typeof({e}) = 'string' THEN {fn}({e}, '{fmt}') ELSE cast({e} AS {'date' if base == 'date' else 'timestamp'}) END)" if False else f"{fn}(cast({e} AS string), '{fmt}')"
        raise Unsupported(f'cast to {typ}')

    def _call(self, name):
        self.take('(')
        args = []
        if self.peek()[1] != ')':
            while True:
                args.append(self.parse())
                if self.peek()[1] == ',':
                    self.take(); continue
                break
        self.take(')')
        if name in self.ctx.udfs:
            return self.ctx.inline(name, args)
        if name not in FUNCS:
            raise Unsupported(f'function {name}()')
        if name in AGG_FUNCS:
            self.ctx.aggregates = True
        if name in PARTIAL_FUNCS:
            self.ctx.partials.add(f'{name}(): {PARTIAL_FUNCS[name]}')
        r = FUNCS[name](args)
        if name.startswith('string_') or name in ('re_replace', 're_get_match'):
            r = self.ctx.mark_str(r)
        return r


@dataclass
class Rule:
    target: str
    source: str
    sql: Optional[str] = None
    status: str = 'converted'     # converted | partial | unconverted
    note: str = ''


@dataclass
class Transform:
    name: str
    params: List[str]
    rules: List[Rule] = field(default_factory=list)
    star_from: Optional[str] = None
    is_aggregate: bool = False
    filter_sql: Optional[str] = None
    notes: List[str] = field(default_factory=list)

    @property
    def status(self):
        st = {r.status for r in self.rules} or {'converted'}
        if 'unconverted' in st:
            return 'partial' if st - {'unconverted'} else 'unconverted'
        return 'partial' if 'partial' in st else 'converted'


class Ctx:
    def __init__(self, params, udfs=None):
        self.params = params
        self.vars: Dict[str, str] = {}
        self.udfs = udfs or {}
        self.strs = set()
        self.aggregates = False
        self.partials = set()

    def mark_str(self, s):
        self.strs.add(s)
        return s

    def is_str(self, s):
        return s in self.strs or s.startswith("'")

    def ref(self, name):
        if name in self.vars:
            return f'({self.vars[name]})'
        head, _, rest = name.partition('.')
        if head in self.params and rest:
            return f'{head}.`{rest}`' if len(self.params) > 1 else f'`{rest}`'
        if head in self.params:
            return '*'
        if head == 'out':
            raise Unsupported(f'reading output field {name}')
        raise Unsupported(f'unknown identifier {name} (graph parameter or external variable)')

    def inline(self, name, args):
        params, body = self.udfs[name]
        sub = Ctx(params, self.udfs)
        sub_vars = dict(zip(params, args))
        sub.ref = lambda n: f'({sub_vars[n]})' if n in sub_vars else Ctx.ref(sub, n)
        return translate_expr(body, sub)


def translate_expr(text, ctx):
    p = Expr(tokenize(text), ctx)
    e = p.parse()
    if p.i != len(p.t):
        raise Unsupported(f'trailing tokens after expression: {p.t[p.i][1]!r}')
    return e


def strip_comments(t):
    return re.sub(r'/\*.*?\*/|//[^\n]*', '', t, flags=re.S)


FN_RE = re.compile(r'(\w+)\s*::\s*(\w+)\s*\(([^)]*)\)\s*=\s*begin(.*?)\bend\s*;', re.S)


def split_statements(body):
    out, cur, depth, q = [], [], 0, None
    for ch in body:
        if q:
            cur.append(ch)
            if ch == q and (len(cur) < 2 or cur[-2] != '\\'):
                q = None
            continue
        if ch in '"\'':
            q = ch
        elif ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if ch == ';' and depth == 0:
            out.append(''.join(cur).strip()); cur = []
        else:
            cur.append(ch)
    if ''.join(cur).strip():
        out.append(''.join(cur).strip())
    return [s for s in out if s]


def parse_transforms(text):
    """Return {function_name: Transform} for every transform function in an XFR text."""
    t = strip_comments(text)
    funcs = FN_RE.findall(t)
    udfs = {}
    for outn, name, params, body in funcs:
        st = split_statements(body)
        if len(st) == 1 and re.match(rf'^{outn}\s*::', st[0]):
            udfs[name] = ([p.strip() for p in params.split(',') if p.strip()], st[0].split('::', 1)[1])
    result = {}
    for outn, name, params, body in funcs:
        ps = [p.strip() for p in params.split(',') if p.strip()]
        tr = Transform(name, ps)
        ctx = Ctx(ps, {k: v for k, v in udfs.items() if k != name})
        for s in split_statements(body):
            _statement(s, outn, tr, ctx)
        tr.is_aggregate = ctx.aggregates
        tr.notes.extend(sorted(ctx.partials))
        result[name] = tr
    if not funcs and t.strip():
        tr = Transform('(unparsed)', [])
        tr.rules.append(Rule('*', t.strip()[:200], None, 'unconverted', 'no transform function found'))
        result['(unparsed)'] = tr
    return result


def _statement(s, outn, tr, ctx):
    s = re.sub(r'\s+', ' ', s).strip()
    try:
        m = re.match(r'^let\s+(.+?)\s+(\w+)\s*=\s*(.+)$', s, re.S)
        if m:
            ctx.vars[m.group(2)] = translate_expr(m.group(3), ctx); return
        m = re.match(r'^let\s+(.+?)\s+(\w+)$', s)
        if m:
            ctx.vars[m.group(2)] = 'NULL'; return
        m = re.match(r'^if\s*\((.*)\)\s*(\w+)\s*=\s*([^=].*)$', s)
        if m and m.group(2) in ctx.vars:
            c = translate_expr(m.group(1), ctx)
            ctx.vars[m.group(2)] = f'CASE WHEN {c} THEN {translate_expr(m.group(3), ctx)} ELSE {ctx.vars[m.group(2)]} END'; return
        m = re.match(rf'^{outn}\s*::\s*if\s*\((.*)\)\s*force_error\((.*)\)\s*else\s*(\w+)$', s)
        if m and m.group(3) in ctx.params:
            c = translate_expr(m.group(1), ctx)
            tr.star_from = m.group(3)
            tr.filter_sql = f'NOT coalesce(cast({c} AS boolean), false)'
            tr.rules.append(Rule('*', s, tr.filter_sql, 'converted',
                                 'force_error -> records failing the check are routed to the reject output'))
            return
        m = re.match(r'^(\w+)\s*=\s*([^=].*)$', s)
        if m and m.group(1) not in ctx.params and m.group(1) != outn:
            ctx.vars[m.group(1)] = translate_expr(m.group(2), ctx); return
        m = re.match(rf'^{outn}\.\*\s*::\s*(\w+)\.\*$', s) or re.match(rf'^{outn}\s*::\s*(\w+)$', s)
        if m and m.group(1) in ctx.params:
            tr.star_from = m.group(1); return
        m = re.match(rf'^{outn}(?:\.(\w+))?\s*:(\d*):\s*(.+)$', s, re.S)
        if m:
            target = m.group(1) or '*'
            sql = translate_expr(m.group(3), ctx)
            if target == '*' and 'raise_error' in sql:
                tr.filter_sql = sql
                tr.rules.append(Rule('*', m.group(3), sql, 'converted', 'record-level validation (force_error)'))
                tr.star_from = tr.star_from or (ctx.params[0] if ctx.params else None)
                return
            if target == '*':
                raise Unsupported('whole-record assignment from an expression')
            prev = next((r for r in tr.rules if r.target == target and r.sql), None)
            if prev and m.group(2):
                prev.sql = f'coalesce({prev.sql}, {sql})'
                prev.source += f' ; :{m.group(2)}: {m.group(3)}'
                return
            st = 'partial' if ctx.partials else 'converted'
            tr.rules.append(Rule(target, m.group(3), sql, st, '; '.join(sorted(ctx.partials))))
            return
        raise Unsupported('statement form not recognised')
    except Unsupported as e:
        tgt = re.match(rf'^{outn}\.(\w+)', s)
        tr.rules.append(Rule(tgt.group(1) if tgt else '(statement)', s[:300], None, 'unconverted', str(e)))
