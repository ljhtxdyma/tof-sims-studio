"""Display scope recorded in figure provenance without recomputing analysis."""
from collections.abc import Mapping


def _mass_text(value) -> str:
    # Captions are display text; full endpoint precision remains in JSON/CSV.
    # Retain ordinary .0 spelling while avoiding IEEE-754 tails in page titles.
    if isinstance(value, float):
        text = format(value, ".12g")
        return text + ".0" if value.is_integer() and "." not in text and "e" not in text else text
    return str(value)


def depth_curve_caption(record: Mapping) -> str:
    caption = f"Histogram-bin Depth Curve, center m/z {_mass_text(record.get('mass', ''))}"
    window = record.get("mass_window")
    if isinstance(window, (list, tuple)) and len(window) == 2:
        inclusive = record.get("upper_bound_inclusive")
        if isinstance(inclusive, bool):
            closing = "]" if inclusive else ")"
            caption += f"; RAW header-axis bin [{_mass_text(window[0])}, {_mass_text(window[1])}{closing} amu"
        else:
            caption += f"; bin bounds {_mass_text(window[0])} to {_mass_text(window[1])} amu, endpoint inclusion unavailable"
    else:
        caption += "; bin window unavailable"
    return caption + "; counts per bin per cycle; separate from calibrated exact-event ion windows"


def volume_caption(record: Mapping) -> str:
    label = record.get("ion_label") or ""
    caption = f"3D Ion Volume {label} m/z {_mass_text(record.get('mass', ''))}".replace("Volume  m/z", "Volume m/z")
    segmentation = record.get("segmentation")
    segmentation = segmentation if isinstance(segmentation, Mapping) else {}
    sampled = record.get("cycles_sampled")
    total = segmentation.get("declared_cycles", record.get("cycles_total"))
    if sampled is not None and total is not None:
        caption += f"; {sampled}/{total} sampled cycles"
    else:
        caption += "; cycle sampling unavailable"
    integration = record.get("integration")
    integration = integration if isinstance(integration, Mapping) else {}
    window = integration.get("display_window")
    if isinstance(window, (list, tuple)) and len(window) == 2:
        caption += f"; displayed window [{_mass_text(window[0])}, {_mass_text(window[1])}] amu"
    else:
        caption += "; displayed window unavailable"
    if integration.get("window_source") == "fallback_tolerance":
        caption += "; fallback tolerance window"
    elif integration.get("window_source") == "explicit_peak_window":
        caption += "; explicit peak window"
    if record.get("total_counts") is not None:
        caption += f"; sampled counts {record['total_counts']}"
    if record.get("render"):
        caption += f"; {record['render']}"
    if integration.get("method") == "inclusive_raw_event_mass_bounds":
        caption += "; exact RAW-event window"
    return caption


def pca_caption(record: Mapping) -> str:
    caption = f"PCA component {record.get('component', '')}; scores"
    caption += f", cycle {record['cycle']}" if "cycle" in record else "; cycle scope unavailable"
    variance = record.get("explained_variance_ratio")
    if isinstance(variance, (int, float)):
        caption += f"; explained variance {variance:.2%}"
    return caption


def kmeans_caption(record: Mapping) -> str:
    caption = f"K-Means cluster labels (k={record.get('n_clusters', '')}); categorical labels"
    return caption + (f", cycle {record['cycle']}" if "cycle" in record else "; cycle scope unavailable")
