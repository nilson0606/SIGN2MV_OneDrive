"""Paths in the lists ffmpeg's concat demuxer reads."""
from __future__ import annotations

import os


def concat_path(path: "str | os.PathLike[str]") -> str:
    """A path as it stands between the quotes of a `file '…'` line. A ' in it (the library in a folder like
    "Tom's songs") ended the quotes there, and every render failed."""
    return str(path).replace("'", "'\\''")
