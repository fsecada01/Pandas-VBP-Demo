"""Settings for the test suite.

Production settings fail closed (DEBUG off, SECRET_KEY required). The tests
run offline against local files, so they opt in to the development defaults
here instead of weakening ``config.settings``.
"""

import os

os.environ.setdefault("DJANGO_DEBUG", "1")

from .settings import *  # noqa: E402,F401,F403
