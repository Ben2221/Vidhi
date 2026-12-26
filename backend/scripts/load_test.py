"""How Vidhi answers when a chamber with large files works in it, measured over HTTP against a running API.

    python scripts/load_test.py --api http://localhost:8000/api [--people 20] [--seconds 60]

It registers its own firm and fills it with invented files, so run it against a throwaway installation, never a live one.
Start the API with VIDHI_LLM_PROVIDER=offline: what is measured is Vidhi, not a model provider, and nothing is spent.
Requires `reportlab` and `httpx` (dev extra).
"""

from __future__ import annotations

import argparse
import io
import json
import random
import sys
import threading
import time
from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import urlsplit

import httpx

WORDS = ("consignment invoice delivery inspection warehouse agreement clause payment notice defect quantity interest arbitration tender "
         "guarantee shipment ledger instalment possession lease mortgage survey valuation affidavit witness order hearing reply rejoinder "
         "statement account cheque transfer deposit receipt contract supplier buyer agent director partner auditor engineer bridge canal").split()
QUESTIONS = ("When was the {0} delivered to the {1}?", "Was the {0} paid after the {1}?", "Who signed the {0} about the {1}?", "What does the {0} say on {1} and {2}?")


def book(pages: int, seed: int) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    rnd, buf = random.Random(seed), io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    start = date(2022, 1, 3)
    for p in range(pages):
        c.setFont("Helvetica", 9)
        y = 800
        for n in range(1, 8):  # about 350 words a page
            day = start + timedelta(days=rnd.randrange(900))
            text = f"{p * 7 + n}. On {day:%d.%m.%Y} the parties recorded the following. " + " ".join(rnd.choices(WORDS, k=42)) + "."
            for i in range(0, len(text), 105):
                c.drawString(45, y, text[i:i + 105])
                y -= 12
            y -= 8
        c.showPage()
    c.save()
    return buf.getvalue()


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[min(len(values) - 1, int(len(values) * share))]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000/api")
    ap.add_argument("--people", type=int, default=20, help="how many people work at the same time")
    ap.add_argument("--think", type=float, default=1.0, help="average seconds a person waits between two requests")
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--documents", type=int, default=10, help="documents in the large matter")
    ap.add_argument("--pages", type=int, default=100, help="pages in each of them")
    ap.add_argument("--matters", type=int, default=50, help="other matters, each with hearings")
    ap.add_argument("--not-local", action="store_true", help="allow an API that is not on this machine")
    args = ap.parse_args()
    if urlsplit(args.api).hostname not in ("localhost", "127.0.0.1", "::1") and not args.not_local:
        print("Refusing: this fills the installation with invented files. Add --not-local if it is a throwaway one.", file=sys.stderr)
        return 2

    c = httpx.Client(base_url=args.api, timeout=120)
    stamp = f"{time.time_ns():x}"
    r = c.post("/auth/register", json={"organization": f"Load test {stamp}", "name": "Load Test", "email": f"load-{stamp}@example.com", "password": f"load-{stamp}-test"})
    r.raise_for_status()
    auth = {"Authorization": f"Bearer {r.json()['access_token']}"}
    c.headers.update(auth)

    def post(path: str, **kw):
        r = c.post(path, **kw)
        r.raise_for_status()
        return r.json()

    big = post("/matters", json={"title": "Large file (invented)"})["id"]
    for i in range(args.matters):
        m = post("/matters", json={"title": f"Invented matter {i}", "parties": [{"name": f"Invented Party {i}", "role": "Plaintiff"}]})["id"]
        for k in range(3):
            post(f"/matters/{m}/tasks", json={"kind": "hearing", "title": f"Hearing {k}", "due_date": (date.today() + timedelta(days=3 * i % 40 + k)).isoformat()})
    books = [book(args.pages, i) for i in range(args.documents)]
    began = time.perf_counter()
    docs = [post(f"/matters/{big}/documents", files={"file": (f"volume_{i}.pdf", b, "application/pdf")})["id"] for i, b in enumerate(books)]
    while True:
        states = [d["status"] for d in c.get(f"/matters/{big}/documents").json()]
        if all(s in ("ready", "failed", "quarantined") for s in states):
            break
        if time.perf_counter() - began > 1200:
            print("The documents were not read within 20 minutes.", file=sys.stderr)
            return 1
        time.sleep(0.5)
    reading = time.perf_counter() - began
    if any(s != "ready" for s in states):
        print(f"Documents not read: {states}", file=sys.stderr)
        return 1

    times: dict[str, list[float]] = defaultdict(list)
    failed: dict[str, int] = defaultdict(int)
    lock = threading.Lock()
    end = time.perf_counter() + args.seconds

    def person(seed: int) -> None:
        rnd = random.Random(seed)
        with httpx.Client(base_url=args.api, timeout=60, headers=auth) as h:
            def question() -> str:
                return rnd.choice(QUESTIONS).format(*rnd.sample(WORDS, 3))

            work = [
                (4, "list of matters", lambda: h.get("/matters")),
                (3, "today board", lambda: h.get("/board")),
                (4, "open a matter", lambda: h.get(f"/matters/{big}")),
                (3, "its documents", lambda: h.get(f"/matters/{big}/documents")),
                (3, "read a document", lambda: h.get(f"/matters/{big}/documents/{rnd.choice(docs)}/pages")),
                (2, "search the file", lambda: h.get(f"/matters/{big}/search", params={"q": " ".join(rnd.sample(WORDS, 2))})),
                (2, "ask a question", lambda: h.post(f"/matters/{big}/ask", json={"question": question()})),
                (1, "add a task", lambda: h.post(f"/matters/{big}/tasks", json={"kind": "task", "title": "Check the ledger"})),
            ]
            weights = [w for w, _, _ in work]
            time.sleep(rnd.random() * args.think)
            while time.perf_counter() < end:
                _, name, call = rnd.choices(work, weights)[0]
                t = time.perf_counter()
                try:
                    ok = call().status_code < 400
                except httpx.HTTPError:
                    ok = False
                took = time.perf_counter() - t
                with lock:
                    times[name].append(took)
                    failed[name] += not ok
                time.sleep(rnd.expovariate(1 / args.think) if args.think else 0)

    threads = [threading.Thread(target=person, args=(i,)) for i in range(args.people)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    total = sum(map(len, times.values()))
    print(f"{args.documents * args.pages} pages read in {reading:.1f} s ({args.documents * args.pages / reading:.0f} pages a second)")
    print(f"{args.people} people, {args.seconds:.0f} s, {total} requests ({total / args.seconds:.1f} a second), {sum(failed.values())} failed\n")
    print(f"{'':18}{'requests':>9}{'median ms':>11}{'95% ms':>9}{'slowest ms':>12}{'failed':>8}")
    for name, v in sorted(times.items(), key=lambda x: -percentile(x[1], 0.95)):
        print(f"{name:18}{len(v):9}{percentile(v, 0.5) * 1000:11.0f}{percentile(v, 0.95) * 1000:9.0f}{max(v) * 1000:12.0f}{failed[name]:8}")
    print("\n" + json.dumps({"requests": total, "failed": sum(failed.values()), "p95_ms": round(percentile([x for v in times.values() for x in v], 0.95) * 1000)}))
    return 1 if sum(failed.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
