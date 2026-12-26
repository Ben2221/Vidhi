"""Minimal Prometheus metrics, no dependency.

Labels are route templates, methods and status codes only: never tenant ids, user ids, paths
with identifiers, or anything from a document. Counters are per process; Prometheus sums them
across instances.
"""

from __future__ import annotations

import threading
from collections import defaultdict

_lock = threading.Lock()
_REGISTRY: list[_Metric] = []


def _fmt_labels(names: tuple[str, ...], values: tuple[str, ...], extra: str = "") -> str:
    parts = [f'{n}="{_esc(v)}"' for n, v in zip(names, values)]
    if extra:
        parts.append(extra)
    return "{" + ",".join(parts) + "}" if parts else ""


def _esc(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class _Metric:
    kind = ""

    def __init__(self, name: str, help_: str, labels: tuple[str, ...] = ()):
        self.name, self.help, self.labels = name, help_, labels
        _REGISTRY.append(self)

    def header(self) -> list[str]:
        return [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} {self.kind}"]


class Counter(_Metric):
    kind = "counter"

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._v: dict[tuple[str, ...], float] = defaultdict(float)

    def inc(self, *labels: str, by: float = 1.0) -> None:
        with _lock:
            self._v[tuple(labels)] += by

    def render(self) -> list[str]:
        with _lock:
            items = sorted(self._v.items())
        return self.header() + [f"{self.name}{_fmt_labels(self.labels, k)} {v:g}" for k, v in items]

    def reset(self) -> None:
        with _lock:
            self._v.clear()


class Histogram(_Metric):
    kind = "histogram"
    BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60)

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._b: dict[tuple[str, ...], list[int]] = {}
        self._sum: dict[tuple[str, ...], float] = defaultdict(float)
        self._count: dict[tuple[str, ...], int] = defaultdict(int)

    def observe(self, value: float, *labels: str) -> None:
        k = tuple(labels)
        with _lock:
            b = self._b.setdefault(k, [0] * len(self.BUCKETS))
            for i, le in enumerate(self.BUCKETS):
                if value <= le:
                    b[i] += 1
            self._sum[k] += value
            self._count[k] += 1

    def render(self) -> list[str]:
        out = self.header()
        with _lock:
            for k in sorted(self._b):
                for le, n in zip(self.BUCKETS, self._b[k]):
                    le_label = f'le="{le:g}"'
                    out.append(f"{self.name}_bucket{_fmt_labels(self.labels, k, le_label)} {n}")
                inf_label = 'le="+Inf"'
                out.append(f"{self.name}_bucket{_fmt_labels(self.labels, k, inf_label)} {self._count[k]}")
                out.append(f"{self.name}_sum{_fmt_labels(self.labels, k)} {self._sum[k]:.6f}")
                out.append(f"{self.name}_count{_fmt_labels(self.labels, k)} {self._count[k]}")
        return out

    def reset(self) -> None:
        with _lock:
            self._b.clear()
            self._sum.clear()
            self._count.clear()


def gauge_lines(name: str, help_: str, values: dict[tuple[tuple[str, str], ...], float]) -> list[str]:
    """Gauges computed at scrape time (e.g. from the database)."""
    out = [f"# HELP {name} {help_}", f"# TYPE {name} gauge"]
    for labels, v in sorted(values.items()):
        lbl = "{" + ",".join(f'{n}="{_esc(x)}"' for n, x in labels) + "}" if labels else ""
        out.append(f"{name}{lbl} {v:g}")
    return out


http_requests = Counter("vidhi_http_requests_total", "HTTP requests by route template and status.", ("method", "route", "status"))
http_latency = Histogram("vidhi_http_request_duration_seconds", "HTTP request latency.", ("method", "route"))
logins = Counter("vidhi_logins_total", "Sign-in attempts by outcome.", ("outcome",))
ratelimit_errors = Counter("vidhi_ratelimit_backend_errors_total", "Rate-limit backend failures (throttling failed open).")
mail_errors = Counter("vidhi_mail_errors_total", "E-mails that could not be sent.")
malware_detections = Counter("vidhi_malware_detections_total", "Uploads quarantined by the malware scanner.")
scanner_errors = Counter("vidhi_malware_scanner_errors_total", "Scans that got no verdict (scanner down or over its limit).")
jobs = Counter("vidhi_jobs_total", "Background jobs finished, by kind and outcome.", ("kind", "outcome"))
ai_calls = Histogram("vidhi_ai_call_duration_seconds", "Model calls by workflow and outcome.", ("workflow", "outcome"))
ai_requests = Counter("vidhi_ai_runs_total", "Recorded AI workflow runs by workflow and provider.", ("workflow", "provider"))


def render(extra: list[str] | None = None) -> str:
    lines: list[str] = []
    for m in _REGISTRY:
        lines += m.render()
    lines += extra or []
    return "\n".join(lines) + "\n"


def reset_all() -> None:
    for m in _REGISTRY:
        m.reset()
