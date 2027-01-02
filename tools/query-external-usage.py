#!/usr/bin/env python3
"""Query exact external identity (or discover exact catalog rows by group)."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from csharp_external_query import ExternalUsageSession,read_json,build_lookup


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sidecar',required=True,type=Path)
    parser.add_argument('--batch',type=Path,help='JSON array of group or full exact identity queries')
    parser.add_argument('--sidecar-sha256',help='Require exact trusted snapshot SHA-256')
    parser.add_argument('--build-lookup',type=Path,help='Create a new compact query projection from a fully verified sidecar; requires --sidecar-sha256')
    parser.add_argument('--lookup',type=Path,help='Use a trusted compact query projection; requires both trusted hashes')
    parser.add_argument('--lookup-sha256',help='Require exact lookup SHA-256 returned by the verified build')
    parser.add_argument('--member',help='OWNER::MEMBER group discovery, without usage claims')
    parser.add_argument('--sha256')
    parser.add_argument('--mvid')
    parser.add_argument('--token',type=lambda x:int(x,0),help='Decimal or hex exact metadata token')
    parser.add_argument('--kind',choices=['Method','Property'])
    parser.add_argument('--owner')
    args=parser.parse_args()
    try:
        key=(args.sha256,args.mvid,args.token,args.kind,args.owner)
        if args.build_lookup is not None:
            if (args.batch is not None or args.member is not None or any(v is not None for v in key) or
                    args.lookup is not None or args.lookup_sha256 is not None):
                raise ValueError('Lookup build and query options cannot be combined.')
            result=build_lookup(args.sidecar,args.build_lookup,args.sidecar_sha256)
            print(json.dumps(result,sort_keys=True,ensure_ascii=False,indent=2))
            return
        if bool(args.lookup)!=bool(args.lookup_sha256):
            raise ValueError('--lookup and --lookup-sha256 are required together.')
        session=(ExternalUsageSession.open_lookup(args.sidecar,args.lookup,args.sidecar_sha256,args.lookup_sha256)
                 if args.lookup is not None else ExternalUsageSession.open(args.sidecar,args.sidecar_sha256))
        if args.batch is not None:
            if args.member is not None or any(v is not None for v in key):
                raise ValueError('Batch and individual query arguments cannot be combined.')
            result=session.batch(read_json(args.batch.read_bytes()))
        elif args.member is not None:
            if any(v is not None for v in key):
                raise ValueError('Group discovery and exact identity query are separate.')
            owner,sep,name=args.member.partition('::')
            if not sep:
                raise ValueError('--member requires OWNER::MEMBER')
            result=session.group(owner,name)
        else:
            result=session.usage(*key)
    except (OSError,ValueError,TypeError,KeyError,IndexError) as error:
        parser.error(str(error))
    print(json.dumps(result,sort_keys=True,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
