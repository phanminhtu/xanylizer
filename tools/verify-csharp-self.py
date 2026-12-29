"""Compare Python and Roslyn indexes for this repository in a clean checkout."""
from pathlib import Path
import runpy
import sys


if __name__ == '__main__':
    root = Path(__file__).resolve().parent.parent
    sys.argv.extend(['--project', str(root / 'Xanylizer.csproj')])
    runpy.run_path(str(root / 'tools/verify-csharp-project.py'), run_name='__main__')
