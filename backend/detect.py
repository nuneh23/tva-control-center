import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from database import get_conn

# The numbers (features) the model looks at for every commit
FEATURES = [
    "log_size",          # how many lines were added + removed
    "log_files",         # how many files were touched
    "night",             # 1 if made between 22:00 and 06:00 (author's clock)
    "weekend",           # 1 if made on Saturday or Sunday
    "log_gap",           # hours since the previous commit
    "log_author_ratio",  # size compared with this author's usual size
    "delete_ratio",      # share of changed lines that were removed
    "is_merge",          # 1 if it is a merge commit
]
MIN_COMMITS = 30
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
        "Saturday", "Sunday"]
DISCLAIMER = ("Flags mean 'unusual compared with the rest of this repository', "
              "not 'wrong' or 'bad'. Commit counts and sizes do not measure "
              "real contribution. A human should review every flag.")


def load_commits(repo_name):
    conn = get_conn()
    repo = conn.execute(
        "SELECT id FROM repos WHERE name = ?", (repo_name,)
    ).fetchone()
    if repo is None:
        conn.close()
        return None, None
    rows = conn.execute(
        """SELECT hash, author_name, committed_at, hour, weekday, message,
                  files_changed, insertions, deletions, is_merge
           FROM commits WHERE repo_id = ? ORDER BY committed_at""",
        (repo["id"],),
    ).fetchall()
    conn.close()
    return repo["id"], pd.DataFrame([dict(r) for r in rows])


def build_features(df):
    df = df.copy()
    df["when"] = pd.to_datetime(df["committed_at"], utc=True)
    df = df.sort_values("when").reset_index(drop=True)

    df["size"] = df["insertions"] + df["deletions"]
    df["log_size"] = np.log1p(df["size"])
    df["log_files"] = np.log1p(df["files_changed"])
    df["night"] = ((df["hour"] < 6) | (df["hour"] >= 22)).astype(int)
    df["weekend"] = (df["weekday"] >= 5).astype(int)

    gap = df["when"].diff().dt.total_seconds() / 3600
    df["gap_hours"] = gap.fillna(gap.median())
    df["log_gap"] = np.log1p(df["gap_hours"])

    # Compare each commit with its own author's usual size
    repo_median = df["size"].median()
    counts = df.groupby("author_name")["size"].transform("count")
    author_median = df.groupby("author_name")["size"].transform("median")
    df["has_history"] = counts >= 5
    df["baseline"] = author_median.where(df["has_history"], repo_median)
    df["log_author_ratio"] = np.log1p(df["size"] / df["baseline"].clip(lower=1))

    df["delete_ratio"] = df["deletions"] / df["size"].clip(lower=1)
    df["is_merge"] = df["is_merge"].astype(int)
    return df


def explain(row, median_files, p95_files):
    """Turn the numbers into plain-English reasons (the most important first)."""
    reasons = []
    size = int(row["size"])
    base = max(float(row["baseline"]), 1.0)
    who = "this author's typical commit" if row["has_history"] else "the repo's typical commit"

    if size >= 100 and size >= 5 * base:
        reasons.append(f"Changed {size} lines, about {size / base:.0f}x {who} ({base:.0f} lines).")
    if row["files_changed"] >= max(10, p95_files):
        reasons.append(f"Touched {int(row['files_changed'])} files (the typical commit touches {median_files:.0f}).")
    if row["delete_ratio"] >= 0.9 and size >= 100:
        reasons.append(f"Mostly removals: {row['delete_ratio'] * 100:.0f}% of the changed lines were deleted.")
    if row["night"]:
        reasons.append(f"Made at {int(row['hour']):02d}:00 on the author's own clock (outside 06:00 to 22:00).")
    if row["gap_hours"] > 24 * 14:
        reasons.append(f"First commit after {row['gap_hours'] / 24:.0f} days of quiet.")
    if row["gap_hours"] * 60 < 5:
        mins = round(row["gap_hours"] * 60)
        unit = "minute" if mins == 1 else "minutes"
        reasons.append(f"Came only {mins} {unit} after the previous commit.")
    if row["weekend"]:
        reasons.append(f"Made on a {DAYS[int(row['weekday'])]}.")
    if not reasons:
        reasons.append("An unusual mix of size, timing and file count compared with the rest of this repo.")
    return reasons[:3]


def severity(score):
    if score >= 0.65:
        return "HIGH"
    if score >= 0.58:
        return "MEDIUM"
    return "LOW"


def run_detection(repo_name, contamination=0.05):
    repo_id, df = load_commits(repo_name)
    if repo_id is None:
        raise ValueError("Repo not found. Ingest it first.")
    if len(df) < MIN_COMMITS:
        raise ValueError(
            f"Need at least {MIN_COMMITS} commits to learn what is normal, "
            f"but this repo has {len(df)}."
        )

    df = build_features(df)
    X = df[FEATURES].to_numpy()

    model = IsolationForest(
        n_estimators=200, contamination=contamination, random_state=42
    )
    model.fit(X)
    df["anomaly_score"] = -model.score_samples(X)   # higher = more unusual
    df["is_flagged"] = model.predict(X) == -1

    median_files = float(df["files_changed"].median())
    p95_files = float(df["files_changed"].quantile(0.95))

    conn = get_conn()
    conn.execute(
        "DELETE FROM flags WHERE repo_id = ? AND status = 'open'", (repo_id,)
    )
    now = datetime.now(timezone.utc).isoformat()
    counts = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for _, row in df[df["is_flagged"]].iterrows():
        sev = severity(float(row["anomaly_score"]))
        counts[sev] += 1
        conn.execute(
            """INSERT OR IGNORE INTO flags
               (repo_id, commit_hash, anomaly_score, severity, reasons,
                detected_at, status)
               VALUES (?, ?, ?, ?, ?, ?, 'open')""",
            (
                repo_id,
                row["hash"],
                round(float(row["anomaly_score"]), 4),
                sev,
                json.dumps(explain(row, median_files, p95_files)),
                now,
            ),
        )
    conn.commit()
    conn.close()
    return {
        "repo": repo_name,
        "commits_analyzed": int(len(df)),
        "flagged": int(df["is_flagged"].sum()),
        "high": counts["HIGH"],
        "medium": counts["MEDIUM"],
        "low": counts["LOW"],
        "contamination": contamination,
    }


def get_flags(repo_name, limit=20):
    conn = get_conn()
    repo = conn.execute(
        "SELECT id FROM repos WHERE name = ?", (repo_name,)
    ).fetchone()
    if repo is None:
        conn.close()
        raise ValueError("Repo not found. Ingest it first.")
    rows = conn.execute(
        """SELECT f.commit_hash, f.anomaly_score, f.severity, f.reasons,
                  f.status, c.author_name, c.committed_at, c.message,
                  c.files_changed, c.insertions, c.deletions
           FROM flags f
           JOIN commits c ON c.repo_id = f.repo_id AND c.hash = f.commit_hash
           WHERE f.repo_id = ?
           ORDER BY f.anomaly_score DESC LIMIT ?""",
        (repo["id"], limit),
    ).fetchall()
    conn.close()
    flags = []
    for r in rows:
        item = dict(r)
        item["reasons"] = json.loads(item["reasons"])
        flags.append(item)
    return {"repo": repo_name, "disclaimer": DISCLAIMER, "flags": flags}