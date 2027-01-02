"""Read-only exact FindUsage session over one validated immutable sidecar snapshot.

A caller may pin the exact sidecar bytes with a trusted SHA-256. This verifies
snapshot identity, not the provenance or semantic completeness of its creator.
No implicit source refresh or overload aggregation. Optional separately pinned
compact query projections are generated only from fully validated sidecars.
"""
import copy
import hashlib
import json
from pathlib import Path

from csharp_external_usage import (COVERAGE, MEMBER, OWNER, _hash, _identifier,
                                   _mvid, _token, _query_owner, _validate_sidecar)


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('Duplicate JSON field in query input.')
        obj[key] = value
    return obj


def read_json(raw):
    def invalid(value):
        raise ValueError('Non-finite JSON value is unsupported.')
    return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=invalid)


LOOKUP_FORMAT = 'ExternalMemberUsageLookup/v1'


def _pin(raw, expected_sha256, label, required=False):
    digest=hashlib.sha256(raw).hexdigest()
    if (required or expected_sha256 is not None) and (
            not _hash(expected_sha256) or digest != expected_sha256):
        raise ValueError(label+' SHA-256 differs from the requested snapshot.')
    return digest


def _validation_engine():
    # Cache provenance must match the validators that originally accepted
    # the complete sidecar, including the intentionally removed graphs.
    digest=hashlib.sha256(LOOKUP_FORMAT.encode())
    for name in ('csharp_external_query.py','csharp_external_usage.py','csharp_external_catalog.py',
                 'csharp_external_inherited.py','csharp_external_linq_binding.py','csharp_external_trim.py',
                 'csharp_external_property_binding.py','csharp_external_resource_lookup.py'):
        digest.update(name.encode())
        digest.update(Path(__file__).with_name(name).read_bytes())
    return digest.hexdigest()


