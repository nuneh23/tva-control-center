import json

import pandas as pd

from database import get_conn
from detect import build_features, load_commits

NOTE = ("These numbers describe activity, not the quality or value of anyone's "
        "work. Commit counts are not a measure of contribution.")


def _need_repo(repo_name):
    repo_id, df = load_commits(repo_name)
    if repo_id is None:
        raise ValueError("Repo not found. Ingest it first.")
    df = df.copy()
    df["when"] = pd.to_datetime(df["committed_at"], utc=True)
    df["size"] = df["insertions"] + df["deletions"]
    return repo_id, df


def _compare_phrase(now, typical):
    if typical is None or typical == 0:
        return "no earlier weeks to compare with"
    ratio = now / typical
    if ratio >= 1.5:
        return f"{ratio:.1f}x higher than usual"
    if ratio <= 0.67:
        return f"{ratio:.1f}x of usual (lower)"
    return "about the same as usual"


def weekly_summary(repo_name):
    """What changed in the latest week of data, compared with the 4 weeks before."""
    repo_id, df = _need_repo(repo_name)
    last = df["when"].max()

    def window(weeks_back):
        end = last - pd.Timedelta(days=7 * weeks_back)
        start = end - pd.Timedelta(days=7)
        return df[(df["when"] > start) & (df["when"] <= end)]

    def stats(d):
        return {
            "commits": int(len(d)),
            "lines_changed": int(d["size"].sum()),
            "active_authors": int(d["author_name"].nunique()),
        }

    this_week = window(0)
    earlier = [stats(window(w)) for w in range(1, 5)]
    have_history = df["when"].min() <= last - pd.Timedelta(days=7)
    typical = None
    if have_history:
        typical = {k: round(sum(e[k] for e in earlier) / 4, 1) for k in earlier[0]}

    now = stats(this_week)
    changes = []
    for key, label in [("commits", "Commits"), ("lines_changed", "Lines changed"),
                       ("active_authors", "Active authors")]:
        t = typical[key] if typical else None
        changes.append(
            f"{label}: {now[key]} this week vs about {t if t is not None else '?'} "
            f"in a typical week ({_compare_phrase(now[key], t)})."
        )

    conn = get_conn()
    hashes = list(this_week["hash"])
    flagged = []
    if hashes:
        marks = ",".join("?" * len(hashes))
        rows = conn.execute(
            f"""SELECT f.commit_hash, f.severity, c.message FROM flags f
                JOIN commits c ON c.repo_id = f.repo_id AND c.hash = f.commit_hash
                WHERE f.repo_id = ? AND f.commit_hash IN ({marks})""",
            [repo_id] + hashes,
        ).fetchall()
        flagged = [dict(r) for r in rows]

    top_files = []
    if hashes:
        rows = conn.execute(
            f"""SELECT file_path, COUNT(*) AS commits,
                       SUM(insertions + deletions) AS lines_changed
                FROM commit_files WHERE repo_id = ? AND commit_hash IN ({marks})
                GROUP BY file_path ORDER BY commits DESC, lines_changed DESC LIMIT 5""",
            [repo_id] + hashes,
        ).fetchall()
        top_files = [dict(r) for r in rows]
    conn.close()

    week_start = last - pd.Timedelta(days=7)
    return {
        "repo": repo_name,
        "note": NOTE,
        "latest_week": f"{week_start:%Y-%m-%d} to {last:%Y-%m-%d}",
        "this_week": now,
        "typical_week": typical,
        "what_changed": changes,
        "flagged_commits_this_week": flagged,
        "most_touched_files": top_files,
    }


