"""Rank bounded external declaration requests from independent syntax inventory.

Requests are candidates, not identities or FindUsage results. The existing exact
catalog and binder must independently prove every position.
"""
from collections import Counter, defaultdict
from contextlib import closing
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import subprocess

from csharp_assembly_types import assembly_types
from csharp_candidate_index import stable_digest
from csharp_external_catalog import MEMBER, OWNER, NESTED_OWNER, GENERIC_OWNER, _assembly_display
from project_evidence import msbuild_evidence, pe_info


def candidate_names(path, project):
    """Use only indexed name/count/type/role columns; never source or payload reads."""
    path=Path(path).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as con:
        con.execute('PRAGMA query_only=ON')
        con.execute('PRAGMA trusted_schema=OFF')
        con.execute('BEGIN')
        meta={k:json.loads(v) for k,v in con.execute('SELECT key,value FROM meta')}
        if (meta.get('format')!=2 or meta.get('model')!='PythonStructuralCandidates' or
                meta.get('complete') is not True or meta.get('include_external_names') is not True or
                meta.get('project_key')!=stable_digest([str(project.parent),project.name])):
            raise ValueError('Expected complete all-qualified-name candidate index for this project.')
        commit=subprocess.check_output(['git','-C',str(project.parent),'rev-parse','HEAD'],stderr=subprocess.PIPE).decode().strip()
        if meta.get('source_commit')!=commit:
            raise ValueError('Candidate index commit differs from the current project.')
        counts=Counter()
        for name,count in con.execute("SELECT name,COUNT(*) FROM candidates WHERE name IS NOT NULL AND "
                                      "binding_status!='lexical_local_candidate' GROUP BY name"):
            if name=='this[]':
                name='Item'
            if MEMBER.fullmatch(name) and name!='.ctor':
                counts[name]+=count
        role_enabled=meta.get('planning_prefix_context') is True
        markers=[]
        if role_enabled:
            for name,chain,depth,count in con.execute(
                    "SELECT name,planning_chain,planning_depth,COUNT(*) FROM candidates "
                    "WHERE binding_status='unbound_candidate' AND anchor='matched' AND operation='Read' "
                    "AND planning_chain IS NOT NULL GROUP BY name,planning_chain,planning_depth"):
                if valid_prefix_marker(name,chain,depth):
                    markers.append((name,chain,depth,count))
        # A directly accessed identifier may carry an explicit lexical type.
        # A qualified receiver spelling is only an advisory hint.
        hints=[]
        role_columns='planning_chain,planning_depth' if role_enabled else 'NULL,NULL'
        for name,spelling,evidence,chain,depth,count in con.execute(
                "SELECT name,declared_type,type_evidence,"+role_columns+",COUNT(*) FROM candidates "
                "WHERE binding_status='unbound_candidate' AND anchor='matched' AND declared_type IS NOT NULL "
                "AND ((form IN ('member','indexer') AND expression_kind='identifier' AND type_mode='explicit' "
                "AND type_evidence IN ('local_candidate','parameter_candidate','field_candidate','foreach_candidate')) "
                "OR (form='member' AND type_evidence='qualified_receiver_syntax')) "
                "GROUP BY name,declared_type,type_evidence,"+role_columns):
            if name=='this[]':
                name='Item'
            if isinstance(name,str) and MEMBER.fullmatch(name):
                hints.append((name,spelling,evidence,chain,depth,count))
    return counts,meta,markers,hints


_PREFIX_DISCOUNT=Fraction(31,32)


def valid_prefix_marker(name,chain,depth):
    if not isinstance(chain,str) or len(chain)>512 or not OWNER.fullmatch(chain):
        return False
    parts=chain.split('.')
    return type(depth) is int and 1<=depth<len(parts)<=32 and parts[depth-1]==name


def possible_prefix_types(chain,depth):
    parts=chain.split('.')
    # A type prefix must still be the receiver of at least one further member.
    return {'.'.join(parts[:n]) for n in range(max(2,depth),len(parts))}


def matches_prefix_type(name,chain,depth,types):
    return valid_prefix_marker(name,chain,depth) and bool(possible_prefix_types(chain,depth)&types)


def discovery_window(counts,markers,max_names):
    # Each potential prefix may reduce its own weight but cannot increase
    # it. The max_names-th largest lower bound safely limits the metadata
    # name scan before the witnessed prefix discounts are known.
    potential=Counter()
    for name,_,_,count in markers:
        potential[name]+=count
    lower={n:Fraction(c)-_PREFIX_DISCOUNT*potential[n] for n,c in counts.items()}
    if not lower:
        return set()
    boundary=sorted(lower,key=lambda n:(-lower[n],n))[min(max_names,len(lower))-1]
    threshold=lower[boundary]
    return {n for n,c in counts.items() if c>threshold or c==threshold and n<=boundary}


