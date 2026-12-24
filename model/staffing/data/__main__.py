import argparse
from pathlib import Path
from .store import build, verify

p = argparse.ArgumentParser()
sub = p.add_subparsers(dest="action",required=True)
b = sub.add_parser("build")
b.add_argument("--config",type=Path,required=True)
b.add_argument("--output",type=Path,required=True)
sub.add_parser("verify").add_argument("--dataset",type=Path,required=True)
args = p.parse_args()
if args.action=="build":
    build(args.config,args.output)
else:
    verify(args.dataset)
