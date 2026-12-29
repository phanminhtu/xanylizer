"""Collect unevaluated MSBuild declarations and local assembly evidence."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path, PureWindowsPath
import struct
import xml.etree.ElementTree as ET


PROPERTIES = {'TargetFramework', 'TargetFrameworks', 'TargetFrameworkVersion', 'OutputType',
              'AssemblyName', 'RootNamespace', 'DefineConstants', 'LangVersion', 'Nullable',
              'ImplicitUsings', 'UsingMicrosoftNETSdk', 'RuntimeIdentifier', 'RuntimeIdentifiers', 'PlatformTarget',
              'AllowUnsafeBlocks', 'EnableDefaultCompileItems'}
ITEMS = {'Compile', 'Reference', 'ProjectReference', 'PackageReference', 'FrameworkReference',
         'Analyzer', 'AdditionalFiles'}
METADATA = {'HintPath', 'Version', 'Aliases', 'Private', 'ReferenceOutputAssembly',
            'Link', 'DependentUpon', 'IncludeAssets', 'ExcludeAssets', 'PrivateAssets'}
EVALUATED_PROPERTIES = PROPERTIES | {'MSBuildProjectFullPath', 'MSBuildVersion', 'Configuration',
                                     'Platform', 'TargetPath', 'OutDir'}
EVALUATED_ITEMS = ITEMS | {'ReferencePath'}
EVALUATED_METADATA = METADATA | {'Identity', 'FullPath', 'DefiningProjectFullPath', 'FusionName',
                                 'ResolvedFrom', 'NuGetPackageId', 'NuGetPackageVersion'}


def pe_info(data):
    """Read PE/CLI headers and metadata version without loading the assembly."""
    def number(fmt, offset):
        return struct.unpack_from('<' + fmt, data, offset)[0]

    try:
        if data[:2] != b'MZ':
            return {'format': 'not_pe'}
        pe = number('I', 0x3c)
        if data[pe:pe + 4] != b'PE\0\0':
            return {'format': 'invalid_pe'}
        machine, sections = number('H', pe + 4), number('H', pe + 6)
        optional_size = number('H', pe + 20)
        optional = pe + 24
        magic = number('H', optional)
        if magic not in (0x10b, 0x20b):
            return {'format': 'invalid_pe'}
        directory = optional + (96 if magic == 0x10b else 112)
        count = number('I', directory - 4)
        info = {'format': 'native_pe', 'machine': hex(machine)}
        if count <= 14:
            return info
        if directory + 15 * 8 > optional + optional_size:
            return {'format': 'invalid_pe'}
        cli_rva = number('I', directory + 14 * 8)
        if not cli_rva:
            return info

        def file_offset(rva, size):
            table = optional + optional_size
            for i in range(sections):
                row = table + i * 40
                virtual_size, virtual, raw_size, raw = struct.unpack_from('<IIII', data, row + 8)
                delta = rva - virtual
                if 0 <= delta < max(virtual_size, raw_size) and delta + size <= raw_size:
                    offset = raw + delta
                    if offset + size <= len(data):
                        return offset
            raise ValueError('Unmapped RVA')

        cli = file_offset(cli_rva, 16)
        metadata_rva, metadata_size = struct.unpack_from('<II', data, cli + 8)
        metadata = file_offset(metadata_rva, 16)
        if data[metadata:metadata + 4] != b'BSJB':
            return {'format': 'invalid_pe'}
        version_size = number('I', metadata + 12)
        if version_size > min(4096, metadata_size - 16):
            return {'format': 'invalid_pe'}
        metadata = file_offset(metadata_rva, 16 + version_size)
        version = data[metadata + 16:metadata + 16 + version_size].rstrip(b'\0').decode('ascii')
        return dict(info, format='managed_pe', metadata_version=version)
    except (ValueError, UnicodeError, struct.error, OverflowError):
        return {'format': 'invalid_pe'}


def assembly_evidence(path, root):
    root = Path(root).resolve()
    path = path.resolve()
    if not path.is_relative_to(root):
        return {'path': str(path), 'status': 'outside_root'}
    result = {'path': path.relative_to(root).as_posix()}
    if not path.is_file():
        return dict(result, status='missing')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
        size = stream.tell()
        if size:
            with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                info = pe_info(data)
        else:
            info = {'format': 'not_pe'}
    return dict(result, status='read', size=size, sha256=digest.hexdigest(), **info)


def local_path(value, base):
    if not value or any(token in value for token in ('$(', '@(', '%(', '*', '?', ';')):
        return None
    windows = PureWindowsPath(value)
    if windows.drive and not Path(value).is_absolute():
        return None
    return (base / value.replace('\\', '/')).resolve()


def msbuild_evidence(path, project):
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get('Properties'), dict) or not isinstance(data.get('Items'), dict):
        raise ValueError('Expected MSBuild Properties and Items objects.')
    properties = data['Properties']
    project_path = properties.get('MSBuildProjectFullPath')
    if not isinstance(project_path, str) or not Path(project_path).is_absolute():
        raise ValueError('MSBuildProjectFullPath must be an absolute path.')
    if Path(project_path).resolve() != project:
        raise ValueError('MSBuild evidence belongs to a different project.')
    items = {}
    for kind, rows in data['Items'].items():
        if kind not in EVALUATED_ITEMS:
            continue
        if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get('Identity'), str)
                                             for row in rows):
            raise ValueError('Invalid MSBuild items: ' + kind)
        items[kind] = [{key: value for key, value in row.items()
                        if key in EVALUATED_METADATA and isinstance(value, str)} for row in rows]
    return {'sha256': hashlib.sha256(raw).hexdigest(),
            'properties': {key: value for key, value in properties.items()
                           if key in EVALUATED_PROPERTIES and isinstance(value, str)},
            'items': items, 'has_target_results': 'TargetResults' in data,
            'freshness_verified': False}


def project_evidence(project, root=None, assemblies=(), evaluated=None):
    project = Path(project).resolve()
    root = Path(root).resolve() if root else project.parent
    if not project.is_relative_to(root):
        raise ValueError('Project is outside the evidence root.')
    document = ET.parse(project).getroot()

    def tag(node):
        return node.tag.rsplit('}', 1)[-1]

    if tag(document) != 'Project':
        raise ValueError('Expected an MSBuild Project element.')
    properties, items, imports, references = [], [], [], []
    for group in document:
        kind = tag(group)
        if kind == 'Import':
            imports.append({'project': group.get('Project'), 'condition': group.get('Condition')})
        if kind not in ('PropertyGroup', 'ItemGroup'):
            continue
        for node in group:
            name = tag(node)
            conditions = [value for value in (group.get('Condition'), node.get('Condition')) if value]
            if kind == 'PropertyGroup' and name in PROPERTIES:
                properties.append({'name': name, 'value': node.text or '', 'conditions': conditions})
            elif kind == 'ItemGroup' and name in ITEMS:
                metadata = [{'name': tag(child), 'value': child.text or '',
                             'condition': child.get('Condition')}
                            for child in node if tag(child) in METADATA]
                metadata.extend({'name': key, 'value': node.get(key), 'condition': None}
                                for key in sorted(METADATA) if node.get(key) is not None)
                item = {'kind': name, 'conditions': conditions, 'metadata': metadata}
                item.update({key: node.get(key) for key in ('Include', 'Update', 'Remove') if node.get(key) is not None})
                items.append(item)
                if name == 'Reference':
                    for hint in metadata:
                        if hint['name'] == 'HintPath':
                            path = local_path(hint['value'], project.parent)
                            references.append(assembly_evidence(path, root) if path else
                                              {'path': hint['value'], 'status': 'unevaluated'})
    for value in assemblies:
        path = local_path(str(value), project.parent)
        references.append(assembly_evidence(path, root) if path else
                          {'path': str(value), 'status': 'unevaluated'})
    result = {'project': project.relative_to(root).as_posix(), 'sdk': document.get('Sdk'),
            'evaluated': False, 'properties': properties, 'items': items, 'imports': imports,
            'assemblies': references,
            'limitations': ['Imports, conditions, globs and properties are not evaluated.',
                            'Assembly identity, dependency resolution and compiler inputs are not verified.']}
    if evaluated:
        result['msbuild_evidence'] = msbuild_evidence(evaluated, project)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--assembly', action='append', default=[])
    parser.add_argument('--evaluated', type=Path, help='MSBuild getProperty/getItem JSON from this machine')
    args = parser.parse_args()
    try:
        result = project_evidence(args.project, args.root, args.assembly, args.evaluated)
    except (OSError, ValueError, ET.ParseError) as error:
        parser.exit(1, 'Project evidence failed: ' + str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
