"""Opt-in, local oracle export. The C# whole-index cache is the final authority."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import subprocess


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def evidence(project, dll, evaluated, *, external=False):
    """Pin exactly the evaluated Python inputs as well as the C# cache identity."""
    root = project.parent
    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE).decode('utf-8').strip()
    # Ordinary status cannot see assume-unchanged or skip-worktree inputs.
    if any(row and (row[0].islower() or row[0] == 'S') for row in git('ls-files', '-v', '--', '.').splitlines()):
        raise ValueError('Hidden Git worktree flags prevent oracle reuse.')
    if git('status', '--porcelain', '--untracked-files=normal', '--', '.',
           ':(exclude,glob)**/analysis-out/**', ':(exclude)AGENTS.md'):
        raise ValueError('A clean source checkout is required for oracle reuse.')
    commit = git('rev-parse', 'HEAD')
    data = json.loads(evaluated)
    items = {}
    for field in ('Compile', 'ReferencePath'):
        entries = []
        for row in data['Items'].get(field, []):
            path = (root / row['Identity']).resolve()
            if not path.is_file() or (field == 'Compile' and not path.is_relative_to(root)):
                raise ValueError('Unmapped or missing evaluated compiler input.')
            if row.get('FullPath') and Path(row['FullPath']).resolve() != path:
                raise ValueError('Conflicting evaluated compiler path.')
            entries.append([str(path), digest(path), row.get('Aliases', ''), row.get('EmbedInteropTypes', '')])
        items[field] = entries
    git_cache = Path(git('rev-parse', '--path-format=absolute', '--git-path',
                         'xanylizer-cache/csharp/' + ('external-manifest.json' if external else 'manifest.json')))
    proof = {'schema': 1, 'project': str(project), 'commit': commit, 'dll': digest(dll),
             'properties': data['Properties'], 'items': items}
    if external:
        proof['external_oracle']=True
    return hashlib.sha256(canonical(proof)).hexdigest(), proof, git_cache


def verified_manifest(folder, project, proof):
    """Require a complete, exact physical oracle and compare Roslyn's fingerprint
    with the evaluated build inputs (including reference byte hashes)."""
    from csharp_index_evidence import verify_compiler_source
    manifest = folder / 'index.json'
    if manifest.is_symlink() or (folder / 'types').is_symlink() or not manifest.is_file():
        raise ValueError('Invalid oracle manifest.')
    data = json.loads(manifest.read_bytes())
    if (data.get('Format') != 2 or data.get('Engine') != 'Roslyn' or data.get('AnalysisLevel') != 'Semantic'
            or data.get('Project') != project.name or data.get('SourceRoot') != '..'
            or data.get('SourceCommit') != proof['commit'] or data.get('IsDirty') is not False
            or data.get('CompilerErrors') or data.get('WorkspaceDiagnostics')):
        raise ValueError('Oracle is not a clean semantic index at the exact source commit.')
    options = data['CSharpOptions']
    if options.get('UnmappedTrees') != 0:
        raise ValueError('Oracle has unmapped compiler trees.')
    from csharp_preprocessor import symbol_names
    if set(options['PreprocessorSymbols']) != symbol_names(proof['properties']['DefineConstants']):
        raise ValueError('Oracle/compiler symbols differ.')
    sources = {}
    for row in options['Sources']:
        relative = row['Path']
        path = (project.parent / relative).resolve()
        if not path.is_relative_to(project.parent) or path in sources:
            raise ValueError('Invalid oracle source.')
        sources[path] = row['TextSha256']
        verify_compiler_source(path, path.read_bytes(), sources)
    if set(sources) != {Path(row[0]) for row in proof['items']['Compile']}:
        raise ValueError('Oracle/evaluated sources differ.')
    inputs = ['S:' + path.relative_to(project.parent).as_posix() + ':' + sha for path, sha in sources.items()]
    references = {row[0]: row[1] for row in proof['items']['ReferencePath']}
    inputs.extend('R:' + Path(path).name + ':' + sha.upper() for path, sha in references.items())
    fingerprint = hashlib.sha256('\n'.join(sorted(inputs, key=lambda value: value.encode('utf-16-be'))).encode('utf-8')).hexdigest()
    if data['CompilationFingerprint'] != fingerprint:
        raise ValueError('Oracle/evaluated compilation fingerprints differ.')
    expected = set()
    for row in data['Types']:
        name = row[1]
        path = folder / name
        if (not isinstance(name, str) or name != 'types/' + Path(name).name or name in expected or
                path.is_symlink() or not path.is_file() or digest(path) != row[5]):
            raise ValueError('Invalid or changed oracle type shard.')
        expected.add(name)
    if expected != {path.relative_to(folder).as_posix() for path in (folder / 'types').iterdir()}:
        raise ValueError('Unexpected oracle shard inventory.')
    return data, digest(manifest)


