"""Bounded repository context; reads current files and reuses the semantic index."""
import argparse
import sys
import json
import subprocess
from pathlib import Path
from query_index import Index
from markdown_index import load_markdown

def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args],
                                   stderr=subprocess.DEVNULL).decode('utf-8')

OPERATIONS = ('search', 'symbol', 'typed', 'members', 'inheritance', 'refs', 'calls', 'file', 'rules', 'text')
KINDS = ('Method', 'Property', 'Field', 'Parameter', 'NamedType', 'Event', 'Local')
DEFAULT_CONTEXT_BUDGET = 4000

def validate_plan(plan):
    if not isinstance(plan, dict) or plan.get('status') not in ('ready', 'clarify', 'unsupported'):
        raise ValueError('Invalid intent response status')
    if plan['status'] != 'ready':
        if not isinstance(plan.get('message'), str) or not plan['message'].strip():
            raise ValueError('Intent response requires a message')
        return plan
    if not isinstance(plan.get('normalized_request'), str) or not plan['normalized_request'].strip():
        raise ValueError('Missing normalized_request')
    if plan.get('intent') not in ('search', 'analyze', 'rename', 'fix', 'modify'):
        raise ValueError('Unsupported intent')
    queries = plan.get('queries')
    if not isinstance(queries, list) or not queries:
        raise ValueError('Missing queries')
    for q in queries:
        if not isinstance(q, dict) or set(q) - {'operation', 'target', 'kind', 'owner', 'match', 'include_source', 'accessibility', 'path_prefix'}:
            raise ValueError('Unsupported query fields')
        if q.get('operation') not in OPERATIONS or not isinstance(q.get('target'), str) or not q['target'].strip():
            raise ValueError('Invalid operation or target')
        if 'kind' in q and q['kind'] not in KINDS:
            raise ValueError('Unsupported symbol kind')
        if 'owner' in q and (not isinstance(q['owner'], str) or not q['owner'].strip()):
            raise ValueError('Invalid owner')
        if 'owner' in q and q['operation'] not in ('search', 'typed'):
            raise ValueError('Owner filter is supported only for search and typed')
        if 'kind' in q and q['operation'] in ('file','rules','inheritance'):
            raise ValueError('Kind filter unsupported for this operation')
        if q.get('match', 'exact') not in ('exact', 'partial'):
            raise ValueError('Unsupported match mode')
        if 'match' in q and q['operation'] != 'search':
            raise ValueError('Match mode supported only for search')
        if 'accessibility' in q and (q['operation'] not in ('search','typed') or q['accessibility'] not in
                ('Public','Private','Protected','Internal','ProtectedOrInternal','ProtectedAndInternal')):
            raise ValueError('Invalid accessibility filter')
        if 'path_prefix' in q and (q['operation'] != 'text' or not isinstance(q['path_prefix'],str)):
            raise ValueError('Invalid path_prefix')
        if 'kind' in q and q['operation'] == 'text':
            raise ValueError('Kind filter unsupported for text')
        if 'include_source' in q and type(q['include_source']) is not bool:
            raise ValueError('include_source must be boolean')
    if not isinstance(plan.get('rule_terms'), list) or any(not isinstance(t, str) or not t.strip() for t in plan['rule_terms']):
        raise ValueError('rule_terms must be an array of non-empty strings')
    if plan['intent'] in ('rename','fix','modify') and not plan['rule_terms']:
        raise ValueError('Modification plan must identify rule domains')
    return plan

