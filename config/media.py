"""Range-aware media file view for local disk storage (USE_S3=False).

Django's built-in `static()` helper refuses to serve files when DEBUG=False
and doesn't handle HTTP Range requests, which causes <audio> elements in Chrome
and Safari to stall on "Loading..." or fail when seeking. Serving MEDIA_ROOT
through this view keeps uploaded audio, PDFs, and map images working cleanly
in both local development and container deployments without S3.
"""

import mimetypes
import os
import re
from pathlib import Path

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.utils._os import safe_join
from django.utils.http import http_date

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_CHUNK_SIZE = 64 * 1024


def _iter_file_range(file_path, start, length):
    with open(file_path, "rb") as fh:
        fh.seek(start)
        remaining = length
        while remaining > 0:
            chunk = fh.read(min(_CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def serve_media(request, path):
    """Serve a file from MEDIA_ROOT with HTTP byte-range support for audio."""
    media_root = str(settings.MEDIA_ROOT)
    try:
        full_path = Path(safe_join(media_root, path))
    except ValueError as exc:
        raise Http404("Invalid media path.") from exc

    if not full_path.is_file():
        raise Http404("Media file does not exist.")

    stat_obj = full_path.stat()
    size = stat_obj.st_size
    content_type, encoding = mimetypes.guess_type(str(full_path))
    content_type = content_type or "application/octet-stream"

    range_header = request.META.get("HTTP_RANGE", "").strip()
    if range_header and size > 0:
        match = _RANGE_RE.match(range_header)
        if not match:
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{size}"
            return resp

        start_str, end_str = match.groups()
        if start_str == "" and end_str == "":
            resp = HttpResponse(status=416)
            resp["Content-Range"] = f"bytes */{size}"
            return resp

        if start_str == "":
            # Suffix byte-range: bytes=-N
            suffix = int(end_str)
            if suffix <= 0:
                resp = HttpResponse(status=416)
                resp["Content-Range"] = f"bytes */{size}"
                return resp
            start = max(0, size - suffix)
            end = size - 1
        else:
            start = int(start_str)
            end = int(end_str) if end_str != "" else size - 1
            if start >= size or end < start:
                resp = HttpResponse(status=416)
                resp["Content-Range"] = f"bytes */{size}"
                return resp
            end = min(end, size - 1)

        length = end - start + 1
        response = StreamingHttpResponse(
            _iter_file_range(full_path, start, length),
            status=206,
            content_type=content_type,
        )
        response["Content-Length"] = str(length)
        response["Content-Range"] = f"bytes {start}-{end}/{size}"
    else:
        response = FileResponse(open(full_path, "rb"), content_type=content_type)
        response["Content-Length"] = str(size)

    response["Accept-Ranges"] = "bytes"
    response["Access-Control-Allow-Origin"] = "*"
    response["Cache-Control"] = "public, max-age=86400"
    response["ETag"] = f'"{int(stat_obj.st_mtime)}-{size}"'
    response["Last-Modified"] = http_date(stat_obj.st_mtime)
    if encoding:
        response["Content-Encoding"] = encoding
    return response
