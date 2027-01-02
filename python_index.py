"""Run the opt-in Python C# index using MSBuild evaluation or supplied evidence."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from csharp_syntax_index import build_index
from deepfull import project_path


def evaluate_project(project, configuration=None, framework=None, compiler_inputs=False, env=None):
    """Evaluate MSBuild, optionally building to include generated compiler inputs."""
    environment = os.environ if env is None else env
    msbuild = environment.get('XANYLIZER_MSBUILD')
    host = [msbuild] if msbuild else [environment.get('DOTNET_HOST_PATH') or 'dotnet', 'msbuild']
    command = [*host, str(project), '-nologo',
               '-verbosity:quiet',
               '-getProperty:MSBuildProjectFullPath,TargetFramework,TargetFrameworks,DefineConstants,ImplicitUsings,UsingMicrosoftNETSdk',
               '-getItem:Compile,ReferencePath']
    if configuration:
        command.append('-p:Configuration=' + configuration)
    if framework:
        command.append('-p:TargetFramework=' + framework)
    def evaluate():
        result = subprocess.run(command.copy(), cwd=project.parent, env=env, capture_output=True, text=True, encoding='utf-8-sig')
        if result.returncode:
            raise ValueError('MSBuild evaluation failed: ' + (result.stderr or result.stdout)[-4000:])
        # MSBuild can print warnings before its JSON result when a target runs.
        for match in reversed(list(re.finditer(r'^\s*\{', result.stdout, re.MULTILINE))):
            try:
                data = json.loads(result.stdout[match.start():])
            except json.JSONDecodeError:
                continue
            if 'Properties' in data and 'Items' in data:
                return data
        raise ValueError('MSBuild did not return property and item evidence.')

    data = evaluate()
    if data['Properties'].get('TargetFrameworks') and not framework:
        raise ValueError('Select a target framework with --framework for a multi-target project.')
    if compiler_inputs:
        command.append('-target:Build')
        data = evaluate()
    return json.dumps(data, ensure_ascii=False)


def index_project(project=None, evaluated=None, configuration=None, framework=None, replace=False, compiler_inputs=False, model_cache=None, request_hints=None, evaluated_seal=None):
    project = project_path(project)
    if project.suffix.lower() != '.csproj':
        raise ValueError('The Python C# engine requires a .csproj project.')
    if evaluated:
        if configuration or framework or compiler_inputs:
            raise ValueError('Configuration and framework must be set in the supplied MSBuild export.')
        guard=None
        if evaluated_seal is not None:
            from csharp_evaluated_seal import EvaluatedSeal
            guard=EvaluatedSeal(project,evaluated,evaluated_seal)
        return build_index(project, evaluated, replace, model_cache,request_hints=request_hints,evaluated_guard=guard)
    if evaluated_seal is not None:
        raise ValueError('Evaluated seal reuse requires the original --evaluated export.')
    if request_hints is not None:
        raise ValueError('Receiver request hints require a reusable --evaluated export.')
    evidence = evaluate_project(project, configuration, framework, compiler_inputs)
    with tempfile.TemporaryDirectory() as directory:
        export = Path(directory) / 'msbuild.json'
        export.write_text(evidence, encoding='utf-8')
        return build_index(project, export, replace, model_cache)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', nargs='?')
    parser.add_argument('--engine', choices=['python'], required=True)
    parser.add_argument('--evaluated', type=Path)
    parser.add_argument('--configuration')
    parser.add_argument('--framework')
    parser.add_argument('--compiler-inputs', action='store_true',
                        help='Build the project before indexing to include generated Compile items and constants')
    parser.add_argument('--replace', action='store_true')
    parser.add_argument('--model-cache', type=Path, help='Persistent syntax declaration and CLR metadata cache')
    parser.add_argument('--receiver-hints', type=Path,help='Advisory external receiver groups in a new sidecar; requires --evaluated')
    parser.add_argument('--evaluated-seal',type=Path,help='Reuse a verified explicit static graph, without MSBuild or fresh compiler claim')
    args = parser.parse_args()
    try:
        hints={} if args.receiver_hints is not None else None
        if hints is not None:
            sidecar=args.receiver_hints
            output=project_path(args.project).parent/'analysis-out'/'python-syntax'
            if (sidecar.exists() or sidecar.is_symlink() or sidecar.parent.is_symlink() or not sidecar.parent.is_dir() or
                    sidecar.resolve().is_relative_to(output)):
                raise ValueError('Receiver hints must be a new file outside the V2 directory.')
        path = index_project(args.project, args.evaluated, args.configuration, args.framework, args.replace,
                             args.compiler_inputs, args.model_cache,request_hints=hints,evaluated_seal=args.evaluated_seal)
        result = {'index': str(path), 'engine': 'PythonTreeSitter', 'analysis_level': 'Syntax', 'complete': False}
        if args.evaluated_seal is not None:
            result['evaluated_graph_reuse']=json.loads(path.read_bytes())['EvaluatedGraphReuse']
        if hints is not None:
            with sidecar.open('x',encoding='utf-8') as stream:
                json.dump(hints,stream,sort_keys=True,separators=(',',':'))
                stream.write('\n')
            result['receiver_hints']=str(sidecar.resolve())
        if args.model_cache:
            manifest = json.loads(path.read_text(encoding='utf-8'))
            result['model_cache'] = manifest['PythonFileModelCache']
            if 'PythonAssemblyMetadataCache' in manifest:
                result['metadata_cache'] = manifest['PythonAssemblyMetadataCache']
        print(json.dumps(result))
    except (ImportError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Python index failed: ' + str(error) + '\n')


if __name__ == '__main__':
    main()
