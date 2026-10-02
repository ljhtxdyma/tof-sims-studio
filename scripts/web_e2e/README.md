# Reproducible Web checks

Install Node.js 22 or newer, the Python project runtime, and Microsoft Edge. From the repository root:

```powershell
npm ci
powershell -ExecutionPolicy Bypass -File scripts/test_web.ps1 -StartServer
```

This runs JavaScript unit tests, starts a dedicated server on a free loopback port, runs the default browser suite, and stops only the server it started. The wrapper refuses to take over a port that is already in use. To run just the JavaScript tests, omit `-StartServer`.

For a server you started separately:

```powershell
python -m tof_sims_studio serve --port 8890 --no-browser
npm run test:web:e2e -- --base-url http://127.0.0.1:8890
```

The browser suite changes the server's active dataset. Use a dedicated instance, rather than an instance with ongoing work.

The default suite generates two tiny deterministic PHI RAW files: a 16 × 16 surface image and a six-cycle depth acquisition. It uses the real reader, automatic annotation, ion imaging, exact depth integration, volume reconstruction, reporting, and manual calibration APIs. `tests/test_metadata/test_web_harness.py` independently verifies that the real parser recovers the generated event counts and that automatic calibration finds multiple anchors. These fixtures provide integration evidence; they are not measured spectra or a substitute for RAW/TOF-DR numerical comparisons.

The cancellation case intentionally replaces annotation/job transport with a controlled running job and fails its SSE connection. It verifies that the actual UI falls back to polling, sends a cancellation request, and clears the progress bar. Backend cooperative cancellation is covered separately by the Python server tests. This injected case is labeled explicitly in `results.json`.

The shell also injects an unreadable directory item to verify keyboard access to its warning details; backend filesystem tests separately exercise actual metadata failures. Edge cases use the real directory API to verify folder address navigation and local name filtering without changing the loaded analysis. The depth workflow verifies native number-input validity, including the default 0.25 integration half-width, and checks that rejected half-width/rate drafts remain visible without requests, changed counts or a changed viewport. Evidence distinguishes these injected failures from the ordinary reader and analysis workflows.

## Configuration

All paths and the server URL are configurable; no user profile or workspace drive is hardcoded. `--raw` is for a surface/single-cycle RAW; `--depth-raw` is for a multi-cycle RAW. Omitted inputs use generated fixtures.

```powershell
npm run test:web:e2e -- --base-url http://127.0.0.1:8890 --raw "C:/data/surface.raw" --depth-raw "C:/data/depth.raw" --output-dir .validation/web-real
```

Use `--browser-executable PATH` for an installed Chromium-family executable, or `--channel chrome` for installed Chrome. On other operating systems, use the Node command with an installed supported browser; the PowerShell server wrapper targets Windows. No browser binary is downloaded by `npm ci`.

`--cases shell,edge,surface,depth,report,calibration` selects independent workflows. `--timeout 600000` increases the timeout for large real files. `--headed` displays the browser. Run `npm run test:web:e2e -- --help` for environment variable equivalents.

## Extended audits

`--cases curation,multivariate` exercises actual peak edits, validation rejection, undo/redo, add/delete, audit download, the reviewed report, and all three dense multivariate fits. It checks unchanged source spectra and both languages at a narrow viewport. `--cases candidate_review --llm-mode live` sends a real request to the configured local model and checks that advice leaves assignments unchanged and opens only an explicit manual editor. Start/load the local model before that case. These cases use the real API and generated RAW fixtures; they do not establish vendor accuracy.

The optional `responsive` case checks all seven views in Chinese and English at 390 and 1440 pixels, including the Open and Calibration dialogs. `interactions` checks native peak double-click selection, spectrum wheel/pan/log/reset, integration-window requests, TIC/colormap, repeated depth windows, clearing curves, and 3D camera movement without changing voxels.

```powershell
powershell -ExecutionPolicy Bypass -File scripts/test_web.ps1 -StartServer -Cases responsive,interactions -OutputDir .validation/web-extended
```

Generate synthetic format inputs and check the actual Web import boundary:

