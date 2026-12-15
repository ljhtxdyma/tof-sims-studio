# PHI nanoTOF RAW → ToF-SIMS XZ Cross-Section — Method & Integration Spec

Reference specification for re-implementing the **cross-section (XZ cross-mapping)** feature in another
application. Covers the full pipeline: RAW parsing → mass calibration → cycle segmentation → peak
windowing → cross-section image. Verified against PHI reference depth profiles on 7 datasets
(per-cycle correlation ≈ 1.000 for all tracked ions).

Instrument: **PHI nanoTOF 3+**, `RawFileFormatVersion 4.0`, negative polarity, depth-profile (`Phased Profile`).

---

## 0. Pipeline

```mermaid
flowchart TD
    A[".raw file"] --> B["Parse 20000-byte ASCII header<br/>(key:value / key=value)"]
    B --> C["Stream event records<br/>8 bytes = 2 x uint32 LE"]
    C --> D["Decode each record:<br/>status, tick(TOF), x, y"]
    D --> E["Frame markers (0xADAD)<br/>-> segment into depth cycles"]
    D --> F["Global TOF spectrum<br/>(status 32 + status 33)"]
    F --> G["Mass calibration<br/>sqrt(m) = A*tick + B"]
    G --> H["Peak windows per ion<br/>(m/z +/- offset)"]
    H --> I1["1D depth profile<br/>integrate per cycle"]
    H --> I2["XZ cross-section<br/>middle Y-band, image[cycle, x]"]
    E --> I1
    E --> I2
    I2 --> J["normalize + colormap<br/>-> XZ heatmap"]
```

---

## 1. Input format — PHI nanoTOF RAW

### 1.1 File layout
```
[ 0 .. 20000 )         ASCII header (HEADER_SIZE = 20000 bytes)
[ 20000 .. EOF )       event stream, contiguous 8-byte records (RECORD_SIZE = 8)
```

### 1.2 ASCII header
Read the first 20000 bytes, cut at the first `NUL` (`0x00`), decode as ASCII. Lines are either
`Key: Value` or `Key=Value`. Fields used:

| Header key | Example | Meaning / use |
|---|---|---|
| `ImagePixels` | `256` | raster is `ImagePixels x ImagePixels` (image width/height in px) |
| `ScanWidthX` | `50.00000` | raster field of view (µm) → **pixel size = ScanWidthX / ImagePixels** (0.195 µm) |
| `NoSputCycles` (or `NoFrames`) | `145` | number of depth cycles (frames) |
| `SputterInterval` | `10` | sputter time per cycle (s) — depth-axis time base |
| `SecIonPolarity` | `-` | ion polarity (this dataset: negative) |
| `ClockTicsPerSec` | `18.206483` | TDC clock; tick period = 1/ClockTicsPerSec ns ≈ 54.9 ps |
| `Mass/Time` | `0.3771141` | initial calibration slope (see §3) |
| `MassOffset` | `-1.1171510` | initial calibration intercept (see §3) |
| `Calibration` | `3 (13.0086, C+H, 13.0078) ...` | operator's calibration anchor list: `(observed_mass, species, exact_mass)` |
| `Calibrated` | `no` | **these files are NOT finalized-calibrated → must self-calibrate (§3)** |

### 1.3 Event record — bit decoding (the core)
Each record is **8 bytes = two little-endian `uint32`**: `w0` (time word), `w1` (pixel word).

```
status = w0 >> 26                 # top 6 bits
tick   = w0 & 0x03FFFFFF          # low 26 bits  = raw time-of-flight (TDC channel)
x      = w1 & 0x000007FF          # bits 0..10   = lateral pixel X (0..2047; 11-bit field)
y      = (w1 >> 11) & 0x000007FF  # bits 11..21  = lateral pixel Y (0..2047; 11-bit field)
```

The 11-bit fields are the full lateral coordinates; image bounds come from the header's
`ImagePixels` and are checked by consumers (out-of-range coordinates are ignored, not folded).
The earlier 8-bit mask (`0xFF`) was inferred from 256×256 samples and is wrong for 512×512
rasters (it folds all events into the upper-left 256×256 quadrant while the total count stays
unchanged). On 256×256 data the 11-bit decode is bit-for-bit identical to the old one.

Classification by `status`:
| status | meaning | tick handling |
|---|---|---|
| **32** | in-range ion (mass ≤ ~585 amu) | use `tick` directly |
| **33** | **TDC-overflow ion** (TOF exceeded the 26-bit range) | real tick = `tick + 2^26` → recovers high mass (e.g. PbI₃⁻ ≈ 589 amu) |
| other | non-ion / control record | ignore for spectra |

