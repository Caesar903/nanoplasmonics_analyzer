# Developer documentation

## Layout

```
src/nanoplasmonics/
  core/                 no Qt imports; everything here is scriptable
    models.py           Measurement, Spectrum, Roi, enums
    labels.py           German display texts for metadata
    io.py               .dat reader, camera frames (sBIT-aware), FrameCache
    filenames.py        filename conventions (extensible)
    importer.py         directory scan, pairing, classification, grouping
    assignment.py       reference suggestions with status
    provider.py         raw spectra from .dat or frame + ROI, cached
    roi.py geometry.py  ROI mean / SEM, rectification
    calibration.py      line lists, peak location, polynomial fit, auto-assign
    expression.py       safe formula parser: evaluation, units, error propagation, mathtext
    pipeline.py         steps, Pipeline, run_pipeline, validation
    presets.py          built-in pipelines + structured help texts
    peaks.py            detection, multi-peak least squares, quality flags
    statistics.py       mean/std/SEM of spectra, length-dependence fit
    plotting.py         style fields, presets, render(), export_figure()
    export.py           CSV/TXT, fit tables, metadata JSON, batch export
    project.py          project (de)serialisation, relinking, v6 migration
    settings.py         per-user preferences
    session.py          Session: project + provider + cached evaluation
    preview.py          2-D diagnostic stage images
    fields.py forms.py  declarative form specifications
  gui/                  PySide6; thin layer over core
    qt.py               binding + Matplotlib backend selection
    context.py          shared state and change signals
    widgets.py          HelpButton, Form, NavBar, PlotWidget, helpers
    workers.py          background tasks with progress and cancel
    tables.py           measurement table model
    page_*.py           one module per workflow page
    main_window.py app.py
examples/  docs/
run.py                  start from a source checkout
```

Dependency direction: `gui -> core`; inside `core`: `session -> pipeline,
provider, assignment, calibration -> io, models`. No circular imports.

## Data flow

`scan_directory` -> `Measurement` objects (metadata only) -> `Session.reassign`
suggests references -> `Session.compute(id, pipeline)`:

1. `_resolve` decides, without loading data, which measurement or dark model
   supplies each formula variable.
2. `signature` builds a fingerprint from pipeline hash, data source, ROI,
   geometry, calibration, involved files (path, mtime, size) and exposures.
   This is the cache key: any change that can alter the result changes the
   key; plot styles are not part of it.
3. `inputs` loads raw spectra through `DataProvider` (own cache) and checks
   grids, saturation and exposure consistency.
4. `run_pipeline` executes the steps and returns a `Result` with the
   spectrum, per-step records, warnings and input provenance.

## Measurement file formats

* `.dat`: free header, then two numeric columns (tab/space/semicolon, decimal
  point or comma). Recognised header lines: date `DD/MM/YYYY`, time,
  `cut center at Y: v`, `top cursor: T bottom cursor: B mean of: N lines`
  (rows `B..T-1`).
* `.png` / `.tif`: single-channel integer images. PNG `sBIT` is honoured
  (`counts = value >> (16 - sBIT)`). Colour images are overview pictures.
* A `.dat` and an image with the same stem form one measurement.

## Filename conventions

`core/filenames.py`. Built in: `LabviewSpectrometerConvention`
(`<comment>_at_<centre>nm_cut_at_<pos><axis>_<nn>`) and a flagged fallback.
To add one:

* without code: *Extras > Dateinamensschemata* stores a regular expression
  with named groups (`kind, sample, width, length, pol, exposure, unit,
  center, position, number, variant, lamp, comment`) in the user settings;
* in code: subclass `FilenameConvention`, return a `ParsedName` or `None`,
  and add it in `default_conventions`. Keyword tables (`KIND_WORDS`,
  `POLARIZATION_WORDS`, `LAMP_WORDS`) can be extended in place.

## Pipelines

A `Pipeline` is a list of `Step(kind, params, enabled)`. Kinds: `formula`,
`crop`, `smooth`, `baseline`, `offset`, `scale`, `normalize`, `interpolate`.
Formula variables: `S, B, W, D_S, D_B, D_W` (`D` = `D_S`), `t_S, t_B, t_W`,
`lam`, `R` (previous result). Functions: `log10, ln, exp, sqrt, abs`.

New step type: write `fn(state, params, inputs) -> (description, warnings)`
in `pipeline.py`, register a `StepType`, add its form to
`forms.STEP_FIELDS` and a `HelpTopic` to `presets.STEP_HELP` (every step type
and preset needs a help topic). New preset: append to
`presets.BUILTIN_PIPELINES` and `PIPELINE_HELP`.

## Project file (`*.npa.json`, format `nanoplasmonik-projekt`, version 7)

UTF-8 JSON. Top-level keys: `root`, `measurements` (id, `dat`/`image` as
`{rel, abs}`, metadata, `edited`), `assignments` (per measurement and role:
`ref_id, status, candidates, notes`), `source_mode`, `global_roi`, `rois`,
`geometry`, `calibration`, `use_calibration`, `custom_lines_nm`,
`allow_grid_interpolation`, `user_pipelines`, `active_pipeline`, `series`,
`peak_config`, `fit_windows`, `fits` (parameter summaries), `plot` (style,
preset, annotations, curve styles), `export`, `notes`.
Paths resolve relative to the project file first, then absolute; missing
files are flagged and can be relinked (`project.relink`). Files of v1-v6 are
converted by `project.migrate_legacy` with notes shown to the user.
Application preferences live separately in
`%APPDATA%\NanoplasmonikAnalyzer\settings.json` (override with
`NANOPLASMONICS_CONFIG_DIR`).

## GUI conventions

* Pages receive the `Context`, listen to its signals and implement
  `refresh()`; the main window calls it when a page is shown.
* Long work goes through `workers.run_task` (thread pool, progress, cancel).
* Forms are generated from `Field` lists (`Form`); help texts live in the
  field or in a `HelpTopic`.
* All user-visible strings are German; identifiers and comments English.
* Do not name attributes after QWidget methods (`style`, `scroll`, `lower`,
  `update`, `result` ...).
* On-screen figures come from `widgets.new_figure()` (fixed 96 dpi); diagram
  controls (standard Matplotlib icons) from `widgets.NavBar`; empty a figure
  with `widgets.clear_figure()` so that hand-set margins are dropped; every `PlotWidget` offers data export and a
  detached window.
