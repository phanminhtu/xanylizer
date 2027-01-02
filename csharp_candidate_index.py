"""Build/query an optional Python-only searchable C# structural candidate index.

Unbound syntax candidates are NOT confirmed missing semantic references.
Use Roslyn comparison for that distinction. SQLite keeps exact-name and
facet queries independent of C# source reads and compilation.
"""
import argparse
from collections import defaultdict, Counter
from contextlib import closing, ExitStack
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import sqlite3
import sys
import zlib

from csharp_preprocessor import preprocess
from csharp_syntax import parse_source, source_position
from csharp_structural_index import (facets, field, lexical_candidate, nodes,
                                    scope_inventory, text_of, receiver_of, receiver_root)
from query_index import Index


SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE file_models (file TEXT PRIMARY KEY, cache_key TEXT NOT NULL, row_count INTEGER NOT NULL, digest TEXT NOT NULL);
CREATE TABLE candidates (
    id INTEGER PRIMARY KEY, file TEXT NOT NULL, line INTEGER NOT NULL, column_no INTEGER NOT NULL,
    operation TEXT NOT NULL, name TEXT, binding_status TEXT NOT NULL,
    anchor TEXT NOT NULL, form TEXT, expression_kind TEXT, argument_count INTEGER,
    statement_kind TEXT, scopes TEXT NOT NULL, block_count INTEGER, declared_type TEXT,
    type_mode TEXT, type_category TEXT, type_evidence TEXT, planning_chain TEXT, planning_depth INTEGER, payload BLOB NOT NULL
);
"""
INDEXES = """
CREATE INDEX candidate_name ON candidates(name, binding_status, operation);
CREATE INDEX candidate_file ON candidates(file, line, column_no);
CREATE INDEX candidate_operation ON candidates(operation, form, argument_count);
CREATE INDEX candidate_type ON candidates(declared_type, type_mode, type_category);
"""
COLUMNS = ("file,line,column_no,operation,name,binding_status,anchor,form,expression_kind,"
           "argument_count,statement_kind,scopes,block_count,declared_type,type_mode,type_category,type_evidence,planning_chain,planning_depth,payload")
INSERT = "INSERT INTO candidates(" + COLUMNS + ") VALUES(" + ",".join("?" for _ in range(20)) + ")"


def key_name(name):
    stem = name.lstrip('.').partition('(')[0]
    if stem.startswith('this['):
        return 'this'
    return stem.rsplit('.', 1)[-1].partition('<')[0].partition(chr(96))[0]


def indexed_targets(index):
    methods, values = set(), set()
    bound = defaultdict(lambda: defaultdict(list))
    sources = set(index.data['PythonSyntaxSources'])
    for entry in index.data['Types']:
        owner, filename = entry[:2]
        path = (index.path.parent / filename).resolve()
        if not path.is_relative_to(index.path.parent):
            raise ValueError('Shard outside index root.')
        shard = index.verified_shard(path, entry[5])
        members = shard['Members']
        for member in members:
            if member[1] == 'Method':
                methods.add(key_name(member[0]))
            elif member[1] in ('Field', 'Property'):
                values.add(key_name(member[0]))
        for sid, fid, line, col, _, kid in shard['References']:
            if sid is None or sid < 0:
                continue
            file = shard['Files'][fid].replace('\\', '/')
            if file not in sources:
                continue
            operation = index.data['Kinds'][kid].removeprefix('Syntax')
            if operation not in ('Invocation', 'Read', 'Write', 'ReadWrite'):
                continue
            member = members[sid]
            bound[file][(line, col, operation)].append(
                {'id': owner + '#' + str(sid), 'owner': owner, 'name': member[0], 'kind': member[1]})
    return methods, values, bound


def operation_of(node):
    parent = node.parent
    if parent is None:
        return 'Read'
    if parent.type == 'assignment_expression' and field(parent, 'left') == node:
        if field(parent, 'right') is not None and field(parent, 'right').type == 'initializer_expression':
            return 'Read'
        return 'Write' if any(c.type == '=' for c in parent.children) else 'ReadWrite'
    if parent.type in ('prefix_unary_expression', 'postfix_unary_expression') and any(
            c.type in ('++', '--') for c in parent.children):
        return 'ReadWrite'
    if parent.type == 'argument':
        mode = next((c.type for c in parent.children if c.type in ('ref', 'out', 'in')), None)
        return {'ref': 'ReadWrite', 'out': 'Write', 'in': 'Read'}.get(mode, 'Read')
    return 'Read'


def invocation_name(function):
    name = field(function, 'name') if function is not None and function.type in (
        'member_access_expression', 'member_binding_expression') else function
    if name is not None and name.type == 'generic_name':
        name = next((c for c in name.named_children if c.type == 'identifier'), None)
    return name if name is not None and name.type == 'identifier' else None


EXPRESSION_ROLES = {'argument', 'assignment_expression', 'binary_expression', 'prefix_unary_expression',
                    'postfix_unary_expression', 'return_statement', 'arrow_expression_clause',
                    'parenthesized_expression', 'conditional_expression', 'variable_declarator',
                    'element_access_expression', 'throw_statement', 'checked_expression', 'cast_expression',
                    'interpolation', 'yield_statement', 'initializer_expression'}


def bare_value_role(node):
    parent = node.parent
    if parent is None or field(parent, 'name') == node or field(parent, 'type') == node:
        return False
    return (parent.type in EXPRESSION_ROLES or
            parent.type in ('if_statement', 'while_statement', 'do_statement', 'for_statement') and field(parent, 'condition') == node or
            parent.type == 'foreach_statement' and field(parent, 'right') == node or
            parent.type == 'switch_statement' and field(parent, 'value') == node or
            parent.type == 'conditional_access_expression' and field(parent, 'condition') == node or
            parent.type in ('lock_statement', 'switch_expression') and
            next((c for c in parent.named_children if c.type != 'comment'), None) == node or
            parent.type == 'member_access_expression' and field(parent, 'expression') == node or
            parent.type == 'property_declaration' and field(parent, 'value') == node)


_SIMPLE_DOTTED = re.compile(r'(?:global::)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+', re.ASCII)


def qualified_prefix_candidate(anchor, raw, codec, file, inventory, aliases, bound_positions):
    """Advisory dotted receiver-prefix context, never a bound type identity.

    A bare root or intermediate member can be a namespace/type segment.
    Exclude known lexical/source-bound roots, aliases and opaque expressions.
    A terminal member is never a prefix. The planner must independently find
    a public CLR TypeDef prefix before applying only a ranking discount.
    """
    parent=anchor.parent
    if parent and parent.type=='member_access_expression' and field(parent,'name')==anchor:
        current=parent
    elif parent and parent.type=='member_access_expression' and field(parent,'expression')==anchor:
        current=anchor
    else:
        return None
    prefix=text_of(raw,codec,current).removeprefix('global::')
    if not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*',prefix,re.ASCII):
        return None
    chain=current
    while chain.parent and chain.parent.type=='member_access_expression' and field(chain.parent,'expression')==chain:
        if field(chain.parent,'name') is None or field(chain.parent,'name').type!='identifier':
            break
        chain=chain.parent
    if chain==current or len(prefix.split('.'))>16:
        return None
    spelling=text_of(raw,codec,chain)
    if not spelling or len(spelling)>512 or not _SIMPLE_DOTTED.fullmatch(spelling):
        return None
    root,_=receiver_root(chain)
    if root is None:
        return None
    if root.type=='identifier':
        root_name=text_of(raw,codec,root)
        pos=source_position(raw,root,codec,file)
        if (root_name in aliases or (pos['line'],pos['column']) in bound_positions or
                lexical_candidate(inventory,root,anchor,raw,codec,file)['evidence']!='unknown'):
            return None
    elif root.type!='alias_qualified_name' or not spelling.startswith('global::'):
        return None
    return spelling.removeprefix('global::'),len(prefix.split('.'))


def discover(raw, file, symbols, methods, values, bound, unbound_only=False, include_external_names=False):
    projected, _ = preprocess(raw, symbols)
    codec, tree = parse_source(projected)
    if tree.root_node.has_error:
        raise ValueError('Syntax projection has errors: ' + file)
    all_nodes = list(nodes(tree.root_node))
    inventory = scope_inventory(all_nodes, raw, codec)
    alias_names = {text_of(raw,codec,field(n,'name')) for n in all_nodes
                   if n.type=='using_directive' and field(n,'name') is not None}
    bound_positions = {(line,col) for line,col,_ in bound}
    block_counts = {}
    found = defaultdict(list)

    def add(anchor, node, operation):
        pos = source_position(raw, anchor, codec, file)
        name = 'this[]' if anchor.type == 'element_access_expression' else text_of(raw, codec, anchor).removeprefix('@')
        key = pos['line'], pos['column'], operation, name
        found[key].append((anchor, node))

    for node in all_nodes:
        if node.type == 'invocation_expression':
            function = field(node, 'function')
            name = invocation_name(function)
            # Explicit conditional member calls are syntax candidates even
            # before a source delegate's synthesized Invoke enters the
            # indexed method inventory. Preserve the actual token position;
            # only an exact indexed name/operation/position can mark it bound.
            if name is not None and (function.type == 'member_binding_expression' or
                    include_external_names and function.type == 'member_access_expression' or
                    text_of(raw, codec, name).removeprefix('@') in methods):
                add(name, node, 'Invocation')
        elif node.type in ('member_access_expression', 'member_binding_expression'):
            name = field(node, 'name')
            parent = node.parent
            if parent is not None and parent.type == 'invocation_expression' and field(parent, 'function') == node:
                continue
            if name is not None and name.type == 'identifier' and (include_external_names or text_of(raw, codec, name).removeprefix('@') in values):
                add(name, None, operation_of(node))
        elif node.type == 'element_access_expression' and (include_external_names or 'this' in values):
            add(node, node, operation_of(node))
        elif node.type == 'identifier' and bare_value_role(node):
            if text_of(raw, codec, node).removeprefix('@') in values:
                add(node, None, operation_of(node))

    # Array/indexer syntax and its receiver can share the same position;
    # separate candidate names before associating indexed target evidence.
    # Preserve all indexed positions even if the corresponding syntax anchor
    # was not recognized. Nested same-name anchors remain ambiguous.
    by_name = defaultdict(list)
    for key, targets in bound.items():
        for target in targets:
            member_name = key_name(target['name'])
            by_name[key + ('this[]' if member_name == 'this' else member_name,)].append(target)
    for key in sorted(set(found) | (set(by_name) if not unbound_only else set())):
        indexed = list({row['id']: row for row in by_name.get(key, [])}.values())
        if indexed and unbound_only:
            continue
        choices = list(dict.fromkeys(found.get(key, [])))
        row = {'file': file, 'line': key[0], 'column': key[1], 'operation': key[2],
               'targets': indexed, 'binding_status': 'indexed_inferred' if indexed else 'unbound_candidate'}
        if len(choices) != 1:
            row['anchor'] = 'ambiguous' if choices else 'unmatched'
            row['identifier'] = {'name': key[3], 'receiver': None}
        else:
            anchor, call = choices[0]
            row.update(facets(anchor, call, raw, codec, file, inventory, block_counts))
            if (include_external_names and row['expression']['form']=='member' and
                    row['type'].get('evidence')=='unknown'):
                # Preserve only a simple fully qualified receiver spelling.
                # This is a syntax hint, not a type resolution: obj.Child
                # may still be a value expression. The planner uses it only
                # if it literally names a discovered CLR declaring owner.
                receiver,_=receiver_of(anchor)
                spelling=text_of(raw,codec,receiver)
                if spelling and re.fullmatch(r'(?:global::)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+',spelling,re.ASCII):
                    row['type']={'declared':spelling,'mode':'syntax_hint','category':'unknown',
                                 'evidence':'qualified_receiver_syntax'}
            row['anchor'] = 'matched'
            if include_external_names and not indexed and row['operation']=='Read':
                marker=qualified_prefix_candidate(anchor,raw,codec,file,inventory,alias_names,bound_positions)
                if marker:
                    row['planning_prefix']={'chain':marker[0],'depth':marker[1]}
            ident = row['identifier']
            if ident.get('name'):
                ident['name'] = ident['name'].removeprefix('@')
            if not indexed and row['expression']['form'] == 'unqualified' and anchor.type == 'identifier':
                lexical = lexical_candidate(inventory, anchor, anchor, raw, codec, file)
                if lexical['evidence'] in ('local_candidate', 'parameter_candidate', 'foreach_candidate',
                                            'implicit_parameter_candidate', 'pattern_candidate_candidate'):
                    row['binding_status'] = 'lexical_local_candidate'
        yield row


def db_row(row):
    a, e, i, s, t = (row.get(key, {}) for key in ('argument','expression','identifier','statement','type'))
    scopes = '|'.join(s.get('scopes', ()))
    return (row['file'], row['line'], row['column'], row['operation'], i.get('name'), row['binding_status'],
            row['anchor'], e.get('form'), e.get('kind'), a.get('count'), s.get('kind'), '|' + scopes + '|',
            s.get('block_count'), t.get('declared'), t.get('mode'), t.get('category'), t.get('evidence'),
            row.get('planning_prefix',{}).get('chain'),row.get('planning_prefix',{}).get('depth'),
            zlib.compress(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), level=1))


def decode_payload(value):
    # Format 1 stored text; format 2 stores a compact compressed row. Only
    # selected/paged rows are decoded for an indexed query.
    return json.loads(zlib.decompress(value) if isinstance(value, bytes) else value)


def stable_digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(',', ':'),
                                    sort_keys=True).encode('utf-8')).hexdigest()


def candidate_engine():
    root = Path(__file__).resolve().parent
    return stable_digest({
        'python': list(sys.version_info[:3]),
        'parsers': [version('tree-sitter'), version('tree-sitter-c-sharp')],
        'modules': {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                    for name in ('csharp_candidate_index.py', 'csharp_structural_index.py',
                                 'csharp_syntax.py', 'csharp_preprocessor.py', 'query_index.py')},
    })


def file_cache_key(source_digest, bound):
    # The complete ordered inferred targets are part of the cache identity.
    # A changed declaration can alter a reference in an unchanged source file.
    return stable_digest([source_digest, [[list(key), targets] for key, targets in sorted(bound.items())]])


def row_digest(rows):
    digest = hashlib.sha256()
    for row in rows:
        header = json.dumps(row[:-1], ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        payload = row[-1]
        for part in (header, payload):
            digest.update(len(part).to_bytes(8, 'big'))
            digest.update(part)
    return digest.hexdigest()


def reusable_rows(previous, file, key):
    if previous is None:
        return None
    try:
        entry = previous.execute('SELECT row_count,digest FROM file_models WHERE file=? AND cache_key=?',
                                 (file, key)).fetchone()
        if entry is None:
            return None
        rows = previous.execute('SELECT ' + COLUMNS + ' FROM candidates WHERE file=? ORDER BY id', (file,)).fetchall()
        if len(rows) != entry[0] or row_digest(rows) != entry[1]:
            return None
        return rows, entry[1]
    except (sqlite3.Error, TypeError, ValueError):
        # An invalid prior file model is never trusted as binding evidence.
        return None


def previous_candidates(stack, previous, context, project_key):
    if previous is None:
        return None
    path = Path(previous).resolve(strict=True)
    con = stack.enter_context(closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)))
    try:
        con.execute('PRAGMA query_only=ON')
        con.execute('PRAGMA trusted_schema=OFF')
        # Keep a read snapshot across metadata and row checks.
        con.execute('BEGIN')
        meta = {key: json.loads(value) for key, value in con.execute('SELECT key,value FROM meta')}
    except (sqlite3.Error, ValueError):
        return None
    if (meta.get('format') != 2 or not meta.get('complete') or
            meta.get('model') != 'PythonStructuralCandidates' or meta.get('candidate_context') != context):
        return None
    if meta.get('project_key') != project_key:
        return None
    return con


def build(path, output, unbound_only=False, previous=None, include_external_names=False):
    index = Index(path)
    data = index.data
    if data.get('Format') != 2 or data.get('Engine') != 'PythonTreeSitter':
        raise ValueError('A Python C# V2 index is required.')
    symbols = data.get('PythonDefineConstants')
    if not isinstance(symbols, list):
        raise ValueError('Index lacks verified preprocessor symbols; regenerate with current Python builder.')
    status = index.query('status')
    if not status['fresh']:
        raise ValueError('Index must be fresh: ' + ', '.join(status.get('reasons', [])))
    output = Path(output).absolute()
    if output.is_symlink():
        raise ValueError('Output must be a new non-symlink file.')
    root = (index.path.parent / data['SourceRoot']).resolve()
    methods, values, bound = indexed_targets(index)
    context = stable_digest([candidate_engine(), symbols, sorted(methods), sorted(values), unbound_only] +
                            (['all_qualified_names'] if include_external_names else []))
    project_key = stable_digest([str(root), data['Project']])
    counts = Counter()
    reuse = {'hits': 0, 'misses': 0}
    # Fail rather than overwrite an existing DB; remove only this incomplete
    # output if any source/projection/database operation fails.
    with output.open('xb'):
        pass
    try:
        with ExitStack() as stack:
            prior = previous_candidates(stack, previous, context, project_key)
            con = stack.enter_context(closing(sqlite3.connect(output)))
            stack.enter_context(con)
            con.executescript(SCHEMA)
            for file, digest in sorted(data['PythonSyntaxSources'].items()):
                source = (root / file).resolve()
                if not source.is_relative_to(root):
                    raise ValueError('Source outside index root.')
                raw = source.read_bytes()
                if hashlib.sha256(raw).hexdigest() != digest:
                    raise ValueError('Source changed: ' + file)
                targets = bound.pop(file, {})
                key = file_cache_key(digest, targets)
                cached = reusable_rows(prior, file, key)
                if cached is None:
                    reuse['misses'] += 1
                    rows = [db_row(row) for row in discover(raw, file, symbols, methods, values, targets, unbound_only, include_external_names)]
                    checksum = row_digest(rows)
                else:
                    reuse['hits'] += 1
                    rows, checksum = cached
                counts.update(row[5] for row in rows)
                con.executemany(INSERT, rows)
                con.execute('INSERT INTO file_models VALUES(?,?,?,?)', (file, key, len(rows), checksum))
            if index._stamp() != index.stamp or not index.query('status')['fresh']:
                raise ValueError('Index or source changed during candidate build.')
            con.executescript(INDEXES)
            meta = {'format': 2, 'model': 'PythonStructuralCandidates', 'payload_codec': 'zlib-1',
                    'source_commit': data.get('SourceCommit'), 'source_fingerprint': data['SourceFingerprint'],
                    'index_digest': index.manifest_digest, 'source_freshness': 'verified_at_build',
                    'preprocessor_symbols': symbols, 'files': len(data['PythonSyntaxSources']),
                    'counts': dict(counts), 'unbound_only': unbound_only, 'complete': True,
                    'project_key': project_key, 'candidate_context': context,
                    'file_model_reuse': reuse}
            if include_external_names:
                meta['include_external_names'] = True
                meta['planning_prefix_context'] = True
            con.executemany('INSERT INTO meta VALUES(?,?)', ((k,json.dumps(v)) for k,v in meta.items()))
        return {**meta, 'path': str(output), 'total': sum(counts.values())}
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def query(path, *, name=None, identifier=None, binding_status=None, operation=None, expression=None,
          expression_kind=None, argument_min=None, argument_max=None, statement=None, statement_min=None,
          statement_max=None, declared_type=None, type_mode=None, type_category=None, file=None,
          limit=20, offset=0, group_limit=20):
    if min(limit, offset, group_limit) < 0:
        raise ValueError('Limits and offset must be non-negative.')
    for low, high in ((argument_min, argument_max), (statement_min, statement_max)):
        if any(v is not None and v < 0 for v in (low, high)) or low is not None and high is not None and low > high:
            raise ValueError('Invalid count range.')
    where, params = [], []
    for column, value in (('name',name),('binding_status',binding_status),('operation',operation),('form',expression),
                          ('expression_kind',expression_kind),('declared_type',declared_type),('type_mode',type_mode),
                          ('type_category',type_category),('file',file)):
        if value is not None:
            where.append(column+'=?');params.append(value)
    for column, low, high in (('argument_count',argument_min,argument_max),('block_count',statement_min,statement_max)):
        for operator, value in (('>=',low),('<=',high)):
            if value is not None:
                where.append(column+operator+'?');params.append(value)
    if statement:
        where.append('(statement_kind=? OR instr(scopes,?)>0)')
        params.extend((statement,'|'+statement+'|'))
    if identifier is not None:
        matcher = re.compile(identifier)
        where.append('name_regex(name)')
    clause = ' WHERE ' + ' AND '.join(where) if where else ''
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True)) as con:
        con.execute('PRAGMA query_only=ON')
        con.execute('PRAGMA trusted_schema=OFF')
        if identifier is not None:
            con.create_function('name_regex', 1, lambda value: bool(matcher.search(value or '')))
        meta = {key: json.loads(value) for key,value in con.execute('SELECT key,value FROM meta')}
        if meta.get('format') not in (1, 2) or meta.get('model') != 'PythonStructuralCandidates' or not meta.get('complete'):
            raise ValueError('Incomplete or unsupported candidate index.')
        total = con.execute('SELECT count(*) FROM candidates'+clause,params).fetchone()[0]
        grouped = ('operation,anchor,form,expression_kind,argument_count,scopes,type_mode,type_evidence,binding_status')
        groups_sql = 'SELECT '+grouped+',count(*),min(id) FROM candidates'+clause+' GROUP BY '+grouped
        group_total = con.execute('SELECT count(*) FROM ('+groups_sql+')',params).fetchone()[0]
        groups = []
        for row in con.execute(groups_sql+' ORDER BY count(*) DESC,min(id) LIMIT ?', [*params,group_limit or -1]):
            *key, count, example = row
            location = con.execute('SELECT file,line,column_no FROM candidates WHERE id=?',(example,)).fetchone()
            record = dict(zip(grouped.split(','),key))
            record['scopes'] = [part for part in record['scopes'].split('|') if part]
            record.update(count=count, example=list(location))
            groups.append(record)
        items = [decode_payload(row[0]) for row in con.execute(
            'SELECT payload FROM candidates'+clause+' ORDER BY id LIMIT ? OFFSET ?',[*params,limit or -1,offset])]
    return {**meta, 'source_freshness':'unverified_since_build', 'total':total,
            'offset':offset,'group_total':group_total,'groups':groups,'items':items}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    b=commands.add_parser('build');b.add_argument('path');b.add_argument('--output',required=True)
    b.add_argument('--unbound-only',action='store_true')
    b.add_argument('--include-external-names',action='store_true',help='Include all qualified member syntax names for external request planning (unproved)')
    b.add_argument('--previous', help='Reuse exact unchanged file candidate rows from a prior database (read-only)')
    q=commands.add_parser('query');q.add_argument('path')
    q.add_argument('--name',help='Exact member spelling (indexed)')
    q.add_argument('--identifier',help='Regex over candidate member name')
    q.add_argument('--binding-status',choices=('indexed_inferred','unbound_candidate','lexical_local_candidate'))
    q.add_argument('--operation',choices=('Invocation','Read','Write','ReadWrite'))
    for field_name in ('expression','expression-kind','statement','declared-type','file'):
        q.add_argument('--'+field_name)
    q.add_argument('--type-mode',choices=('explicit','implicit'))
    q.add_argument('--type-category',choices=('value','reference','unknown'))
    for field_name in ('argument-min','argument-max','statement-min','statement-max'):
        q.add_argument('--'+field_name,type=int)
    q.add_argument('--limit',type=int,default=20);q.add_argument('--offset',type=int,default=0)
    q.add_argument('--group-limit',type=int,default=20)
    args=vars(parser.parse_args());command=args.pop('command')
    try:
        result=build(**args) if command=='build' else query(**args)
        print(json.dumps(result,ensure_ascii=False,separators=(',',':')))
    except (OSError,ValueError,KeyError,sqlite3.Error,re.error,zlib.error) as error:
        parser.error(str(error))
