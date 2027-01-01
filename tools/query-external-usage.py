#!/usr/bin/env python3
"""Query exact external identity (or discover exact catalog rows by group)."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from csharp_external_usage import query_group,query_usage


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sidecar',required=True,type=Path)
    parser.add_argument('--member',help='OWNER::MEMBER group discovery, without usage claims')
    parser.add_argument('--sha256')
    parser.add_argument('--mvid')
    parser.add_argument('--token',type=lambda x:int(x,0),help='Decimal or hex exact metadata token')
    parser.add_argument('--kind',choices=['Method','Property'])
    parser.add_argument('--owner')
    args=parser.parse_args()
    try:
        data=json.loads(args.sidecar.read_bytes())
        key=(args.sha256,args.mvid,args.token,args.kind,args.owner)
        if args.member is not None:
            if any(v is not None for v in key):
                raise ValueError('Group discovery and exact identity query are separate.')
            owner,sep,name=args.member.partition('::')
            if not sep:
                raise ValueError('--member requires OWNER::MEMBER')
            result=query_group(data,owner,name)
        else:
            result=query_usage(data,*key)
    except (OSError,ValueError,TypeError,KeyError,IndexError) as error:
        parser.error(str(error))
    print(json.dumps(result,sort_keys=True,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