```powershell
python scripts/web_e2e/open_format_fixtures.py --include-standard --output-dir .validation/web-format-inputs
$env:TOF_WEB_FORMAT_DIR = '.validation/web-format-inputs'
powershell -ExecutionPolicy Bypass -File scripts/test_web.ps1 -StartServer -Cases formats -OutputDir .validation/web-formats
```

The format audit covers continuous imzML spectrum/ion imaging, the standard external-array fixture, and explicit rejection of H5/NPZ volumes and standalone IBD. H5/NPZ remain Qt volume inputs. It checks file-browser support flags and disabled RAW-only actions; it does not claim support for arbitrary imzML exporters or processed spectra with unequal axes.

`--cases llm --llm-mode offline` injects only unavailable-model status to check guidance without changing deterministic annotation. `--llm-mode live` uses the actual configured local model, requires it to be available, records its returned job, checks advisory results and their depth-window integration, and captures the dialog at both widths. The separate `llm_actions` case makes two actual model requests and checks horizontal scrolling, Locate and nearest-mass Match at 390 pixels. For the PowerShell wrapper, set `TOF_WEB_LLM_MODE=live`. Model startup/loading is a separate operator action.

To reproduce the empty-model failure and retry without depending on a model's random output:

```powershell
python scripts/web_e2e/controlled_llm_server.py --output-dir .validation/web-llm-failure
```

This starts a controlled HTTP completion service plus the real application on separate free loopback ports. Only this test process overrides the model configuration. Empty and valid replies alternate; the browser checks real job failure, English/Chinese retry guidance, preserved description, successful retry and unchanged deterministic annotation. `controlled-llm-http.json` explicitly labels every synthetic response. The user's model service is untouched. This is failure-injection evidence, not a live-model result.

## Evidence and failures

For a bounded real-sample audit, use `researcher_samples.mjs`. It starts and stops its own server and does not use the user's active session. Without a manifest it retains the original seven explicitly named inputs. A manifest selects other files without scanning the corpus:

```json
{"schema": 1, "samples": [{"id": "surface", "path": "C:/data/surface.raw", "depth": false}, {"id": "depth", "path": "C:/data/depth.raw", "depth": true, "targetMass": 26.98153853}]}
```

```powershell
node scripts/web_e2e/researcher_samples.mjs --manifest selected-samples.json --validate-only
node scripts/web_e2e/researcher_samples.mjs --manifest selected-samples.json --output-dir .validation/<new-batch>/samples
```

Relative RAW paths resolve against the manifest directory; IDs and paths must be unique, and inputs must exist. `--samples surface,depth` selects a subset. `targetMass` chooses the nearest detected peak for testing, not an independent chemical identification. The runner rejects existing results, records before/after RAW hashes, and verifies exact-event image provenance and count conservation for eligible RAW inputs. It uses the actual report link to open each report in a new tab, checks local assets and image decoding, and captures the initial viewport at scroll position zero. Saving that screenshot does not by itself constitute visual review. Legacy layout rejection is recorded separately from successful analysis; failed calibration remains a scientific warning.

By default, `.validation/web_e2e/` receives `results.json`, `trace.zip`, screenshots, exported calibration references, and synthetic fixtures with a count manifest. `inputs.json` records input paths, sizes and SHA256 hashes; extended cases also save layout metrics and selected API results. The server wrapper writes stdout/stderr logs there. Choose a new output directory for each audit to retain previous failures. Every failed assertion or uncaught page error makes the command exit nonzero. Independent workflows continue after a failure so one run can collect multiple useful findings.

Screenshots support visual review, while canvas/payload assertions check rendering state and data availability. Settled screenshots fast-forward finite CSS animations so a dialog's fade-in frame does not appear transparent in evidence. The suite does not claim visual inspection merely because a screenshot was saved. CI uploads the generated evidence as `web-regression-evidence`, including on failure.

Responsive checks wait for completed ion-image metadata before taking image-layout screenshots, validate Chinese/English system labels, and check that populated depth plots show gesture guidance rather than empty-state instructions. Plugin diagnostic text remains original evidence; translating a capability label does not change its validation status.
