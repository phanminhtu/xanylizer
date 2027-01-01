"""Read-only exact FindUsage session over one validated immutable sidecar snapshot.

A caller may pin the exact sidecar bytes with a trusted SHA-256. This verifies
snapshot identity, not the provenance or semantic completeness of its creator.
No persistent cache, implicit source refresh, or overload aggregation.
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


class ExternalUsageSession:
    """Validate once, index immutable snapshot by exact target and catalog group.

    Calls return copies. Reopen for a new snapshot; old sessions intentionally
    remain pinned to the bytes they originally validated.
    """
    def __init__(self, raw, expected_sha256=None):
        if type(raw) is not bytes:
            raise ValueError('Immutable sidecar bytes required.')
        self._sha256 = hashlib.sha256(raw).hexdigest()
        if expected_sha256 is not None and (not _hash(expected_sha256) or self._sha256 != expected_sha256):
            raise ValueError('Sidecar SHA-256 differs from the requested snapshot.')
        data = read_json(raw)
        self._collector = _validate_sidecar(data, _owned_catalog=True)
        self._positions = [[] for _ in self._collector._targets]
        for row in data['Positions']:
            self._positions[row['TargetId']].append(row)
        self._snapshot = {key: data[key] for key in
                          ('SourceCommit', 'SourceFingerprint', 'CompilationFingerprint', 'EvidenceSha256', 'Project')}

    @classmethod
    def open(cls, path, expected_sha256=None):
        return cls(Path(path).read_bytes(), expected_sha256)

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
