"""Small download helper shared by the fetch_* commands."""

from __future__ import annotations

from pathlib import Path

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

TIMEOUT = (15, 180)

# A zip, and therefore an xlsx, starts with one of these signatures.
_ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")


class DownloadError(RuntimeError):
    """A response arrived but is not the file that was asked for."""


class FetchFailed(RuntimeError):
    """One or more downloads failed; ``files`` holds the ones that worked."""

    def __init__(self, files: list[Path], failed: list[str]) -> None:
        self.files = files
        self.failed = failed
        super().__init__(f"{len(failed)} download(s) failed")


def session() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = settings.HTTP_USER_AGENT
    # Retry rate limits and transient server errors instead of failing the file.
    retry = Retry(
        total=3,
        backoff_factor=1.0,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
    )
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    return s


def raw_dir(*parts: str) -> Path:
    path = Path(settings.RAW_DATA_DIR, *parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def check_file(path: Path, expect: str | None) -> None:
    """Raise ``DownloadError`` unless ``path`` looks like the expected kind.

    ``expect`` is ``"zip"`` (also xlsx), ``"csv"`` or ``None`` (non-empty
    only). This catches the usual silent failures: an HTML error page served
    with status 200, an empty body, or a JSON error object.
    """
    size = path.stat().st_size
    if size == 0:
        raise DownloadError(f"{path.name}: empty file")
    with open(path, "rb") as fh:
        head = fh.read(2048)
    if expect == "zip":
        if not head.startswith(_ZIP_MAGIC):
            raise DownloadError(f"{path.name}: not a zip/xlsx file")
    elif expect == "csv":
        text = head.decode("utf-8-sig", errors="replace").lstrip()
        if text[:1] in ("<", "{", "["):
            raise DownloadError(f"{path.name}: looks like HTML/JSON, not CSV")
        if "," not in text.split("\n", 1)[0]:
            raise DownloadError(f"{path.name}: no CSV header row")


def is_valid_cache(path: Path, expect: str | None) -> bool:
    """True if ``path`` exists and passes ``check_file``."""
    if not path.exists():
        return False
    try:
        check_file(path, expect)
    except DownloadError:
        return False
    return True


def download(
    url: str,
    dest: Path,
    *,
    force: bool = False,
    sess: requests.Session | None = None,
    params: dict | None = None,
    expect: str | None = None,
) -> Path:
    """Download ``url`` to ``dest`` unless a valid copy is already cached.

    Writes to a temp name first so an interrupted download never leaves a
    truncated file that a later run would trust, and checks the content
    before it replaces ``dest`` (see ``check_file``). A cached file that no
    longer passes the check is downloaded again.
    """
    if not force and is_valid_cache(dest, expect):
        return dest
    sess = sess or session()
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        with sess.get(url, params=params, stream=True, timeout=TIMEOUT) as resp:
            resp.raise_for_status()
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 16):
                    fh.write(chunk)
        check_file(tmp, expect)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dest)
    return dest
