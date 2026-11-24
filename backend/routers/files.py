import os
import storage

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter(tags=["files"])


@router.get("/files/serve/{path:path}")
def serve_local_file(path: str):
    """Serve files from local storage during development only."""
    if not storage.LOCAL_MODE:
        raise HTTPException(status_code=404, detail="Local file serving is disabled in S3 mode")

    file_path = (storage.LOCAL_ROOT / path).resolve()
    root = storage.LOCAL_ROOT.resolve()
    if not str(file_path).startswith(str(root) + os.sep) or not file_path.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    return FileResponse(str(file_path))
