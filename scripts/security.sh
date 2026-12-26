#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
. "$script_dir/common.sh"
cd "$backend_dir"

run_bandit() {
    uv run bandit --configfile ./pyproject.toml -r ./src -lll -ii
}

run_pip_audit() {
    local cache_dir

    cache_dir="$(mktemp -d)"
    trap "rm -rf '${cache_dir}'" RETURN
    # PyPI has no version endpoint for the pinned upstream Pillow source.
    # Audit every installed distribution via OSV and keep PyPI checks for the registry lock.
    uv run pip-audit --local --strict --vulnerability-service osv --progress-spinner off --cache-dir "$cache_dir"
    uv export --locked --all-groups --no-emit-project --no-emit-package pillow \
        --output-file "$cache_dir/registry.txt" --quiet
    uv run pip-audit --strict --require-hashes --disable-pip -r "$cache_dir/registry.txt" \
        --progress-spinner off --cache-dir "$cache_dir"
}

action="${1:?action is required}"

ensure_backend_deps

case "$action" in
    bandit)
        run_bandit
        ;;
    pip-audit)
        run_pip_audit
        ;;
    security)
        run_bandit
        run_pip_audit
        ;;
    *)
        echo "Unknown security action: $action" >&2
        exit 2
        ;;
esac
