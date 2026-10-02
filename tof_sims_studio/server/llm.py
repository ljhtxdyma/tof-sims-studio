"""Local LLM advisor for the web UI (OpenAI-compatible servers, e.g. LM Studio).

Architecture: the LLM is a CONTEXT ADVISOR, never the identification engine.
It suggests target species from a sample description and gives advisory
opinions on existing candidates. Every mass it reports is recomputed from the
chemical formula with pyteomics (LLM arithmetic is unreliable — a test run
returned Ag- as 107.87 in negative mode); LLM values are corrected or flagged
rather than trusted. All outputs carry provenance "llm-advised".
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.error import URLError
from urllib.request import Request, urlopen

from pyteomics.mass import calculate_mass

_ELECTRON_MASS = 0.000548579909


@dataclass(frozen=True)
class LlmConfig:
    base_url: str = "http://127.0.0.1:1234/v1"
    model: str = ""
    timeout_s: int = 600
    max_tokens: int = 1200
    temperature: float = 0.2


def default_config() -> LlmConfig:
    return LlmConfig()


def server_models(config: LlmConfig) -> list[str]:
    """Return model ids advertised by the local server (empty if unreachable)."""
    try:
        with urlopen(f"{config.base_url}/models", timeout=4) as response:
            payload = json.loads(response.read())
        return [entry["id"] for entry in payload.get("data", [])]
    except (URLError, OSError, ValueError):
        return []


def resolve_model(config: LlmConfig | None = None) -> str:
    """Pick the chat model to use: env override, else the largest local model."""
    import os

    override = os.environ.get("TOF_SIMS_LLM_MODEL", "")
    if override:
        return override
    config = config or default_config()
    models = [m for m in server_models(config) if "embed" not in m.lower()]
    if not models:
        return ""
    # prefer the biggest parameter count in the id (27b > 9b), newest first
    def size(model_id: str) -> tuple[int, int]:
        numbers = re.findall(r"(\d+)\s*b", model_id.lower())
        return (int(numbers[-1]) if numbers else 0, len(model_id))

    return max(models, key=size)


def _completion(prompt: str, config: LlmConfig) -> str:
    """Raw completion with a pre-closed empty <think> block.

    Verified against the official Qwen3.8-27B chat template embedded in the
    GGUF: its ``enable_thinking is false`` branch emits exactly
    ``<|im_start|>assistant
<think>

</think>

