"""Syntax-only iOS index producer. JSON is consumed by the shared C# writer."""
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path



def normalize_objc(source):
    """Parser-only substitutions preserve every byte offset and newline."""
    token = re.compile(rb'//[^\r\n]*|/\*[\s\S]*?\*/|"(?:\\[\s\S]|[^"\\])*"|\'(?:\\[\s\S]|[^\'\\])*\'|'
                       rb'\bNS_ASSUME_NONNULL_(?:BEGIN|END)\b|'
                       rb'\b(?:typedef[ \t]+)?(?:NS_ENUM|NS_OPTIONS|NS_CLOSED_ENUM|NS_ERROR_ENUM)\s*\(\s*[^,\r\n]+,\s*([A-Za-z_]\w*)\s*\)')
    def replace(match):
        raw = match.group()
        if raw.startswith(b'NS_ASSUME_NONNULL_'):
            return b' ' * len(raw)
        if match.group(1):
            # Keep the original enum name at its original position.
            pos = match.start(1) - match.start()
            name = match.group(1)
            return b'enum' + b' ' * (pos - 4) + name + b' ' * (len(raw) - pos - len(name))
        return raw
    result = token.sub(replace, source)
    # Mask CR only in escaped CRLF inside Objective-C string literals.
    # Keep the backslash immediately before LF using an equal-width swap.
    quoted = re.compile(rb'//[^\r\n]*|/\*[\s\S]*?\*/|"(?:\\\r?\n|\\[\s\S]|[^"\\])*"')
    return quoted.sub(lambda m: m.group().replace(b'\\\r\n', b' \\\n')
                      if m.group().startswith(b'"') else m.group(), result)


def narrow_receiver(before, candidates, symbols, dic_names, dic_aliases, strict=False):
    match = re.search(r'(?:\b([A-Za-z_]\w*)\s*\.\s*|\[\s*([A-Za-z_]\w*)\s+|\[\s*\[\s*([A-Za-z_]\w*)\s+([A-Za-z_]\w*)\s*\]\s*)$', before)
    if not match:
        return set() if strict else candidates
    receiver = next(x for x in match.groups()[:3] if x)
    owners = {symbols[i]['Name'] for i in dic_names.get(receiver, ()) if symbols[i]['Kind'] == 'NamedType'}
    owners.update(dic_aliases.get(receiver, ()))
    if match.group(3):
        # A nested message receiver is only narrowed using declared return types.
        results = set()
        for i in dic_names.get(match.group(4), ()):
            symbol = symbols[i]
            if symbol['Owner'] not in owners:
                continue
            value = symbol.get('ValueType', '').strip(' *?!')
            if value in ('Self', 'instancetype'):
                results.add(symbol['Owner'])
            elif value:
                results.add(value)
        owners = results
    narrowed = {i for i in candidates if symbols[i]['Owner'] in owners}
    return narrowed if strict else narrowed or candidates



def message_selector(node, source):
    """Read direct selector tokens, not labels in nested argument expressions."""
    children = node.children
    labels = []
    for i, child in enumerate(children[:-1]):
        if child.type == 'identifier' and children[i + 1].type == ':':
            labels.append(source[child.start_byte:child.end_byte].decode('utf-8'))
    return ':'.join(labels) + ':' if labels else None


def receiver_owners(receiver, owner, symbols, dic_names, dic_aliases):
    if receiver == 'self':
        return {owner} if owner else set()
    if receiver == 'super':
        return {s['Base'] for s in symbols if s['Name'] == owner and s.get('Base')}
    return {symbols[i]['Name'] for i in dic_names.get(receiver, ())
            if symbols[i]['Kind'] == 'NamedType'} | dic_aliases.get(receiver, set())


def member_candidates(owners, name, symbols, dic_names):
    return {i for i in dic_names.get(name, ()) if symbols[i]['Owner'] in owners}




def simple_type(text):
    match = re.fullmatch(r'\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*[*?!]?\s*', text)
    return match.group(1) if match else None


def swift_signature(header):
    """Simple Swift signatures only; unsupported generics/defaults stay ambiguous."""
    match = re.search(r'\b(?:func\s+\w+|init)\s*\(([^()]*)\)', header)
    if not match:
        return None
    result = []
    for part in match.group(1).split(',') if match.group(1).strip() else ():
        parameter = re.fullmatch(r'\s*(\w+)(?:\s+(\w+))?\s*:\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*', part)
        if not parameter:
            return None
        label, local, value = parameter.groups()
        result.append((label, local or label, value))
    return result


