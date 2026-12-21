"""Execute the five reports using only the current interpreter and temporary notebook outputs."""
import argparse
import os
import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import nbformat
from nbclient import NotebookClient

from model.staffing_v4.config import ROOT, read, sha, save
from model.staffing_v4.evaluation.records import check_seal


def verify(run):
    if sys.platform=="win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    run=run.resolve()
    check_seal(run)
    data=Path(read(run/"protocol.json")["dataset"])
    before={p:sha(p) for p in data.rglob("*") if p.is_file()}
    notebooks=sorted((ROOT/"notebooks").glob("*.ipynb"))
    if len(notebooks)!=5:
        raise ValueError("Expected five saved-run views")
    with TemporaryDirectory() as temp:
        root=Path(temp)
        kernel=root/"kernels"/"pridelogix"
        kernel.mkdir(parents=True)
        save(kernel/"kernel.json",dict(argv=[sys.executable,"-B","-m","ipykernel_launcher","-f","{connection_file}"],
                                     display_name="PrideLogix",language="python"))
        os.environ.update(PRIDELOGIX_RUN=str(run),JUPYTER_PATH=str(root),JUPYTER_RUNTIME_DIR=str(root),
                          IPYTHONDIR=str(root/"ipython"),MPLCONFIGDIR=str(root/"mpl"))
        for p in notebooks:
            nb=nbformat.read(p,as_version=4)
            nbformat.validate(nb)
            client=NotebookClient(nb,kernel_name="pridelogix",timeout=180,resources={"metadata":{"path":str(ROOT)}})
            client.execute()
            outputs=sum(len(c.get("outputs",[])) for c in nb.cells)
            if not outputs:
                raise ValueError(p)
            print(p.name,outputs,flush=True)
    if before!={p:sha(p) for p in data.rglob("*") if p.is_file()}:
        raise ValueError("A source input changed")
    check_seal(run)
    print("Verified inputs and sealed run unchanged",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("run",type=Path)
    verify(parser.parse_args().run)
