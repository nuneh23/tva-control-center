from datetime import datetime, timezone

import numpy as np
import pandas as pd
import ruptures as rpt

from database import get_conn
from detect import load_commits

MIN_WEEKS = 8
PENALTY_FACTOR = 1.0  # higher = fewer, stronger events
NOTE = ("A nexus event marks a week where the project's pattern of activity "
        "changed. It describes a change, not a problem. A human should look "
        "at the commits around that week.")


def weekly_series(df):
    """Group commits into weeks (Monday start), keeping empty weeks as zero."""
    df = df.copy()
    when = pd.to_datetime(df["committed_at"], utc=True).dt.tz_convert(None)
    df["size"] = df["insertions"] + df["deletions"]
    df["week"] = when.dt.normalize() - pd.to_timedelta(when.dt.weekday, unit="D")
    weekly = df.groupby("week").agg(
        commits=("hash", "count"),
        typical_size=("size", "median"),
        authors=("author_name", "nunique"),
    )
    all_weeks = pd.date_range(weekly.index.min(), weekly.index.max(), freq="7D")
    return weekly.reindex(all_weeks).fillna(0)


def find_nexus_events(weekly):
    signal = np.column_stack([
        np.log1p(weekly["commits"].to_numpy(dtype=float)),
        np.log1p(weekly["typical_size"].to_numpy(dtype=float)),
    ])
    spread = signal.std(axis=0)
    spread[spread == 0] = 1.0
    signal = (signal - signal.mean(axis=0)) / spread

    n = len(signal)
    penalty = PENALTY_FACTOR * np.log(n) * signal.shape[1]

    breaks = rpt.Pelt(model="l2", min_size=2, jump=1).fit(signal).predict(pen=penalty)
    breaks = [b for b in breaks if b < n]

    edges = [0] + breaks + [n]
    events = []
    for k in range(1, len(edges) - 1):
        before = weekly.iloc[edges[k - 1]:edges[k]]
        after = weekly.iloc[edges[k]:edges[k + 1]]

        c_before, c_after = float(before["commits"].mean()), float(after["commits"].mean())
        s_before = float(before.loc[before["commits"] > 0, "typical_size"].median() or 0)
        s_after = float(after.loc[after["commits"] > 0, "typical_size"].median() or 0)

        commit_shift = np.log((c_after + 0.5) / (c_before + 0.5))
        size_shift = np.log((s_after + 1) / (s_before + 1))

        if abs(commit_shift) >= abs(size_shift):
            kind = "Activity surge" if commit_shift > 0 else "Activity drop"
        else:
            kind = "Bigger commits" if size_shift > 0 else "Smaller commits"

        events.append({
            "week_start": weekly.index[edges[k]].strftime("%Y-%m-%d"),
            "kind": kind,
            "description": (
                f"From the week of {weekly.index[edges[k]].strftime('%d %b %Y')}: "
                f"commits per week went from {c_before:.1f} to {c_after:.1f}, "
                f"and the typical commit size went from {s_before:.0f} to "
                f"{s_after:.0f} lines."
            ),
            "commits_before": round(c_before, 2),
            "commits_after": round(c_after, 2),
            "size_before": round(s_before, 1),
            "size_after": round(s_after, 1),
        })

    return events


def run_nexus(repo_name):
    repo_id, df = load_commits(repo_name)
    if repo_id is None:
        raise ValueError("Repo not found. Ingest it first.")

    weekly = weekly_series(df)
    if len(weekly) < MIN_WEEKS:
        raise ValueError(
            f"Need at least {MIN_WEEKS} weeks of history, but this repo covers "
            f"only {len(weekly)}. Try a repo with a longer history."
        )

    events = find_nexus_events(weekly)

    conn = get_conn()
    conn.execute("DELETE FROM nexus_events WHERE repo_id = ?", (repo_id,))
    now = datetime.now(timezone.utc).isoformat()
    for e in events:
        conn.execute(
            """INSERT INTO nexus_events
               (repo_id, week_start, kind, description, commits_before,
                commits_after, size_before, size_after, detected_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (repo_id, e["week_start"], e["kind"], e["description"],
             e["commits_before"], e["commits_after"], e["size_before"],
             e["size_after"], now),
        )

    conn.commit()
    conn.close()
    return {
        "repo": repo_name,
        "weeks_analyzed": int(len(weekly)),
        "nexus_events": len(events),
        "note": NOTE,
    }


def get_nexus(repo_name):
    conn = get_conn()
    repo = conn.execute(
        "SELECT id FROM repos WHERE name = ?", (repo_name,)
    ).fetchone()
    if repo is None:
        conn.close()
        raise ValueError("Repo not found. Ingest it first.")

    rows = conn.execute(
        """SELECT week_start, kind, description, commits_before, commits_after,
                  size_before, size_after
           FROM nexus_events WHERE repo_id = ? ORDER BY week_start""",
        (repo["id"],),
    ).fetchall()
    conn.close()
    return {"repo": repo_name, "note": NOTE, "events": [dict(r) for r in rows]}