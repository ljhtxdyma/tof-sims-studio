# PHI nanoTOF RAW Format Forensics

This note records the PHI RAW layout verified against local TOF-DR ASC/TXT/DAT
exports. Durable evidence is the sample pairs under `Examples/` plus the
regression contracts in `tests/test_validation/`, `tests/test_phi_raw_*`, and
`tests/test_pipeline/test_depth_profile.py`. Generated `.validation/` files are
useful during a run but are not treated as permanent documentation.

## Validated Samples

| Sample | Mode evidence | TOF-DR ASC comparison |
| --- | --- | --- |
| `003_Pos_1_#20260609.raw` | 53 aligned `Length_(s):` frame markers | 0 count mismatches after frame trailer filtering |
| `008_TOF_Pos_Sample_led-Sapphire.raw` | 410 aligned `Length_(s):` frame markers, matching `NoSputCycles=410` | 0 count mismatches after frame trailer filtering |
| `009_TOF_Pos_Sample_led-Sapphire.raw` | no aligned frame markers, spectrum acquisition | 0 count mismatches |

## Header

The first 20,000 bytes are an ASCII header. The header contains section labels
and key/value lines using both `=` and `:` delimiters. Repeated keys must be
preserved with their section names; a flat dictionary loses important settings
for repeated gun fields.

Important verified fields:

- `Time Per Channel (pSec)` maps RAW picosecond ticks to TOF-DR ASC channels.
- `Calibrated=no` ASC exports use `Mass/Time` and `MassOffset`.
- `NoSputCycles` is the most reliable depth cycle count when present.
- `MassCalSlopeInUSecPerSqrtAMU` and `MassCalInterceptInUSec` are still present,
  but are not the mass axis used by uncalibrated TOF-DR ASC exports.

## Binary Records

After the header, the data stream is record-aligned:

```text
record_size = 8 bytes
record = little-endian uint32 time_word + little-endian uint32 pixel_word
```

The verified time word layout is:

```text
status = time_word >> 26
lower_tick = time_word & 0x03FF_FFFF
```

Ion statuses verified against TOF-DR ASC:

- `0x20`: normal ion event.
- `0x21`: ion event with one 26-bit time overflow.

The full picosecond tick is:

```text
full_tick_psec = lower_tick + (status - 0x20) * 0x04000000
```

The TOF-DR ASC channel is:

```text
channel = floor(full_tick_psec / Time Per Channel (pSec))
```

Lateral coordinates must retain the full coordinate fields:

```text
x = pixel_word & 0x7FF
y = (pixel_word >> 11) & 0x7FF
valid_pixel_like = pixel_word < 0x02000000
```

This pixel validity test is necessary but not sufficient: frame trailer records
can look like valid ions in isolation. It is also separate from image bounds:
decoders preserve coordinates and consumers check the declared width/height.
Array coordinate output uses `uint16`, so values above 255 do not wrap.

The earlier 8-bit mask was inferred from 256×256 samples and was incorrect for
`Examples/data/20240814/TEST_008_Pos_#PET.raw` (512×512). This sample has 608,041
accepted ion records, with real X bit 8 and Y bit 19 populated. The old decoder
folded every event into the upper-left 256×256; independent decoding disagreed
at 232,131 image pixels despite an unchanged total count. After the correction,
all event coordinates and all image pixels agree with direct word decoding.
Within the header mass range, the TIC is 607,848 and its quadrants are
157,357 / 152,739 / 149,313 / 148,439. The four numbers are spatial evidence,
not just a total-count check. The 009 256×256 sample remains bit-for-bit
compatible for all 1,445,305 event coordinates and ticks.

Real-data coordinate evidence currently extends to 512×512. The complete
11-bit fields follow the Y-field offset and equal-width field contract; larger
coordinates are covered by synthetic regression, not a higher-resolution
vendor-image comparison. Bits 22–24 are not treated as lateral coordinates.
See `tests/test_wide_pixel_coordinates.py` for scalar/NumPy paths, 255/256/511
boundaries, status-33 time wrap, out-of-bounds rejection and RAW ROI export.

## Frame Trailer Control Blocks

Depth/sputter RAW files contain aligned ASCII frame markers:

```text
Length_(s):
```

