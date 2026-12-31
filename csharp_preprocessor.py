"""Project conditional C# source without changing source byte offsets."""
import argparse
import codecs
import hashlib
import json
from pathlib import Path
import re
import unicodedata


IDENTIFIER = re.compile(r'[^\W\d]\w*', re.UNICODE)
TOKEN = re.compile(r'\s*(&&|\|\||==|!=|[!()]|[^\W\d]\w*)', re.UNICODE)
MULTI_DOLLAR_RAW = re.compile(r'\$\$+"{3,}')
LEXICAL_BOUNDARY = re.compile(r"[/'\"@$]")


def symbol_names(value):
    """Parse the evaluated C# DefineConstants property."""
    names = {name.strip() for name in re.split('[;,]', value) if name.strip()}
    if any(not IDENTIFIER.fullmatch(name) or name in ('true', 'false') for name in names):
        raise ValueError('Unsupported preprocessor symbol.')
    return names


def condition(expression, symbols):
    tokens, pos = [], 0
    while pos < len(expression):
        match = TOKEN.match(expression, pos)
        if not match:
            if expression[pos:].isspace():
                break
            raise ValueError('Unsupported preprocessor expression: ' + expression)
        tokens.append(match[1])
        pos = match.end()
    index = 0

    def take(token):
        nonlocal index
        if index < len(tokens) and tokens[index] == token:
            index += 1
            return True
        return False

    def unary():
        nonlocal index
        if take('!'):
            return not unary()
        if take('('):
            value = disjunction()
            if not take(')'):
                raise ValueError('Missing closing parenthesis.')
            return value
        if index == len(tokens) or not IDENTIFIER.fullmatch(tokens[index]):
            raise ValueError('Expected preprocessor symbol.')
        name = tokens[index]
        index += 1
        return name == 'true' or name != 'false' and name in symbols

    def equality():
        value = unary()
        while index < len(tokens) and tokens[index] in ('==', '!='):
            operator = tokens[index]
            take(operator)
            right = unary()
            value = (value == right) if operator == '==' else (value != right)
        return value

    def conjunction():
        value = equality()
        while take('&&'):
            right = equality()
            value = value and right
        return value

    def disjunction():
        value = conjunction()
        while take('||'):
            right = conjunction()
            value = value or right
        return value

    value = disjunction()
    if index != len(tokens):
        raise ValueError('Unexpected preprocessor expression token.')
    return value


def whitespace(char):
    return char in ' \t\v\f' or unicodedata.category(char) == 'Zs'


def scan_interpolation_expression(line, pos):
    """Skip a single-line interpolation expression and its quoted literals."""
    depth, pos = 1, pos + 1
    while pos < len(line) and depth:
        if line.startswith(('//', '/*', '$"', '$@"', '@$"', '"""'), pos):
            raise ValueError('Complex interpolation is unsupported.')
        if line.startswith('@"', pos):
            pos += 2
            while pos < len(line):
                if line.startswith('""', pos):
                    pos += 2
                elif line[pos] == '"':
                    pos += 1
                    break
                else:
                    pos += 1
            else:
                raise ValueError('Unterminated interpolation literal.')
        elif line[pos] in '"\'':
            quote, pos = line[pos], pos + 1
            while pos < len(line) and line[pos] != quote:
                pos += 2 if line[pos] == '\\' else 1
            if pos >= len(line):
                raise ValueError('Unterminated interpolation literal.')
            pos += 1
        else:
            depth += (line[pos] == '{') - (line[pos] == '}')
            pos += 1
    if depth:
        raise ValueError('Multiline interpolation is unsupported.')
    return pos


def scan_interpolated(line, pos):
    """Skip a single-line interpolated string, including quoted expressions."""
    while pos < len(line):
        if line.startswith(('{{', '}}'), pos):
            pos += 2
        elif line[pos] == '\\':
            pos += 2
        elif line[pos] == '"':
            return pos + 1
        elif line[pos] == '}':
            raise ValueError('Unexpected interpolation brace.')
        elif line[pos] == '{':
            pos = scan_interpolation_expression(line, pos)
        else:
            pos += 1
    raise ValueError('Unterminated interpolated literal.')


