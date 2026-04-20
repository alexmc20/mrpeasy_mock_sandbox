#!/bin/bash
echo "Starting mock server..."
cd mrpeasy-mock
source .venv/bin/activate
# Browser dev (e.g. Vite on 5173): CORS + no Basic Auth until the client sends keys.
export MRPEASY_MOCK_CORS_ORIGINS="${MRPEASY_MOCK_CORS_ORIGINS:-http://localhost:5173,http://127.0.0.1:5173}"
export MRPEASY_MOCK_REQUIRE_AUTH="${MRPEASY_MOCK_REQUIRE_AUTH:-0}"
uvicorn server.main:app --reload