"""RAW Header Viewer - 命令行表格显示 PHI nanoTOF RAW 头文件信息。

纯标准库，零依赖。
"""
import os
import sys
from pathlib import Path

HEADER_SIZE = 20000

# 中文宽字符按2列算，英文按1列算
def _disp_width(s):
    w = 0
    for ch in s:
        w += 2 if ord(ch) > 127 else 1
    return w

def _pad(s, width):
    return s + " " * (width - _disp_width(s))


def read_header(raw_path):
    with open(raw_path, "rb") as f:
        raw = f.read(HEADER_SIZE)
    text = raw.split(b"\x00", 1)[0].decode("ascii", "replace")
    fields = {}
    for line in text.splitlines():
        # Same rules as tof_sims_studio.core.io.phi_raw_reader: "=" wins over
        # ":" because real keys contain colons (Vertices:1:X(um) Count=0), and
        # "[Section:Name]" lines are headers rather than fields.
        line = line.strip()
        if "=" in line:
            k, _, v = line.partition("=")
            fields[k.strip()] = v.strip()
        elif ":" in line and not line.startswith("["):
            k, _, v = line.partition(":")
            fields[k.strip()] = v.strip()
    return fields


CATEGORIES = [
    ("Analysis Beam", [
        ("AcqPrimSpecies", "Primary Ion Species"),
        ("AcqPrimGun", "Gun Type"),
        ("AcqPrimCurrent(nA)", "Current (nA)"),
        ("Beam Energy (V)", "Beam Energy (V)"),
        ("Beam Size (nm)", "Beam Size (nm)"),
        ("AcqPulseRate(kHz)", "Pulse Rate (kHz)"),
        ("Pulse Width (nSec)", "Pulse Width (ns)"),
        ("Fractiona lBeam Composition", "Beam Composition"),
        ("Gun Mode", "Gun Mode"),
    ]),
    ("Sputter Beam", [
        ("SputPrimSpecies", "Sputter Species"),
        ("Sputter Gun Type", "Sputter Gun Type"),
        ("SputPrimKE", "Sputter KE (eV)"),
        ("Sputter Phase Active", "Sputter Phase"),
        ("Sputter Phase Type", "Sputter Type"),
        ("Sputter Phase Dose Target", "Dose Target"),
        ("Sputter Phase Dose Actual", "Dose Actual"),
        ("Sputter Time (s)", "Sputter Time (s)"),
        ("Sputter Rate (A/min)", "Sputter Rate (A/min)"),
        ("SputterRate (um^3/nA/sec)", "Vol. Sputter Rate (um3/nA/s)"),
        ("CoSputter Active", "Co-Sputter"),
        ("Sputter Phase Zalar Active", "Zalar Rotation"),
        ("Zalar Rotation Speed (rpm)", "Zalar Speed (rpm)"),
    ]),
    ("Mass Calibration", [
        ("Calibrated", "Calibrated"),
        ("Mass/Time", "Mass/Time"),
        ("MassOffset", "Mass Offset"),
        ("Calibration", "Calibration Anchors"),
        ("Start Mass (amu)", "Start Mass (amu)"),
        ("End Mass (amu)", "End Mass (amu)"),
        ("Time Per Channel (pSec)", "Time/Channel (ps)"),
    ]),
    ("Acquisition", [
        ("Acquire Type", "Acquire Type"),
        ("SecIonPolarity", "Ion Polarity"),
        ("Polarity", "Polarity Detail"),
        ("NoSputCycles", "Sputter Cycles"),
        ("NoFrames", "Frames"),
        ("Time per Frame (s)", "Time/Frame (s)"),
        ("SoftwareVersion", "Software Version"),
        ("AcqFileDate", "Acq Date"),
    ]),
    ("Raster & Imaging", [
        ("ImagePixels", "Image Pixels"),
        ("Raster Resolution", "Raster Resolution"),
        ("Raster Size (um)", "Raster Size (um)"),
        ("ScanWidthX", "Scan Width X (um)"),
        ("ScanWidthY", "Scan Width Y (um)"),
        ("Image Field Of View (um)", "Field of View (um)"),
    ]),
    ("Charge Compensation", [
        ("Charge Comp Active", "Charge Comp (Sputter)"),
        ("E-Neut Active", "E-Neut Gun"),
        ("I-Neut Active", "I-Neut"),
        ("Actual Charge Comp Duty Cycle (%)", "CC Duty Cycle (%)"),
    ]),
    ("Stage", [
        ("Stage Position X (mm)", "Stage X (mm)"),
        ("Stage Position Y (mm)", "Stage Y (mm)"),
        ("Stage Position Z (mm)", "Stage Z (mm)"),
        ("Stage Position R (deg)", "Rotation (deg)"),
    ]),
]


def print_table(fields, category_title, rows):
    # Calculate column widths
    param_w = max(_disp_width(name) for _, name in rows) + 2
    param_w = max(param_w, _disp_width("Parameter") + 2)
    val_w = 50

    # Top border
    print("+" + "-" * (param_w + 2) + "+" + "-" * (val_w + 2) + "+")
    # Category title row (merged)
    total_w = param_w + val_w + 5
    print("| " + _pad(category_title, total_w - 3) + "|")
    print("+" + "-" * (param_w + 2) + "+" + "-" * (val_w + 2) + "+")
    # Header row
    print("| " + _pad("Parameter", param_w) + "| " + _pad("Value", val_w) + "|")
    print("+" + "=" * (param_w + 2) + "+" + "=" * (val_w + 2) + "+")

    for key, display_name in rows:
        value = fields.get(key, "")
        if not value or value == "NAN":
            value = "--"
        # Truncate long values
        if _disp_width(value) > val_w:
            while _disp_width(value) > val_w - 3:
                value = value[:-1]
            value += "..."

        print("| " + _pad(display_name, param_w) + "| " + _pad(value, val_w) + "|")

    print("+" + "-" * (param_w + 2) + "+" + "-" * (val_w + 2) + "+")


def print_header(raw_path):
    fields = read_header(raw_path)
    p = Path(raw_path)
    size_mb = p.stat().st_size / 1e6

    print()
    print("=" * 80)
    print("  File:   {}".format(p.name))
    print("  Size:   {:.1f} MB".format(size_mb))
    print("  Date:   {}".format(fields.get("AcqFileDate", "--")))
    print("  Fields: {}".format(len(fields)))
    print("=" * 80)
    print()

    for category_title, rows in CATEGORIES:
        print_table(fields, category_title, rows)
        print()


def main():
    # cmd.exe passes a dragged path containing spaces as one quoted argument.
    args = [a.strip().strip('"').strip("'") for a in sys.argv[1:]]
    args = [a for a in args if a]
    files = [a for a in args if a.lower().endswith(".raw") and os.path.isfile(a)]

    if files:
        for f in files:
            try:
                print_header(f)
            except Exception as exc:
                print("\n  Error: {}\n".format(exc))
    else:
        print("\n  RAW Header Viewer")
        print("  Enter .raw file path (or drag a .raw file onto this window):")
        try:
            user_input = input("  > ").strip().strip('"').strip("'")
        except (EOFError, KeyboardInterrupt):
            return
        if user_input and os.path.isfile(user_input):
            try:
                print_header(user_input)
            except Exception as exc:
                print("\n  Error: {}\n".format(exc))
        else:
            print("\n  File not found: {}\n".format(user_input))


if __name__ == "__main__":
    main()
