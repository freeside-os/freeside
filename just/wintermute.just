# Freeside Wintermute packaging agent orchestrations
set dotenv-load := false
set working-directory := ".."

# Run wintermute interactive command line interface (or with optional query)
run query="":
    cd wintermute && uv run adk run app {{ if query == "" { "" } else { quote(query) } }}

# Start the local ADK Web UI
web:
    cd wintermute && uv run adk web app \
        2>&1 | tee .adk/server.log

# Run the revamped wintermute Click CLI with any command and arguments
cli *args="":
    cd wintermute && uv run python -m app.cli {{args}}

# Run wintermute tests
tests:
    cd wintermute && uv run pytest
