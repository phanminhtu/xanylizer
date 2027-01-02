"""Opt-in exact external usage sidecar; no default source V2 publication.

Targets are the complete supported requested declaration universe, independent
of observed usage. A zero result is zero *proved* positions, never a claim that
the compiler has no usages outside the bounded binder coverage.
"""
import codecs
import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import time
import uuid

from csharp_external_catalog import OWNER, MEMBER, GENERIC_OWNER, NESTED_OWNER, external_member_catalog
from project_evidence import msbuild_evidence

FORMAT = 'ExternalMemberUsage/v1'
COVERAGE = 'bounded_explicit_proof'
OPS = {'Invocation', 'Read', 'Write', 'ReadWrite'}
HASH = re.compile(r'[0-9a-f]{64}\Z')
COMMIT = re.compile(r'[0-9a-f]{40}\Z')
INTRINSICS = frozenset('System.Void System.Boolean System.Char System.SByte System.Byte System.Int16 System.UInt16 System.Int32 System.UInt32 System.Int64 System.UInt64 System.Single System.Double System.String System.Object System.IntPtr System.UIntPtr'.split())


def _hash(value):
    return isinstance(value,str) and bool(HASH.fullmatch(value))


def _identifier(value, pattern):
    return isinstance(value,str) and bool(pattern.fullmatch(value))


def _query_owner(value,kind=None):
    return (_identifier(value,OWNER) or
            kind in (None,'Property','Method') and _identifier(value,GENERIC_OWNER) or
            kind in (None,'Property','Method') and _identifier(value,NESTED_OWNER))


def _mvid(value):
    try:
        return isinstance(value,str) and str(uuid.UUID(value)) == value and uuid.UUID(value).int != 0
    except (ValueError, AttributeError, TypeError):
        return False


def _token(value, tag):
    return type(value) is int and 0 < value <= 0xffffffff and value >> 24 == tag and value & 0xffffff != 0


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _file(value):
    if not isinstance(value,str) or not value or '\\' in value or ':' in value:
        raise ValueError('Expected normalized project-relative file.')
    p=PurePosixPath(value)
    if p.is_absolute() or '..' in p.parts or str(p)!=value or str(p)=='.':
        raise ValueError('Invalid project-relative file.')
    return value


def _basename(value):
    return _file(value) if '/' not in value else None


def _reference(ref):
    if not isinstance(ref,dict):
        raise ValueError('Invalid defining reference.')
    f=ref.get('FileName')
    aliases=ref.get('Aliases')
    if (not isinstance(f,str) or not _basename(f) or not _hash(ref.get('Sha256')) or
            not isinstance(aliases,list) or not aliases or any(not isinstance(x,str) or not x for x in aliases) or
            aliases!=sorted(set(aliases)) or type(ref.get('EmbedInteropTypes')) is not bool):
        raise ValueError('Invalid exact defining reference.')
    return f,ref['Sha256'],tuple(aliases),ref['EmbedInteropTypes']


def identity(row):
    """Stable exact join key; no name, doc ID or signature-only fallback."""
    if not isinstance(row,dict):
        raise ValueError('Catalog target must be an object.')
    ref=row.get('DefiningReference')
    _reference(ref)
    kind=row.get('Kind')
    if (kind not in ('Method','Property') or row.get('Attribution')!='exact' or
            not _mvid(row.get('ModuleMvid')) or not _token(row.get('MetadataToken'), 0x06 if kind=='Method' else 0x17) or
            not _query_owner(row.get('MetadataOwner'),kind) or not _identifier(row.get('MetadataName'),MEMBER) or
            not isinstance(row.get('AssemblyIdentity'),str) or not row['AssemblyIdentity'] or
            ref['EmbedInteropTypes'] or 'global' not in ref['Aliases']):
        raise ValueError('Invalid exact external member identity.')
    return ref['Sha256'],row['ModuleMvid'],row['MetadataToken'],kind,row['MetadataOwner']


def _catalog_reference_key(row):
    if (not isinstance(row,dict) or not _mvid(row.get('ModuleMvid')) or
            not isinstance(row.get('AssemblyIdentity'),str) or not row['AssemblyIdentity']):
        raise ValueError('Invalid catalog reference identity.')
    return _reference(row.get('DefiningReference')),row['ModuleMvid'],row['AssemblyIdentity']


def _validate_forwarding(row,refs):
    if 'ForwardedVia' not in row and 'ForwardingChains' not in row:
        return
    via,chains=row.get('ForwardedVia'),row.get('ForwardingChains')
    if (not isinstance(via,list) or not via or any(not isinstance(v,str) or not v for v in via) or
            via!=sorted(set(via)) or not isinstance(chains,list) or not chains):
        raise ValueError('Invalid exact forwarding proof.')
    endpoint=_catalog_reference_key(row)
    observed,origins=set(),set()
    for chain in chains:
        if not isinstance(chain,list) or not 2<=len(chain)<=64:
            raise ValueError('Unsupported forwarding chain length.')
        keys=[_catalog_reference_key(reference) for reference in chain]
        # Each path has one concrete endpoint and unique ordinary global
        # physical references; no interop, aliased scope or cyclic identity.
        if (keys[-1]!=endpoint or len(set(keys))!=len(keys) or
                len({key[2] for key in keys})!=len(keys) or any(key not in refs for key in keys) or
                any(key[0][2]!=('global',) or key[0][3] for key in keys) or keys[0] in origins):
            raise ValueError('Forwarding chain does not match exact catalog references.')
        origins.add(keys[0])
        observed.update(key[2] for key in keys[:-1])
    if sorted(observed)!=via:
        raise ValueError('Forwarded origin inventory differs from exact chains.')


def _nested_tokens(owner, token, parents):
    return (_identifier(owner,NESTED_OWNER) and _token(token,0x02) and
            isinstance(parents,list) and len(parents)==owner.count('+') and
            all(_token(p,0x02) for p in parents) and len(set(parents+[token]))==len(parents)+1)


def _validate_type_identity(row,refs):
    value=row.get('ReturnTypeIdentity')
    if value is None:
        return
    if (row.get('Kind')!='Property' or row.get('ReturnType') in INTRINSICS or
            not isinstance(value,dict) or value.get('Attribution')!='exact' or
            not (_identifier(value.get('MetadataOwner'),OWNER) or _identifier(value.get('MetadataOwner'),NESTED_OWNER)) or value['MetadataOwner']!=row['ReturnType'] or
            not _token(value.get('MetadataToken'),0x02) or value.get('TypeKind') not in (
                'class','interface','struct','enum') or
            _catalog_reference_key(value) not in refs or value['DefiningReference']['EmbedInteropTypes'] or
            'global' not in value['DefiningReference']['Aliases']):
        raise ValueError('Invalid exact nominal return type identity.')
    if _identifier(value['MetadataOwner'],NESTED_OWNER):
        if (value['TypeKind']!='class' or not _nested_tokens(value['MetadataOwner'],value['MetadataToken'],value.get('EnclosingTypeTokens')) or
                'ForwardingChains' in value or 'ForwardedVia' in value):
            raise ValueError('Invalid exact nested return TypeDef ancestry.')
    elif 'EnclosingTypeTokens' in value:
        raise ValueError('Unexpected nested ancestry on top-level return TypeDef.')
    _validate_forwarding(value,refs)


def supported_constructor_nominals(row):
    nominal=row.get('NominalParameters')
    return isinstance(nominal,list) and nominal==[p['Index'] for p in row.get('ConstructorEnumParameters',())]


