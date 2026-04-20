#!/bin/bash
echo "Starting mock web UI on http://127.0.0.1:8080 ..."
cd mrpeasy-mock
source .venv/bin/activate
uvicorn server.web_ui:app --host 127.0.0.1 --port 8080 --reload
