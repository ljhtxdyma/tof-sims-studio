"""
PHI nanoTOF RAW  ->  ToF-SIMS XZ cross-section  --  clean reference implementation.

Self-contained (numpy only). Companion to CROSS_SECTION_METHOD.md.
Purpose: a readable, correct reference for porting the cross-section feature to another app.

Pipeline:  header -> stream events (bit-decode) -> frame markers (cycles)
           -> global spectrum -> mass calibration -> per-ion tick window
           -> XZ cross-section image[cycle, x] over a middle Y-band.

Verified: reproduces PHI reference depth profiles on 7 datasets (per-cycle corr ~1.000).
The reference tables and self-calibration anchors below are validated for NEGATIVE-ion
data only; positive or unknown polarity is rejected explicitly (see CROSS_SECTION_METHOD.md).
Lateral coordinates use the full 11-bit fields (0..2047) and the image bounds come from
the header's ``ImagePixels``; the earlier 8-bit mask was inferred from 256x256 samples and
is wrong for 512x512 data (see the project's phi_raw_format_forensics.md).
"""
from __future__ import annotations
import numpy as np

# ---- format constants (see CROSS_SECTION_METHOD.md §7) -----------------------
HEADER_SIZE      = 20000
RECORD_SIZE      = 8            # 2 x uint32 LE
TICK_MASK        = 0x03FFFFFF   # low 26 bits = TOF
STATUS_SHIFT     = 26
STATUS_ION       = 32           # in-range ion
STATUS_OVERFLOW  = 33           # high-mass ion, real_tick = tick + 2^26
WRAP             = 1 << 26
PIXEL_WORD_LIMIT = 1 << 25      # require w1 < this
PIXEL_COORD_MASK = 0x07FF       # 11-bit lateral coordinate fields
PIXEL_Y_SHIFT    = 11           # bit offset of Y in the pixel word
CHUNK            = 64 * 1024 * 1024

# ---- tracked ions: (label, exact m/z, [dlo,dhi] amu window, status source) ---
IONS = {
    "I":      (126.90447, (-0.15, 0.19), 32),
    "Br":     ( 78.91834, (-0.12, 0.06), 32),
    "Ag":     (106.90509, (-0.09, 0.07), 32),
    "InO":    (130.89879, (-0.09, 0.09), 32),
    "PO2":    ( 62.96358, (-0.02, 0.05), 32),
    "C2N":    ( 38.00307, (-0.03, 0.04), 32),
    "C2NH":   ( 39.01089, (-0.01, 0.06), 32),
    "BO2":    ( 42.99913, (-0.02, 0.02), 32),
    "PbI2":   (461.78554, (-0.25, 0.35), 32),
    "PbI3":   (588.68990, (-0.15, 0.40), 33),   # overflow: window in real_tick space
}
# negative reference peaks for self-calibration (exact masses, amu)
CAL_PEAKS = [12.0, 13.00782, 15.99491, 17.00274, 24.0, 25.00782,
             34.96885, 78.91834, 126.90447, 253.80894]


# ---- header -----------------------------------------------------------------
def read_header(path: str) -> dict:
    with open(path, "rb") as f:
        raw = f.read(HEADER_SIZE)
    text = raw.split(b"\x00", 1)[0].decode("ascii", "replace")
    fields = {}
    for line in text.splitlines():
        line = line.strip()
        # Same rule as the product reader: '=' wins over ':', and ':' lines
        # inside bracketed sections are not key/value fields.
        if "=" in line:
            k, _, v = line.partition("=")
            fields[k.strip()] = v.strip()
        elif ":" in line and not line.startswith("["):
            k, _, v = line.partition(":")
            fields[k.strip()] = v.strip()
    return fields