def _member(row):
    key=identity(row)
    if 'ConstructorEnumParameters' in row:
        parameters=row.get('ParameterTypes')
        nominal=row.get('NominalParameters')
        proofs=row['ConstructorEnumParameters']
        if (row.get('Constructor') is not True or row['MetadataName']!='.ctor' or
                not isinstance(parameters,list) or not isinstance(nominal,list) or
                not isinstance(proofs,list) or not proofs):
            raise ValueError('Invalid constructor enum proof.')
        indices=[]
        for proof in proofs:
            if (not isinstance(proof,dict) or set(proof)!={'Index','TypeIdentity','Members'} or
                    type(proof['Index']) is not int or proof['Index'] not in nominal or
                    not 0<=proof['Index']<len(parameters)):
                raise ValueError('Invalid constructor enum formal slot.')
            formal=proof['TypeIdentity']
            fields=proof['Members']
            if (not isinstance(formal,dict) or formal.get('Attribution')!='exact' or
                    formal.get('TypeKind')!='enum' or formal.get('MetadataOwner')!=parameters[proof['Index']] or
                    not _identifier(formal.get('MetadataOwner'),OWNER) or
                    not _token(formal.get('MetadataToken'),0x02) or
                    not isinstance(fields,list) or not fields or
                    any(not isinstance(f,dict) or set(f)!={'Name','MetadataToken'} or
                        not _identifier(f['Name'],MEMBER) or f['Name']=='.ctor' or
                        not _token(f['MetadataToken'],0x04) for f in fields) or
                    len({f['Name'] for f in fields})!=len(fields) or
                    [f['MetadataToken'] for f in fields]!=sorted({f['MetadataToken'] for f in fields})):
                raise ValueError('Invalid exact constructor enum type/member evidence.')
            indices.append(proof['Index'])
        if indices!=sorted(set(indices)):
            raise ValueError('Duplicate or unordered constructor enum proof.')
    if 'GetterIsPublic' in row and (row['GetterIsPublic'] is not False or row['Kind'] != 'Property' or
            row.get('Indexer') is not True or row.get('GenericIndexer') is True):
        raise ValueError('Invalid non-public indexer competitor evidence.')
    if 'ConstructorArityBlockers' in row:
        blockers=row['ConstructorArityBlockers']
        parameters=row.get('ParameterTypes')
        if (row.get('Constructor') is not True or row['MetadataName']!='.ctor' or
                not isinstance(parameters,list) or not isinstance(blockers,list) or not blockers or
                any(not isinstance(b,dict) or set(b)!={'MetadataToken','Arity'} or
                    not _token(b['MetadataToken'],0x06) or type(b['Arity']) is not int or
                    not 0<=b['Arity']<=32 or b['Arity']==len(parameters) for b in blockers) or
                [b['MetadataToken'] for b in blockers]!=sorted({b['MetadataToken'] for b in blockers})):
            raise ValueError('Invalid fixed constructor arity blocker proof.')
    if any(k in row for k in ('LinqExtension','PredicateArity','ProjectionArity','GenericArity','IsExtension')):
        from csharp_external_linq_binding import exact_where_row, exact_select_row
        if (not (exact_where_row(row) or exact_select_row(row)) or any(k in row for k in (
                'Constructor','Indexer','NominalParameters','ReturnTypeIdentity','SelfTypeToken',
                'SelfTypeKind','GenericOwnerArity','DeclaringTypeToken','OwnerParameterSlots','GenericIndexer','OwnerReturnSlot'))):
            raise ValueError('Invalid exact LINQ extension signature proof.')
        return key
    if ('TrimGroup' in row or 'TrimGroupSize' in row or
            (row.get('MetadataOwner'),row.get('MetadataName'))==('System.String','Trim')):
        from csharp_external_trim import trim_row_shape
        if not trim_row_shape(row):
            raise ValueError('Invalid exact String.Trim overload declaration.')
        return key
    if ('ResourceObjectGroup' in row or 'CultureTypeIdentity' in row or
            (row.get('MetadataOwner'),row.get('MetadataName'))==('System.Resources.ResourceManager','GetObject')):
        from csharp_external_resource_lookup import resource_row_shape
        if not resource_row_shape(row):
            raise ValueError('Invalid exact ResourceManager.GetObject declaration.')
        return key
    types=row.get('ParameterTypes')
    result=row.get('ReturnType')
    supported = INTRINSICS
    if 'SelfTypeToken' in row or 'SelfTypeKind' in row:
        owner = row['MetadataOwner']
        if (row['Kind'] != 'Method' or row['MetadataName']=='.ctor' or type(row.get('IsStatic')) is not bool or owner in INTRINSICS or
                row['IsStatic'] is False and result == owner or
                not _token(row.get('SelfTypeToken'), 0x02) or row.get('SelfTypeKind') not in ('class', 'struct') or
                not isinstance(types, list) or owner not in [result, *types]):
            raise ValueError('Invalid exact same-owner signature identity.')
        supported = supported | {owner}
    method=row['Kind']=='Method'
    constructor=row['MetadataName']=='.ctor'
    indexer=row.get('Indexer') is True
    generic_indexer=row.get('GenericIndexer') is True
    if (not isinstance(types,list) or any(not isinstance(t,str) or t=='System.Void' for t in types) or
            not isinstance(result,str) or type(row.get('IsStatic')) is not bool):
        raise ValueError('Unsupported catalog signature.')
    nested_method=row.get('NestedMethod') is True
    if nested_method or 'NominalParameterIdentity' in row or 'NestedMethod' in row:
        formal=row.get('NominalParameterIdentity')
        if (not nested_method or not method or constructor or indexer or row['IsStatic'] or
                not _identifier(row['MetadataOwner'],NESTED_OWNER) or result!='System.Void' or
                row.get('RequiredParameters') is not True or not isinstance(formal,dict) or
                formal.get('TypeKind')!='class' or formal.get('Attribution')!='exact' or
                not _identifier(formal.get('MetadataOwner'),OWNER) or
                types!=[formal['MetadataOwner']] or not _token(formal.get('MetadataToken'),0x02) or
                any(k in row for k in ('ReturnTypeIdentity','SelfTypeToken','SelfTypeKind','GenericOwnerArity',
                                       'DeclaringTypeToken','NominalParameters','OwnerParameterSlots'))):
            raise ValueError('Invalid exact nested nominal method declaration.')
        supported=supported | {formal['MetadataOwner']}
    generic=_identifier(row['MetadataOwner'],GENERIC_OWNER)
    generic_constructor = generic and constructor
    if generic_constructor:
        if (row['MetadataOwner']!='System.Collections.Generic.List`1' or
                row.get('GenericOwnerArity')!=1 or type(row.get('GenericOwnerArity')) is not int or
                not _token(row.get('DeclaringTypeToken'),0x02) or row.get('OwnerParameterSlots')!=[] or
                types or not row.get('ConstructorArityBlockers') or row.get('RequiredParameters') is not True or
                any(k in row for k in ('Indexer','GenericIndexer','OwnerReturnSlot','ReturnTypeIdentity','SelfTypeToken','SelfTypeKind'))):
            raise ValueError('Invalid exact generic zero-argument constructor declaration.')
    elif generic or 'GenericOwnerArity' in row or 'DeclaringTypeToken' in row:
        if (not generic or constructor or indexer and not generic_indexer or row['IsStatic'] or
                type(row.get('GenericOwnerArity')) is not int or
                row['GenericOwnerArity']!=int(row['MetadataOwner'].rsplit(chr(96),1)[1]) or
                not _token(row.get('DeclaringTypeToken'),0x02) or
                any(k in row for k in ('Constructor','ReturnTypeIdentity','SelfTypeToken','SelfTypeKind')) or
                not generic_indexer and any(k in row for k in ('Indexer','NominalParameters','GenericIndexer','OwnerReturnSlot'))):
            raise ValueError('Invalid exact generic owner declaration.')
        if generic_indexer:
            slots=row.get('OwnerParameterSlots')
            result_slot=row.get('OwnerReturnSlot')
            if (method or not indexer or row['MetadataName']!='Item' or not types or
                    row.get('RequiredParameters') is not True or row.get('NominalParameters')!=[] or
                    not isinstance(slots,list) or len(slots)!=len(types) or 'OwnerReturnSlot' not in row):
                raise ValueError('Invalid exact generic indexed property declaration.')
            for parameter,slot in zip(types,slots):
                if slot is None and parameter in INTRINSICS and parameter!='System.Void':
                    continue
                if type(slot) is int and 0<=slot<row['GenericOwnerArity'] and parameter=='!'+str(slot):
                    supported=supported | {parameter}
                    continue
                raise ValueError('Invalid exact generic indexer key VAR slot.')
            if result_slot is None and result in INTRINSICS and result!='System.Void':
                pass
            elif type(result_slot) is int and 0<=result_slot<row['GenericOwnerArity'] and result=='!'+str(result_slot):
                supported=supported | {result}
            else:
                raise ValueError('Invalid exact generic indexer result VAR slot.')
        elif method:
            slots=row.get('OwnerParameterSlots')
            if (row['MetadataName'] not in ('Add','Remove','Contains') or result not in INTRINSICS or
                    row.get('RequiredParameters') is not True or not isinstance(slots,list) or len(slots)!=len(types) or
                    'LinqExtension' in row):
                raise ValueError('Invalid exact generic ordinary method declaration.')
            for parameter,slot in zip(types,slots):
                if slot is None and parameter in INTRINSICS and parameter!='System.Void':
                    continue
                if type(slot) is int and 0<=slot<row['GenericOwnerArity'] and parameter=='!'+str(slot):
                    supported=supported | {parameter}
                    continue
                raise ValueError('Invalid exact generic owner VAR slot.')
        elif (types or row['MetadataName'] not in ('Count','Capacity') or result not in INTRINSICS or
                result=='System.Void' or 'RequiredParameters' in row or 'OwnerParameterSlots' in row):
            raise ValueError('Invalid exact generic scalar property declaration.')
    elif any(k in row for k in ('OwnerParameterSlots','OwnerReturnSlot','GenericIndexer')):
        raise ValueError('Generic owner VAR slots require an exact generic owner declaration.')
    if constructor:
        nominal=row.get('NominalParameters')
        if ('Indexer' in row or not method or row.get('Constructor') is not True or row['IsStatic'] or result!='System.Void' or
                not isinstance(nominal,list) or any(type(i) is not int or not 0<=i<len(types) for i in nominal) or
                nominal!=[i for i,t in enumerate(types) if t not in INTRINSICS] or
                any(not _identifier(types[i],OWNER) for i in nominal) or
                type(row.get('RequiredParameters')) is not bool or 'ReturnTypeIdentity' in row):
            raise ValueError('Invalid exact constructor declaration.')
    elif generic_indexer:
        pass  # complete generic slot proof validated above
    elif indexer:
        nominal=row.get('NominalParameters')
        if (method or 'Constructor' in row or row['IsStatic'] or not types or
                row.get('RequiredParameters') is not True or not isinstance(nominal,list) or
                any(type(i) is not int or not 0<=i<len(types) for i in nominal) or
                nominal!=[i for i,t in enumerate(types) if t not in INTRINSICS] or
                any(not _identifier(types[i],OWNER) for i in nominal) or
                result not in INTRINSICS and (not (_identifier(result,OWNER) or _identifier(result,NESTED_OWNER)) or
                                              not isinstance(row.get('ReturnTypeIdentity'),dict))):
            raise ValueError('Invalid exact indexer declaration.')
    elif ('Indexer' in row or 'Constructor' in row or 'NominalParameters' in row or any(t not in supported for t in types) or
            result not in supported and (method or not (_identifier(result,OWNER) or _identifier(result,NESTED_OWNER)) or
                                          not isinstance(row.get('ReturnTypeIdentity'),dict))):
        raise ValueError('Unsupported ordinary catalog signature.')
    nested=_identifier(row['MetadataOwner'],NESTED_OWNER)
    if nested or 'DeclaringNestedTypeToken' in row or 'EnclosingTypeTokens' in row:
        if (not nested or method and not nested_method or row['IsStatic'] or
                not _nested_tokens(row['MetadataOwner'],row.get('DeclaringNestedTypeToken'),row.get('EnclosingTypeTokens')) or
                'ForwardingChains' in row or 'ForwardedVia' in row):
            raise ValueError('Invalid exact nested property declaration.')
    doc=('M:' if method else 'P:')+row['MetadataOwner'].replace('+','.')+('.#ctor' if constructor else '.'+row['MetadataName'])
    if types:
        doc+='('+','.join(chr(96)+t[1:] if generic and (method or generic_indexer) and t.startswith('!') else t for t in types)+')'
    if row.get('DocumentationId')!=doc:
        raise ValueError('Catalog documentation identity differs from exact signature.')
    if not method:
        setter=row.get('SetterMetadataToken')
        if (types and not indexer or result=='System.Void' or 'SetterMetadataToken' not in row or 'SetterIsPublic' not in row or
                not _token(row.get('GetterMetadataToken'),0x06) or
                setter is not None and not _token(setter,0x06) or
                (setter is None and row.get('SetterIsPublic') is not None or
                 setter is not None and type(row.get('SetterIsPublic')) is not bool) or
                setter==row['GetterMetadataToken']):
            raise ValueError('Invalid property accessor proof.')
    if 'RequiredParameters' in row and type(row['RequiredParameters']) is not bool:
        raise ValueError('Invalid parameter applicability proof.')
    return key


