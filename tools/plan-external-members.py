#!/usr/bin/env python3
"""Plan bounded external member requests from an all-qualified syntax index."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from csharp_external_request_plan import plan

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--project',type=Path,required=True)
    p.add_argument('--msbuild-json',type=Path,required=True)
    p.add_argument('--candidates',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--max-groups',type=int,default=100)
    p.add_argument('--max-names',type=int,default=128)
    p.add_argument('--owner-prefix',action='append',default=[])
    p.add_argument('--member',action='append',default=[],help='Preserve existing explicit request; repeat')
    p.add_argument('--receiver-hints',type=Path,help='Optional same-snapshot source V2 receiver request hint sidecar')
    p.add_argument('--inherit-receiver-hints',action='store_true',
                   help='Project same-snapshot receiver hints through exact CLR class hierarchy')
    args=p.parse_args()
    try:
        if args.output.exists() or args.output.is_symlink() or args.output.parent.is_symlink():
            raise ValueError('Output must be a new ordinary file.')
        result=plan(args.project,args.msbuild_json,args.candidates,args.max_groups,args.max_names,
                    args.owner_prefix,args.member,receiver_hint_sidecar=args.receiver_hints,inherit_receiver_hints=args.inherit_receiver_hints)
        with args.output.open('x',encoding='utf8') as f:
            json.dump(result,f,sort_keys=True,separators=(',',':'))
            f.write('\n')
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error,subprocess.CalledProcessError) as error:
        p.error(str(error))

if __name__=='__main__':
    main()
