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
NESTED_OWNER = re.compile(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\+[A-Za-z_]\w*)+\Z', re.ASCII)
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


def _exact_nested_definition(owner, reference, parsed, alias_only):
    """One public nongeneric nested class and all of its exact parents."""
    if alias_only or not NESTED_OWNER.fullmatch(owner) or reference['DefiningReference']['Aliases'] != ['global']:
        return None
    if sum(ref['AssemblyIdentity'] == reference['AssemblyIdentity'] for ref, _ in parsed) != 1:
        return None
    parts = owner.split('+')
    tokens = []
    for i in range(1, len(parts)+1):
        name = '+'.join(parts[:i])
        if any(name in payload['nominal_forwarded'] or name in payload['nominal_blocked']
               for _, payload in parsed):
            return None
        matches = [(ref, payload['nominal_types'][name]) for ref, payload in parsed
                   if name in payload['nominal_types']]
        if len(matches) != 1 or matches[0][0] != reference:
            return None
        info = matches[0][1]
        if info['kind'] != 'class' or info.get('enclosing_tokens', []) != tokens:
            return None
        tokens.append(info['token'])
    if len(set(tokens)) != len(tokens):
        return None
    return {'DeclaringNestedTypeToken': tokens[-1], 'EnclosingTypeTokens': tokens[:-1]}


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
    if NESTED_OWNER.fullmatch(owner):
        nested = _exact_nested_definition(owner, reference, parsed, alias_only)
        if (not nested or expected_assembly != reference['AssemblyIdentity'] or
                descriptor.get('value_type') is not False or
                descriptor['same_module'] and (
                    descriptor.get('nested_token') != nested['DeclaringNestedTypeToken'] or
                    descriptor.get('enclosing_tokens') != nested['EnclosingTypeTokens'])):
            return None
        return {**reference, 'MetadataOwner': owner, 'MetadataToken': nested['DeclaringNestedTypeToken'],
                'EnclosingTypeTokens': nested['EnclosingTypeTokens'], 'TypeKind': 'class', 'Attribution': 'exact'}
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


