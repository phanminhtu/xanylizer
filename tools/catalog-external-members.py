#!/usr/bin/env python3
"""Emit an opt-in external declaration catalog; never write project indexes."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from csharp_external_catalog import external_member_catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, required=True,
                        help='Project location used only to resolve relative reference paths')
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--reference', action='append', help='Exact CLI reference DLL path; repeat')
    inputs.add_argument('--msbuild-json', type=Path, help='Evaluated MSBuild JSON with ReferencePath items')
    parser.add_argument('--member', action='append', required=True, help='OWNER::MEMBER; repeat')
    parser.add_argument('--nominal-properties', action='store_true', help='Opt in to exact nominal property type declarations')
    parser.add_argument('--resolve-forwarders', action='store_true',
                        help='Opt in to exact assembly-scoped top-level forwarding chain resolution')
    parser.add_argument('--inherit-property', action='append', default=[], help='Requested property name for exact inheritance lookup; repeat')
    parser.add_argument('--generic-properties', action='store_true', help='Opt in to exact generic Count/Capacity declarations')
    parser.add_argument('--generic-methods',action='store_true',help='Opt in to exact closed generic Add/Remove/Contains method definitions')
    parser.add_argument('--nested-methods',action='store_true',help='Opt in to one exact nested instance method with nominal class formal')
    parser.add_argument('--linq-extensions',action='store_true',help='Opt in to exact Enumerable.Where overloads')
    parser.add_argument('--generic-indexers',action='store_true',help='Opt in to exact closed generic Item indexer definitions and scalar keys')
    parser.add_argument('--constructor-arity',action='store_true',help='Opt in to direct exact constructor arities without omitted competitors')
    parser.add_argument('--qualifier-ancestry',action='store_true',help='Opt in to exact qualifier ancestry')
    parser.add_argument('--attribute-constructors',action='store_true',help='Opt in to exact member attribute constructor Read edges (requires --qualifier-ancestry)')
    parser.add_argument('--constructor-enum',action='append',default=[],help='Explicit CLI enum type for exact constructor arguments')
    args = parser.parse_args()
    requests = {}
    for item in args.member:
        owner, separator, name = item.partition('::')
        if not separator:
            parser.error('--member requires OWNER::MEMBER')
        requests.setdefault(owner, set()).add(name)
    try:
        if args.msbuild_json:
            evidence = json.loads(args.msbuild_json.read_text(encoding='utf-8-sig'))
            project = evidence.get('Properties', {}).get('MSBuildProjectFullPath')
            if not project or Path(project).resolve() != args.project.resolve():
                raise ValueError('MSBuild evidence project does not match --project.')
            items = evidence.get('Items', {}).get('ReferencePath')
            if not isinstance(items, list):
                raise ValueError('MSBuild evidence has no ReferencePath items.')
        else:
            items = [{'FullPath': path} for path in args.reference]
        result = external_member_catalog(items, args.project, requests, inheritance_names=args.inherit_property, nominal_properties=args.nominal_properties, resolve_forwarders=args.resolve_forwarders, qualifier_ancestry=args.qualifier_ancestry, generic_properties=args.generic_properties,generic_methods=args.generic_methods,linq_extensions=args.linq_extensions,nested_methods=args.nested_methods,generic_indexers=args.generic_indexers,constructor_arity=args.constructor_arity,attribute_constructors=args.attribute_constructors,constructor_enums=args.constructor_enum)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
