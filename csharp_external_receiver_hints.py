"""Advisory exact receiver-owner requests from already collected source V2 routes.

A resolved receiver is not a resolved member. Inheritance, overloads, static
lookup and extension dispatch may select another declaration. Hints are only a
planner priority input; the external catalog/binder remains independent.
"""
from collections import Counter,defaultdict
import hashlib
import json
from pathlib import Path

from csharp_external_catalog import MEMBER, OWNER

_FORMAT = 'ExternalReceiverRequestHints/v1'
_COVERAGE = 'receiver_owner_candidates_not_usage'
_PRIMITIVE = dict(zip(
    ('bool','byte','sbyte','short','ushort','int','uint','long','ulong','char','float','double','decimal','string','object'),
    ('Boolean','Byte','SByte','Int16','UInt16','Int32','UInt32','Int64','UInt64','Char','Single','Double','Decimal','String','Object')))


def _known_route(route):
    """Admit only direct value proofs and chains of those same routes.

    Deferred calls, unresolved static qualifiers, generic slots and inferred
    member groups are intentionally not reinterpreted by this collector.
    """
    if not isinstance(route, tuple) or len(route)!=2:
        return False
    kind, value=route
    if kind in ('type','member'):
        return True
    if kind in ('chain','element','iteration'):
        return _known_route(value[0])
    return False


def _external_owner(bindings,route,owner):
    if not _known_route(route):
        return None
    reference=bindings.receiver_reference(route,owner)
    if not reference or not isinstance(reference[1],str):
        return None
    value=reference[1]
    if value.startswith('external::'):
        target=value[10:]
    elif value.startswith('global::'):
        target=value[8:]
    elif value.startswith('#') and value[1:] in _PRIMITIVE:
        target='System.'+_PRIMITIVE[value[1:]]
    else:
        return None
    # Ordinary nongeneric/non-nested types only: planner discovery currently
    # does not enumerate generic/nested declarations. Never strip array
    # suffixes or use an element type for array member lookup.
    if (OWNER.fullmatch(target) and target in bindings.external_types and
            target not in bindings.types):
        return target
    return None


def receiver_request(bindings,route,owner,name):
    if not MEMBER.fullmatch(name) or name=='.ctor':
        return None
    target=_external_owner(bindings,route,owner)
    return target+'::'+name if target else None


def collect(bindings,calls,accesses,edges,early_calls=()):
    """Aggregate unresolved source routes, de-duplicated by occurrence.

    Reuse the normal already-collected source pass; this does not parse a
    document, read an assembly, inspect an oracle or change any source edge.
    """
    source_bound={(row[4],row[5],row[6]) for row in edges}
    candidates={}
    def add(site,request):
        if site in candidates and candidates[site]!=request:
            candidates[site]=None  # conflicting known routes abstain
        else:
            candidates[site]=request
    for request,file,line,column in early_calls:
        site=file,line,column
        if site not in source_bound:
            add(site,request)
    for rows in (calls,accesses):
        for route,spelling,owner,file,line,column,*_ in rows:
            site=file,line,column
            if site in source_bound:
                continue
            name=spelling.removeprefix('.')
            request=receiver_request(bindings,route,owner,name)
            if request:
                add(site,request)
    counts=Counter(request for request in candidates.values() if request)
    return [{'Request':request,'Count':count} for request,count in
            sorted(counts.items(),key=lambda row:(-row[1],row[0]))]


def document(manifest,manifest_bytes,evidence_sha256,hints,source_collisions=()):
    return {'Format':_FORMAT,'Coverage':_COVERAGE,
            'SourceCommit':manifest['SourceCommit'],'SourceFingerprint':manifest['SourceFingerprint'],
            'IndexDigest':hashlib.sha256(manifest_bytes).hexdigest(),
            'EvidenceSha256':evidence_sha256,
            'ReferenceAssemblyHashes':manifest['ReferenceAssemblies'],
            'SourceExternalTypeCollisions':sorted(n for n in source_collisions if OWNER.fullmatch(n)),
            'Suggestions':hints}