def scan_interpolated_verbatim(line, pos):
    """Return the end of a verbatim string, or carry its text state to the next line."""
    while pos < len(line):
        if line.startswith(('""', '{{', '}}'), pos):
            pos += 2
        elif line[pos] == '"':
            return pos + 1, None
        elif line[pos] == '{':
            pos = scan_interpolation_expression(line, pos)
        elif line[pos] == '}':
            raise ValueError('Unexpected interpolation brace.')
        else:
            pos += 1
    return pos, 'interpolated_verbatim'


def scan_line(line, state):
    """Track multiline comments and literals in active source."""
    pos, token = 0, False
    while pos < len(line):
        if state == 'comment':
            end = line.find('*/', pos)
            if end < 0:
                return state, token
            pos, state = end + 2, None
        elif state == 'verbatim':
            if line.startswith('""', pos):
                pos += 2
            elif line[pos] == '"':
                pos, state = pos + 1, None
            else:
                pos += 1
        elif state == 'interpolated_verbatim':
            pos, state = scan_interpolated_verbatim(line, pos)
        elif isinstance(state, tuple):
            delimiter = state[1]
            if line[pos] == '"':
                end = pos
                while end < len(line) and line[end] == '"':
                    end += 1
                if end - pos >= delimiter:
                    state = None
                pos = end
            elif line[pos] == '{':
                end = line.find('}', pos + 1)
                if end < 0 or not IDENTIFIER.fullmatch(line[pos + 1:end]):
                    raise ValueError('Complex or multiline raw interpolation is unsupported.')
                pos = end + 1
            elif line[pos] == '}':
                raise ValueError('Unexpected raw interpolation brace.')
            else:
                pos += 1
        elif isinstance(state, int):
            if line[pos] == '"':
                end = pos
                while end < len(line) and line[end] == '"':
                    end += 1
                if end - pos >= state:
                    state = None
                pos = end
            else:
                pos += 1
        elif whitespace(line[pos]):
            pos += 1
        elif line.startswith('//', pos):
            break
        elif line.startswith('/*', pos):
            pos, state = pos + 2, 'comment'
        elif line.startswith(('$@"', '@$"'), pos):
            token = True
            pos, state = scan_interpolated_verbatim(line, pos + 3)
        elif line[pos] == '$' and MULTI_DOLLAR_RAW.match(line, pos):
            raise ValueError('Multi-dollar raw literals are unsupported in configured projection.')
        elif line.startswith('$"""', pos):
            end = pos + 1
            while end < len(line) and line[end] == '"':
                end += 1
            token, state, pos = True, ('interpolated_raw', end - pos - 1), end
        elif line.startswith('@"', pos):
            token, pos, state = True, pos + 2, 'verbatim'
        elif line[pos] == '"':
            end = pos
            while end < len(line) and line[end] == '"':
                end += 1
            token = True
            if end - pos >= 3:
                pos, state = end, end - pos
            else:
                pos += 1
                while pos < len(line) and line[pos] != '"':
                    pos += 2 if line[pos] == '\\' else 1
                if pos >= len(line):
                    raise ValueError('Unterminated or multiline quoted literal.')
                pos += 1
        elif line[pos] == "'":
            token, pos = True, pos + 1
            while pos < len(line) and line[pos] != "'":
                pos += 2 if line[pos] == '\\' else 1
            if pos >= len(line):
                raise ValueError('Unterminated character literal.')
            pos += 1
        elif line[pos] == '$' and pos + 1 < len(line) and line[pos + 1] == '"':
            token, pos = True, scan_interpolated(line, pos + 2)
        else:
            # We have already seen an ordinary non-whitespace token. Until
            # the next possible comment or literal opener, no character can
            # change state or make this result false.
            token = True
            boundary = LEXICAL_BOUNDARY.search(line, pos + 1)
            pos = boundary.start() if boundary else len(line)
    return state, token