def verified_external(folder, project, proof, data, metadata, manifest_hash):
    """Exact external sidecar, manifest, compiler key and physical reference inventory."""
    from csharp_external_oracle_evidence import verify_external_member_oracle
    path=folder/'external-member-oracle.json'
    if path.is_symlink() or not path.is_file():
        raise ValueError('External oracle sidecar missing or linked.')
    report,value=verify_external_member_oracle(folder,include_data=True)
    if (report['roslyn_manifest_sha256']!=manifest_hash or
            value['CompilerInputKey']!=metadata.get('Key') or
            value['SourceCommit']!=proof['commit'] or
            value['SourceFingerprint']!=data['SourceFingerprint']):
        raise ValueError('External oracle/compiler cache identity differs.')
    expected=Counter()
    for filename,sha,aliases,embed in proof['items']['ReferencePath']:
        if not isinstance(aliases,str) or str(embed).lower() not in ('','true','false'):
            raise ValueError('Unsupported evaluated reference metadata.')
        alias_tuple=tuple(sorted({a.strip() for a in aliases.split(',') if a.strip()} or {'global'}))
        expected[(Path(filename).name,sha,alias_tuple,str(embed).lower()=='true')]+=1
    observed=Counter()
    for row in value['ReferenceInputs']:
        ref=row.get('File')
        if (row.get('Status')!='observed_reference_file' or not isinstance(ref,dict) or
                ref.get('Kind')!='Assembly' or not isinstance(ref.get('Aliases'),list) or
                not ref['Aliases'] or any(not isinstance(a,str) or not a for a in ref['Aliases']) or
                ref['Aliases']!=sorted(set(ref['Aliases'])) or type(ref.get('EmbedInteropTypes')) is not bool):
            raise ValueError('Incomplete external oracle physical reference inventory.')
        observed[(ref.get('FileName'),ref.get('Sha256'),tuple(ref['Aliases']),ref['EmbedInteropTypes'])]+=1
    if expected!=observed:
        raise ValueError('External oracle/evaluated reference inventory differs.')
    return report['sha256']


def restore(cache, key, proof, project, output, git_cache):
    """Restore only sealed exporter-owned files. C# independently verifies
    actual compilation identity and rebuilds on any cache-key mismatch."""
    entry = cache / key
    if not entry.is_dir() or entry.is_symlink():
        return False
    created = False
    try:
        seal_path = entry / 'seal.json'
        cache_path = entry / 'csharp-cache.json'
        if seal_path.is_symlink() or cache_path.is_symlink():
            return False
        seal = json.loads(seal_path.read_text(encoding='utf-8'))
        data, manifest_hash = verified_manifest(entry, project, proof)
        expected_seal={'schema': 1, 'key': key, 'manifest': manifest_hash, 'cache': digest(cache_path)}
        metadata = json.loads(cache_path.read_text(encoding='utf-8'))
        if metadata['ManifestHash'] != manifest_hash or metadata['SourceFingerprint'] != data['SourceFingerprint']:
            return False
        if proof.get('external_oracle') is True:
            expected_seal['external_oracle']=verified_external(entry,project,proof,data,metadata,manifest_hash)
            if {p.name for p in entry.iterdir()}!={'index.json','types','csharp-cache.json','external-member-oracle.json','seal.json'}:
                return False
        if seal != expected_seal:
            return False
        if git_cache.is_symlink() or output.exists() or output.is_symlink():
            return False
        output.mkdir()
        created = True
        shutil.copy2(entry / 'index.json', output / 'index.json')
        shutil.copytree(entry / 'types', output / 'types')
        if proof.get('external_oracle') is True:
            shutil.copy2(entry/'external-member-oracle.json',output/'external-member-oracle.json')
            if digest(output/'external-member-oracle.json')!=expected_seal['external_oracle']:
                raise ValueError('External oracle bytes changed during restoration.')
        git_cache.parent.mkdir(parents=True, exist_ok=True)
        # Atomically publish only the dedicated C# cache metadata file.
        with tempfile.NamedTemporaryFile(dir=git_cache.parent, delete=False) as tmp:
            temp = Path(tmp.name)
            tmp.write(cache_path.read_bytes())
        temp.replace(git_cache)
        # External mode returns the exact already verified seal digest.
        # Normal cache callers retain the existing boolean result.
        return expected_seal.get('external_oracle',True)
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        # Only remove the output we just created; preexisting output is
        # not admitted by the verification entry point.
        if created and output.is_dir() and not output.is_symlink():
            shutil.rmtree(output)
        return False


def publish(cache, key, proof, project, output, git_cache):
    """Keep prior entries immutable. Incomplete/invalid proofs are never saved."""
    entry = cache / key
    if entry.exists() or entry.is_symlink() or git_cache.is_symlink() or not git_cache.is_file():
        return False
    data, manifest_hash = verified_manifest(output, project, proof)
    metadata = json.loads(git_cache.read_text(encoding='utf-8'))
    if metadata['ManifestHash'] != manifest_hash or metadata['SourceFingerprint'] != data['SourceFingerprint']:
        return False
    external_hash=verified_external(output,project,proof,data,metadata,manifest_hash) if proof.get('external_oracle') is True else None
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache, prefix='.oracle-') as temp:
        staged = Path(temp) / 'entry'
        staged.mkdir()
        shutil.copy2(output / 'index.json', staged / 'index.json')
        shutil.copytree(output / 'types', staged / 'types')
        shutil.copy2(git_cache, staged / 'csharp-cache.json')
        seal={'schema': 1, 'key': key, 'manifest': manifest_hash,'cache': digest(staged / 'csharp-cache.json')}
        if external_hash is not None:
            if json.loads((staged/'csharp-cache.json').read_bytes())!=metadata:
                raise ValueError('Compiler cache identity changed during publication.')
            shutil.copy2(output/'external-member-oracle.json',staged/'external-member-oracle.json')
            if digest(staged/'external-member-oracle.json')!=external_hash:
                raise ValueError('External oracle bytes changed during cache publication.')
            seal['external_oracle']=external_hash
        (staged / 'seal.json').write_bytes(canonical(seal))
        verified_manifest(staged, project, proof)
        if entry.exists() or entry.is_symlink():
            return False
        staged.rename(entry)
    return True
