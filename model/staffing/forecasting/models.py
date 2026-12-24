"""Forecast selection is frozen. Fit on complete months of training worlds only."""
from collections import defaultdict
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier, CatBoostRegressor

from ..config import F, stamp, month
from .panel import NUM, METRICS

Y=["y_"+name for name in NUM]


def fit(history, warehouse):
    params=dict(iterations=F.iterations,depth=F.depth,random_seed=F.seed,verbose=False,
                allow_writing_files=False,thread_count=1)
    features=[k for k in history if k.startswith("x_")]
    x=history[features]
    cls=None
    if history.y_any.nunique()>1:
        cls=CatBoostClassifier(**params).fit(x,history.y_any)
    reg=CatBoostRegressor(loss_function="MultiRMSE",**params).fit(x,history[Y[1:]])
    quant=None
    if warehouse and len(history)>=12:
        quant=CatBoostRegressor(loss_function="MultiQuantile:alpha=0.1,0.5,0.9",**params).fit(x,history.y_hours)
    return features,cls,reg,quant


def train_panels(frames):
    pool=pd.concat(frames,ignore_index=True)
    models={}
    for m in range(12,24):
        # Month m-1 ends after the last operating close. Train through m-2.
        for target in F.targets:
            for wh in (True,False):
                sub=pool[(pool.month<m-1)&(pool.target==target)&((pool.entity=="ALL")==wh)]
                models[m,target,wh]=fit(sub,wh)
    return models


def predict(frame,models):
    issues={}
    all_rows=[]
    for (m,target),g in frame[frame.month>=12].groupby(["month","target"]):
        prior=frame[(frame.month<m-1)&(frame.target==target)]
        for wh in (True,False):
            test=g[(g.entity=="ALL")==wh].copy()
            history=prior[(prior.entity=="ALL")==wh]
            features,cls,reg,q=models[m,target,wh]
            x=test[features]
            prob=cls.predict_proba(x,thread_count=1)[:,1] if cls else np.ones(len(test))
            predicted=np.maximum(reg.predict(x,thread_count=1),0)
            quartiles=np.quantile(history.y_hours,[.25,.75])
            if q is not None:
                quant=np.sort(np.maximum(q.predict(x,thread_count=1),0),axis=1)
            for n,r in enumerate(test.itertuples()):
                group=history[history.entity==r.entity]
                if group.empty:
                    group=history
                avg=group[Y].mean().to_numpy()
                ly=group[group.month==m-12]
                yearly=ly[Y].mean().to_numpy() if len(ly) else avg
                ref=np.quantile(group.y_hours,F.quantiles)
                for model,values in (("mean",avg),("seasonal",yearly),
                                     ("catboost",np.r_[prob[n],predicted[n]])):
                    row=dict(seed=int(r.seed),month=month(m).isoformat()[:7],target=target,entity=r.entity,
                             segment=r.segment,cutoff=stamp(r.cutoff),model=model,
                             likelihood="low" if values[0]<1/3 else "medium" if values[0]<2/3 else "high")
                    row.update(zip(NUM,values))
                    if wh:
                        if model=="catboost" and q is not None:
                            bounds=quant[n]
                            method="direct"
                        elif model=="seasonal":
                            bounds=[yearly[-1]]*3
                            method="seasonal point"
                        else:
                            bounds=ref
                            method="historical"
                        row.update(zip(("p10","p50","p90"),bounds))
                        row.update(interval=method,regime="quiet" if bounds[1]<quartiles[0] else
                                   "busy" if bounds[1]>quartiles[1] else "normal")
                        if model=="catboost" and target=="arrival":
                            issues[m]=row.copy()
                    all_rows.append(dict(row,**{col:getattr(r,col) for col in Y}))
    return issues,all_rows


def metrics(df):
    rows=[]
    for keys,g in df.groupby(["split","target","model","segment"]):
        p=g["any"].to_numpy()
        y=g.y_any.to_numpy()
        row=dict(zip(["split","target","model","segment"],keys))
        row.update(n=len(g),brier=np.mean((p-y)**2),calibration=sum(abs((p-y)[(p*5).clip(0,4).astype(int)==i].sum())
                                                                    for i in range(5))/len(g))
        for name in METRICS:
            row[name+"_mae"]=abs(g[name]-g["y_"+name]).mean()
        if keys[-1]=="warehouse":
            row.update(rmse=np.sqrt(((g.hours-g.y_hours)**2).mean()),
                       coverage=(g.y_hours<=g.p90).mean())
            for a in (10,50,90):
                err=g.y_hours-g["p"+str(a)]
                row["pinball"+str(a)]=np.maximum(err*a/100,err*(a/100-1)).mean()
        rows.append(row)
    return pd.DataFrame(rows)
