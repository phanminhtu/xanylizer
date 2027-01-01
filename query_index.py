import argparse
import sys
import unicodedata
import hashlib
from bisect import bisect_left, bisect_right
from functools import lru_cache
from itertools import islice
from pathlib import Path
import json
from collections import Counter
from collections import defaultdict, deque


def derived_types(entries, target, limit, offset, transitive, include_interfaces, files_for):
    """Query inheritance from manifest metadata without opening unrelated type shards."""
    children = defaultdict(set)
    names = set()
    for entry in entries:
        name, _, base, interfaces, *_ = entry
        names.add(name)
        parents = ([base] if base else []) + ((interfaces or []) if include_interfaces else [])
        for parent in parents:
            names.add(parent)
            children[parent].add(name)
    exact = sorted(n for n in names if n.casefold() == target.casefold())
    roots = exact or sorted(n for n in names if n.casefold().endswith('.' + target.casefold()))
    output = []
    for root in roots:
        seen = {root}
        queue = deque([(root, 0)])
        rows = []
        while queue:
            parent, depth = queue.popleft()
            for child in sorted(children[parent]):
                if child in seen:
                    continue
                seen.add(child)
                rows.append((child, depth + 1))
                if transitive:
                    queue.append((child, depth + 1))
        rows.sort(key=lambda row: (row[1], row[0]))
        selected = rows[offset:offset + limit] if limit else rows[offset:]
        output.append({'type': root, 'derived': {'total': len(rows), 'offset': offset,
                       'items': [{'type': name, 'depth': depth, 'files': files_for(name)}
                                 for name, depth in selected]}})
    return output


def query_v1(path, command='stats', target='', limit=20, offset=0, detail=False,
                group='member', kind=None):
    with open(path, encoding='utf-8-sig') as f:
        data = json.load(f)

    def page(rows):
        return {'total': len(rows), 'offset': offset,
                'items': rows[offset:offset + limit] if limit else rows[offset:]}

    def match(name, query):
        name, query = name.casefold(), query.casefold()
        stem = name.split('(', 1)[0]
        return not query or name == query or name.endswith('.' + query) or (
            '(' not in query and (stem == query or stem.endswith('.' + query)))

    def summarize(rows):
        if detail:
            return page(rows)
        counts = Counter((r[group], r['kind']) for r in rows)
        result = [{'where': where, 'kind': k, 'count': n}
                  for (where, k), n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))]
        return {'references': len(rows), 'kinds': dict(Counter(r['kind'] for r in rows)),
                **page(result)}

    def allowed(k):
        return kind is None or k.casefold() == kind.casefold()

    meta = {'commit': data.get('Commit'), 'dirty': data.get('IsDirty'),
            'compiler_errors': len(data.get('CompilerErrors', [])),
            'workspace_diagnostics': len(data.get('WorkspaceDiagnostics', []))}
    if command == 'diagnostics':
        return {**meta, 'errors': page(data.get('CompilerErrors', [])),
                'workspace': page(data.get('WorkspaceDiagnostics', [])),
                'unresolved_candidates': data.get('UnresolvedCandidates')}

    if 'Results' in data:
        results = data['Results']
        if command == 'stats':
            return {**meta, 'targets': [{'name': r['Target'],
                    'declarations': len(r.get('Declarations', [])),
                    'references': len(r.get('References', [])),
                    'kinds': dict(Counter(x['Kind'] for x in r.get('References', [])))}
                    for r in results]}
        if command not in ('search', 'refs'):
            raise ValueError('This references report supports stats, diagnostics, search and refs only.')
        matches = [r for r in results if (target.casefold() in r['Target'].casefold()
                   if command == 'search' else match(r.get('Symbol', r['Target']), target)
                   or match(r['Target'], target))]
        if command == 'search':
            return page([r.get('Symbol', r['Target']) for r in matches])
        output = []
        for r in matches:
            rows = [{'file': x['Location']['File'], 'line': x['Location']['Line'],
                     'column': x['Location']['Column'], 'class': x.get('Class') or '',
                     'member': x.get('Member') or '', 'kind': x['Kind']}
                    for x in r.get('References', []) if allowed(x['Kind'])]
            output.append({'symbol': r.get('Symbol', r['Target']),
                           'declarations': r.get('Declarations', []), **summarize(rows)})
        return output

    if data.get('Format') != 1 or 'Symbols' not in data:
        raise ValueError('Unsupported index format. This tool supports Xanylizer Format 1 and refs reports.')
    symbols, refs, files, kinds = (data[k] for k in ('Symbols', 'References', 'Files', 'Kinds'))

    def locations(s):
        return [[files[f], line, col] for f, line, col in s['Declarations']]

    if command == 'stats':
        return {**meta, 'files': len(files), 'symbols': len(symbols), 'references': len(refs),
                'unresolved_candidates': data.get('UnresolvedCandidates'),
                'symbol_kinds': dict(Counter(s['Kind'] for s in symbols))}

    if command == 'search':
        return page([{'id': i, 'name': s['Name'], 'kind': s['Kind']}
                     for i, s in enumerate(symbols) if target.casefold() in s['Name'].casefold()
                     and allowed(s['Kind'])])

    if command in ('members', 'inheritance'):
        types = [s for s in symbols if s['Kind'] == 'NamedType' and match(s['Name'], target)]
        output = []
        for t in types:
            name = t['Name']
            if command == 'inheritance':
                derived = [s['Name'] for s in symbols if s['Kind'] == 'NamedType'
                           and (s.get('Base') == name or name in (s.get('Interfaces') or []))]
                output.append({'type': name, 'base': t.get('Base'), 'interfaces': t.get('Interfaces'),
                               'direct_derived': page(derived)})
            else:
                rows = [{'id': i, 'name': s['Name'].removeprefix(name + '.'), 'kind': s['Kind'],
                         **({'declarations': locations(s)} if detail else {})}
                        for i, s in enumerate(symbols) if s.get('Owner') == name and allowed(s['Kind'])
                        and (detail or s['Kind'] not in ('Local', 'Parameter', 'Label', 'RangeVariable', 'TypeParameter'))]
                output.append({'type': name, **page(rows)})
        return output

    ids = [int(target[1:])] if target.startswith('#') else [i for i, s in enumerate(symbols)
           if match(s['Name'], target)]
    targets = set(ids)
    results = {i: [] for i in ids}
    for sid, fid, line, col, oid, kid in refs:
        key, endpoint = (sid, oid) if command == 'refs' else (oid, sid)
        if key not in targets or not allowed(kinds[kid]):
            continue
        s = symbols[endpoint] if endpoint >= 0 else {}
        results[key].append({'file': files[fid], 'line': line, 'column': col,
                             'class': s.get('Owner') or s.get('Name', ''),
                             'member': s.get('Name', ''), 'kind': kinds[kid]})
    return [{'id': i, 'symbol': symbols[i]['Name'], 'declarations': locations(symbols[i]),
             **summarize(results[i])} for i in ids]