def local_binding(text, swift):
    """Extract a single simple typed or constructor-initialized binding."""
    if swift:
        match = re.match(r'\s*(?:let|var)\s+(\w+)\s*:\s*([\w.]+)[?!]?(?=\s*(?:=|$))', text)
        if not match:
            match = re.match(r'\s*(?:let|var)\s+(\w+)\s*=\s*([\w.]+)\s*\(', text)
        if match:
            return match.groups()
    else:
        match = re.match(r'\s*([A-Za-z_]\w*)\s*\*\s*(\w+)\s*(?:=|;)', text)
        if match:
            return match.group(2), match.group(1)
    return None


def choose_overload(candidates, signatures, labels, argument_types):
    """Only narrow when all competing signatures are known and exact evidence exists."""
    if not candidates or any(i not in signatures for i in candidates):
        return candidates
    matched = {i for i in candidates if len(signatures[i]) == len(labels)
               and all(p[0] == label for p, label in zip(signatures[i], labels))
               and all(actual is None or actual == p[2]
                       for p, actual in zip(signatures[i], argument_types))}
    return matched or candidates


def swift_call_arguments(text, name):
    # Deliberately exclude nested expressions, strings with commas and closures.
    match = re.fullmatch(r'[\w.?!]+\s*\(([^()]*)\)', text.strip())
    if not match:
        return None
    labels, types = [], []
    for part in match.group(1).split(',') if match.group(1).strip() else ():
        arg = re.fullmatch(r'\s*(?:(\w+)\s*:\s*)?(.+?)\s*', part)
        if not arg:
            return None
        label, value = arg.groups()
        if re.fullmatch(r'[+-]?\d+', value):
            kind = 'Int'
        elif re.fullmatch(r'[+-]?\d+\.\d+', value):
            kind = 'Double'
        elif value in ('true', 'false'):
            kind = 'Bool'
        elif re.fullmatch(r'"[^"\\]*"', value):
            kind = 'String'
        elif re.fullmatch(r'\w+', value):
            kind = None
        else:
            return None
        labels.append(label or '_')
        types.append(kind)
    return labels, types


