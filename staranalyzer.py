"""Python entry point for Cloud and local StarAnalyzer commands."""
from pathlib import Path
import runpy
import sys

commands = {
    'deepfull': 'deepfull.py',
    'index-all': 'index_all.py',
    'query': 'query_index.py',
    'context': 'context_index.py',
    'capabilities': 'context_index.py',
    'replace': 'replace_pattern.py',
    'align': 'align.py',
    'literal': 'replace_code.py',
    'codex-audit': 'codex_audit.py',
}

if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        print('Usage: python staranalyzer.py {' + ','.join(commands) + '} [options]')
        sys.exit(0 if sys.argv[1:] in (['--help'], ['-h']) else 2)
    command = sys.argv.pop(1)
    if command == 'capabilities':
        sys.argv.insert(1, '--capabilities')
    runpy.run_path(str(Path(__file__).with_name(commands[command])), run_name='__main__')