def query_v2(path, data, command, target, limit, offset, detail, group, kind,
             transitive=False, include_interfaces=False, read_shard=None):
    from pathlib import Path
    root = Path(path).parent
    entries = data['Types']
    if 'TypeNames' in data and command in ('inheritance', 'members', 'derived'):
        names = data['TypeNames']
        def resolve(value):
            return None if value is None else names[value]
        entries = [[owner, file, resolve(base), [resolve(i) for i in interfaces],
                    resolve(parent), *rest]
                   for owner, file, base, interfaces, parent, *rest in entries]
    kinds = data['Kinds']

    def page(rows):
        return {'total': len(rows), 'offset': offset,
                'items': rows[offset:offset + limit] if limit else rows[offset:]}

    def match(name, query):
        name, query = name.casefold(), query.casefold()
        stem = name.split('(', 1)[0]
        return name == query or name.endswith('.' + query) or (
            '(' not in query and (stem == query or stem.endswith('.' + query)))

    def allowed(k):
        return kind is None or k.casefold() == kind.casefold()

    def load(entry):
        shard = (read_shard(root / entry[1]) if read_shard else
                 json.loads((root / entry[1]).read_text(encoding='utf-8')))
        if shard['Type'] != entry[0]:
            raise ValueError('Shard type mismatch: ' + entry[1])
        return shard

    if command == 'derived':
        by_name = {entry[0]: entry for entry in entries}

        def files_for(name):
            entry = by_name[name]
            if len(entry) > 8:
                return entry[8]
            shard = load(entry)
            row = next((r for r in shard['Members']
                        if r[1] == 'NamedType' and
                        (name + r[0] if r[0].startswith('.') else r[0]) == name), None)
            return sorted({shard['Files'][d[0]] for d in row[2]}) if row else []

        return derived_types(entries, target, limit, offset, transitive, include_interfaces, files_for)

    def full_name(owner, name):
        return owner + name if name.startswith('.') else name

    def locations(shard, row):
        return [[shard['Files'][f], line, col] for f, line, col in row[2]]

    def endpoint(shard, i):
        if i is None:
            return '', ''
        if i >= 0:
            return shard['Type'], full_name(shard['Type'], shard['Members'][i][0])
        row = shard['Foreign'][-1-i]
        other = shard['Types'][row[0]]
        return other, full_name(other, row[1])

    def metadata(shard, row):
        if len(row) < 9:
            return {}
        strings = shard['Strings']
        def value(i):
            return None if i is None else strings[i]
        return {'value_type': value(row[3]),
                'flags': [f for f, bit in data.get('Flags', {}).items() if row[4] & bit],
                'containing_member': endpoint(shard, row[5])[1] or None,
                'containing_member_id': (shard['Type'] + '#' + str(row[5])
                                         if row[5] is not None and row[5] >= 0 else None),
                'overrides': value(row[6]), 'implements': [strings[i] for i in row[7]],
                'type_kind': value(row[8]),
                **({'source_spans': [[shard['Files'][f], a, b, c, d] for f,a,b,c,d in row[9]]} if len(row) > 9 else {})}

    def summarize(rows):
        if detail:
            return page(rows)
        counts = Counter((r[group], r['kind']) for r in rows)
        return {'references': len(rows), 'kinds': dict(Counter(r['kind'] for r in rows)),
                **page([{'where': where, 'kind': k, 'count': n}
                        for (where, k), n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))])}

    meta = {'format': 2, 'revision': data.get('Revision', 0), 'engine': data.get('Engine', 'Roslyn'),
            'analysis_level': data.get('AnalysisLevel', 'Semantic'), 'commit': data['SourceCommit'], 'dirty': data['IsDirty'],
            'source_fingerprint': data['SourceFingerprint'],
            'compiler_errors': len(data['CompilerErrors']),
            'workspace_diagnostics': len(data['WorkspaceDiagnostics']),
            'unresolved_candidates': data['UnresolvedCandidates']}
    if command == 'stats':
        return {**meta, 'files': data['FileCount'], 'symbols': data['SymbolCount'],
                'references': data['ReferenceCount'], 'shards': len(entries),
                'symbol_kinds': data['SymbolKinds']}
    if command == 'diagnostics':
        return {**meta, 'errors': page(data['CompilerErrors']),
                'workspace': page(data['WorkspaceDiagnostics']),
                'unresolved': page(data['Unresolved']) if 'Unresolved' in data else None}
    if command == 'typed':
        if data.get('Revision', 0) < 1:
            raise ValueError('typed requires V2.1; regenerate the index.')
        rows = []
        for entry in entries:
            shard = load(entry)
            for i, row in enumerate(shard['Members']):
                if not allowed(row[1]) or len(row) < 9 or row[3] is None:
                    continue
                value_type = shard['Strings'][row[3]]
                if not match(value_type.rstrip('?'), target.rstrip('?')):
                    continue
                rows.append({'id': entry[0] + '#' + str(i), 'name': full_name(entry[0], row[0]),
                             'kind': row[1], 'value_type': value_type,
                             **({'declarations': locations(shard, row), **metadata(shard, row)} if detail else {})})
        return page(rows)
    if command in ('members', 'inheritance'):
        output = []
        for entry in entries:
            name = entry[0]
            if not match(name, target):
                continue
            if command == 'inheritance':
                output.append({'type': name, 'base': entry[2], 'interfaces': entry[3],
                               **({'analysis_level': 'Syntax', 'inheritance_verified': False}
                                  if data.get('AnalysisLevel') == 'Syntax' else {}),
                               'direct_derived': page([e[0] for e in entries
                                                      if e[2] == name or name in e[3]])})
                continue
            shard = load(entry)
            rows = []
            for i, row in enumerate(shard['Members']):
                symbol = full_name(name, row[0])
                if row[1] == 'NamedType' and symbol == name:
                    continue
                if not allowed(row[1]) or (not detail and row[1] in
                        ('Local', 'Parameter', 'Label', 'RangeVariable', 'TypeParameter')):
                    continue
                rows.append({'id': name + '#' + str(i), 'name': symbol.removeprefix(name + '.'),
                             'kind': row[1], **({'declarations': locations(shard, row), **metadata(shard, row)} if detail else {})})
            for child in entries:
                if child[4] == name and allowed('NamedType'):
                    item = {'name': child[0].removeprefix(name + '+').removeprefix(name + '.'), 'kind': 'NamedType'}
                    if detail:
                        nested = load(child)
                        row = next(r for r in nested['Members']
                                   if r[1] == 'NamedType' and full_name(child[0], r[0]) == child[0])
                        item['declarations'] = locations(nested, row)
                        item.update(metadata(nested, row))
                    rows.append(item)
            output.append({'type': name, **page(rows)})
        return output

    selected = entries
    exact_id = None
    if command in ('refs', 'calls', 'symbol') and '#' in target:
        owner, sep, number = target.rpartition('#')
        if not owner or not number.isdigit():
            raise ValueError('V2 symbol ID must be Type#number')
        selected = [e for e in entries if e[0] == owner]
        exact_id = int(number)
        if not selected:
            raise ValueError('Unknown type: ' + owner)
    elif command in ('refs', 'calls', 'symbol'):
        # Qualified Type.Member queries read only matching shards.
        stem = target.split('(', 1)[0]
        parts = stem.split('.')
        for n in range(len(parts) - 1, 0, -1):
            prefix = '.'.join(parts[:n])
            matches = [e for e in entries if match(e[0], prefix)]
            if matches:
                # A nested type is stored in its own shard, not its parent's shard.
                selected = [e for e in entries if e in matches or match(e[0], stem)]
                break
    if command == 'search':
        rows = []
        for entry in selected:
            shard = load(entry)
            for i, row in enumerate(shard['Members']):
                name = full_name(entry[0], row[0])
                if target.casefold() in name.casefold() and allowed(row[1]):
                    rows.append({'id': entry[0] + '#' + str(i), 'name': name, 'kind': row[1],
                                 **({'declarations': locations(shard,row), **metadata(shard,row)} if detail else {})})
        return page(rows)

    output = []
    for entry in selected:
        shard = load(entry)
        owner = entry[0]
        members = shard['Members']
        if exact_id is not None and exact_id >= len(members):
            raise ValueError('Unknown symbol ID: ' + target)
        ids = [i for i, row in enumerate(members)
               if (i == exact_id if exact_id is not None else match(full_name(owner, row[0]), target))]
        if not ids:
            continue
        if command == 'symbol':
            for i in ids:
                row = members[i]
                if allowed(row[1]):
                    output.append({'id': owner + '#' + str(i), 'symbol': full_name(owner, row[0]),
                                   'kind': row[1], 'declarations': locations(shard, row), **metadata(shard, row)})
            continue
        results = {i: [] for i in ids}

        for sid, fid, line, col, oid, kid in shard['References']:
            key, other = (sid, oid) if command == 'refs' else (oid, sid)
            if key not in results or not allowed(kinds[kid]):
                continue
            cls, name = endpoint(shard, other)
            results[key].append({'file': shard['Files'][fid], 'line': line, 'column': col,
                                 'class': cls, 'member': name, 'kind': kinds[kid]})
        for i in ids:
            output.append({**({'analysis_level': 'Syntax', 'reference_confidence': 'inferred'} if data.get('AnalysisLevel') == 'Syntax' else {'analysis_level': 'Hybrid', 'reference_confidence': 'mixed_by_kind'} if data.get('AnalysisLevel') == 'Hybrid' else {}),
                           'id': owner + '#' + str(i), 'symbol': full_name(owner, members[i][0]),
                           'declarations': locations(shard, members[i]),
                           **(metadata(shard, members[i]) if detail else {}), **summarize(results[i])})
    return output


