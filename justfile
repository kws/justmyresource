set shell := ["bash", "-euo", "pipefail", "-c"]

help:
    @just --list

format:
    ruff check . --fix
    ruff format .

# Tag a committed release and trigger GitHub Actions Trusted Publishing.
release ver:
    #!/usr/bin/env bash
    set -euo pipefail
    version={{quote(ver)}}
    [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+((a|b|rc)[0-9]+)?$ ]] || { echo "Invalid release version"; exit 1; }
    test "$(git branch --show-current)" = main || { echo "Release from main"; exit 1; }
    test -z "$(git status --porcelain)" || { echo "Commit changes before releasing"; exit 1; }
    current=$(uv run --no-project --python 3.12 python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
    test "$current" = "$version" || { echo "Expected pyproject.toml version $version, found $current"; exit 1; }
    read -r -p "Type $version to push v$version and publish to PyPI: " typed
    test "$typed" = "$version" || { echo "Aborted."; exit 1; }
    git tag -a "v$version" -m "JustMyResource $version"
    git push --atomic origin refs/heads/main "refs/tags/v$version"
