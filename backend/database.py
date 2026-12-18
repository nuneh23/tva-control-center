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
    """)
    conn.commit()
    conn.close()