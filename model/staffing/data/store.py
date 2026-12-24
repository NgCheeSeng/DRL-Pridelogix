"""Immutable synthetic SQLite and canonical CSV interchange via SQLAlchemy Core."""
import csv
import platform
import tempfile
import tomllib
from collections import Counter
from importlib.metadata import version
from pathlib import Path

import sqlalchemy as sa

from ..config import DATA, ROOT, W, Synthetic, canonical, digest, read, save, sha
from .generator import generate, STREAMS

meta = sa.MetaData()
def schema(name, key, names, integers=(), floats=(), optional=()):
    cols = []
    for label in names.split():
        kind = sa.Integer if label in integers else sa.Float if label in floats else sa.Text
        args = [sa.ForeignKey("requests.id")] if label=="request_id" else []
        if label=="customer_id":
            args.append(sa.ForeignKey("customers.id"))
        if label in integers or label in floats:
            args.append(sa.CheckConstraint(f"{label}>=0"))
        cols.append(sa.Column(label,kind,*args,primary_key=label==key,nullable=label in optional))
    return sa.Table(name,meta,*cols)

TABLES = [
    schema("dataset_meta","id","id value"),
    schema("customers","id","id created_at segment"),
    schema("requests","id","id customer_id submitted_at requested_day vehicle size cargo quantity unit urgent eta",
           ("quantity","urgent","eta"),optional=("customer_id",)),
    schema("request_events","id","id request_id kind service_day eta effective_at recorded_at",("eta",),
           optional=("service_day","eta")),
    schema("arrivals","request_id","request_id occurred_at recorded_at"),
    schema("workforce","day","day cap published_at disrupted absences offered disclosed_at",
           ("cap","disrupted","absences","offered")),
    schema("simulator_truth","request_id","request_id setup unload checking putaway lag",
           ("lag",),("setup","unload","checking","putaway")),
]
sa.Index("event_cutoff",TABLES[3].c.recorded_at,TABLES[3].c.request_id)


def load_tables(folder, export=False):
    db = (folder/"warehouse.db").resolve(strict=True)
    engine = sa.create_engine("sqlite:///"+db.as_uri()+"?mode=ro&uri=true",poolclass=sa.pool.NullPool)
    result = {}
    with engine.connect() as sql:
        if (sql.exec_driver_sql("PRAGMA integrity_check").scalar()!="ok" or
            sql.exec_driver_sql("PRAGMA foreign_key_check").first() or
            set(sa.inspect(sql).get_table_names()) != set(meta.tables)):
            raise ValueError("Damaged or incompatible dataset")
        for table in TABLES:
            fields = list(table.c.keys())
            if fields != [x["name"] for x in sa.inspect(sql).get_columns(table.name)]:
                raise ValueError("Invalid table contract")
            rows = sql.execute(sa.select(table).order_by(*table.primary_key.columns)).mappings()
            records = result[table.name] = [dict(r) for r in rows]
            path = folder/(table.name+".csv")
            if export:
                with path.open("x",encoding="utf-8",newline="") as f:
                    w = csv.DictWriter(f,fieldnames=fields,lineterminator="\n")
                    w.writeheader()
                    w.writerows(records)
            else:
                with path.open(encoding="utf-8",newline="") as f:
                    it = csv.reader(f)
                    if next(it)!=fields or list(it)!=[["" if v is None else str(v) for v in r.values()] for r in records]:
                        raise ValueError(f"CSV differs from SQLite: {path}")
    return result


def create_world(folder, seed, split, cfg, dataset_id):
    scale = cfg.overload if split=="overload" else 1.
    rows = generate(seed,cfg,scale)
    identity = dict(contract=DATA,dataset=dataset_id, split=split,seed=seed,scale=scale,streams=STREAMS,
                    calendar=["2025-01-01","2026-12-31"],generator=sha(Path(__file__).with_name("generator.py")),
                    config=digest([cfg.model_dump(),W.model_dump(mode="json")]))
    rows["dataset_meta"]=[dict(id=k,value=canonical(v)) for k,v in identity.items()]
    folder.parent.mkdir(parents=True,exist_ok=True)
    if folder.exists():
        raise FileExistsError(folder)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage=Path(tmp)/"frozen"
        stage.mkdir()
        engine = sa.create_engine(sa.URL.create("sqlite",database=str(stage/"warehouse.db")),poolclass=sa.pool.NullPool)
        with engine.begin() as sql:
            sql.exec_driver_sql("PRAGMA foreign_keys=ON")
            meta.create_all(sql)
            for table in TABLES:
                if rows[table.name]:
                    sql.execute(table.insert(), rows[table.name])
        records=load_tables(stage,True)
        times=[v for rs in records.values() for r in rs for k,v in r.items() if k.endswith("_at") and v]
        save(stage/"manifest.json",dict(identity, canonical=digest(records), bounds=[min(times),max(times)],
             python=platform.python_version(),packages={p:version(p) for p in ("numpy","sqlalchemy","pydantic")},
             counts={k:len(v) for k,v in records.items()},files={p.name:sha(p) for p in stage.iterdir()},
             outcomes=Counter(r["kind"] for r in rows["request_events"]),
             mix=Counter(r["vehicle"]+"-"+r["cargo"] for r in rows["requests"]),
             absences=Counter(r["absences"] for r in rows["workforce"])))
        stage.rename(folder)
    return sha(folder/"manifest.json")


def build(config, root):
    cfg = Synthetic.model_validate(tomllib.loads(Path(config).read_text(encoding="utf-8")))
    root=Path(root).resolve()
    if root.is_relative_to(ROOT/"data"/"operational") or root.suffix in {".db",".sqlite"}:
        raise ValueError("Use a new research dataset directory")
    root.mkdir(parents=True,exist_ok=False)
    splits = dict(cfg.seeds, overload=cfg.seeds["evaluation"])
    catalog = dict(contract=DATA,config=cfg.model_dump(),warehouse=W.model_dump(mode="json"),worlds={})
    for group,seeds in splits.items():
        for s in seeds:
            name=f"{group}/seed_{s}"
            catalog["worlds"][name]=create_world(root/name,s,group,cfg,root.name)
        print(group,len(seeds),flush=True)
    save(root/"bundle.json",catalog)


def world(root,split,seed):
    root=Path(root)
    catalog=read(root/"bundle.json")
    name=f"{split}/seed_{seed}"
    folder=root/name
    file=folder/"manifest.json"
    if catalog["contract"]!=DATA or sha(file)!=catalog["worlds"][name]:
        raise ValueError(f"Incompatible manifest {name}")
    m=read(file)
    files={p.name:sha(p) for p in folder.iterdir() if p.name!="manifest.json"}
    if (files!=m["files"] or m["contract"]!=DATA or m["split"]!=split or m["seed"]!=seed
            or m["config"]!=digest([catalog["config"], W.model_dump(mode="json")])):
        raise ValueError(f"Invalid inputs for {name}")
    records=load_tables(folder)
    if digest(records)!=m["canonical"]:
        raise ValueError("Canonical mismatch")
    return records


def verify(root):
    b=read(Path(root)/"bundle.json")
    cfg=Synthetic.model_validate(b["config"])
    expected={f"{k}/seed_{s}" for k,seeds in dict(cfg.seeds,overload=cfg.seeds["evaluation"]).items() for s in seeds}
    if expected!=set(b["worlds"]):
        raise ValueError("Incomplete splits")
    for name in sorted(expected):
        split,seed=name.split("/seed_")
        world(root,split,int(seed))
    print("Verified SQLite / CSV pairs",len(expected),digest(b))
