"""Benchmark runner for matter Q&A (roadmap section 9: retrieval, citation, grounding gates).

    python -m app.evals.run evals/sample_benchmark.json [--provider offline|anthropic] [--k 8] [--out report.json]

The benchmark is written and reviewed by qualified lawyers. Each run builds an isolated,
throw-away workspace (temp DB + storage), ingests the benchmark documents through the real
pipeline, then asks every question through the same workflow the product uses.

Benchmark format (JSON):
{
  "name": "...",
  "documents": [{"id": "plaint", "file": "relative/path.pdf"} | {"id": "plaint", "pages": ["page 1 text", ...]}],
  "cases": [{
     "id": "q1",
     "question": "...",
     "expect": "answer" | "not_found",
     "relevant": [{"doc": "plaint", "page": 2, "contains": "optional exact snippet"}],
     "must_mention": ["3 April 2023"]          # optional; checked when an AI provider is used
  }],
  "gates": {"min_recall_at_k": 0.9, "max_fabricated_citations": 0, "min_not_found_accuracy": 1.0}
}
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_GATES = {"min_recall_at_k": 0.9, "max_fabricated_citations": 0, "min_not_found_accuracy": 1.0}


@dataclass
class CaseResult:
    id: str
    expect: str
    retrieved_relevant: bool | None
    status: str
    correct_status: bool
    citations_total: int
    citations_verified: int
    fabricated_citations: int
    unsupported_statements: int
    missing_mentions: list[str] = field(default_factory=list)
    latency_ms: int = 0
    degraded: bool = False


def _pages_to_pdf(pages: list[str]) -> bytes:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("Inline 'pages' documents need reportlab: pip install -e '.[dev]'") from exc
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    for text in pages:
        y = 800
        for line in text.split("\n"):
            c.drawString(50, y, line)
            y -= 16
        c.showPage()
    c.save()
    return buf.getvalue()


def _configure_isolated_env(workdir: Path, provider: str) -> None:
    os.environ["VIDHI_DATABASE_URL"] = f"sqlite:///{(workdir / 'eval.db').as_posix()}"
    os.environ["VIDHI_STORAGE_DIR"] = str(workdir / "objects")
    os.environ["VIDHI_INLINE_WORKER"] = "false"
    os.environ["VIDHI_PARSER_ISOLATION"] = "false"  # our own benchmark files
    os.environ["VIDHI_LLM_PROVIDER"] = provider
    os.environ.setdefault("VIDHI_JWT_SECRET", "eval-only-secret-not-used-for-auth-000000000")
    from .. import config, db, storage
    from ..ai import provider as prov

    config.get_settings.cache_clear()
    db.reset_engine()
    storage.reset_store()
    prov.set_provider(None)


def run_benchmark(bench: dict[str, Any], base_dir: Path, provider: str = "offline", k: int = 8) -> dict[str, Any]:
    from ..db import reset_engine

    with tempfile.TemporaryDirectory(prefix="vidhi-eval-") as tmp:
        _configure_isolated_env(Path(tmp), provider)
        try:
            return _run(bench, base_dir, k)
        finally:
            reset_engine()  # release the SQLite file before the temp dir is removed (Windows)


def _run(bench: dict[str, Any], base_dir: Path, k: int) -> dict[str, Any]:
    from ..ai.provider import get_provider
    from ..ai.workflows import answer_question
    from ..config import get_settings
    from ..db import init_db, system_session
    from ..deps import Ctx
    from ..ingestion.extract import validate_file
    from ..ingestion.pipeline import drain_queue
    from ..models import Document, Matter, Membership, Tenant, User
    from ..retrieval import search_matter
    from ..storage import get_store, sha256_hex, tenant_key

    init_db()
    db = system_session()
    tenant = Tenant(name="eval")
    user = User(email="eval@vidhi-eval.in", name="Eval", password_hash="!")  # noqa: S106 - cannot sign in
    db.add_all([tenant, user])
    db.flush()
    db.add(Membership(tenant_id=tenant.id, user_id=user.id, role="owner"))
    matter = Matter(tenant_id=tenant.id, title=bench.get("name", "benchmark"), created_by=user.id)
    db.add(matter)
    db.commit()
    ctx = Ctx(user=user, tenant_id=tenant.id, role="owner")

    doc_ids: dict[str, str] = {}
    for spec in bench["documents"]:
        if "file" in spec:
            path = (base_dir / spec["file"]).resolve()
            data, filename = path.read_bytes(), path.name
        else:
            data, filename = _pages_to_pdf(spec["pages"]), f"{spec['id']}.pdf"
        ext, ctype = validate_file(filename, data, get_settings().max_upload_mb * 1024 * 1024)
        digest = sha256_hex(data)
        key = tenant_key(tenant.id, digest, ext)
        get_store().put(key, data)
        d = Document(tenant_id=tenant.id, matter_id=matter.id, filename=filename, content_type=ctype, size_bytes=len(data),
                     sha256=digest, storage_key=key, uploaded_by=user.id)
        db.add(d)
        db.commit()
        doc_ids[spec["id"]] = d.id
    while drain_queue():
        pass
    failed = [d.filename for d in db.query(Document).filter(Document.status != "ready")]

    provider_name = get_provider().name
    results: list[CaseResult] = []
    for case in bench["cases"]:
        relevant = case.get("relevant", [])
        hit = None
        if relevant:
            passages = search_matter(db, tenant.id, matter.id, case["question"], k=k)
            hit = any(
                p.meta["document_id"] == doc_ids[r["doc"]]
                and (r.get("page") is None or p.meta["page_number"] == r["page"])
                and (not r.get("contains") or r["contains"].lower() in p.text.lower())
                for p in passages
                for r in relevant
            )
        start = time.monotonic()
        ans = answer_question(db, ctx, matter, case["question"])
        latency = int((time.monotonic() - start) * 1000)
        v = ans["validation"]
        expect = case.get("expect", "answer")
        supported_facts = [s for s in ans["statements"] if s.get("kind") == "fact" and s.get("supported")]
        if expect == "not_found":
            correct = ans["status"] == "insufficient_evidence" or (not ans["degraded"] and not supported_facts)
        else:
            correct = ans["status"] in ("answered", "partial") and bool(ans["statements"])
        missing = []
        if not ans["degraded"]:
            text = " ".join(s["text"] for s in ans["statements"]).lower()
            missing = [m for m in case.get("must_mention", []) if m.lower() not in text]
            correct = correct and not missing
        results.append(CaseResult(
            id=case["id"], expect=expect, retrieved_relevant=hit, status=ans["status"], correct_status=correct,
            citations_total=v["citations_total"], citations_verified=v["citations_verified"],
            fabricated_citations=v["citations_total"] - v["citations_verified"],
            unsupported_statements=v["unsupported_statements"], missing_mentions=missing, latency_ms=latency,
            degraded=ans["degraded"],
        ))
    db.close()

    with_rel = [r for r in results if r.retrieved_relevant is not None]
    not_found = [r for r in results if r.expect == "not_found"]
    answerable = [r for r in results if r.expect == "answer"]
    metrics = {
        "cases": len(results),
        "recall_at_k": round(sum(r.retrieved_relevant for r in with_rel) / len(with_rel), 3) if with_rel else None,
        "k": k,
        "not_found_accuracy": round(sum(r.correct_status for r in not_found) / len(not_found), 3) if not_found else None,
        "answer_accuracy": round(sum(r.correct_status for r in answerable) / len(answerable), 3) if answerable else None,
        "citations_total": sum(r.citations_total for r in results),
        "citations_verified": sum(r.citations_verified for r in results),
        "fabricated_citations": sum(r.fabricated_citations for r in results),
        "unsupported_statements": sum(r.unsupported_statements for r in results),
        "mean_latency_ms": int(sum(r.latency_ms for r in results) / len(results)) if results else 0,
        "ingestion_failures": failed,
    }
    gates = {**DEFAULT_GATES, **bench.get("gates", {})}
    checks = {
        "recall_at_k": metrics["recall_at_k"] is None or metrics["recall_at_k"] >= gates["min_recall_at_k"],
        "fabricated_citations": metrics["fabricated_citations"] <= gates["max_fabricated_citations"],
        "not_found_accuracy": metrics["not_found_accuracy"] is None or metrics["not_found_accuracy"] >= gates["min_not_found_accuracy"],
        "ingestion": not failed,
    }
    return {
        "benchmark": bench.get("name"),
        "provider": provider_name,
        "metrics": metrics,
        "gates": gates,
        "checks": checks,
        "passed": all(checks.values()),
        "cases": [asdict(r) for r in results],
    }


def _print(report: dict[str, Any]) -> None:
    m = report["metrics"]
    print(f"Benchmark: {report['benchmark']}  provider: {report['provider']}  cases: {m['cases']}")
    print(f"{'case':<18}{'expect':<11}{'retrieved':<11}{'status':<23}{'ok':<5}{'cites':<8}{'fabric.':<8}missing")
    for c in report["cases"]:
        ret = "-" if c["retrieved_relevant"] is None else ("yes" if c["retrieved_relevant"] else "NO")
        print(f"{c['id']:<18}{c['expect']:<11}{ret:<11}{c['status']:<23}{'ok' if c['correct_status'] else 'FAIL':<5}"
              f"{c['citations_verified']}/{c['citations_total']:<6}{c['fabricated_citations']:<8}{', '.join(c['missing_mentions'])}")
    print(f"\nrecall@{m['k']}: {m['recall_at_k']}  not-found accuracy: {m['not_found_accuracy']}  "
          f"answer accuracy: {m['answer_accuracy']}  fabricated citations: {m['fabricated_citations']}  "
          f"unsupported statements: {m['unsupported_statements']}  mean latency: {m['mean_latency_ms']} ms")
    for name, ok in report["checks"].items():
        print(f"  gate {name:<22} {'PASS' if ok else 'FAIL'}")
    print("RESULT:", "PASS" if report["passed"] else "FAIL")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("benchmark", type=Path)
    ap.add_argument("--provider", default="offline", choices=["offline", "anthropic"])
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--out", type=Path, help="write the full JSON report here")
    args = ap.parse_args(argv)
    bench = json.loads(args.benchmark.read_text(encoding="utf-8"))
    report = run_benchmark(bench, args.benchmark.parent, provider=args.provider, k=args.k)
    _print(report)
    if args.out:
        args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
