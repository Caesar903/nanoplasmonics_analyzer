"""Scripted (GUI-free) analysis: import, calibrate, evaluate, fit, export.

Usage: python examples/batch_analysis.py <Messdaten directory> <output directory>
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nanoplasmonics.core import peaks  # noqa: E402
from nanoplasmonics.core.export import batch_export  # noqa: E402
from nanoplasmonics.core.importer import scan_directory  # noqa: E402
from nanoplasmonics.core.models import Kind, Polarization  # noqa: E402
from nanoplasmonics.core.session import Session  # noqa: E402


def main() -> None:
    data, out = Path(sys.argv[1]), Path(sys.argv[2])
    session = Session()
    session.add_import(scan_directory(data))
    # Two white-light variants exist; the choice is made explicitly here.
    session.resolve_white_variant("ohne_probe")
    lamp = session.project.of_kind(Kind.CALIBRATION)[0]
    calibration = session.auto_calibrate(lamp.id, degree=3).calibration
    print(f"Calibration: {len(calibration.points)} lines, rms {calibration.rms_nm:.4f} nm")

    samples = [m for m in session.project.of_kind(Kind.SAMPLE)
               if m.polarization is Polarization.PARALLEL]
    samples.sort(key=lambda m: (m.width_nm, m.length_nm))
    rows = []
    for use_calibration in (False, True):
        session.set_calibration(calibration, use=use_calibration)
        for m in samples:
            s = session.compute(m.id).spectrum
            fit = peaks.quick_fit(s.x, s.y, peaks.suggest_window(s.x, s.y))
            rows.append((use_calibration, m, fit))
    print("width length | instrument axis | calibrated axis | shift | reliable")
    half = len(rows) // 2
    for (_, m, a), (_, _, b) in zip(rows[:half], rows[half:]):
        pa, pb = a.peaks[0], b.peaks[0]
        print(f"{m.width_nm:5.0f} {m.length_nm:6.0f} | {pa.center_nm:9.1f} nm    | "
              f"{pb.center_nm:9.1f} nm    | {pb.center_nm - pa.center_nm:+5.1f} | "
              f"{'yes' if b.reliable else 'no: ' + b.warnings[0][:60]}")
    results = {m.id: session.compute(m.id) for m in samples}
    fits = {m.id: fit for use, m, fit in rows if use}
    written = batch_export(out, results, {m.id: m.describe() for m in samples}, fits)
    print(f"{len(written)} files written to {out}")


if __name__ == "__main__":
    main()
