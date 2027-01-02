"""Rank bounded external declaration requests from independent syntax inventory.

Requests are candidates, not identities or FindUsage results. The existing exact
catalog and binder must independently prove every position.
"""
from collections import Counter, defaultdict
from contextlib import closing
from fractions import Fraction
import json
from pathlib import Path
import sqlite3
import struct
import subprocess

from csharp_assembly_types import assembly_types
from csharp_candidate_index import stable_digest
from csharp_external_catalog import MEMBER, OWNER, NESTED_OWNER, GENERIC_OWNER
from project_evidence import msbuild_evidence, pe_info


def candidate_names(path, project, max_names=128):
    """Use only indexed name/count/type columns; no source or payload reads."""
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
        # A directly accessed identifier may carry an explicit lexical type.
        # Do not use the root type of a chain (x.Child.Name != x.Name),
        # source-bound positions, conditionals, patterns, or implicit types.
        hints=defaultdict(Counter)
        for name,spelling,evidence,count in con.execute(
                "SELECT name,declared_type,type_evidence,COUNT(*) FROM candidates "
                "WHERE binding_status='unbound_candidate' AND anchor='matched' AND declared_type IS NOT NULL "
                "AND ((form IN ('member','indexer') AND expression_kind='identifier' AND type_mode='explicit' "
                "AND type_evidence IN ('local_candidate','parameter_candidate','field_candidate','foreach_candidate')) "
                "OR (form='member' AND type_evidence='qualified_receiver_syntax')) "
                "GROUP BY name,declared_type,type_evidence"):
            if name=='this[]':
                name='Item'
            if isinstance(name,str) and MEMBER.fullmatch(name):
                hints[name][(spelling,evidence)]+=count
    chosen=sorted(counts,key=lambda n:(-counts[n],n))[:max_names]
    return {name:counts[name] for name in chosen},meta,len(counts),{name:hints[name] for name in chosen}


def discover_groups(items,project,names,owner_prefixes=()):
    """Read exact evaluated global CLR bytes but publish only owner/name hints."""
    groups=defaultdict(set)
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
        if 'global' not in aliases or embed=='true':
            continue
        try:
            raw=path.read_bytes()
            if pe_info(raw)['format']!='managed_pe':
                raise ValueError('Expected managed CLI reference.')
            payload=assembly_types(raw,identity_requests={},identity_discovery_names=names)
        except (OSError,UnicodeError,struct.error,OverflowError,ValueError) as error:
            raise ValueError(f'Cannot discover declarations in {path.name}: {error}') from error
        for owner, members in payload['discovered'].items():
            if owner_prefixes and not any(owner==p or owner.startswith(p+'.') for p in owner_prefixes):
                continue
            for member in members:
                groups[member].add(owner)
    return groups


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


def plan(project,evaluated,candidates,max_groups=100,max_names=128,owner_prefixes=(),required=()):
    project=Path(project).resolve()
    if (type(max_groups) is not int or not 1<=max_groups<=1000 or
            type(max_names) is not int or not 1<=max_names<=512 or
            any(not isinstance(p,str) or not OWNER.fullmatch(p) for p in owner_prefixes)):
        raise ValueError('Invalid bounded planner options.')
    required=sorted(set(required))
    for value in required:
        owner,sep,name=value.partition('::')
        if not sep or not (OWNER.fullmatch(owner) or NESTED_OWNER.fullmatch(owner) or GENERIC_OWNER.fullmatch(owner)) or not MEMBER.fullmatch(name):
            raise ValueError('Required groups must be OWNER::MEMBER.')
    evidence=msbuild_evidence(evaluated,project)
    if 'ReferencePath' not in evidence['items']:
        raise ValueError('Evaluated ReferencePath required.')
    data=json.loads(Path(evaluated).read_bytes())
    names,meta,total_names,hints=candidate_names(candidates,project,max_names)
    from csharp_preprocessor import symbol_names
    if sorted(symbol_names(evidence['properties'].get('DefineConstants',''))) != sorted(meta['preprocessor_symbols']):
        raise ValueError('Candidate index preprocessor symbols differ from evaluated project.')
    groups=discover_groups(data['Items']['ReferencePath'],project,names,owner_prefixes)
    rows=[]
    for name,owners in groups.items():
        qualified,simple=receiver_hints(owners,hints[name])
        # Distribute unhinted occurrences as before. A simple spelling is
        # intentionally half-weighted: it may be an alias/source shadow.
        weighted=lambda owner: Fraction(qualified[owner])+Fraction(simple[owner],2)
        residual=max(Fraction(0),Fraction(names[name])-sum(weighted(o) for o in owners))
        for owner in owners:
            request=owner+'::'+name
            if request not in required:
                rows.append((weighted(owner)+residual/len(owners),names[name],len(owners),owner,name,request,
                             qualified[owner],simple[owner]))
    rows.sort(key=lambda r:(-r[0],-r[1],r[2],r[3],r[4]))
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
            'Ranking':'direct_receiver_spelling_then_distributed_name_frequency',
            'RequiredGroups':required,
            'Suggestions':[{'Request':r[5],'SyntaxCount':r[1],'CandidateOwners':r[2],
                            'QualifiedReceiverHints':r[6],'UniqueSimpleReceiverHints':r[7]} for r in selected],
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