def analyze(root):
    from tree_sitter import Language, Parser
    import tree_sitter_swift
    import tree_sitter_objc

    parsers = {'.swift': Parser(Language(tree_sitter_swift.language())),
               '.m': Parser(Language(tree_sitter_objc.language())),
               '.h': Parser(Language(tree_sitter_objc.language()))}
    tracked = subprocess.check_output(['git', 'ls-files', '-z', '--', '.'], cwd=root)
    files = sorted(p for p in tracked.decode('utf-8').split('\0')
                   if Path(p).suffix in parsers and not {'Pods', 'Carthage', 'build'}.intersection(Path(p).parts))
    symbols, diagnostics, unresolved = [], [], []
    dic_types = {}
    dic_names = {}
    dic_aliases = {}
    sources = []
    dic_owner_nodes = {}
    references = []
    signatures = {}
    bindings = []
    fingerprint = hashlib.sha256()

    def add(name, kind, owner, location, type_kind=None, merge=False, identity=None):
        key = (name, kind, identity)
        if merge and key in dic_types:
            sid = dic_types[key]
            if location not in symbols[sid]['Declarations']:
                symbols[sid]['Declarations'].append(location)
            return sid
        sid = len(symbols)
        symbols.append(dict(Name=name, Kind=kind, Owner=owner,
                            Declarations=[location], Base=None, Interfaces=[],
                            TypeKind=type_kind))
        if merge:
            dic_types[key] = sid
        return sid

    def walk(node):
        yield node
        for child in node.named_children:
            yield from walk(child)

    for fid, file in enumerate(files):
        source = (root / file).read_bytes()
        fingerprint.update(file.encode() + b'\0' + hashlib.sha256(source).digest())
        tree = parsers[Path(file).suffix].parse(source if file.endswith('.swift') else normalize_objc(source))
        sources.append((fid, source, tree))
        if tree.root_node.has_error:
            pending = [tree.root_node]
            while pending:
                node = pending.pop()
                if node.is_error or node.is_missing:
                    row, col = node.start_point
                    excerpt = source[node.start_byte:node.end_byte][:120].decode('utf-8', errors='replace')
                    diagnostics.append(f'{file}:{row + 1}:{col + 1}: {"MISSING" if node.is_missing else "ERROR"} {node.type}: {excerpt!r}')
                pending.extend(reversed([c for c in node.children if c.has_error or c.is_error or c.is_missing]))

    for fid, source, tree in sources:
        swift = files[fid].endswith('.swift')

        def value(node):
            return source[node.start_byte:node.end_byte].decode('utf-8', errors='replace')

        def location(node):
            row, col = node.start_point
            # Tree-sitter columns are UTF-8 bytes; output UTF-16 columns like Roslyn.
            start = source.rfind(b'\n', 0, node.start_byte) + 1
            return [fid, row + 1, len(source[start:node.start_byte].decode('utf-8').encode('utf-16-le')) // 2 + 1]

        def name_node(node):
            name = node.child_by_field_name('name')
            if name:
                return name
            return next((c for c in node.named_children
                         if c.type in ('identifier', 'simple_identifier', 'type_identifier')), None)

        def visit(node, owner=None, member=-1):
            kind = node.type
            name = name_node(node)
            type_kind = None
            if swift and kind in ('class_declaration', 'protocol_declaration', 'struct_declaration', 'enum_declaration', 'extension_declaration', 'actor_declaration'):
                text = value(node).split('{', 1)[0]
                match = re.search(r'\b(class|struct|enum|protocol|extension|actor)\s+([A-Za-z_]\w*)', text)
                if match:
                    type_kind, short = match.groups()
                    full = short if not owner else owner + '.' + short
                    sid = add(full, 'NamedType', owner, location(name or node),
                              {'protocol':'Interface', 'struct':'Struct', 'enum':'Enum'}.get(type_kind, 'Class'), True)
                    inherited = re.search(r'\b(?:class|struct|enum|protocol|extension|actor)\s+[A-Za-z_]\w*\s*:\s*([^{}]+)', text)
                    if inherited:
                        # Only simple named conformances; no guess about SDK superclass vs protocol.
                        names = [part.strip() for part in inherited.group(1).split(',')]
                        names = [part for part in names if re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', part)]
                        symbols[sid]['Interfaces'] = sorted(set(symbols[sid]['Interfaces'] + names))
                    if type_kind != 'extension':
                        symbols[sid]['TypeKind'] = {'protocol':'Interface', 'struct':'Struct', 'enum':'Enum'}.get(type_kind, 'Class')
                    dic_owner_nodes[(fid, node.start_byte, node.end_byte, node.type)] = sid
                    owner, member = full, -1
                    dic_names.setdefault(short, set()).add(sid)
                    alias = re.search(r'@objc\s*\(\s*([A-Za-z_]\w*)\s*\)', text)
                    if alias:
                        dic_aliases.setdefault(alias.group(1), set()).add(full)
                        dic_names.setdefault(alias.group(1), set()).add(sid)
            elif not swift and kind in ('class_interface', 'class_implementation', 'protocol_declaration', 'category_interface', 'category_implementation') and name:
                short = value(name)
                owner = short
                sid = add(short, 'NamedType', None, location(name),
                          'Interface' if kind == 'protocol_declaration' else 'Class', True)
                dic_names.setdefault(short, set()).add(sid)
                dic_owner_nodes[(fid, node.start_byte, node.end_byte, node.type)] = sid
                header = value(node).split('{', 1)[0].split('\n', 1)[0]
                superclass = re.search(r'@interface\s+\w+\s*:\s*(\w+)', header)
                if superclass:
                    symbols[sid]['Base'] = superclass.group(1)
                protocols = re.search(r'<([^>]+)>', header)
                if protocols:
                    symbols[sid]['Interfaces'] = sorted(set(symbols[sid]['Interfaces'] + [p.strip() for p in protocols.group(1).split(',') if p.strip()]))
                member = -1
            elif kind in ('function_declaration', 'function_definition', 'method_declaration', 'method_definition', 'init_declaration', 'deinit_declaration'):
                if swift and kind in ('init_declaration', 'deinit_declaration'):
                    short = 'init' if kind == 'init_declaration' else 'deinit'
                elif name:
                    short = value(name)
                else:
                    short = None
                if short:
                    if not swift and kind.startswith('method_'):
                        # Preserve selector components rather than conflating foo:bar: with foo:baz:.
                        header = value(node).split('{', 1)[0]
                        parts = re.findall(r'([A-Za-z_]\w*)\s*:', header)
                        if parts:
                            short = ':'.join(parts) + ':'
                    full = owner + '.' + short if owner else short
                    objc_method = not swift and kind in ('method_declaration', 'method_definition')
                    sign = value(node).lstrip()[:1] if objc_method else None
                    member = add(full, 'Method', owner, location(name or node),
                                 merge=objc_method and owner is not None and sign in ('+', '-'), identity=sign)
                    if sign == '+':
                        symbols[member]['Flags'] = symbols[member].get('Flags', 0) | 64
                    dic_owner_nodes[(fid, node.start_byte, node.end_byte, node.type)] = member
                    if objc_method:
                        match = re.match(r'\s*[+-]\s*\(([^)]+)\)', value(node))
                        if match:
                            symbols[member]['ValueType'] = match.group(1).strip()
                    if swift:
                        signature = swift_signature(value(node).split('{', 1)[0])
                        if signature is not None:
                            signatures[member] = signature
                            for _, local, typ in signature:
                                bindings.append((fid, node.start_byte, node.end_byte, local, typ))
                        objc = re.search(r'@objc\s*\(\s*([A-Za-z_]\w*(?::[A-Za-z_]\w*)*:?)\s*\)', value(node).split('{', 1)[0])
                        if objc:
                            dic_names.setdefault(objc.group(1), set()).add(member)
                            dic_names.setdefault(objc.group(1).split(':', 1)[0], set()).add(member)
                        returns = re.search(r'->\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)', value(node).split('{', 1)[0])
                        if returns:
                            symbols[member]['ValueType'] = returns.group(1)
                    dic_names.setdefault(short, set()).add(member)
                    if ':' in short:
                        dic_names.setdefault(short.split(':', 1)[0], set()).add(member)
            elif kind == 'property_declaration':
                if not name:
                    pattern = node.child_by_field_name('pattern')
                    if pattern:
                        name = next((n for n in walk(pattern) if n.type in ('identifier','simple_identifier')), None)
                if name and owner and member < 0:
                    short = value(name)
                    sid = add(owner + '.' + short, 'Property', owner, location(name), merge=not swift)
                    if swift:
                        annotation = next((c for c in node.named_children if c.type == 'type_annotation'), None)
                        if annotation:
                            symbols[sid]['ValueType'] = value(annotation).lstrip(': ').strip()
                        else:
                            # Common singleton declaration: static let shared = Type()
                            initializer = re.search(r'=\s*([A-Za-z_]\w*)\s*\(', value(node))
                            if initializer:
                                symbols[sid]['ValueType'] = initializer.group(1)
                    else:
                        header = value(node)
                        declared = re.search(r'@property\s*(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*(?:<[^;]+?>\s*)?\*?\s*' + re.escape(short) + r'\s*;', header)
                        if declared:
                            symbols[sid]['ValueType'] = declared.group(1)
                    dic_names.setdefault(short, set()).add(sid)
            if member >= 0 and kind in ('property_declaration', 'declaration'):
                binding = local_binding(value(node), swift)
                if binding:
                    local, typ = binding
                    scope = node.parent
                    while scope and scope.type not in ('statements', 'compound_statement', 'function_body', 'code_block'):
                        scope = scope.parent
                    if scope:
                        bindings.append((fid, node.end_byte, scope.end_byte, local, typ))
                    # The existing model supports local symbols and containing-member links.
                    if name and value(name) == local:
                        sid = add(symbols[member]['Name'] + '.' + local, 'Local', owner, location(name))
                        symbols[sid]['ValueType'] = typ
                        symbols[sid]['ContainingMember'] = member
            for child in node.named_children:
                visit(child, owner, member)

        visit(tree.root_node)

    # Move known local class inheritance out of the syntactic conformance list.
    types = {symbol['Name']: symbol for symbol in symbols if symbol['Kind'] == 'NamedType'}
    for symbol in types.values():
        if symbol['TypeKind'] != 'Class' or symbol['Base']:
            continue
        bases = [name for name in symbol['Interfaces']
                 if name in types and types[name]['TypeKind'] == 'Class']
        if len(bases) == 1:
            symbol['Base'] = bases[0]
            symbol['Interfaces'].remove(bases[0])

    # Index lexical bindings by file and spelling, keeping scope boundaries.
    dic_bindings = {}
    for fid, start, end, local, typ in bindings:
        dic_bindings.setdefault((fid, local), []).append((start, end, typ))

    # Explicit syntax-bound candidate edges are distinct from semantic edges.
    # Only a uniquely narrowed receiver in an actual call/member expression
    # qualifies; everything else remains unresolved.
    declarations = {tuple(d) for s in symbols for d in s['Declarations']}
    for fid, source, tree in sources:
        for node in walk(tree.root_node):
            if node.type not in ('identifier', 'simple_identifier', 'type_identifier'):
                continue
            name = source[node.start_byte:node.end_byte].decode('utf-8', errors='replace')
            if name not in dic_names:
                continue
            row, col = node.start_point
            start = source.rfind(b'\n', 0, node.start_byte) + 1
            loc = (fid, row + 1, len(source[start:node.start_byte].decode('utf-8', errors='replace').encode('utf-16-le')) // 2 + 1)
            if loc in declarations:
                continue
            parent = node.parent
            if parent and parent.type in ('parameter', 'parameter_declaration', 'method_parameter', 'type_annotation', 'pattern'):
                continue
            before = source[max(0, node.start_byte - 256):node.start_byte].decode('utf-8', errors='replace')
            candidates = dic_names[name]
            strict = narrow_receiver(before, candidates, symbols, dic_names, dic_aliases, strict=True)
            narrowed = strict or candidates
            owner = -1
            expression = None
            current = parent
            while current:
                if expression is None and current.type in ('message_expression', 'call_expression', 'navigation_expression', 'field_expression'):
                    expression = current
                key = (fid, current.start_byte, current.end_byte, current.type)
                if key in dic_owner_nodes:
                    owner = dic_owner_nodes[key]
                    break
                current = current.parent
            selector = None
            if expression is not None and not expression.has_error and owner >= 0:
                current_symbol = symbols[owner]
                owner_type = current_symbol['Name'] if current_symbol['Kind'] == 'NamedType' else current_symbol['Owner']
                receiver = re.search(r'(?:\[\s*|\b)(self|super)\s*(?:\.\s*|\s+)$', before)
                if receiver:
                    owners = receiver_owners(receiver.group(1), owner_type, symbols, dic_names, dic_aliases)
                    strict = member_candidates(owners, name, symbols, dic_names)
                local_receiver = re.search(r'(?:\b([A-Za-z_]\w*)\s*\.\s*|\[\s*([A-Za-z_]\w*)\s+)$', before)
                if local_receiver:
                    local = next(x for x in local_receiver.groups() if x)
                    visible = [(start, end, typ) for start, end, typ in dic_bindings.get((fid, local), ())
                               if start <= node.start_byte < end]
                    if visible:
                        _, _, typ = max(visible, key=lambda x: (x[0], -x[1]))
                        owners = receiver_owners(typ, owner_type, symbols, dic_names, dic_aliases)
                        strict = member_candidates(owners, name, symbols, dic_names)
                if files[fid].endswith('.swift') and strict:
                    call = expression
                    while call.parent and call.parent.type in ('navigation_expression', 'call_expression'):
                        call = call.parent
                    if call.type == 'call_expression':
                        args = swift_call_arguments(source[call.start_byte:call.end_byte].decode('utf-8'), name)
                        if args:
                            strict = choose_overload(strict, signatures, *args)
                if expression.type == 'message_expression':
                    selector = message_selector(expression, source)
                    if selector and selector.split(':', 1)[0] == name:
                        # Require the first selector label, not an argument with the same spelling.
                        labels = [c for i, c in enumerate(expression.children[:-1])
                                  if c.type == 'identifier' and expression.children[i+1].type == ':']
                        if labels and labels[0].start_byte == node.start_byte:
                            strict = {i for i in strict if i in dic_names.get(selector, ())}
                        else:
                            strict = set()
                narrowed = strict or narrowed
            if expression is not None and not expression.has_error and len(strict) == 1 and owner >= 0:
                target = next(iter(strict))
                # Only no-argument method names or exact member names qualify.
                # A selector prefix alone cannot establish an Objective-C call.
                symbol = symbols[target]
                if target in dic_names.get(selector or name, ()) and (selector or ':' not in symbol['Name'].rsplit('.', 1)[-1]):
                    kind = 6 if symbol['Kind'] == 'Method' and expression.type in ('message_expression', 'call_expression') else 5
                    references.append([target, *loc, owner, kind])
                    continue
            unresolved.append(dict(File=fid, Line=loc[1], Column=loc[2],
                                   Reason='SyntaxNameCandidate',
                                   Candidates=sorted({symbols[i]['Name'] for i in narrowed})))
    return dict(Fingerprint=fingerprint.hexdigest(), Symbols=symbols, Files=files,
                Diagnostics=diagnostics, Unresolved=unresolved, References=references)


if __name__ == '__main__':
    try:
        from ios_lsp import enrich
        root = Path(sys.argv[1]).resolve()
        from ios_indexstore import try_index
        data = try_index(root)
        print(json.dumps(data if data is not None else enrich(root, analyze(root)), ensure_ascii=True))
    except ImportError as exc:
        sys.exit(f'{exc}. Install tree-sitter>=0.25,<0.26 tree-sitter-swift tree-sitter-objc.')
