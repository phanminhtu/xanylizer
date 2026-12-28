"""Shared checks for source evidence used with a semantic Roslyn index."""
import codecs
import hashlib
from pathlib import Path
import subprocess


def semantic_index_root(index):
    if (index.data.get('Format') != 2 or index.data.get('Engine') != 'Roslyn' or
            index.data.get('AnalysisLevel') != 'Semantic' or not index.query('status')['fresh']):
        raise ValueError('A fresh semantic Roslyn index is required.')
    return (index.path.parent / index.data.get('SourceRoot', '..')).resolve()


def verify_tracked_source(root, file, raw):
    """Check the source against the indexed Git tree even with assume-unchanged set."""
    def git(*args, data=None):
        return subprocess.run(['git', '-C', str(root), '--literal-pathspecs', *args], input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout

    try:
        tracked = git('ls-files', '-z', '--full-name', '--error-unmatch', '--', file).decode().split('\0')
        if len(tracked) != 2 or tracked[1]:
            raise ValueError('Expected one tracked source file.')
        expected = git('rev-parse', 'HEAD:' + tracked[0]).strip()
        actual = git('hash-object', '--path=' + file, '--stdin', data=raw).strip()
    except (OSError, subprocess.CalledProcessError) as error:
        raise ValueError('Source must be tracked in the index source tree.') from error
    if expected != actual:
        raise ValueError('Source differs from the indexed Git tree.')


def compiler_evidence(index_path, project):
    """Read uniform C# parse options and source hashes from a fresh index."""
    from query_index import Index

    index = Index(index_path)
    root = semantic_index_root(index)
    project = Path(project).resolve()
    if root != project.parent or index.data.get('Project') != project.name:
        raise ValueError('Compiler index belongs to a different project: ' +
                         str(root / (index.data.get('Project') or '<unknown>')) + ' != ' + str(project))
    options = index.data.get('CSharpOptions')
    if (not isinstance(options, dict) or not isinstance(options.get('PreprocessorSymbols'), list) or
            any(not isinstance(name, str) for name in options['PreprocessorSymbols'])):
        raise ValueError('Index lacks uniform C# compiler options. Rebuild the index.')
    if not isinstance(options.get('Sources'), list):
        raise ValueError('Index lacks C# source hashes. Rebuild the index.')
    sources = {}
    for source in options['Sources']:
        if not isinstance(source, dict) or not isinstance(source.get('Path'), str) or not isinstance(source.get('TextSha256'), str):
            raise ValueError('Invalid indexed source evidence.')
        path = (root / source['Path']).resolve()
        if not path.is_relative_to(root) or path in sources:
            raise ValueError('Invalid or duplicate indexed source path.')
        sources[path] = source['TextSha256']
    return options, sources, index.data.get('CompilationFingerprint')


def verify_compiler_source(path, raw, sources):
    if path not in sources:
        raise ValueError('Source is absent from the compiler index.')
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise ValueError('UTF-32 is unsupported.')
    codec = 'utf-16' if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else 'utf-8-sig'
    digest = hashlib.sha256(raw.decode(codec).encode('utf-8')).hexdigest()
    if digest != sources[path]:
        raise ValueError('Source differs from the compiler index.')
