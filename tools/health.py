"""Test every FreeLLMAPI model and keep only working, not-paid ones enabled.

test [N]  one tiny chat request per model (N: only N models, spread over the list) -> _models_tests.csv
score     score each source (a platform, or a custom provider by its key label) from the test log into _models_sources.csv;
          a full `test` runs it itself
apply     disable paid, broken, no-tool-call and disabled-source models, enable the working ones again, after a y/N question

The test and the free check are the same files as in OmniRouteService (model_test.py, free.py).
A pinned model gets no fallback, so a reply is that model's own. Failures can put a key on cooldown.
"""
import asyncio
import csv
import sys
import time
from datetime import date, datetime, timedelta, timezone

import free
import model_stats
import model_test
import sources

TEST_PATH = model_stats.CSV_PATH.with_name("_models_tests.csv")
SOURCES_PATH = model_stats.CSV_PATH.with_name("_models_sources.csv")
OFF = {"not_found", "invalid", "auth", "no_credit"}  # a server error or timeout can pass, so it stays on


def request_name(model: dict) -> str:
    return model.get("qualifiedModelId") or model["modelId"]


def source_of(model: dict) -> str:
    """A platform, or for a custom provider its key label (the gateway host)."""
    return model["keyLabel"] if model["platform"] == "custom" else model["platform"]


def source_state() -> list[dict]:
    if not SOURCES_PATH.exists():
        return []
    with SOURCES_PATH.open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def usage(token: str) -> dict[str, int]:
    """Successful requests per source in the last 7 days. Our tests send with Python-urllib, so they are left out."""
    since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # shortcut: reads the newest 5000 requests only; page through them if traffic grows past that.
    rows = model_stats.call("GET", "/api/analytics/requests?limit=5000", token)["rows"]
    counts: dict[str, int] = {}
    for r in rows:
        if r["status"] == "success" and r["createdAt"] >= since and not r["clientUserAgent"].startswith("Python-urllib"):
            name = r["keyLabel"] if r["platform"] == "custom" else r["platform"]
            counts[name] = counts.get(name, 0) + 1
    return counts


def score() -> None:
    with TEST_PATH.open(newline="", encoding="utf-8-sig") as file:
        results = list(csv.DictReader(file))
    token = model_stats.login()
    owner = {request_name(m): source_of(m) for m in model_stats.call("GET", "/api/models", token)}
    results = [r for r in results if r["id"] in owner]  # a model removed since the test says nothing
    try:
        uses = usage(token)
    except (OSError, RuntimeError, KeyError, TypeError) as error:
        print(f"warning: no usage data, scoring without the bonus ({error})")
        uses = {}
    before = source_state()
    after = sources.update(before, results, uses, of=lambda r: owner[r["id"]])
    with SOURCES_PATH.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, sources.FIELDS)
        writer.writeheader()
        writer.writerows(after)
    was_off, off = sources.disabled(before), sources.disabled(after)
    for r in after:
        if str(r["warnings"]) != "0" and r["source"] not in off:
            print(f"warning: {r['source']} scored {r['score']}")
    print("newly disabled:", sorted(off - was_off) or "none", "| enabled again:", sorted(was_off - off) or "none")
    print(f"{len(off)} of {len(after)} sources disabled | {SOURCES_PATH}")


def judge(row: dict, model: dict, lists: dict) -> str:
    base = model.get("endpointScope")
    return free.verdict(model["modelId"] + " " + (model["displayName"] or ""), row["status"],
                        lists.get(base, {}).get(model["modelId"], ""), curated=base is None)


