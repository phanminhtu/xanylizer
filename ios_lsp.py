"""Optional LSP enrichment for the existing iOS index. No third-party client dependency."""
import json
import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit


class LanguageServer:
    def __init__(self, command, root, timeout=15):
        self.timeout = timeout
        self.messages = queue.Queue()
        self.next_id = 0
        self.root = root.as_uri()
        self.process = subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            stream = self.process.stdout
            while True:
                headers = {}
                while True:
                    line = stream.readline()
                    if not line:
                        raise EOFError('language server exited')
                    if not line.strip():
                        break
                    key, value = line.decode('ascii').split(':', 1)
                    headers[key.lower()] = value.strip()
                size = int(headers['content-length'])
                if size < 0 or size > 64 * 1024 * 1024:
                    raise ValueError('invalid LSP message size')
                body = stream.read(size)
                if len(body) != size:
                    raise EOFError('incomplete LSP response')
                self.messages.put(json.loads(body))
        except Exception as exc:
            self.messages.put(exc)

    def send(self, message):
        body = json.dumps(dict(jsonrpc='2.0', **message), ensure_ascii=False).encode('utf-8')
        self.process.stdin.write(f'Content-Length: {len(body)}\r\n\r\n'.encode('ascii') + body)
        self.process.stdin.flush()

    def notify(self, method, params):
        self.send(dict(method=method, params=params))

    def request(self, method, params):
        self.next_id += 1
        request_id = self.next_id
        self.send(dict(id=request_id, method=method, params=params))
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(method)
            try:
                message = self.messages.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError(method) from None
            if isinstance(message, Exception):
                raise message
            if 'method' in message:
                if 'id' in message:
                    method_name = message['method']
                    if method_name == 'workspace/configuration':
                        result = [None for _ in message.get('params', {}).get('items', [])]
                    elif method_name == 'workspace/workspaceFolders':
                        result = [dict(uri=self.root, name='workspace')]
                    elif method_name in ('client/registerCapability', 'client/unregisterCapability', 'window/workDoneProgress/create'):
                        result = None
                    else:
                        self.send(dict(id=message['id'], error=dict(code=-32601, message='Method not supported')))
                        continue
                    self.send(dict(id=message['id'], result=result))
                continue
            if message.get('id') != request_id:
                continue
            if 'error' in message:
                raise RuntimeError(str(message['error']))
            return message.get('result')

    def initialize(self):
        result = self.request('initialize', dict(processId=os.getpid(), rootUri=self.root,
                              workspaceFolders=[dict(uri=self.root, name='workspace')],
                              capabilities=dict(general=dict(positionEncodings=['utf-16']),
                                                textDocument=dict(definition=dict(linkSupport=True)))))
        encoding = result.get('capabilities', {}).get('positionEncoding', 'utf-16')
        if encoding != 'utf-16':
            raise RuntimeError('unsupported position encoding: ' + encoding)
        self.notify('initialized', {})

    def close(self):
        # Terminate even when a request timed out.
        try:
            self.request('shutdown', None)
            self.notify('exit', None)
            self.process.wait(timeout=2)
        except Exception:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdin.close()
            self.process.stdout.close()


def uri_key(uri):
    parsed = urlsplit(uri)
    if parsed.scheme != 'file':
        return None
    path = unquote(parsed.path)
    if os.name == 'nt' and len(path) > 2 and path[0] == '/' and path[2] == ':':
        path = path[1:]
    if parsed.netloc and parsed.netloc != 'localhost':
        path = '//' + parsed.netloc + path
    return os.path.normcase(str(Path(path).resolve()))


def definition_target(result, declaration_map):
    if isinstance(result, dict):
        result = [result]
    targets = set()
    for item in result or ():
        uri = item.get('targetUri') or item.get('uri')
        span = item.get('targetSelectionRange') or item.get('range')
        if not uri or not span:
            return None
        position = span['start']
        key = (uri_key(uri), position['line'] + 1, position['character'] + 1)
        ids = declaration_map.get(key, ())
        if len(ids) != 1:
            return None
        targets.update(ids)
    return next(iter(targets)) if len(targets) == 1 else None


