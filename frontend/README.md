# NIFTY Intelligence - React Frontend

This is the separate React + TypeScript + Vite workspace. The existing Flask
application continues to serve the current production pages and API; this
frontend is an incremental migration surface and does not replace those pages
yet.

## Prerequisites

Install **Node.js LTS** (includes `npm`):

```powershell
winget install OpenJS.NodeJS.LTS
```

Restart PowerShell after installing.

## Run locally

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
3. Open **http://localhost:5173**. Vite proxies same-origin `/api/*` requests
   to Flask on `http://127.0.0.1:5000`.

## Scripts

- `npm run dev` - Start Vite dev server
- `npm run typecheck` - Run `tsc --noEmit`
- `npm run build` - Type-check and build to `frontend/dist/`

## Code boundaries

- `src/lib/api.ts` owns typed HTTP calls to Flask. Components should not call
  endpoints directly.
- `src/components/ui/` contains reusable source-owned UI primitives.
- `src/styles.css` owns the shared semantic theme tokens and responsive styles.
- `src/components/` contains feature-level UI such as the chart.
- `src/App.tsx` composes the page and its local state.

The current chart uses visibly labelled sample candles. A healthy Flask
`/api/health` response confirms the API is reachable; it does not confirm that
market quotes are live or fresh. The endpoint's `real_symbols` and
`simulated_symbols` counts are displayed separately from quote freshness.

## Flask backend

Flask remains at the repository root for compatibility with tests, scripts,
Docker (`app:app`), and current server-rendered routes. Local Flask development
uses `python app.py` from the repository root. Moving the Python modules into a
`backend/` package is a later migration step and must preserve these entrypoints
until all deployment and import paths are migrated.

