# Ambica Logs — Weight & Labour Ledger

Lightweight, zero-dependency Python + SQLite web app for recording weight entries with automatic Net Weight (`Gross - Less`) and Amount (`Labour * Net Weight`) calculations, plus strict Owner-only ledger, totals, edit, delete, CSV/PDF/JSON backup, and user management.

## Run Locally
```powershell
py server.py
```
Open `http://127.0.0.1:8000`.
- Default Owner: `owner` / `owner123` (change immediately in **Users → Change Your Password**)
- Default Entry User: `staff1` / `staff123`

## Free Live Deployment Options
1. **Free Instant Live URL via Cloudflare Tunnel** (`cloudflared` is installed on this PC):
   Run `py server.py` in one terminal and `cloudflared tunnel --url http://127.0.0.1:8000` in another. Your data stays on your own disk with no cloud storage limits.
2. **Free 24/7 Cloud Hosting (PythonAnywhere)**:
   Upload `server.py` and `static/` to a free PythonAnywhere account (SQLite file `ambica_logs.db` is stored persistently on disk).
3. **Render / Railway / Koyeb / Fly.io**:
   Push this repository to GitHub and deploy using the included `Procfile`, `Dockerfile`, or `render.yaml`. Note: on free ephemeral containers without a persistent disk, periodically download **Backup JSON** from the Owner Ledger.
