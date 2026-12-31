"""Temporary exact-position diagnostics for member-access binding.

No analyzer behavior is changed: this module only inserts guarded callbacks
into an in-memory _build_index function. All data returned by event() is a
bounded semantic summary; source text, AST contents and inventories are never
serialized.
"""
import ast
from collections import defaultdict

_ACCESS = {1: 'Read', 2: 'Write', 3: 'ReadWrite',
           'Read': 'Read', 'Write': 'Write', 'ReadWrite': 'ReadWrite',
           'SyntaxRead': 'Read', 'SyntaxWrite': 'Write', 'SyntaxReadWrite': 'ReadWrite'}


def normalize_key(key):
    if isinstance(key, dict):
        file, line, column = key.get('file'), key.get('line'), key.get('column')
        operation = key.get('operation', key.get('access'))
    else:
        if len(key) != 4:
            return None
        file, line, column, operation = key
    operation = _ACCESS.get(operation)
    if file is None or line is None or column is None:
        return None
    if not operation:
        return None
    return str(file).replace('\\', '/').removeprefix('./'), int(line), int(column), operation


def _sites(missing_keys):
    positions = {}
    for raw in missing_keys:
        key = normalize_key(raw)
        if key is None:
            continue
        file, line, col, _ = key
        slots = positions.setdefault(file, {}).setdefault(line, {}).setdefault(col, [])
        if key not in slots:
            slots.append(key)
    return {f: {l: {c: tuple(sorted(ks)) for c, ks in cols.items()} for l, cols in lines.items()}
            for f, lines in positions.items()}


# Injected helpers are self contained; source_position is the existing analyzer
# helper. Only names starting with _gap_access_ are introduced.
_HELPERS = '''
def _gap_access_probe_position(file, line, column, access=None):
    rows = _gap_access_sites.get(file)
    keys = rows.get(line, {}).get(column, ()) if rows else ()
    # Retain exact positions even if the candidate's access classification
    # differs from Roslyn; the diagnostic reports actual_kind separately.
    return keys

def _gap_access_probe_node(file, raw, codec, node):
    rows = _gap_access_sites.get(file)
    if not rows:
        return ()
    kind = node.type
    if kind == 'identifier':
        anchors = (node,)
    elif kind in ('member_access_expression', 'member_binding_expression'):
        name = node.child_by_field_name('name')
        anchors = (name,) if name else ()
    elif kind in ('element_access_expression', 'element_binding_expression'):
        subscript = node.child_by_field_name('subscript')
        anchors = (node,) + ((subscript,) if subscript else ()) + tuple(
            c for c in (subscript.children if subscript else node.children) if c.type == '[')
    elif kind == 'anonymous_object_creation_expression':
        anchors = tuple(c for c in node.named_children if c.type == 'identifier')
    else:
        return ()
    found = set()
    for anchor in anchors:
        if anchor.start_point[0] + 1 not in rows:
            continue
        at = source_position(raw, anchor, codec, file)
        found.update(_gap_access_probe_position(file, at['line'], at['column']))
    return tuple(sorted(found))
'''


def _names(node):
    return {x.id for x in ast.walk(node) if isinstance(x, ast.Name)}


def _assigned(stmt):
    targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(stmt, ast.AnnAssign) else []
    return [t.id for target in targets for t in ast.walk(target) if isinstance(t, ast.Name)]


def _append_kind(stmt):
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
        return None
    fn = stmt.value.func
    if isinstance(fn, ast.Attribute) and fn.attr == 'append' and isinstance(fn.value, ast.Name):
        return fn.value.id