def header_polarity(fields: dict) -> str:
    """Return "negative", "positive" or "unknown" from a PHI header.

    Mirrors the product's precedence: the descriptive ``Polarity`` field wins
    when decisive, then the sign of ``SecIonPolarity``. Unlike the product this
    reference does NOT guess a fallback polarity; unknown stays unknown and is
    rejected by the negative-only calibration path.
    """
    text = str(fields.get("Polarity", ""))
    if "Negative" in text:
        return "negative"
    if "Positive" in text:
        return "positive"
    sign = str(fields.get("SecIonPolarity", "")).strip().lower()
    if sign.startswith("-") or "neg" in sign:
        return "negative"
    if sign.startswith("+") or "pos" in sign:
        return "positive"
    return "unknown"


def require_negative_polarity(fields: dict) -> None:
    """Reject positive or undeclared polarity before reading any events.

    The tracked-ion windows, reference calibration peaks and Total_Ion weight in
    this file were validated on negative-ion perovskite data only. Running them
    on a positive spectrum would silently produce meaningless numbers.
    """
    polarity = header_polarity(fields)
    if polarity != "negative":
        raise ValueError(
            "cross-section reference supports validated negative-ion data only "
            f"(header polarity: {polarity}); positive or unknown polarity requires "
            "an independently validated calibration and reference list"
        )


# ---- one streaming pass, decoding every record ------------------------------
def _stream(path):
    """Yield (frame_index[], status[], tick[], x[], y[]) per chunk.
    frame_index is the depth cycle each event belongs to (0-based)."""
    base = 0
    with open(path, "rb") as f:
        f.seek(HEADER_SIZE)
        while True:
            b = f.read(CHUNK)
            if len(b) < RECORD_SIZE:
                break
            n = len(b) // RECORD_SIZE
            pr = np.frombuffer(b, dtype="<u4", count=n * 2).reshape(-1, 2)
            w0, w1 = pr[:, 0], pr[:, 1]
            # frame-advance markers -> cumulative cycle index
            marker = ((w1 >> 16) == 0xADAD) & (w0 != 0xADADADAD) & ((w0 & 0xFFFF) == 2)
            csum = np.cumsum(marker)
            frame = base + csum - marker            # marker belongs to the frame it closes
            status = (w0 >> STATUS_SHIFT).astype(np.int64)
            tick = (w0 & TICK_MASK).astype(np.int64)
            x = (w1 & PIXEL_COORD_MASK).astype(np.int64)
            y = ((w1 >> PIXEL_Y_SHIFT) & PIXEL_COORD_MASK).astype(np.int64)
            pix_ok = w1 < PIXEL_WORD_LIMIT
            yield frame, status, tick, x, y, pix_ok
            base += int(csum[-1]) if n else 0
            if len(b) < CHUNK:
                break


# ---- global spectrum (for calibration) --------------------------------------
def global_spectrum(path, shift=3):
    """Coarse TOF histogram of status-32 ions (bin = 2^shift ticks)."""
    require_negative_polarity(read_header(path))
    nb = (1 << 26) >> shift
    hist = np.zeros(nb, dtype=np.int64)
    for frame, st, tick, x, y, pix_ok in _stream(path):
        sel = (st == STATUS_ION) & pix_ok
        t = tick[sel]
        if t.size:
            hist += np.bincount(t >> shift, minlength=nb)
    return hist, shift


# ---- mass calibration:  sqrt(m) = A*tick + B --------------------------------
def calibrate(hist, shift, A0, B0):
    """Snap each reference mass to the nearest histogram peak, then least-squares fit."""
    k = np.ones(41) / 41.0
    hs = np.convolve(hist.astype(float), k, mode="same")
    def tick_of(m): return (np.sqrt(m) - B0) / A0
    pts = []
    for m in CAL_PEAKS:
        c = int(tick_of(m)) >> shift                       # expected bin from initial guess
        w = max(2, int(0.05 / A0 / np.sqrt(m)) >> shift)   # ~0.05 amu search half-width
        lo, hi = max(0, c - w), min(len(hs) - 1, c + w)
        if hi <= lo:
            continue
        pk = lo + int(np.argmax(hs[lo:hi + 1]))
        pts.append((pk << shift, m))
    pts = np.array(pts, float)
    A, B = np.polyfit(pts[:, 0], np.sqrt(pts[:, 1]), 1)      # sqrt(m) = A*tick + B
    return float(A), float(B)