Local evidence shows these markers are preceded by a compact PHI frame trailer
block. The block is identified by searching backward from the aligned marker
for the nearest record whose `pixel_word == 0x40000000`.

TOF-DR ASC matching establishes this exclusion rule:

```text
barrier_record = nearest previous record with pixel_word == 0x40000000
exclude records [barrier_record + 2, length_marker_record)
```

The first record after the barrier is intentionally kept. In
`008_TOF_Pos_Sample_led-Sapphire.raw`, channel `253179` proves this exception:
excluding from `barrier_record` or `barrier_record + 1` creates a 1-count
deficit relative to TOF-DR; excluding from `barrier_record + 2` matches exactly.

Without this contextual trailer filter, valid-looking `x=255, y=255` records
near frame markers produce the previously observed single-count ASC excesses.

## Mass Axis

For uncalibrated TOF-DR ASC exports, the verified mass formula is:

```text
sqrt(mass) = Mass/Time * time_usec + MassOffset
```

Equivalent slope/intercept form:

```text
slope_usec_per_sqrt_amu = 1 / Mass/Time
intercept_usec = -MassOffset / Mass/Time
```

This is why the software must prefer `Mass/Time` and `MassOffset` when
`Calibrated=no`.

## Current Validation Evidence

The exact-count contracts are implemented in
`tests/test_validation/test_tofdr_asc_compare.py` and
`tests/test_validation/test_tofdr_asc_writer.py` using the matching RAW/ASC
files under `Examples/`.

Results:

| Sample | Count mismatch rows | Count absolute delta | Max mass error |
| --- | ---: | ---: | ---: |
| 003 | 0 | 0 | about `5e-8 Da` |
| 008 | 0 | 0 | about `5e-8 Da` |
| 009 | 0 | 0 | about `5e-8 Da` |

Depth analyses now also emit cycle forensic artifacts:

```text
tables/depth_cycle_forensics.csv
tables/depth_cycle_forensics.json
```

Each row records:

- analysis cycle index,
- analysis start/end record range,
- PHI marker record and byte offset,
- frame trailer exclusion range,
- valid-looking trailer records excluded by the TOF-DR-compatible filter,
- binned TIC used by the depth report.

These files make the depth segmentation auditable without opening the binary
RAW file manually.

## TOF-DR Nominal-Mass ASC Variant

TOF-DR `~pb1.asc` exports come in at least two variants:

- **Per-channel exports** (008/009 Sapphire, 20260612 sets): one row per TDC
  channel with a fractional calibrated mass. Verified count-exact by
  `tests/test_validation/test_tofdr_asc_compare.py`.
- **Nominal-mass exports** (2024 SmartSoft-TOF corpus, e.g.
  `Examples/data/20240819/`): one row per integer m/z. The mass column prints
  integer labels (`1.000`, `2.000`, …) and each count integrates every event
  whose calibrated mass rounds to that nominal m/z. Comparing this variant
  channel-by-channel is meaningless and fails catastrophically even though
  the parsing is correct.

The nominal-mass aggregation rule was verified on 2026-07-18 against the
three matched RAW/ASC pairs in `Examples/data/20240819/` (cross-polarity:
two Negative, one Positive, `sgs` sample set). Re-aggregating the parsed RAW
stream by `round(calibrated mass)` reproduces TOF-DR's counts:

| Pair | Rows | Total count ratio (studio/TOF-DR) | Top-20 mean rel. error | Top-20 max rel. error |
| --- | ---: | ---: | ---: | ---: |
| TEST_038_Neg_sgs | 1765 | 0.9999 | 0.31% | 1.17% |
| TEST_040_Neg_sgs | 201 | 0.9999 | 0.24% | 1.10% |
| TEST_042_Pos_sgs | 201 | 0.9994 | 0.48% | 5.11% |

Isolated and major peaks reproduce within about 1%. The larger deviations
concentrate in adjacent overlapping cluster peaks (e.g. m/z 173–200 in
TEST_042, m/z 423/424 and 502/503 in TEST_038): TOF-DR redistributes shared
counts between neighbouring peaks during peak fitting, which a hard
round-bin boundary cannot reproduce. The comparator contract therefore
asserts totals within 0.5%, top-20 mean within 1% and top-20 max within 6%.

