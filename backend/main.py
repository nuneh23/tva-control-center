from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from database import get_conn, init_db
from detect import get_flags, run_detection
from ingest import ingest_repo
from insights import compare_detectors, hotspots, weekly_summary
from nexus import get_nexus, run_nexus

app = FastAPI(title="TVA Control Center")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

init_db()


class IngestRequest(BaseModel):
    source: str
    limit: int = 200


@app.get("/api/status")
def status():
    return {"message": "TVA archives online. The Sacred Timeline is secure."}


@app.post("/api/ingest")
def ingest(req: IngestRequest):
    try:
        return ingest_repo(req.source, req.limit)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not read repo: {e}")


@app.get("/api/repos")
def list_repos():
    conn = get_conn()
    rows = conn.execute(
        """SELECT r.name, r.source, r.ingested_at, COUNT(c.id) AS commits
           FROM repos r LEFT JOIN commits c ON c.repo_id = r.id
           GROUP BY r.id"""
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.get("/api/commits/{repo_name}")
def get_commits(repo_name: str, limit: int = 50):
    conn = get_conn()
    repo = conn.execute(
        "SELECT id FROM repos WHERE name = ?", (repo_name,)
    ).fetchone()
    if repo is None:
        conn.close()
        raise HTTPException(status_code=404, detail="Repo not found. Ingest it first.")
    rows = conn.execute(
        """SELECT hash, author_name, committed_at, hour, message,
                  files_changed, insertions, deletions, is_merge
           FROM commits WHERE repo_id = ?
           ORDER BY committed_at DESC LIMIT ?""",
        (repo["id"], limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/detect/{repo_name}")
def detect(repo_name: str, contamination: float = 0.05):
    contamination = min(max(contamination, 0.01), 0.2)
    try:
        return run_detection(repo_name, contamination)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/flags/{repo_name}")
def flags(repo_name: str, limit: int = 20):
    try:
        return get_flags(repo_name, limit)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/api/nexus/{repo_name}")
def nexus_run(repo_name: str):
    try:
        return run_nexus(repo_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/nexus/{repo_name}")
def nexus_list(repo_name: str):
    try:
        return get_nexus(repo_name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/summary/{repo_name}")
def summary(repo_name: str):
    try:
        return weekly_summary(repo_name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/hotspots/{repo_name}")
def file_hotspots(repo_name: str, limit: int = 10):
    try:
        return hotspots(repo_name, limit)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/compare/{repo_name}")
def compare(repo_name: str):
    try:
        return compare_detectors(repo_name)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))