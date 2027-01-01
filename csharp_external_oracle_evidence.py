"""Independent external member oracle snapshot validation."""
from collections import Counter
import hashlib
import json
import re
from pathlib import Path


def verify_external_member_oracle(output, *, include_data=False):
    """Check the opt-in Roslyn sidecar belongs to this exact published index."""
    output = Path(output)
    manifest_raw = (output / 'index.json').read_bytes()
    manifest = json.loads(manifest_raw)
    path = output / 'external-member-oracle.json'
    raw = path.read_bytes()
    data = json.loads(raw)
    manifest_digest = hashlib.sha256(manifest_raw).hexdigest()
    if (data.get('Schema') != 1 or data.get('RoslynManifestSha256') != manifest_digest or
            manifest.get('Engine') != 'Roslyn' or manifest.get('AnalysisLevel') != 'Semantic' or
            manifest.get('IsDirty') or manifest.get('CompilerErrors') or manifest.get('WorkspaceDiagnostics') or
            any(not manifest.get(key) or data.get(key) != manifest[key]
                for key in ('Project', 'SourceCommit', 'SourceFingerprint', 'CompilationFingerprint')) or
            not isinstance(data.get('CompilerInputKey'), str) or
            not re.fullmatch(r'[0-9a-fA-F]{64}', data['CompilerInputKey'])):
        raise ValueError('External member oracle does not match the clean Roslyn index.')
    targets, positions, references = (data.get(key) for key in ('Targets', 'Positions', 'ReferenceInputs'))
    if not all(isinstance(value, list) for value in (targets, positions, references)):
        raise ValueError('Malformed external member oracle.')
    exact_status = {'exact_definition_reference', 'exact_definition_reference_with_forwarders'}
    unknown_status = {'unknown_metadata_token_or_module', 'forwarded_definition_reference_missing',
                      'definition_reference_missing', 'ambiguous_reference_attribution',
                      'unknown_or_mismatched_reference_module'}
    if any(not isinstance(r, dict) or r.get('Status') not in
           ('unknown_assembly_symbol', 'unattributed_reference_file', 'observed_reference_file') or
           r.get('File') is not None and not isinstance(r['File'], dict) for r in references):
        raise ValueError('Malformed external reference input inventory.')
    inventory = {(r.get('AssemblyIdentity'), json.dumps(r.get('File'), sort_keys=True))
                 for r in references if r.get('File') is not None}
    identities, attribution = set(), Counter()
    for target in targets:
        if not isinstance(target, dict):
            raise ValueError('Malformed external member target.')
        status = target.get('Attribution')
        kind = target.get('Kind')
        if (status not in exact_status | unknown_status or kind not in ('Method', 'Property') or
                any(not isinstance(target.get(key), str) or not target[key]
                    for key in ('AssemblyIdentity', 'MetadataOwner', 'MetadataName'))):
            raise ValueError('Malformed external member target.')
        attribution[status] += 1
        if status in exact_status:
            reference = target.get('DefiningReference')
            token, mvid = target.get('MetadataToken'), target.get('ModuleMvid')
            digest = reference.get('Sha256') if isinstance(reference, dict) else None
            if (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest) or
                    type(token) is not int or token >> 24 != (6 if kind == 'Method' else 23) or not token & 0xffffff or
                    not isinstance(mvid, str) or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', mvid) or
                    reference.get('ModuleMvid') != mvid or
                    (target['AssemblyIdentity'], json.dumps(reference, sort_keys=True)) not in inventory):
                raise ValueError('External member exact identity has no verified reference evidence.')
            identity = (digest, mvid, token, kind, target['MetadataOwner'])
            if identity in identities:
                raise ValueError('Duplicate exact external member identity.')
            identities.add(identity)
        elif target.get('DefiningReference') is not None:
            raise ValueError('Unattributed external member has a defining reference.')
    options = manifest.get('CSharpOptions') or {}
    source_paths = {row['Path'].replace('\\', '/') for row in options.get('Sources', ())}
    seen, coordinates = set(), set()
    for position in positions:
        if not isinstance(position, dict):
            raise ValueError('Malformed external member position.')
        file, line, column, operation, target = (position.get(key) for key in
                                                ('File', 'Line', 'Column', 'Operation', 'TargetId'))
        if (not isinstance(file, str) or file not in source_paths or type(line) is not int or line <= 0 or
                type(column) is not int or column <= 0 or operation not in manifest.get('Kinds', ()) or
                type(target) is not int or not 0 <= target < len(targets)):
            raise ValueError('External member position is outside the compiler/index snapshot.')
        coordinate = file, line, column, operation
        key = (*coordinate, target)
        if key in seen:
            raise ValueError('Duplicate external member position-target.')
        seen.add(key)
        coordinates.add(coordinate)
    summary={'verified_snapshot': True, 'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(),
            'roslyn_manifest_sha256': manifest_digest, 'targets': len(targets), 'exact_identity_targets': len(identities),
            'position_targets': len(seen), 'distinct_positions': len(coordinates),
            'positions_by_operation': dict(Counter(key[3] for key in coordinates)),
            'reference_inputs': len(references), 'attributions': dict(attribution),
            'scope': 'Roslyn external identity evidence only; not Python external reference recall.'}

    return (summary,data) if include_data else summary
