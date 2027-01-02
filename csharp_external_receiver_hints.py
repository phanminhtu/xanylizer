"""Advisory exact receiver-owner requests from already collected source V2 routes.

A resolved receiver is not a resolved member. Inheritance, overloads, static
lookup and extension dispatch may select another declaration. Hints are only a
planner priority input; the external catalog/binder remains independent.
"""
from collections import Counter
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


def document(manifest,manifest_bytes,evidence_sha256,hints):
    return {'Format':_FORMAT,'Coverage':_COVERAGE,
            'SourceCommit':manifest['SourceCommit'],'SourceFingerprint':manifest['SourceFingerprint'],
            'IndexDigest':hashlib.sha256(manifest_bytes).hexdigest(),
            'EvidenceSha256':evidence_sha256,
            'ReferenceAssemblyHashes':manifest['ReferenceAssemblies'],
            'Suggestions':hints}


def read_hints(path,meta,evidence_sha256,reference_hashes=None):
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
