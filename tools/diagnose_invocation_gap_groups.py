"""Optional exact-position invocation diagnostics; no analyzer source changes.

instrument(source, missing_keys) inserts bounded calls to an external
_gap_event(stage, original_lineno, locals()) in _build_index. A callback
may use event(stage, lineno, local_values), which returns a JSON-safe
record (not raw Locals, AST text, or entire candidate inventories).

Pass invocation keys as (file, line, UTF16-column[, 'Invocation']);
other operation labels Read/Write/ReadWrite are excluded. Positions on
other files or lines do not enter the diagnostic callback.
"""
from __future__ import annotations

import ast
from collections import defaultdict
import re
from pathlib import PurePosixPath

_READ_OPERATIONS = {'read', 'write', 'readwrite', 'access', 'syntaxread', 'syntaxwrite', 'syntaxreadwrite'}
_TRACK = {'targets', 'candidates', 'candidate_group_signatures', 'candidate_signatures',
          'location', 'target_id', 'selected', 'enclosing', 'receiver_reference', 'lookup_mode',
          'primitive', 'source_type', 'strict_collision', 'filtered_lookup', 'typed_nearest_exact'}


def _path(value):
    return str(PurePosixPath(str(value).replace('\\', '/'))).removeprefix('./')


def instrument(source, missing_keys):
    """Return instrumented source, preserving original uninstrumented line labels.

    Add callbacks only in the main syntax collector and deferred calls/source_extensions
    loops. Continue gates in nested loops are not terminal; nested break gates are
    recorded separately. On affected collector nodes, route capture reads only the
    last appended row when its exact position matches.
    """
    by_file = defaultdict(lambda: defaultdict(set))
    for key in missing_keys:
        if isinstance(key, dict):
            file, line, column = key.get('file'), key.get('line'), key.get('column')
            operation = key.get('operation', key.get('access', 'Invocation'))
        else:
            if len(key) < 3:
                continue
            file, line, column = key[:3]
            operation = key[3] if len(key) > 3 else 'Invocation'
        if str(operation).lower() in _READ_OPERATIONS:
            continue
        if file is not None and line is not None and column is not None:
            by_file[_path(file)][int(line)].add(int(column))
    paths = {k: {line: tuple(sorted(cols)) for line, cols in v.items()} for k, v in by_file.items()}
    tree = ast.parse(source)
    build = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == '_build_index')
    nodes = list(ast.walk(build))
    # The complete main collector is the unique while loop containing the
    # ordinary invocation dispatch and source_extensions.append.
    collector = [n for n in nodes if isinstance(n, ast.While) and isinstance(n.test, ast.Name)
                 and n.test.id == 'pending' and any(
                     isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute) and x.func.attr == 'append'
                     and isinstance(x.func.value, ast.Name) and x.func.value.id == 'source_extensions'
                     for x in ast.walk(n))]
    deferred = {n.iter.id: n for n in nodes if isinstance(n, ast.For) and isinstance(n.iter, ast.Name)
                and n.iter.id in ('calls', 'source_extensions')}
    if len(collector) != 1 or set(deferred) != {'calls', 'source_extensions'}:
        raise ValueError('Unrecognized _build_index invocation collector/deferred loops')
    collector = collector[0]
    lines = source.splitlines(keepends=True)
    insertions = defaultdict(list)

    def insert(index, indent, code):
        insertions[index].append(' ' * indent + code + '\n')

    def event_at(stmt, stage, key, before=True):
        line = stmt.lineno if before else stmt.end_lineno
        idx = line - 1 if before else line
        # Inline one-line statements cannot safely receive a separate trace.
        if before and not lines[idx].lstrip().startswith(('continue', 'break')):
            return
        insert(idx, stmt.col_offset, f"if {key}: _gap_event({stage!r}, {line}, locals())")

    def visit(statements, stage, key, depth=0, marks=False):
        for stmt in statements:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(stmt, ast.Continue) and depth == 0:
                event_at(stmt, stage + ':continue', key)
            elif isinstance(stmt, ast.Break):
                event_at(stmt, stage + (':break' if depth == 0 else ':inner-break'), key)
            elif marks and isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                assigned = {n.id for t in targets for n in ast.walk(t)
                            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)} & _TRACK
                if assigned:
                    # Only append after a whole normal statement; no line
                    # rewriting or modifications to any original variable.
                    insert(stmt.end_lineno, stmt.col_offset,
                           f"if {key}: _gap_invocation_marks.update({tuple(sorted(assigned))!r})")
            if isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                visit(stmt.body, stage, key, depth + 1, marks)
                visit(stmt.orelse, stage, key, depth + 1, marks)
            else:
                for field in ('body', 'orelse', 'finalbody'):
                    value = getattr(stmt, field, None)
                    if isinstance(value, list):
                        visit(value, stage, key, depth, marks)
                for handler in getattr(stmt, 'handlers', ()):
                    visit(handler.body, stage, key, depth, marks)
                for case in getattr(stmt, 'cases', ()):
                    visit(case.body, stage, key, depth, marks)

    # Inject isolated lookup helpers at module level immediately before
    # _build_index; source_position is already imported by the analyzer.
    helper = f'''\n# Optional invocation gap diagnostics; not part of normal analyzer runtime.
_gap_invocation_positions = {paths!r}

def _gap_invocation_file(file):
    return str(file).replace(chr(92), '/').removeprefix('./')

def _gap_invocation_position(file, line, column):
    file = _gap_invocation_file(file)
    return (file, line, column) if column in _gap_invocation_positions.get(file, {{}}).get(line, ()) else None

def _gap_invocation_node(node, file, raw, codec):
    if node.type == 'member_binding_expression' and node.parent and node.parent.type == 'invocation_expression':
        function = node
    elif node.type == 'invocation_expression':
        function = node.child_by_field_name('function')
    else:
        return None
    if function is None:
        return None
    name = function.child_by_field_name('name') if function.type in ('member_access_expression','member_binding_expression') else function
    if name and name.type == 'generic_name':
        name = next((c for c in name.named_children if c.type == 'identifier'), None)
    if not name:
        return None
    normalized = _gap_invocation_file(file)
    # For supported tree-sitter source positions, row equals line-1.
    allowed = _gap_invocation_positions.get(normalized, {{}})
    if name.start_point.row + 1 not in allowed:
        return None
    at = source_position(raw, name, codec, file)
    return _gap_invocation_position(file, at['line'], at['column'])
\n'''
    insertions[build.lineno - 1].append(helper)

    first = collector.body[0]
    if not isinstance(first, ast.Assign) or not any(isinstance(t, ast.Name) and t.id == 'node' for t in first.targets):
        raise ValueError('Unexpected invocation collector node assignment')
    insert(collector.lineno - 1, collector.col_offset,
           "_gap_invocation_file_active = _gap_invocation_file(file) in _gap_invocation_positions")
    insert(first.end_lineno, first.col_offset,
           "_gap_invocation_key_now = _gap_invocation_node(node, file, raw, codec) if _gap_invocation_file_active and node.type in ('invocation_expression', 'member_binding_expression') else None")
    visit(collector.body[1:], 'invocation:collector', '_gap_invocation_key_now')
    last = collector.body[-1]
    insert(last.end_lineno, first.col_offset,
           f"if _gap_invocation_key_now: _gap_event('invocation:collector:end', {last.end_lineno}, locals())")

    for name, loop in deferred.items():
        stage = 'invocation:selection' if name == 'calls' else 'invocation:extension'
        first, last = loop.body[0], loop.body[-1]
        insert(first.lineno - 1, first.col_offset,
               '_gap_invocation_key_now = _gap_invocation_position(file, line, column)')
        insert(first.lineno - 1, first.col_offset,
               '_gap_invocation_marks = set() if _gap_invocation_key_now else None')
        insert(first.lineno - 1, first.col_offset,
               ('_gap_invocation_initial_route = target_owner if _gap_invocation_key_now else None'
                if name == 'calls' else '_gap_invocation_initial_route = receiver if _gap_invocation_key_now else None'))
        visit(loop.body, stage, '_gap_invocation_key_now', marks=True)
        insert(last.end_lineno, first.col_offset,
               f"if _gap_invocation_key_now: _gap_event({stage + ':end'!r}, {last.end_lineno}, locals())")

    result = ''.join(''.join(insertions.get(i, ())) + line for i, line in enumerate(lines))
    result += ''.join(insertions.get(len(lines), ()))
    compile(result, '<invocation-gap-instrumented>', 'exec')
    return result


