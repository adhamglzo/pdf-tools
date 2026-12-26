# PDF Tools (local)

An iLovePDF-style site that runs on this laptop only. Merge, Split, Compress, Rotate, Write (add text and images on top of a page).

## Setup (once)
```bash
cd ~/Downloads/pdf-tools
python -m venv .venv
source .venv/Scripts/activate
pip install -r requirements.txt
```
Strong compression needs Ghostscript (`C:\Program Files\gs\`).

## Run (Git Bash)
```bash
./run.sh
```
It activates the venv, starts the server and opens http://localhost:8000. Stop with Ctrl+C.

Manual way:
```bash
source .venv/Scripts/activate
uvicorn main:app --reload
```

## Structure
- `main.py` — FastAPI backend (`/merge`, `/split`, `/compress`, `/rotate`, `/write`, `/page`, `/pages`, `/thumbs`)
- `static/index.html` — UI (plain HTML + JS)
