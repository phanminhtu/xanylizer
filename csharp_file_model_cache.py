"""Opt-in persistent syntax declaration model cache, not semantic reference reuse."""
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import sqlite3


def engine_fingerprint():
    digest = hashlib.sha256()
    for name in ('tree-sitter', 'tree-sitter-c-sharp'):
        digest.update((name + '=' + version(name)).encode())
    for filename in ('csharp_syntax.py', 'csharp_preprocessor.py', 'csharp_type_catalog.py', 'csharp_file_model_cache.py'):
        digest.update(filename.encode())
        digest.update((Path(__file__).resolve().parent / filename).read_bytes())
    return digest.hexdigest()


class PersistentFileModels:
    """Cache one immutable analyzed projection per file in an owned SQLite DB.

    No AST or binding results are serialized. Source and projection hashes plus
    parser/tool fingerprint gate every hit. Changes to one file invalidate only
    its syntax model; cross-file semantic binding still runs from scratch.
    """
    FORMAT = 'XanylizerPythonFileModels/1'

    def __init__(self, path, project):
        self.path = Path(path).absolute()
        self.project = str(Path(project).resolve())
        if self.path.is_symlink():
            raise ValueError('Refusing a linked model cache.')
        output = Path(project).resolve().parent / 'analysis-out' / 'python-syntax'
        if self.path.resolve().is_relative_to(output):
            raise ValueError('Keep the model cache outside the published Python index directory.')
        self.engine = engine_fingerprint()
        self.hits = self.misses = self.writes = 0
        self.connection = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = False
        try:
            with self.path.open('xb'):
                new = True
        except FileExistsError:
            pass
        con = sqlite3.connect(self.path, timeout=15)
        self.connection = con
        try:
            con.execute('PRAGMA trusted_schema=OFF')
            if new:
                con.executescript("""CREATE TABLE owner (format TEXT NOT NULL, project TEXT NOT NULL);
                    CREATE TABLE models (file TEXT PRIMARY KEY, raw_hash TEXT NOT NULL,
                    projection_hash TEXT NOT NULL, engine TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    syntax TEXT NOT NULL);""")
                con.execute('INSERT INTO owner VALUES (?,?)', (self.FORMAT, self.project))
                con.commit()
            else:
                try:
                    rows = con.execute('SELECT format,project FROM owner').fetchall()
                except sqlite3.Error as error:
                    raise ValueError('Not a recognized Xanylizer file model cache.') from error
                if rows != [(self.FORMAT, self.project)]:
                    raise ValueError('Model cache belongs to a different project or format.')
            return self
        except BaseException:
            con.close()
            if new:
                self.path.unlink(missing_ok=True)
            raise

    def __exit__(self, kind, value, trace):
        try:
            if kind is None:
                self.connection.commit()
            else:
                self.connection.rollback()
        finally:
            self.connection.close()

    @staticmethod
    def digest(raw):
        return hashlib.sha256(raw).hexdigest()

    def get(self, file, raw_hash, projected):
        row = self.connection.execute(
            'SELECT syntax,payload_hash FROM models WHERE file=? AND raw_hash=? AND projection_hash=? AND engine=?',
            (file, raw_hash, self.digest(projected), self.engine)).fetchone()
        if row and self.digest(row[0].encode('utf-8')) == row[1]:
            try:
                syntax = json.loads(row[0])
                if (isinstance(syntax, dict) and syntax.get('parse_ok') is True and
                        syntax.get('semantic') is False and isinstance(syntax.get('declarations'), list) and
                        isinstance(syntax.get('encoding'), str) and isinstance(syntax.get('opaque_regions'), list)):
                    self.hits += 1
                    return syntax
            except (ValueError, TypeError):
                pass
        self.misses += 1
        return None

    def put(self, file, raw_hash, projected, syntax):
        if not syntax['parse_ok']:
            return
        payload = json.dumps(syntax, ensure_ascii=False, separators=(',', ':'))
        self.connection.execute('INSERT OR REPLACE INTO models VALUES(?,?,?,?,?,?)',
                                (file, raw_hash, self.digest(projected), self.engine,
                                 self.digest(payload.encode('utf-8')), payload))
        self.writes += 1

    def flush(self):
        # Syntax snapshots remain safe even if later semantic binding fails:
        # every future read still requires the exact source/projection hashes.
        self.connection.commit()

    def stats(self):
        return {'mode': 'syntax_declarations_only', 'engine': self.engine,
                'hits': self.hits, 'misses': self.misses, 'writes': self.writes}