def capabilities():
    return {'protocol':1,
            'deepfull':'xanylizer deepfull [project] [--target Type] (requires .NET tool)',
            'python_cli':'python xanylizer.py {deepfull,index-all,syntax,files,projects,project-info,query,external-index,external-findusage,context,capabilities,replace,literal,align,codex-audit}',
            'python_api':'from xanylizer import Index, context, capabilities, discover_files, discover_projects, project_info',
            'syntax':'python xanylizer.py syntax FILE.cs [--kind KIND] [--limit N] [--offset N]; from csharp_syntax import analyze',
            'codex_audit':'xanylizer codex-audit [--session latest | --days N] [--causes] [--recommend] [--detail] [--json] or --compare PREVIOUS CURRENT',
            'align':'align [--file PATH | --all-tracked] [--tab-size 4] [--preview | --apply SHA256]',
            'replace':'replace --search PATTERN [--replace TEMPLATE] [--file PATH | --all-tracked] [--type NAME=TYPE] [--preview | --apply SHA256]',
            'vietnamese':'xanylizer query tim "kiểm tra phòng trống" --detail or query lookup NAME --vi for JSON',
            'external_findusage':'Opt-in bounded exact external CLR identity: python xanylizer.py external-index --project PROJECT --msbuild-json EVIDENCE --member OWNER::MEMBER --output SIDECAR; python xanylizer.py external-findusage --sidecar SIDECAR --member OWNER::MEMBER (catalog group), or full --sha256 --mvid --token --kind --owner. No compiler needed for query; cataloged zero is not proof of absent compiler usage.',
            'fast_lookup':'xanylizer query lookup NAME --kind Method [--extension] [--detail] for exact names and reference totals. Snapshot only. Use query lookup-path NAME for one GitHub page.',
            'input':'JSON plan via stdin, --plan file or positional JSON',
            'required':['status','normalized_request','intent','queries','rule_terms'],
            'statuses':['ready','clarify','unsupported'],
            'intents':['search','analyze','rename','fix','modify'],
            'operations':{
                'search':'Symbol name; exact by default, partial only on request',
                'symbol':'Symbol declaration and metadata',
                'typed':'Symbols by value or return type',
                'members':'Members of a type',
                'inheritance':'Base, interfaces and direct derived types',
                'refs':'Indexed incoming references',
                'calls':'Indexed outgoing references',
                'file':'Exact repository path or unique filename',
                'rules':'Markdown sections matching explicit rule terms',
                'text':'Literal text in tracked repository text files'},
            'query_fields':{
                'operation':'required operation name','target':'required nonempty string',
                'kind':list(KINDS),'owner':'search/typed declaring type',
                'accessibility':'search/typed accessibility flag',
                'match':'search: exact or partial','include_source':'boolean, default false',
                'path_prefix':'text: repository-relative directory'},
            'standalone_queries':{'strings':'xanylizer query strings --encoding-errors --limit 0 (current source; no index required)',
                                  'source':'xanylizer query source TYPE#ID --path INDEX [--source-root ROOT] [--limit N] [--offset N]',
                                  'dependencies':'xanylizer query dependencies TYPE --path INDEX [--direction out|in] [--depth N] [--limit N]'},
            'defaults':{'limit':20,'budget':DEFAULT_CONTEXT_BUDGET},
            'unbounded':'Use --limit 0 without --budget only when full context is explicitly required.',
            'example':{'status':'ready','normalized_request':'Find methods returning DataTable',
                       'intent':'search','queries':[{'operation':'typed','target':'DataTable','kind':'Method'}],
                       'rule_terms':[]},
            'coverage':'Index results are not proof of complete dynamic/reflection references. Verify current source.'}

