"""The benchmark runner itself: isolated workspace, real ingestion, metrics and gates."""

from __future__ import annotations

import json
from pathlib import Path

SAMPLE = Path(__file__).resolve().parents[1] / "evals" / "sample_benchmark.json"


def test_sample_benchmark_passes_offline():
    from app.evals.run import run_benchmark

    report = run_benchmark(json.loads(SAMPLE.read_text(encoding="utf-8")), SAMPLE.parent, provider="offline")
    m = report["metrics"]
    assert report["passed"], report["checks"]
    assert m["recall_at_k"] == 1.0 and m["not_found_accuracy"] == 1.0 and m["fabricated_citations"] == 0
    assert m["cases"] == 7 and not m["ingestion_failures"]


def test_gate_fails_when_relevant_passage_is_not_retrieved():
    from app.evals.run import run_benchmark

    bench = {
        "name": "miss",
        "documents": [{"id": "d", "pages": ["The lease was renewed on 1 May 2020 for three years by the landlord."]}],
        "cases": [{"id": "x", "question": "What was the monthly rent?", "relevant": [{"doc": "d", "page": 1, "contains": "rent of"}]}],
    }
    report = run_benchmark(bench, SAMPLE.parent)
    assert report["checks"]["recall_at_k"] is False and report["passed"] is False
