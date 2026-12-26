"""Reads case records from the partner API of eCourtsIndia (https://ecourtsindia.com/api/docs).

eCourtsIndia is a private company that copies court records. It is not the court and not the government's eCourts service, so
its data is only ever a suggestion. A case is found by its CNR, and the CNR is the only thing about a matter that is sent.

Calls cost credit. One check asks for a fresh copy (refresh), waits a little for it, and reads the case. To test a key:

    python -m app.ecourtsindia                          free
    python -m app.ecourtsindia --cnr DLND020047882015   reads one case and uses credit
"""

from __future__ import annotations

import argparse
import http.client
import json
import logging
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from .clock import IST
from .config import get_settings
from .courtwatch import Listing, SourceProblem, _iso

log = logging.getLogger("vidhi.ecourtsindia")

BASE = "https://webapi.ecourtsindia.com/api/partner"
MAX_BYTES = 30_000_000  # a case record holds the full text of its orders
NAME = "eCourtsIndia (private service)"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the key to another address."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _connect(address: tuple[str, int], timeout: float, source_address: Any = None) -> socket.socket:
    """Opens a connection, IPv4 first and with little patience for each address. Where IPv6 is set up but does not work,
    the standard library waits the whole timeout on every IPv6 address, for every call."""
    found = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    problem: OSError = OSError("no address")
    for family, kind, proto, _, where in sorted(found, key=lambda a: a[0] != socket.AF_INET):
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(min(timeout, 5))
            sock.connect(where)
            sock.settimeout(timeout)
            return sock
        except OSError as exc:
            sock.close()
            problem = exc
    raise problem


class _Connection(http.client.HTTPSConnection):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _connect


class _Https(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_Connection, req)  # type: ignore[arg-type]  # certificates are checked, as by default


_opener = urllib.request.build_opener(_NoRedirect, _Https)


def _send(method: str, path: str, key: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    request = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(), headers={  # noqa: S310 - the address is fixed and https
        "Authorization": f"Bearer {key}", "Accept": "application/json", "Content-Type": "application/json", "User-Agent": "case-diary/1.0"})
    try:
        with _opener.open(request, timeout=30) as r:
            status, raw = r.status, r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(100_000)
    if len(raw) > MAX_BYTES:
        raise ValueError("answer too large")
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:
        if status == 200:
            raise
        return status, {}


Send = Callable[..., tuple[int, Any]]


def _time(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else None


class EcourtsIndiaSource:
    by_cnr = True

    def __init__(self, key: str, name: str = NAME, max_age_hours: int = 36, send: Send = _send, tries: int = 5, pause: float = 3.0):
        self.name, self.max_age = name, timedelta(hours=max_age_hours)
        self._key, self._send, self._tries, self._pause = key, send, tries, pause

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        try:
            status, answer = self._send(method, path, self._key, body)
        except (OSError, ValueError) as exc:
            log.warning("eCourtsIndia cannot be read: %s", type(exc).__name__)
            raise SourceProblem(f"{self.name} could not be reached.") from exc
        if status >= 300 and status != 404:
            log.warning("eCourtsIndia answered %s", status)
        if status == 401:
            raise SourceProblem(f"{self.name} did not accept the API key. Whoever runs Vidhi must check it.")
        if status == 402:
            raise SourceProblem(f"The credit at {self.name} is used up. Whoever runs Vidhi must add credit.")
        if status == 403:
            raise SourceProblem(f"The account at {self.name} is not active.")
        return status, answer if isinstance(answer, dict) else {}

    def check_key(self) -> None:
        """A call that costs nothing but needs a valid key."""
        status, _ = self._call("GET", "/causelist/available-dates?state=DL")
        if status != 200:
            raise SourceProblem(f"{self.name} answered with an error ({status}).")

    def _refresh(self, cnr: str) -> datetime | None:
        """Ask for a fresh copy and wait a little. Returns when it was made, or None if it is not ready."""
        status, _ = self._call("POST", f"/case/{cnr}/refresh")
        for _ in range(self._tries if status in (200, 202) else 0):
            time.sleep(self._pause)
            _, answer = self._call("POST", "/case/bulk-refresh-status", {"cnrs": [cnr]})
            data = answer.get("data")
            results = data.get("results") if isinstance(data, dict) else None
            r = next((r for r in results or [] if isinstance(r, dict) and r.get("cnr") == cnr), {})
            if r.get("status") == "COMPLETED":
                return _time(r.get("completedAt"))
            if r.get("status") == "FAILED":
                return None
        return None

    def find(self, court: str | None, case_number: str | None, cnr: str | None) -> Listing | None:
        if not cnr:
            raise SourceProblem("Enter the CNR of this matter first.")
        refreshed = self._refresh(cnr)
        status, answer = self._call("GET", f"/case/{cnr}")
        if status == 404:
            return None
        if status != 200:
            raise SourceProblem(f"{self.name} answered with an error ({status}).")
        try:
            data = answer["data"]
            case, info = data["courtCaseData"], data["entityInfo"]
            times = [t for t in (refreshed, _time(info.get("dateModified"))) if t]
            if case["cnr"] != cnr or not times:
                raise ValueError("another case, or no time")
            code = case.get("caseStatus")
            names = ((data.get("descriptions") or {}).get("enumLookup") or {}).get("caseStatus") or {}
            next_date, decided = _iso(case.get("nextHearingDate")), _iso(case.get("decisionDate"))
            if next_date and decided and next_date <= decided:
                next_date = None  # for a decided case the field repeats the last date
            orders = [{"date": _iso(o.get("orderDate")) or "", "title": str(o.get("orderType") or o.get("description") or "Order")[:300]}
                      for o in (case.get("interimOrders") or []) + (case.get("judgmentOrders") or [])]
            listing = Listing(max(times), next_date, str(case.get("purpose") or "")[:300] or None, str(names.get(code) or code or "")[:200] or None, orders)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            log.warning("eCourtsIndia answer not understood: %s", type(exc).__name__)
            raise SourceProblem(f"The answer from {self.name} could not be understood.") from exc
        if datetime.now(timezone.utc) - listing.as_of > self.max_age:
            listing.warning = (f"The copy at {self.name} is old (from {listing.as_of.astimezone(IST):%d.%m.%Y %H:%M}). "
                               "A fresh one has been asked for: check again later.")
        return listing


def main() -> int:
    parser = argparse.ArgumentParser(description="Test the eCourtsIndia API key in the settings.")
    parser.add_argument("--cnr", help="also read this case; uses credit")
    args = parser.parse_args()
    from .schemas import clean_cnr

    s = get_settings()
    if s.court_source != "ecourtsindia":
        print("VIDHI_COURT_SOURCE is not ecourtsindia, so this source is off.")
        return 1
    source = EcourtsIndiaSource(s.ecourtsindia_api_key, s.court_source_name, s.court_source_max_age_hours)
    try:
        source.check_key()
        print("Key accepted. This test used no credit.")
        if args.cnr:
            listing = source.find(None, None, clean_cnr(args.cnr))
            if listing is None:
                print("This CNR is not listed (it may not have been copied yet).")
                return 1
            print(f"Data of {listing.as_of.astimezone(IST):%d.%m.%Y %H:%M}. Next date: {listing.next_date or 'none'}. Purpose: {listing.purpose or 'none'}. "
                  f"Status: {listing.status or 'none'}. Orders: {len(listing.orders)}.")
            if listing.warning:
                print(listing.warning)
    except (SourceProblem, ValueError) as exc:
        print(f"Failed: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