The variant detector `looks_like_nominal_asc` requires every mass value to
sit within `1e-6` of an integer; per-channel exports deviate by `~1e-4` or
more even at low mass. Implemented in
`tof_sims_studio/validation/tofdr_nominal_asc_compare.py`, exercised by
`tests/test_validation/test_tofdr_nominal_asc_compare.py`.

## Remaining Checks

The current RAW spectrum reconstruction is validated against TOF-DR nonzero ASC
bins for the available exports.

The `008_TOF_Pos_Sample_led-Sapphire~pb1.txt` depth profile export adds a
second validation layer. Its readable columns are:

```text
Cycle, Time, Total_Ion, 69, 27
```

The following TOF-DR-compatible depth rules were inferred and validated:

- `Total_Ion` matches when cycle events are filtered to the same exported
  channel surface as the TOF-DR total-spectrum ASC.
- `69`/Ga matches exactly with channel range `190846..191015`, whose ASC
  displayed masses span `68.8664012..69.0019126`.
- `27`/Al matches exactly with channel range `126470..126681`, whose ASC
  displayed masses span `26.9357735..27.0416369`.
- The exact inclusive raw-mass window for a vendor channel range is
  `[mass(lo_ch * tpc), mass((hi_ch + 1) * tpc - 1)]` with the header
  calibration and `tpc = Time Per Channel (pSec)`; using the printed 7-decimal
  ASC masses directly is slightly narrower and loses boundary events.
  `tests/test_pipeline/test_depth_profile.py::test_real_008_mass_window_depth_columns_match_tofdr_exactly`
  asserts zero mismatched cycles for all 410 cycles of both columns
  (69: 22,026,612 counts; 27: 1,210,845 counts).
- A valid-looking frame guard record between the frame barrier and
  `Length_(s):` marker is assigned to the next cycle for depth exports, while
  still being included in total-spectrum exports.

`tests/test_pipeline/test_depth_profile.py` and
`tests/test_validation/test_tofdr_depth_profile_dat.py` preserve the depth
contracts. The verified comparison has 0 mismatched cycles for `Total_Ion`,
`69`, and `27`.

As of 2026-07-15, the interactive/high-resolution total-spectrum path reuses
the same trailer-window, marker-postlude residue, and TOF-DR display-channel
filters. A regression test requires the streamed `008` event total to equal
the vendor ASC total exactly. Aligned frame-marker discovery is cached by
resolved path, file size, and nanosecond modification time so repeated reader,
annotation, and depth passes do not rescan the entire RAW solely to rediscover
the same markers.

## TOF-DR Depth DAT Companion

`008_TOF_Pos_Sample_led-Sapphire~pb1.dat` is a binary TOF-DR depth-profile
curve package that accompanies the readable `~pb1.txt` export. It is not a PHI
RAW event stream. The verified DP1.06 table layout is:

```text
offset 0x000: 20-byte null-terminated sample/display name
offset 0x014: ASCII signature "3fDP1.06"
offset 0x048: uint32 point count hint
offset 0x200: uint16 point count, uint16 curve count, uint16 table flags
offset 0x214: curve records, 60 bytes each
             16-byte label + float64 mass/display hint + reserved bytes
after curves: point_count rows of uint32 values
              curve_count intensity columns + one internal x/display column
footer:       trailing uint32 display/control words
```

For the verified 008 export:

- point count is `410`;
- curve labels are `Total_Ion`, `69`, and `27`;
- `69` stores mass hint `68.93436563436563`;
- `27` stores mass hint `26.989009392206196`;
- data rows start at byte offset `712`;
- each row is 16 bytes: `Total_Ion`, `69`, `27`, internal x value;
- the internal x value is `18 + 273 * cycle_index`;
- all three intensity columns match the readable `~pb1.txt` export exactly.

To further close depth segmentation across more recipes, collect or generate
additional TOF-DR per-cycle/depth exports and compare:

- per-cycle TIC,
- per-cycle spectra for selected masses,
- first/middle/last cycle ion images.

Those exports will verify whether every `Length_(s):` frame marker maps exactly
to one analysis/sputter cycle in all acquisition recipes.
