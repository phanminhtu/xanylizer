"""Optional exact public external class member ancestry.

A direct declaration name, including an inaccessible/unsupported one, is
a hard blocker. Source names, ambiguous owners, unresolved forwarders,
unknown base identities and opaque declarations are never guessed. Explicit
forwarder resolution uses only independently converged physical chains.
"""
from csharp_external_catalog import OWNER, MEMBER, NESTED_OWNER, _assembly_display, _exact_nested_definition


def make_hierarchy(parsed, names, allow_nested=False, alias_only=False, resolve_forwarders=False, forwarding_cache=None):
    owners, blocked, forwarded = {}, set(), set()
    identity_counts = {}
    for reference, _ in parsed:
        identity = reference['AssemblyIdentity']
        identity_counts[identity] = identity_counts.get(identity, 0) + 1
    for reference, payload in parsed:
        forwarded.update(payload['hierarchy_forwarded'])
        blocked.update(owner for owner in payload['hierarchy_blocked'] if allow_nested or '+' not in owner)
        for owner, info in payload['hierarchy'].items():
            nested = None
            if NESTED_OWNER.fullmatch(owner):
                if not allow_nested:
                    continue
                nested = _exact_nested_definition(owner, reference, parsed, alias_only)
                if not nested:
                    blocked.add(owner)
                    continue
            # AssemblyRef identity must select one physical reference.
            # Even disjoint type inventories from the same assembly
            # identity cannot prove which physical input the CLR chose.
            if identity_counts[reference['AssemblyIdentity']] != 1:
                blocked.add(owner)
                continue
            if owner in owners:
                blocked.add(owner)
                continue
            base = info.get('base')
            owners[owner] = {'AssemblyIdentity': reference['AssemblyIdentity'],
                             'ModuleMvid': reference['ModuleMvid'],
                             'ReferenceSha256': reference['DefiningReference']['Sha256'],
                             'DeclaredNames': sorted(set(info['declared']) & set(names)),
                             'Base': {'MetadataOwner': base['owner'],
                                      'AssemblyIdentity': _assembly_display(base['assembly']),
                                      'SameModule': base['same_module']} if base else None}
            if nested:
                owners[owner].update(nested)
    for owner in blocked | forwarded:
        owners.pop(owner, None)
    graph={'Format': 'ExternalClassHierarchy/v1', 'Names': sorted(names),
            'Owners': owners, 'BlockedOwners': sorted(blocked), 'ForwardedOwners': sorted(forwarded)}
    if resolve_forwarders and not alias_only:
        return _extend_forwarded_hierarchy(graph,parsed,names,alias_only,forwarding_cache)
    return graph


def make_qualifier_hierarchy(parsed, names, resolve_forwarders=False, alias_only=False, forwarding_cache=None):
    """Exact absence graph, including only independently converged facades."""
    graph = make_hierarchy(parsed, names)
    excluded={reference['DefiningReference']['Sha256'] for reference,_ in parsed
              if reference['DefiningReference']['EmbedInteropTypes'] or 'global' not in reference['DefiningReference']['Aliases']}
    for owner,row in list(graph['Owners'].items()):
        if row['ReferenceSha256'] in excluded:
            graph['Owners'].pop(owner)
            graph['BlockedOwners'].append(owner)
    graph['BlockedOwners']=sorted(set(graph['BlockedOwners']))
    if not resolve_forwarders or alias_only:
        return graph
    return _extend_forwarded_hierarchy(graph,parsed,names,alias_only,forwarding_cache)


def _extend_forwarded_hierarchy(graph,parsed,names,alias_only,forwarding_cache):
    """Only independently converged top-level facade chains; never guess bases."""
    from csharp_external_forwarders import resolve_forwarded_owner
    cache=forwarding_cache if forwarding_cache is not None else {}
    remaining = set(graph['ForwardedOwners'])
    blocked = set(graph['BlockedOwners'])
    # Avoid quadratic copying of complete declaration catalogs. Project
    # only the per-owner identity/forwarder evidence required by resolver.
    candidates = {}
    exports = {ref['DefiningReference']['Sha256']: frozenset(payload['hierarchy_forwarded']) for ref,payload in parsed}
    for reference, payload in parsed:
        for owner, info in payload['hierarchy'].items():
            if owner in remaining and owner not in blocked:
                candidates.setdefault(owner, []).append((reference, info))
    for owner, definitions in candidates.items():
        if len(definitions) != 1:
            continue
        reference, info = definitions[0]
        if not OWNER.fullmatch(owner):
            continue
        if owner not in cache:
            projected = [(ref, {'assembly': payload['assembly'],
                                'defined': {owner:info} if ref == reference else {},
                                'forwarded': [owner] if owner in exports[ref['DefiningReference']['Sha256']] else [],
                                'forwarded_targets': payload.get('forwarded_targets', {})})
                         for ref, payload in parsed]
            cache[owner]=resolve_forwarded_owner(projected,owner,alias_only=alias_only)[0]
        resolved=cache[owner]
        if not resolved or resolved[0] != reference:
            continue
        base = info.get('base')
        graph['Owners'][owner] = {'AssemblyIdentity': reference['AssemblyIdentity'],
                                  'ModuleMvid': reference['ModuleMvid'],
                                  'ReferenceSha256': reference['DefiningReference']['Sha256'],
                                  'DeclaredNames': sorted(set(info['declared']) & set(names)),
                                  'Base': {'MetadataOwner': base['owner'],
                                           'AssemblyIdentity': _assembly_display(base['assembly']),
                                           'SameModule': base['same_module']} if base else None,
                                  **resolved[2]}
        remaining.remove(owner)
    graph['ForwardedOwners'] = sorted(remaining)
    return graph


