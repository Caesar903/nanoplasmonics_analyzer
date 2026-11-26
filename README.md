# Nanoplasmonik-Analyzer 7.2

Desktop application for the analysis of dark-field micro-spectroscopy data of
plasmonic nanostructures (spectrometer + sCMOS camera). The user interface is
German; code and developer documentation are English.

| Document | Content |
|---|---|
| `docs/BENUTZERHANDBUCH.md` | German user manual |
| `docs/DEVELOPER.md` | Architecture, file formats, project format, extending |

## Quick start

Python 3.10 or newer.

```shell
python -m pip install -r requirements.txt
python run.py                      # or: python run.py <measurement folder | project file>
```

## Scripting without the GUI

```shell
python examples/batch_analysis.py <Messdaten> <output folder>
```

Measurement files are only ever read. Nothing is written into a measurement
folder; exports never overwrite existing files.
