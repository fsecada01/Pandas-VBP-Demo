# US health coverage and cost dashboard

A public, read-only Django + pandas dashboard of Medicaid/CHIP enrollment and
ACA expansion status, hospital emergency and uncompensated care spending
(including an ESTIMATED "Medicaid gap" cost with a low-high range), and health
plan costs, for the nation and each state, 2012 to today. Every number is
traced to a public source; anything computed is labeled an estimate and its
method is on the Methods page and in [docs/DESIGN.md](docs/DESIGN.md).

Pages: Overview, Coverage, Spending, Premiums, Methods, and `/state/<ABBR>/`.

## Run it

```bash
export DJANGO_DEBUG=1        # PowerShell: $env:DJANGO_DEBUG = "1"
uv sync
uv run python manage.py migrate
uv run python manage.py fetch_enrollment
uv run python manage.py fetch_cms64
uv run python manage.py fetch_hcris
uv run python manage.py fetch_sahie
uv run python manage.py fetch_costs
uv run python manage.py build_metrics
uv run python manage.py runserver
```

`DJANGO_DEBUG` defaults to off (settings fail closed), so every `manage.py`
command, not only `runserver`, needs `DJANGO_DEBUG=1` for local work; without
it the settings refuse to load until `DJANGO_SECRET_KEY` is set. The fetch
commands exit non-zero if any download fails or returns something that is not
the expected file.

Downloads are cached in `data/raw/` (gitignored); `build_metrics` writes the
processed tables to `data/db.sqlite3`. `fetch_acs` is optional: it needs a
free Census API key in the `CENSUS_API_KEY` environment variable and skips
cleanly without one.

For production set `DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS` (comma
separated), leave `DJANGO_DEBUG` unset, and run `collectstatic`.

## Develop

```bash
uv run pytest
uv run ruff check .
uv run black --check .
uv run isort --check-only .
```

Tests run offline against a tiny sample in `metrics/tests/fixtures/raw/`.