def hotspots(repo_name, limit=10):
    """Files that are much busier in the last 4 weeks than their usual pace."""
    repo_id, _ = _need_repo(repo_name)
    conn = get_conn()
    rows = conn.execute(
        """SELECT cf.file_path, cf.insertions, cf.deletions, c.committed_at,
                  c.author_name
           FROM commit_files cf
           JOIN commits c ON c.repo_id = cf.repo_id AND c.hash = cf.commit_hash
           WHERE cf.repo_id = ?""",
        (repo_id,),
    ).fetchall()
    conn.close()
    if not rows:
        raise ValueError("No file data yet. Run the ingest step again for this repo.")

    df = pd.DataFrame([dict(r) for r in rows])
    df["when"] = pd.to_datetime(df["committed_at"], utc=True)
    df["lines"] = df["insertions"] + df["deletions"]
    last, first = df["when"].max(), df["when"].min()
    cut = last - pd.Timedelta(days=28)
    earlier_weeks = max((cut - first).days / 7, 1.0)

    recent = df[df["when"] > cut].groupby("file_path").agg(
        recent_commits=("when", "size"),
        recent_authors=("author_name", "nunique"),
        recent_lines=("lines", "sum"),
    )
    before = df[df["when"] <= cut].groupby("file_path").size().rename("earlier_commits")
    table = recent.join(before).fillna({"earlier_commits": 0})
    table["usual_per_4_weeks"] = table["earlier_commits"] / earlier_weeks * 4
    table["ratio"] = table["recent_commits"] / table["usual_per_4_weeks"].clip(lower=1.0)
    table = table[(table["recent_commits"] >= 3) & (table["ratio"] >= 3)]
    table = table.sort_values(["ratio", "recent_commits"], ascending=False).head(limit)

    out = []
    for path, r in table.iterrows():
        if r["earlier_commits"] == 0:
            why = (f"{int(r['recent_commits'])} commits in the last 4 weeks and no "
                   "earlier activity in the history we loaded: newly active file.")
        else:
            why = (f"{int(r['recent_commits'])} commits in the last 4 weeks, versus "
                   f"about {r['usual_per_4_weeks']:.1f} in a typical 4 weeks.")
        out.append({
            "file": path,
            "recent_commits": int(r["recent_commits"]),
            "recent_authors": int(r["recent_authors"]),
            "recent_lines_changed": int(r["recent_lines"]),
            "why": why,
        })
    return {
        "repo": repo_name,
        "note": NOTE,
        "window": f"{cut.strftime('%Y-%m-%d')} to {last.strftime('%Y-%m-%d')}",
        "hotspots": out,
    }


def compare_detectors(repo_name):
    """Isolation Forest (Day 3) versus a simple size-only statistical rule."""
    repo_id, df = _need_repo(repo_name)
    feats = build_features(df)

    cutoff = feats["size"].quantile(0.95)
    rule_hashes = set(feats.loc[feats["size"] > cutoff, "hash"])

    conn = get_conn()
    rows = conn.execute(
        "SELECT commit_hash, reasons FROM flags WHERE repo_id = ?", (repo_id,)
    ).fetchall()
    conn.close()
    if not rows:
        raise ValueError("No Isolation Forest flags yet. Run detection first (Day 3).")

    forest = {r["commit_hash"]: json.loads(r["reasons"]) for r in rows}
    forest_hashes = set(forest)

    both = forest_hashes & rule_hashes
    only_forest = forest_hashes - rule_hashes
    only_rule = rule_hashes - forest_hashes
    union = forest_hashes | rule_hashes
    msg = dict(zip(feats["hash"], feats["message"]))
    size = dict(zip(feats["hash"], feats["size"]))

    return {
        "repo": repo_name,
        "commits_analyzed": int(len(feats)),
        "size_rule": {
            "how": "flags the biggest 5% of commits by lines changed",
            "flagged": len(rule_hashes),
        },
        "isolation_forest": {
            "how": "looks at size, files, timing, gaps and author habits together",
            "flagged": len(forest_hashes),
        },
        "flagged_by_both": len(both),
        "agreement_percent": round(100 * len(both) / len(union)) if union else 0,
        "only_isolation_forest_examples": [
            {"message": msg[h], "first_reason": forest[h][0]}
            for h in list(only_forest)[:3]
        ],
        "only_size_rule_examples": [
            {"message": msg[h], "lines_changed": int(size[h])}
            for h in list(only_rule)[:3]
        ],
        "takeaway": (
            "Where the two methods disagree is where to look. On Day 5 we "
            "measure which one finds planted anomalies better."
        ),
    }