"""Reproducible Windows x64 folder builder & PrideLogix deliverable assembler."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from pridelogix.backend.history.schema import HISTORY_CONTRACT, TEMPLATE_TABLES, file_sha256
from pridelogix.backend.history.template import create_blank_template

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = Path("handoff/PrideLogix-history-template.sqlite")
EXCLUDED = {".git", ".venv", "operational", "id_rsa", ".env", "node_modules"}


def write_third_party_licenses(out_file: Path) -> None:
    pkgs = [
        "fastapi", "starlette", "pydantic", "uvicorn", "sqlalchemy", "alembic",
        "ortools", "pandas", "numpy", "gymnasium", "stable-baselines3",
        "sb3-contrib", "torch", "tzdata",
    ]
    lines = [
        "PrideLogix Third-Party Open-Source Software Notices",
        "===================================================",
        "",
        "Python runtime packages:",
    ]
    for name in pkgs:
        try:
            meta = importlib.metadata.metadata(name)
            ver = importlib.metadata.version(name)
            lic = meta.get("License") or meta.get("License-Expression") or "See package metadata"
            lic_short = str(lic).splitlines()[0][:100]
            lines.append(f"- {name} {ver}: {lic_short}")
        except importlib.metadata.PackageNotFoundError:
            continue
    lines += [
        "",
        "Frontend packages (MIT / ISC / Apache-2.0):",
        "- react, react-dom, @tanstack/react-query, zod, lucide-react",
        "",
        "Note: PyInstaller is a build-time packaging tool only and is not imported at runtime.",
    ]
    out_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _is_blank_template(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if tables != set(TEMPLATE_TABLES) or conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                return False
            metadata = dict(conn.execute("SELECT key, value FROM metadata"))
            return (
                metadata.get("contract") == HISTORY_CONTRACT
                and metadata.get("dataset_id") == "BLANK-TEMPLATE"
                and all(conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is None
                        for table in TEMPLATE_TABLES if table != "metadata")
            )
    except sqlite3.Error:
        return False


def audit_distribution_inventory(dist_dir: Path) -> list[str]:
    violations: list[str] = []
    for p in dist_dir.rglob("*"):
        rel = p.relative_to(dist_dir)
        name = p.name.lower()
        if p.is_symlink() or name in EXCLUDED or name.startswith(".env."):
            violations.append(rel.as_posix())
        elif name.endswith((".db", ".sqlite", ".sqlite3", "-wal", "-shm", "-journal")):
            if rel != TEMPLATE or not _is_blank_template(p):
                violations.append(rel.as_posix())
    return violations


def build_release(out_dir: Path, *, skip_frontend_build: bool = False) -> dict[str, Any]:
    out = Path(out_dir).resolve()
    final_dir = out / "PrideLogix-Windows-x64"
    if final_dir.exists() or final_dir.is_symlink():
        raise FileExistsError(f"Release already exists at {final_dir}. Choose a fresh --out directory.")
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="build-", dir=out) as temp:
        stage = Path(temp).resolve()
        built = _compile(stage, skip_frontend_build)
        if not built.resolve().is_relative_to(stage) or final_dir.resolve().parent != out:
            raise ValueError("Release paths must stay inside the selected output directory")
        manifest = _assemble(built)
        built.rename(final_dir)
    return manifest


def _compile(stage: Path, skip_frontend_build: bool) -> Path:
    dist_parent = stage / "dist"

    if not skip_frontend_build:
        subprocess.run(
            ["npm.cmd", "--prefix", str(ROOT / "pridelogix" / "frontend"), "run", "build"],
            check=True,
        )

    spec_path = ROOT / "pridelogix" / "backend" / "packaging" / "PrideLogix.spec"
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--distpath",
            str(dist_parent),
            "--workpath",
            str(stage / "work"),
            str(spec_path),
        ],
        cwd=str(ROOT),
        check=True,
    )

    built_app = dist_parent / "PrideLogix"
    if not (built_app / "PrideLogix.exe").is_file():
        raise RuntimeError(f"Expected built executable not found at {built_app / 'PrideLogix.exe'}")

    return built_app


def _assemble(final_dir: Path) -> dict[str, Any]:
    shutil.copy2(ROOT / "pridelogix" / "backend" / "packaging" / "PARTNER_GUIDE.md", final_dir / "PARTNER_GUIDE.md")
    write_third_party_licenses(final_dir / "THIRD_PARTY_LICENSES.txt")

    handoff_dst = final_dir / TEMPLATE.parent
    template = create_blank_template(final_dir / TEMPLATE)
    template["path"] = TEMPLATE.name
    (handoff_dst / "template-manifest.json").write_text(json.dumps(template, indent=2) + "\n", encoding="utf-8")
    for src in (
        ROOT / "pridelogix" / "data" / "README.md",
        ROOT / "pridelogix" / "data" / "schema_contract.json",
    ):
        shutil.copy2(src, handoff_dst / src.name)

    violations = audit_distribution_inventory(final_dir)
    if violations:
        raise RuntimeError(f"Forbidden files found in distribution folder: {violations[:10]}")

    exe_path = final_dir / "PrideLogix.exe"
    exe_sha = file_sha256(exe_path)
    total_bytes = sum(p.stat().st_size for p in final_dir.rglob("*") if p.is_file())
    file_count = sum(1 for p in final_dir.rglob("*") if p.is_file())

    sums = [f"{exe_sha}  PrideLogix.exe"]
    for rel in (
        "PARTNER_GUIDE.md",
        "THIRD_PARTY_LICENSES.txt",
        "handoff/PrideLogix-history-template.sqlite",
        "handoff/schema_contract.json",
    ):
        fp = final_dir / rel
        if fp.is_file():
            sums.append(f"{file_sha256(fp)}  {rel}")
    (final_dir / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

    manifest = {
        "app": "PrideLogix",
        "platform": "windows-x64",
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "exe_path": exe_path.name,
        "exe_sha256": exe_sha,
        "file_count": file_count,
        "folder_size_bytes": total_bytes,
        "folder_size_mb": round(total_bytes / (1024 * 1024), 2),
        "inventory_audit_clean": True,
    }
    (final_dir / "RELEASE_MANIFEST.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m pridelogix.backend.packaging.build")
    parser.add_argument("--out", type=Path, default=ROOT / "release")
    parser.add_argument("--skip-frontend-build", action="store_true")
    args = parser.parse_args(argv)
    res = build_release(args.out, skip_frontend_build=args.skip_frontend_build)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
