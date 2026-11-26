"""Studio assistant: answers from the sandbox analysis, the latest conversion and the knowledge base.

Works offline (rule-based + KB search). If OPENAI_API_KEY (or AZURE_OPENAI_* vars) is set, the same
retrieved context is sent to the LLM to phrase the answer; facts still come from the analysis."""
import json
import os
import re
import urllib.request

from . import kb


def _find_objects(q, a):
    names = list(a['objects']) if 'objects' in a else []
    names = names or list(a['graphs']) + list(a['psets']) + list(a['plans'])
    ql = q.lower()
    hits = [n for n in names if os.path.basename(n).lower() in ql or n.lower() in ql]
    if not hits:
        toks = [t for t in re.findall(r'[\w.\-]+', ql) if len(t) > 3]
        hits = [n for n in names if any(t == os.path.splitext(os.path.basename(n))[0].lower() for t in toks)]
    return sorted(set(hits), key=len, reverse=True)[:3]


def _edges(a):
    return [(s, d, r, st) for s, d, r, st in a['edges']]


def facts(q, a, conv=None):
    """Return (answer_markdown or None, context list)."""
    ql = q.lower()
    out = []
    inv = a.get('inventory', {})
    if re.search(r'how many|count|inventory|summary|overview', ql) and not _find_objects(q, a):
        rows = ', '.join(f'{k}: {v}' for k, v in sorted(inv.items(), key=lambda x: -x[1]) if v)
        out.append(f'**Inventory** of `{a.get("project", "sandbox")}` - {rows}. Dependency links: {len(a["edges"])}.')
    if re.search(r'missing|broken', ql):
        miss = a['missing']
        out.append(f'**{len(miss)} missing references** (referenced but not in the sandbox): ' +
                   '; '.join(f'`{s}` -> `{r}`' for s, d, r in miss[:12]) + (' ...' if len(miss) > 12 else ''))
    if re.search(r'external|other sandbox|more sandbox|common project|outside', ql):
        ext = a.get('ext_detail') or {}
        out.append('**External objects / other sandboxes this sandbox is looking for:** ' + ('; '.join(f'`{k}` ({len(v)} refs, e.g. `{v[0][1]}`)' for k, v in sorted(ext.items(), key=lambda x: -len(x[1]))[:15]) or 'none'))
    if re.search(r'orphan|unused|unreferenced|never used', ql):
        out.append(f'**{len(a["orphans"])} objects are not referenced** by any other object (may be scheduler-started): ' +
                   ', '.join(f'`{o[0]}`' for o in list(a['orphans'])[:15]) + ' ...')
    objs = _find_objects(q, a)
    for o in objs:
        uses = [(d or r, st) for s, d, r, st in _edges(a) if s == o]
        used_by = [s for s, d, r, st in _edges(a) if d == o]
        ds = [c for c in a.get('catalogue', []) if c.get('object') == o or c.get('graph') == o]
        txt = [f'**{o}**', f'- uses ({len(uses)}): ' + ', '.join(f'`{u}`' + ('' if st == 'sandbox' else f' *({st})*') for u, st in uses[:15]),
               f'- used by ({len(used_by)}): ' + (', '.join(f'`{u}`' for u in used_by[:15]) or 'nothing (entry point or orphan)')]
        if ds:
            txt.append(f'- datasets ({len(ds)}): ' + ', '.join(f'{c.get("role")} `{c.get("resolved_path")}`' for c in ds[:10]))
        if conv:
            for ob in conv['report']['objects']:
                if ob['object'] == o:
                    txt.append(f'- conversion ({conv["report"]["target"]}): **{ob["status"]}**, {len(ob.get("unconverted", []))} unconverted item(s)')
        out.append('\n'.join(txt))
    if conv and re.search(r'unconverted|not converted|remain|coverage|converted', ql) and not objs:
        c = conv['report']['coverage']
        un = [(o['object'], u) for o in conv['report']['objects'] for u in o.get('unconverted', [])]
        out.append(f'**Latest conversion** ({conv["report"]["target_label"]}): {c["components"]} components, {c["pct_components"]}% converted or not needed; '
                   f'{c["rules"]} transform rules, {c["pct_rules"]}% converted. Unconverted items: {len(un)}. ' +
                   '; '.join(f'`{o}`/{u["component"]} ({u["type"]})' for o, u in un[:10]))
    if re.search(r'lineage|feeds|produces|consumer|producer|downstream|upstream', ql):
        lin = a.get('lineage', [])
        words = [t for t in re.findall(r'[\w.]{4,}', ql) if t not in ('lineage', 'feeds', 'produces', 'consumer', 'producer', 'downstream', 'upstream')]
        f_hits = [l for l in lin if any(t in ' '.join(l).lower() for t in words)]
        sel = f_hits or lin[:8]
        out.append(f'**File lineage** ({len(lin)} producer->consumer pairs): ' + '; '.join(f'`{p}` -> `{f}` -> `{c}`' for p, c, f in sel[:10]))
    return ('\n\n'.join(out) if out else None), out