def external_member_catalog(items, project, requests, inheritance_names=(), nominal_properties=False, resolve_forwarders=False, indexers=False, qualifier_ancestry=False, generic_properties=False, generic_methods=False, linq_extensions=False, nested_methods=False, generic_indexers=False, constructor_arity=False, attribute_constructors=False,constructor_enums=()):
    """Catalog exact requested groups in evaluated global-reference inputs.

    An unreadable/nonmanaged/malformed reference fails the whole operation.
    A forwarded or multiply defined owner is not attributed to any assembly.
    """
    if type(nested_methods) is not bool or nested_methods and not nominal_properties:
        raise ValueError("Nested methods require explicit nominal property and nested method modes.")
    if type(generic_indexers) is not bool:
        raise ValueError("Generic indexer mode must be explicit.")
    if type(generic_methods) is not bool:
        raise ValueError("Generic method mode must be explicit.")
    if type(linq_extensions) is not bool:
        raise ValueError('LINQ extension mode must be explicit.')
    if type(generic_properties) is not bool:
        raise ValueError("Generic property mode must be explicit.")
    if type(indexers) is not bool:
        raise ValueError("Indexer mode must be explicit.")
    indexers = indexers or generic_indexers
    if type(nominal_properties) is not bool:
        raise ValueError('Nominal property mode must be explicit.')
    if type(resolve_forwarders) is not bool:
        raise ValueError("Forwarder resolution must be explicit.")
    if not isinstance(requests, dict) or not requests:
        raise ValueError('Explicit owner/member requests are required.')
    requested = {}
    for owner, members in requests.items():
        if not isinstance(owner, str) or not (OWNER.fullmatch(owner) or nominal_properties and NESTED_OWNER.fullmatch(owner) or (generic_properties or generic_methods or generic_indexers) and GENERIC_OWNER.fullmatch(owner)) or not isinstance(members, (list, tuple, set, frozenset)):
            raise ValueError('Unsupported owner/member request.')
        if not members or any(not isinstance(name, str) or not MEMBER.fullmatch(name) for name in members):
            raise ValueError('Unsupported owner/member request.')
        allowed_generic = ({'Count', 'Capacity'} if generic_properties else set()) | ({'Add','Remove','Contains'} if generic_methods else set()) | ({'Item'} if generic_indexers else set()) | ({'.ctor'} if generic_methods and constructor_arity and owner=='System.Collections.Generic.List`1' else set())
        if GENERIC_OWNER.fullmatch(owner) and not set(members) <= allowed_generic:
            raise ValueError('Only opted-in bounded generic member groups are supported.')
        requested[owner] = set(members)
    if (not isinstance(inheritance_names, (list, tuple, set, frozenset)) or
            any(not isinstance(name, str) or not MEMBER.fullmatch(name) for name in inheritance_names) or
            not set(inheritance_names) <= set().union(*requested.values())):
        raise ValueError('Inherited name proofs require explicit requested names.')
    if (not isinstance(constructor_enums,(list,tuple,set,frozenset)) or
            any(not isinstance(n,str) or not OWNER.fullmatch(n) for n in constructor_enums) or
            constructor_enums and not (nominal_properties and qualifier_ancestry)):
        raise ValueError('Constructor enum proof requires explicit CLI types, nominal properties and qualifier ancestry.')
    constructor_enums=frozenset(constructor_enums)
    if type(attribute_constructors) is not bool or attribute_constructors and not qualifier_ancestry:
        raise ValueError('Attribute constructor mode requires exact qualifier ancestry.')
    if type(constructor_arity) is not bool:
        raise ValueError('Constructor arity mode must be explicit.')
    if type(qualifier_ancestry) is not bool:
        raise ValueError('Static qualifier ancestry mode must be explicit.')
    hierarchy_names = frozenset(inheritance_names) | (frozenset(
        name for owner,names in requested.items() if NESTED_OWNER.fullmatch(owner) for name in names
        if name != ".ctor") if nested_methods else frozenset())
    qualifier_names = frozenset(name for owner in requested if OWNER.fullmatch(owner)
                                for name in (owner.rsplit('.',1)[-1],owner.split('.',1)[0])) if qualifier_ancestry else frozenset()
    if attribute_constructors:
        qualifier_names |= frozenset(name for owner,members in requested.items()
                                     if OWNER.fullmatch(owner) and owner.endswith('Attribute') and '.ctor' in members
                                     for simple in (owner.rsplit('.',1)[-1],)
                                     for name in (simple.removesuffix('Attribute'),simple+'Attribute') if name)
    qualifier_names |= frozenset(part for owner in constructor_enums
                                 for part in (owner.rsplit('.',1)[-1],owner.split('.',1)[0]))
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
                                     identity_qualifier_forwarders=qualifier_ancestry, identity_generic_properties=generic_properties, identity_generic_methods=generic_methods, identity_linq_extensions=linq_extensions, identity_nested_methods=nested_methods, identity_generic_indexers=generic_indexers, identity_constructor_arity=constructor_arity,identity_constructor_enums=constructor_enums)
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
        nested_declaration = None
        if NESTED_OWNER.fullmatch(owner) and not reason:
            nested_declaration = _exact_nested_definition(owner, reference, parsed, alias_only)
            if not nested_declaration:
                reason = 'unproved_nested_type_definition'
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
                doc = ('M:' if kind == 'Method' else 'P:') + owner.replace('+','.') + ('.#ctor' if name == '.ctor' else '.' + name)
                if member.get('linq_extension'):
                    doc += chr(96)*2+str(member['generic_arity'])
                if member['parameter_types']:
                    doc += '(' + ','.join(chr(96) + v[1:] if v.startswith('!') and member.get('owner_parameter_slots') is not None else v for v in member['parameter_types']) + ')'
                row = {**reference, 'MetadataOwner': owner, 'MetadataName': name, 'Kind': kind,
                       'MetadataToken': member['metadata_token'], 'DocumentationId': doc,
                       'ReturnType': member['return_type'], 'ParameterTypes': member['parameter_types'],
                       'IsStatic': member['static'], 'Attribution': 'exact'}
                if kind == 'Method' and member.get('nested_method'):
                    formal = _resolve_nominal_type(member['nominal_parameter'], reference, parsed,
                                                  resolve_forwarders=resolve_forwarders, alias_only=alias_only)
                    if (not nested_declaration or not formal or formal['TypeKind'] != 'class' or
                            formal['MetadataOwner'] != member['parameter_types'][0]):
                        result['Unresolved'].append({'MetadataOwner': owner,'MetadataName': name,
                                                     'Reason':'unproved_nested_method_formal'})
                        group_failed = True
                        break
                    row.update(nested_declaration, NestedMethod=True, NominalParameterIdentity=formal)
                if kind == 'Method':
                    row['RequiredParameters'] = member['required_parameters']
                    if member.get('trim_group'):
                        row.update(TrimGroup=True,TrimGroupSize=member['trim_group'])
                    if member.get('resource_object_group'):
                        row['ResourceObjectGroup']=True
                        if 'culture_formal' in member:
                            proof=_resolve_nominal_type(member['culture_formal'],reference,parsed,
                                                       resolve_forwarders=resolve_forwarders,alias_only=alias_only)
                            if not proof or proof['TypeKind']!='class' or proof['MetadataOwner']!='System.Globalization.CultureInfo':
                                result['Unresolved'].append({'MetadataOwner':owner,'MetadataName':name,
                                                             'Reason':'unproved_resource_culture_formal'})
                                group_failed=True
                                break
                            row['CultureTypeIdentity']=proof
                    if 'owner_parameter_slots' in member:
                        row.update(GenericOwnerArity=member['generic_owner_arity'], DeclaringTypeToken=member['declaring_type_token'], OwnerParameterSlots=member['owner_parameter_slots'])
                    if member.get('linq_extension'):
                        row.update(LinqExtension=True,GenericArity=member['generic_arity'],IsExtension=True)
                        if 'predicate_arity' in member:
                            row['PredicateArity']=member['predicate_arity']
                        else:
                            row['ProjectionArity']=member['projection_arity']
                    if 'self_type_token' in member:
                        row.update(SelfTypeToken=member['self_type_token'], SelfTypeKind=member['self_type_kind'])
                    if member.get('constructor'):
                        row.update(Constructor=True, NominalParameters=member['nominal_parameters'])
                        if 'constructor_arity_blockers' in member:
                            row['ConstructorArityBlockers']=member['constructor_arity_blockers']
                        enum_parameters=[]
                        for index,descriptor in member.get('constructor_enum_formals',()):
                            proof=_resolve_nominal_type(descriptor,reference,parsed,
                                                       resolve_forwarders=resolve_forwarders,alias_only=alias_only)
                            if not proof or proof['TypeKind']!='enum':
                                continue
                            fields=[payload['nominal_types'][proof['MetadataOwner']].get('enum_members')
                                    for ref,payload in parsed if ref=={k:proof[k] for k in ('DefiningReference','AssemblyIdentity','ModuleMvid')}
                                    and proof['MetadataOwner'] in payload['nominal_types']]
                            if len(fields)==1 and fields[0]:
                                enum_parameters.append({'Index':index,'TypeIdentity':proof,'Members':fields[0]})
                        if enum_parameters:
                            row['ConstructorEnumParameters']=enum_parameters
                if forwarding_proof is not None:
                    row.update(forwarding_proof)
                if kind == 'Property':
                    if nested_declaration:
                        row.update(nested_declaration)
                    row.update(GetterMetadataToken=member['getter_token'], SetterMetadataToken=member['setter_token'],
                               SetterIsPublic=member['setter_public'])
                    if 'generic_owner_arity' in member:
                        row.update(GenericOwnerArity=member['generic_owner_arity'], DeclaringTypeToken=member['declaring_type_token'])
                    if member.get('indexer'):
                        row.update(Indexer=True, RequiredParameters=True, NominalParameters=member['nominal_parameters'])
                        if member.get('getter_public') is False:
                            row['GetterIsPublic'] = False
                        if member.get('generic_indexer'):
                            row.update(GenericIndexer=True, OwnerParameterSlots=member['owner_parameter_slots'], OwnerReturnSlot=member['owner_return_slot'])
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
    if constructor_enums:
        result['ConstructorEnumTypes']=sorted(constructor_enums)
    if attribute_constructors:
        result['AttributeConstructors'] = True
    if constructor_arity:
        result['ConstructorArity'] = True
    if linq_extensions:
        result['LinqExtensions'] = True
    if nominal_properties:
        result['NominalProperties'] = True
    if nested_methods:
        result['NestedMethods'] = True
    if indexers:
        result['Indexers'] = True
    if generic_properties:
        result['GenericProperties'] = True
    if generic_methods:
        result['GenericMethods'] = True
    if generic_indexers:
        result['GenericIndexers'] = True
    hierarchy_forwarding_cache={}
    if hierarchy_names:
        from csharp_external_inherited import make_hierarchy
        result['Hierarchy'] = make_hierarchy(parsed, hierarchy_names, allow_nested=nominal_properties, alias_only=alias_only,
                                             resolve_forwarders=resolve_forwarders,forwarding_cache=hierarchy_forwarding_cache)
    if qualifier_names:
        from csharp_external_inherited import make_qualifier_hierarchy
        result['QualifierHierarchy'] = make_qualifier_hierarchy(parsed, qualifier_names,
                                      resolve_forwarders=resolve_forwarders, alias_only=alias_only,forwarding_cache=hierarchy_forwarding_cache)
    return result
