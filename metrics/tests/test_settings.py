"""Production settings fail closed. Checked in a fresh interpreter, because
the values are decided when ``config.settings`` is first imported."""

import json
import os
import subprocess
import sys

from django.conf import settings

PROBE = (
    "import json, config.settings as s;"
    "print(json.dumps([s.DEBUG, s.ALLOWED_HOSTS]))"
)


def load(**env):
    base = {k: v for k, v in os.environ.items() if not k.startswith("DJANGO_")}
    return subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=settings.BASE_DIR,
        env={**base, **env},
        capture_output=True,
        text=True,
    )


def test_with_no_environment_the_settings_refuse_to_start():
    proc = load()
    assert proc.returncode != 0
    assert "DJANGO_SECRET_KEY" in proc.stderr


def test_debug_is_off_unless_it_is_turned_on():
    proc = load(DJANGO_SECRET_KEY="x")
    assert proc.returncode == 0, proc.stderr
    debug, hosts = json.loads(proc.stdout)
    assert debug is False
    assert hosts == []  # nothing is served until hosts are configured


def test_debug_on_gives_the_local_defaults():
    proc = load(DJANGO_DEBUG="1")
    assert proc.returncode == 0, proc.stderr
    debug, hosts = json.loads(proc.stdout)
    assert debug is True
    assert "localhost" in hosts


def test_allowed_hosts_ignores_spaces_and_empty_entries():
    proc = load(DJANGO_SECRET_KEY="x", DJANGO_ALLOWED_HOSTS="a.com, b.com ,, ")
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)[1] == ["a.com", "b.com"]