PATHS_SOURCE = ('Star.csproj src Properties Dependencies Directory.Build.props Directory.Build.targets '
                'NuGet.Config nuget.config packages.config global.json tools/Xanylizer').split()


def index_status(path, data):
    import hashlib
    import subprocess
    from pathlib import Path
    folder = Path(path).resolve().parent
    root = (folder / data.get('SourceRoot', '..')).resolve()

    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE).decode('utf-8').replace('\r\n', '\n').strip()

    mode = data.get('FingerprintMode')
    paths = ['.', ':(exclude,glob)**/analysis-out/**'] if mode in ('project-tree-v1', 'project-tree-v2') else PATHS_SOURCE
    if mode == 'project-tree-v2':
        paths.append(':(exclude)AGENTS.md')
    reasons = []
    try:
        if mode in ('project-tree-v1', 'project-tree-v2'):
            tree = '\n'.join(line for line in git('-c', 'core.quotePath=true', 'ls-tree', '-r', 'HEAD', '--', '.').split('\n')
                             if not line.split('\t')[-1].strip('"').startswith('analysis-out/')
                             and not (mode == 'project-tree-v2' and line.split('\t')[-1].strip('"') == 'AGENTS.md'))
        else:
            tree = git('-c', 'core.quotePath=true', 'ls-tree', '-r', 'HEAD', '--', *paths)
        fingerprint = hashlib.sha256(tree.encode()).hexdigest()
        dirty = bool(git('status', '--porcelain', '--untracked-files=normal', '--', *paths))
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        fingerprint, dirty = None, False
        reasons.append('source_status_unavailable')
    if data.get('Format') != 2:
        reasons.append('format')
    else:
        if data.get('Revision', 0) < 1:
            reasons.append('revision')
        if fingerprint is not None and data.get('SourceFingerprint') != fingerprint:
            reasons.append('source_changed')
        if data.get('IsDirty') or dirty:
            reasons.append('dirty_source')
        if data.get('Engine') == 'PythonTreeSitter':
            sources = data.get('PythonSyntaxSources')
            if not isinstance(sources, dict) or not sources:
                reasons.append('missing_syntax_source_hashes')
            else:
                for name, digest in sources.items():
                    source = (root / name).resolve()
                    if (not source.is_relative_to(root) or not source.is_file() or
                            hashlib.sha256(source.read_bytes()).hexdigest() != digest):
                        reasons.append('syntax_source_changed:' + name)
                        break
            for name, digest in data.get('ReferenceAssemblies', {}).items():
                reference = Path(name)
                try:
                    unchanged = reference.is_file() and hashlib.sha256(reference.read_bytes()).hexdigest() == digest
                except OSError:
                    unchanged = False
                if not unchanged:
                    reasons.append('reference_changed:' + name)
                    break
        if data.get('AnalysisLevel', 'Semantic') not in ('Syntax', 'Hybrid', 'CompilerIndex', 'PartialCompilerIndex') and (data.get('CompilerErrors') or data.get('WorkspaceDiagnostics')):
            reasons.append('diagnostics')
        for entry in data['Types']:
            file = folder / entry[1]
            if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != entry[5]:
                reasons.append('missing_or_changed_shard:' + entry[1])
                break
    result = {'fresh': not reasons, 'source_fingerprint': fingerprint, 'reasons': reasons,
              'revision': data.get('Revision',0), 'compiler_errors': len(data.get('CompilerErrors',[])),
              'workspace_diagnostics': len(data.get('WorkspaceDiagnostics',[])),
              'unresolved_candidates': data.get('UnresolvedCandidates'),
              'complete': not reasons and data.get('UnresolvedCandidates') == 0,
              'scope': data.get('Scope')}
    if data.get('AnalysisLevel') in ('Syntax', 'Hybrid', 'CompilerIndex', 'PartialCompilerIndex'):
        result.update(analysis_level=data['AnalysisLevel'], complete=False,
                      parser_diagnostics=len(data.get('WorkspaceDiagnostics', [])),
                      completeness_reasons=['build_index_coverage' if data.get('AnalysisLevel') == 'CompilerIndex' else 'compiler_diagnostics_or_missing_tu' if data.get('AnalysisLevel') == 'PartialCompilerIndex' else 'partial_lsp_coverage' if data.get('AnalysisLevel') == 'Hybrid' else 'syntax_only'] + (['parser_diagnostics'] if data.get('WorkspaceDiagnostics') else []))
    return result


