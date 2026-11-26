"""Ab Initio DML record parser -> field specs usable for Spark schemas, readers/writers and test data."""
import re
from dataclasses import asdict, dataclass, field
from typing import List, Optional

SCALARS = r'(?:(?:utf8|ascii|ebcdic|unicode)\s+)?(?:(?:little|big)\s+endian\s+)?(?:unsigned\s+)?(?:string|decimal|integer|real|date|datetime|void|packed\s+decimal|double|float)'


@dataclass
class Field:
    name: str
    type: str                     # string|decimal|integer|real|date|datetime|void
    delimiter: Optional[str] = None
    width: Optional[int] = None
    fmt: Optional[str] = None     # date / datetime format
    precision: Optional[int] = None
    scale: Optional[int] = None
    default: Optional[str] = None
    supported: bool = True
    note: str = ''

    def spark_type(self):
        if self.type == 'decimal':
            return f'decimal(38,{self.scale or 0})' if self.scale is not None else 'decimal(38,10)'
        return {'string': 'string', 'integer': 'bigint', 'real': 'double', 'date': 'date',
                'datetime': 'timestamp', 'void': 'binary'}.get(self.type, 'string')


@dataclass
class Record:
    fields: List[Field] = field(default_factory=list)
    layout: str = 'delimited'     # delimited | fixed | mixed | unsupported
    issues: List[str] = field(default_factory=list)

    def to_dict(self):
        return {'layout': self.layout, 'issues': self.issues, 'fields': [asdict(f) for f in self.fields]}

    @property
    def supported(self):
        return self.layout in ('delimited', 'fixed') and all(f.supported for f in self.fields)


def _unescape(s):
    try:
        return s.encode('latin-1', 'backslashreplace').decode('unicode_escape')
    except Exception:
        return s


def _strip_comments(t):
    return re.sub(r'/\*.*?\*/|//[^\n]*', '', t, flags=re.S)


def _split_fields(body):
    """Split a record body on top-level ';' (ignores ';' inside quotes/parentheses)."""
    out, cur, depth, q = [], [], 0, None
    i = 0
    while i < len(body):
        ch = body[i]
        if q:
            cur.append(ch)
            if ch == '\\' and i + 1 < len(body):
                cur.append(body[i + 1]); i += 2; continue
            if ch == q:
                q = None
        elif ch in '"\'':
            q = ch; cur.append(ch)
        elif ch in '([':
            depth += 1; cur.append(ch)
        elif ch in ')]':
            depth -= 1; cur.append(ch)
        elif ch == ';' and depth == 0:
            out.append(''.join(cur).strip()); cur = []
        else:
            cur.append(ch)
        i += 1
    if ''.join(cur).strip():
        out.append(''.join(cur).strip())
    return out


ARG_RE = re.compile(r'\(\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^()]*?(?:\([^()]*\))?[^()]*?)\s*\)')


def parse_field(decl):
    decl = re.sub(r'\s+', ' ', decl.strip())
    m = re.match(r'^(' + SCALARS + r')\s*(.*)$', decl)
    if not m:
        nm = re.findall(r'(\w+)\s*(?:=.*)?$', decl)
        kind = 'record' if decl.startswith('record') else ('vector' if '[' in decl else 'type')
        return Field(nm[0] if nm else '?', 'string', supported=False, note=f'unsupported {kind} field: {decl[:80]}')
    if re.search(r'\b(double|float)$', m.group(1)):
        nm = re.findall(r'(\w+)\s*(?:=.*)?$', m.group(2))
        return Field(nm[0] if nm else '?', 'real', supported=False, note='binary floating point')
    tname = re.sub(r'.*\b(string|decimal|integer|real|datetime|date|void)$', r'\1', m.group(1).replace('packed decimal', 'decimal'))
    rest = m.group(2)
    args = []
    while True:
        a = ARG_RE.match(rest)
        if not a:
            break
        args.append(a.group(1).strip()); rest = rest[a.end():].strip()
    dm = re.match(r'(\w+)\s*(?:=\s*(.*))?$', rest)
    if not dm:
        return Field('?', tname, supported=False, note=f'cannot parse: {decl[:80]}')
    f = Field(dm.group(1), tname, default=(dm.group(2) or None))
    if '[' in rest:
        f.supported, f.note = False, 'vector field'
    for a in args:
        if a.startswith(('"', "'")) and tname in ('date', 'datetime') and f.fmt is None:
            f.fmt = _unescape(a[1:-1]); continue
        if a.startswith(('"', "'")):
            f.delimiter = _unescape(a[1:-1].split('"')[0]); continue
        mm = re.match(r'^"((?:[^"\\]|\\.)*)"\s*,', a)
        if mm:
            f.delimiter = _unescape(mm.group(1)); continue
        if re.fullmatch(r'\d+', a):
            f.width = int(a); continue
        mm = re.fullmatch(r'(\d+)\s*[.,]\s*(\d+)', a)
        if mm:
            f.width, f.precision, f.scale = int(mm.group(1)) + 1, int(mm.group(1)), int(mm.group(2)); continue
        if re.match(r'(unsigned )?integer\s*\(\s*\d\s*\)', a):
            f.supported, f.note = False, 'length-prefixed field'; continue
        f.note = (f.note + f' arg {a}').strip()
    if tname == 'integer' and f.width and not f.delimiter:
        f.supported, f.note = False, 'binary integer'
    if tname == 'real' and not f.delimiter and not f.width:
        f.supported, f.note = False, 'binary real'
    if f.delimiter is None and f.width is None and tname in ('date', 'datetime') and f.fmt:
        f.width = len(f.fmt)
    if f.delimiter is None and f.width is None and tname != 'void':
        f.supported, f.note = False, f.note or 'no delimiter or width'
    return f


def parse_dml(text):
    t = _strip_comments(text)
    rec = Record()
    if re.search(r'^\s*include\s', t, re.M):
        rec.issues.append('include statements are not expanded')
    m = re.search(r'\brecord\b(.*)\bend\b', t, re.S)
    if not m:
        rec.layout = 'unsupported'; rec.issues.append('no record definition found')
        return rec
    body = m.group(1)
    if re.search(r'\brecord\b', body):
        rec.issues.append('nested records')
    for decl in _split_fields(body):
        if decl and not decl.startswith(('end', 'begin')):
            rec.fields.append(parse_field(decl))
    if not rec.fields:
        rec.layout = 'unsupported'
    elif all(f.delimiter is not None for f in rec.fields if f.supported):
        rec.layout = 'delimited'
    elif all(f.width is not None for f in rec.fields if f.supported):
        rec.layout = 'fixed'
    else:
        rec.layout = 'mixed'
    bad = [f.name for f in rec.fields if not f.supported]
    if bad:
        rec.issues.append('unsupported fields: ' + ', '.join(bad[:10]))
    return rec


def load_dml(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        return parse_dml(f.read())


def spark_date_fmt(fmt):
    if not fmt:
        return 'yyyyMMdd'
    out = fmt
    for a, b in (('YYYY', 'yyyy'), ('YY', 'yy'), ('MONTH', 'MMMM'), ('MON', 'MMM'), ('DD', 'dd'), ('HH24', 'HH'),
                 ('MI', 'mm'), ('SS', 'ss'), ('NNNNNN', 'SSSSSS'), ('NNN', 'SSS')):
        out = out.replace(a, b)
    return out