def validate_catalog(catalog):
    if (not isinstance(catalog,dict) or catalog.get('Format')!='ExternalMemberCatalog/v1' or
            any(not isinstance(catalog.get(k),list) for k in ('References','Members','Unresolved'))):
        raise ValueError('Expected ExternalMemberCatalog/v1.')
    constructor_enums=catalog.get('ConstructorEnumTypes',[])
    if ('ConstructorEnumTypes' in catalog and (not isinstance(constructor_enums,list) or not constructor_enums or
            any(not _identifier(n,OWNER) for n in constructor_enums) or constructor_enums!=sorted(set(constructor_enums)) or
            catalog.get('NominalProperties') is not True or not isinstance(catalog.get('QualifierHierarchy'),dict))):
        raise ValueError('Constructor enum mode requires exact listed nominal and qualifier evidence.')
    enum_domains={}
    if 'AttributeConstructors' in catalog and (catalog['AttributeConstructors'] is not True or
            not isinstance(catalog.get('QualifierHierarchy'),dict)):
        raise ValueError('Attribute constructors require exact qualifier ancestry.')
    if 'ConstructorArity' in catalog and catalog['ConstructorArity'] is not True:
        raise ValueError('Constructor arity catalog mode must be explicitly true.')
    if 'Indexers' in catalog and catalog['Indexers'] is not True:
        raise ValueError('Indexer catalog mode must be explicitly true.')
    if 'GenericProperties' in catalog and catalog['GenericProperties'] is not True:
        raise ValueError('Generic property catalog mode must be explicitly true.')
    if 'GenericMethods' in catalog and catalog['GenericMethods'] is not True:
        raise ValueError('Generic method catalog mode must be explicitly true.')
    if 'GenericIndexers' in catalog and (catalog['GenericIndexers'] is not True or catalog.get('Indexers') is not True):
        raise ValueError('Generic indexer catalog mode must be explicitly true.')
    if 'LinqExtensions' in catalog and catalog['LinqExtensions'] is not True:
        raise ValueError('LINQ extension catalog mode must be explicitly true.')
    refs=set()
    for row in catalog['References']:
        if (not isinstance(row,dict) or not _mvid(row.get('ModuleMvid')) or
                not isinstance(row.get('AssemblyIdentity'),str) or not row['AssemblyIdentity']):
            raise ValueError('Invalid catalog reference.')
        reference=_reference(row.get('DefiningReference'))
        if 'global' not in reference[2]:
            raise ValueError('Catalog cannot contain alias-only references.')
        key=reference,row['ModuleMvid'],row['AssemblyIdentity']
        if key in refs:
            raise ValueError('Duplicate catalog reference.')
        refs.add(key)
    if not refs:
        raise ValueError('Empty catalog reference universe.')
    keys=set()
    tokens=set()
    groups={}
    generic_definitions={}
    nested_definitions={}
    generic_token_owners={}
    for row in catalog['Members']:
        key=_member(row)
        if row.get('LinqExtension') is True and catalog.get('LinqExtensions') is not True:
            raise ValueError('LINQ extension declaration requires opt-in catalog mode.')
        if _identifier(row['MetadataOwner'],GENERIC_OWNER):
            flag='GenericMethods' if row['Kind']=='Method' else 'GenericIndexers' if row.get('GenericIndexer') is True else 'GenericProperties'
            if catalog.get(flag) is not True:
                raise ValueError('Generic member declaration requires opt-in catalog mode.')
            definition=(_catalog_reference_key(row),row['DeclaringTypeToken'],row['GenericOwnerArity'])
            if generic_definitions.setdefault(row['MetadataOwner'],definition)!=definition:
                raise ValueError('Conflicting exact generic owner definition.')
            token_key=(_catalog_reference_key(row),row['DeclaringTypeToken'])
            if generic_token_owners.setdefault(token_key,row['MetadataOwner'])!=row['MetadataOwner']:
                raise ValueError('Generic TypeDef token attributed to multiple owners.')
        if row.get('NestedMethod') is True:
            formal=row['NominalParameterIdentity']
            if (catalog.get('NestedMethods') is not True or catalog.get('NominalProperties') is not True or
                    _catalog_reference_key(formal) not in refs or formal['DefiningReference']['EmbedInteropTypes'] or
                    'global' not in formal['DefiningReference']['Aliases'] or 'EnclosingTypeTokens' in formal):
                raise ValueError('Nested method requires exact nominal class formal and opt-in.')
            _validate_forwarding(formal,refs)
        if row.get('ResourceObjectGroup') is True:
            if catalog.get('NominalProperties') is not True:
                raise ValueError('ResourceManager.GetObject requires exact nominal catalog mode.')
            formal=row.get('CultureTypeIdentity')
            if formal is not None:
                _validate_type_identity({'Kind':'Property','ReturnType':'System.Globalization.CultureInfo',
                                         'ReturnTypeIdentity':formal},refs)
        nested_value=row.get('ReturnTypeIdentity')
        if nested_value is not None and not isinstance(nested_value,dict):
            raise ValueError('Invalid exact nominal return identity.')
        for nested_owner,nested_token,nested_parents,ref_row in (
                (row['MetadataOwner'],row.get('DeclaringNestedTypeToken'),row.get('EnclosingTypeTokens'),row),
                ((nested_value or {}).get('MetadataOwner'),(nested_value or {}).get('MetadataToken'),
                 (nested_value or {}).get('EnclosingTypeTokens'),nested_value)):
            if _identifier(nested_owner,NESTED_OWNER):
                if (catalog.get('NominalProperties') is not True or
                        not _nested_tokens(nested_owner,nested_token,nested_parents)):
                    raise ValueError('Nested property proof requires exact nominal opt-in.')
                definition=(_catalog_reference_key(ref_row),nested_token,tuple(nested_parents))
                if nested_definitions.setdefault(nested_owner,definition)!=definition:
                    raise ValueError('Conflicting exact nested owner identity.')
        if row.get('Indexer') is True and catalog.get('Indexers') is not True:
            raise ValueError('Indexer declaration requires opt-in catalog mode.')
        if (_reference(row['DefiningReference']),row['ModuleMvid'],row['AssemblyIdentity']) not in refs:
            raise ValueError('Target does not match a catalog reference.')
        _validate_forwarding(row,refs)
        _validate_type_identity(row,refs)
        for proof in row.get('ConstructorEnumParameters',()):
            formal=proof['TypeIdentity']
            domain=formal['MetadataOwner']
            if (domain not in constructor_enums or _catalog_reference_key(formal) not in refs or
                    formal['DefiningReference']['EmbedInteropTypes'] or 'global' not in formal['DefiningReference']['Aliases'] or
                    enum_domains.setdefault(domain,(formal,proof['Members']))!=(formal,proof['Members'])):
                raise ValueError('Conflicting or ineligible constructor enum domain.')
            _validate_forwarding(formal,refs)
        if key in keys or key[:4] in tokens:
            raise ValueError('Duplicate or ambiguous catalog target.')
        keys.add(key)
        tokens.add(key[:4])
        group=(row['MetadataOwner'],row['MetadataName'])
        groups.setdefault(group,[]).append(row)
    blocker_tokens={}
    for group in groups.values():
        if any('ConstructorArityBlockers' in row for row in group):
            first=group[0]
            blockers=first.get('ConstructorArityBlockers')
            if (catalog.get('ConstructorArity') is not True or not blockers or
                    any(row.get('ConstructorArityBlockers')!=blockers or
                        _catalog_reference_key(row)!=_catalog_reference_key(first) for row in group)):
                raise ValueError('Inconsistent exact constructor arity group.')
            for blocker in blockers:
                key=(first['DefiningReference']['Sha256'],first['ModuleMvid'],blocker['MetadataToken'],'Method')
                if key in tokens or blocker_tokens.setdefault(key,first['MetadataOwner'])!=first['MetadataOwner']:
                    raise ValueError('Constructor blocker token overlaps catalog member or another owner.')
        if any('TrimGroup' in row for row in group):
            from csharp_external_trim import complete_trim_group
            if not complete_trim_group(group):
                raise ValueError('Incomplete exact String.Trim overload group.')
        if any('ResourceObjectGroup' in row for row in group):
            from csharp_external_resource_lookup import complete_resource_group
            if not complete_resource_group(group):
                raise ValueError('Incomplete exact ResourceManager.GetObject group.')
        if any(row.get('NestedMethod') is True for row in group) and len(group)!=1:
            raise ValueError('Nested method proof requires a single complete declaration.')
    for operation,arity_marker in (('Where','PredicateArity'),('Select','ProjectionArity')):
        group=groups.get(('System.Linq.Enumerable',operation),())
        if any(row.get('LinqExtension') is True for row in group) and (
                len(group)!=2 or not all(row.get('LinqExtension') is True for row in group) or
                {row.get(arity_marker) for row in group}!={1,2} or
                len({_catalog_reference_key(row) for row in group})!=1):
            raise ValueError('Incomplete exact Enumerable.'+operation+' overload group.')
    unresolved={}
    for row in catalog['Unresolved']:
        if (not isinstance(row,dict) or not _query_owner(row.get('MetadataOwner')) or
                _identifier(row.get('MetadataOwner'),NESTED_OWNER) and catalog.get('NominalProperties') is not True or
                _identifier(row.get('MetadataOwner'),GENERIC_OWNER) and (
                    not (catalog.get('GenericProperties') is True and row.get('MetadataName') in ('Count','Capacity') or
                         catalog.get('GenericMethods') is True and row.get('MetadataName') in ('Add','Remove','Contains') or
                         catalog.get('GenericMethods') is True and catalog.get('ConstructorArity') is True and row.get('MetadataOwner')=='System.Collections.Generic.List`1' and row.get('MetadataName')=='.ctor' or
                         catalog.get('GenericIndexers') is True and row.get('MetadataName')=='Item')) or
                not _identifier(row.get('MetadataName'),MEMBER) or
                not isinstance(row.get('Reason'),str) or not row['Reason']):
            raise ValueError('Invalid unresolved group.')
        group=(row['MetadataOwner'],row['MetadataName'])
        g=groups.get(group)
        if g or group in unresolved:
            raise ValueError('Conflicting resolved/unresolved group.')
        unresolved[group]=row['Reason']
    for graph_key in ('Hierarchy','QualifierHierarchy'):
        if graph_key not in catalog:
            continue
        h=catalog[graph_key]
        if (not isinstance(h,dict) or h.get('Format')!='ExternalClassHierarchy/v1' or
                any(not isinstance(h.get(k),list) or any(not isinstance(x,str) or not x for x in h[k]) or
                    h[k]!=sorted(set(h[k])) for k in ('Names','BlockedOwners','ForwardedOwners')) or
                any(not _identifier(name,MEMBER) or name=='.ctor' for name in h['Names']) or
                not isinstance(h.get('Owners'),dict)):
            raise ValueError('Invalid exact class hierarchy inventory.')
        ref_keys={(key[2],key[1],key[0][1]) for key in refs
                  if graph_key!='QualifierHierarchy' or 'global' in key[0][2] and not key[0][3]}
        blocked=set(h['BlockedOwners']) | set(h['ForwardedOwners'])
        for owner,value in h['Owners'].items():
            nested_owner=_identifier(owner,NESTED_OWNER)
            if (not (_identifier(owner,OWNER) or graph_key=='Hierarchy' and nested_owner and catalog.get('NominalProperties') is True) or owner in blocked or not isinstance(value,dict) or
                    (value.get('AssemblyIdentity'),value.get('ModuleMvid'),value.get('ReferenceSha256')) not in ref_keys or
                    not isinstance(value.get('DeclaredNames'),list) or
                    any(not isinstance(name,str) or name not in h['Names'] for name in value['DeclaredNames']) or
                    value['DeclaredNames']!=sorted(set(value['DeclaredNames']))):
                raise ValueError('Hierarchy owner is not a proved reference declaration.')
            if nested_owner:
                if not _nested_tokens(owner,value.get('DeclaringNestedTypeToken'),value.get('EnclosingTypeTokens')):
                    raise ValueError('Invalid nested hierarchy owner identity.')
                definition=next((r for r in catalog['References'] if
                    (r['AssemblyIdentity'],r['ModuleMvid'],r['DefiningReference']['Sha256'])==
                    (value['AssemblyIdentity'],value['ModuleMvid'],value['ReferenceSha256'])),None)
                exact=(_catalog_reference_key(definition),value['DeclaringNestedTypeToken'],tuple(value['EnclosingTypeTokens']))
                if nested_definitions.setdefault(owner,exact)!=exact:
                    raise ValueError('Conflicting nested hierarchy owner identity.')
            elif 'DeclaringNestedTypeToken' in value or 'EnclosingTypeTokens' in value:
                raise ValueError('Unexpected nested hierarchy proof.')
            if 'ForwardedVia' in value or 'ForwardingChains' in value:
                if nested_owner:
                    raise ValueError('Only top-level hierarchy declarations may use forwarded class proof.')
                definition=next((reference for reference in catalog['References']
                                 if (reference['AssemblyIdentity'],reference['ModuleMvid'],
                                     reference['DefiningReference']['Sha256'])==
                                    (value['AssemblyIdentity'],value['ModuleMvid'],value['ReferenceSha256'])),None)
                if not definition:
                    raise ValueError('Missing hierarchy class defining reference.')
                _validate_forwarding({**definition,**value},refs)
            base=value.get('Base')
            if base is not None and (not isinstance(base,dict) or not _identifier(base.get('MetadataOwner'),OWNER) or
                                     not isinstance(base.get('AssemblyIdentity'),str) or not base['AssemblyIdentity'] or
                                     type(base.get('SameModule')) is not bool):
                raise ValueError('Invalid declared base identity.')
    if not groups and not unresolved:
        raise ValueError('Catalog has no requested groups.')
    return groups,unresolved


