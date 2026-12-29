"""Run the opt-in Python C# index using MSBuild evaluation or supplied evidence."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from csharp_syntax_index import build_index
from deepfull import project_path
from project_evidence import msbuild_evidence


def index_project(project=None, evaluated=None, configuration=None, framework=None, replace=False):
    project = project_path(project)
    if project.suffix.lower() != '.csproj':
        raise ValueError('The Python C# engine requires a .csproj project.')
    if evaluated:
        if configuration or framework:
            raise ValueError('Configuration and framework must be set in the supplied MSBuild export.')
        return build_index(project, evaluated, replace)
    command = [os.environ.get('DOTNET_HOST_PATH') or 'dotnet', 'msbuild', str(project), '-nologo',
               '-getProperty:MSBuildProjectFullPath,TargetFramework,TargetFrameworks,DefineConstants,ImplicitUsings,UsingMicrosoftNETSdk',
               '-getItem:Compile']
    if configuration:
        command.append('-p:Configuration=' + configuration)
    if framework:
        command.append('-p:TargetFramework=' + framework)
    result = subprocess.run(command, cwd=project.parent, capture_output=True, text=True, encoding='utf-8-sig')
    if result.returncode:
        raise ValueError('MSBuild evaluation failed: ' + (result.stderr or result.stdout)[-4000:])
    with tempfile.TemporaryDirectory() as directory:
        export = Path(directory) / 'msbuild.json'
        export.write_text(result.stdout, encoding='utf-8')
        properties = msbuild_evidence(export, project)['properties']
        if properties.get('TargetFrameworks') and not framework:
            raise ValueError('Select a target framework with --framework for a multi-target project.')
        return build_index(project, export, replace)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', nargs='?')
    parser.add_argument('--engine', choices=['python'], required=True)
    parser.add_argument('--evaluated', type=Path)
    parser.add_argument('--configuration')
    parser.add_argument('--framework')
    parser.add_argument('--replace', action='store_true')
    args = parser.parse_args()
    try:
        path = index_project(args.project, args.evaluated, args.configuration, args.framework, args.replace)
        print(json.dumps({'index': str(path), 'engine': 'PythonTreeSitter', 'analysis_level': 'Syntax',
                          'complete': False}))
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Python index failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
