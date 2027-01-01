"""Opt-in read-only external member declarations from exact reference bytes.

No source V2/index edges or invocation bindings are constructed. This deliberately
supports public top-level nongeneric owners and intrinsic-only ordinary signatures.
"""
import hashlib
from pathlib import Path
import re
import struct

from csharp_assembly_types import assembly_types
from project_evidence import pe_info


OWNER = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\Z', re.ASCII)
MEMBER = re.compile(r'[A-Za-z_]\w*\Z', re.ASCII)


def _assembly_display(identity):
    text = (f'{identity["name"]}, Version={identity["version"]}, Culture={identity["culture"]}, '
            f'PublicKeyToken={identity["public_key_token"] or "null"}')
    if identity['flags'] & 0x100:
        text += ', Retargetable=Yes'
    if identity['flags'] & 0x200:
        text += ', ContentType=WindowsRuntime'
    return text


def external_member_catalog(items, project, requests):
    """Catalog exact requested groups in evaluated global-reference inputs.

    An unreadable/nonmanaged/malformed reference fails the whole operation.
    A forwarded or multiply defined owner is not attributed to any assembly.
    """
    if not isinstance(requests, dict) or not requests:
        raise ValueError('Explicit owner/member requests are required.')
    requested = {}
    for owner, members in requests.items():
        if not isinstance(owner, str) or not OWNER.fullmatch(owner) or not isinstance(members, (list, tuple, set, frozenset)):
            raise ValueError('Unsupported owner/member request.')
        if not members or any(not isinstance(name, str) or not MEMBER.fullmatch(name) for name in members):
            raise ValueError('Unsupported owner/member request.')
        requested[owner] = set(members)
    parsed, references, seen = [], [], {}
    for item in items:
        aliases = item.get('Aliases', '') or ''
        if not isinstance(aliases, str):
            raise ValueError('Invalid reference aliases.')
        alias_names = sorted({x.strip() for x in aliases.split(',') if x.strip()} or {'global'})
        if 'global' not in alias_names:
            continue
        embed = item.get('EmbedInteropTypes', '') or ''
        if str(embed).lower() not in ('', 'false', 'true'):
            raise ValueError('Invalid EmbedInteropTypes.')
        path = Path(item.get('FullPath') or item['Identity'])
        path = (Path(project).parent / path).resolve()
        metadata = tuple(alias_names), str(embed).lower() == 'true'
        if path in seen:
            if seen[path] != metadata:
                raise ValueError(f'Conflicting reference metadata for {path.name}.')
            continue
        seen[path] = metadata
        try:
            data = path.read_bytes()
            if pe_info(data)['format'] != 'managed_pe':
                raise ValueError('Expected managed CLI reference.')
            payload = assembly_types(data, identity_requests=requested)
        except (OSError, UnicodeError, struct.error, OverflowError, ValueError) as error:
            raise ValueError(f'Cannot decode reference {path.name}: {error}') from error
        identity = payload['assembly']
        reference = {'FileName': path.name, 'Sha256': hashlib.sha256(data).hexdigest(),
                     'Aliases': alias_names, 'EmbedInteropTypes': str(embed).lower() == 'true'}
        reference_info = {'DefiningReference': reference, 'AssemblyIdentity': _assembly_display(identity),
                          'ModuleMvid': identity['module_mvid']}
        parsed.append((reference_info, payload))
        references.append(reference_info)
    if not references:
        raise ValueError('No globally visible CLI references supplied.')
    result = {'Format': 'ExternalMemberCatalog/v1', 'References': sorted(references, key=lambda r: (
        r['DefiningReference']['FileName'], r['DefiningReference']['Sha256'])),
        'Members': [], 'Unresolved': []}
    for owner, names in sorted(requested.items()):
        owners = [(reference, payload['defined'][owner]) for reference, payload in parsed
                  if owner in payload['defined']]
        forwarded = any(owner in payload['forwarded'] for _, payload in parsed)
        for name in sorted(names):
            reason = ('forwarded_owner' if forwarded else 'ambiguous_owner' if len(owners) > 1 else
                      'missing_owner' if not owners else None)
            if not reason:
                reference, groups = owners[0]
                members = groups[name]
                if reference['DefiningReference']['EmbedInteropTypes']:
                    reason = 'embedded_interop_unsupported'
                elif not members:
                    reason = 'unsupported_or_missing_member_group'
            if reason:
                result['Unresolved'].append({'MetadataOwner': owner, 'MetadataName': name, 'Reason': reason})
                continue
            for member in members:
                kind = 'Method' if member['kind'] == 'method' else 'Property'
                doc = ('M:' if kind == 'Method' else 'P:') + owner + '.' + name
                if member['parameter_types']:
                    doc += '(' + ','.join(member['parameter_types']) + ')'
                row = {**reference, 'MetadataOwner': owner, 'MetadataName': name, 'Kind': kind,
                       'MetadataToken': member['metadata_token'], 'DocumentationId': doc,
                       'ReturnType': member['return_type'], 'ParameterTypes': member['parameter_types'],
                       'IsStatic': member['static'], 'Attribution': 'exact'}
                if kind == 'Method':
                    row['RequiredParameters'] = member['required_parameters']
                if kind == 'Property':
                    row.update(GetterMetadataToken=member['getter_token'], SetterMetadataToken=member['setter_token'],
                               SetterIsPublic=member['setter_public'])
                result['Members'].append(row)
    return result
