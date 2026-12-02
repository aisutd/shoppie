"""Serve only the compiled frontend directory, never source/config files."""
import mimetypes
import os
from pathlib import Path
from urllib.parse import unquote


def serve_frontend(handler, path):
    directory = os.getenv("SHOPPIE_STATIC_DIR")
    if not directory:
        handler.send_json(404, {"error": "Not found."})
        return
    root = Path(directory).resolve()
    decoded = unquote(path)
    relative = "index.html" if decoded.rstrip("/") in ("", "/discover", "/listings") else decoded.lstrip("/")
    try:
        target = (root / relative).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError("Not a frontend file")
        data = target.read_bytes()
    except (OSError, ValueError):
        handler.send_json(404, {"error": "Not found."})
        return
    handler.send_response(200)
    handler.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "application/octet-stream")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(data)
