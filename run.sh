#!/usr/bin/env bash
# Start PDF Tools: activate the venv, open the browser, run the server.
# Usage (Git Bash, inside this folder): ./run.sh    Stop with Ctrl+C.
cd "$(dirname "$0")"
source .venv/Scripts/activate
(sleep 2 && start http://localhost:8000) &
uvicorn main:app --reload
