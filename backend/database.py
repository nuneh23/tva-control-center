import sqlite3
from pathlib import Path

# The data folder sits OUTSIDE backend so the server does not restart
# every time a repository is downloaded.
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "tva.db"


def get_conn():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS repos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        source TEXT NOT NULL,
        ingested_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS commits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        repo_id INTEGER NOT NULL,
        hash TEXT NOT NULL,
        author_name TEXT,
        author_email TEXT,
        committed_at TEXT NOT NULL,
        hour INTEGER,
        weekday INTEGER,
        message TEXT,
        files_changed INTEGER,
        insertions INTEGER,
        deletions INTEGER,
        is_merge INTEGER,
        UNIQUE(repo_id, hash)
    );
    CREATE TABLE IF NOT EXISTS flags (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        repo_id INTEGER NOT NULL,
        commit_hash TEXT NOT NULL,
        anomaly_score REAL NOT NULL,
        severity TEXT NOT NULL,
        reasons TEXT NOT NULL,
        detected_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        UNIQUE(repo_id, commit_hash)
    );
    CREATE TABLE IF NOT EXISTS commit_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL,
    commit_hash TEXT NOT NULL,
    file_path TEXT NOT NULL,
    insertions INTEGER,
    deletions INTEGER,
    UNIQUE(repo_id, commit_hash, file_path)
);

    CREATE TABLE IF NOT EXISTS nexus_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL,
    week_start TEXT NOT NULL,
    kind TEXT NOT NULL,
    description TEXT NOT NULL,
    commits_before REAL,
    commits_after REAL,
    size_before REAL,
    size_after REAL,
    detected_at TEXT NOT NULL,
    UNIQUE(repo_id, week_start)
);
    """)
    conn.commit()
    conn.close()  