import os
import asyncio
import subprocess
import json
from pathlib import Path
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Video Downloader API")

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

DOWNLOAD_DIR = Path("downloads")
DOWNLOAD_DIR.mkdir(exist_ok=True)

class DownloadRequest(BaseModel):
    url: str
    quality: str = "best"
    audio_only: bool = False

class FormatRequest(BaseModel):
    url: str

class ProgressFile:
    def __init__(self):
        self.path = DOWNLOAD_DIR / "progress.json"
        self.data = {}

    def load(self):
        if self.path.exists():
            self.data = json.loads(self.path.read_text())
        return self.data

    def save(self):
        self.path.write_text(json.dumps(self.data))

    def set(self, key, value):
        self.load()
        self.data[key] = value
        self.save()

    def get(self, key, default=None):
        self.load()
        return self.data.get(key, default)

progress = ProgressFile()

def map_quality(q, audio):
    if audio:
        return "bestaudio/best"
    return {
        "best": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "1080p": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]",
        "720p": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]",
        "480p": "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/best[height<=480][ext=mp4]",
        "360p": "bestvideo[height<=360][ext=mp4]+bestaudio[ext=m4a]/best[height<=360][ext=mp4]",
    }.get(q, "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best")

def get_video_info(url):
    cmd = ["yt-dlp", "-j", "--no-playlist", url]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise HTTPException(400, f"Erro ao buscar video: {r.stderr[:300]}")
    return json.loads(r.stdout)

@app.get("/")
def root():
    return {"status": "ok", "app": "Video Downloader API"}

@app.post("/info")
def video_info(req: FormatRequest):
    info = get_video_info(req.url)
    formats = []
    for f in info.get("formats", []):
        if f.get("height") or f.get("vcodec") != "none":
            formats.append({
                "id": f["format_id"],
                "ext": f.get("ext", "?"),
                "quality": f"{f.get('height', '?')}p" if f.get("height") else "audio",
                "filesize": f.get("filesize") or f.get("filesize_approx"),
            })
    return {
        "title": info.get("title", "?"),
        "duration": info.get("duration", 0),
        "thumbnail": info.get("thumbnail", ""),
        "channel": info.get("channel", ""),
        "views": info.get("view_count", 0),
        "formats": formats[:30],
    }

@app.post("/download")
def download_video(req: DownloadRequest, bg: BackgroundTasks):
    info = get_video_info(req.url)
    title = info.get("title", "video")
    safe = "".join(c for c in title if c.isalnum() or c in " _-").strip()[:80] or "video"

    ext = "mp3" if req.audio_only else "mp4"
    filename = f"{safe}.{ext}"
    filepath = DOWNLOAD_DIR / filename

    cmd = ["yt-dlp", "-f", map_quality(req.quality, req.audio_only),
           "-o", str(filepath), "--no-mtime", "--no-write-thumbnail"]
    if req.audio_only:
        cmd += ["-x", "--audio-format", "mp3"]
    cmd.append(req.url)

    bg.add_task(run_download, cmd, info["id"])
    return {"task_id": info["id"], "title": title, "filename": filename}

def run_download(cmd, task_id):
    progress.set(f"{task_id}_status", "downloading")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0:
        progress.set(f"{task_id}_status", "completed")
    else:
        progress.set(f"{task_id}_status", "error")
        progress.set(f"{task_id}_error", r.stderr[:300])

@app.get("/status/{task_id}")
def get_status(task_id: str):
    status = progress.get(f"{task_id}_status", "not_found")
    err = progress.get(f"{task_id}_error")
    r = {"task_id": task_id, "status": status}
    if err:
        r["error"] = err
    return r

@app.get("/file/{filename}")
def get_file(filename: str):
    p = DOWNLOAD_DIR / filename
    if not p.exists():
        raise HTTPException(404, "Arquivo nao encontrado")
    return FileResponse(p, filename=filename)

@app.get("/downloads")
def list_downloads():
    files = []
    for f in sorted(DOWNLOAD_DIR.iterdir(), key=os.path.getmtime, reverse=True):
        if f.suffix in (".mp4", ".mp3", ".m4a", ".webm"):
            files.append({
                "name": f.name,
                "size_mb": round(f.stat().st_size / (1024 * 1024), 1),
                "path": f.name,
            })
    return {"files": files}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