class ExternalUsageCollector:
    def __init__(self,catalog,evidence=None,*,_owned_catalog=False):
        # The private query loader owns a newly parsed JSON object exclusively.
        # All public collector callers retain defensive catalog copying.
        self.catalog=catalog if _owned_catalog else copy.deepcopy(catalog)
        groups,self.unresolved=validate_catalog(self.catalog)
        self._groups={k:tuple(v) for k,v in groups.items()}
        self._names={kind:{row['MetadataName'] for row in self.catalog['Members'] if row['Kind']==kind and
                           row['MetadataName']!='.ctor' and row.get('Indexer') is not True} for kind in ('Method','Property')}
        self.static_property_names=frozenset(row['MetadataName'] for row in self.catalog['Members']
                                             if row['Kind']=='Property' and row.get('IsStatic') is True)
        self.scalar_receiver_names={kind:frozenset(row['MetadataName'] for row in self.catalog['Members']
                                      if row['Kind']==kind and row['MetadataOwner'] in INTRINSICS and
                                      row.get('IsStatic') is False) for kind in ('Method','Property')}
        self._names['Constructor']={row['MetadataName'] for row in self.catalog['Members']
                                    if row.get('Constructor') is True}
        self.attribute_type_names={row['MetadataOwner'].rsplit('.',1)[-1] for row in self.catalog['Members']
                                   if row.get('Constructor') is True and row['MetadataOwner'].endswith('Attribute')}
        self._names['Indexer']={row['MetadataName'] for row in self.catalog['Members']
                                if row.get('Indexer') is True}
        self._hierarchy=None
        if 'Hierarchy' in self.catalog:
            from csharp_external_inherited import ExternalPropertyHierarchy
            self._hierarchy=ExternalPropertyHierarchy(self.catalog, _validated=True)
        self._targets=tuple(self.catalog['Members'])
        self._ids={identity(row):i for i,row in enumerate(self._targets)}
        self._edges=set()
        self._coordinates={}
        self._indexer_ast={}
        self._evidence=evidence
        self.timings={}
        self._clock=time.monotonic()

    def stage(self,name):
        now=time.monotonic()
        self.timings[name]=round(now-self._clock,3)
        self._clock=now

    def members(self,owner,name,kind=None):
        rows=self._groups.get((owner,name),())
        return tuple(copy.deepcopy(row) for row in rows if kind is None or row['Kind']==kind)

    def inherited_property(self,owner,name,source_types=()):
        row=self._hierarchy.property(owner,name,source_types) if self._hierarchy is not None else None
        return copy.deepcopy(row) if row is not None else None

    def inherited_method_group(self,owner,name,source_types=()):
        rows = self._hierarchy.method_group(owner,name,source_types) if self._hierarchy is not None else None
        return copy.deepcopy(rows) if rows is not None else None

    def requested(self,name,kind):
        return name in self._names.get(kind,())

    def add(self,row,file,line,column,operation):
        target=self._ids.get(identity(row))
        if target is None or row!=self._targets[target]:
            raise ValueError('Usage is not an exact catalog member row.')
        _file(file)
        self._record_target(target,file,line,column,operation)

    def _record_target(self,target,file,line,column,operation,*,_allowed=None):
        # Internal path only: exact target index and normalized file are
        # already validated by the caller. Operation and coordinates are
        # still checked identically to catalog-row insertion.
        row=self._targets[target]
        if type(line) is not int or type(column) is not int or min(line,column)<1:
            raise ValueError('Invalid usage coordinate.')
        if row.get('TrimGroup') is True:
            from csharp_external_trim import trim_competitor
            if trim_competitor(row):
                raise ValueError('Unsupported String.Trim vector competitor emission.')
        constructor=row.get('Constructor') is True
        expected=(operation=='Read' and row.get('RequiredParameters') is True and supported_constructor_nominals(row)
                  if constructor else operation=='Invocation' if row['Kind']=='Method'
                  else operation in ('Read','Write','ReadWrite'))
        if row.get('Indexer') is True and (self.catalog.get('Indexers') is not True or
                row['MetadataName']!='Item' or row['NominalParameters'] or
                any(r.get('GetterIsPublic') is False and len(r['ParameterTypes']) == len(row['ParameterTypes'])
                    for r in self._groups.get((row['MetadataOwner'], row['MetadataName']), ()))):
            raise ValueError('Unsupported indexer usage proof.')
        if (operation not in OPS or not expected or
                operation in ('Write','ReadWrite') and not row.get('SetterIsPublic')):
            raise ValueError('Incompatible usage operation.')
        coordinate=(file,line,column)
        record=(operation,target)
        prior=self._coordinates.setdefault(coordinate,set())
        if prior and record not in prior and (_allowed is None or not (prior | {record}) <= _allowed):
            raise ValueError('Conflicting external bindings at one source anchor.')
        prior.add(record)
        self._edges.add((file,line,column,operation,target))

    def _add_indexer(self,row,file,operation,node,raw,codec):
        # Keep only byte offsets and exact source endpoints, not AST trees.
        # A shared start is admissible only for element access ancestors
        # along the ordinary receiver chain.
        target=self._ids.get(identity(row))
        if target is None or row!=self._targets[target] or row.get('Indexer') is not True:
            raise ValueError('Usage is not an exact indexer catalog row.')
        _file(file)
        if node.type!='element_access_expression' or node.has_error:
            raise ValueError('Invalid nested indexer AST anchor.')
        nested=set()
        cur=node
        while cur.type in ('element_access_expression','member_access_expression'):
            child=cur.child_by_field_name('expression')
            if child is None or child.start_byte!=node.start_byte or child.end_byte>=cur.end_byte:
                break
            if child.type=='element_access_expression' or (cur.type=='element_access_expression' and child.type=='identifier'):
                nested.add(child.end_byte)
            cur=child
        from csharp_syntax import source_position
        at=source_position(raw,node,codec,file)
        line,column=at['line'],at['column']
        point=node.end_point
        prefix=raw[node.end_byte-point.column:node.end_byte].decode(codec)
        if point.row==0:
            prefix=prefix.removeprefix('\ufeff')
        end=(point.row+1,len(prefix.encode('utf-16-le'))//2+1)
        coordinate=(file,line,column)
        record=(operation,target)
        anchors=self._indexer_ast.setdefault(coordinate,{})
        prior=self._coordinates.get(coordinate,set())
        if record in prior:
            return
        for other in prior:
            proof=anchors.get(other)
            if (proof is None or other[1]==target or
                    not (proof[0] in nested and other[0]=='Read' or
                         node.end_byte in proof[1] and operation=='Read')):
                raise ValueError('Conflicting external bindings at one source anchor.')
        allowed=set(anchors) | {record}
        self._record_target(target,file,line,column,operation,_allowed=allowed)
        anchors[record]=(node.end_byte,nested,end)

    def _add_implicit_indexer_getter(self,row,file,node,raw,codec):
        """Publish a direct nominal getter sharing the exact indexer start.

        The traversal observes enclosing indexers first. Only an already
        proved direct indexer with the exact returned TypeDef can coanchor.
        The getter is independently bound; no fabricated coordinate permits
        otherwise conflicting targets.
        """
        from csharp_syntax import source_position
        from csharp_external_property_binding import exact_receiver_reference
        if node.type!='identifier' or not node.parent or node.parent.type!='element_access_expression' or node.parent.child_by_field_name('expression')!=node:
            raise ValueError('Invalid implicit getter anchor.')
        at=source_position(raw,node,codec,file)
        coordinate=(file,at['line'],at['column'])
        prior=self._coordinates.get(coordinate,set())
        if not prior:
            self.add(row,file,at['line'],at['column'],'Read')
            return
        anchors=self._indexer_ast.get(coordinate,{})
        identity_row=row.get('ReturnTypeIdentity')
        if not isinstance(identity_row,dict):
            return  # No exact nominal direct receiver proof.
        direct=[record for record in prior if record in anchors and anchors[record][0]==node.parent.end_byte and
                node.end_byte in anchors[record][1] and self._targets[record[1]].get('Indexer') is True and
                exact_receiver_reference(self._targets[record[1]],identity_row)]
        if len(direct)!=1 or any(record not in anchors or node.end_byte not in anchors[record][1] for record in prior):
            return  # Only the direct, proven same-start chain can coanchor.
        target=self._ids.get(identity(row))
        if target is None or row!=self._targets[target] or row.get('Indexer') is True or row.get('Kind')!='Property' or row.get('IsStatic') is not False:
            raise ValueError('Usage is not an exact implicit getter row.')
        record=('Read',target)
        point=node.end_point
        prefix=raw[node.end_byte-point.column:node.end_byte].decode(codec)
        if point.row==0:
            prefix=prefix.removeprefix('\ufeff')
        end=(point.row+1,len(prefix.encode('utf-16-le'))//2+1)
        self._record_target(target,file,at['line'],at['column'],'Read',_allowed=set(anchors)|{record})
        anchors[record]=(node.end_byte,set(),end)

    def _indexer_coanchors(self):
        result=[]
        for (file,line,column),anchors in sorted(self._indexer_ast.items()):
            if len(anchors)<2:
                continue
            spans=[{'TargetId':target,'Operation':operation,'EndLine':end[0],'EndColumn':end[1]}
                   for (operation,target),(_,_,end) in sorted(anchors.items(),key=lambda item:item[1][0])]
            result.append({'File':file,'Line':line,'Column':column,'Spans':spans})
        return result

    def observe(self,node,method,owner,raw,projected,codec,bindings,aliases,file,name,kind):
        from csharp_syntax import source_position
        if kind=='Constructor':
            from csharp_external_constructor_binding import bind_external_constructor
            selected=bind_external_constructor(node,method,owner,projected,codec,bindings,aliases,self)
            row,anchor=selected if selected else (None,None)
            operation='Read'
            if row is not None and (anchor!=name or anchor.type!='new'):
                raise ValueError('Constructor proof changed the exact new-keyword anchor.')
        elif kind=='AttributeConstructor':
            from csharp_external_attribute_binding import bind_external_attribute_constructor
            selected=bind_external_attribute_constructor(node,method,owner,projected,codec,bindings,aliases,self)
            row,anchor=selected if selected else (None,None)
            operation='Read'
            if row is not None and (anchor!=name or anchor!=node.child_by_field_name('name')):
                raise ValueError('Attribute constructor proof changed the exact name anchor.')
        elif kind=='Indexer':
            from csharp_external_indexer_binding import bind_external_indexer
            selected=bind_external_indexer(node,method,owner,projected,codec,bindings,aliases,self)
            if selected is None and self.catalog.get('GenericIndexers') is True:
                from csharp_external_generic_indexer_binding import bind_external_generic_indexer
                selected=bind_external_generic_indexer(node,method,owner,projected,codec,bindings,aliases,self)
            row,operation,anchor=selected if selected else (None,None,None)
            if row is not None and (anchor!=name or anchor!=node or anchor.type!='element_access_expression'):
                raise ValueError('Indexer proof changed the exact receiver anchor.')
        elif kind=='Method':
            from csharp_external_method_binding import bind_external_invocation
            row=bind_external_invocation(node,method,owner,projected,codec,bindings,aliases,self)
            if row is None and self.catalog.get('GenericMethods') is True:
                from csharp_external_generic_method_binding import bind_external_generic_invocation
                row=bind_external_generic_invocation(node,method,owner,projected,codec,bindings,aliases,self)
            if row is None and self.catalog.get('LinqExtensions') is True:
                from csharp_external_linq_binding import bind_external_linq_invocation
                row=bind_external_linq_invocation(node,method,owner,projected,codec,bindings,aliases,self)
            operation='Invocation'
        else:
            from csharp_external_property_binding import bind_external_property
            trace=getattr(self,'property_trace',None)
            record=trace.selected(file,raw,codec,name) if trace is not None else None
            selected=(trace.call(record,bind_external_property,node,method,owner,projected,codec,bindings,aliases,self)
                      if record is not None else bind_external_property(node,method,owner,projected,codec,bindings,aliases,self))
            if selected is None and self.catalog.get('GenericProperties') is True:
                from csharp_external_generic_property_binding import bind_external_generic_property
                selected=bind_external_generic_property(node,method,owner,projected,codec,bindings,aliases,self)
            row,operation=selected if selected else (None,None)
        if row is not None:
            if kind=='Indexer':
                self._add_indexer(row,file,operation,node,raw,codec)
            elif kind=='Property' and node.type=='identifier' and node.parent and node.parent.type=='element_access_expression':
                self._add_implicit_indexer_getter(row,file,node,raw,codec)
            else:
                at=source_position(raw,name,codec,file)
                self.add(row,file,at['line'],at['column'],operation)

    def finish(self,project,evaluated,sources,reference_hashes,commit,fingerprint,dirty,symbols):
        if self._evidence is None:
            raise ValueError('Explicit evaluated usage evidence is required.')
        e=self._evidence
        if (dirty or commit!=e['SourceCommit'] or fingerprint!=e['SourceFingerprint'] or project.name!=e['Project'] or
                _digest(Path(evaluated).read_bytes())!=e['EvidenceSha256'] or
                sources!=e['_raw_sources'] or reference_hashes!=e['_global_refs'] or
                set(symbols)!=set(e['DefineConstants'])):
            raise ValueError('Source/reference/evaluated binding evidence changed.')
        current=prepare_inputs(project,evaluated)
        if current!=e:
            raise ValueError('Compiler inputs changed during external usage collection.')
        report={k:v for k,v in e.items() if not k.startswith('_')}
        report.update(Format=FORMAT,Coverage=COVERAGE,Catalog=copy.deepcopy(self.catalog),
                      Targets=copy.deepcopy(list(self._targets)),
                      Positions=[{'File':f,'Line':l,'Column':c,'Operation':op,'TargetId':target}
                                 for f,l,c,op,target in sorted(self._edges)])
        coanchors=self._indexer_coanchors()
        if coanchors:
            report['IndexerCoanchors']=coanchors
        validate_sidecar(report)
        self.stage('final_input_recheck')
        return report


def prepare_inputs(project,evaluated):
    """Pin independent physical compiler inputs, including alias-only refs."""
    from csharp_preprocessor import symbol_names
    project=Path(project).resolve()
    root=project.parent
    e=msbuild_evidence(evaluated,project)
    if not all(k in e['items'] for k in ('Compile','ReferencePath')) or not e['items']['ReferencePath']:
        raise ValueError('Evaluated Compile and ReferencePath evidence required.')
    data=json.loads(Path(evaluated).read_bytes())
    def git(*args):
        return subprocess.check_output(['git','-C',str(root),*args],stderr=subprocess.PIPE).decode('utf8').replace('\r\n','\n').strip()
    if any(row and (row[0].islower() or row[0]=='S') for row in git('ls-files','-v','--','.').splitlines()):
        raise ValueError('Hidden Git worktree flags prevent exact source evidence.')
    if git('status','--porcelain','--untracked-files=normal','--','.',
           ':(exclude,glob)**/analysis-out/**',':(exclude)AGENTS.md'):
        raise ValueError('Clean source checkout required.')
    commit=git('rev-parse','HEAD')
    tree='\n'.join(line for line in git('-c','core.quotePath=true','ls-tree','-r','HEAD','--','.').split('\n')
                   if not line.split('\t')[-1].strip('"').startswith('analysis-out/')
                   and line.split('\t')[-1].strip('"')!='AGENTS.md')
    raw_sources={}
    inputs=[]
    for row in data['Items']['Compile']:
        path=(root/row['Identity']).resolve()
        if row.get('FullPath') and Path(row['FullPath']).resolve()!=path or not path.is_relative_to(root):
            raise ValueError('Conflicting evaluated source path.')
        relative=path.relative_to(root).as_posix()
        _file(relative)
        if relative in raw_sources:
            raise ValueError('Duplicate evaluated source.')
        raw=path.read_bytes()
        if raw.startswith((codecs.BOM_UTF32_LE,codecs.BOM_UTF32_BE)):
            raise ValueError('Unsupported compiler source encoding.')
        codec='utf-16' if raw.startswith((codecs.BOM_UTF16_LE,codecs.BOM_UTF16_BE)) else 'utf-8-sig'
        raw_sources[relative]=_digest(raw)
        inputs.append('S:'+relative+':'+_digest(raw.decode(codec).encode('utf8')))
    reference_inputs={}
    global_refs={}
    for row in data['Items']['ReferencePath']:
        path=(root/row['Identity']).resolve()
        if row.get('FullPath') and Path(row['FullPath']).resolve()!=path:
            raise ValueError('Conflicting evaluated reference path.')
        aliases=row.get('Aliases','') or ''
        embed=row.get('EmbedInteropTypes','') or ''
        if not isinstance(aliases,str) or str(embed).lower() not in ('','true','false'):
            raise ValueError('Unsupported reference metadata.')
        aliases=sorted({x.strip() for x in aliases.split(',') if x.strip()} or {'global'})
        reference={'FileName':path.name,'Sha256':_digest(path.read_bytes()),
                   'Aliases':aliases,'EmbedInteropTypes':str(embed).lower()=='true'}
        key=str(path)
        if key in reference_inputs and reference_inputs[key]!=reference:
            raise ValueError('Conflicting evaluated reference metadata.')
        reference_inputs[key]=reference
        if 'global' in aliases:
            global_refs[key]=reference['Sha256']
    for value in reference_inputs.values():
        inputs.append('R:'+value['FileName']+':'+value['Sha256'].upper())
    symbols=sorted(symbol_names(e['properties']['DefineConstants']))
    return {'SourceCommit':commit,'SourceFingerprint':_digest(tree.encode()),
            'Project':project.name,'CompilationFingerprint':_digest('\n'.join(sorted(inputs,key=lambda x:x.encode('utf-16-be'))).encode()),
            'EvidenceSha256':e['sha256'],'DefineConstants':symbols,
            'ReferenceInputs':sorted(reference_inputs.values(),key=lambda r:(r['FileName'],r['Sha256'],r['Aliases'],r['EmbedInteropTypes'])),
            'SourceFiles':sorted(raw_sources),'_raw_sources':raw_sources,'_global_refs':global_refs}


def collector_from_evidence(project,evaluated,requests,inheritance_names=(),nominal_properties=False,resolve_forwarders=False,indexers=False,qualifier_ancestry=False,generic_properties=False,generic_methods=False,linq_extensions=False,nested_methods=False,generic_indexers=False,constructor_arity=False,attribute_constructors=False,constructor_enums=()):
    started=time.monotonic()
    e=prepare_inputs(project,evaluated)
    pinned=time.monotonic()
    data=json.loads(Path(evaluated).read_bytes())
    catalog=external_member_catalog(data['Items']['ReferencePath'],project,requests,
                                    inheritance_names=inheritance_names,nominal_properties=nominal_properties,
                                    resolve_forwarders=resolve_forwarders,indexers=indexers,qualifier_ancestry=qualifier_ancestry,generic_properties=generic_properties,generic_methods=generic_methods,linq_extensions=linq_extensions,nested_methods=nested_methods,generic_indexers=generic_indexers,constructor_arity=constructor_arity,attribute_constructors=attribute_constructors,constructor_enums=constructor_enums)
    expected=sorted(_reference(row) for row in e['ReferenceInputs'] if 'global' in row['Aliases'])
    observed=sorted(_reference(row['DefiningReference']) for row in catalog['References'])
    if expected!=observed:
        raise ValueError('Catalog reference bytes or metadata differ from evaluated inputs.')
    collector=ExternalUsageCollector(catalog,e)
    collector.timings.update(input_pin=round(pinned-started,3),catalog=round(time.monotonic()-pinned,3))
    return collector


def _validate_indexer_coanchors(data,collector,files):
    """Validate serialized exact edge/span evidence; no source reparse here.

    The producer verifies actual AST nesting. A consumer can pin the trusted
    produced sidecar bytes, but cannot prove arbitrary untrusted source claims.
    """
    if 'IndexerCoanchors' not in data:
        return {}
    entries=data['IndexerCoanchors']
    if collector.catalog.get('Indexers') is not True or not isinstance(entries,list) or not entries:
        raise ValueError('Invalid explicit indexer coanchor inventory.')
    result={}
    for entry in entries:
        if (not isinstance(entry,dict) or set(entry)!={'File','Line','Column','Spans'} or
                entry['File'] not in files or type(entry['Line']) is not int or type(entry['Column']) is not int or
                min(entry['Line'],entry['Column'])<1 or not isinstance(entry['Spans'],list) or len(entry['Spans'])<2):
            raise ValueError('Invalid nested indexer anchor evidence.')
        coordinate=(entry['File'],entry['Line'],entry['Column'])
        if coordinate in result:
            raise ValueError('Duplicate indexer coanchor evidence.')
        records=set()
        targets=set()
        previous=coordinate[1:]
        for span_index,span in enumerate(entry['Spans']):
            if (not isinstance(span,dict) or set(span)!={'TargetId','Operation','EndLine','EndColumn'} or
                    type(span['TargetId']) is not int or not 0<=span['TargetId']<len(collector._targets) or
                    type(span['EndLine']) is not int or type(span['EndColumn']) is not int or
                    min(span['EndLine'],span['EndColumn'])<1 or (span['EndLine'],span['EndColumn'])<=previous or
                    span['Operation'] not in ('Read','Write','ReadWrite') or
                    span_index<len(entry['Spans'])-1 and span['Operation']!='Read'):
                raise ValueError('Invalid nested indexer span.')
            target=span['TargetId']
            row=collector._targets[target]
            if target in targets:
                raise ValueError('Coanchor evidence must identify distinct exact targets.')
            if row.get('Indexer') is not True:
                from csharp_external_property_binding import exact_receiver_reference
                identity_row=row.get('ReturnTypeIdentity')
                following=entry['Spans'][1] if span_index==0 else None
                next_id=following.get('TargetId') if isinstance(following,dict) else None
                next_row=collector._targets[next_id] if type(next_id) is int and 0<=next_id<len(collector._targets) else None
                width=len(row.get('MetadataName','').encode('utf-16-le'))//2
                if (span_index!=0 or row.get('Kind')!='Property' or row.get('IsStatic') is not False or
                        row.get('ParameterTypes')!=[] or span['Operation']!='Read' or not isinstance(identity_row,dict) or
                        span['EndLine']!=entry['Line'] or span['EndColumn']-entry['Column'] not in (width,width+1) or
                        not next_row or next_row.get('Indexer') is not True or not exact_receiver_reference(next_row,identity_row)):
                    raise ValueError('Invalid exact direct getter/indexer coanchor identity.')
            elif row.get('MetadataName')!='Item' or row.get('NominalParameters')!=[]:
                raise ValueError('Coanchor evidence must identify distinct exact scalar indexers.')
            targets.add(target)
            records.add((span['Operation'],target))
            previous=(span['EndLine'],span['EndColumn'])
        result[coordinate]=records
    return result


def validate_sidecar(data):
    return _validate_sidecar(data)


def _validate_sidecar(data,*,_owned_catalog=False):
    if (not isinstance(data,dict) or data.get('Format')!=FORMAT or data.get('Coverage')!=COVERAGE or
            not isinstance(data.get('SourceCommit'),str) or not COMMIT.fullmatch(data['SourceCommit']) or
            any(not _hash(data.get(k)) for k in ('SourceFingerprint','CompilationFingerprint','EvidenceSha256')) or
            not isinstance(data.get('Project'),str) or not _basename(data['Project']) or
            not isinstance(data.get('Positions'),list) or not isinstance(data.get('SourceFiles'),list) or
            not isinstance(data.get('DefineConstants'),list) or any(not isinstance(x,str) for x in data['DefineConstants']) or
            data['DefineConstants']!=sorted(set(data['DefineConstants'])) or
            not isinstance(data.get('ReferenceInputs'),list)):
        raise ValueError('Invalid external usage sidecar.')
    collector=ExternalUsageCollector(data.get('Catalog'),_owned_catalog=_owned_catalog)
    if data.get('Targets')!=list(collector._targets):
        raise ValueError('Target list must equal complete catalog members.')
    inputs=[_reference(r) for r in data['ReferenceInputs']]
    expected=sorted(r for r in inputs if 'global' in r[2])
    observed=sorted(_reference(r['DefiningReference']) for r in collector.catalog['References'])
    if expected!=observed:
        raise ValueError('Sidecar catalog/physical reference evidence differs.')
    if any('global' not in r[2] for r in inputs) and (any(
            'ForwardingChains' in row or 'ForwardingChains' in (row.get('ReturnTypeIdentity') or {}) or
            'ForwardingChains' in (row.get('CultureTypeIdentity') or {})
            for row in collector.catalog['Members']) or any(
                'ForwardingChains' in row for graph in ('Hierarchy','QualifierHierarchy') for row in
                collector.catalog.get(graph,{}).get('Owners',{}).values())):
        raise ValueError('Forwarded proof cannot use an alias-only compiler reference universe.')
    files={_file(f) for f in data['SourceFiles']}
    if len(files)!=len(data['SourceFiles']) or list(sorted(files))!=data['SourceFiles']:
        raise ValueError('Invalid source file inventory.')
    coanchors=_validate_indexer_coanchors(data,collector,files)
    for row in data['Positions']:
        if not isinstance(row,dict) or set(row)!= {'File','Line','Column','Operation','TargetId'}:
            raise ValueError('Invalid usage row shape.')
        target=row['TargetId']
        if type(target) is not int or not 0<=target<len(collector._targets) or row['File'] not in files:
            raise ValueError('Unknown usage target or source file.')
        coordinate=(row['File'],row['Line'],row['Column'])
        collector._record_target(target,*coordinate,row['Operation'],_allowed=coanchors.get(coordinate))
    if any(collector._coordinates.get(key)!=records for key,records in coanchors.items()):
        raise ValueError('Indexer coanchor proof does not cover exactly its emitted edges.')
    if len(collector._edges)!=len(data['Positions']):
        raise ValueError('Duplicate external usage.')
    return collector


def query_usage(data,sha256,mvid,token,kind,owner):
    collector=validate_sidecar(data)
    if (not _hash(sha256) or not _mvid(mvid) or kind not in ('Method','Property') or
            not _token(token,0x06 if kind=='Method' else 0x17) or not _query_owner(owner,kind)):
        raise ValueError('Full valid exact member identity required.')
    target=collector._ids.get((sha256,mvid,token,kind,owner))
    if target is None:
        return {'Status':'not_cataloged','Coverage':COVERAGE,'Target':None,'Positions':[]}
    positions=[r for r in data['Positions'] if r['TargetId']==target]
    return {'Status':'observed_matches' if positions else 'cataloged_zero_observed',
            'Coverage':COVERAGE,'Target':data['Targets'][target],'Positions':positions}


def query_group(data,owner,name):
    collector=validate_sidecar(data)
    if not _query_owner(owner) or not _identifier(name,MEMBER):
        raise ValueError('Exact requested owner/member group required.')
    rows=collector.members(owner,name)
    if rows:
        return {'Status':'cataloged','Coverage':COVERAGE,'Members':list(rows)}
    reason=collector.unresolved.get((owner,name))
    return {'Status':'unresolved_catalog_group' if reason else 'not_cataloged',
            'Coverage':COVERAGE,'Reason':reason,'Members':[]}