def symbol_key(name):
    if name.startswith('<'):
        return name.casefold()
    stem = name.partition('(')[0]
    while '<' in stem and '>' in stem:
        start = stem.rfind('<')
        end = stem.find('>', start)
        if end < 0:
            break
        stem = stem[:start] + stem[end + 1:]
    return stem.rsplit('.', 1)[-1].casefold() or name.casefold()


def vietnamese_key(text):
    text = unicodedata.normalize('NFD', text.casefold().replace('đ', 'd'))
    return ''.join(c for c in text if c != '_' and not c.isspace() and not unicodedata.combining(c))


def symbol_bucket(key):
    return f'{hashlib.sha256(key.encode()).digest()[0] % 64:02x}'


def build_lookup(path):
    import os
    import tempfile
    from collections import defaultdict

    path = Path(path)
    raw = path.read_bytes()
    data = json.loads(raw)
    if data['Format'] != 2:
        raise ValueError('Lookup requires a V2 index')
    groups = defaultdict(list)
    for owner, relative, _, _, _, digest, *_ in data['Types']:
        content = (path.parent / relative).read_bytes()
        if hashlib.sha256(content).hexdigest() != digest:
            raise ValueError('Changed shard: ' + relative)
        shard = json.loads(content)
        if shard['Type'] != owner:
            raise ValueError('Unexpected owner: ' + relative)
        refs = defaultdict(Counter)
        for target, file, *_ in shard['References']:
            # Cross-type edges also appear as negative targets in the caller shard.
            if target is not None and target >= 0:
                refs[target][shard['Files'][file]] += 1
        for i, row in enumerate(shard['Members']):
            name, kind = row[:2]
            local = name[1:] if name.startswith('.') else name
            key = symbol_key(local.rsplit(' ', 1)[-1] if kind == 'Parameter' else local)
            flags = row[4] if len(row) > 4 else 0
            extension = bool(flags & data.get('Flags', {}).get('Extension', 0))
            groups[key].append((owner, i, name, kind, extension, refs[i]))

    folder = path.parent / 'lookup'
    folder.mkdir(exist_ok=True)
    pages = defaultdict(dict)
    for key in sorted(groups):
        pages[symbol_bucket(key)][key] = groups[key]
    aliases = defaultdict(dict)
    for key in sorted(groups):
        folded = vietnamese_key(key)
        if folded and key != folded:
            aliases[symbol_bucket(folded)][key] = groups[key]
    meta = {'version': 2, 'source_commit': data['SourceCommit'], 'dirty': data['IsDirty'],
            'index_sha256': hashlib.sha256(raw).hexdigest(), 'engine': data['Engine'],
            'analysis_level': data['AnalysisLevel'], 'unresolved': data['UnresolvedCandidates'],
            'errors': len(data['CompilerErrors']), 'diagnostics': len(data['WorkspaceDiagnostics'])}
    for number in range(64):
        bucket = f'{number:02x}'
        entries = pages[bucket]
        variants = aliases[bucket]
        files = sorted({f for table in (entries, variants) for rows in table.values()
                        for row in rows for f in row[-1]})
        ids = {f: i for i, f in enumerate(files)}

        frequency = Counter(value for table in (entries, variants) for rows in table.values()
                            for owner, _, name, kind, _, _ in rows for value in (owner, name, kind))
        strings = [value for value, n in frequency.most_common() if n > 1 and len(value) >= 3]
        codes = {value: i for i, value in enumerate(strings)}

        def encode(table):
            return {k: [[codes.get(owner, owner), i, codes.get(name, name), codes.get(kind, kind),
                         int(ext), [[ids[f], n] for f, n in refs.items()]]
                        for owner, i, name, kind, ext, refs in rows] for k, rows in table.items()}

        page = dict(meta, bucket=bucket, files=files, strings=strings,
                    symbols=encode(entries), vi=encode(variants))
        content = json.dumps(page, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        output = folder / (bucket + '.json')
        if output.exists() and output.read_bytes() == content:
            continue
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            tmp.write(content)
        os.replace(tmp.name, output)
    return {'names': len(groups), 'symbols': sum(map(len, groups.values()))}


@lru_cache(maxsize=4)
def lookup_digest(path, modified, inode):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@lru_cache(maxsize=16)
def read_lookup(path, stamp):
    return json.loads(path.read_bytes())


def lookup(path, target, limit=20, offset=0, detail=False, kind=None, extension=False, vi=False):
    key = symbol_key(target)
    if vi:
        key = vietnamese_key(key)
        if not key:
            raise ValueError('Cần nhập tên cần tìm.')
    bucket = symbol_bucket(key)
    index = Path(path).resolve()
    page = index.parent / 'lookup' / (bucket + '.json')
    stat = page.stat()
    data = read_lookup(page, (stat.st_mtime_ns, stat.st_size, stat.st_ino))
    if data.get('version') not in (1, 2) or data.get('bucket') != bucket:
        raise ValueError('Wrong lookup page')
    if index.exists():
        stat = index.stat()
        if lookup_digest(index, stat.st_mtime_ns, stat.st_ino) != data['index_sha256']:
            raise ValueError('Lookup and index differ. Run build-lookup.')
    items, counts = [], Counter()
    rows = data['symbols'].get(key, [])
    if vi:
        if 'vi' not in data:
            raise ValueError('Cần chạy lại build-lookup để hỗ trợ tiếng Việt.')
        rows = rows + [row for alias, group in data['vi'].items()
                       if vietnamese_key(alias) == key for row in group]
    matches = {}
    def decode(value):
        if isinstance(value, str):
            return value
        if type(value) is not int or not 0 <= value < len(data.get('strings', [])):
            raise ValueError('Invalid lookup string ID')
        return data['strings'][value]

    for owner, i, name, category, ext, refs in rows:
        if data['version'] == 2:
            owner, name, category, ext = decode(owner), decode(name), decode(category), bool(ext)
        if (kind and category.casefold() != kind.casefold()) or (extension and not ext):
            continue
        full = owner + name if name.startswith('.') else name
        if '.' in target.partition('(')[0] or '(' in target:
            candidate = full if '(' in target else full.partition('(')[0]
            normalize = vietnamese_key if vi else str.casefold
            if not ('.' + normalize(candidate)).endswith('.' + normalize(target)):
                continue
        if vi:
            spelling = symbol_key(name.lstrip('.'))
            matches.setdefault(unicodedata.normalize('NFC', spelling), []).append((owner, i, refs))
        counts.update(dict(refs))
        items.append({'id': owner + '#' + str(i), 'symbol': full, 'kind': category,
                      'extension': ext, 'references': sum(n for _, n in refs), 'files': len(refs)})
    exact = unicodedata.normalize('NFC', symbol_key(target))
    ambiguous = len(matches) > 1 and exact not in matches
    if len(matches) > 1 and not ambiguous:
        selected = matches[exact]
        ids = {owner + '#' + str(i) for owner, i, _ in selected}
        items = [item for item in items if item['id'] in ids]
        counts.clear()
        for _, _, refs in selected:
            counts.update(dict(refs))
    return {**{k: v for k, v in data.items() if k not in ('symbols', 'files', 'vi', 'strings')},
            **({'ambiguous': ambiguous} if vi else {}),
            'total': len(items), 'references': sum(counts.values()), 'files': len(counts),
            'items': items[offset:offset + limit] if limit else items[offset:],
            **({'by_file': {data['files'][f]: n for f, n in counts.most_common()}} if detail else {})}


class Index:
    """Read-only index session with a bounded shard cache. Reopen after publication."""

    def __init__(self, path='analysis-out/index.json'):
        self.path = Path(path).resolve()
        self.stamp = self._stamp()
        raw = self.path.read_bytes()
        self.data = json.loads(raw.decode('utf-8-sig'))
        self.manifest_digest = hashlib.sha256(raw).hexdigest()
        self.read_shard = lru_cache(maxsize=32)(self._read_shard)
        self.verified_shard = lru_cache(maxsize=8)(self._verified_shard)
        self.type_entries = {row[0]: row for row in self.data.get('Types', [])} if self.data.get('Format') == 2 else {}
        self.usage_shard = lru_cache(maxsize=8)(self._usage_shard)

    def _stamp(self):
        stat = self.path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino

    @staticmethod
    def _read_shard(path):
        return json.loads(path.read_text(encoding='utf-8'))

    @staticmethod
    def _verified_shard(path, digest):
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('Shard hash mismatch: ' + str(path))
        return json.loads(raw)

    def _usage_shard(self, owner):
        entry = self.type_entries[owner]
        path = (self.path.parent / entry[1]).resolve()
        if not path.is_relative_to(self.path.parent):
            raise ValueError('Shard is outside the index directory.')
        shard = self.verified_shard(path, entry[5])
        if shard['Type'] != owner:
            raise ValueError('Shard type mismatch.')
        names, stems, postings = defaultdict(list), defaultdict(list), defaultdict(list)
        for i, row in enumerate(shard['Members']):
            name = owner + row[0] if row[0].startswith('.') else row[0]
            names[name].append(i)
            stems[name.partition('(')[0]].append(i)
        if self.data.get('ReferenceOrder') == 'target':
            # New Python indexes publish references sorted by target ordinal.
            # Avoid constructing postings for every other symbol on a cold lookup.
            postings = None
        else:
            for row in shard['References']:
                if row[0] is not None and row[0] >= 0:
                    postings[row[0]].append(row)
        return shard, names, stems, postings

    def findusage(self, target, limit=20, offset=0, kind=None):
        """Find exact symbol usages in the published index; never read source or invoke Roslyn.

        A full qualified member name without a signature returns overload candidates,
        not a combined or guessed answer. Type#number is local to this snapshot.
        """
        if self._stamp() != self.stamp:
            raise ValueError('Index changed. Reopen the index session.')
        if self.data.get('Format') != 2 or not target or min(limit, offset) < 0:
            raise ValueError('V2 index, exact qualified target and non-negative paging required.')
        kinds = self.data['Kinds']
        def operation(value):
            return value.removeprefix('Syntax')
        accepted = {k for k in kinds if not kind or k.casefold() == kind.casefold()
                    or operation(k).casefold() == kind.casefold()}
        if kind and not accepted:
            raise ValueError('Unknown reference kind: ' + kind)
        # Match only fully qualified names. Locate the owning type by dictionary lookup,
        # not by scanning every type/shard or guessing from an unqualified short name.
        number = None
        if '#' in target:
            owner, _, suffix = target.rpartition('#')
            if not owner or not suffix.isdigit():
                raise ValueError('V2 symbol ID must be Type#number')
            number = int(suffix)
        else:
            owner = target.partition('(')[0]
            while owner and owner not in self.type_entries:
                owner = owner.rpartition('.')[0]
        result = {'target': target, 'engine': self.data.get('Engine', 'Roslyn'),
                  'analysis_level': self.data.get('AnalysisLevel', 'Semantic'),
                  'source_commit': self.data.get('SourceCommit'),
                  'source_fingerprint': self.data.get('SourceFingerprint'),
                  'source_freshness': 'unverified',
                  'index_digest': self.manifest_digest,
                  'reference_confidence': {'Syntax': 'inferred', 'Hybrid': 'mixed_by_kind',
                                           'Semantic': 'semantic'}.get(self.data.get('AnalysisLevel', 'Semantic'), 'indexed'),
                  'revision': self.data.get('Revision', 0)}
        if owner not in self.type_entries:
            return {**result, 'status': 'not_found', 'total': 0, 'items': []}
        shard, names, stems, postings = self.usage_shard(owner)
        members = shard['Members']

        def describe(i):
            row = members[i]
            return {'id': owner + '#' + str(i), 'symbol': owner + row[0] if row[0].startswith('.') else row[0],
                    'kind': row[1], 'declarations': [[shard['Files'][f], ln, col] for f, ln, col in row[2]]}

        if number is not None:
            ids = [number] if number < len(members) else []
        elif '(' in target:
            ids = names.get(target, [])
        else:
            ids = stems.get(target, [])
        if not ids:
            return {**result, 'status': 'not_found', 'total': 0, 'items': []}
        if len(ids) > 1:
            return {**result, 'status': 'ambiguous', 'total': None, 'items': [],
                    'candidate_count': len(ids), 'candidates': [describe(i) for i in ids]}
        i = ids[0]
        if postings is None:
            references = shard['References']
            key = lambda row: -1 if row[0] is None else row[0]
            rows = references[bisect_left(references, i, key=key):bisect_right(references, i, key=key)]
        else:
            rows = postings.get(i, ())
        counts = Counter(kinds[row[5]] for row in rows)
        selected = [row for row in rows if kinds[row[5]] in accepted]
        page = selected[offset:offset + limit] if limit else selected[offset:]

        def endpoint(n):
            if n is None:
                return None
            if n >= 0:
                name = members[n][0]
                return owner + name if name.startswith('.') else name
            row = shard['Foreign'][-1 - n]
            cls = shard['Types'][row[0]]
            return cls + row[1] if row[1].startswith('.') else row[1]

        return {**result, 'status': 'found', 'symbol': describe(i),
                'total': len(selected), 'kinds': dict(counts), 'offset': offset,
                'items': [{'file': shard['Files'][fid], 'line': ln, 'column': col,
                           'member': endpoint(oid), 'kind': kinds[kid], 'operation': operation(kinds[kid])}
                          for _, fid, ln, col, oid, kid in page]}

    def findusage_batch(self, requests):
        """Resolve ordered exact requests with one immutable index session.

        Successful items are the unmodified findusage results (including
        not_found/ambiguous and snapshot freshness). Malformed requests or
        lookup errors are explicit per-item errors; never guess a symbol.
        """
        if not isinstance(requests, list):
            raise ValueError('FindUsage batch must be a JSON request array.')
        results = []
        for i, request in enumerate(requests):
            try:
                if not isinstance(request, dict) or set(request) - {'target', 'limit', 'offset', 'kind'}:
                    raise ValueError('Expected a request object with target and optional limit, offset, kind.')
                target = request.get('target')
                limit, offset = request.get('limit', 20), request.get('offset', 0)
                kind = request.get('kind')
                if not isinstance(target, str) or not target:
                    raise ValueError('Request target must be a non-empty string.')
                if type(limit) is not int or type(offset) is not int or min(limit, offset) < 0:
                    raise ValueError('Request limit and offset must be non-negative integers.')
                if kind is not None and not isinstance(kind, str):
                    raise ValueError('Request kind must be a string or null.')
                results.append(self.findusage(target, limit, offset, kind))
            except (OSError, ValueError, KeyError, IndexError) as error:
                results.append({'status': 'error', 'request_index': i, 'error': str(error)})
        return results

    def query(self, command='stats', target='', limit=20, offset=0, detail=False,
              group='member', kind=None, transitive=False, include_interfaces=False):
        if self._stamp() != self.stamp:
            raise ValueError('Index changed. Reopen the index session.')
        if limit < 0 or offset < 0:
            raise ValueError('Limit and offset must be non-negative.')
        if command == 'findusage':
            return self.findusage(target, limit, offset, kind)
        if command == 'source':
            return self.source(target, limit=limit, offset=offset)
        if command == 'dependencies':
            if offset:
                raise ValueError('Dependencies does not support offset.')
            return self.dependencies(target, limit=limit)
        if command == 'lookup':
            return lookup(self.path, target, limit, offset, detail, kind)
        return query_data(self.path, self.data, command, target, limit, offset, detail,
                          group, kind, transitive, include_interfaces, self.read_shard)

    def at(self, owner, file, line, column, limit=20, offset=0):
        """Find declarations and references at an exact indexed position in one type shard."""
        if self._stamp() != self.stamp:
            raise ValueError('Index changed. Reopen the index session.')
        if self.data.get('Format') != 2 or not owner or not file or min(line, column) < 1 or min(limit, offset) < 0:
            raise ValueError('V2 index, exact type, file, positive line and column, and non-negative paging required.')
        entry = next((row for row in self.data['Types'] if row[0] == owner), None)
        if not entry:
            raise ValueError('Unknown type: ' + owner)
        path = (self.path.parent / entry[1]).resolve()
        if not path.is_relative_to(self.path.parent):
            raise ValueError('Shard is outside the index directory.')
        shard = self.verified_shard(path, entry[5])
        if shard['Type'] != owner:
            raise ValueError('Shard type mismatch.')
        file = str(file).replace('\\', '/')
        file_ids = {i for i, name in enumerate(shard['Files']) if name.replace('\\', '/') == file}

        def endpoint(index):
            if index is None:
                return None
            if index >= 0:
                row = shard['Members'][index]
                return {'id': owner + '#' + str(index), 'type': owner,
                        'name': owner + row[0] if row[0].startswith('.') else row[0], 'kind': row[1]}
            row = shard['Foreign'][-1-index]
            other = shard['Types'][row[0]]
            return {'id': None, 'type': other, 'name': other + row[1] if row[1].startswith('.') else row[1],
                    'kind': row[2]}

        items = []
        for i, row in enumerate(shard['Members']):
            if any(fid in file_ids and ln == line and col == column for fid, ln, col in row[2]):
                items.append({'relation': 'declaration', 'symbol': endpoint(i)})
        for sid, fid, ln, col, oid, kid in shard['References']:
            if fid in file_ids and ln == line and col == column:
                items.append({'relation': 'reference', 'symbol': endpoint(sid), 'owner': endpoint(oid),
                              'kind': self.data['Kinds'][kid]})
        return {'type': owner, 'file': file, 'line': line, 'column': column, 'total': len(items),
                'offset': offset, 'items': items[offset:offset + limit] if limit else items[offset:],
                'source_freshness': 'unverified', 'analysis_level': self.data.get('AnalysisLevel')}

    def source(self, target, root=None, limit=20, offset=0):
        """Read indexed declaration lines without Git. Spans are full lines, not columns."""
        if not target or limit < 0 or offset < 0:
            raise ValueError('A target and non-negative limit and offset are required.')
        root = Path(root).resolve() if root else (self.path.parent / self.data.get('SourceRoot', '..')).resolve()
        spans, warnings = [], []
        symbols = self.query('symbol', target, 0, 0, True)
        if not symbols:
            warnings.append({'target': target, 'reason': 'symbol_not_found'})
        for row in symbols:
            if not row.get('source_spans'):
                warnings.append({'symbol': row['id'], 'reason': 'missing_source_spans'})
            for file, start, _, end, end_column in row.get('source_spans', []):
                end -= int(end_column == 1)
                if start < 1 or end < start:
                    warnings.append({'symbol': row['id'], 'reason': 'invalid_source_span'})
                    continue
                spans.append((row['id'], file, start, end))
        total = sum(end - start + 1 for _, _, start, end in spans)
        items, position = [], 0
        for symbol, file, start, end in spans:
            count = end - start + 1
            first = max(offset - position, 0)
            last = min(count, offset + limit - position) if limit else count
            position += count
            if first >= last:
                continue
            path = (root / file).resolve()
            if not path.is_relative_to(root):
                warnings.append({'symbol': symbol, 'file': file, 'reason': 'outside_source_root'})
                continue
            try:
                with path.open(encoding='utf-8-sig') as stream:
                    lines = list(islice(stream, start + first - 1, start + last - 1))
            except (OSError, UnicodeError) as error:
                warnings.append({'symbol': symbol, 'file': file, 'reason': str(error)})
                continue
            if len(lines) != last - first:
                warnings.append({'symbol': symbol, 'file': file, 'reason': 'source_span_out_of_range'})
                continue
            items.append({'symbol': symbol, 'file': file, 'start': start + first,
                          'end': start + last - 1, 'content': '\n'.join(line.rstrip('\r\n') for line in lines)})
        return {'total_lines': total, 'offset': offset, 'items': items,
                'warnings': warnings, 'freshness': 'unverified'}

    def dependencies(self, target, direction='out', depth=1, limit=20):
        """Traverse indexed cross-type references. External types are not traversed."""
        if self._stamp() != self.stamp:
            raise ValueError('Index changed. Reopen the index session.')
        if self.data.get('Format') != 2:
            raise ValueError('Dependencies requires a V2 index.')
        if direction not in ('out', 'in') or depth < 1 or limit < 0:
            raise ValueError('Direction must be out or in, depth positive and limit non-negative.')
        entries = {row[0]: row for row in self.data['Types']}
        if target not in entries:
            raise ValueError('Use an exact indexed type name: ' + target)
        meta = {'analysis_level': self.data.get('AnalysisLevel', 'Semantic'),
                'scope': self.data.get('Scope'), 'freshness': 'unverified'}
        queue, seen, edges = deque([(target, 0)]), {target}, []
        while queue:
            owner, level = queue.popleft()
            shard = self.read_shard(self.path.parent / entries[owner][1])
            if shard['Type'] != owner:
                raise ValueError('Shard type mismatch: ' + entries[owner][1])
            neighbors = {}
            for sid, fid, line, col, oid, kid in shard['References']:
                local, foreign = (oid, sid) if direction == 'out' else (sid, oid)
                if local is None or local < 0 or foreign is None or foreign >= 0:
                    continue
                other = shard['Types'][shard['Foreign'][-1 - foreign][0]]
                if other == owner:
                    continue
                if other not in neighbors:
                    neighbors[other] = {'kinds': Counter(), 'location': [shard['Files'][fid], line, col]}
                neighbors[other]['kinds'][self.data['Kinds'][kid]] += 1
            for other, evidence in sorted(neighbors.items()):
                if limit and len(edges) == limit:
                    return {**meta, 'items': edges, 'truncated': True}
                source, dest = (owner, other) if direction == 'out' else (other, owner)
                edges.append({'from': source, 'to': dest, 'depth': level + 1,
                              'kinds': dict(evidence['kinds']), 'location': evidence['location'],
                              'indexed': other in entries})
                if level + 1 < depth and other in entries and other not in seen:
                    seen.add(other)
                    queue.append((other, level + 1))
        return {**meta, 'items': edges, 'truncated': False}


def query_index(path, command='stats', target='', limit=20, offset=0, detail=False,
                group='member', kind=None, transitive=False, include_interfaces=False):
    if command in ('source', 'dependencies', 'findusage'):
        return Index(path).query(command, target, limit=limit, offset=offset, kind=kind)
    if command == 'lookup':
        return lookup(path, target, limit, offset, detail, kind)
    if command == 'status' and not Path(path).is_file():
        return {'fresh': False, 'reasons': ['missing_index']}
    with open(path, encoding='utf-8-sig') as f:
        data = json.load(f)
    return query_data(path, data, command, target, limit, offset, detail, group, kind,
                      transitive, include_interfaces)


def query_data(path, data, command, target, limit, offset, detail, group, kind,
               transitive, include_interfaces, read_shard=None):
    if command == 'status':
        return index_status(path, data)
    if data.get('Format') == 2:
        return query_v2(path, data, command, target, limit, offset, detail, group, kind,
                        transitive, include_interfaces, read_shard)
    if command == 'derived':
        if data.get('Format') != 1 or 'Symbols' not in data:
            raise ValueError('derived requires a semantic index; regenerate the index.')
        symbols = [s for s in data['Symbols'] if s['Kind'] == 'NamedType']
        entries = [(s['Name'], None, s.get('Base'), s.get('Interfaces') or []) for s in symbols]
        by_name = {s['Name']: s for s in symbols}

        def files_for(name):
            return sorted({data['Files'][d[0]] for d in by_name[name]['Declarations']})

        return derived_types(entries, target, limit, offset, transitive, include_interfaces, files_for)
    if command in ('typed', 'symbol'):
        raise ValueError(command + ' requires V2; regenerate the index.')
    return query_v1(path, command, target, limit, offset, detail, group, kind)



def query_strings(root='.', limit=20, offset=0):
    """Scan current Git source files for suspected Vietnamese encoding errors."""
    import re
    import subprocess
    import unicodedata
    from pathlib import Path

    root = Path(subprocess.check_output(
        ['git', '-C', str(root), 'rev-parse', '--show-toplevel']).decode('utf-8').strip())
    paths = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z',
                                     '--cached', '--others', '--exclude-standard']).decode('utf-8').split('\0')
    extensions = {'.cs', '.resx', '.sql', '.xml', '.json', '.config', '.txt',
                  '.razor', '.cshtml', '.swift', '.js', '.ts', '.xaml'}
    # A tone byte after a vowel, or a legacy D with stroke, is stronger evidence
    # than a single valid Vietnamese vowel such as ã or ý.
    legacy = re.compile(r'[Ðð]|[aăâeêioôơuưyAĂÂEÊIOÔƠUƯYãõýÃÕÝ][ÌìÒòÞ]')
    utf8 = re.compile(r'[ÃÂÄÆáâ][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc\u2010-\u203a]')
    fragments = re.compile(r'@"(?:[^"]|"")*"|"(?:\\.|[^"\\])*"|' + r"'(?:''|[^'])*'")
    rows, warnings = [], []
    scanned = 0
    for name in sorted(set(paths) - {''}):
        path = root / name
        if path.suffix.lower() not in extensions or any(
                part.lower() in {'analysis-out', 'graphify-out', 'bin', 'obj', '.git', 'node_modules'}
                for part in Path(name).parts):
            continue
        if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            continue
        try:
            raw = path.read_bytes()
            if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
                source = raw.decode('utf-16')
            else:
                source = raw.decode('utf-8-sig')
        except (OSError, UnicodeError) as exc:
            warnings.append({'file': name, 'reason': str(exc)})
            continue
        scanned += 1
        for line_no, line in enumerate(source.splitlines(), 1):
            if not (legacy.search(line) or utf8.search(line) or '\ufffd' in line):
                continue
            matches = list(fragments.finditer(line))
            # For XML/RESX text nodes and plain text, inspect the nonliteral spans too.
            spans = [(m.start(), m.group()) for m in matches]
            start = 0
            for m in matches:
                spans.append((start, line[start:m.start()]))
                start = m.end()
            spans.append((start, line[start:]))
            for col, value in sorted(spans):
                if not value.strip():
                    continue
                candidate, encoding = None, None
                for marker, codec, target in ((utf8, 'cp1252', 'utf-8'),
                                               (legacy, 'cp1252', 'cp1258')):
                    if not marker.search(value):
                        continue
                    try:
                        repaired = unicodedata.normalize('NFC', value.encode(codec).decode(target))
                    except UnicodeError:
                        continue
                    if repaired != value and not any(unicodedata.combining(c) for c in repaired):
                        candidate, encoding = repaired, codec + '->' + target
                        break
                if candidate is None and not (legacy.search(value) or utf8.search(value) or '\ufffd' in value):
                    continue
                rows.append({'file': name, 'line': line_no, 'column': col + 1,
                             'original': value, 'suggested': candidate, 'encoding': encoding,
                             'confidence': 'candidate' if candidate is not None else 'review'})
    return {'files_scanned': scanned, 'total': len(rows), 'offset': offset,
            'items': rows[offset:offset + limit] if limit else rows[offset:],
            'warnings': warnings, 'complete': not warnings}



