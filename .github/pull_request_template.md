## What changed

<!-- One or two sentences. Link the roadmap item. -->

Closes #

Roadmap item: `x.y`

## How it was verified

```powershell
python -m unittest tests.<suite>
python scripts/smoke.py
```

<!-- Paste the relevant result lines. For UI changes, add before/after screenshots. -->

## Checklist

- [ ] Acceptance criteria from the linked issue are ticked there
- [ ] Targeted tests added/updated and green
- [ ] `python scripts/smoke.py` passes
- [ ] Additive schema only (no destructive migrations)
- [ ] Docs updated (`README.md` / `templates/learn.html` / `ROADMAP.md`) if behaviour or config changed
- [ ] No unrelated files in the diff
- [ ] One issue → one PR

## Model / parameter changes (delete if not applicable)

- [ ] A/B script committed under `scripts/` with a recorded SHIP or REJECT verdict
- [ ] Identical origins used for baseline and candidate
- [ ] Model version bumped only if shipped

## Release note (maintainer fills at merge)

**Version:** `vX.Y` — <!-- one line for README -->