def discover_groups(items,project,names,owner_prefixes=(),prefix_types=(),*,reference_hashes=None,
                    hierarchy_names=(),hierarchy_inputs=None):
    """Read exact evaluated global CLR bytes but publish only owner/name hints."""
    groups=defaultdict(set)
    witnessed=Counter()
    seen={}
    for item in items:
        aliases=item.get('Aliases','') or ''
        if not isinstance(aliases,str):
            raise ValueError('Invalid reference aliases.')
        aliases=tuple(sorted({v.strip() for v in aliases.split(',') if v.strip()} or {'global'}))
        embed=str(item.get('EmbedInteropTypes','') or '').lower()
        if embed not in ('','true','false'):
            raise ValueError('Invalid EmbedInteropTypes.')
        path=(project.parent/(item.get('FullPath') or item['Identity'])).resolve()
        flags=aliases,embed=='true'
        if path in seen:
            if seen[path]!=flags:
                raise ValueError('Conflicting reference metadata.')
            continue
        seen[path]=flags
        if 'global' not in aliases:
            if hierarchy_inputs is not None:
                hierarchy_inputs['alias_only']=True
            continue
        if embed=='true' and reference_hashes is None and hierarchy_inputs is None:
            continue
        try:
            raw=path.read_bytes()
            if reference_hashes is not None:
                reference_hashes[str(path)]=hashlib.sha256(raw).hexdigest()
            if embed=='true' and hierarchy_inputs is None:
                continue
            if pe_info(raw)['format']!='managed_pe':
                raise ValueError('Expected managed CLI reference.')
            options=({'identity_hierarchy_names':hierarchy_names,'identity_forwarders':True,
                      'identity_qualifier_forwarders':True} if hierarchy_inputs is not None and hierarchy_names else {})
            payload=assembly_types(raw,identity_requests={},identity_discovery_names=names,
                                   identity_discovery_types=prefix_types,**options)
            if options:
                digest=reference_hashes[str(path)] if reference_hashes is not None else hashlib.sha256(raw).hexdigest()
                ref={'AssemblyIdentity':_assembly_display(payload['assembly']),
                     'ModuleMvid':payload['assembly']['module_mvid'],
                     'DefiningReference':{'FileName':path.name,'Sha256':digest,'Aliases':list(aliases),
                                          'EmbedInteropTypes':embed=='true'}}
                hierarchy_inputs['parsed'].append((ref,payload))
            if embed=='true':
                continue
        except (OSError,UnicodeError,struct.error,OverflowError,ValueError) as error:
            raise ValueError(f'Cannot discover declarations in {path.name}: {error}') from error
        witnessed.update(payload.get('discovered_types',()))
        for owner, members in payload['discovered'].items():
            if owner_prefixes and not any(owner==p or owner.startswith(p+'.') for p in owner_prefixes):
                continue
            for member in members:
                groups[member].add(owner)
    return groups,{owner for owner,count in witnessed.items() if count==1}


_KEYWORD_OWNERS = dict(zip(
    ('bool','byte','sbyte','short','ushort','int','uint','long','ulong','char','float','double','decimal','string','object'),
    ('Boolean','Byte','SByte','Int16','UInt16','Int32','UInt32','Int64','UInt64','Char','Single','Double','Decimal','String','Object')))


def receiver_hints(owners, hints):
    """Return qualified and unique-simple spelling counts, not resolutions.

    Even a fully qualified spelling is only evidence to prioritize a group.
    Aliases, source shadows and inheritance are still independently bound by
    the exact external collector. Never use a chain-root lexical type.
    """
    by_simple=defaultdict(set)
    for owner in owners:
        by_simple[owner.rsplit('.',1)[-1]].add(owner)
    qualified,simple=Counter(),Counter()
    for (spelling,evidence),count in hints.items():
        if not isinstance(spelling,str):
            continue
        global_name=spelling.startswith('global::')
        spelling=spelling.removeprefix('global::')
        if evidence!='qualified_receiver_syntax' and not global_name and spelling in _KEYWORD_OWNERS:
            spelling='System.'+_KEYWORD_OWNERS[spelling]
        if not OWNER.fullmatch(spelling):
            continue
        if spelling in owners and ('.' in spelling or global_name):
            qualified[spelling]+=count
        elif evidence!='qualified_receiver_syntax' and not global_name and '.' not in spelling:
            choices=by_simple[spelling]
            if len(choices)==1:
                simple[next(iter(choices))]+=count
    return qualified,simple


