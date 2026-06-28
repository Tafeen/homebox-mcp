# Homebox MCP Server - Justfile
# https://github.com/casey/just

# Default target - list available commands
default:
    @just --list

# Start the MCP server in stdio mode (default)
start:
    uv run main.py

# Start the MCP server in streamable HTTP mode
start-http:
    uv run server_http.py

# Stop any running servers (kill processes on port 8000)
stop:
    pkill -f "server_http.py" || true

# Clean up - remove cache, logs, and temporary files
wipe:
    rm -rf .ruff_cache/
    rm -f debug_mcp.log
    find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
    find . -type f -name "*.pyc" -delete 2>/dev/null || true

# Run linting and formatting checks
lint-format:
    uv run ruff check .
    uv run ruff format --check .

# Run linting and auto-fix issues
lint-fix:
    uv run ruff check --fix .
    uv run ruff format .

# Run all unit tests
test:
    uv run pytest tests/ -v -k "not e2e"

# Run end-to-end tests (requires Docker)
test-e2e:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "=== Building MCP server image from source (homebox-mcp:e2e) ==="
    docker build -t homebox-mcp:e2e .
    echo "=== Starting E2E test environment (pinned Homebox v0.26.2) ==="
    docker-compose -f docker-compose.e2e.yml up -d --wait
    echo "=== Registering E2E test user ==="
    bash scripts/e2e-setup.sh
    echo "=== Running E2E tests (all 17 tools, verified against Homebox API) ==="
    HOMEBOX_URL=http://localhost:31745 \
    HOMEBOX_MCP_URL=http://localhost:31746 \
    HOMEBOX_USERNAME=e2e@test.local \
    HOMEBOX_PASSWORD="e2e-test-password-123!" \
    uv run pytest tests/e2e/ -v -m e2e
    EXIT_CODE=$?
    echo "=== Cleaning up E2E containers ==="
    docker-compose -f docker-compose.e2e.yml down -v --remove-orphans
    exit $EXIT_CODE

# Install dependencies
install:
    uv sync

# Check Python version and environment
info:
    @echo "Python version: $(cat .python-version)"
    @echo "Virtual env: $(uv run python --version)"
    @echo "MCP server: Homebox MCP"

# Build Docker image
docker-build:
    docker build -t homebox-mcp .

# Run Docker container
docker-run:
    docker run -p 8000:8000 \
        -e HOMEBOX_BASE_URL="https://your-homebox-instance.com" \
        -e HOMEBOX_USERNAME="your_homebox_username" \
        -e HOMEBOX_PASSWORD="your_homebox_password" \
        homebox-mcp
