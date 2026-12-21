"""Fit only on training worlds. Selection completes before evaluation worlds are opened."""
import os
import platform
from concurrent.futures import ProcessPoolExecutor
from importlib.metadata import version
from pathlib import Path
from statistics import median

import numpy as np
import pandas as pd
import torch
from gymnasium.utils.env_checker import check_env

from ..agents import load_agent_policy, save_agent, train_maskable_ppo, train_maskable_dqn
from ..baselines import choose, LEARNERS
from ..config import CONTRACT, DATA, F, ROOT, T, W, digest, read, save, sha, Synthetic
from ..data.projection import Ledger
from ..data.store import world
from ..env import InboundStaffingEnv, OBS_NAMES, SCALES, rank
from ..forecasting.panel import panel
from ..forecasting.models import train_panels, predict
from ..simulation.world import World

PACKAGES=("numpy","pandas","scikit-learn","catboost","gymnasium","stable-baselines3","sb3-contrib","torch","sqlalchemy")


def sources():
    return {p.relative_to(ROOT).as_posix():sha(p) for p in [*sorted((ROOT/"model/staffing_v4").rglob("*.py")),
            ROOT/"pridelogix/inbound.py",*sorted((ROOT/"config").glob("*.toml"))]}


def contract():
    return dict(id=CONTRACT,features=OBS_NAMES,scales=SCALES.tolist(),mask="0..limit",max_workers=W.max_headcount,
                actions=["COMMIT","REVISE"],reward="v4.cumulative.1",dataset=DATA)


def prepare(root,quick):
    train="smoke_train" if quick else "training"
    val="smoke_val" if quick else "validation"
    seeds=Synthetic.model_validate(read(root/"bundle.json")["config"]).seeds
    data={(g,s):world(root,g,s) for g in (train,val) for s in seeds[g]}
    panels={(g,s):panel(Ledger(t),s) for (g,s),t in data.items()}
    models=train_panels([panels[train,s] for s in seeds[train]])
    groups={train:[],val:[]}
    for (g,s),tables in data.items():
        issues,_=predict(panels[g,s],models)
        groups[g].append(World(tables,issues,s,g))
    return groups[train],groups[val],models


def rollout(w,k,enabled,policy,trace=False):
    env=InboundStaffingEnv([w],k,enabled,trace)
    obs,_=env.reset(seed=0)
    rng=np.random.default_rng([w.seed,8653])
    while True:
        act=choose(policy,env,rng) if isinstance(policy,str) else policy(obs,env.valid_action_mask())
        if not env.action_space.contains(act) or act>env.limit:
            raise ValueError("Illegal policy action")
        obs,_,done,_,_=env.step(act)
        if done:
            return env


def evaluate_candidate(policy,validation,k,enabled):
    rows=[]
    for w in validation:
        env=rollout(w,k,enabled,policy)
        rows.append(dict(world=w.seed,hard_violations=env.rejected,breaches=env.sim.breaches,
                         C6=env.secondary,staff_hours=env.actual))
    return rows


def init_worker(training,validation,k,steps,output):
    global context
    torch.set_num_threads(1)
    context=training,validation,k,steps,output


def candidate(task):
    algo,enabled,seed=task
    training,validation,k,steps,output=context
    tag=f"{algo}-{'on' if enabled else 'off'}-{seed}"
    path=output/"checkpoints"/(tag+".zip")
    env=InboundStaffingEnv(training,k,enabled)
    check_env(env,skip_render_check=True)
    train=train_maskable_ppo if algo=="ppo" else train_maskable_dqn
    print("Training",tag,flush=True)
    model,curve=train(env,seed=seed,total_timesteps=steps,gamma=1.,tensorboard_log=output/"tensorboard"/tag)
    save_agent(model,path)
    policy=load_agent_policy(algo,path)
    rows=evaluate_candidate(policy,validation,k,enabled)
    result=dict(tag=tag,algorithm=algo,enabled=enabled,optimizer=seed,rank=list(rank(rows,seed)),
                validation=rows,sha256=sha(path),file=path.relative_to(output).as_posix(),
                transitions=model.num_timesteps,shifts=model.num_timesteps//2)
    save(output/(tag+".json"),dict(candidate=result,curve=curve))
    print("Validated",tag,result["rank"],flush=True)
    return result


def train_run(root,out,quick,workers):
    torch.set_num_threads(1)
    out.mkdir(parents=True,exist_ok=False)
    (out/"checkpoints").mkdir()
    training,validation,models=prepare(root,quick)
    fixed=[rollout(w,1,False,"Fixed-4").secondary for w in training]
    k=max(1,median(fixed))
    steps=T.quick_steps if quick else T.full_steps
    seeds=[T.seeds[0]] if quick else T.seeds
    candidates=[(a,e,s) for s in seeds for e in (False,True) for a in LEARNERS]
    protocol=dict(contract=contract(),dataset=str(root.resolve()),input_digest=sha(root/"bundle.json"),
        inputs=read(root/"bundle.json"),code=sources(),quick=quick,workers=workers,
        seeds=list(seeds),steps=steps,device="cpu",torch_threads=1,hardware=platform.processor(),
        cores=os.cpu_count(),python=platform.python_version(),versions={p:version(p) for p in PACKAGES},
        K=k,fixed_training_costs=fixed,warehouse=W.model_dump(mode="json"),train=T.model_dump(mode="json"),
        forecast=F.model_dump(),ranking=["violations","breaches","C6","staff_hours","optimizer_seed"],
        controls=["priority","fcfs","overload","alpha50","alpha80","closures","no_reserves","absences","yard_pressure"],
        settings=dict(gamma=1,net=[64,64],ppo=[480,48,10,.0003],dqn=[50000,min(1000,max(64,steps//20)),64,4,min(400,max(80,steps//25)),.0004],
                      lr="linear to 15%",epsilon="1 to 0.02 first 25%",drain="paid fixed-four"),
        exclusions=["Transient console logs outside run"],tolerance=1e-6)
    save(out/"protocol.json",protocol)
    print("Protocol frozen",k,"steps",steps,flush=True)
    with ProcessPoolExecutor(max_workers=workers,initializer=init_worker,
                             initargs=(training,validation,k,steps,out)) as pool:
        results=list(pool.map(candidate,candidates))
    selected={}
    for a in LEARNERS:
        for e in (False,True):
            row=min((r for r in results if r["algorithm"]==a and r["enabled"]==e),key=lambda r:r["rank"])
            selected[f"{a}-{int(e)}"]=row
    save(out/"manifest.json",dict(protocol=sha(out/"protocol.json"),contract=contract(),candidates=results,selected=selected))
    pd.DataFrame([dict(tag=r["tag"],**score) for r in results for score in r["validation"]]).to_csv(out/"validation.csv",index=False)
    save(out/"learning_curves.json",{r["tag"]:read(out/(r["tag"]+".json"))["curve"] for r in results})
    print("Validation choices frozen",list(r["tag"] for r in selected.values()),flush=True)
    return models