def enrich(root, data):
    """Confirm existing candidate sites via LSP definition; never infer a compiler binding."""
    if os.environ.get('STARANALYZER_LSP', 'auto').lower() in ('off', '0', 'false'):
        return data
    files = data['Files']
    symbols = data['Symbols']
    paths = [(root / name).resolve() for name in files]
    declarations = {}
    by_name = {}
    for sid, symbol in enumerate(symbols):
        by_name.setdefault(symbol['Name'], set()).add(sid)
        for fid, line, column in symbol['Declarations']:
            key = (os.path.normcase(str(paths[fid])), line, column)
            declarations.setdefault(key, set()).add(sid)
    # Candidate sites already have stable UTF-16 coordinates.
    refs = {(r[1], r[2], r[3]): r for r in data['References']}
    unresolved = {(r['File'], r['Line'], r['Column']): r for r in data['Unresolved']}
    sites = sorted(set(refs) | set(unresolved))
    budget = max(0, int(os.environ.get('STARANALYZER_LSP_MAX_REQUESTS', '1000')))
    timeout = max(1, int(os.environ.get('STARANALYZER_LSP_TIMEOUT', '15')))
    confirmed = 0
    engines = []
    for engine, executable, suffixes in [('SourceKit-LSP', 'sourcekit-lsp', {'.swift'}),
                                         ('Clangd', 'clangd', {'.m', '.h', '.mm', '.c', '.cpp'})]:
        exe = shutil.which(executable)
        if not exe:
            continue
        # Avoid claiming clangd binding against guessed compiler arguments.
        if executable == 'clangd' and not any((root / name).is_file() for name in ('compile_commands.json', 'compile_flags.txt')):
            data['Diagnostics'].append('LSP Clangd skipped: no compile_commands.json or compile_flags.txt at project root')
            continue
        selected = [key for key in sites if paths[key[0]].suffix in suffixes]
        if not selected or budget <= 0:
            continue
        server = None
        try:
            server = LanguageServer([exe], root, timeout)
            server.initialize()
            engines.append(engine)
            opened = set()
            for key in selected:
                if budget <= 0:
                    break
                fid, line, col = key
                path = paths[fid]
                uri = path.as_uri()
                if fid not in opened:
                    language = {'.swift': 'swift', '.m': 'objective-c', '.mm': 'objective-cpp',
                                '.h': 'objective-c', '.c': 'c', '.cpp': 'cpp'}[path.suffix]
                    server.notify('textDocument/didOpen', dict(textDocument=dict(uri=uri, languageId=language,
                                  version=1, text=path.read_text(encoding='utf-8-sig'))))
                    opened.add(fid)
                budget -= 1
                result = server.request('textDocument/definition', dict(textDocument=dict(uri=uri),
                                        position=dict(line=line-1, character=col-1)))
                target = definition_target(result, declarations)
                if target is None:
                    continue
                old = refs.get(key)
                # Existing syntax edges preserve caller identity; unresolved sites
                # have no reliable owner, so use the schema's unknown owner (-1).
                owner = old[4] if old else -1
                # Definition does not establish invocation/read/write roles.
                refs[key] = [target, fid, line, col, owner, 7]
                unresolved.pop(key, None)
                confirmed += 1
        except (OSError, RuntimeError, TimeoutError, EOFError, ValueError) as exc:
            data['Diagnostics'].append(f'LSP {engine}: {exc}')
        finally:
            if server:
                server.close()
    data['References'] = list(refs.values())
    data['Unresolved'] = list(unresolved.values())
    if confirmed:
        data['Engine'] = 'Tree-sitter + ' + ' + '.join(engines)
        data['AnalysisLevel'] = 'Hybrid'
    data['Diagnostics'].append(f'LSP definition-confirmed sites: {confirmed}; remaining request budget: {budget}') if engines else None
    return data
