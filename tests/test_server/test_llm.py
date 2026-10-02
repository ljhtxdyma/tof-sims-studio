"""Tests for the local-LLM advisor layer (server/llm.py)."""
from __future__ import annotations

import json

import pytest

from tof_sims_studio.server import llm


class TestFormulaVerification:
    def test_exact_mass_negative_mode_adds_electron(self):
        mass = llm.exact_mass_for("PO2-", "Negative")
        assert mass == pytest.approx(62.9636 + 0.000549, abs=1e-4)

    def test_exact_mass_positive_mode_no_electron(self):
        mass = llm.exact_mass_for("Ag+", "Positive")
        assert mass == pytest.approx(106.9051, abs=1e-3)

    def test_unparseable_label_returns_none(self):
        assert llm.exact_mass_for("organic fragments", "Negative") is None
        assert llm.exact_mass_for("", "Negative") is None

    def test_multi_element_label(self):
        mass = llm.exact_mass_for("C2NH-", "Negative")
        assert mass == pytest.approx(39.0114, abs=1e-3)


class TestJsonExtraction:
    def test_extracts_last_valid_array(self):
        text = 'echo [{"ion":"X"}] noise [ {"a":1}, {"b":2} ] tail'
        assert llm._extract_json_array(text) == [{"a": 1}, {"b": 2}]

    def test_none_when_no_array(self):
        assert llm._extract_json_array("no json here") is None

    def test_brackets_inside_strings_do_not_break_balance(self):
        text = '[{"ion": "PO2-", "reason": "uses [brackets] inside"}, {"ion": "I-", "reason": "halide [x] too"}]'
        assert llm._extract_json_array(text) is not None


class TestSuggestSpeciesPostProcessing:
    def test_llm_mass_is_corrected_from_formula(self, monkeypatch):
        raw = json.dumps(
            [
                {"ion": "PO2-", "mz": 62.0, "reason": "phosphate"},
                {"ion": "Ag-", "mz": 107.8682, "reason": "electrode"},
                {"ion": "junk??", "mz": 50.0, "reason": "unparseable"},
            ]
        )
        monkeypatch.setattr(llm, "_completion", lambda prompt, config: raw)
        result = llm.suggest_species("perovskite stack", "Negative")

        species = result["species"]
        assert len(species) == 3
        po2 = species[0]
        assert po2["verified_mz"] == pytest.approx(62.9641, abs=1e-3)
        assert po2["correction"] == "mass-recomputed-from-formula"
        assert species[1]["verified_mz"] == pytest.approx(106.9056, abs=1e-3)
        assert species[2]["verified_mz"] is None
        assert species[2]["correction"] == "formula-unparseable-mass-unverified"
        assert all(s["provenance"] == "llm-advised" for s in species)


class TestReviewCandidates:
    def test_preferred_must_be_known_candidate(self, monkeypatch):
        raw = json.dumps(
            [
                {"mass": 69.0, "preferred": "INVENTED-", "verdict": "prefer-other", "reason": "r"},
                {"mass": 88.9, "preferred": "InO-", "verdict": "agree", "reason": "r2"},
                {"mass": 999.0, "preferred": "X-", "verdict": "agree", "reason": "unknown peak"},
            ]
        )
        monkeypatch.setattr(llm, "_completion", lambda prompt, config: raw)
        rows = [
            {"mass": 69.0, "snr": 100, "candidates": [["Ga+", "D", -65.3]]},
            {"mass": 88.9, "snr": 50, "candidates": [["InO-", "B", 3.2], ["GaO-", "C", 12.0]]},
        ]
        result = llm.review_candidates(rows, "sample", "Positive")
        reviews = result["reviews"]
        assert len(reviews) == 2  # unknown peak dropped
        assert reviews[0]["preferred"] is None  # invented label rejected
        assert reviews[1]["preferred"] == "InO-"


class TestServerModels:
    def test_unreachable_server_returns_empty(self):
        config = llm.LlmConfig(base_url="http://127.0.0.1:9", timeout_s=4)
        assert llm.server_models(config) == []
