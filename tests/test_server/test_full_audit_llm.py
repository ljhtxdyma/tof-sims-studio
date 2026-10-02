"""Deterministic LLM boundary checks; no model or network is used."""
from __future__ import annotations

import copy
import json

import pytest

from tof_sims_studio.server import llm


def test_single_species_reply_is_kept_and_remains_advisory(monkeypatch):
    monkeypatch.setattr(
        llm, "_completion", lambda *_args: '[{"ion":"CH4+","mz":999,"reason":"test"}]'
    )
    result = llm.suggest_species("synthetic", "Positive", count=1)
    assert len(result["species"]) == 1
    species = result["species"][0]
    assert species["verified_mz"] == pytest.approx(16.0313, abs=1e-4)
    assert species["correction"] == "mass-recomputed-from-formula"
    assert species["provenance"] == "llm-advised"


def test_single_peak_review_keeps_input_candidates_unchanged(monkeypatch):
    rows = [{"mass": 16.03, "candidates": [["CH4+", "C", 5.0]]}]
    original = copy.deepcopy(rows)
    monkeypatch.setattr(
        llm, "_completion",
        lambda *_args: '[{"mass":16.03,"preferred":"CH4+","verdict":"agree"}]',
    )
    result = llm.review_candidates(rows, "synthetic", "Positive")
    assert len(result["reviews"]) == 1
    assert result["reviews"][0]["preferred"] == "CH4+"
    assert result["reviews"][0]["provenance"] == "llm-advised"
    assert rows == original


@pytest.mark.parametrize("backslashes", [1, 2, 3, 4])
def test_json_strings_with_trailing_backslashes_do_not_hide_array_end(backslashes):
    payload = [{"reason": "quoted \" [bracket] " + "\\" * backslashes}, {"ion": "CH4+"}]
    assert llm._extract_json_array(json.dumps(payload)) == payload


def test_json_extraction_preserves_outer_objects_with_nested_evidence():
    payload = [{"ion": "CH4+", "evidence": [{"a": 1}, {"a": 2}]}]
    assert llm._extract_json_array(json.dumps(payload)) == payload


def test_empty_final_json_array_overrides_example_array():
    assert llm._extract_json_array('example [{"ion":"CH4+"}] answer []') == []


@pytest.mark.parametrize(
    "label",
    ["CH4++", "CH4--", "CH4+-", "(CH4)+", "CH4 fragment", "ion CH4+",
     "[CH4]+", "CH4+extra", "13CH4+", "CH0+", "C01H4+", "CH4+\ncomment",
     "71Ga+", "Ga+ extra Cl"],
)
def test_non_simple_formula_labels_are_never_mass_verified(label):
    assert llm.exact_mass_for(label, "Positive") is None


@pytest.mark.parametrize("explicit_charge", [False, True])
def test_simple_formula_retains_existing_positive_and_negative_conventions(explicit_charge):
    positive = llm.exact_mass_for("CH4+" if explicit_charge else "CH4", "Positive")
    negative = llm.exact_mass_for("CH4-" if explicit_charge else "CH4", "Negative")
    assert positive == pytest.approx(16.03130012828, abs=1e-8)
    assert negative - positive == pytest.approx(llm._ELECTRON_MASS, abs=1e-10)


@pytest.mark.parametrize(
    "label,polarity", [("Ga-", "Positive"), ("Ga+", "Negative"), ("13C-", "Negative")]
)
def test_wrong_polarity_and_unsupported_isotope_labels_remain_unverified(label, polarity):
    assert llm.exact_mass_for(label, polarity) is None


def test_unsupported_label_is_preserved_but_marked_unverified(monkeypatch):
    monkeypatch.setattr(
        llm, "_completion",
        lambda *_args: json.dumps([{"ion": "CH4++", "mz": 8.01565}, {"ion": "CH4+", "mz": 16.0313}]),
    )
    species = llm.suggest_species("synthetic", "Positive")["species"]
    assert species[0]["ion"] == "CH4++"
    assert species[0]["llm_mz"] == 8.01565
    assert species[0]["verified_mz"] is None
    assert species[0]["correction"] == "formula-unparseable-mass-unverified"
    assert species[1]["verified_mz"] == pytest.approx(16.0313, abs=1e-4)


@pytest.mark.parametrize("candidates", [[[]], [["CH4+"]], [["CH4+", "C"]], [None], "CH4+", [[{}, "C", 0]]])
def test_malformed_candidate_rows_raise_validation_error_before_completion(
    monkeypatch, candidates
):
    def no_completion(*_args):
        pytest.fail("Malformed candidate rows must be rejected before model execution")

    monkeypatch.setattr(llm, "_completion", no_completion)
    with pytest.raises(ValueError, match="candidate"):
        llm.review_candidates([{"mass": 16, "candidates": candidates}], "synthetic", "Positive")


@pytest.mark.parametrize("preferred", [["CH4+"], {"label": "CH4+"}])
def test_non_string_preferred_candidate_is_ignored(monkeypatch, preferred):
    monkeypatch.setattr(
        llm, "_completion",
        lambda *_args: json.dumps([
            {"mass": 16, "preferred": preferred, "verdict": "agree"},
            {"mass": 27, "preferred": "Al+", "verdict": "agree"},
        ]),
    )
    result = llm.review_candidates([
        {"mass": 16, "candidates": [["CH4+", "C", 0]]},
        {"mass": 27, "candidates": [["Al+", "B", 0]]},
    ], "synthetic", "Positive")
    assert result["reviews"][0]["preferred"] is None
    assert result["reviews"][1]["preferred"] == "Al+"


