"""Test every FreeLLMAPI model and keep only working, not-paid ones enabled.

refresh   add each provider's new models that are not known to be paid
test [N]  one tiny chat request per model (N: only N models, spread over the list) -> _models_tests.csv
score     score each source (a platform, or a custom provider by its key label) from the test log into _models_sources.csv;
          a full `test` runs it itself
apply     disable paid, broken and disabled-source models, enable the working ones again, after a y/N question

The test and the free check are the same files as in OmniRouteService (model_test.py, free.py).
A full test also switches on the switched-off models that are not known to be paid, and switches them off again
afterwards; `apply` turns the working ones back on.
A pinned model gets no fallback, so a reply is that model's own. Failures can put a key on cooldown.
"""
import asyncio
import csv
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone

import free
import model_stats
import model_test
import sources

TEST_PATH = model_stats.CSV_PATH.with_name("_models_tests.csv")
SOURCES_PATH = model_stats.CSV_PATH.with_name("_models_sources.csv")
OFF = {"not_found", "invalid", "auth", "no_credit"}  # a server error or timeout can pass, so it stays on
RETRY_PATH = model_stats.CSV_PATH.with_name("_models_retry.csv")  # switched on only for the running test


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


def new_models(found: list[dict], stored: set[str] = frozenset()) -> list[str]:
    """Discovered ids worth adding: not on the server, and not priced as paid. No price means unknown, so kept."""
    return [m["id"] for m in found if not m.get("registered") and m["id"] not in stored
            and (m.get("isFree") or not m.get("priceNote"))]


def stored_non_chat(token: str) -> set[str]:
    """Custom embedding and media ids already on the server; discovery only marks chat models as registered."""
    # shortcut: matched by id, not by endpoint, because the lists do not name one. Adding again would
    # switch a model you turned off back on.
    families = model_stats.call("GET", "/api/embeddings", token)["families"]
    rows = [p for f in families for p in f["providers"]] + model_stats.call("GET", "/api/media", token)["models"]
    return {r["modelId"] for r in rows if r["platform"] == "custom"}


def register(token: str, key: dict, ids: list[str]) -> tuple[Counter, list[str]]:
    """Add `ids` under one key. Return the count added per type, and why the rest were not."""
    custom = key["platform"] == "custom"
    added, refused = Counter(), []
    for start in range(0, len(ids), 20):  # small calls: the server probes each embedding model
        reply = model_stats.call("POST", "/api/keys/custom" if custom else "/api/keys/discovered-models", token,
                                 {"keyId": key["id"], "models": ids[start:start + 20]}, timeout=600)
        if not custom:
            added["chat"] += reply.get("created", 0)
            refused += [f"{m}: a built-in provider only takes chat models" for m in reply.get("skippedNonChat", [])]
            continue
        added["chat"] += sum(m.get("created", True) for m in reply.get("models", []))
        added.update(m["modality"] for m in reply.get("media", []) if m.get("created", True))
        added["embedding"] += len(reply.get("embeddings", []))
        refused += [f"{m}: the server has no video support for custom providers" for m in reply.get("videoSkipped", [])]
        refused += [f"{e['model']}: {e['error']}" for e in reply.get("modelErrors", [])]
    return +added, refused


def refresh() -> None:
    """Ask every provider for its current list and register the new models of every type."""
    token = model_stats.login()
    try:
        model_stats.call("POST", "/api/premium/sync", token, {}, timeout=300)  # the built-in catalog
    except (OSError, RuntimeError, ValueError) as error:
        print(f"warning: catalog not synced ({error})")
    stored = stored_non_chat(token)
    total, refused, failed = Counter(), [], []
    for k in model_stats.call("GET", "/api/health", token)["keys"]:
        if not k["enabled"] or k["status"] == "invalid":
            continue
        custom = k["platform"] == "custom"
        name = k["label"] if custom else k["platform"]
        try:
            found = model_stats.call("POST", "/api/keys/custom/discover-models", token, {"keyId": k["id"]})
            ids = new_models(found["models"], stored if custom else frozenset())
            if not ids:
                continue
            added, why = register(token, k, ids)
            total += added
            refused += [f"{name} {line}" for line in why]
            if added:
                print(f"{name}: added {dict(added)}")
        except (OSError, RuntimeError, ValueError, KeyError) as error:
            # a built-in platform the catalog already covers has nothing to fetch
            if custom:
                failed.append(f"{name} ({str(error)[:80]})")
    for line in refused:
        print("not added:", line[:200])
    print(f"{sum(total.values())} new models added {dict(total)}, {len(refused)} not added"
          + (f"; could not list: {', '.join(failed)}" if failed else ""))


def paid_models(models: list[dict], lists: dict) -> set[int]:
    """Ids that a price list or the last test log shows as paid."""
    logged = set()
    if TEST_PATH.exists():
        with TEST_PATH.open(newline="", encoding="utf-8-sig") as file:
            logged = {r["id"] for r in csv.DictReader(file) if r.get("free") == "no"}
    return {m["id"] for m in models
            if request_name(m) in logged or lists.get(m.get("endpointScope"), {}).get(m["modelId"]) == "no"}