def qualifier_ancestry_absent(graph, actual, name, source_types=()):
    """Absence along a complete assembly-scoped class path to Object."""
    if (not isinstance(graph,dict) or graph.get('Format')!='ExternalClassHierarchy/v1' or
            name not in graph.get('Names',()) or not isinstance(graph.get('Owners'),dict)):
        return False
    current, seen, previous = actual, set(), None
    while current not in seen and len(seen)<64:
        if current in source_types or current in graph.get('BlockedOwners',()) or current in graph.get('ForwardedOwners',()):
            return False
        row=graph['Owners'].get(current)
        if not isinstance(row,dict) or not isinstance(row.get('DeclaredNames'), list) or name in row['DeclaredNames']:
            return False
        identity=(row.get('AssemblyIdentity'),row.get('ModuleMvid'),row.get('ReferenceSha256'))
        if previous:
            base, prior=previous
            expected=base.get('AssemblyIdentity')
            if (base.get('SameModule') is True and identity!=prior or
                    expected!=identity[0] and (base.get('SameModule') is True or
                                               expected not in row.get('ForwardedVia',()))):
                return False
        if current=='System.Object':
            return row.get('Base') is None
        base=row.get('Base')
        if not isinstance(base,dict):
            return False
        seen.add(current)
        previous=base,identity
        current=base.get('MetadataOwner')
    return False


class ExternalPropertyHierarchy:
    """Resolve only requested exact declarations through a proved base chain."""

    def __init__(self, catalog, *, _validated=False):
        self.catalog = catalog
        self._validated = _validated
        self.hierarchy = catalog.get('Hierarchy')
        if not isinstance(self.hierarchy, dict) or self.hierarchy.get('Format') != 'ExternalClassHierarchy/v1':
            self.hierarchy = None
        self.groups = {}
        for row in catalog.get('Members', ()):
            self.groups.setdefault((row.get('MetadataOwner'), row.get('MetadataName')), []).append(row)
        self.references = set()
        for row in catalog.get('References', ()):
            ref = row.get('DefiningReference', {})
            if not ref.get('EmbedInteropTypes') and 'global' in ref.get('Aliases', ()):
                self.references.add((row.get('AssemblyIdentity'), row.get('ModuleMvid'), ref.get('Sha256')))
        self._blocked = frozenset(self.hierarchy['BlockedOwners']) | frozenset(self.hierarchy['ForwardedOwners']) if _validated and self.hierarchy else None
    def declaring_group(self, actual, name, source_types=()):
        h = self.hierarchy
        if (not h or not isinstance(actual, str) or not (OWNER.fullmatch(actual) or self.catalog.get('NominalProperties') is True and NESTED_OWNER.fullmatch(actual)) or
                not isinstance(name, str) or not MEMBER.fullmatch(name) or
                name not in h.get('Names', ()) or not isinstance(h.get('Owners'), dict)):
            return None
        current, seen = actual, set()
        previous = None
        while current not in seen and len(seen) < 64:
            if current in source_types or current.replace('+','.') in source_types or (current in self._blocked if self._blocked is not None else current in h.get('BlockedOwners', ()) or current in h.get('ForwardedOwners', ())):
                return None
            seen.add(current)
            owner = h['Owners'].get(current)
            if (not isinstance(owner, dict) or not self._validated and
                    ('ForwardingChains' in owner or 'ForwardedVia' in owner)):
                return None
            identity = (owner.get('AssemblyIdentity'), owner.get('ModuleMvid'), owner.get('ReferenceSha256'))
            if identity not in self.references:
                return None
            if previous is not None:
                base, prior = previous
                expected=base.get('AssemblyIdentity')
                if (base.get('SameModule') is True and identity != prior or
                        expected != identity[0] and (base.get('SameModule') is True or
                            not self._validated or expected not in owner.get('ForwardedVia',()))):
                    return None
            declared = owner.get('DeclaredNames')
            if not isinstance(declared, list) or any(not isinstance(x, str) for x in declared):
                return None
            if name in declared:
                # Nearest declaring class wins. An override or hiding
                # member not in the exact requested catalog cannot be
                # rebound to the older base symbol.
                groups = self.groups.get((current, name), ())
                if not groups:
                    return None
                for row in groups:
                    ref = row.get('DefiningReference', {})
                    if (row.get('Attribution') != 'exact' or
                            (row.get('AssemblyIdentity'), row.get('ModuleMvid'), ref.get('Sha256')) != identity):
                        return None
                return tuple(groups)
            base = owner.get('Base')
            if (not isinstance(base, dict) or not isinstance(base.get('MetadataOwner'), str) or
                    not OWNER.fullmatch(base['MetadataOwner']) or type(base.get('SameModule')) is not bool or
                    not isinstance(base.get('AssemblyIdentity'), str)):
                return None
            previous = base, identity
            current = base['MetadataOwner']
        return None

    def property(self, actual, name, source_types=()):
        groups = self.declaring_group(actual, name, source_types)
        if not groups or len(groups) != 1:
            return None
        row = groups[0]
        if (row.get('Kind') != 'Property' or row.get('IsStatic') is not False or
                row.get('ParameterTypes') != []):
            return None
        return row

    def method_group(self, actual, name, source_types=()):
        if isinstance(actual,str) and NESTED_OWNER.fullmatch(actual):
            return None
        groups = self.declaring_group(actual, name, source_types)
        # The nearest exact group must be complete even for an overload
        # with different arguments. Keep unsupported/private/static
        # competitors as blockers; do not jump to a lower base group.
        if (not groups or any(row.get('Kind') != 'Method' or row.get('Constructor') is True or
                              row.get('IsStatic') is not False or row.get('RequiredParameters') is not True
                              for row in groups)):
            return None
        return groups
