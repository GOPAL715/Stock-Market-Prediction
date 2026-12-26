# Frontend and backend separation

The migration is incremental so the existing Flask application remains usable
while React screens are introduced.

## Current boundaries

```text
Stock-Market-Prediction/
��� app.py, app_runtime.py, *.py   Flask app and market/domain modules
��� web/                           Flask route blueprints and handlers
��� templates/, static/            Existing production UI
��� frontend/                      React + TypeScript + Vite migration surface
    ��� src/
        ��� components/            Feature UI and reusable UI primitives
        ��� lib/api.ts             Typed calls to existing Flask APIs
        ��� styles.css             Shared design tokens and responsive styles
```

The Flask API remains the source of backend behavior. The React development
server forwards `/api/*` to Flask, so the browser uses same-origin API paths.
The React app must distinguish API availability from market-data provenance and
freshness. `/api/health` reports server mode and real/simulated symbol counts;
it is not a per-quote freshness endpoint.

## Run both apps

Terminal 1, from the repository root:

```powershell
$env:STOCK_MARKET_MODE="simulated"
python app.py
```

Terminal 2:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. For a production frontend bundle, run
`npm run build` in `frontend/`. The current Flask deployment and templates are
unchanged by this phase.

## Migration order

1. Keep a typed frontend API module and reusable component/style boundaries.
2. Move Python source into a `backend/` package in a focused PR, preserving a
   root `app.py` compatibility entrypoint and existing test imports until each
   caller is migrated.
3. Migrate Flask-rendered pages to React one feature at a time, preserving API
   routes, authentication, error handling, and data behavior.
4. Change production serving only after all required pages, browser checks,
   offline behavior, and deployment paths pass.
5. Remove legacy templates/static UI only in a final separately reviewed step.

No database schema or user data changes are part of the frontend migration.