def _mapping_facts(q):
    from .convert import COMPONENT_MAP
    from .xfr import FUNCS
    ql = q.lower()
    out = [f'**{k}** is converted to: {v[0]} (status: {v[1]})' for k, v in COMPONENT_MAP.items() if re.search(r'\b' + re.escape(k.lower()) + r'\b', ql)]
    for k in FUNCS:
        if k in ql:
            try:
                out.append(f'DML function **{k}** becomes Spark SQL `{FUNCS[k]([f"a{i}" for i in range(1, 6)])}`')
            except Exception:  # noqa: BLE001
                out.append(f'DML function **{k}** is translated as a special form')
    return '\n'.join('- ' + x for x in out[:8])


def answer(q, a, conv=None, history=()):
    ans, ctx = facts(q, a, conv)
    mf = _mapping_facts(q)
    if mf:
        ans = (ans + '\n\n' if ans else '') + mf
        ctx = list(ctx) + [mf]
    hits = kb.search(q, k=3)
    kb_txt = '\n\n'.join(f'> **KB - {h["title"]} / {h["section"]}**\n>\n> ' + h['text'][:700].replace('\n', '\n> ') for h in hits)
    llm = _llm(q, ctx, hits, history)
    if llm:
        return llm, hits
    if ans:
        return ans + ('\n\n' + kb_txt if hits and not ctx else ''), hits
    if hits:
        return kb_txt, hits
    return ('I could not find that in the analysis or the knowledge base. Try: "how many graphs", "what is missing", '
            '"which external sandboxes are needed", "what uses poc_cdc.mp", "what remains unconverted", "how is Rollup converted".'), []


def _llm(q, ctx, hits, history):
    key = os.environ.get('OPENAI_API_KEY')
    az = os.environ.get('AZURE_OPENAI_ENDPOINT'), os.environ.get('AZURE_OPENAI_API_KEY'), os.environ.get('AZURE_OPENAI_DEPLOYMENT')
    if not key and not all(az):
        return None
    system = ('You are the assistant of an Ab Initio migration studio. Answer ONLY from the provided context (sandbox analysis facts and '
              'knowledge-base extracts). If the context does not contain the answer, say so. Be concise; use markdown.')
    context = '\n\n'.join(ctx) + '\n\n' + '\n\n'.join(h['text'][:1500] for h in hits)
    msgs = [{'role': 'system', 'content': system}] + list(history)[-6:] + [{'role': 'user', 'content': f'Context:\n{context}\n\nQuestion: {q}'}]
    try:
        if all(az):
            url = f'{az[0].rstrip("/")}/openai/deployments/{az[2]}/chat/completions?api-version=2024-02-15-preview'
            req = urllib.request.Request(url, json.dumps({'messages': msgs, 'temperature': 0}).encode(), {'Content-Type': 'application/json', 'api-key': az[1]})
        else:
            req = urllib.request.Request('https://api.openai.com/v1/chat/completions',
                                         json.dumps({'model': os.environ.get('OPENAI_MODEL', 'gpt-4o-mini'), 'messages': msgs, 'temperature': 0}).encode(),
                                         {'Content-Type': 'application/json', 'Authorization': f'Bearer {key}'})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)['choices'][0]['message']['content']
    except Exception as e:  # noqa: BLE001
        return None if os.environ.get('STUDIO_LLM_SILENT') else f'_(LLM unavailable: {str(e)[:120]}; offline answer below)_\n\n' + ('\n\n'.join(ctx) or '')
