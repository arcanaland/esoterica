alias reuse := lint-reuse

default:
    @just --list

# Every gate
check: verify-input build-check coverage validate test lint lint-slop lint-reuse

# Verify hash of vendored source input
verify-input:
    uv run --frozen esoterica verify-input

# Rebuild every source's dist/ file
build *sources:
    uv run --frozen esoterica build {{sources}}

# Rebuild into memory and fail if the committed dist/ file differs
build-check *sources:
    uv run --frozen esoterica build --check {{sources}}

# Every input line is mapped, dropped, or a build failure
coverage *sources:
    uv run --frozen esoterica coverage {{sources}}

# quick and dirty validator
validate *files:
    uv run --frozen esoterica-validate {{files}}

# The workspace's tests
test *args:
    uv run --frozen pytest {{args}}

# Formatting and lint, checked but not written
lint:
    uv run --frozen ruff format --check .
    uv run --frozen ruff check .

# Write the formatting and the fixable lint
fmt:
    uv run --frozen ruff format .
    uv run --frozen ruff check --fix .

# References to internal docs
lint-slop:
    ./scripts/slop-guard.sh

lint-reuse:
    uvx reuse lint

# Refuse to release a source under a version its built file does not state
release-check source version *args:
    uv run --frozen esoterica release-check {{source}} {{version}} {{args}}