def _bounded(value, depth=0):
    """Only type/route strings and short scalar argument structures."""
    if depth > 3:
        return '<nested>'
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if type(value) is str:
        return value[:180]
    if isinstance(value, (list, tuple)):
        return [_bounded(item, depth+1) for item in value[:8]] + (['<more>'] if len(value) > 8 else [])
    return '<' + type(value).__name__ + '>'


def event(stage, lineno, scope):
    """Return a bounded structured record or None. Never emit raw source or Locals."""
    if not stage.startswith('invocation:'):
        return None
    key = scope.get('_gap_invocation_key_now')
    if not key:
        return None
    info = {'file': key[0], 'line': key[1], 'column': key[2], 'stage': stage, 'gate': lineno}
    if stage.startswith('invocation:collector'):
        node = scope.get('node')
        function = (node.child_by_field_name('function') if node and node.type == 'invocation_expression' else node)
        receiver = function.child_by_field_name('expression') if function else None
        info['syntax'] = function.type if function else None
        info['receiver_kind'] = receiver.type if receiver else None
        args = node.child_by_field_name('arguments') if node else None
        info['argument_count'] = sum(c.type == 'argument' for c in args.named_children) if args else None
        for label, collection in (('collected', scope.get('calls')), ('extension_route', scope.get('source_extensions'))):
            if collection:
                row = collection[-1]
                if len(row) >= 10 and (_path(row[3]), row[4], row[5]) == tuple(key):
                    info[label] = _bounded(row[0])
                    info['target'] = _bounded(row[1])
                    info['arguments'] = _bounded(row[8] if label == 'collected' else row[10])
        return info
    info['target'] = _bounded(scope.get('target'))
    info['route'] = _bounded(scope.get('_gap_invocation_initial_route'))
    info['arguments'] = _bounded(scope.get('arguments'))
    info['count'] = scope.get('count')
    if stage.startswith('invocation:selection'):
        info['receiver_kind'] = _bounded(scope.get('receiver_kind'))
        info['arity'] = scope.get('arity')
        info['current_route'] = _bounded(scope.get('target_owner'))
    marks = scope.get('_gap_invocation_marks') or ()
    for field in ('targets', 'candidates', 'candidate_group_signatures'):
        if field in marks:
            values = scope.get(field)
            info[field + '_count'] = len(values) if isinstance(values, (list, tuple, dict, set)) else None
    for field in ('location', 'target_id', 'selected', 'enclosing', 'receiver_reference',
                  'lookup_mode', 'primitive', 'source_type', 'strict_collision', 'filtered_lookup',
                  'typed_nearest_exact'):
        if field in marks:
            info[field] = _bounded(scope.get(field))
    return info
