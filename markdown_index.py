"""Incremental Markdown section index using explicit routing metadata."""
import hashlib
import json
import re
import os
import tempfile
from pathlib import Path

def terms(text):
    return set(re.findall(r'\w+', re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text).casefold()))

def parse(path, data):
    lines = data.decode('utf-8-sig', errors='replace').splitlines()
    meta = {}
    start = 0
    if lines and lines[0].strip() == '---':
        for i in range(1, len(lines)):
            if lines[i].strip() == '---':
                start = i + 1
                break
            m = re.match(r'^(keywords|applies|required|scope):\s*(.*?)\s*$', lines[i])
            if m:
                meta[m[1]] = m[2]
        if not start:
            meta = {}
    def values(key):
        return [v.strip().strip('"\x27') for v in meta.get(key, '').strip('[]').split(',') if v.strip()]
    headings = [(start, Path(path).stem)]
    markers = {}
    fence = None
    for i in range(start, len(lines)):
        line = lines[i]
        m = re.match(r'^\s{0,3}(\x60{3,}|~{3,})', line)
        if m:
            if fence is None:
                fence = m[1]
            elif m[1][0] == fence[0] and len(m[1]) >= len(fence):
                fence = None
            continue
        if fence:
            continue
        m = re.match(r'^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$', line)
        if m:
            headings.append((i, m[1]))
        m = re.match(r'^\s*<!--\s*context:\s*(.*?)\s*-->\s*$', line)
        if m:
            markers[i] = m[1]
    sections = []
    for n, (begin, heading) in enumerate(headings):
        end = headings[n+1][0] if n+1 < len(headings) else len(lines)
        if not any(l.strip() for l in lines[begin:end]):
            continue
        tags = [v for i, v in markers.items() if begin <= i < end]
        sections.append({'path':path, 'heading':heading, 'start':begin+1, 'end':end,
                         'keywords':sorted(terms(' '.join(values('keywords') + tags + [heading]))),
                         'applies':values('applies'), 'required':meta.get('required','false').lower() == 'true',
                         'scope':meta.get('scope','').strip('"\x27'), 'tagged':bool(tags or values('keywords'))})
    return sections

def load_markdown(root, paths):
    root = Path(root).resolve()
    folder = root / 'analysis-out'
    cache = folder / 'markdown.json'
    if not folder.resolve().is_relative_to(root) or not cache.resolve().is_relative_to(root):
        raise ValueError('Markdown index path escapes repository')
    try:
        old = json.loads(cache.read_text(encoding='utf-8'))
        previous = old.get('files', {}) if old.get('format') == 1 else {}
    except (OSError, ValueError, AttributeError):
        previous = {}
    files = {}
    warnings = []
    for path in paths:
        if not path.lower().endswith('.md'):
            continue
        file = (root / path).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            continue
        if file.stat().st_size > 2_000_000:
            warnings.append('Markdown too large to index: ' + path)
            continue
        data = file.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        cached = previous.get(path, {})
        files[path] = cached if cached.get('sha256') == digest else {
            'sha256':digest, 'sections':parse(path, data)}
    result = {'format':1, 'files':files}
    if files != previous or not cache.exists():
        folder.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=folder, delete=False) as f:
                temp = f.name
                json.dump(result, f, ensure_ascii=False, separators=(',',':'))
            os.replace(temp, cache)
        finally:
            if temp and os.path.exists(temp):
                os.unlink(temp)
    return [s for f in files.values() for s in f['sections']], warnings

def select_sections(sections, request, intent, target, matches):
    query = terms(request) | {intent}
    suffixes = {Path(p).suffix.lower() for p in matches}
    if '.cs' in suffixes or (not matches and Path(target).suffix.lower() not in ('.md','.sql','.swift','.json','.xml','.txt')):
        query.update(('csharp','cs'))
    if '.sql' in suffixes:
        query.add('sql')
    if '.swift' in suffixes:
        query.add('swift')
    if intent == 'rename':
        query.add('refactor')
    ranked = []
    for s in sections:
        if Path(s['path']).name.lower() == 'agents.md':
            continue
        applies = {v.casefold() for v in s['applies']}
        if applies and not (applies & query):
            continue
        if s['scope'] and not any(p.startswith(s['scope'].rstrip('/') + '/') for p in matches):
            continue
        overlap = query.intersection(s['keywords'])
        if s['required'] and (applies or overlap):
            ranked.append((0, -len(overlap), s['path'], s['start'], s))
        elif s['tagged'] and overlap:
            ranked.append((1, -len(overlap), s['path'], s['start'], s))
    return [r[-1] for r in sorted(ranked, key=lambda r:r[:4])]
