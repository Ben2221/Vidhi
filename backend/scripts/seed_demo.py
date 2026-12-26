"""Create a demo workspace against a running API.

Usage:  python scripts/seed_demo.py [--api http://localhost:8000/api]

Everything created here is FICTIONAL sample data for trying the product: the parties, case,
and statute are invented and must not be cited. Requires `reportlab` (dev extra).
"""

from __future__ import annotations

import argparse
import io
import sys
from datetime import date, timedelta

import httpx

DEMO_EMAIL = "demo@vidhi-demo.in"
DEMO_PASSWORD = "vidhi-demo-password"

CASE_FILE = [
    """IN THE COURT OF THE DISTRICT JUDGE (COMMERCIAL), SAKET, NEW DELHI
CS (COMM) No. 4521/2024
FICTIONAL SAMPLE - Meridian Textiles Pvt. Ltd. ... Plaintiff
versus
Kaveri Garments LLP ... Defendant

PLAINT UNDER ORDER VII RULE 1 OF THE CODE OF CIVIL PROCEDURE, 1908

1. The Plaintiff supplies dyed cotton fabric. The Defendant manufactures garments.
2. The parties executed a Supply Agreement dated 05.01.2023 for 40,000 metres of fabric.
3. Under Clause 7 of the Agreement, payment was due within 45 days of each delivery.""",
    """4. The Plaintiff delivered the first consignment on 14 February 2023 under Invoice No. MT/118
   for Rs. 18,40,000.
5. The Plaintiff delivered the second consignment on 3 April 2023 under Invoice No. MT/131
   for Rs. 21,10,000.
6. The Defendant paid Rs. 10,00,000 on 30 March 2023 and made no further payment.
7. The Plaintiff issued a legal notice dated 12.09.2023 demanding Rs. 29,50,000 with interest.""",
    """8. By its reply dated 28 September 2023 the Defendant alleged that the second consignment
   was delivered on 19 April 2023 and that 6,000 metres were defective.
9. The Plaintiff denies that any goods were defective. No rejection note was issued within
   the inspection period of 7 days under Clause 9 of the Agreement.
10. The cause of action arose on 30 March 2023 and continues.

PRAYER: decree for Rs. 29,50,000 with interest at 18% per annum from the due dates.""",
]


def order_sheet(hearing: date, next_date: date) -> list[str]:
    return [f"""IN THE COURT OF THE DISTRICT JUDGE (COMMERCIAL), SAKET, NEW DELHI
CS (COMM) No. 4521/2024
FICTIONAL SAMPLE - Meridian Textiles Pvt. Ltd. v. Kaveri Garments LLP
ORDER SHEET

{hearing.strftime('%d.%m.%Y')}
Present: Counsel for the Plaintiff. Counsel for the Defendant.
Written statement filed. Copy supplied. Replication be filed within 30 days.
Admission and denial of documents to be completed before the next date.
List for framing of issues on {next_date.strftime('%d.%m.%Y')}.
(Sample Judge)
District Judge (Commercial)"""]


def pdf(pages: list[str]) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000/api")
    args = ap.parse_args()
    c = httpx.Client(base_url=args.api, timeout=60)

    r = c.post("/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    if r.status_code != 200:
        r = c.post("/auth/register", json={"organization": "Demo Chambers", "name": "Demo Advocate",
                                            "email": DEMO_EMAIL, "password": DEMO_PASSWORD})
        r.raise_for_status()
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"

    m = c.post("/matters", json={
        "title": "Meridian Textiles v. Kaveri Garments (FICTIONAL SAMPLE)",
        "court": "District Judge (Commercial), Saket", "case_number": "CS (COMM) 4521/2024",
        "practice_area": "Commercial recovery", "jurisdiction": "Delhi",
        "parties": [{"name": "Meridian Textiles Pvt. Ltd.", "role": "Plaintiff"}, {"name": "Kaveri Garments LLP", "role": "Defendant"}],
        "tags": ["demo"],
    })
    m.raise_for_status()
    mid = m.json()["id"]
    d = c.post(f"/matters/{mid}/documents", files={"file": ("plaint_sample.pdf", pdf(CASE_FILE), "application/pdf")})
    d.raise_for_status()
    today = date.today()
    last, nxt = today - timedelta(days=3), today + timedelta(days=40)
    o = c.post(f"/matters/{mid}/documents", files={"file": ("order_sheet_sample.pdf", pdf(order_sheet(last, nxt)), "application/pdf")})
    o.raise_for_status()
    c.post(f"/matters/{mid}/tasks", json={"kind": "hearing", "title": "Completion of pleadings (sample)", "due_date": last.isoformat()})
    c.post(f"/matters/{mid}/tasks", json={"kind": "deadline", "title": "File replication (sample)",
                                          "due_date": (last + timedelta(days=30)).isoformat()})
    print(f"Demo ready. Sign in as {DEMO_EMAIL} / {DEMO_PASSWORD}")
    print(f"Matter id: {mid}")
    print("Try asking: 'When was the second consignment delivered and is that disputed?'")
    print("Diary tab: 'Find next dates in orders' picks up the next date from the sample order sheet;")
    print("the Today board shows the last hearing waiting for its outcome.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
