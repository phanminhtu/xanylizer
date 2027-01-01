#!/usr/bin/env python3
"""Build an opt-in exact external member usage sidecar, without source V2 edits."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from csharp_external_usage import collector_from_evidence
from csharp_syntax_index import build_index


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',type=Path,required=True)
    parser.add_argument('--msbuild-json',type=Path,required=True)
    parser.add_argument('--member',action='append',required=True,help='OWNER::MEMBER; repeat')
    parser.add_argument('--output',type=Path,required=True,help='New external sidecar JSON; no overwrite')
    parser.add_argument('--resolve-forwarders',action='store_true',help='Opt in to exact forwarding chains')
    parser.add_argument('--nominal-properties',action='store_true',help='Opt in to exact nominal property type declarations')
    parser.add_argument('--inherit-property',action='append',default=[],help='Requested property name for exact inheritance lookup; repeat')
    parser.add_argument('--inherit-method',action='append',default=[],help='Requested ordinary method name for exact inheritance lookup; repeat')
    parser.add_argument('--indexers',action='store_true',help='Opt in to exact directly declared indexer groups')
    parser.add_argument('--qualifier-ancestry',action='store_true',help='Opt in to exact ancestor absence for simple static qualifiers')
    parser.add_argument('--generic-properties',action='store_true',help='Opt in to exact closed generic Count/Capacity property definitions')
    parser.add_argument('--generic-methods',action='store_true',help='Opt in to exact closed generic Add/Remove/Contains method definitions')
    parser.add_argument('--linq-extensions',action='store_true',help='Opt in to exact Enumerable.Where overloads')
    args=parser.parse_args()
    requests={}
    for item in args.member:
        owner,separator,name=item.partition('::')
        if not separator:
            parser.error('--member requires OWNER::MEMBER')
        requests.setdefault(owner,set()).add(name)
    try:
        if args.output.exists() or args.output.is_symlink() or args.output.parent.is_symlink():
            raise ValueError('Output must be a new ordinary file.')
        project=args.project.resolve()
        collector=collector_from_evidence(project,args.msbuild_json.resolve(),requests,
                                          inheritance_names=args.inherit_property+args.inherit_method,nominal_properties=args.nominal_properties,
                                          resolve_forwarders=args.resolve_forwarders,indexers=args.indexers,qualifier_ancestry=args.qualifier_ancestry,generic_properties=args.generic_properties,generic_methods=args.generic_methods,linq_extensions=args.linq_extensions)
        value=build_index(project,args.msbuild_json.resolve(),external_usage=collector)
        raw=(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf8')
        with args.output.open('xb') as stream:
            stream.write(raw)
    except (OSError,ValueError,TypeError,KeyError,IndexError) as error:
        parser.error(str(error))
    print(json.dumps({'Targets':len(value['Targets']),'Positions':len(value['Positions']),
                      'UnresolvedGroups':len(value['Catalog']['Unresolved']),'Coverage':value['Coverage'],
                      'TimingsSeconds':collector.timings}))


if __name__=='__main__':
    main()
