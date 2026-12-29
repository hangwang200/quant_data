"""Sync data/*.duckdb with the Hugging Face dataset repo (public: teaching demo data).

Usage:
    python scripts/hf_data.py upload     # local -> HF
    python scripts/hf_data.py download   # HF -> local

Login once first:  python -c "from huggingface_hub import login; login()"
"""
import sys
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download, whoami

REPO_NAME = "quant_data"
FILENAMES = ["quant.duckdb", "us.duckdb", "hk.duckdb"]  # A 股、美股、港股
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def repo_id() -> str:
    return f"{whoami()['name']}/{REPO_NAME}"


def upload() -> None:
    files = [DATA_DIR / f for f in FILENAMES if (DATA_DIR / f).exists()]
    if not files:
        sys.exit(f"no database found in {DATA_DIR}")
    for db in files:
        wal = db.with_suffix(".duckdb.wal")
        if wal.exists():
            sys.exit(f"{wal.name} exists: close every DuckDB connection (or run CHECKPOINT) first.")
    rid = repo_id()
    api = HfApi()
    api.create_repo(rid, repo_type="dataset", private=True, exist_ok=True)
    for db in files:
        print(f"Uploading {db} ({db.stat().st_size / 2**30:.2f} GiB) -> {rid} ...")
        api.upload_file(path_or_fileobj=str(db), path_in_repo=db.name, repo_id=rid, repo_type="dataset",
                        commit_message=f"Update {db.name}")
    print(f"Done: https://huggingface.co/datasets/{rid}")


def download() -> None:
    rid = repo_id()
    remote = set(HfApi().list_repo_files(rid, repo_type="dataset"))
    for name in FILENAMES:
        if name in remote:
            print(f"Downloaded to {hf_hub_download(rid, name, repo_type='dataset', local_dir=DATA_DIR)}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"upload": upload, "download": download}.get(cmd, lambda: sys.exit(__doc__))()
