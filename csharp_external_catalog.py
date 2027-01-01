"""Opt-in read-only external member declarations from exact reference bytes.

No source V2/index edges or invocation bindings are constructed. This deliberately
supports public top-level nongeneric owners and exact ordinary signatures,
including a static method's own nominal TypeDef in its signature.
"""
import hashlib
from pathlib import Path
import re
import struct

from csharp_assembly_types import assembly_types
from project_evidence import pe_info


OWNER = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\Z', re.ASCII)
GENERIC_OWNER = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*' + chr(96) + r'[1-8]\Z', re.ASCII)
MEMBER = re.compile(r'(?:[A-Za-z_]\w*|\.ctor)\Z', re.ASCII)


def _assembly_display(identity):
    text = (f'{identity["name"]}, Version={identity["version"]}, Culture={identity["culture"]}, '
            f'PublicKeyToken={identity["public_key_token"] or "null"}')
    if identity['flags'] & 0x100:
        text += ', Retargetable=Yes'
    if identity['flags'] & 0x200:
        text += ', ContentType=WindowsRuntime'
    return text


def _resolve_nominal_type(descriptor, declaring_reference, parsed, check_kind=True,
                          resolve_forwarders=False, alias_only=False):
    """Attribute a signature TypeDefOrRef to one exact supplied definition."""
    owner = descriptor.get('owner')
    if not owner or any(owner in payload['nominal_blocked'] for _, payload in parsed):
        return None
    definitions = [(reference, payload['nominal_types'][owner]) for reference, payload in parsed
                   if owner in payload['nominal_types']]
    if len(definitions) != 1:
        return None
    reference, info = definitions[0]
    expected_assembly = _assembly_display(descriptor['assembly'])
    if (reference['DefiningReference']['EmbedInteropTypes'] or
            descriptor['same_module'] and reference != declaring_reference):
        return None
    proof = {}
    if any(owner in payload['nominal_forwarded'] for _, payload in parsed):
        if not resolve_forwarders:
            return None
        from csharp_external_forwarders import resolve_forwarded_owner
        # The member graph normally includes only explicitly requested owners.
        # For a signature type, use the complete nominal TypeDef/export
        # evidence instead. The same exact convergence and ambiguity guards
        # apply, including every visible facade and alias scope.
        projected = [(ref, {**payload,
                           'defined': {owner: info} if owner in payload['nominal_types'] else {},
                           'forwarded': [owner] if owner in payload['nominal_forwarded'] else []})
                     for ref, payload in parsed]
        resolved, _ = resolve_forwarded_owner(projected, owner, alias_only=alias_only)
        if not resolved or resolved[0] != reference:
            return None
        proof = resolved[2]
        if (expected_assembly != reference['AssemblyIdentity'] and
                (descriptor['same_module'] or not any(
                    chain[0]['AssemblyIdentity'] == expected_assembly
                    for chain in proof['ForwardingChains']))):
            return None
    elif reference['AssemblyIdentity'] != expected_assembly:
        return None
    kind = info['kind']
    if check_kind:
        if descriptor.get('value_type') is True:
            if kind not in ('enum', 'struct') or not info.get('base'):
                return None
            # The value-type declaration itself must extend the exact
            # System.ValueType or System.Enum definition, not a similarly
            # named type from an unproved assembly.
            base = info['base']
            if base['owner'] != ('System.Enum' if kind == 'enum' else 'System.ValueType'):
                return None
            base_identity = _resolve_nominal_type(base, reference, parsed, check_kind=False,
                                                  resolve_forwarders=resolve_forwarders, alias_only=alias_only)
            if not base_identity or base_identity['TypeKind'] != 'class':
                return None
        elif descriptor.get('value_type') is not False or kind not in ('class', 'interface'):
            return None
    return {**reference, 'MetadataOwner': owner, 'MetadataToken': info['token'],
            'TypeKind': kind, 'Attribution': 'exact', **proof}


