"""Frozen candidate selection followed by paired tests, independent audit and replay."""
from copy import copy, deepcopy
from pathlib import Path
from datetime import date
from statistics import median

import torch
import pandas as pd
from ..config import T, W, save, read, sha, digest, DATA, neighbor, hours, stamp
from ..data.projection import Ledger
from ..data.store import world
from ..forecasting.models import predict, metrics as forecast_metrics
from ..forecasting.panel import panel
from ..agents import load_agent_policy
from ..baselines import LEARNERS, RULES
from ..env import rank
from ..simulation.world import World
from .audit import audit, audit_requests, require, metrics
from .protocol import contract, prepare, rollout
from .records import Records, seal, check_seal, signature, week


def validate(out):
    p=read(out/"protocol.json")
    manifest=read(out/"manifest.json")
    require(manifest["protocol"]==sha(out/"protocol.json") and manifest["contract"]==contract()==p["contract"],
            "incompatible contracts")
    require(sha(Path(p["dataset"])/"bundle.json")==p["input_digest"],"input manifest mismatch")
    require(len(manifest["candidates"])==(4 if p["quick"] else 20),"missing candidate")
    for candidate in manifest["candidates"]:
        require(sha(out/candidate["file"])==candidate["sha256"],"checkpoint digest")
        require(list(rank(candidate["validation"],candidate["optimizer"]))==candidate["rank"],"ranking")
        require(candidate["transitions"]==p["steps"] and not candidate["rank"][0],"invalid training budget or mask")
    for key,choice in manifest["selected"].items():
        eligible=[r for r in manifest["candidates"] if f'{r["algorithm"]}-{int(r["enabled"])}'==key]
        require(choice==min(eligible,key=lambda c:c["rank"]),"validation selection changed")
    return p,manifest


def closure_inputs(tables, cfg):
    """Apply the synthetic one-minute-before-close publication rule to planned closures."""
    workforce = []
    for row in tables["workforce"]:
        day = date.fromisoformat(row["day"])
        if hours(day, cfg):
            previous = neighbor(day, -1, cfg)
            original = neighbor(day, -1, W)
            if previous != original:
                require(row["published_at"] == stamp(hours(original)[1] - 1),
                        "unexpected cap publication in closure scenario")
                row = dict(row, published_at=stamp(hours(previous, cfg)[1] - 1))
        workforce.append(row)
    return dict(tables, workforce=workforce)


def scenarios(tables,issues,seed,split,quick):
    base=World(tables,issues,seed,split)
    yield "overload" if split=="overload" else "normal",base
    if split in ("confirmation","overload"):
        return
    fcfs=copy(base)
    fcfs.rule="fcfs"
    fcfs.initial=copy(base.initial)
    fcfs.initial.rule="fcfs"
    yield "fcfs",fcfs
    if quick:
        return
    for name in ("alpha50","alpha80","closures","no_reserves","absences","yard_pressure"):
        cfg=W
        inputs=tables
        if name.startswith("alpha"):
            cfg=W.model_copy(update={"alpha":int(name[-2:])/100})
        elif name=="closures":
            cfg=W.model_copy(update={"closures":T.stress_closures})
            inputs=closure_inputs(tables,cfg)
        elif name=="yard_pressure":
            # Hold every empty for the upper 4-hour duration. All other draws remain matched.
            inputs=dict(tables,simulator_truth=[dict(r,lag=W.pickup[1]) for r in tables["simulator_truth"]])
        yield name,World(inputs,issues,seed,split,cfg,shock=name)


