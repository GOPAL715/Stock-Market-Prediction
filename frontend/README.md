# NIFTY Intelligence — React + TypeScript + Vite Frontend

Optional isolated frontend workspace (leaves existing Flask `templates/` and `static/` untouched).

## Prerequisites

Install **Node.js LTS** (includes `npm`):

```powershell
winget install OpenJS.NodeJS.LTS
```

Restart PowerShell after installing.

## Run Locally

1. Start the Flask backend in one terminal:
   ```powershell
   $env:STOCK_MARKET_MODE="simulated"
   .\.venv\Scripts\python.exe app.py
   ```
2. Start the Vite dev server in a second terminal:
   ```powershell
   cd frontend
   npm install
   npm run dev
   ```
3. Open **http://localhost:5173** (API calls to `/api/*` proxy automatically to `http://127.0.0.1:5000`).

## Scripts

- `npm run dev` — Start Vite dev server
- `npm run typecheck` — Run `tsc --noEmit`
- `npm run build` — Type-check and build production bundle to `frontend/dist/`