`` — byte-identical to
    what this prompt constructs. The template defaults to xhigh reasoning
    effort, and LM Studio's chat endpoint does not forward
    ``chat_template_kwargs`` (matrix-tested: enable_thinking / reasoning_effort
    are all ignored), so /v1/completions with the pre-filled block is the only
    reliable way to reach the non-thinking branch on this runtime.
    """
    body = {
        "model": config.model,
        "prompt": prompt,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
        "stop": ["<|im_end|>"],
    }
    request = Request(
        f"{config.base_url}/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=config.timeout_s) as response:
        payload = json.loads(response.read())
    return payload["choices"][0]["text"]


def _string_mask(text: str) -> bytearray:
    """1 where the character sits inside a double-quoted string literal."""
    mask = bytearray(len(text))
    in_string = False
    escaped = False
    for index, char in enumerate(text):
        if in_string:
            mask[index] = 1
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
            mask[index] = 1
    return mask


def _extract_json_array(text: str) -> list[dict] | None:
    """Last balanced JSON object array, including singleton and empty replies."""
    mask = _string_mask(text)
    best: list[dict] | None = None
    covered_until = 0
    for match in re.finditer(r"\[", text):
        start = match.start()
        if start < covered_until or mask[start]:
            continue
        depth = 0
        for index in range(start, len(text)):
            char = text[index]
            if mask[index]:
                continue
            if char == "[":
                depth += 1
            elif char == "]":
                depth -= 1
                if depth == 0:
                    try:
                        candidate = json.loads(text[start : index + 1])
                        if (
                            isinstance(candidate, list)
                            and all(isinstance(item, dict) for item in candidate)
                        ):
                            best = candidate
                            # Nested evidence arrays belong to this reply; they
                            # must not replace its outer species/review objects.
                            covered_until = index + 1
                    except ValueError:
                        pass
                    break
    return best


_FORMULA_RE = re.compile(r"(?:[A-Z][a-z]?(?:[1-9]\d*)?)+")


def _parse_formula(ion_label: str) -> str | None:
    """Accept only a complete simple formula and an optional single charge sign."""
    if not isinstance(ion_label, str):
        return None
    label = ion_label.strip()
    formula = label[:-1] if label.endswith(("+", "-")) else label
    if not _FORMULA_RE.fullmatch(formula):
        return None
    try:
        calculate_mass(formula=formula)
    except Exception:
        return None
    return formula


def _known_polarity(polarity: str | None) -> str | None:
    """An absent acquisition sign must not silently become positive mode."""
    value = polarity.strip().lower() if isinstance(polarity, str) else ""
    return value if value in {"positive", "negative"} else None


def exact_mass_for(ion_label: str, polarity: str | None) -> float | None:
    """Deterministic m/z for a species label in the given polarity."""
    mode = _known_polarity(polarity)
    if mode is None:
        return None
    formula = _parse_formula(ion_label)
    if formula is None:
        return None
    negative = mode == "negative"
    label = ion_label.strip()
    if (negative and label.endswith("+")) or (not negative and label.endswith("-")):
        return None
    try:
        mass = calculate_mass(formula=formula)
    except Exception:
        return None
    if negative:
        mass += _ELECTRON_MASS
    return mass


def suggest_species(
    sample_description: str,
    polarity: str,
    *,
    count: int = 8,
    config: LlmConfig | None = None,
) -> dict[str, object]:
    """Ask the local model for target species; verify every mass locally."""
    config = config or default_config()
    task = (
        "Task: suggest TOF-SIMS secondary ions to track.\n\n"
        f"Sample ({polarity} mode): {sample_description}\n\n"
        "Output a compact JSON array, one object per species: "
        '{"ion": str (formula with charge sign, e.g. "PO2-"), '
        '"mz": number (exact isotopic mass of that ion, 3-4 decimals), '
        '"reason": str (max 12 words)}. '
        f"{count} species. All ions MUST be consistent with the acquisition polarity. "
        "JSON only."
    )
    prompt = (
        "<|im_start|>system\nYou are a TOF-SIMS mass spectrometry assistant. "
        "You output strict JSON only.<|im_end|>\n"
        f"<|im_start|>user\n{task}<|im_end|>\n"
        "<|im_start|>assistant\n<think>\n\n</think>\n"
    )
    raw = _completion(prompt, config)
    items = _extract_json_array(raw) or []
    species: list[dict[str, object]] = []
    for item in items:
        label = item.get("ion")
        if not isinstance(label, str):
            continue
        label = label.strip()
        if not label:
            continue
        exact = exact_mass_for(label, polarity)
        llm_mass = item.get("mz")
        entry: dict[str, object] = {
            "ion": label,
            "reason": str(item.get("reason", ""))[:160],
            "llm_mz": llm_mass if isinstance(llm_mass, (int, float)) else None,
            "verified_mz": None,
            "correction": None,
            "provenance": "llm-advised",
        }
        if exact is not None:
            entry["verified_mz"] = round(exact, 4)
            if isinstance(llm_mass, (int, float)) and abs(float(llm_mass) - exact) > 0.02:
                entry["correction"] = "mass-recomputed-from-formula"
        else:
            entry["correction"] = (
                "acquisition-polarity-unknown-mass-unverified"
                if _known_polarity(polarity) is None
                else "formula-unparseable-mass-unverified"
            )
        species.append(entry)
    if not species:
        raise ValueError("No species suggestions were returned. Please retry.")
    return {
        "sample": sample_description,
        "polarity": polarity,
        "species": species,
        "model": config.model,
        "provenance": (
            "llm-advised (local); verified masses require a valid formula "
            "and known acquisition polarity"
        ),
    }


def review_candidates(
    peak_rows: list[dict[str, object]],
    sample_description: str,
    polarity: str,
    *,
    config: LlmConfig | None = None,
) -> dict[str, object]:
    """Advisory second opinion on existing formula candidates per peak.

    ``peak_rows`` items: {"mass", "snr", "candidates": [[label, conf, ppm], ...]}.
    The LLM only ranks and explains; the deterministic candidate list stays
    authoritative.
    """
    config = config or default_config()
    lines = []
    for row in peak_rows:
        if not isinstance(row, dict):
            raise ValueError("Each peak row must be an object with candidate data")
        candidates = row.get("candidates")
        if candidates is None:
            candidates = []
        if not isinstance(candidates, (list, tuple)):
            raise ValueError("Peak candidates must be a list of [label, confidence, ppm]")
        for candidate in candidates:
            if (
                not isinstance(candidate, (list, tuple))
                or len(candidate) < 3
                or not isinstance(candidate[0], str)
                or not candidate[0].strip()
            ):
                raise ValueError("Each candidate must contain a label, confidence, and ppm")
        cands = [
            {"label": c[0], "confidence": c[1], "ppm": c[2]}
            for c in candidates[:5]
        ]
        lines.append(
            {"mass": row.get("mass"), "snr": row.get("snr"), "candidates": cands}
        )
    task = (
        "Task: advisory review of TOF-SIMS formula candidates.\n\n"
        f"Sample ({polarity} mode): {sample_description}\n"
        "Peaks with ranked candidates from a deterministic engine:\n"
        f"{json.dumps(lines, ensure_ascii=False)}\n\n"
        "For each peak output: {\"mass\": <same mass>, \"preferred\": <label or null>, "
        "\"verdict\": \"agree\"|\"prefer-other\"|\"suspicious\", "
        "\"reason\": str (max 20 words)}. JSON array only. This is advisory; "
        "do not invent new formulas."
    )
    prompt = (
        "<|im_start|>system\nYou are a TOF-SIMS expert giving advisory opinions. "
        "You output strict JSON only.<|im_end|>\n"
        f"<|im_start|>user\n{task}<|im_end|>\n"
        "<|im_start|>assistant\n<think>\n\n</think>\n"
    )
    raw = _completion(prompt, config)
    items = _extract_json_array(raw) or []
    reviews: list[dict[str, object]] = []
    for item in items:
        mass = item.get("mass")
        match = next((row for row in peak_rows if row.get("mass") == mass), None)
        if match is None:
            continue
        preferred = item.get("preferred")
        known = {c[0] for c in (match.get("candidates") or [])}
        if not isinstance(preferred, str) or preferred not in known:
            preferred = None
        reviews.append(
            {
                "mass": mass,
                "preferred": preferred,
                "verdict": str(item.get("verdict", "")),
                "reason": str(item.get("reason", ""))[:200],
                "provenance": "llm-advised",
            }
        )
    if not reviews:
        raise ValueError("No candidate reviews were returned. Please retry.")
    return {"reviews": reviews, "model": config.model}