def _condition_label(test, phase):
    names = _names(test)
    if 'constant_fields' in names:
        return 'constant_identity'
    if 'value_call_sites' in names:
        return 'same_name_invocation'
    if 'same' in names or 'member_name' in names and 'called' in names:
        return 'same_name_type'
    if 'readable' in names or 'writable' in names:
        return 'accessibility'
    if 'bindings' in names and any(isinstance(n, ast.Attribute) and n.attr in ('instance_accessible', 'source_class_external_getter')
                                    for n in ast.walk(test)):
        return 'instance_member'
    if 'selected' in names or 'fallback' in names or 'reference' in names and phase == 'deferred':
        return 'receiver_resolution'
    if 'context' in names:
        return 'member_context'
    if 'names' in names or 'scoped' in names or 'shadows' in names:
        return 'lexical_shadow'
    if 'role' in names or 'access' in names:
        return 'expression_role'
    if 'target' in names or 'target_owner' in names:
        return 'target_resolution'
    if 'enclosing' in names or 'targets' in names or 'target_id' in names:
        return 'declaration_identity'
    return 'gate'


def instrument(source, missing_keys):
    """Return a function/module source string with guarded access diagnostics.

    The callback is supplied by the caller as _gap_event(stage,line,locals()).
    Multiple instrumenters can be applied sequentially; only access loops and
    access-specific branches are identified. Diagnostic lines refer to the
    source passed to this function.
    """
    parsed = ast.parse(source)
    root = next((n for n in parsed.body if isinstance(n, ast.FunctionDef) and n.name == '_build_index'), None)
    if root is None:
        raise ValueError('_build_index function is required')
    lines = source.splitlines(keepends=True)
    inserts = defaultdict(list)

    def put(index, indent, statement):
        inserts[index].append(' ' * indent + statement + '\n')

    def emit(index, indent, stage, lineno):
        put(index, indent, f'if _gap_access_probe: _gap_event({stage!r}, {lineno}, locals())')

    watched = {'context', 'target', 'receiver', 'reference', 'access', 'role', 'names', 'scoped',
               'field_context', 'qualified_field', 'enum_candidate', 'attribute', 'relative_owner',
               'absolute_owner', 'static_field_owner', 'target_owner', 'receiver_owner', 'same', 'external_instance',
               'readable', 'writable', 'targets', 'target_id', 'enclosing', 'match', 'location',
               'qualifier', 'selected', 'values'}

    def walk(stmts, prefix, phase, enclosing_test=None, loop_depth=0):
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            kind = _append_kind(stmt)
            if kind in ('accesses', 'indexer_accesses', 'anonymous_accesses'):
                emit(stmt.end_lineno, stmt.col_offset, prefix + ':collected:' + kind, stmt.lineno)
            elif kind == 'edges' and phase == 'deferred':
                emit(stmt.end_lineno, stmt.col_offset, prefix + ':emitted', stmt.lineno)
            elif isinstance(stmt, ast.Continue) and not loop_depth:
                label = _condition_label(enclosing_test, phase) if enclosing_test is not None else 'gate'
                emit(stmt.lineno - 1, stmt.col_offset, prefix + ':continue:' + label, stmt.lineno)
            else:
                assigned = sorted(set(_assigned(stmt)) & watched)
                if assigned:
                    emit(stmt.end_lineno, stmt.col_offset, prefix + ':set:' + ','.join(assigned), stmt.lineno)
            if isinstance(stmt, ast.If):
                walk(stmt.body, prefix, phase, stmt.test, loop_depth)
                walk(stmt.orelse, prefix, phase, stmt.test, loop_depth)
            elif isinstance(stmt, (ast.For, ast.While)):
                # Never report an inner loop's continue as abandoning the
                # enclosing candidate. Its proof summaries remain bounded.
                walk(stmt.body, prefix, phase, enclosing_test, loop_depth + 1)
                walk(stmt.orelse, prefix, phase, enclosing_test, loop_depth + 1)
            elif isinstance(stmt, (ast.With, ast.Try)):
                walk(stmt.body, prefix, phase, enclosing_test, loop_depth)
                if isinstance(stmt, ast.Try):
                    for handler in stmt.handlers:
                        walk(handler.body, prefix, phase, enclosing_test, loop_depth)
                    walk(stmt.orelse, prefix, phase, enclosing_test, loop_depth)
                    walk(stmt.finalbody, prefix, phase, enclosing_test, loop_depth)

    sections = {'member_access_expression', 'member_binding_expression', 'identifier',
                'element_access_expression', 'anonymous_object_creation_expression'}
    collectors = []
    for node in ast.walk(root):
        if not isinstance(node, ast.While):
            continue
        direct = {}
        for stmt in node.body:
            if not isinstance(stmt, ast.If):
                continue
            test = stmt.test
            if (isinstance(test, ast.Compare) and isinstance(test.left, ast.Attribute) and
                    isinstance(test.left.value, ast.Name) and test.left.value.id == 'node' and
                    test.left.attr == 'type' and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq) and
                    len(test.comparators) == 1 and isinstance(test.comparators[0], ast.Constant) and
                    test.comparators[0].value in sections):
                direct[test.comparators[0].value] = stmt
        if {'identifier', 'member_access_expression', 'element_access_expression'} <= set(direct):
            collectors.append((node, direct))
    if len(collectors) != 1:
        raise ValueError('Unexpected access collector loop count: ' + str(len(collectors)))
    collector, direct = collectors[0]
    pop = next((s for s in collector.body if 'node' in _assigned(s)), None)
    if pop is None:
        raise ValueError('Access collector node assignment not found')
    put(pop.end_lineno, pop.col_offset, '_gap_access_probe = (_gap_access_probe_node(file, raw, codec, node) if file in _gap_access_sites else ())')
    emit(pop.end_lineno, pop.col_offset, 'access:collector:start', pop.lineno)
    for section, stmt in direct.items():
        prefix = 'access:collector:' + section
        emit(stmt.body[0].lineno - 1, stmt.body[0].col_offset, prefix + ':enter', stmt.lineno)
        walk(stmt.body, prefix, 'collector')
        emit(stmt.end_lineno, stmt.col_offset, prefix + ':end', stmt.end_lineno)

    deferred = {}
    for node in ast.walk(root):
        if not isinstance(node, ast.For) or not isinstance(node.iter, ast.Name) or node.iter.id not in (
                'accesses', 'indexer_accesses', 'anonymous_accesses', 'anonymous_writes'):
            continue
        ids = _names(node.target)
        if not {'file', 'line', 'column'} <= ids:
            continue
        deferred[node.iter.id] = node
        phase = node.iter.id
        first = node.body[0]
        operation = 'access' if 'access' in ids else 'kind' if 'kind' in ids else '2'
        put(first.lineno - 1, first.col_offset,
            f'_gap_access_probe = _gap_access_probe_position(file, line, column, {operation})')
        put(first.lineno - 1, first.col_offset, f'_gap_access_kind = {operation}')
        prefix = 'access:deferred:' + phase
        emit(first.lineno - 1, first.col_offset, prefix + ':start', node.lineno)
        walk(node.body, prefix, 'deferred')
        emit(node.end_lineno, first.col_offset, prefix + ':end', node.end_lineno)
    if not {'accesses', 'indexer_accesses'} <= set(deferred):
        raise ValueError('Expected deferred access loops not found: ' + str(sorted(deferred)))

    result = []
    for i in range(len(lines) + 1):
        result.extend(inserts.get(i, ()))
        if i < len(lines):
            result.append(lines[i])
    # Preserve a possible module docstring/import ordering: helpers are
    # appended, so _build_index's definition is unchanged until executed.
    instrumented = ''.join(result) + '\n_gap_access_sites = ' + repr(_sites(missing_keys)) + '\n' + _HELPERS
    compile(instrumented, '<access-diagnostic>', 'exec')
    return instrumented


