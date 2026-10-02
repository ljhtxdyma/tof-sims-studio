## Summary

- Problem / trigger:
- Resulting behavior:
- Scope and affected modules:

## Change Class

- [ ] Parser / scientific logic
- [ ] Pipeline / reporting / results
- [ ] UI / i18n
- [ ] Plugin / runtime / packaging
- [ ] Documentation / governance
- [ ] Repository boundaries / reference documentation (no real RAW or generated assets)

## Verification

- [ ] Focused tests listed below
- [ ] `powershell -ExecutionPolicy Bypass -File scripts\quality.ps1`
- [ ] Real RAW / TOF-DR comparison updated or marked not applicable
- [ ] GUI/CLI smoke appropriate to the change
- [ ] `python scripts/repository_guard.py --staged` before the local commit
- [ ] Reviewed `git diff --cached`; no private data, credentials, environments, or generated artifacts

Commands, actual results, and evidence location (mark checks not run and explain why; CI configuration alone is not evidence of a successful run):

```text

```

## Evidence, Inference, and Risk

- Evidence:
- Inference:
- Remaining uncertainty:
- Rollback path:

## Scientific and Data Impact

- Changes to calibration, mass windows, cycle mapping, counts, processing state, or candidate interpretation (or not applicable):
- Representative input identity / hash and comparison method (keep real RAW outside the repository):
- Audit/provenance and cancellation/stale-result behavior:
- Updated user, maintenance, or scientific documentation:

## UI Checklist

- [ ] English and Simplified Chinese checked
- [ ] Small and large layouts checked
- [ ] Mouse/keyboard interaction checked
- [ ] Results, evidence, history, and errors remain visible