def external_member_catalog(items, project, requests, inheritance_names=(), nominal_properties=False, resolve_forwarders=False, indexers=False, qualifier_ancestry=False, generic_properties=False):
    """Catalog exact requested groups in evaluated global-reference inputs.

    An unreadable/nonmanaged/malformed reference fails the whole operation.
    A forwarded or multiply defined owner is not attributed to any assembly.
    """
    if type(generic_properties) is not bool:
        raise ValueError("Generic property mode must be explicit.")
    if type(indexers) is not bool:
        raise ValueError("Indexer mode must be explicit.")
    if type(nominal_properties) is not bool:
        raise ValueError('Nominal property mode must be explicit.')
    if type(resolve_forwarders) is not bool:
        raise ValueError("Forwarder resolution must be explicit.")
    if not isinstance(requests, dict) or not requests:
        raise ValueError('Explicit owner/member requests are required.')
    requested = {}
    for owner, members in requests.items():
        if not isinstance(owner, str) or not (OWNER.fullmatch(owner) or generic_properties and GENERIC_OWNER.fullmatch(owner)) or not isinstance(members, (list, tuple, set, frozenset)):
            raise ValueError('Unsupported owner/member request.')
        if not members or any(not isinstance(name, str) or not MEMBER.fullmatch(name) for name in members):
            raise ValueError('Unsupported owner/member request.')
        if GENERIC_OWNER.fullmatch(owner) and not set(members) <= {'Count', 'Capacity'}:
            raise ValueError('Only bounded generic Count/Capacity property groups are supported.')
        requested[owner] = set(members)
    if (not isinstance(inheritance_names, (list, tuple, set, frozenset)) or
            any(not isinstance(name, str) or not MEMBER.fullmatch(name) for name in inheritance_names) or
            not set(inheritance_names) <= set().union(*requested.values())):
        raise ValueError('Inherited name proofs require explicit requested names.')
    if type(qualifier_ancestry) is not bool:
        raise ValueError('Static qualifier ancestry mode must be explicit.')
    hierarchy_names = frozenset(inheritance_names)
    qualifier_names = frozenset(owner.rsplit('.',1)[-1] for owner in requested if OWNER.fullmatch(owner)) if qualifier_ancestry else frozenset()
    inventory_names = hierarchy_names | qualifier_names
    parsed, references, seen = [], [], {}
    alias_only = False
    for item in items:
        aliases = item.get('Aliases', '') or ''
        if not isinstance(aliases, str):
            raise ValueError('Invalid reference aliases.')
        alias_names = sorted({x.strip() for x in aliases.split(',') if x.strip()} or {'global'})
        if 'global' not in alias_names:
            alias_only = True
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
            payload = assembly_types(data, identity_requests=requested, identity_hierarchy_names=inventory_names,
                                     identity_nominal_properties=nominal_properties, identity_forwarders=resolve_forwarders, identity_indexers=indexers,
                                     identity_qualifier_forwarders=qualifier_ancestry, identity_generic_properties=generic_properties)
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
        forwarding_proof = None
        reason = ('forwarded_owner' if forwarded else 'ambiguous_owner' if len(owners) > 1 else
                  'missing_owner' if not owners else None)
        if forwarded and resolve_forwarders:
            from csharp_external_forwarders import resolve_forwarded_owner
            resolved, reason = resolve_forwarded_owner(parsed, owner, alias_only=alias_only)
            if resolved:
                reference, groups, forwarding_proof = resolved
        elif not reason:
            reference, groups = owners[0]
        for name in sorted(names):
            member_reason = reason
            if not member_reason:
                members = groups[name]
                if reference['DefiningReference']['EmbedInteropTypes']:
                    member_reason = 'embedded_interop_unsupported'
                elif not members:
                    member_reason = 'unsupported_or_missing_member_group'
            if member_reason:
                result['Unresolved'].append({'MetadataOwner': owner, 'MetadataName': name, 'Reason': member_reason})
                continue
            group_rows = []
            group_failed = False
            for member in members:
                kind = 'Method' if member['kind'] == 'method' else 'Property'
                doc = ('M:' if kind == 'Method' else 'P:') + owner + ('.#ctor' if name == '.ctor' else '.' + name)
                if member['parameter_types']:
                    doc += '(' + ','.join(member['parameter_types']) + ')'
                row = {**reference, 'MetadataOwner': owner, 'MetadataName': name, 'Kind': kind,
                       'MetadataToken': member['metadata_token'], 'DocumentationId': doc,
                       'ReturnType': member['return_type'], 'ParameterTypes': member['parameter_types'],
                       'IsStatic': member['static'], 'Attribution': 'exact'}
                if kind == 'Method':
                    row['RequiredParameters'] = member['required_parameters']
                    if 'self_type_token' in member:
                        row.update(SelfTypeToken=member['self_type_token'], SelfTypeKind=member['self_type_kind'])
                    if member.get('constructor'):
                        row.update(Constructor=True, NominalParameters=member['nominal_parameters'])
                if forwarding_proof is not None:
                    row.update(forwarding_proof)
                if kind == 'Property':
                    row.update(GetterMetadataToken=member['getter_token'], SetterMetadataToken=member['setter_token'],
                               SetterIsPublic=member['setter_public'])
                    if 'generic_owner_arity' in member:
                        row.update(GenericOwnerArity=member['generic_owner_arity'], DeclaringTypeToken=member['declaring_type_token'])
                    if member.get('indexer'):
                        row.update(Indexer=True, RequiredParameters=True, NominalParameters=member['nominal_parameters'])
                    if 'nominal_return' in member:
                        return_identity = _resolve_nominal_type(member['nominal_return'], reference, parsed,
                                                                resolve_forwarders=resolve_forwarders, alias_only=alias_only)
                        if return_identity is None:
                            result['Unresolved'].append({'MetadataOwner': owner, 'MetadataName': name,
                                                         'Reason': 'unproved_nominal_type_definition'})
                            group_failed = True
                            break
                        row['ReturnTypeIdentity'] = return_identity
                group_rows.append(row)
            if not group_failed:
                result['Members'].extend(group_rows)
    if nominal_properties:
        result['NominalProperties'] = True
    if indexers:
        result['Indexers'] = True
    if generic_properties:
        result['GenericProperties'] = True
    if hierarchy_names:
        from csharp_external_inherited import make_hierarchy
        result['Hierarchy'] = make_hierarchy(parsed, hierarchy_names)
    if qualifier_names:
        from csharp_external_inherited import make_qualifier_hierarchy
        result['QualifierHierarchy'] = make_qualifier_hierarchy(parsed, qualifier_names,
                                      resolve_forwarders=resolve_forwarders, alias_only=alias_only)
    return result
