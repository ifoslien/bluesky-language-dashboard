"""
Keeps a copy of the database in a Hugging Face dataset repository so the
collected history survives when the Space restarts or goes to sleep.

Set two secrets in the Space settings to turn this on
  HF_TOKEN      a Hugging Face access token with write permission
  BACKUP_REPO   the dataset repository, for example yourname/social-language-monitor-data
"""

import logging
import os
import shutil
import tempfile

import db

log = logging.getLogger("backup")

TOKEN = os.environ.get("HF_TOKEN")
REPO = os.environ.get("BACKUP_REPO")
FILENAME = "monitor.db"


def enabled():
    return bool(TOKEN and REPO)


def restore():
    """Downloads the last backup if there is no local database yet."""
    if not enabled() or os.path.exists(db.DB_PATH):
        return False
    from huggingface_hub import HfApi, hf_hub_download

    try:
        HfApi(token=TOKEN).create_repo(REPO, repo_type="dataset", private=True, exist_ok=True)
        path = hf_hub_download(REPO, FILENAME, repo_type="dataset", token=TOKEN)
        shutil.copy(path, db.DB_PATH)
        log.info("Restored database from %s", REPO)
        return True
    except Exception as exc:
        log.warning("No backup restored (%s)", exc)
        return False


def backup(squash=False):
    if not enabled():
        return
    from huggingface_hub import HfApi

    api = HfApi(token=TOKEN)
    with tempfile.TemporaryDirectory() as tmp:
        copy_path = os.path.join(tmp, FILENAME)
        db.snapshot(copy_path)
        api.upload_file(
            path_or_fileobj=copy_path,
            path_in_repo=FILENAME,
            repo_id=REPO,
            repo_type="dataset",
            commit_message="Hourly database backup",
        )
    if squash:
        # old versions of the file are not needed, so keep the repo small
        api.super_squash_history(repo_id=REPO, repo_type="dataset")
    log.info("Backed up database to %s", REPO)
