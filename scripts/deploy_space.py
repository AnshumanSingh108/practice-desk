"""Deploy to a Hugging Face Space (Docker SDK) from this repository.

    cd backend
    ./.venv/Scripts/python ../scripts/deploy_space.py --dry-run                 # show what would be uploaded
    ./.venv/Scripts/python ../scripts/deploy_space.py OWNER/SPACE_NAME --secrets   # create/update the Space

Prerequisite: `hf auth login` (a token with write access). The script
  * stages only what the image needs (backend, frontend sources, scripts, Dockerfile) - never tests, fixtures,
    .env files or node_modules,
  * adds the Space front matter to a generated README (the repo README is untouched),
  * with --secrets, sets DATABASE_URL (read from backend/.env or the environment) and a freshly generated SECRET_KEY as
    Space secrets. Values are never printed.
"""
import argparse
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".venv", "__pycache__", ".pytest_cache", "node_modules", "dist", "storage", "tests", ".git"}
SKIP_FILES = {".env", ".env.local"}
FRONT_MATTER = """---
title: Practice Desk
emoji: 📑
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
---

# Practice Desk (demo)

Multi-tenant document intelligence for accounting practices. Source code, design documents (HLD/LLD) and the
evaluation suite: https://github.com/AnshumanSingh108/practice-desk

Sign in with a demo account (see the repository README). Use the direct `*.hf.space` URL rather than the embedded
view so the session cookie works.
"""


def stage(dest: Path) -> list[str]:
    files = []

    def copy_tree(src: Path, dst: Path):
        for p in sorted(src.rglob("*")):
            rel = p.relative_to(src)
            if any(part in SKIP_DIRS for part in rel.parts) or p.name in SKIP_FILES or p.suffix in {".pyc", ".db"}:
                continue
            if p.is_file():
                (dst / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst / rel)
                if p.suffix == ".sh" or p.name == "Dockerfile":  # shell scripts must be LF inside the Linux image
                    (dst / rel).write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))
                files.append(str(Path(dst.name) / rel) if dst != dest else str(rel))

    copy_tree(ROOT / "backend", dest / "backend")
    copy_tree(ROOT / "frontend", dest / "frontend")
    copy_tree(ROOT / "scripts", dest / "scripts")
    for name in ("Dockerfile", ".dockerignore"):
        (dest / name).write_bytes((ROOT / name).read_bytes().replace(b"\r\n", b"\n"))
        files.append(name)
    (dest / "README.md").write_text(FRONT_MATTER, encoding="utf-8")
    files.append("README.md")
    return files


def read_env_value(key: str) -> str | None:
    if os.environ.get(key):
        return os.environ[key]
    for f in (ROOT / "backend" / ".env", ROOT / ".env", ROOT / ".env.local"):
        if f.exists():
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.startswith(key + "="):
                    return line.split("=", 1)[1].strip().strip('"')
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", nargs="?", help="OWNER/SPACE_NAME")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--secrets", action="store_true", help="set DATABASE_URL and SECRET_KEY as Space secrets")
    a = ap.parse_args()

    with tempfile.TemporaryDirectory(prefix="pd_space_") as tmp:
        files = stage(Path(tmp))
        total = sum((Path(tmp) / f).stat().st_size for f in files)
        print(f"staged {len(files)} files, {total / 1024:.0f} KB")
        if a.dry_run or not a.repo:
            for f in files:
                print("  ", f)
            return
        from huggingface_hub import HfApi
        api = HfApi()
        who = api.whoami()["name"]
        print("signed in to Hugging Face as", who)
        api.create_repo(a.repo, repo_type="space", space_sdk="docker", exist_ok=True)
        if a.secrets:
            db = read_env_value("DATABASE_URL")
            if not db:
                sys.exit("DATABASE_URL not found in the environment or backend/.env")
            api.add_space_secret(a.repo, "DATABASE_URL", db)
            api.add_space_secret(a.repo, "SECRET_KEY", secrets.token_urlsafe(48))
            api.add_space_variable(a.repo, "SEED_DEMO", "true")
            print("secrets set: DATABASE_URL, SECRET_KEY (values not shown); SEED_DEMO=true")
        api.upload_folder(folder_path=tmp, repo_id=a.repo, repo_type="space",
                          commit_message="Deploy Practice Desk")
        print(f"pushed. Build logs: https://huggingface.co/spaces/{a.repo}  ->  App: https://{a.repo.replace('/', '-').lower()}.hf.space")


if __name__ == "__main__":
    main()
