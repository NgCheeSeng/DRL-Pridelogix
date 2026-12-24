# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller folder-mode spec for PrideLogix standalone Windows x64 application.

Bundles frontend static assets, tzdata, Alembic migrations, warehouse config,
verified PPO+ checkpoint + protocol, OR-Tools CP-SAT, Torch CPU, and SB3/sb3-contrib.
"""
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parents[2]

datas = []
binaries = []
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan.on",
    "sqlalchemy.dialects.sqlite",
    "alembic",
    "alembic.runtime.migration",
    "zoneinfo",
    "tzdata",
    "pridelogix.backend.migrations",
    "pridelogix.backend.migrations.env",
    "pridelogix.backend.migrations.versions.v5",
    "pridelogix.backend.migrations.versions.v6",
    "pridelogix.backend.migrations.versions.v7",
    "model.forecasting.outlook",
    "model.staffing",
    "model.staffing.config",
    "model.staffing.features",
    "model.staffing.policy",
]

for pkg in ("tzdata", "ortools"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

for pkg in ("sb3_contrib", "stable_baselines3", "gymnasium", "pridelogix", "website_deployment"):
    hiddenimports += collect_submodules(pkg)

datas += collect_data_files("sb3_contrib")
datas += collect_data_files("stable_baselines3")

explicit_dirs = [
    (ROOT / "pridelogix" / "frontend" / "dist", "pridelogix/frontend/dist"),
    (ROOT / "website_deployment" / "static", "website_deployment/static"),
]
for src, dst in explicit_dirs:
    if src.is_dir():
        datas.append((str(src), dst))

for pattern in (
    "pridelogix/backend/migrations/**/*.py",
    "config/*.toml",
    "pridelogix/data/README.md",
    "pridelogix/data/schema_contract.json",
):
    for src in ROOT.glob(pattern):
        datas.append((str(src), src.parent.relative_to(ROOT).as_posix()))

# Built-in verified DRL policy bundle (manifest, optional protocol, and all checkpoints/*.zip)
ppo_dir = ROOT / "model" / "artifacts" / "ppo-plus"
if ppo_dir.is_dir():
    for fp in sorted(ppo_dir.rglob("*")):
        if fp.is_file() and fp.suffix in (".json", ".zip"):
            rel = fp.relative_to(ppo_dir)
            dst_parent = str((Path("model/artifacts/ppo-plus") / rel).parent).replace("\\", "/")
            datas.append((str(fp), dst_parent))

a = Analysis(
    [str(ROOT / "pridelogix" / "backend" / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=sorted(set(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "playwright",
        "notebook",
        "jupyter",
        "IPython",
        "tensorboard",
        "catboost",
        "sklearn",
        "tkinter",
        "_tkinter",
        "PyQt5",
        "PyQt6",
        "PySide6",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PrideLogix",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PrideLogix",
)
