"""Exact opt-in resolution of top-level CLI exported type forwarder chains.

Resolution is independent of Roslyn and consumes only already decoded
physical reference identities. Every observed global facade for the owner
must lead to the same uniquely defined concrete reference; unknown, missing,
alias-only, interop, ambiguous, retargetable and cyclic chains abstain.
"""
import re


def _assembly_key(identity):
    # Defining Assembly tables store a full public key while AssemblyRef
    # tables normally store its token. The PublicKey bit is not a different
    # assembly identity. Retargetable/content-type identities are unsupported.
    if not isinstance(identity,dict):
        return None
    flags=identity.get('flags')
    if type(flags) is not int or flags & 0xf00:
        return None
    name,version,culture,token=(identity.get(k) for k in ('name','version','culture','public_key_token'))
    if (not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_.-]+',name) or
            not isinstance(version,str) or not re.fullmatch(r'\d+(?:\.\d+){3}',version) or
            any(int(v)>65535 for v in version.split('.')) or
            not isinstance(culture,str) or not re.fullmatch(r'[A-Za-z0-9_-]+',culture) or
            token is not None and (not isinstance(token,str) or not re.fullmatch(r'[0-9a-f]{16}',token))):
        return None
    return name,version,culture,token


def resolve_forwarded_owner(parsed,owner,alias_only=False):
    """Return (reference, declaration groups, chain proof) or abstain reason."""
    if alias_only:
        return None,'forwarding_alias_scope_unsupported'
    definitions=[i for i,(_,p) in enumerate(parsed) if owner in p['defined']]
    starts=[i for i,(_,p) in enumerate(parsed) if owner in p['forwarded']]
    if len(definitions)!=1:
        return None,'forwarding_ambiguous_or_missing_definition'
    if not starts:
        return None,'forwarding_no_observed_facade'
    concrete=definitions[0]
    identities,names={},{}
    for i,(_,payload) in enumerate(parsed):
        identity=_assembly_key(payload['assembly'])
        if identity is not None:
            identities.setdefault(identity,[]).append(i)
        name=payload['assembly'].get('name')
        if isinstance(name,str):
            names.setdefault(name.casefold(),[]).append(i)
    chains=[]
    for start in starts:
        current=start
        seen=set()
        path=[]
        while current not in seen and len(seen)<64:
            reference,payload=parsed[current]
            ref=reference['DefiningReference']
            key=_assembly_key(payload['assembly'])
            if (key is None or identities.get(key)!=[current] or names.get(key[0].casefold())!=[current] or
                    ref['Aliases']!=['global'] or
                    ref['EmbedInteropTypes'] or not reference['ModuleMvid']):
                return None,'forwarding_ambiguous_or_unsupported_reference'
            seen.add(current)
            path.append(reference)
            defines=owner in payload['defined']
            forwards=owner in payload['forwarded']
            if defines:
                if forwards or current!=concrete or len(path)<2:
                    return None,'forwarding_conflicting_definition'
                chains.append(path)
                break
            if not forwards:
                return None,'forwarding_broken_chain'
            assembly=payload.get('forwarded_targets',{}).get(owner)
            target=_assembly_key(assembly)
            if target is None:
                return None,'forwarding_unsupported_export'
            candidates=identities.get(target,())
            if len(candidates)!=1:
                return None,'forwarding_ambiguous_or_missing_assembly'
            current=candidates[0]
        else:
            return None,'forwarding_cycle_or_depth'
    if len(chains)!=len(starts):
        return None,'forwarding_incomplete_chain'
    chains.sort(key=lambda path:(path[0]['AssemblyIdentity'],path[0]['ModuleMvid'],
                                 path[0]['DefiningReference']['Sha256']))
    via=sorted({reference['AssemblyIdentity'] for path in chains for reference in path[:-1]})
    ref,payload=parsed[concrete]
    return (ref,payload['defined'][owner],{'ForwardedVia':via,'ForwardingChains':chains}),None
