"""Download and fetch behaviour, offline.

Everything here uses fake sessions: no network. The cases are the silent
failures that used to be cached as good data or reported as success.
"""

import io
import zipfile

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from metrics.sources import fetchers
from metrics.sources import registry as reg
from metrics.sources.http import DownloadError, FetchFailed, download


class FakeResp:
    def __init__(self, body=b"", status=200, data=None):
        self.body = body
        self.status_code = status
        self._data = data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=1):
        yield self.body

    def json(self):
        return self._data


class FakeSession:
    """``handler(url, params)`` returns a FakeResp; calls are recorded."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def get(self, url, params=None, **kwargs):
        self.calls.append((url, params))
        return self.handler(url, params)


def zip_bytes(**members: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in members.items():
            zf.writestr(name, text)
    return buf.getvalue()


GOOD_ZIP = zip_bytes(**{"data.csv": "a,b\n1,2\n"})


# ----------------------------------------------------------------- download
def test_download_rejects_an_html_page_served_with_status_200(tmp_path):
    sess = FakeSession(lambda u, p: FakeResp(b"<html>Not Found</html>"))
    dest = tmp_path / "fmr_fy2014.zip"
    with pytest.raises(DownloadError):
        download("https://x/f.zip", dest, sess=sess, expect="zip")
    assert not dest.exists()
    assert not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize(
    "body", [b"", b"<html>oops</html>", b'{"error": "rate limited"}']
)
def test_download_rejects_non_csv_bodies_for_a_csv(tmp_path, body):
    sess = FakeSession(lambda u, p: FakeResp(body))
    dest = tmp_path / "x.csv"
    with pytest.raises(DownloadError):
        download("https://x/f.csv", dest, sess=sess, expect="csv")
    assert not dest.exists()


def test_download_keeps_a_good_file_and_does_not_refetch_it(tmp_path):
    sess = FakeSession(lambda u, p: FakeResp(GOOD_ZIP))
    dest = tmp_path / "f.zip"
    download("https://x/f.zip", dest, sess=sess, expect="zip")
    download("https://x/f.zip", dest, sess=sess, expect="zip")
    assert dest.read_bytes() == GOOD_ZIP
    assert len(sess.calls) == 1  # second call served from the valid cache


def test_a_poisoned_cached_file_is_downloaded_again(tmp_path):
    dest = tmp_path / "f.zip"
    dest.write_bytes(b"<html>old soft 404</html>")
    sess = FakeSession(lambda u, p: FakeResp(GOOD_ZIP))
    download("https://x/f.zip", dest, sess=sess, expect="zip")
    assert dest.read_bytes() == GOOD_ZIP
    assert len(sess.calls) == 1


def test_an_http_error_leaves_no_partial_file(tmp_path):
    sess = FakeSession(lambda u, p: FakeResp(b"nope", status=503))
    dest = tmp_path / "f.zip"
    with pytest.raises(requests.HTTPError):
        download("https://x/f.zip", dest, sess=sess, expect="zip")
    assert not dest.exists() and not list(tmp_path.glob("*.part"))


# -------------------------------------------------------------------- HCRIS
@pytest.fixture
def raw(settings, tmp_path):
    settings.RAW_DATA_DIR = tmp_path
    return tmp_path


def use_session(monkeypatch, handler):
    sess = FakeSession(handler)
    monkeypatch.setattr(fetchers, "session", lambda: sess)
    return sess


def test_hcris_pages_until_empty_even_if_the_server_caps_page_size(
    raw, monkeypatch
):
    rows = [{"prvdr_num": str(i)} for i in range(5)]

    def handler(url, params):  # server ignores size=5000 and serves 2 rows
        off = params["offset"]
        return FakeResp(data=rows[off : off + 2])

    sess = use_session(monkeypatch, handler)
    (path,) = fetchers.fetch_hcris(years=[2014])
    assert path.read_text().count("\n") == 6  # header + all 5 rows
    assert len(sess.calls) == 4  # offsets 0, 2, 4 and the empty page at 5


@pytest.mark.parametrize(
    "data", [{"error": "bad request"}, []], ids=["json-error", "empty"]
)
def test_hcris_error_or_empty_response_fails_and_caches_nothing(
    raw, monkeypatch, data
):
    use_session(monkeypatch, lambda u, p: FakeResp(data=data))
    with pytest.raises(FetchFailed) as exc:
        fetchers.fetch_hcris(years=[2014])
    assert exc.value.failed == ["hcris 2014"]
    assert not (raw / "hcris" / "hcris_2014.csv").exists()


def test_hcris_stops_if_the_api_ignores_offset(raw, monkeypatch):
    use_session(monkeypatch, lambda u, p: FakeResp(data=[{"a": "1"}]))
    with pytest.raises(FetchFailed):
        fetchers.fetch_hcris(years=[2014])


def test_hcris_refetches_a_cached_file_that_is_empty(raw, monkeypatch):
    dest = raw / "hcris" / "hcris_2014.csv"
    dest.parent.mkdir(parents=True)
    dest.write_text("\r\n")  # what an empty API response used to cache
    use_session(
        monkeypatch,
        lambda u, p: FakeResp(data=[{"a": "1"}] if p["offset"] == 0 else []),
    )
    (path,) = fetchers.fetch_hcris(years=[2014])
    assert path.read_text().splitlines() == ["a", "1"]


# -------------------------------------------------------------------- SAHIE
SAHIE_HEADER = (
    "year,statefips,agecat,iprcat,geocat,racecat,sexcat,NIPR,NUI,nui_moe"
)


def sahie_zip(*rows: str) -> bytes:
    return zip_bytes(**{"sahie.csv": "\n".join([SAHIE_HEADER, *rows]) + "\n"})


def test_reduce_sahie_keeps_only_state_all_race_both_sex_rows(tmp_path):
    z = tmp_path / "s.zip"
    z.write_bytes(
        sahie_zip(
            "2014,48,1,3,40,0,0,100,50,5",  # state, all races, both sexes
            "2014,48001,1,3,50,0,0,10,5,1",  # county
            "2014,48,1,3,40,1,0,10,5,1",  # one race only
            "2014,48,1,3,40,0,1,10,5,1",  # one sex only
        )
    )
    dest = tmp_path / "out.csv"
    assert fetchers.reduce_sahie_zip(z, dest) == 1
    assert dest.read_text().splitlines()[1] == "2014,48,1,3,100,50,5"


def test_sahie_year_with_no_state_rows_fails_instead_of_caching_a_header(
    raw, monkeypatch
):
    monkeypatch.setattr(reg, "SAHIE_FIRST_YEAR", 2014)
    monkeypatch.setattr(reg, "SAHIE_LAST_YEAR", 2014)

    def fake_download(url, dest, **kw):
        dest.write_bytes(sahie_zip("2014,48001,1,3,50,0,0,10,5,1"))
        return dest

    monkeypatch.setattr(fetchers, "download", fake_download)
    with pytest.raises(FetchFailed) as exc:
        fetchers.fetch_sahie()
    assert exc.value.failed == ["sahie 2014"]
    assert not (raw / "sahie" / "sahie_state_2014.csv").exists()
    assert not list((raw / "sahie").glob("*.zip"))  # temp zip cleaned up


# ------------------------------------------------- failures are not swallowed
def test_cms64_tries_every_year_then_reports_the_failed_ones(raw, monkeypatch):
    monkeypatch.setattr(reg, "FMR_FIRST_FY", 2014)
    monkeypatch.setattr(reg, "FMR_LAST_FY", 2016)

    def fake_download(url, dest, **kw):
        if "2015" in dest.name:
            raise requests.HTTPError("HTTP 503")
        dest.write_bytes(GOOD_ZIP)
        return dest

    monkeypatch.setattr(fetchers, "download", fake_download)
    with pytest.raises(FetchFailed) as exc:
        fetchers.fetch_cms64()
    assert exc.value.failed == ["cms64 FY2015"]
    assert [p.name for p in exc.value.files] == [
        "fmr_fy2014.zip",
        "fmr_fy2016.zip",
    ]


def test_fetch_command_exits_nonzero_when_a_download_failed(monkeypatch):
    def failing(force=False, log=print):
        raise FetchFailed([], ["cms64 FY2015"])

    monkeypatch.setattr(fetchers, "fetch_cms64", failing)
    with pytest.raises(CommandError, match="cms64 FY2015"):
        call_command("fetch_cms64")


def test_fetch_command_reports_success_when_everything_downloaded(
    monkeypatch,
):
    monkeypatch.setattr(
        fetchers, "fetch_cms64", lambda force=False, log=print: []
    )
    out = io.StringIO()
    call_command("fetch_cms64", stdout=out)
    assert "0 file(s) ready" in out.getvalue()


def test_acs_connection_error_does_not_leak_the_api_key(raw, monkeypatch):
    monkeypatch.setenv("CENSUS_API_KEY", "SECRETKEY123")
    monkeypatch.setattr(reg, "ACS_FIRST_YEAR", 2019)
    monkeypatch.setattr(reg, "ACS_LAST_YEAR", 2019)

    def boom(url, params):
        raise requests.ConnectionError(
            "https://api.census.gov/?key=SECRETKEY123"
        )

    use_session(monkeypatch, boom)
    logs: list[str] = []
    with pytest.raises(FetchFailed) as exc:
        fetchers.fetch_acs(log=logs.append)
    assert exc.value.failed == ["acs 2019"]
    assert "SECRETKEY123" not in "\n".join(logs)