def reports(out,rows,forecast_rows,weeks):
    df=pd.DataFrame(rows)
    df.to_csv(out/"per_world.csv",index=False)
    keys=["split","scenario","policy","forecast"]
    values=[n for n in df.columns if n not in keys+["seed","optimizer"]]
    agg=df.groupby(keys)[values].agg(["mean","std","count"])
    agg.columns=["_".join(t) for t in agg.columns]
    agg.reset_index().to_csv(out/"aggregate.csv",index=False)
    subset=df[df.scenario!="fcfs"].set_index(["split","scenario","seed","policy","forecast"])
    diff=subset.xs(True,level="forecast")[values]-subset.xs(False,level="forecast")[values]
    diff.to_csv(out/"forecast_paired.csv")
    for control in ("Random","Booking","Fixed-4","Maximum"):
        require((diff.xs(control,level="policy").fillna(0)==0).all().all(),"unmatched control")
    paired=subset[values].sub(subset.xs("Fixed-4",level="policy")[values])
    paired.to_csv(out/"versus_fixed.csv")
    dispatch=df[(df.policy=="Fixed-4") & (df.forecast==False) & df.scenario.isin(["fcfs","normal"])]
    dispatch.to_csv(out/"fcfs_vs_priority.csv",index=False)
    f=pd.DataFrame(forecast_rows)
    f.to_csv(out/"forecast_issues.csv",index=False)
    f[f.entity!="ALL"].to_csv(out/"monthly_customer_report.csv",index=False)
    forecast_metrics(f).to_csv(out/"forecast_comparison.csv",index=False)
    save(out/"weekly_replay.json",weeks)
    for key in ("decisions","events"):
        data=[dict(policy=w["policy"],forecast=w["forecast"],**r) for w in weeks for r in w[key]]
        pd.DataFrame(data).to_csv(out/("week_"+key+".csv"),index=False)


def evaluate(out,verify=False,models=None):
    torch.set_num_threads(1)
    if verify:
        nfiles=check_seal(out)
    elif (out/"SHA256SUMS.txt").exists():
        raise FileExistsError("Sealed evidence")
    p,manifest=validate(out)
    quick=p["quick"]
    root=Path(p["dataset"])
    seeds=p["inputs"]["config"]["seeds"]
    if models is None:
        training,validation,models=prepare(root,quick)
        costs=[rollout(w,1,False,"Fixed-4").secondary for w in training]
        require(max(1,median(costs))==p["K"],"training-only cost normalisation")
    policies={key:load_agent_policy(v["algorithm"],out/v["file"]) for key,v in manifest["selected"].items()}
    groups=["smoke_test"] if quick else ["evaluation","overload","confirmation"]
    signature_log={}
    rows=[]
    forecast_rows=[]
    weeks=[]
    frozen=sha(out/"manifest.json")
    with Records(out) as files:
        for split in groups:
            require(frozen==sha(out/"manifest.json"),"choices changed")
            for seed in seeds["evaluation" if split=="overload" else split]:
                print("Replaying" if verify else "Scoring",split,seed,flush=True)
                tables=world(root,split,seed)
                audit_requests(tables)
                issues,frows=predict(panel(Ledger(tables),seed),models)
                forecast_rows.extend(dict(r,split=split) for r in frows)
                for scenario,w in scenarios(tables,issues,seed,split,quick):
                    for enabled in (False,True):
                        for name in (*RULES,*LEARNERS):
                            if scenario=="fcfs" and (enabled or name!="Fixed-4"):
                                continue
                            key=f"{name}-{int(enabled)}"
                            policy=policies.get(key,name)
                            tag=dict(split=split,seed=seed,scenario=scenario,policy=LEARNERS.get(name,name),
                                     forecast=enabled,optimizer=manifest["selected"].get(key,{}).get("optimizer",0))
                            env=rollout(w,p["K"],enabled,policy,True)
                            outcomes=audit(env)
                            result=metrics(env,outcomes)
                            signature_log[digest(tag)]=dict(tag=tag,**signature(env,outcomes,result))
                            rows.append(dict(tag,**result))
                            if not verify:
                                files.append(env,tag,outcomes)
                            if seed==(16003 if quick else T.week_seed) and scenario=="normal":
                                weeks.append(week(env,tag))
    signatures=dict(models=frozen,rows=signature_log,weeks=digest(weeks),forecasts=digest(forecast_rows))
    if verify:
        require(signatures==read(out/"audit.json"),"trace, metrics or forecast mismatch")
        require(weeks==read(out/"weekly_replay.json") or digest(weeks)==digest(read(out/"weekly_replay.json")),"week")
        print("Verified",nfiles,"files,",len(rows),"paired world traces, 4 winners and",
              len(manifest["candidates"]),"candidate digests")
    else:
        reports(out,rows,forecast_rows,weeks)
        save(out/"audit.json",signatures)
        seal(out)