if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='Query STAR semantic index without printing raw index data.')
    parser.add_argument('command', nargs='?', choices=['tim', 'lookup', 'build-lookup', 'lookup-path', 'stats', 'diagnostics', 'search', 'members', 'inheritance', 'derived', 'refs', 'calls', 'status', 'typed', 'symbol', 'source', 'dependencies', 'strings', 'at', 'findusage', 'findusage-batch'])
    parser.add_argument('target', nargs='?', default='')
    parser.add_argument('--path', default='analysis-out/index.json')
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--detail', action='store_true')
    parser.add_argument('--group', choices=['file', 'class', 'member'], default='member')
    parser.add_argument('--kind')
    parser.add_argument('--derived-from', metavar='TYPE', help='Find types directly derived from TYPE')
    parser.add_argument('--transitive', action='store_true', help='Include indirect descendants')
    parser.add_argument('--include-interfaces', action='store_true', help='Include interface implementations')
    parser.add_argument('--vi', action='store_true', help='Tìm tên có dấu hoặc không dấu')
    parser.add_argument('--extension', action='store_true')
    parser.add_argument('--encoding-errors', action='store_true')
    parser.add_argument('--root', default='.')
    parser.add_argument('--source-root', help='Override the indexed source root for source queries')
    parser.add_argument('--file', help='Exact indexed source path for at')
    parser.add_argument('--line', type=int, help='One-based source line for at')
    parser.add_argument('--column', type=int, help='One-based UTF-16 column for at')
    parser.add_argument('--direction', choices=['out', 'in'], help='Dependency traversal direction')
    parser.add_argument('--depth', type=int, help='Maximum dependency depth, default 1')
    args = parser.parse_args()
    if args.derived_from is not None:
        if args.command or args.target or not args.derived_from:
            parser.error('--derived-from requires a type and no positional command')
        args.command, args.target = 'derived', args.derived_from
    if args.command is None:
        parser.error('a command or --derived-from is required')
    if (args.transitive or args.include_interfaces) and args.command != 'derived':
        parser.error('--transitive and --include-interfaces require derived or --derived-from')
    if args.command not in ('build-lookup', 'stats', 'diagnostics', 'status', 'strings') and not args.target:
        parser.error('target is required')
    if min(args.offset, args.limit) < 0:
        parser.error('limit and offset must be non-negative')
    if args.command in ('refs', 'calls', 'symbol') and args.target.startswith('#') and not args.target[1:].isdigit():
        parser.error('symbol ID must be a non-negative integer')
    if args.command == 'tim':
        args.vi = True
        args.kind = args.kind or 'Method'
    if args.vi and args.command not in ('lookup', 'lookup-path', 'tim'):
        parser.error('--vi chỉ dùng với lookup, lookup-path hoặc tim')
    if args.extension and args.command not in ('lookup', 'tim'):
        parser.error('--extension requires lookup')
    if args.source_root and args.command != 'source':
        parser.error('--source-root requires source')
    if args.command == 'at' and (not args.file or args.line is None or args.column is None):
        parser.error('at requires --file, --line and --column')
    if args.command != 'at' and any(value is not None for value in (args.file, args.line, args.column)):
        parser.error('--file, --line and --column require at')
    if (args.direction is not None or args.depth is not None) and args.command != 'dependencies':
        parser.error('--direction and --depth require dependencies')
    if args.command == 'dependencies' and (args.offset or args.kind):
        parser.error('dependencies does not support --offset or --kind')
    if args.command == 'lookup-path':
        key = symbol_key(args.target)
        bucket = symbol_bucket(vietnamese_key(key) if args.vi else key)
        result = {'path': (Path(args.path).parent / 'lookup' / (bucket + '.json')).as_posix()}
    elif args.command == 'build-lookup':
        result = build_lookup(args.path)
    elif args.command in ('lookup', 'tim'):
        try:
            result = lookup(args.path, args.target, args.limit, args.offset, args.detail, args.kind, args.extension, args.vi)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    elif args.command == 'findusage-batch':
        if args.limit != 20 or args.offset or args.kind is not None:
            parser.error('Set limit, offset and kind in each batch request.')
        try:
            requests = json.load(sys.stdin) if args.target == '-' else json.loads(
                Path(args.target).read_text(encoding='utf-8-sig'))
            result = Index(args.path).findusage_batch(requests)
        except (OSError, ValueError, KeyError, IndexError) as error:
            parser.error(str(error))
    elif args.command == 'findusage':
        try:
            result = Index(args.path).findusage(args.target, args.limit, args.offset, args.kind)
        except (OSError, ValueError, KeyError, IndexError) as error:
            parser.error(str(error))
    elif args.command == 'at':
        try:
            result = Index(args.path).at(args.target, args.file, args.line, args.column, args.limit, args.offset)
        except (OSError, ValueError, KeyError, IndexError) as error:
            parser.error(str(error))
    elif args.command == 'source':
        try:
            result = Index(args.path).source(args.target, args.source_root, args.limit, args.offset)
        except (OSError, ValueError, KeyError) as error:
            parser.error(str(error))
    elif args.command == 'dependencies':
        try:
            result = Index(args.path).dependencies(args.target, args.direction or 'out',
                                                   args.depth if args.depth is not None else 1, args.limit)
        except (OSError, ValueError, KeyError) as error:
            parser.error(str(error))
    elif args.command == 'strings':
        if not args.encoding_errors:
            parser.error('strings requires --encoding-errors')
        result = query_strings(args.root, args.limit, args.offset)
    else:
        result = query_index(args.path, args.command, args.target, args.limit,
                             args.offset, args.detail, args.group, args.kind,
                             args.transitive, args.include_interfaces)
    if args.command == 'tim':
        summary = ('Nhiều tên gần giống nhau, xem từng dòng bên dưới.' if result['ambiguous'] else
                   f"{result['references']} tham chiếu trong {result['files']} tệp")
        print(f"Chỉ mục {result['source_commit'][:8]} | {result['total']} kết quả | {summary}")
        for row in result['items']:
            print(f"{row['symbol']} | {row['references']} tham chiếu | {row['files']} tệp")
        if result['total'] > len(result['items']):
            print('Dùng --limit 0 để xem tất cả.')
        if result['ambiguous'] and args.detail:
            print('Tổng theo tệp của tất cả kết quả')
        for file, count in result.get('by_file', {}).items():
            print(f'{count:5}  {file}')
    else:
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    if args.command == 'findusage-batch' and any(item['status'] == 'error' for item in result):
        raise SystemExit(1)
    if args.command == 'status' and not result['fresh']:
        raise SystemExit(1)
