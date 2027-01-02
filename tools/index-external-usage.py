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
    parser.add_argument('--member',action='append',default=[],help='OWNER::MEMBER; repeat')
    parser.add_argument('--request-plan',type=Path,help='Current external request-plan JSON; exact source and evaluated evidence must match')
    parser.add_argument('--prior-requests',type=Path,action='append',default=[],help='Reuse only mandatory OWNER::MEMBER names from a prior request-plan JSON (repeat; not binding evidence)')
    parser.add_argument('--inherit-plan',action='store_true',help='Opt in to inheritance proof for every current/prior planned member name except constructors')
    parser.add_argument('--output',type=Path,required=True,help='New external sidecar JSON; no overwrite')
    parser.add_argument('--model-cache',type=Path,help='Reuse trusted local syntax and exact CLR metadata models; semantic bindings are rebuilt')
    parser.add_argument('--resolve-forwarders',action='store_true',help='Opt in to exact forwarding chains')
    parser.add_argument('--nominal-properties',action='store_true',help='Opt in to exact nominal property type declarations')
    parser.add_argument('--inherit-property',action='append',default=[],help='Requested property name for exact inheritance lookup; repeat')
    parser.add_argument('--inherit-method',action='append',default=[],help='Requested ordinary method name for exact inheritance lookup; repeat')
    parser.add_argument('--indexers',action='store_true',help='Opt in to exact directly declared indexer groups')
    parser.add_argument('--qualifier-ancestry',action='store_true',help='Opt in to exact ancestor absence for simple static qualifiers')
    parser.add_argument('--generic-properties',action='store_true',help='Opt in to exact closed generic Count/Capacity property definitions')
    parser.add_argument('--generic-methods',action='store_true',help='Opt in to exact closed generic Add/Remove/Contains method definitions')
    parser.add_argument('--nested-methods',action='store_true',help='Opt in to one exact nested instance method with nominal class formal')
    parser.add_argument('--linq-extensions',action='store_true',help='Opt in to exact Enumerable.Where and Select overloads')
    parser.add_argument('--generic-indexers',action='store_true',help='Opt in to exact closed generic Item indexer definitions and scalar keys')
    parser.add_argument('--trace-positions',type=Path,help='Optional input JSON list of exact File/Line/Column property anchors (max 16)')
    parser.add_argument('--trace-output',type=Path,help='New bounded property proof trace JSON; no source text')
    parser.add_argument('--constructor-arity',action='store_true',help='Opt in to direct exact constructor arities without omitted competitors')
    parser.add_argument('--attribute-constructors',action='store_true',help='Opt in to exact member attribute constructor Read edges (requires --qualifier-ancestry)')
    parser.add_argument('--constructor-enum',action='append',default=[],help='Explicit CLI enum type for exact constructor arguments')
    args=parser.parse_args()
    if bool(args.trace_positions)!=bool(args.trace_output):
        parser.error('--trace-positions and --trace-output must be supplied together')
    requests={}
    try:
        from csharp_external_request_plan import read_requests
        plan=read_requests(args.request_plan) if args.request_plan else None
        # A previous plan is explicitly a list of required requests, exactly
        # like repeated --member. Do not reuse its input/identity claims.
        # Only the strict current plan participates in the evidence gate.
        planned=list(plan['Requests']) if plan is not None else []
        for path in args.prior_requests:
            planned.extend(read_requests(path)['Requests'])
        if args.inherit_plan and plan is None and not args.prior_requests:
            raise ValueError('--inherit-plan requires --request-plan or --prior-requests.')
        for item in args.member+planned:
            owner,separator,name=item.partition('::')
            if not separator:
                raise ValueError('--member requires OWNER::MEMBER')
            requests.setdefault(owner,set()).add(name)
        if not requests:
            raise ValueError('--member, --request-plan or --prior-requests is required.')
        if args.inherit_plan:
            args.inherit_property.extend(sorted({request.partition('::')[2] for request in planned} - {'.ctor'}))
        if args.output.exists() or args.output.is_symlink() or args.output.parent.is_symlink():
            raise ValueError('Output must be a new ordinary file.')
        if args.trace_output is not None and (args.trace_output.exists() or args.trace_output.is_symlink() or
                args.trace_output.parent.is_symlink() or args.trace_output.resolve()==args.output.resolve()):
            raise ValueError('Trace output must be a distinct new ordinary file.')
        project=args.project.resolve()
        model_cache=args.model_cache.absolute() if args.model_cache else None
        if model_cache is not None and (model_cache.is_symlink() or model_cache.resolve().is_relative_to(project.parent)
                or model_cache.resolve()==args.msbuild_json.resolve() or model_cache.resolve()==args.output.resolve() or args.trace_output is not None and
                   model_cache.resolve()==args.trace_output.resolve()):
            raise ValueError('Keep the model cache outside the checkout and outputs; do not use a symbolic link.')
        collector=collector_from_evidence(project,args.msbuild_json.resolve(),requests,
                                          inheritance_names=args.inherit_property+args.inherit_method,nominal_properties=args.nominal_properties,
                                          resolve_forwarders=args.resolve_forwarders,indexers=args.indexers,qualifier_ancestry=args.qualifier_ancestry,generic_properties=args.generic_properties,generic_methods=args.generic_methods,linq_extensions=args.linq_extensions,nested_methods=args.nested_methods,generic_indexers=args.generic_indexers,constructor_arity=args.constructor_arity,attribute_constructors=args.attribute_constructors,constructor_enums=args.constructor_enum)
        if plan is not None:
            evidence=collector._evidence
            if any(plan.get(key)!=evidence[evidence_key] for key,evidence_key in (
                    ('CandidateSourceCommit','SourceCommit'),('CandidateSourceFingerprint','SourceFingerprint'),
                    ('EvidenceSha256','EvidenceSha256'))):
                raise ValueError('External request plan inputs changed; regenerate the plan.')
        if args.trace_positions is not None:
            from csharp_external_property_trace import PropertyTrace
            collector.property_trace=PropertyTrace.from_path(args.trace_positions)
        value=build_index(project,args.msbuild_json.resolve(),external_usage=collector,model_cache=model_cache)
        if args.trace_output is not None:
            collector.property_trace.write(args.trace_output,value)
        raw=(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf8')
        with args.output.open('xb') as stream:
            stream.write(raw)
    except (OSError,ValueError,TypeError,KeyError,IndexError) as error:
        parser.error(str(error))
    print(json.dumps({'Targets':len(value['Targets']),'Positions':len(value['Positions']),
                      'UnresolvedGroups':len(value['Catalog']['Unresolved']),'Coverage':value['Coverage'],
                      **({'ModelCache':collector.model_cache_stats,'MetadataCache':collector.metadata_cache_stats} if model_cache is not None else {}),
                      'TimingsSeconds':collector.timings}))


if __name__=='__main__':
    main()