def tick_window(m, dlo, dhi, A, B, source):
    """Convert a mass window to an inclusive tick range (apparent-tick space)."""
    def tick_of(mm): return (np.sqrt(mm) - B) / A
    lo, hi = tick_of(m + dlo), tick_of(m + dhi)
    if source == STATUS_OVERFLOW:                            # PbI3: subtract wrap
        lo, hi = lo - WRAP, hi - WRAP
    return int(lo), int(hi)


# ---- XZ cross-section:  image[cycle, x] over a middle Y-band -----------------
def cross_section(path, ion, A, B, n_cycles, y_band=None, width=None):
    """Build the XZ cross-section for one ion. Returns image[cycle, x].

    ``width`` and the default middle Y-band come from the header's
    ``ImagePixels`` (256 for the original samples, 512 for 512x512 rasters).
    Out-of-bounds coordinates are ignored instead of indexing outside the image.
    """
    fields = read_header(path)
    require_negative_polarity(fields)
    image_pixels = int(float(fields.get("ImagePixels", "256") or 256))
    height = image_pixels
    width = int(width) if width is not None else image_pixels
    if y_band is None:
        band_h = max(height // 4, 1)
        ylo = max((height - band_h) // 2, 0)
        yhi = min(ylo + band_h - 1, height - 1)
    else:
        ylo, yhi = y_band
    m, (dlo, dhi), source = IONS[ion]
    tlo, thi = tick_window(m, dlo, dhi, A, B, source)
    img = np.zeros((n_cycles, width), dtype=np.int64)
    for frame, st, tick, x, y, pix_ok in _stream(path):
        sel = (
            (st == source) & pix_ok
            & (x < width) & (y < height) & (y >= ylo) & (y <= yhi)
            & (tick >= tlo) & (tick <= thi)
        )
        if sel.any():
            fr = np.clip(frame[sel], 0, n_cycles - 1)
            np.add.at(img, (fr, x[sel]), 1)
    return img


# ---- demo -------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "raw/013_Neg_2_M1.raw"
    H = read_header(path)
    require_negative_polarity(H)
    n_cycles = int(H.get("NoSputCycles") or H.get("NoFrames") or 1)
    px_um = float(H.get("ScanWidthX", "50")) / int(H.get("ImagePixels", "256"))
    A0 = float(H.get("Mass/Time", "0.3771141")) * 1e-6
    B0 = float(H.get("MassOffset", "-1.1171510"))

    hist, shift = global_spectrum(path)
    A, B = calibrate(hist, shift, A0, B0)
    print(f"cycles={n_cycles}  pixel={px_um:.4f} um  cal: sqrt(m)={A:.6e}*tick+({B:.5f})")

    img = cross_section(path, "I", A, B, n_cycles)           # e.g. I- perovskite
    print(f"I- cross-section shape {img.shape}  total counts {img.sum():,}")

    # --- optional render (matplotlib) -------------------------------------
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from scipy.ndimage import gaussian_filter
        START, CUT = 1, min(130, n_cycles - 1)               # skip surface cycle 0; truncate substrate
        im = gaussian_filter(img[START:CUT + 1].astype(float), 0.8)
        im = np.clip(im / max(np.percentile(im, 99.6), 1), 0, 1)
        plt.figure(figsize=(3, 6))
        plt.imshow(im, cmap="coolwarm", aspect="auto",
                   extent=[0, img.shape[1] * px_um, CUT, START], vmin=0, vmax=1)
        plt.xlabel("X (µm)")
        plt.ylabel("sputter cycle (depth →)")
        plt.title("I⁻")
        plt.colorbar(label="normalized intensity")
        plt.tight_layout()
        plt.savefig("cross_section_demo.png", dpi=130)
        print("saved cross_section_demo.png")
    except Exception as e:
        print("render skipped:", e)