def context(plan, directory='.', budget=None, limit=20, offset=0, index=None):
    plan = validate_plan(plan)
    if plan['status'] != 'ready':
        return {'plan':plan, 'complete':False}
    cwd = Path(directory).resolve()
    root = Path(git(cwd, 'rev-parse', '--show-toplevel').strip()).resolve()
    paths = sorted(set(git(root, 'ls-files', '-z', '--cached', '--others',
                           '--exclude-standard').split('\0')) - {''})
    paths = [p for p in paths if 'analysis-out' not in Path(p).parts]
    out = {'plan':plan, 'root':str(root), 'rules':[], 'files':[], 'results':[],
           'warnings':[], 'omitted':[], 'required_rules_omitted':[]}
    cap = None if limit == 0 and budget is None else (budget or DEFAULT_CONTEXT_BUDGET) * 4
    used = 0
    def add(key, value, label):
        nonlocal used
        if value in out[key]:
            return True
        size = len(json.dumps(value, ensure_ascii=False))
        if cap is not None and used + size > cap:
            out['omitted'].append(label)
            return False
        out[key].append(value)
        used += size
        return True
    def excerpt(path, start=1, end=None, key='files'):
        file = (root / path).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            out['warnings'].append('Unavailable: ' + path)
            return False
        data = file.read_bytes()
        if b'\0' in data:
            out['warnings'].append('Binary file: ' + path)
            return False
        lines = data.decode('utf-8-sig', errors='replace').splitlines()
        end = min(end if end is not None else len(lines), len(lines))
        return add(key, {'path':path,'start':start,'end':end,'total_lines':len(lines),
                         'content':'\n'.join(lines[start-1:end])}, f'{path}:{start}-{end}')
    def file_metadata(path):
        file = (root / path).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            out['warnings'].append('Unavailable: ' + path)
            return False
        data = file.read_bytes()
        if b'\0' in data:
            out['warnings'].append('Binary file: ' + path)
            return False
        try:
            total_lines = len(data.decode('utf-8-sig').splitlines())
        except UnicodeError as ex:
            out['warnings'].append(path + ': ' + str(ex))
            return False
        return add('files', {'path':path,'start':1,'end':total_lines,'total_lines':total_lines}, path)
    def find_files(target):
        target = target.replace('\\','/').casefold()
        exact = [p for p in paths if p.casefold() == target]
        return exact or [p for p in paths if Path(p).name.casefold() == target]
    # Rule domains are server-provided. Mandatory project policy remains in AGENTS.md.
    if plan['rule_terms'] or any(q['operation']=='rules' for q in plan['queries']):
        sections, warnings = load_markdown(root, paths)
        out['warnings'].extend(warnings)
        rule_terms = list(plan['rule_terms']) + [q['target'] for q in plan['queries'] if q['operation']=='rules']
        rule_files = [p for q in plan['queries'] if q['operation']=='file' for p in find_files(q['target'])]
        # Select by explicit terms; do not infer language from natural-language text.
        from markdown_index import terms
        requested = terms(' '.join(rule_terms)) | {v.casefold() for v in rule_terms}
        selected = []
        for section in sections:
            if Path(section['path']).name.lower() == 'agents.md':
                continue
            applies = {v.casefold() for v in section['applies']}
            if section['scope'] and not any(p.startswith(section['scope'].rstrip('/') + '/') for p in rule_files):
                out['warnings'].append('Scoped rule requires resolved file: ' + section['path'])
                continue
            overlap = requested.intersection(section['keywords'])
            if applies and not applies.intersection(requested):
                continue
            if (section['required'] and (applies or overlap)) or (section['tagged'] and overlap):
                selected.append(section)
        selected.sort(key=lambda s:(not s['required'],s['path'],s['start']))
        for section in selected:
            if not excerpt(section['path'],section['start'],section['end'],'rules') and section['required']:
                out['required_rules_omitted'].append({'path':section['path'],'start':section['start'],'end':section['end']})
        if rule_terms and not selected:
            out['warnings'].append('No matching rule metadata; check project instructions.')
    index_path = Path(index).resolve() if index else cwd / 'analysis-out/index.json'
    if not index_path.is_file() and not index:
        candidates = [root / 'analysis-out/index.json', *root.glob('*/analysis-out/index.json')]
        candidates = sorted(set(p for p in candidates if p.is_file()))
        if len(candidates) == 1:
            index_path = candidates[0]
        elif len(candidates) > 1:
            out['warnings'].append('Multiple indexes; specify --path.')
    ranges = {}
    session = None
    for q in plan['queries']:
        operation, target = q['operation'], q['target']
        if operation == 'rules':
            continue
        if operation == 'text':
            rows = []
            prefix = q.get('path_prefix','').replace('\\','/').rstrip('/')
            for path in paths:
                if prefix and not (path == prefix or path.startswith(prefix+'/')):
                    continue
                if Path(path).suffix.lower() not in ('.cs','.sql','.md','.razor','.cshtml','.xml','.json','.swift','.py','.txt','.js','.ts','.html','.css','.resx','.config','.csproj','.xaml','.c','.cc','.cpp','.cxx','.h','.hh','.hpp','.hxx','.ino','.ini'):
                    continue
                file = (root / path).resolve()
                if not file.is_relative_to(root) or not file.is_file():
                    continue
                try:
                    data = file.read_bytes()
                    if b'\x00' in data:
                        continue
                    for line_no,line in enumerate(data.decode('utf-8-sig').splitlines(),1):
                        if target.casefold() in line.casefold():
                            rows.append({'file':path,'line':line_no,'text':line.strip()})
                except (OSError, UnicodeError) as ex:
                    out['warnings'].append(path + ': ' + str(ex))
            selected = rows[offset:offset+limit] if limit else rows[offset:]
            if offset + len(selected) < len(rows):
                out['omitted'].append('Text: additional matches')
            add('results',{'query':q,'data':{'total':len(rows),'items':selected}},target)
            continue
        if operation == 'file':
            matches = find_files(target)
            if len(matches) != 1:
                out['warnings'].append('File missing or ambiguous: ' + target)
                add('results', {'query':q,'matches':matches}, target)
            else:
                if q.get('include_source', False):
                    end = offset + limit if limit else None
                    excerpt(matches[0], offset+1, end)
                    if limit and offset + limit < len((root / matches[0]).read_text(encoding='utf-8-sig').splitlines()):
                        out['omitted'].append('File source: additional lines')
                else:
                    file_metadata(matches[0])
                if offset and not q.get('include_source', False):
                    out['omitted'].append('Earlier file lines: ' + matches[0])
            continue
        if not index_path.is_relative_to(root) or not index_path.is_file():
            out['warnings'].append('Missing repository semantic index')
            continue
        try:
            if session is None:
                session = Index(index_path)
            if 'index_status' not in out:
                out['index_status'] = session.query('status')
            result = session.query(operation, target, 0, 0, True, kind=q.get('kind'))
            if isinstance(result, dict) and 'items' in result:
                rows = result['items']
                if operation == 'search' and q.get('match','exact') == 'exact':
                    wanted = target.casefold()
                    rows = [r for r in rows if (lambda n: n == wanted or n.endswith('.'+wanted))(
                        (r['name'] if isinstance(r,dict) else r).split('(',1)[0].casefold()) or
                        (r['name'] if isinstance(r,dict) else r).casefold() == wanted]
                if q.get('owner'):
                    owner = q['owner'].casefold()
                    rows = [r for r in rows if isinstance(r,dict) and (lambda n: n == owner or n.endswith('.'+owner))(
                        str(r.get('id','')).split('#',1)[0].casefold())]
                if q.get('accessibility'):
                    rows = [row for row in rows if isinstance(row,dict) and q['accessibility'] in row.get('flags',[])]
                result = {'total':len(rows),'offset':offset,'items':rows[offset:offset+limit] if limit else rows[offset:]}
                if offset + len(result['items']) < len(rows):
                    out['omitted'].append(f'{operation} {target}: more results')
            elif isinstance(result,list):
                if limit or offset:
                    result = result[offset:offset+limit] if limit else result[offset:]
                    out['omitted'].append(f'{operation} {target}: explicit paging')
            add('results', {'query':q,'data':result}, operation + ' ' + target)
            if q.get('include_source'):
                rows = result.get('items',[]) if isinstance(result,dict) else result
                for row in rows:
                    if not isinstance(row,dict):
                        continue
                    spans = row.get('source_spans',[])
                    if not spans and row.get('id') is not None:
                        sid = row['id'] if isinstance(row['id'],str) else '#' + str(row['id'])
                        for detail in session.query('symbol',sid,0,0,True):
                            spans.extend(detail.get('source_spans',[]))
                    if not spans:
                        out['warnings'].append('Exact source span unavailable: ' + str(row.get('id',target)) + '; regenerate index.')
                    for file,start,_,end,end_column in spans:
                        source_root = (index_path.parent / session.data.get('SourceRoot', '..')).resolve()
                        source = (source_root / file).resolve()
                        if source.is_relative_to(root):
                            ranges.setdefault(source.relative_to(root).as_posix(),[]).append((start,max(start,end-(end_column==1))))
                        else:
                            out['warnings'].append('Source outside repository: ' + file)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as ex:
            out['warnings'].append(operation + ': ' + str(ex))
    if ranges and not out.get('index_status',{}).get('fresh'):
        out['warnings'].append('Source spans may be stale; verify against current files.')
    for file, spans in sorted(ranges.items()):
        merged = []
        for start,end in sorted(set(spans)):
            if merged and start <= merged[-1][1]+1:
                merged[-1] = (merged[-1][0],max(end,merged[-1][1]))
            else:
                merged.append((start,end))
        for start,end in merged:
            excerpt(file,start,end)
    if out['required_rules_omitted']:
        out['warnings'].append('Mandatory rules missing; retrieve before acting.')
    out['truncated'] = bool(out['omitted'])
    out['complete'] = not (out['truncated'] or out['warnings'] or offset or out.get('index_status',{}).get('fresh') is False or out.get('index_status',{}).get('complete') is False)
    return out

def main():
    parser = argparse.ArgumentParser(description='Retrieve task-relevant repository context.')
    parser.add_argument('plan_json', nargs='?')
    parser.add_argument('--plan', help='JSON query plan file')
    parser.add_argument('--capabilities', action='store_true')
    parser.add_argument('--budget', type=int, default=None)
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--path')
    args = parser.parse_args()
    if (args.budget is not None and args.budget <= 0) or args.limit < 0 or args.offset < 0:
        parser.error('budget must be positive; limit and offset must be non-negative (0 limit means unlimited)')
    try:
        if args.capabilities:
            print(json.dumps(capabilities(),ensure_ascii=False,separators=(',',':')))
            return
        if args.plan and args.plan_json:
            raise ValueError('Choose --plan or positional JSON, not both')
        plan = json.loads(Path(args.plan).read_text(encoding='utf-8-sig') if args.plan else args.plan_json if args.plan_json is not None else sys.stdin.read())
        result = context(plan, budget=args.budget, limit=args.limit, offset=args.offset, index=args.path)
    except (ValueError, OSError, subprocess.SubprocessError) as ex:
        parser.exit(1, 'Context failed: ' + str(ex) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',',':')))

if __name__ == '__main__':
    main()