def test_suggest_api_count_one_returns_one_verified_advisory_species(monkeypatch):
    from fastapi.testclient import TestClient

    from tof_sims_studio.server.app import create_app

    prompts = []

    def completion(prompt, _config):
        prompts.append(prompt)
        return '[{"ion":"CH4+","mz":999,"reason":"synthetic"}]'

    monkeypatch.setattr(llm, "resolve_model", lambda *_args: "synthetic-test-model")
    monkeypatch.setattr(llm, "_completion", completion)
    with TestClient(create_app()) as client:
        response = client.post("/api/llm/suggest", json={"description": "synthetic", "count": 1})
        assert response.status_code == 200
        job_id = response.json()["job_id"]
        client.app.state.bundle.jobs.wait(job_id, timeout=5)
        job = client.get(f"/api/jobs/{job_id}").json()

    assert job["status"] == "succeeded", job
    assert "1 species." in prompts[0]
    assert len(job["result"]["species"]) == 1
    assert job["result"]["species"][0]["verified_mz"] == pytest.approx(16.0313)
    assert job["result"]["species"][0]["provenance"] == "llm-advised"


def test_review_api_malformed_candidates_explains_validation_failure(monkeypatch):
    from fastapi.testclient import TestClient

    from tof_sims_studio.server.app import create_app

    monkeypatch.setattr(llm, "resolve_model", lambda *_args: "synthetic-test-model")
    monkeypatch.setattr(
        llm, "_completion", lambda *_args: pytest.fail("Invalid input must not reach a model")
    )
    with TestClient(create_app()) as client:
        response = client.post("/api/llm/review", json={
            "sample": "synthetic", "peaks": [{"mass": 16, "candidates": [["CH4+"]]}],
        })
        assert response.status_code == 200
        job_id = response.json()["job_id"]
        client.app.state.bundle.jobs.wait(job_id, timeout=5)
        job = client.get(f"/api/jobs/{job_id}").json()

    assert job["status"] == "failed"
    assert "candidate" in job["error"]
    assert "label, confidence, and ppm" in job["error"]
    assert "index out of range" not in job["error"]


@pytest.mark.parametrize("raw", ["", "not JSON", "[]", '[{"reason":"no suggestion"}]',
                                  '[{"ion":"  "}]', '[{"ion":null}]', '[{"ion":[]}]'])
def test_empty_or_unusable_species_response_requests_retry(monkeypatch, raw):
    monkeypatch.setattr(llm, "_completion", lambda *_args: raw)
    with pytest.raises(ValueError, match="No species suggestions were returned. Please retry."):
        llm.suggest_species("synthetic", "Positive")


@pytest.mark.parametrize("raw", ["", "not JSON", "[]", '[{"mass":999,"preferred":"CH4+"}]'])
def test_empty_or_unmatched_review_response_requests_retry(monkeypatch, raw):
    monkeypatch.setattr(llm, "_completion", lambda *_args: raw)
    with pytest.raises(ValueError, match="No candidate reviews were returned. Please retry."):
        llm.review_candidates([{"mass": 16, "candidates": [["CH4+", "C", 0]]}],
                              "synthetic", "Positive")


@pytest.mark.parametrize("kind", ["suggest", "review"])
def test_llm_empty_api_job_fails_preserves_annotation_and_allows_retry(monkeypatch, kind):
    from fastapi.testclient import TestClient

    from tof_sims_studio.server.app import create_app
    from tof_sims_studio.server.state import ServerState

    state = ServerState()
    original_annotation = object()
    state.annotation = original_annotation
    body = {"description": "synthetic", "count": 1} if kind == "suggest" else {
        "sample": "synthetic", "peaks": [{"mass": 16, "candidates": [["CH4+", "C", 0]]}],
    }
    valid = '[{"ion":"CH4+","mz":16.0313}]' if kind == "suggest" else (
        '[{"mass":16,"preferred":"CH4+","verdict":"agree","reason":"synthetic"}]'
    )
    replies = iter(["[]", valid])
    monkeypatch.setattr(llm, "resolve_model", lambda *_args: "synthetic-test-model")
    monkeypatch.setattr(llm, "_completion", lambda *_args: next(replies))
    jobs = []
    with TestClient(create_app(state)) as client:
        for _ in range(2):
            response = client.post(f"/api/llm/{kind}", json=body)
            assert response.status_code == 200
            job_id = response.json()["job_id"]
            client.app.state.bundle.jobs.wait(job_id, timeout=5)
            jobs.append(client.get(f"/api/jobs/{job_id}").json())
            assert state.annotation is original_annotation

    failed, retried = jobs
    assert failed["status"] == "failed", failed
    assert failed["result"] is None
    assert failed["error"].endswith("Please retry.")
    assert retried["status"] == "succeeded", retried
    result_key = "species" if kind == "suggest" else "reviews"
    assert len(retried["result"][result_key]) == 1
    assert retried["result"][result_key][0]["provenance"] == "llm-advised"