def switch(token: str, ids: list[int], on: bool) -> list[int]:
    """Set `enabled` on each model; return the ids that failed."""
    failed = []
    for model_id in ids:
        try:
            model_stats.call("PATCH", f"/api/models/{model_id}", token, {"enabled": on})
        except (OSError, RuntimeError) as error:
            failed.append(model_id)
            print(error)
    return failed


def restore() -> None:
    """Switch off what the test switched on. Also cleans up after a run that was closed half way."""
    if not RETRY_PATH.exists():
        return
    ids = [int(i) for i in RETRY_PATH.read_text(encoding="utf-8").split()]
    failed = switch(model_stats.login(), ids, False)
    if failed:
        RETRY_PATH.write_text("\n".join(map(str, failed)), encoding="utf-8")
        print(f"warning: {len(failed)} retried models are still on; the next test tries again")
    else:
        RETRY_PATH.unlink()


def score() -> None:
    with TEST_PATH.open(newline="", encoding="utf-8-sig") as file:
        results = list(csv.DictReader(file))
    token = model_stats.login()
    owner = {request_name(m): source_of(m) for m in model_stats.call("GET", "/api/models", token)}
    off_before = sources.disabled(source_state())
    # A model removed since the test says nothing. A switched-off model that failed its retry is old news,
    # unless its whole source is disabled and this is the source's recheck.
    results = [r for r in results if r["id"] in owner
               and (r["status"] == "ok" or not r.get("retried") or owner[r["id"]] in off_before)]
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


def test(limit: str = "", then_score: bool = True) -> None:
    restore()
    token = model_stats.login()
    models = model_stats.call("GET", "/api/models", token)
    # A name shared by two rows keeps the enabled one.
    by_name = {request_name(m): m for m in sorted(models, key=lambda m: m["enabled"])}
    skip = sources.not_due(source_state(), date.today())
    lists = free.price_lists(sorted({m["endpointScope"] for m in models if m.get("endpointScope")}))
    paid = paid_models(models, lists)
    # The server answers 404 "disabled" for a switched-off model, so a retry has to switch it on first.
    retry = [] if limit else [m["id"] for m in models
                              if not m["enabled"] and m["id"] not in paid and source_of(m) not in skip]
    retried = {n for n, m in by_name.items() if m["id"] in set(retry)}
    names = [n for n, m in by_name.items() if (m["enabled"] or n in retried) and source_of(m) not in skip]
    if skip:
        print(f"not testing {len(skip)} disabled sources until their monthly check")
    if limit:
        names = names[::max(1, len(names) // int(limit))][:int(limit)]
    key = model_stats.call("GET", "/api/settings/api-key", token)["apiKey"]
    print(f"testing {len(names)} models, this can take hours for the full list")
    group = lambda n: by_name[n].get("endpointScope") or by_name[n]["platform"]
    try:
        if retry:
            print(f"switching {len(retry)} switched-off models on for this test")
            RETRY_PATH.write_text("\n".join(map(str, retry)), encoding="utf-8")  # first, so a closed window is undone
            switch(token, retry, True)
        counts = asyncio.run(model_test.run(model_stats.URL, key, names, TEST_PATH, group=group))
    finally:
        restore()

    def mark(row: dict) -> str:
        row["retried"] = "1" if row["id"] in retried else ""
        return judge(row, by_name[row["id"]], lists)

    print(dict(counts), "\nfree:", free.annotate(TEST_PATH, mark), "|", TEST_PATH)
    if then_score and not limit:  # a trial run is too small to judge a source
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
        reason = "paid" if row.get("free") == "no" else row["status"]
        if model["enabled"] and (row.get("free") == "no" or row["status"] in OFF):
            changes.append((model, False, reason))
        elif not model["enabled"] and row["status"] == "ok" and row.get("free") != "no":
            changes.append((model, True, "working"))
    return changes


def apply(ask: bool = True) -> None:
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
    if not changes or ask and input(f"Apply {len(changes)} change(s)? [y/N] ").lower() != "y":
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
    found = [{"id": "a", "isFree": True, "priceNote": "free"}, {"id": "b"}, {"id": "c", "priceNote": "$1/M"},
             {"id": "d", "registered": True}]
    assert new_models(found) == ["a", "b"] and new_models(found, {"a"}) == ["b"]
    off = [(m["modelId"], on) for m, on, _ in plan([{"modelId": "x", "enabled": True, "platform": "bad"}], [], {"bad"})]
    assert off == [("x", False)] and source_of({"platform": "custom", "keyLabel": "host"}) == "host"
    talk = [{"id": "talk", "status": "ok", "free": "yes", "tools": "no"}]
    assert [(m["modelId"], on) for m, on, _ in plan([{"modelId": "talk", "enabled": True, "platform": "p"}], talk)] == []  # it goes to the chats chain
    print("ok")


if __name__ == "__main__":
    commands = {"refresh": refresh, "test": test, "score": score, "apply": apply, "check": check}
    command = commands.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if command is None:
        sys.exit("usage: health.py refresh|test [N]|score|apply|check")
    try:
        command(*sys.argv[2:3])
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        sys.exit(str(error))
