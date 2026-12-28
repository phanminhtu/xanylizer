"""Shared checks for source evidence used with a semantic Roslyn index."""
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