def test(limit: str = "") -> None:
    token = model_stats.login()
    models = model_stats.call("GET", "/api/models", token)
    by_name = {request_name(m): m for m in models}
    skip = sources.not_due(source_state(), date.today())
    # The server answers 404 "disabled" for a switched-off model: testing one only counts against its source.
    names = [n for n, m in by_name.items() if m["enabled"] and source_of(m) not in skip]
    if skip:
        print(f"not testing {len(skip)} disabled sources until their monthly check")
    if limit:
        names = names[::max(1, len(names) // int(limit))][:int(limit)]
    key = model_stats.call("GET", "/api/settings/api-key", token)["apiKey"]
    print(f"testing {len(names)} models, this can take hours for the full list")
    group = lambda n: by_name[n].get("endpointScope") or by_name[n]["platform"]
    counts = asyncio.run(model_test.run(model_stats.URL, key, names, TEST_PATH, group=group))
    lists = free.price_lists(sorted({m["endpointScope"] for m in models if m.get("endpointScope")}))
    print(dict(counts), "\nfree:", free.annotate(TEST_PATH, lambda r: judge(r, by_name[r["id"]], lists)), "|", TEST_PATH)
    if not limit:  # a trial run is too small to judge a source
        score()


def plan(models: list[dict], results: list[dict], off: set[str] = frozenset()) -> list[tuple[dict, bool, str]]:
    """(model, new enabled value, reason) for each model that should change. Untested ones stay."""
    tested = {r["id"]: r for r in results}
    changes = []
    for model in models:
        row = tested.get(request_name(model))
        if source_of(model) in off:  # a disabled source stays off, tested or not
            if model["enabled"]:
                changes.append((model, False, "disabled source"))
            continue
        if row is None:
            continue
        reason = "paid" if row.get("free") == "no" else "no tool calls" if row.get("tools") == "no" else row["status"]
        # No combo here can be chat-only, so a model that does not call tools is switched off.
        if model["enabled"] and (row.get("free") == "no" or row.get("tools") == "no" or row["status"] in OFF):
            changes.append((model, False, reason))
        elif not model["enabled"] and row["status"] == "ok" and row.get("free") != "no" and row.get("tools") != "no":
            changes.append((model, True, "working"))
    return changes


def apply() -> None:
    with TEST_PATH.open(newline="", encoding="utf-8-sig") as file:
        results = list(csv.DictReader(file))
    token = model_stats.login()
    models = model_stats.call("GET", "/api/models", token)
    changes = plan(models, results, sources.disabled(source_state()))
    summary: dict[str, int] = {}
    for _, on, reason in changes:
        label = f"{'enable' if on else 'disable'} ({reason})"
        summary[label] = summary.get(label, 0) + 1
    print(summary)
    if not changes or input(f"Apply {len(changes)} change(s)? [y/N] ").lower() != "y":
        print("Nothing changed.")
        return
    backup = model_stats.CSV_PATH.with_name(f"_models.before_apply_{time.strftime('%Y%m%d_%H%M%S')}.csv")
    with backup.open("w", newline="", encoding="utf-8-sig") as file:  # restore: copy to _models.csv, then push
        writer = csv.DictWriter(file, model_stats.COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({**m, "enabled": str(m["enabled"]).lower()} for m in models)
    failed = 0
    for model, on, _ in changes:
        try:
            model_stats.call("PATCH", f"/api/models/{model['id']}", token, {"enabled": on})
        except RuntimeError as error:
            failed += 1
            print(error)
    print(f"Done: {len(changes) - failed} updated, {failed} failed. Backup: {backup}")


def check() -> None:
    free.check()
    models = [{"modelId": m, "enabled": e} for m, e in [("paid", True), ("busy", True), ("gone", True), ("back", False)]]
    models = [{**m, "platform": "p", "keyLabel": ""} for m in models]
    rows = [{"id": "paid", "status": "ok", "free": "no"}, {"id": "busy", "status": "rate_limit", "free": "yes"},
            {"id": "gone", "status": "not_found", "free": "unknown"}, {"id": "back", "status": "ok", "free": "likely"}]
    assert [(m["modelId"], on) for m, on, _ in plan(models, rows)] == [("paid", False), ("gone", False), ("back", True)]
    off = [(m["modelId"], on) for m, on, _ in plan([{"modelId": "x", "enabled": True, "platform": "bad"}], [], {"bad"})]
    assert off == [("x", False)] and source_of({"platform": "custom", "keyLabel": "host"}) == "host"
    talk = [{"id": "talk", "status": "ok", "free": "yes", "tools": "no"}]
    assert [(m["modelId"], on) for m, on, _ in plan([{"modelId": "talk", "enabled": True, "platform": "p"}], talk)] == [("talk", False)]
    print("ok")


if __name__ == "__main__":
    commands = {"test": test, "score": score, "apply": apply, "check": check}
    command = commands.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if command is None:
        sys.exit("usage: health.py test [N]|score|apply|check")
    try:
        command(*sys.argv[2:3])
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        sys.exit(str(error))
