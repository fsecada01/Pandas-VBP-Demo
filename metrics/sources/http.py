"""Small download helper shared by the fetch_* commands."""

from __future__ import annotations

from pathlib import Path

import requests
from django.conf import settings

TIMEOUT = (15, 180)


def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = settings.HTTP_USER_AGENT
    return s


def raw_dir(*parts: str) -> Path:
    path = Path(settings.RAW_DATA_DIR, *parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def download(
    url: str,
    dest: Path,
    *,
    force: bool = False,
    sess: requests.Session | None = None,
    params: dict | None = None,
) -> Path:
    """Download ``url`` to ``dest`` unless it is already cached.

    Writes to a temp name first so an interrupted download never leaves a
    truncated file that a later run would trust.
    """
    if dest.exists() and dest.stat().st_size > 0 and not force:
        return dest
    sess = sess or session()
    tmp = dest.with_suffix(dest.suffix + ".part")
    with sess.get(url, params=params, stream=True, timeout=TIMEOUT) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=1 << 16):
                fh.write(chunk)
    tmp.replace(dest)
    return dest
