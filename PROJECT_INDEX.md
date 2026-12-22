# Project Index

This file is the complete map for humans and AI agents taking over the
project. It explains every directory, every source module, and which files
to load by default.

The durable maintenance rules are in [docs/MAINTENANCE.md](docs/MAINTENANCE.md),
and upstream adoption decisions in [docs/OPEN_SOURCE_ECOSYSTEM.md](docs/OPEN_SOURCE_ECOSYSTEM.md).
Use `scripts/workspace_inventory.py --hash-owned` for a fresh inventory including
ignored/hidden entries; a directory map is not a substitute for that snapshot.

## Git management and file ownership

The maintained checkout contains application code, tests, tools, documentation,
the standalone RAW header viewer, and three explicit cross-section method/reference
files. Local measurements, vendor installations and generated evidence remain at
their existing paths, outside the current Git tree. The private collaboration
repository is [ljhtxdyma/tof-sims-studio](https://github.com/ljhtxdyma/tof-sims-studio);
clone its `main` branch and start new topic branches from `origin/main`.

The first published snapshot has the same file tree as the reviewed local
maintenance snapshot, but descends from the remote README seed instead of the
old asset-bearing history. That old history remains local under the tag
`baseline/2026-10-02` (the reviewed maintenance snapshot; its parent commit is
the tip of the pre-GitHub `main`). Do not merge or push that tag into the new
`main`, push all branches/tags, or treat the private source repository as a
data backup.

- `.gitignore`: local data, vendor assets, environments and generated-output boundaries.
- `.gitattributes` / `.editorconfig`: source line endings, binary preservation and editing defaults.
- `scripts/repository_guard.py`: read-only checks of actual Git index blobs; `--staged` checks changed candidates before a commit.
- `.github/pull_request_template.md` / `.github/ISSUE_TEMPLATE/`: review evidence and reproducible issue reports.
- `.github/workflows/ci.yml`: repository guard, quality, packaging and synthetic browser checks; actual GitHub run results belong in `docs/PROJECT_STATUS.md`.
- [CONTRIBUTING.md](CONTRIBUTING.md): daily branching, staging, review and rollback commands.
- [docs/MAINTENANCE.md](docs/MAINTENANCE.md): asset backup, history size, clone limits and the inventory procedure.

Push reviewed topic branches to their same-named remote branches and open a PR
against `main`. Initial publication does not prove CI success and does not grant
an open-source license. Local evidence and real data require separate transfer.

## Web session, calibration and verification modules

- `server/state.py`: per-server session identity, dataset generation and source ownership; derived-result invalidation and existing scientific data access.
- `server/app.py`: read-only `/api/session` snapshot with matching metadata/spectrum/annotation; concurrent source changes return a stale-session conflict. Annotation and report reservations check supplied session/generation/source and optional peak-edit revision before starting work. API responses use `no-store`; omitted expectations remain supported for legacy clients.
- `web/js/main.js` / `store.js`: publish a validated session snapshot together, preserve unchanged view state, and invalidate derived state when the session, source or published annotation changes. Boot, reconnect, focus and restored browser history synchronize without automatic annotation; passive reads wait for current operations. Only this page's successful Open with a matching identity can authorize automatic RAW annotation.
- `web/js/api.js`: uncached, bounded API reads including `/api/session`, expected-identity annotation/report submission, and job watching with polling fallback.
- `pipeline/manual_calibration.py`: validated reference fitting, preview evidence, reannotation, inverse integration windows.
- `pipeline/calibrated_report.py`: current manual spectrum/PeakList and audit package with HTML/PDF/PPTX.
- `pipeline/report_volume.py`: calibrated display-to-source windows, exact RAW event volume integration, and shared evidence for reports and Qt.
- `reporting/figure_captions.py`: recorded histogram, cycle sampling and multivariate display scope shared by HTML/PDF/PPTX; no scientific recomputation.
- `pipeline/depth_images.py`: exact all-cycle uint64 X/Y projections, calibrated windows and omitted-coordinate provenance; reuses the depth event integration pass.
- `server/image_api.py`: cancellable batch image jobs and bounded, versioned image results for streamed depth RAW.
- `pipeline/spectral_tools.py` / `server/spectral_tools_api.py`: bounded neutral mass/isotope tools and full-resolution reference-library candidate jobs.
- `pipeline/subspectra.py` / `server/subspectra_api.py`: independent display crops or original-axis ROI/cycle sum/mean; versioned full CSV and audit downloads.
- `web/js/components/spectral-tools-dialog.js` / `subspectra-dialog.js`: bilingual read-only tools, explicit theoretical overlays and independent spectrum previews.
- `server/calibration_api.py`: versioned preview/apply/restore/import API; scientific computation stays in the pipeline.
- `web/js/components/calibration-dialog.js`: reference editor; `async-state.js` / `job-watch.js` / `storage.js`: request lifetimes, bounded reconnects, safe persistence.
- `web/js/components/job-feedback.js`: shared in-layout task progress and elapsed time; `async-state.js` activity ownership also covers view submission and result preparation. Researcher acceptance: `docs/RESEARCHER_ACCEPTANCE_20260926.md`.
- `web/js/components/table-overflow.js`: responsive table discovery, visible bilingual column controls, keyboard focus and observer cleanup; display access only.
- `web/js/components/render-queue.js`: one GPU frame in flight, latest-parameter coalescing, fence completion and bounded wait; `web/js/views/volume.js` retains source voxels and offers explicit display retry.
- `web/js/views/images.js` / `profiles.js` / `volume.js`: scoped image recovery, initial-depth-summary retry, cancelled-volume retry and stable keyboard focus; completed source data remain distinct from request or graphics failure. User operations: `docs/WORKFLOW.md` first section.
- `tests/test_server/test_session_snapshot.py`, `tests/web_unit/async-shell.test.mjs`, `async-api-dialog.test.mjs`, `async-images.test.mjs`, `async-profiles.test.mjs`, `async-dialog-volume.test.mjs`, and `scripts/web_e2e/session_integrity.mjs`: backend snapshot/submission guards, shell synchronization races, view recovery and browser session scenarios. Test presence does not imply a completed acceptance run; current results belong in `docs/PROJECT_STATUS.md`.
- `scripts/web_e2e/`, `scripts/test_web.ps1`, `package-lock.json`: reproducible Edge regression; `tests/web_unit/`: Node behavioral checks included in the quality gate. Node is not required to run the product.

## Repository Layout

| Path | Role | Load by default? |
| --- | --- | --- |
| `tof_sims_studio/` | Main application source (Web, Qt and CLI). | Yes |
| `tests/` | Python and Web unit suite; current counts in PROJECT_STATUS. | Yes |
| `docs/` | Architecture, workflow, status, forensics docs. | Yes |
| `scripts/` | Quality gate, runtime setup, batch export, smoke. | Yes |
| `RAWHeaderViewer/` | Standalone zero-dependency RAW header CLI (portable). | No |
| `cross-section/` | Track only `CROSS_SECTION_METHOD.md`, `phi_cross_section_reference.py` and `测试预期.txt`; the method document and reference script are maintained method files, the local RAW, tools and reports remain ignored. | Method files; data for validation only |
| `Examples/` | Local PHI RAW + TOF-DR reference exports (~2000 files). | Only for validation |
| `reference_exports/` | Reference export notes. | Only for validation |
| `reference/` | PHI vendor snapshot (Database/Bin/...) + old reference projects; read-only, see `reference/README.md`. | No |
| `.github/` | Repository checks, CI, issue and review templates. | When needed |
| `.validation/` | Generated artifacts/reports. Never commit. | No |
| `.logs/` | Local runtime logs. Never commit. | On an explicit diagnostic task |
| `.venv/`, `node_modules/` | Installed Python and browser-test dependencies. | No |
| `build/`, `dist/`, egg-info, caches, `.serena/` | Generated build or local assistant state. | No |
| `.git/` | Local version history and branch/index metadata. | For repository management only |

## Source Tree (per-file responsibilities)

```text
tof_sims_studio/
├── __init__.py                  App identity: name, version, author
├── __main__.py                  GUI/CLI dispatch + startup diagnostics + VBS identity
├── _compat.py                   Small stdlib compatibility helpers for supported Python versions
├── cli.py                       CLI: analyze / analyze-batch / profile / top-peaks / plugins /
│                                inspect-format / serve
├── config.py                    Shared constants: HEADER_SIZE=20000, CHUNK_SIZE=32MB,
│                                RECORD_SIZE=8, TIME_STATUS_ION=0x20/0x21, TIME_TICK_MASK,
│                                TIME_TICK_WRAP, PIXEL_WORD_LIMIT
├── profiling.py                 RAW streaming profiler (cProfile + wall-clock + report)
├── app_controller.py            ApplicationController: dataset ownership, worker lifecycle,
│                                ion-image LRU cache, TIC/mass-filter preprocessing, signals
├── web_launcher.py              Windowless Web launcher behind launch_tof_sims_web.vbs: source
│                                identity + bounded readiness checks; owns browser opening, reuses
│                                only a service that identifies this source tree, never stops one
│
├── resources/                   Packaged non-Python assets shipped inside the wheel
│   ├── icons/                   Application .ico/.png used by the launchers and Qt window
│   └── tofdr/ML_FragmentTable.csv  Packaged fallback for the vendor TOF-DR fragment table;
│                                   last step of the resolution chain in docs/ARCHITECTURE.md
│
├── core/                        Data model, parsing, kernels — NO Qt imports allowed here
│   ├── data_model.py            MassCalibration (sqrt model), DatasetMetadata,
│   │                            SpectrumDataset (cube + get_ion_image/tic/spectrum/region)
│   ├── event_parser.py          parse_events_numpy (status 32/33 + overflow unwrap),
│   │                            decode_record_words (raw bit fields — single source of truth)
│   ├── cycle_splitter.py        split_by_cycles (per-cycle chunk splitting)
│   ├── spectrum_builder.py      SpectrumBuilder: sqrt-grid binning, bin_events fast path
│   ├── cancellation.py          AnalysisCancelled, cancellable_progress (worker cancel hook)
│   ├── peaklist.py              PeakList: curated peak CRUD, merge_detected, persistence
│   ├── operation_record.py      OperationRecord: auditable action evidence (params/results/
│   │                            evidence rows/provenance/duration/lifecycle)
│   ├── operation_journal.py     Persistent journal: append/begin/succeed/fail/cancel,
│   │                            crash-recovery on startup, atomic save
│   ├── peak_edit_history.py     Undo/redo stack for peak edits (atomic rollback)
│   ├── volume.py                3D volume loading (H5/NPZ), peak channels, iso export
│   │
│   ├── io/                      Format readers — all RAW bit-parsing lives here
│   │   ├── base_reader.py       BaseReader ABC: read/supports/file_extensions
│   │   ├── registry.py          register_reader/get_readers (auto-imports PHI + imzML)
│   │   ├── phi_raw_reader.py    PHI nanoTOF RAW: header, single-cycle, depth-profile
│   │   ├── phi_raw_forensics.py Frame-marker/trailer/guard record detection (lru-cached),
│   │   │                        cycle-layout inspection, display-channel bounds
│   │   ├── raw_test_info.py     RAW test-info key-value extraction
│   │   ├── imzml_reader.py      imzML+ibd reader (stdlib xml, continuous mode)
│   │   └── tofdr_asc_spectrum.py Shared TOF-DR ASC spectrum model (reader-side)
│   │
│   ├── analysis/                Pure-math algorithms — no Qt; one legacy pipeline edge
│   │   ├── peak_detection.py    detect_peaks: sqrt-grid, MAD noise, Gaussian smooth,
│   │   │                        log-parabola centroid, unresolved-peak merge
│   │   ├── peak_search.py       find_peaks_in_spectrum (simple scipy wrapper; depth path)
│   │   ├── peak_integration.py  Per-cycle peak integration + cross-sample comparison
│   │   ├── top_peaks.py         Top-N peak selection shared by pipeline + GUI
│   │   ├── mass_grid.py         LinearMassGrid, SqrtMassGrid (+bin_index_from_sqrt fast path)
│   │   ├── pca.py               PCA with Poisson scaling (Keenan & Kotula)
│   │   ├── clustering.py        K-Means (TIC-normalized per-pixel)
│   │   ├── mcr.py               MCR-ALS (non-negative)
│   │   ├── reduction.py         t-SNE / UMAP embeddings (TIC-normalized)
│   │   ├── spatial_corroboration.py  Isotope spatial/depth co-location profiles + r
│   │   ├── cross_section.py     XZ slice extraction + Gaussian smooth + percentile render
│   │   ├── depth_axis.py        cycle→sputter-time→depth(nm); interface detection
│   │   │                        (max-negative-gradient, threshold reachable post-smooth)
│   │   ├── dead_time.py         Non-paralyzable TDC correction N/(1−τR), 20× clip
│   │   ├── roi_stats.py         ROI stats: mean/median/std/min/max/sum/px/area (rect+mask)
│   │   └── xpu_backend.py       Optional PyTorch XPU kernels (probe + fallback)
│   │
│   ├── annotation/              Peak/formula identification engine
│   │   ├── formula.py           FormulaCandidate enumeration + scoring (HCNO perms,
│   │   │                        curated ions, golden rules, series+spatial corroboration);
│   │   │                        rank_formula_candidates entry point
│   │   ├── calibration.py       Lock-mass fit: sqrt model, RANSAC, residual evidence
│   │   ├── golden_rules.py      Seven Golden Rules valence/ratio plausibility
│   │   ├── isotope_pattern.py   SIRIUS-style envelope scoring; _window_area searchsorted
│   │   ├── isotopes.py          Isotope table from TraceMetalsElements.sqlite + fallback
│   │   ├── tofdr_fragments.py   PHI ML_FragmentTable.csv reader
│   │   ├── tofdr_reference.py   CAS ASCII reference-spectrum library + matching
│   │   ├── tofdr_learning.py    TOF-DR ML metadata (inference intentionally deferred)
│   │   ├── tofdr_paths.py       Vendor asset resolution: env → repo → C:\TOF-DR → packaged
│   │   ├── tools.py             mass_calculator, isotope_overlay, compound_id_matches
│   │   └── calibration_list.py  Portable TOF-DR-style calibration reference lists (lock formulas +
│   │                            exact masses; save/load keeps observed masses and fit provenance)
│   │
│   ├── preprocessing/
│   │   ├── crop.py              ROI mask geometry + record shaping (core math)
│   │   ├── mass_filter.py       Mass-range filtering
│   │   ├── normalization.py     TIC normalization
│   │   └── raw_writer.py        Cropped-RAW binary writer (module-gated candidate)
│   │
│   └── imaging/operations.py    rgb_overlay, image_op, scalar_op, topographic, linescan
│
├── pipeline/                    RAW→result orchestration — Qt-free
│   ├── auto_analyze.py          run_auto_analysis: QC→calibrate→annotate→figures→package
│   │                            (run_batch_auto_analysis for folders)
│   ├── batch.py                 Batch items + matrix results
│   ├── depth_profile.py         Streaming depth summary + ion volume; frame-marker
│   │                            segmentation; excluded-lock evidence; event-level
│   │                            summarize_calibrated_depth_windows
│   ├── depth_images.py          Exact all-cycle uint64 X/Y projections with calibrated windows
│   ├── report_volume.py         Calibrated display→source windows + exact RAW event volume
│   │                            integration shared by reports, Web and Qt
│   ├── peak_annotation.py       build_total_spectrum_summary (sqrt grid, streamed),
│   │                            annotate_total_spectrum, write_peak_annotation_artifacts,
│   │                            CSV/JSON writers (unmatched peaks explicitly marked)
│   ├── peak_editing.py          Validated, auditable curation of the authoritative PeakList
│   │                            (spectra and detector measurements are never modified)
│   ├── manual_calibration.py    Reference-list validation, √m fit, residual evidence,
│   │                            re-annotation and inverse integration windows
│   ├── calibrated_report.py     Current manual spectrum/PeakList + audit package (HTML/PDF/PPTX)
│   ├── spectral_tools.py        Bounded neutral-mass / isotope tools and full-resolution
│   │                            reference-library candidate jobs
│   ├── subspectra.py            Independent sub-spectra: display crops or original-axis
│   │                            ROI/cycle sum/mean with full CSV + audit
│   ├── multivariate.py          UI-independent multivariate analysis of a loaded dense cube
│   │                            (PCA / K-Means / MCR-ALS via the core kernels)
│   ├── sample_comparison.py     Cross-sample depth comparison: per-sample self-calibration,
│   │                            full-image per-cycle tracked-ion counts, fractions, tidy CSV
│   ├── ion_report.py            build_ion_report: one-click targeted-ion package — PPTX
│   │                            (depth page + 3D cube pages), per-cycle TXT, 3D PNG, audit
│   │                            JSON, zip; keeps every acquired cycle by default
│   ├── cross_section.py         Self-calibrating XZ pipeline (polarity-aware peaks,
│   │                            RANSAC fit, frame-marker cycle segmentation)
│   ├── top_peaks.py             Top-N selection for pipeline + workbench
│   └── figures.py               Ion-image / spectrum / PCA figure generation
│
├── qc/
│   ├── models.py                QCSummary dataclass
│   └── phi_raw_qc.py            Header/record alignment/valid-fraction QC
│
├── validation/                  TOF-DR parity + format I/O
│   ├── module_gate.py           Candidate-module gating (unverified code kept out)
│   ├── reference_compare.py     Package vs reference_exports comparison
│   ├── tofdr_asc_compare.py     Per-channel ASC comparison (counts+mass parity)
│   ├── tofdr_asc_writer.py      ASC writer (+ calibration_override for self-cal exports)
│   ├── tofdr_nominal_asc_compare.py  Nominal-mass ASC variant comparator
│   └── tofdr_depth_profile_dat.py    DP1.06 binary reader (+ TXT cross-check)
│
├── platform/capabilities.py     8-stage capability registry (verified/candidate/planned)
│
├── plugins/                     Lazy third-party adapters — never default science path
│   ├── base.py                  BasePluginAdapter
│   ├── registry.py              PluginCandidate + environment probe
│   ├── manager.py               plugin_health_report (+TTL cache), adapter catalog
│   ├── format_adapters.py       pyimzML, pySPM
│   ├── analysis_adapters.py     matchms, pyOpenMS, R (Cardinal/MALDIquant/MSnbase)
│   └── r_runtime.py             R subprocess bridge
│
├── results/
│   ├── models.py                ResultPackage, Provenance, PackageStatus
│   ├── package.py               ResultPackageWriter: path-safe, manifest, warnings
│   └── naming.py                Bounded portable report directory names; original source provenance retained
│
├── reporting/
│   ├── html_report.py           HTML report + data-driven Methods section
│   ├── static_exports.py        PDF (PdfPages) + PPTX (python-pptx)
│   ├── figure_captions.py       Recorded histogram/cycle-sampling/multivariate display scope
│   │                            for HTML/PDF/PPTX figures; no scientific recomputation
│   ├── volume_render.py         Napari-rendered 3D ion-volume report figures (attenuated MIP,
│   │                            optional turntable GIF); needs GL, degrades to no figure
│   └── cube_render.py           Deterministic software cube renderer (numpy/scipy/matplotlib
│                                Agg, no Qt/GL): CubeRenderParams, dense-volume and sparse
│                                point-splat modes, Z stretched to cubic display proportions
│
├── workers/                     QThread wrappers — cancellable, generation-guarded
│   ├── load_worker.py           Dense or streamed load (512MB guard → stream fallback)
│   ├── auto_analysis_worker.py  AutoAnalysisWorker + PluginHealthWorker
│   ├── depth_worker.py          Depth streaming (progress_percent per cycle)
│   ├── ion_volume_worker.py     Per-cycle ion volume
│   ├── cross_section_worker.py  XZ cross-section
│   ├── annotation_worker.py     Interactive annotation
│   └── analysis_worker.py       Multivariate (PCA/KMeans/MCR)
│
└── ui/                          Qt instrument workbench
    ├── main_window.py           MainWindow(QMainWindow + 11 Mixins): shell, 7 views,
    │                            drag-drop open, cal chip, worker cleanup
    ├── app_identity.py          Shared application identity helpers for Qt entry points
    ├── i18n.py                  Bilingual dictionary (en/zh_CN); every user-visible string is
    │                            registered in both languages
    ├── theme.py                 Light instrument stylesheet
    ├── icons.py                 Semantic vector icons drawn with QPainter (1x/2x DPI assets)
    │                            for the compact icon-over-text toolbar and context commands
    ├── menu_builder.py          File/Analyze/View/Tools/Help + shortcuts (conflict-free)
    ├── view_command_bar.py      Top command bar: Open/Build-Report + Ctrl+1..7 views
    ├── context_action_bar.py    Per-view context buttons (deleted-QAction guarded)
    ├── spectrum_panel.py        Matplotlib canvas: decimation, zoom/pan/box-select,
    │                            log-Y, overlay, isotope sticks, peak highlight
    ├── napari_canvas.py         Embedded napari (2D/3D, iso, camera presets, turntable)
    ├── properties_panel.py      Results & Activity dock: Result/Evidence/History/Activity
    ├── project_explorer.py      Folder browser
    ├── file_list_panel.py       Open files list
    ├── workflow_panel.py        Workflow status side panel
    ├── header_info_dialog.py    RAW header viewer: 7 categorized tables + all fields
    ├── image_tools_handlers.py  Mixin: RGB/math/topo/linescan/XZ/ROI + cross-section run
    ├── spectral_tools_handlers.py Mixin: log-Y, go-to-mass, calculator, isotopes,
    │                            compound-ID, spectrum/depth overlay toggles
    ├── peak_handlers.py         Mixin: authoritative PeakList curation, undo/redo,
    │                            candidate ranking, peak selection/evidence navigation
    ├── auto_analysis_handlers.py Mixin: auto/batch analysis dialogs, worker lifecycle,
    │                            QC dashboard loading and result publication
    ├── analysis_handlers.py     Mixin: TIC normalization, mass filter, ROI crop and
    │                            peak-search UI orchestration
    ├── volume_handlers.py       Mixin: 3D volume sources, channels, iso models/meshes,
    │                            A/B overlay, camera presets, napari canvas/layer info
    ├── dataset_handlers.py      Mixin: dataset display, streamed total spectra,
    │                            analysis-state invalidation, cycle slider/callbacks
    ├── export_handlers.py       Mixin: image/spectrum/spectrum-image export dialogs,
    │                            atomic CSV + provenance sidecar publication
    ├── subspectrum_dialog.py    Non-modal independent sub-spectrum window spawned from a
    │                            box-selected mass range (owns a plain spectrum only)
    ├── multivariate_handlers.py Mixin: PCA/KMeans/MCR dialogs + result rendering
    ├── platform_handlers.py     Mixin: Platform view + plugin-health probe/report records
    ├── session_state_handlers.py Mixin: QSettings isolation, geometry/recent files,
    │                            sputter-rate/dead-time persistence and restore
    ├── platform_dashboard.py    Capability matrix + plugin health (System view)
    ├── qc_dashboard.py          QC report: calibration/confidence/intake/reference
    ├── peak_review_panel.py     Peak/candidate inspector with undo/redo
    ├── mass_calibration_dialog.py Interactive lock-mass fit with residual table
    ├── analysis_params_dialog.py PCA/KMeans/MCR parameter form
    ├── volume_controls_panel.py 3D Source/Compare/Export tabs
    ├── volume_projections.py    Orthogonal XY/XZ/YZ max-projection panel beside the 3D view
    │                            (presentation only; never owns volume data)
    ├── form_dialog.py           Generic typed parameter form
    ├── results_dialogs.py       Compound-ID results + batch matrix
    ├── roi_crop_dialog.py       ROI crop options
    ├── help_dialogs.py          F1 help (shortcuts current) + about
    └── views/
        ├── spectrum_view.py     Start page + spectrum strip (box-select hint)
        ├── peaks_view.py        Peak/candidate tables + Mapping/Depth/3D buttons
        └── canvas_host_view.py  Images/3D host with actionable empty states

├── server/                      Local web UI backend (FastAPI, Qt-free)
│   ├── app.py                   create_app(): open/session/dataset/spectrum/annotate/peaks/
│   │                            ion-image/depth(+multi-window curves)/volume/
│   │                            llm/report/shutdown/jobs API + SSE,
│   │                            coherent session snapshots and submission expectations,
│   │                            /reports static mount, web SPA at /
│   │                            (pydantic request models MUST stay module-level)
│   ├── state.py                 ServerState: per-server session identity, dataset ownership mirroring
│   │                            LoadWorker (dense/streamed/QC gate), spectrum
│   │                            source priority, depth curve integration,
│   │                            generation-guarded annotation/volume caches
│   ├── jobs.py                  JobManager: thread-pool jobs with progress,
│   │                            cooperative cancel, SSE event frames
│   ├── health_api.py            Small identity endpoint used by the local desktop launcher
│   ├── calibration_api.py       Versioned preview/apply/restore/import API; lifecycle only,
│   │                            scientific computation stays in pipeline/manual_calibration.py
│   ├── image_api.py             Cancellable batch image jobs; bounded, versioned image results
│   ├── spectral_tools_api.py    Reference-library candidate jobs; computation stays in the pipeline
│   ├── subspectra_api.py        Sub-spectrum jobs + versioned full CSV/audit downloads
│   ├── multivariate_api.py      Dataset-scoped jobs for the shared multivariate pipeline
│   ├── comparison_api.py        Cross-sample depth comparison jobs (context/run/latest/CSV);
│   │                            science stays in pipeline/sample_comparison.py
│   ├── peak_edit_api.py         HTTP transactions for manual peak curation; no science here
│   ├── ion_report_api.py        Targeted one-click ion report routes (depth + 3D + raw-data bundle)
│   ├── cube_render_api.py       Cube-render tuner routes: preview/export with CubeRenderParams;
│   │                            calibrated ion volumes cached per (source, generation, window)
│   └── llm.py                   Local LLM advisor: OpenAI-compatible client with
│                                empty-<think> fast path, species suggestions with
│                                pyteomics mass re-verification, candidate review
│
└── web/                         No-build browser UI (ES modules, served by
                                 server/app.py; zero node toolchain at runtime)
    ├── index.html               Shell: top command bar + view tabs + status bar
    ├── css/
    │   ├── app.css              Light instrument design system
    │   └── calibration.css      Manual-calibration dialog layout
    └── js/
        ├── main.js              Router, open flow (supersedes running jobs),
        │                        read-only session synchronization, identity-confirmed Open
        │                        auto-annotation, CAL chip, Σ counts,
        │                        file badge, toasts, intro page, report flow
        ├── api.js               Uncached bounded fetch, session/expected-identity requests,
        │                        SSE job watcher (poll fallback)
        ├── store.js             Observable central state (selection, peak
        │                        history, recent files, session identity/synchronization,
        │                        atomic snapshot publication, cross-view commands)
        ├── async-state.js       RequestScope / scopedJob / JobController / LatestIntent:
        │                        request lifetimes bound to the visible dataset identity
        ├── job-watch.js         watchJob: SSE with a watchdog that recovers a silent stream
        ├── storage.js           safeRead/safeWrite: preferences are optional, private
        │                        browsing or malformed storage cannot break boot
        ├── i18n.js              Bilingual dictionary (zh/en, localStorage)
        ├── theme.js             Shared canvas color tokens (keep in sync with CSS)
        ├── cube-render-settings.js  Session-shared cube-render parameter overrides (in memory
        │                        only): the tuner dialog writes, the ion-report dialog reads
        ├── cube-tuner-presets.js    View presets (quantum well / matrix / dopant): pure data +
        │                        clamping to the backend parameter ranges
        ├── components/
        │   ├── spectrum-chart.js  Canvas chart: zoom/pan/log-Y/marks/window band
        │   ├── profile-axes.js    Display-only depth ranges, units, zoom and pan
        │   ├── volume-camera.js   Z-up cycle camera, unrestricted orbit/roll and index geometry
        │   ├── render-queue.js    Coalesced frames, GPU completion and delayed-render feedback
        │   ├── ion-image.js       Canvas ion image: colormaps/colorbar/scale
        │   │                      bar/ROI drag with stats (exports COLORMAPS)
        │   ├── open-dialog.js     Path input + server-side dir browser + recent
        │   ├── llm-dialog.js      AI advisor modal: suggest -> verify -> apply
        │   ├── calibration-dialog.js       Manual calibration: original-axis anchors,
        │   │                               preview, explicit apply and restore
        │   ├── spectral-tools-dialog.js    Read-only formula evidence + reference candidates
        │   ├── subspectra-dialog.js        Derived spectra with a captured source identity
        │   ├── candidate-review-dialog.js  Separate LLM second opinion; never edits candidates
        │   ├── multivariate-dialog.js      Dense-data multivariate jobs (inputs kept, stale
        │   │                               results rejected)
        │   ├── ion-report-dialog.js       Targeted-ion one-click report (formula/mass list)
        │   ├── cube-tuner-dialog.js        Live cube-render tuner: presets, sliders, export
        │   ├── job-feedback.js    Shared in-layout task progress and elapsed time
        │   └── table-overflow.js  Responsive table discovery, visible bilingual column
        │                           controls, keyboard focus and observer cleanup
        └── views/
            ├── spectrum.js      Chart + dataset info side panel + marks/log-Y
            ├── peaks.js         Peak table (sort/saturation cells) + candidates
            │                    + selected-peak integration window
            ├── images.js        TIC/window ion images + ROI stats panel + scoped retry/focus
            ├── profiles.js      Streaming depth summary + multi-curve chart +
            │                    editable axes/drafts + cycle/time/depth conversion,
            │                    explicit summary and failed-window recovery
            ├── volume.js        WebGL2 MIP/ISO, layer controls, camera presets,
            │                    revision/window-bound view cache and GPU lifecycle,
            │                    cancelled-data/display retry with retained CPU payload
            ├── qc.js            Calibration summary + anchor/excluded lock tables
            ├── compare.js       Multi-sample depth comparison: path list/dir scan, tracked
            │                    ions, per-cycle fraction/count chart, summary table, CSV
            └── system.js        Capability matrix + plugin health
```

## Tests

Layout follows the product areas; regression coverage is recorded separately
from module presence. Notable suites: `test_ui/` (session qapp; native Windows for OpenGL),
`test_server/` (FastAPI TestClient, web backend),
`test_validation/` (real Examples/ ASC parity, `@pytest.mark.slow`),
`test_profiling/`, `test_benchmarks/` (read-bound smoke guards).

## Command Summary

Every maintained helper is indexed in [scripts/README.md](scripts/README.md),
including its input, output location, overwrite behavior and verification limits.

```powershell
# Environment
powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1

# Quality gate (ruff + compileall + full pytest incl. slow)
powershell -ExecutionPolicy Bypass -File scripts\quality.ps1
#   NOTE: needs NUMBA_DISABLE_JIT=1 on machines with a stale numba cache
#   (collection errors then mention the old project's install path);
#   set it in the shell before invoking.

# GUI (Qt desktop)
.\.venv\Scripts\python.exe -m tof_sims_studio

# Web UI (local server + browser)
.\.venv\Scripts\python.exe -m tof_sims_studio serve [--port 8765]

# CLI analyze / profile
.\.venv\Scripts\python.exe -m tof_sims_studio.cli analyze Examples\009_...raw --out .validation\run
.\.venv\Scripts\python.exe -m tof_sims_studio.cli profile Examples\008_...raw --top 15

# ASC export with header evidence (unknown accuracy stays unknown; new output directory)
.\.venv\Scripts\python.exe scripts\export_all_asc.py --help

# Whole-workspace metadata and maintained-source hashes (never follows junctions)
.\.venv\Scripts\python.exe scripts\workspace_inventory.py --hash-owned

# Built wheel/source/resource parity
.\.venv\Scripts\python.exe scripts\check_wheel.py <wheel-path>

# GUI smoke (windowed on GPU box; --headless for CI)
.\.venv\Scripts\python.exe scripts\smoke_gui.py [--headless]

# Web E2E (Node 22+, installed Edge, generated fixtures, isolated server)
npm ci
powershell -ExecutionPolicy Bypass -File scripts\test_web.ps1 -StartServer

# Corpus calibration validation
.\.venv\Scripts\python.exe scripts\validate_corpus.py

# Standalone RAW header viewer (drag .raw onto start.bat)
RAWHeaderViewer\start.bat
```
