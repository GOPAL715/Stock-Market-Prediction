# Contributing

Thanks for helping. Work is tracked as GitHub issues (tracker: #38) and the
forward plan lives in [docs/ROADMAP-IMPROVEMENTS.md](docs/ROADMAP-IMPROVEMENTS.md).

**Using an AI coding agent?** Point it at [AGENTS.md](AGENTS.md) — it holds the
repo map, testing tiers (fast CI gate vs nightly full suite), schema rules, the
A/B protocol, known pitfalls and the definition of done.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py            # http://127.0.0.1:5000
```

Tests and smoke:

```powershell
python -m unittest tests.test_prediction      # targeted suites
python scripts/smoke.py                       # end-to-end, must pass before a PR
```

Use `STOCK_MARKET_MODE=simulated` for fully offline work. Never commit
`stock.db`, `.env`, caches or credentials.

## Claiming work

1. Open the issue. Read **Depends on** — do not start before those are merged.
2. Comment **"I am working on this"**. The `claim` workflow assigns you and adds
   `status:in-progress`.
3. Branch from latest `main` using the branch name in the issue
   (e.g. `feat/2.1-regime-weights`).
4. If you have to stop, unassign yourself and comment what remains.

One owner per issue. Do not open a PR for an issue someone else owns without
agreeing in the thread first.

## Branches and commits

- Branch: `feat/<item>-<slug>`, `fix/<slug>`, `docs/<slug>`.
- Commits: short imperative subject, e.g.
  `feat: v1.55 regime-conditional weights (A/B SHIP)`.
- Keep the diff scoped to the issue. Unrelated cleanups belong in their own PR.

## The A/B gate (non-negotiable for model work)

Any change to weights, intervals, regimes, features or model versions must:

1. Ship with a `scripts/ab_*.py` experiment.
2. Use **identical data origins** for baseline and candidate (same symbols,
   same grid, same split).
3. Record the verdict in the script docstring — including REJECT verdicts.
4. Change production behaviour only on a measured win; otherwise close the issue
   with the verdict and leave the model untouched.

## CI

Two workflows run the same code at different depths:

- **`tests`** (every push/PR, required check): the fast offline suite list in
  `.github/workflows/tests.yml` plus `scripts/smoke.py`. Must stay under a few
  minutes; if you add a test to it, keep it offline and fast.
- **`full-tests`** (nightly + manual dispatch): the complete
  `python -m unittest discover -s tests`. Cold it is slow because the
  digest/screener tests forecast the whole universe — run it locally before a
  release tag, not on every commit.

Stuck runs are cancelled automatically by the concurrency group, and both jobs
have a hard timeout so a hang fails instead of sitting in the queue.

## Pull requests

Use the PR template. The minimum bar:

- `Closes #<issue>` in the body (one issue per PR).
- Acceptance checklist from the issue ticked.
- Targeted tests added/updated **and** `scripts/smoke.py` green — paste the
  commands you ran.
- Additive schema only; no destructive migrations.
- Docs touched when behaviour or configuration changes (`README.md`,
  `templates/learn.html`, `docs/`).
- Review from @GOPAL715 before merge; CI `tests` workflow must be green.

Draft PRs are welcome for early feedback — mark them draft until the checklist
is complete.

## Release cadence (maintainer)

One tag per merged sprint: bump the README heading, add the release note, run
smoke, commit, tag `vX.Y`, push `main` and the tag.
