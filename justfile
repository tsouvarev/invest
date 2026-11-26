set dotenv-load

RUN := 'uv run --frozen --env-file .env'
RUN_INVEST := RUN + ' python -u main.py'
WITH_CUTOFF := '--exclude-newer "7 days ago"'

format:
    {{ RUN }} ruff format .
    {{ RUN }} ruff check . --fix-only --unsafe-fixes
    just --fmt
    {{ RUN }} toml-sort *.toml --in-place --all --sort-first preview,select,project,name,version,requires-python --trailing-comma-inline-array
    {{ RUN }} mdformat docs

check:
    {{ RUN }} ruff check .
    {{ RUN }} pytest

install *packages:
    uv add {{ WITH_CUTOFF }} {{ packages }}

test *args:
    {{ RUN }} pytest {{ args }}

sync:
    uv sync --frozen

upgrade:
    uv lock --upgrade {{ WITH_CUTOFF }}
    just sync
    uv pip list --outdated {{ WITH_CUTOFF }}

show *args:
    {{ RUN_INVEST }} bonds show {{ args }}

info *args:
    {{ RUN_INVEST }} bonds info {{ args }}

draw *args:
    {{ RUN_INVEST }} bonds draw {{ args }}

dupes *args:
    {{ RUN_INVEST }} duplicates find {{ args }}

ratings *args:
    {{ RUN_INVEST }} bonds ratings {{ args }}

diff *args:
    {{ RUN_INVEST }} snaps diff {{ args }}

search *args:
    {{ RUN_INVEST }} bonds search {{ args }}

bl *args:
    {{ RUN_INVEST }} blacklist {{ args }}

help *args:
    {{ RUN_INVEST }} {{ args }} --help

adr *name:
    cp docs/adr/_template.md "docs/adr/`date --iso-8601=date` - {{ name }}.md"