def plan(project,evaluated,candidates,max_groups=100,max_names=128,owner_prefixes=(),required=(),*,receiver_hint_sidecar=None,inherit_receiver_hints=False):
    project=Path(project).resolve()
    if (type(max_groups) is not int or not 1<=max_groups<=1000 or
            type(max_names) is not int or not 1<=max_names<=512 or
            any(not isinstance(p,str) or not OWNER.fullmatch(p) for p in owner_prefixes)):
        raise ValueError('Invalid bounded planner options.')
    if type(inherit_receiver_hints) is not bool or inherit_receiver_hints and receiver_hint_sidecar is None:
        raise ValueError('Inherited receiver hints require an explicit same-snapshot receiver hint sidecar.')
    required=sorted(set(required))
    for value in required:
        owner,sep,name=value.partition('::')
        if not sep or not (OWNER.fullmatch(owner) or NESTED_OWNER.fullmatch(owner) or GENERIC_OWNER.fullmatch(owner)) or not MEMBER.fullmatch(name):
            raise ValueError('Required groups must be OWNER::MEMBER.')
    evidence=msbuild_evidence(evaluated,project)
    if 'ReferencePath' not in evidence['items']:
        raise ValueError('Evaluated ReferencePath required.')
    data=json.loads(Path(evaluated).read_bytes())
    counts,meta,markers,hint_rows=candidate_names(candidates,project)
    from csharp_preprocessor import symbol_names
    if sorted(symbol_names(evidence['properties'].get('DefineConstants',''))) != sorted(meta['preprocessor_symbols']):
        raise ValueError('Candidate index preprocessor symbols differ from evaluated project.')
    eligible=discovery_window(counts,markers,max_names)
    proved={}
    source_collisions=set() if inherit_receiver_hints else None
    if receiver_hint_sidecar is not None:
        from csharp_external_receiver_hints import read_hints
        proved=read_hints(receiver_hint_sidecar,meta,evidence['sha256'],source_collisions=source_collisions)
        # Also prioritize the bounded top names with direct receiver proof.
        # This admits rarer real uses otherwise crowded out by qualifier or
        # source-only name counts. Still intersect exact declaration discovery.
        names_by_hint=Counter()
        for request,count in proved.items():
            owner,_,name=request.partition('::')
            if (name in counts and request not in required and
                    (inherit_receiver_hints or not owner_prefixes or any(owner==p or owner.startswith(p+'.') for p in owner_prefixes))):
                names_by_hint[name]+=count
        eligible.update(sorted(names_by_hint,key=lambda n:(-names_by_hint[n],n))[:max_names])
    possible=set()
    for name,chain,depth,_ in markers:
        if name in eligible:
            possible.update(possible_prefix_types(chain,depth))
    inherited={}
    if receiver_hint_sidecar is None:
        groups,witnessed=discover_groups(data['Items']['ReferencePath'],project,eligible,owner_prefixes,possible)
    else:
        reference_hashes={}
        hierarchy_names={request.partition('::')[2] for request in proved} & eligible if inherit_receiver_hints else set()
        hierarchy_inputs={'parsed':[],'alias_only':False} if hierarchy_names else None
        groups,witnessed=discover_groups(data['Items']['ReferencePath'],project,eligible,owner_prefixes,possible,
                                         reference_hashes=reference_hashes,hierarchy_names=hierarchy_names,
                                         hierarchy_inputs=hierarchy_inputs)
        # Verify that references used for the source proof are still those
        # actually read by discovery; the sidecar's bytes remain advisory.
        final_collisions=set() if inherit_receiver_hints else None
        if (read_hints(receiver_hint_sidecar,meta,evidence['sha256'],reference_hashes,
                       source_collisions=final_collisions)!=proved or
                final_collisions!=source_collisions):
            raise ValueError('Receiver request hints changed during planning.')
        if hierarchy_inputs:
            from csharp_external_receiver_hints import inherited_requests
            inherited=inherited_requests(proved,groups,hierarchy_inputs['parsed'],hierarchy_names,
                                         source_collisions,hierarchy_inputs['alias_only'])
    weight=lambda request: proved.get(request,0)+inherited.get(request,0)
    discovered_hint_counts={name:sum(weight(owner+'::'+name) for owner in owners
                                     if owner+'::'+name not in required) for name,owners in groups.items()}
    prefix_counts=Counter()
    for name,chain,depth,count in markers:
        if name in eligible and matches_prefix_type(name,chain,depth,witnessed):
            prefix_counts[name]+=count
    effective={n:Fraction(counts[n])-_PREFIX_DISCOUNT*prefix_counts[n] for n in eligible}
    chosen=sorted(eligible,key=lambda n:(-discovered_hint_counts.get(n,0),-effective[n],n))[:max_names]
    names={n:effective[n] for n in chosen}
    total_names=len(counts)
    hints=defaultdict(Counter)
    for name,spelling,hint_evidence,chain,depth,count in hint_rows:
        if name in names and not matches_prefix_type(name,chain,depth,witnessed):
            hints[name][(spelling,hint_evidence)]+=count
    rows=[]
    for name,owners in groups.items():
        if name not in names:
            continue
        qualified,simple=receiver_hints(owners,hints[name])
        # Distribute unhinted occurrences as before. A simple spelling is
        # intentionally half-weighted: it may be an alias/source shadow.
        weighted=lambda owner: Fraction(qualified[owner])+Fraction(simple[owner],2)
        residual=max(Fraction(0),Fraction(names[name])-sum(weighted(o) for o in owners))
        for owner in owners:
            request=owner+'::'+name
            if request not in required:
                rows.append((weighted(owner)+residual/len(owners),names[name],len(owners),owner,name,request,
                             qualified[owner],simple[owner],proved.get(request,0),inherited.get(request,0)))
    rows.sort(key=lambda r:(-(r[8]+r[9]),-r[8],-r[0],-r[1],r[2],r[3],r[4]))
    selected=rows[:max_groups]
    return {'Format':'ExternalMemberRequestPlan/v1',
            'Coverage':'ranked_declaration_candidates_not_usage',
            'CandidateSourceCommit':meta['source_commit'],'CandidateIndexDigest':meta['index_digest'],
            'CandidateSourceFingerprint':meta['source_fingerprint'],
            'CandidateFreshness':'indexed_snapshot_not_revalidated',
            'EvidenceSha256':evidence['sha256'],
            'TotalSyntaxNames':total_names,'ConsideredSyntaxNames':len(names),
            'CandidateGroups':len(rows),'Truncated':len(rows)>len(selected) or total_names>max_names,
            'OwnerPrefixes':list(owner_prefixes),
            'Ranking':(('proved_receiver_and_inherited_owner_then_' if inherit_receiver_hints else
                        'proved_receiver_owner_then_' if receiver_hint_sidecar is not None else '')+
                       ('direct_receiver_spelling_then_prefix_discounted_name_frequency' if meta.get('planning_prefix_context') is True
                        else 'direct_receiver_spelling_then_distributed_name_frequency')),
            'RequiredGroups':required,
            'Suggestions':[{'Request':r[5],'SyntaxCount':counts[r[4]],'CandidateOwners':r[2],
                            'QualifierPrefixHints':prefix_counts[r[4]],'EffectiveSyntaxCount':float(r[1]),
                            'QualifiedReceiverHints':r[6],'UniqueSimpleReceiverHints':r[7],
                            **({'ProvedReceiverOwnerHints':r[8]} if receiver_hint_sidecar is not None else {}),
                            **({'InheritedDeclaringOwnerHints':r[9]} if inherit_receiver_hints else {})}
                           for r in selected],
            'Requests':required+[r[5] for r in selected]}


def read_requests(path):
    """A plan is only a request list, never trusted proof of an edge."""
    path=Path(path)
    if path.stat().st_size>4*1024*1024:
        raise ValueError('External request plan exceeds size limit.')
    data=json.loads(path.read_bytes())
    if (not isinstance(data,dict) or data.get('Format')!='ExternalMemberRequestPlan/v1' or
            data.get('Coverage')!='ranked_declaration_candidates_not_usage' or
            not isinstance(data.get('Requests'),list) or not isinstance(data.get('RequiredGroups'),list) or
            not isinstance(data.get('Suggestions'),list) or len(data['Suggestions'])>1000 or
            any(not isinstance(r,dict) or not isinstance(r.get('Request'),str) for r in data['Suggestions']) or
            data['Requests']!=data['RequiredGroups']+[r['Request'] for r in data['Suggestions']] or
            any(not isinstance(r,str) for r in data['Requests']) or
            len(set(data['Requests']))!=len(data['Requests'])):
        raise ValueError('Invalid external member request plan.')
    return data
