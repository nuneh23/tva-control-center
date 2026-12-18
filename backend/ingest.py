import os
from datetime import datetime, timezone

from git import Repo

from database import DATA_DIR, get_conn

REPOS_DIR = DATA_DIR / "repos"


def repo_name_from(source: str) -> str:
    cleaned = source.rstrip("/\\")
    name = os.path.basename(cleaned)
    if name.endswith(".git"):
        name = name[:-4]
    return name or "unknown-repo"


def open_repo(source: str, limit: int) -> Repo:
    # A folder on your computer: just open it
    if os.path.isdir(source):
        return Repo(source)
    # A web address: download it once, keeping only the latest commits
    REPOS_DIR.mkdir(parents=True, exist_ok=True)
    target = REPOS_DIR / repo_name_from(source)
    if target.exists():
        return Repo(target)
    return Repo.clone_from(source, target, depth=limit + 1)


def ingest_repo(source: str, limit: int = 200) -> dict:
    limit = min(max(limit, 1), 1000)
    repo = open_repo(source, limit)
    name = repo_name_from(source)

    conn = get_conn()
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT OR IGNORE INTO repos (name, source, ingested_at) VALUES (?, ?, ?)",
        (name, source, now),
    )
    repo_id = conn.execute(
        "SELECT id FROM repos WHERE name = ?", (name,)
    ).fetchone()["id"]

    added = 0
    for c in repo.iter_commits(max_count=limit):
        local = c.committed_datetime          # time on the author's own clock
        stats = c.stats.total                  # files, insertions, deletions
        first_line = c.message.strip().split("\n")[0][:200]
        cur = conn.execute(
            """INSERT OR IGNORE INTO commits
            (repo_id, hash, author_name, author_email, committed_at, hour,
             weekday, message, files_changed, insertions, deletions, is_merge)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                repo_id,
                c.hexsha,
                c.author.name,
                c.author.email,
                local.astimezone(timezone.utc).isoformat(),
                local.hour,
                local.weekday(),
                first_line,
                stats["files"],
                stats["insertions"],
                stats["deletions"],
                1 if len(c.parents) > 1 else 0,
            ),
        )
        added += cur.rowcount

    conn.commit()
    total = conn.execute(
        "SELECT COUNT(*) AS n FROM commits WHERE repo_id = ?", (repo_id,)
    ).fetchone()["n"]
    conn.close()
    return {"repo": name, "new_commits": added, "total_commits": total}