def read_hints(path,meta,evidence_sha256,reference_hashes=None,*,source_collisions=None):
    """Validate the exact indexed snapshot, not the meaning of a request."""
    path=Path(path)
    if path.stat().st_size>4*1024*1024:
        raise ValueError('Receiver request hints exceed size limit.')
    data=json.loads(path.read_bytes())
    if (not isinstance(data,dict) or data.get('Format')!=_FORMAT or data.get('Coverage')!=_COVERAGE or
            data.get('SourceCommit')!=meta['source_commit'] or
            data.get('SourceFingerprint')!=meta['source_fingerprint'] or
            data.get('IndexDigest')!=meta['index_digest'] or
            data.get('EvidenceSha256')!=evidence_sha256 or
            not isinstance(data.get('ReferenceAssemblyHashes'),dict) or
            reference_hashes is not None and data['ReferenceAssemblyHashes']!=reference_hashes or
            not isinstance(data.get('Suggestions'),list)):
        raise ValueError('Receiver request hints differ from indexed snapshot.')
    if source_collisions is not None:
        values=data.get('SourceExternalTypeCollisions')
        if (not isinstance(values,list) or any(not isinstance(n,str) or not OWNER.fullmatch(n) for n in values) or
                values!=sorted(set(values))):
            raise ValueError('Inherited receiver hints require a fresh sidecar with source collision evidence.')
        source_collisions.update(values)
    result={}
    for row in data['Suggestions']:
        if (not isinstance(row,dict) or set(row)!={'Request','Count'} or
                not isinstance(row['Request'],str) or type(row['Count']) is not int or row['Count']<1 or
                row['Request'] in result):
            raise ValueError('Invalid receiver request hint.')
        owner,sep,name=row['Request'].partition('::')
        if not sep or not OWNER.fullmatch(owner) or not MEMBER.fullmatch(name) or name=='.ctor':
            raise ValueError('Invalid receiver request hint group.')
        result[row['Request']]=row['Count']
    return result


def nearest_declaring_owner(graph,actual,name,source_collisions=()):
    """Request-only projection over an assembly-scoped exact class path.

    A closer declaration of any access/kind blocks farther owners, even if
    declaration discovery cannot publish that unsupported member group.
    """
    if (graph.get('Format')!='ExternalClassHierarchy/v1' or name not in graph.get('Names',()) or
            not OWNER.fullmatch(actual)):
        return None
    owners=graph['Owners']
    blocked=set(graph['BlockedOwners']) | set(graph['ForwardedOwners']) | set(source_collisions)
    current,previous,seen=actual,None,set()
    while current not in seen and len(seen)<64:
        row=owners.get(current)
        if current in blocked or not row:
            return None
        identity=(row.get('AssemblyIdentity'),row.get('ModuleMvid'),row.get('ReferenceSha256'))
        if not all(identity):
            return None
        if previous:
            base,prior=previous
            expected=base.get('AssemblyIdentity')
            if (type(base.get('SameModule')) is not bool or not expected or
                    base['SameModule'] and identity!=prior or
                    expected!=identity[0] and (base['SameModule'] or expected not in row.get('ForwardedVia',()))):
                return None
        if name in row['DeclaredNames']:
            return current if current!=actual else None
        if current=='System.Object':
            return None
        base=row.get('Base')
        if not isinstance(base,dict) or not isinstance(base.get('MetadataOwner'),str) or not OWNER.fullmatch(base['MetadataOwner']):
            return None
        seen.add(current)
        previous=base,identity
        current=base['MetadataOwner']
    return None


def inherited_requests(proved,groups,parsed,names,source_collisions=(),alias_only=False):
    """Reuse exact metadata hierarchy; retain only the hinted base closure.

    The ordinary declaration discovery supplies eligible public groups.
    Independently converged forwarder chains are allowed; unresolved ones
    and duplicate/blocked/interface/generic/nested/source owners abstain.
    The projected counts are request priorities, never FindUsage edges.
    """
    from csharp_external_inherited import make_qualifier_hierarchy
    active=[(owner,name,count) for request,count in proved.items()
            for owner,_,name in [request.partition('::')]
            if name in names and name in groups and owner not in groups[name]]
    if not active:
        return {}
    parents=defaultdict(set)
    for _,payload in parsed:
        for owner,row in payload['hierarchy'].items():
            base=row.get('base')
            if base and isinstance(base.get('owner'),str):
                parents[owner].add(base['owner'])
    # Restrict the existing forwarder resolver to relevant owners. Keep all
    # assemblies, ambiguous definitions, hidden/blocked owners and every
    # forwarder for those names so exact identity checks remain intact.
    pending={owner for owner,_,_ in active}
    closure=set()
    for _ in range(64):
        if not pending:
            break
        closure.update(pending)
        pending=set().union(*(parents.get(owner,set()) for owner in pending))-closure
    projected=[]
    for ref,payload in parsed:
        projected.append((ref,{**payload,
            'hierarchy':{n:r for n,r in payload['hierarchy'].items() if n in closure},
            'hierarchy_blocked':[n for n in payload['hierarchy_blocked'] if n in closure],
            'hierarchy_forwarded':[n for n in payload['hierarchy_forwarded'] if n in closure],
            'forwarded_targets':{n:r for n,r in payload.get('forwarded_targets',{}).items() if n in closure}}))
    graph=make_qualifier_hierarchy(projected,names,resolve_forwarders=True,alias_only=alias_only)
    counts=Counter()
    for owner,name,count in active:
        declaring=nearest_declaring_owner(graph,owner,name,source_collisions)
        if declaring and declaring in groups[name]:
            counts[declaring+'::'+name]+=count
    return dict(counts)
