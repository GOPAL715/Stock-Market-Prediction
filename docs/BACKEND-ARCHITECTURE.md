# Backend package layout

The canonical Python service is the `backend` package. It contains the Flask
application factory, market and forecasting services, database access, provider
integrations, and route blueprints.

```text
backend/
  app.py
  app_runtime.py
  db.py, market.py, prediction.py, ...
  web/
    runtime_handlers.py
    account.py, market.py, predictions.py, ...
app.py                 compatibility WSGI/development entry point
<module>.py            root import compatibility shims
web/<module>.py        old route import compatibility shims
```

## Stable entry points

- `python app.py` starts the development server.
- `app:app` remains the WSGI target used by Gunicorn and Docker.
- Legacy imports such as `from market import MarketEngine` resolve to the same
  implementation object as `from backend.market import MarketEngine`.
- New code should use `backend.*` and `backend.web.*` imports.

The shims contain no business logic. They preserve compatibility while callers
move to package-qualified imports. Templates, static assets, configuration,
SQLite locations, and API URLs remain rooted at the repository/application
working directory. The market universe loader intentionally continues to read
`universe_extra.json` from the repository root.

No database schema or user data is changed by this layout migration.