Additional pixel-validity gate (matches the instrument's own reader): treat as a real ion only when
`w1 < 2^25` (`PIXEL_WORD_LIMIT = 0x02000000`). Records failing this are control/marker words.

> **Do not discard status 33.** Those are the heaviest cluster ions (their flight time wrapped the
> 26-bit counter, incrementing status 32→33 and leaving `tick = real_tick − 2^26`). Recover them with
> `real_tick = tick + 2^26`. Ignoring them loses PbI₃⁻ entirely.

### 1.4 Frame (cycle) markers
Depth cycles are **not** a fixed byte split. The stream contains periodic *frame-advance* marker
records. A record is a frame marker when:

```
(w1 >> 16) == 0xADAD   AND   w0 != 0xADADADAD   AND   (w0 & 0xFFFF) == 2
```

Assign every event to `frame = (number of markers seen before it)`. The total marker count equals
`NoSputCycles`. This segmentation reproduces the reference `Total_Ion(cycle)` at correlation 1.000
(a naive equal-byte split does not).

---

## 2. Coordinate & depth calibration
- **Lateral X, Y (µm):** `x_um = x_px * ScanWidthX / ImagePixels`  (= `x_px * 0.195` here).
- **Depth Z:** use the cycle index directly, or `depth_nm = cycle * rate_nm_per_cycle` if a sputter
  rate is known (not in the header; supply externally).

---

## 3. Mass calibration
TOF→mass is linear in √mass:

```
sqrt(m/z) = A * tick + B          =>   m/z = (A*tick + B)^2   , valid when (A*tick+B) > 0
tick(m)   = (sqrt(m) - B) / A      (inverse, for building windows)
```

**Polarity requirement:** every tracked-ion window, reference calibration peak and the
`Total_Ion` weight in this document were validated on **negative-ion** perovskite data only.
The reference implementation rejects positive or undeclared polarity before reading events;
do not reuse the tables below for positive spectra without an independently validated list.

**Initial guess from header:** `A0 = (Mass/Time) * 1e-6`, `B0 = MassOffset`.
(`Mass/Time = 0.3771141` → `A0 = 3.771141e-7`; `B0 = -1.1171510`.)

**Refinement (required — `Calibrated: no`):** build the global tick histogram of status-32 ions,
locate a set of unambiguous negative reference peaks, and least-squares fit `sqrt(m) = A*tick + B`.
Reference peaks that work well for these perovskite samples:

`C⁻ 12.000, CH⁻ 13.008, C₂⁻ 24.000, C₂H⁻ 25.008, O⁻ 15.995, OH⁻ 17.003, Cl⁻ 34.969, Br⁻ 78.918,
I⁻ 126.904, I₂⁻ 253.809` (start from `A0,B0`, snap to the nearest histogram peak, then fit).

Typical result: `A ≈ 3.7716e-7`, `B ≈ -1.117` (per file; refit each file).

---

## 4. Peak integration windows
Each tracked signal = counts within a mass window centred on the ion's exact m/z. Windows are given
as offsets `[Δlo, Δhi]` (amu) around m/z; convert to a tick range with `tick(m)`. These were
cross-validated across all 7 samples (same window reproduces the reference on every dataset).

| Label | Ion | Exact m/z | Window Δ (amu) | Source |
|---|---|---|---|---|
| I      | I⁻     | 126.90447 | [−0.15, +0.19] | status 32 |
| Br     | Br⁻    | 78.91834  | [−0.12, +0.06] | status 32 |
| Ag     | Ag⁻    | 106.90509 | [−0.09, +0.07] | status 32 |
| In+O   | InO⁻   | 130.89879 | [−0.09, +0.09] | status 32 |
| P+O2   | PO₂⁻   | 62.96358  | [−0.02, +0.05] | status 32 |
| C2+N   | C₂N⁻   | 38.00307  | [−0.03, +0.04] | status 32 |
| C2+N+H | C₂NH⁻  | 39.01089  | [−0.01, +0.06] | status 32 |
| B+O2   | BO₂⁻   | 42.99913  | [−0.02, +0.02] | status 32 (tight: excludes overlapping C₂H₃O⁻/CHNO⁻ on the high side) |
| Pb+I2  | PbI₂⁻  | 461.78554 | [−0.25, +0.35] | status 32 (wider: Pb isotope envelope) |
| Pb+I3  | PbI₃⁻  | 588.68990 | [−0.15, +0.40] | **status 33** (overflow; window in `real_tick = tick + 2^26` space) |

Notes:
- Low-mass singlet peaks use tight windows centred on the exact mass (excludes tails/neighbours).
- High-mass Pb clusters use wider windows (span the ²⁰⁶/²⁰⁷/²⁰⁸Pb isotope envelope).
- BO₂⁻ is an unavoidable blend with organic fragments; the tight window isolates the BO₂⁻ side.

---

## 5. Depth profile (1D) — per-cycle integration
For each cycle: count events whose `tick` (or `real_tick` for status-33 ions) falls in the ion's
window. Special case:

```
Total_Ion(cycle) = N_status32(cycle) + 0.69 * N_status33(cycle)
```
The 0.69 weight (stable 0.686–0.698 across the 7 files) reproduces the reference `Total_Ion`.

---

## 6. Cross-section (XZ cross-mapping) — the feature to port

Concept: the dataset is a 3-D cube `intensity[cycle(Z), y, x]`. An **XZ cross-section** is a slice
through the middle Y region, giving `image[cycle, x]` (depth × lateral).

**Algorithm (single ion):**
```
choose ion -> (tick_lo, tick_hi, source)          # from §4
choose middle Y-band [y_lo, y_hi]                  # e.g. central 64 rows: 96..159 of 256
image = zeros(n_cycles, 256)                       # [depth, lateral X]
frame = 0
for each record in stream:
    if is_frame_marker(w0,w1): frame += 1; continue
    st = w0>>26
    if st != source_status: continue               # 32 for most ions, 33 for PbI3
    if w1 >= 2^25: continue                         # pixel-validity gate
    t = (w0 & 0x3FFFFFF)
    if source is status33: t += 2^26               # un-wrap overflow
    if not (tick_lo <= t <= tick_hi): continue
    x = w1 & 0x7FF ; y = (w1>>11) & 0x7FF
    if y_lo <= y <= y_hi and x < width:
        image[frame, x] += 1
```
Result `image[cycle, x]` is the raw XZ cross-section. `x → µm` via §2; depth = cycle.

### 6.1 Display / rendering
1. **Skip cycle 0** — the surface frame (static spectrum, pre-sputter-equilibrium) is unreliable in
   ToF-SIMS; start from cycle 1.
2. **Truncate deep substrate** — cut the axis a fixed margin below the buried interface (e.g. show
   cycle 1..130); the deep part is substrate-only and varies per run.
3. **Smooth** lightly (Gaussian σ ≈ 0.8 px) for display.
4. **Normalize** to a high percentile (≈ 99.6th) → clip to [0, 1] (robust to hot pixels).
5. **Render** with depth increasing downward (surface at top), a blue→red colormap (e.g. `coolwarm`),
   and a `normalized intensity` colorbar.

### 6.2 Optional inter-sample alignment (for comparing several runs)
Perovskite thickness is consistent (≈ 42–49 cycles here), so **rough** alignment suffices: either
share one cycle window across runs, or shift each run so a physical interface coincides. Anchor on the
**ITO interface** = the cycle where `InO⁻` rises through 50 % of its max. Do **not** stretch/normalize
per-run or you distort the layers; do not blank the surface.

---

## 7. Constants reference
```
HEADER_SIZE       = 20000
RECORD_SIZE       = 8            # 2 x uint32 little-endian
TICK_MASK         = 0x03FFFFFF   # = 2^26 - 1
STATUS_SHIFT      = 26
STATUS_ION        = 32           # in-range ion
STATUS_OVERFLOW   = 33           # high-mass (real_tick = tick + 2^26)
PIXEL_WORD_LIMIT  = 0x02000000   # = 2^25 ; require w1 < this
PIXEL_COORD_MASK  = 0x07FF       # 11-bit lateral coordinate fields
X_MASK            = 0x7FF        # w1 & 0x7FF
Y_SHIFT, Y_MASK   = 11, 0x7FF    # (w1 >> 11) & 0x7FF
FRAME_MARKER      : (w1>>16)==0xADAD and w0!=0xADADADAD and (w0&0xFFFF)==2
TOTAL_ION_S33_W   = 0.69         # Total_Ion = N32 + 0.69*N33
```

---

## 8. Validation & caveats
- **Validated:** independent parse reproduces PHI reference depth profiles for all 7 datasets —
  per-cycle correlation ≈ 1.000 and summed-intensity ratio ≈ 1.0 for every tracked ion
  (Total_Ion, I, Br, Ag, InO, PO₂, C₂N, C₂NH, BO₂, PbI₂, PbI₃).
- **status 33 = overflow, not noise** — essential for PbI₃⁻ and for Total_Ion.
- **Frame markers, not equal-byte split** — required for correct per-cycle segmentation.
- **Self-calibrate** — header says `Calibrated: no`; the header slope/offset are only a starting guess.
- **BO₂⁻** is a minor blended peak; magnitude is window-sensitive (shape still matches, r ≈ 0.98).
- **Depth in nm** needs an externally supplied sputter rate (nm/cycle); not in the file.
- **Negative polarity only** — positive or undeclared polarity is rejected; the reference
  windows/anchors have no positive-ion validation.
- **11-bit coordinates** — validated to 512×512 on the product side; 8-bit masks must not be
  restored (larger rasters are covered only by synthetic field-width contracts).
- Bit layout / markers verified on nanoTOF 3+ `RawFileFormatVersion 4.0`; confirm on other versions.
