# Freeside Wintermute Agentic Platform Orchestrations
set dotenv-load := false
set working-directory := ".."

# Run wintermute manifest file or enter interactive CLI menu
run *args="":
    cd wintermute && uv run python -m app.cli run {{ quote(args) }}

# Run the wintermute Click CLI with any command and arguments
cli *args="":
    cd wintermute && uv run python -m app.cli {{ quote(args) }}

# Run wintermute tests
tests:
    cd wintermute && uv run pytest