def _reference_kind(value):
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], str):
        value = value[1]
    if not isinstance(value, str):
        return 'unknown'
    if value.startswith(('global::', '@global::')):
        return 'source'
    if value.startswith(('external::', '@external::')):
        return 'external'
    if value.startswith('#'):
        return 'scalar'
    if value.startswith(('!', '~')):
        return 'generic'
    return 'known'


def event(stage, lineno, values):
    """Return a small serializable access trace, never raw locals or source."""
    keys = values.get('_gap_access_probe') or ()
    if not keys:
        return None
    result = {'keys': [list(k) for k in keys[:8]], 'stage': stage, 'analyzer_line': int(lineno)}
    if stage.startswith('access:collector:'):
        node = values.get('node')
        result['node_kind'] = getattr(node, 'type', None)
        result['parent_kind'] = getattr(getattr(node, 'parent', None), 'type', None)
        # At start and enter, other locals may be stale from a preceding AST
        # node, so report only the parser role and exact candidate anchor.
        if stage.endswith((':start', ':enter')):
            return result
        if ':collected:' in stage:
            at = values.get('at')
            if isinstance(at, dict):
                matched = [k for k in keys if (k[1], k[2]) == (at.get('line'), at.get('column'))]
                if not matched:
                    return None
                result['keys'] = [list(k) for k in matched[:8]]
        if ':set:' in stage:
            selected = stage.rsplit(':set:', 1)[1].split(',')
            if 'role' in selected:
                result['expression_role'] = bool(values.get('role'))
            if 'context' in selected:
                result['context_known'] = bool(values.get('context'))
            if 'target' in selected:
                target = values.get('target')
                result['target_known'] = bool(target)
                if isinstance(target, tuple) and target and isinstance(target[0], str) and len(target[0]) < 48:
                    result['target_kind'] = target[0]
                    if target[0] == 'type' and len(target) > 1:
                        result['reference_kind'] = _reference_kind(target[1])
            if 'access' in selected:
                result['actual_kind'] = _ACCESS.get(values.get('access'))
            if 'names' in selected or 'scoped' in selected:
                spelling = values.get('spelling')
                result['scope_known'] = all(values.get(k) is not None for k in selected if k in ('names', 'scoped'))
                if isinstance(spelling, str):
                    result['shadow_candidate'] = any(spelling in values[k] for k in ('names', 'scoped')
                                                     if k in selected and isinstance(values.get(k), (set, frozenset)))
            if 'reference' in selected:
                result['reference_kind'] = _reference_kind(values.get('reference'))
            if 'values' in selected:
                result['arguments_known'] = values.get('values') is not None
        return result
    receiver = values.get('receiver')
    if isinstance(receiver, tuple) and receiver:
        tag = receiver[0]
        result['receiver_kind'] = tag if isinstance(tag, str) and len(tag) <= 48 else 'unknown'
        if tag == 'type' and len(receiver) > 1:
            result['reference_kind'] = _reference_kind(receiver[1])
    result['actual_kind'] = _ACCESS.get(values.get('_gap_access_kind'))
    # Only newly assigned or gate-relevant values are sampled. Other locals
    # persist between loop iterations and could describe a previous site.
    if ':set:' in stage:
        relevant = set(stage.rsplit(':set:', 1)[1].split(','))
    elif ':continue:' in stage:
        gate = stage.rsplit(':continue:', 1)[1]
        relevant = {
            'same_name_type': {'same', 'external_instance'},
            'same_name_invocation': {'same', 'external_instance'},
            'instance_member': {'same', 'external_instance'},
            'receiver_resolution': {'reference', 'selected'},
            'constant_identity': {'target_owner'},
            'accessibility': {'target_owner', 'receiver_owner', 'readable', 'writable'},
            'declaration_identity': {'targets', 'target_id', 'enclosing'},
        }.get(gate, set())
    elif stage.endswith((':emitted', ':end')):
        relevant = {'target_owner', 'target_id', 'enclosing', 'targets'} if ':indexer_accesses:' not in stage else {
            'target_owner', 'target_id', 'enclosing', 'match'}
    else:
        relevant = set()
    for key in ('target_owner', 'receiver_owner', 'same', 'match', 'target_id', 'enclosing'):
        if key in relevant and key in values:
            result[key + '_known'] = values[key] is not None
    for key in ('readable', 'writable', 'external_instance'):
        if key in relevant and type(values.get(key)) is bool:
            result[key] = values[key]
    if 'reference' in relevant:
        result['reference_kind'] = _reference_kind(values.get('reference'))
    if 'selected' in relevant:
        result['selected_known'] = bool(values.get('selected'))
    targets = values.get('targets')
    if 'targets' in relevant and isinstance(targets, (list, tuple, set)):
        result['candidate_count'] = min(len(targets), 100)
    return result