def build_lookup(sidecar_path, output_path, expected_sha256):
    """Publish an immutable, independently pinned query-only projection."""
    output=Path(output_path)
    if output.exists() or output.is_symlink() or output.parent.is_symlink():
        raise ValueError('Lookup output must be a new ordinary file.')
    raw=Path(sidecar_path).read_bytes()
    original_sha=_pin(raw,expected_sha256,'Sidecar',required=True)
    data=read_json(raw)
    _validate_sidecar(data,_owned_catalog=True)
    # Both graphs were independently validated above. Query group and
    # identity/position results never depend on either graph's entries.
    # Keep the qualifier graph when the catalog format explicitly requires
    # it (attribute or enum constructor mode); never weaken a catalog constraint.
    data['Catalog'].pop('Hierarchy',None)
    if (data['Catalog'].get('AttributeConstructors') is not True and
            not data['Catalog'].get('ConstructorEnumTypes')):
        data['Catalog'].pop('QualifierHierarchy',None)
    # Target list equality was just verified. It is redundant in the
    # projection; reconstruct it from the identical catalog member list.
    data.pop('Targets')
    lookup={'Format':LOOKUP_FORMAT,'SidecarSha256':original_sha,
            'ValidationEngineSha256':_validation_engine(),'Projection':data}
    # Validate the actual projected data too, without publishing a malformed
    # lookup if a present/future catalog mode depends on the omitted graphs.
    data['Targets']=list(data['Catalog']['Members'])
    _validate_sidecar(data,_owned_catalog=True)
    data.pop('Targets')
    result=(json.dumps(lookup,sort_keys=True,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf8')
    with output.open('xb') as stream:
        stream.write(result)
    return {'Format':'ExternalMemberUsageLookupBuild/v1','SidecarSha256':original_sha,
            'LookupSha256':hashlib.sha256(result).hexdigest(),'SidecarBytes':len(raw),
            'LookupBytes':len(result),'Targets':len(data['Catalog']['Members']),
            'Positions':len(data['Positions'])}


class ExternalUsageSession:
    """Validate once, index immutable snapshot by exact target and catalog group.

    Calls return copies. Reopen for a new snapshot; old sessions intentionally
    remain pinned to the bytes they originally validated.
    """
    def __init__(self, raw, expected_sha256=None):
        if type(raw) is not bytes:
            raise ValueError('Immutable sidecar bytes required.')
        self._sha256 = _pin(raw,expected_sha256,'Sidecar')
        self._load(read_json(raw))

    def _load(self,data):
        self._collector = _validate_sidecar(data, _owned_catalog=True)
        self._positions = [[] for _ in self._collector._targets]
        for row in data['Positions']:
            self._positions[row['TargetId']].append(row)
        self._snapshot = {key: data[key] for key in
                          ('SourceCommit', 'SourceFingerprint', 'CompilationFingerprint', 'EvidenceSha256', 'Project')}

    @classmethod
    def open(cls, path, expected_sha256=None):
        return cls(Path(path).read_bytes(), expected_sha256)

    @classmethod
    def open_lookup(cls, sidecar_path, lookup_path, expected_sha256, expected_lookup_sha256):
        # The original bytes are still hashed and pinned on every open.
        # Read both immutable snapshots before trusting any projection field.
        original_sha=_pin(Path(sidecar_path).read_bytes(),expected_sha256,'Sidecar',required=True)
        raw=Path(lookup_path).read_bytes()
        _pin(raw,expected_lookup_sha256,'Lookup',required=True)
        lookup=read_json(raw)
        if (not isinstance(lookup,dict) or set(lookup)!={'Format','SidecarSha256','ValidationEngineSha256','Projection'} or
                lookup['Format']!=LOOKUP_FORMAT or lookup['SidecarSha256']!=original_sha or
                lookup['ValidationEngineSha256']!=_validation_engine()):
            raise ValueError('Lookup snapshot or validation engine differs; rebuild the lookup.')
        data=lookup['Projection']
        if (not isinstance(data,dict) or 'Targets' in data or not isinstance(data.get('Catalog'),dict) or
                not isinstance(data['Catalog'].get('Members'),list) or 'Hierarchy' in data['Catalog'] or
                'QualifierHierarchy' in data['Catalog'] and data['Catalog'].get('AttributeConstructors') is not True and
                not data['Catalog'].get('ConstructorEnumTypes')):
            raise ValueError('Invalid compact external usage projection.')
        data['Targets']=list(data['Catalog']['Members'])
        result=cls.__new__(cls)
        result._sha256=original_sha
        result._load(data)
        return result

    @property
    def snapshot(self):
        return dict(self._snapshot, SidecarSha256=self._sha256)

    def usage(self, sha256, mvid, token, kind, owner):
        if (not _hash(sha256) or not _mvid(mvid) or kind not in ('Method','Property') or
                not _token(token,0x06 if kind=='Method' else 0x17) or not _query_owner(owner,kind)):
            raise ValueError('Full valid exact member identity required.')
        target = self._collector._ids.get((sha256,mvid,token,kind,owner))
        if target is None:
            return {'Status':'not_cataloged','Coverage':COVERAGE,'Target':None,'Positions':[]}
        positions = self._positions[target]
        return {'Status':'observed_matches' if positions else 'cataloged_zero_observed',
                'Coverage':COVERAGE,'Target':copy.deepcopy(self._collector._targets[target]),
                'Positions':copy.deepcopy(positions)}

    def group(self, owner, name):
        if not _query_owner(owner) or not _identifier(name,MEMBER):
            raise ValueError('Exact requested owner/member group required.')
        rows = self._collector.members(owner,name)
        if rows:
            return {'Status':'cataloged','Coverage':COVERAGE,'Members':list(rows)}
        reason = self._collector.unresolved.get((owner,name))
        return {'Status':'unresolved_catalog_group' if reason else 'not_cataloged',
                'Coverage':COVERAGE,'Reason':reason,'Members':[]}

    def batch(self, requests):
        if not isinstance(requests,list) or not requests:
            raise ValueError('Batch must be a nonempty JSON array.')
        results = []
        for request in requests:
            if not isinstance(request,dict):
                raise ValueError('Batch query must be an object.')
            if set(request)=={'member'} and isinstance(request['member'],str):
                owner,sep,name = request['member'].partition('::')
                if not sep:
                    raise ValueError('Group requires OWNER::MEMBER.')
                results.append(self.group(owner,name))
            elif set(request)=={'sha256','mvid','token','kind','owner'}:
                results.append(self.usage(**request))
            else:
                raise ValueError('Batch query must be a group or full exact identity.')
        return {'Format':'ExternalMemberUsageBatch/v1','Coverage':COVERAGE,
                'Snapshot':self.snapshot,'Results':results}
