"""Python entry point for Cloud and local Xanylizer commands."""
from pathlib import Path
import runpy
import subprocess
import sys

from context_index import capabilities, context
from index_all import discover, discover_files
from query_index import Index, query_index


def discover_projects(root='.', excluded=()):
    """Discover supported project files using the existing batch index rules."""
    root = Path(root).resolve()
    if not root.is_dir():
        raise ValueError('Directory not found: ' + str(root))
    projects, errors = discover(root, excluded)
    return {'root': str(root), 'projects': [str(path) for path in projects], 'errors': errors}


def project_info(project=None, index=None):
    """Locate an existing project index without invoking a compiler."""
    from deepfull import project_path

    path = project_path(project)
    batch = path.parent / 'analysis-out' / 'projects' / path.name / 'index.json'
    regular = path.parent / 'analysis-out' / 'index.json'
    selected = Path(index).resolve() if index else batch if batch.is_file() else regular
    if selected.is_file():
        session = Index(selected)
        if session.data.get('Project') not in (None, path.name):
            raise ValueError('Index belongs to a different project: ' + str(selected))
        status = session.query('status')
    else:
        status = query_index(selected, 'status')
    return {'project': str(path), 'index': str(selected), 'status': status}


commands = {
    'index': 'python_index.py',
    'syntax-index': 'csharp_syntax_index.py',
    'preprocess': 'csharp_preprocessor.py',
    'designer-move-python': 'csharp_designer_move.py',
    'designer-scan': 'csharp_designer_scan.py',
    'safe-cast-preview': 'csharp_safe_cast_preview.py',
    'safe-cast-apply-python': 'csharp_safe_cast_apply.py',
    'named-preview': 'csharp_named_preview.py',
    'named-apply-python': 'csharp_named_apply.py',
    'parameter-refs': 'csharp_parameter_refs.py',
    'method-candidates': 'csharp_method_candidates.py',
    'type-uses': 'csharp_type_uses.py',
    'type-catalog': 'csharp_type_catalog.py',
    'project-evidence': 'project_evidence.py',
    'evaluated-seal': 'csharp_evaluated_seal.py',
    'syntax': 'csharp_syntax.py',
    'files': None,
    'projects': None,
    'project-info': None,
    'deepfull': 'deepfull.py',
    'index-all': 'index_all.py',
    'query': 'query_index.py',
    'findusage': 'query_index.py',
    'findusage-batch': 'query_index.py',
    'external-index': 'tools/index-external-usage.py',
    'external-plan': 'tools/plan-external-members.py',
    'external-findusage': 'tools/query-external-usage.py',
    'structural-query': 'csharp_structural_index.py',
    'candidate-build': 'csharp_candidate_index.py',
    'candidate-query': 'csharp_candidate_index.py',
    'context': 'context_index.py',
    'capabilities': 'context_index.py',
    'replace': 'replace_pattern.py',
    'align': 'align.py',
    'literal': 'replace_code.py',
    'codex-audit': 'codex_audit.py',
}

if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] not in commands:
        print('Usage: python xanylizer.py {' + ','.join(commands) + '} [options]')
        sys.exit(0 if sys.argv[1:] in (['--help'], ['-h']) else 2)
    command = sys.argv.pop(1)
    if command == 'files':
        import argparse
        import json

        parser = argparse.ArgumentParser(description='Discover source candidates without a compiler.')
        parser.add_argument('root', nargs='?', default='.')
        parser.add_argument('--suffix', action='append', default=[])
        parser.add_argument('--limit', type=int, default=100)
        parser.add_argument('--offset', type=int, default=0)
        args = parser.parse_args()
        if min(args.limit, args.offset) < 0:
            parser.error('Limit and offset must be non-negative.')
        try:
            result = discover_files(args.root, args.suffix)
        except (OSError, ValueError) as error:
            parser.exit(1, 'File discovery failed: ' + str(error) + '\n')
        result['total'] = len(result['files'])
        result['offset'] = args.offset
        result['files'] = (result['files'][args.offset:args.offset + args.limit] if args.limit else
                           result['files'][args.offset:])
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        sys.exit(int(bool(result['errors'])))
    if command == 'projects':
        import argparse
        import json

        parser = argparse.ArgumentParser(description='Discover projects without invoking a compiler.')
        parser.add_argument('root', nargs='?', default='.')
        parser.add_argument('--exclude', action='append', default=[])
        args = parser.parse_args()
        try:
            result = discover_projects(args.root, args.exclude)
            print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        except (OSError, ValueError) as error:
            parser.exit(1, 'Project discovery failed: ' + str(error) + '\n')
        sys.exit(int(bool(result['errors'])))
    if command == 'project-info':
        import argparse
        import json

        parser = argparse.ArgumentParser(description='Locate and inspect an existing project index.')
        parser.add_argument('project', nargs='?')
        parser.add_argument('--index', help='Explicit index path')
        args = parser.parse_args()
        try:
            print(json.dumps(project_info(args.project, args.index), ensure_ascii=False, separators=(',', ':')))
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            parser.exit(1, 'Project info failed: ' + str(error) + '\n')
        sys.exit(0)
    if command == 'capabilities':
        sys.argv.insert(1, '--capabilities')
    if command in ('findusage', 'findusage-batch'):
        sys.argv.insert(1, command)
    if command in ('candidate-build', 'candidate-query'):
        sys.argv.insert(1, command.removeprefix('candidate-'))
    runpy.run_path(str(Path(__file__).parent / commands[command]), run_name='__main__')
