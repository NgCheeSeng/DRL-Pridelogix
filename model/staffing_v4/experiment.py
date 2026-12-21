"""Run the paired two-phase V4 study. A new directory is required for each training run."""
import argparse
from pathlib import Path
from .evaluation.protocol import train_run


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--mode",choices=("quick","full"))
    p.add_argument("--dataset",type=Path)
    p.add_argument("--output",type=Path)
    p.add_argument("--workers",type=int,default=4)
    p.add_argument("--verify",type=Path)
    p.add_argument("--train-only",action="store_true")
    p.add_argument("--evaluate",type=Path)
    args=p.parse_args()
    if args.verify or args.evaluate:
        from .evaluation.study import evaluate
        evaluate(args.verify or args.evaluate,verify=bool(args.verify))
    else:
        if not (args.mode and args.dataset and args.output):
            p.error("Supply --mode, --dataset and --output")
        models=train_run(args.dataset,args.output,args.mode=="quick",args.workers)
        if not args.train_only:
            from .evaluation.study import evaluate
            evaluate(args.output,models=models)


if __name__=="__main__":
    main()