def preprocess(raw, symbols):
    """Return projected bytes and evidence. Unsupported constructs fail closed."""
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise ValueError('UTF-32 is unsupported.')
    codec = ('utf-16-le' if raw.startswith(codecs.BOM_UTF16_LE) else
             'utf-16-be' if raw.startswith(codecs.BOM_UTF16_BE) else 'utf-8')
    source = raw.decode(codec)
    if any(char in source for char in '\x85\u2028\u2029'):
        raise ValueError('Unicode line separators are unsupported.')
    symbols = set(symbols)
    if any(not IDENTIFIER.fullmatch(name) or name in ('true', 'false') for name in symbols):
        raise ValueError('Unsupported preprocessor symbol.')
    initial = sorted(symbols)
    if '#' not in source:
        return raw, {'sha256': hashlib.sha256(raw).hexdigest(), 'symbols': initial,
                     'directives': [], 'semantic': False}
    output, directives, stack = bytearray(), [], []
    active, state, seen_token, offset = True, None, False, 0
    lines = re.findall(r'[^\r\n]*(?:\r\n|\r|\n|$)', source)

    def mask(data):
        if codec == 'utf-8':
            return bytes(byte if byte in (10, 13) else 32 for byte in data)
        space = ' '.encode(codec)
        cr, lf = '\r'.encode(codec), '\n'.encode(codec)
        return b''.join(data[i:i + 2] if data[i:i + 2] in (cr, lf) else space
                        for i in range(0, len(data), 2))

    for number, line in enumerate(lines, 1):
        if not line:
            continue
        data = line.encode(codec)
        content = line.rstrip('\r\n')
        prefix = 1 if number == 1 and content.startswith('\ufeff') else 0
        while prefix < len(content) and whitespace(content[prefix]):
            prefix += 1
        directive = (prefix < len(content) and content[prefix] == '#' and
                     (not active or state is None))
        try:
            if directive:
                match = re.match(r'#\s*([A-Za-z]+)(.*)$', content[prefix:])
                if not match:
                    raise ValueError('Invalid directive.')
                name, argument = match[1], match[2].strip()
                value = argument.split('//', 1)[0].strip()
                directives.append({'name': name, 'line': number, 'start_byte': offset,
                                   'active': active})
                if name == 'if':
                    branch = condition(value, symbols)
                    stack.append([active, branch, False])
                    active = active and branch
                elif name in ('elif', 'else', 'endif'):
                    if not stack:
                        raise ValueError('Unmatched #' + name + '.')
                    parent, taken, otherwise = stack[-1]
                    if name == 'endif':
                        if value:
                            raise ValueError('Unexpected #endif argument.')
                        stack.pop()
                        active = parent
                    else:
                        if otherwise:
                            raise ValueError('Branch after #else.')
                        if name == 'else' and value:
                            raise ValueError('Unexpected #else argument.')
                        branch = condition(value, symbols) if name == 'elif' else True
                        stack[-1] = [parent, taken or branch, name == 'else']
                        active = parent and not taken and branch
                elif name in ('define', 'undef') and active:
                    if seen_token or not IDENTIFIER.fullmatch(value) or value in ('true', 'false'):
                        raise ValueError('Invalid or late #' + name + '.')
                    if name == 'define':
                        symbols.add(value)
                    else:
                        symbols.discard(value)
                elif name == 'error' and active:
                    raise ValueError('Active #error: ' + argument)
                elif name not in ('define', 'undef', 'error', 'warning', 'region', 'endregion',
                                  'line', 'pragma', 'nullable', 'r', 'load'):
                    raise ValueError('Unsupported directive: #' + name)
                elif name in ('r', 'load') and active:
                    raise ValueError('Script directives are unsupported.')
                # Preserve the initial BOM, if present.
                bom = len('\ufeff'.encode(codec)) if number == 1 and line.startswith('\ufeff') else 0
                output.extend(data[:bom] + mask(data[bom:]))
            elif active:
                scan = content[1:] if number == 1 and content.startswith('\ufeff') else content
                state, token = scan_line(scan, state)
                seen_token = seen_token or token
                output.extend(data)
            else:
                output.extend(mask(data))
        except ValueError as error:
            raise ValueError('Line ' + str(number) + ': ' + str(error)) from error
        offset += len(data)
    if stack:
        raise ValueError('Unclosed #if.')
    if state is not None:
        raise ValueError('Unterminated multiline comment or literal.')
    return bytes(output), {'sha256': hashlib.sha256(raw).hexdigest(), 'symbols': initial,
                           'directives': directives, 'semantic': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    parser.add_argument('--define', action='append', default=[])
    args = parser.parse_args()
    try:
        raw = args.file.read_bytes()
        _, result = preprocess(raw, set().union(*(symbol_names(value) for value in args.define)))
    except (OSError, UnicodeError, ValueError) as error:
        parser.exit(1, 'Preprocessing failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
