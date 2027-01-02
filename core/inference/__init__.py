"""Everything about models: which one answers (`router`, `resolve`, `chain`), what providers offer
(`modelcache`, `rows`), request size (`window`, `daemon`) and calling one (`model`, `probe`, `embeddings`).

Does not run a loop: a loop calls in here, never the other way."""

__all__ = [
    "attempt", "autos", "capability", "chain", "chosen", "cold", "cut", "daemon", "embeddings", "enrolment", "listing", "model", "modelcache", "ollama_reach",
    "probe", "proxy_refusal", "refusal", "router", "resolve", "routewords", "rows", "taskmodel", "toolsummary", "unanswered", "window",
]
