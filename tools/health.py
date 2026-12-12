"""Test every FreeLLMAPI model and keep only working, not-paid ones enabled.

test [N]  one tiny chat request per model (N: only N models, spread over the list) -> _models_tests.csv
apply     disable paid, broken and no-tool-call models, enable the working ones again, after a y/N question

The test and the free check are the same files as in OmniRouteService (model_test.py, free.py).
A pinned model gets no fallback, so a reply is that model's own. Failures can put a key on cooldown.
"""
import asyncio
import csv
import sys
import time

import free
import model_stats
import model_test

TEST_PATH = model_stats.CSV_PATH.with_name("_models_tests.csv")
OFF = {"not_found", "invalid", "auth", "no_credit"}  # a server error or timeout can pass, so it stays on


def request_name(model: dict) -> str:
    return model.get("qualifiedModelId") or model["modelId"]


def judge(row: dict, model: dict, lists: dict) -> str:
    base = model.get("endpointScope")
    return free.verdict(model["modelId"] + " " + (model["displayName"] or ""), row["status"],
                        lists.get(base, {}).get(model["modelId"], ""), curated=base is None)


def test(limit: str = "") -> None:
    token = model_stats.login()
    models = model_stats.call("GET", "/api/models", token)
    by_name = {request_name(m): m for m in models}
    names = list(by_name)
    if limit:
        names = names[::max(1, len(names) // int(limit))][:int(limit)]
    key = model_stats.call("GET", "/api/settings/api-key", token)["apiKey"]
    print(f"testing {len(names)} models, this can take hours for the full list")
    group = lambda n: by_name[n].get("endpointScope") or by_name[n]["platform"]
    counts = asyncio.run(model_test.run(model_stats.URL, key, names, TEST_PATH, group=group))
    lists = free.price_lists(sorted({m["endpointScope"] for m in models if m.get("endpointScope")}))
    print(dict(counts), "\nfree:", free.annotate(TEST_PATH, lambda r: judge(r, by_name[r["id"]], lists)), "|", TEST_PATH)


def plan(models: list[dict], results: list[dict]) -> list[tuple[dict, bool, str]]:
    """(model, new enabled value, reason) for each model that should change. Untested ones stay."""
    tested = {r["id"]: r for r in results}
    changes = []
    for model in models:
        row = tested.get(request_name(model))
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
    changes = plan(models, results)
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
    rows = [{"id": "paid", "status": "ok", "free": "no"}, {"id": "busy", "status": "rate_limit", "free": "yes"},
            {"id": "gone", "status": "not_found", "free": "unknown"}, {"id": "back", "status": "ok", "free": "likely"}]
    assert [(m["modelId"], on) for m, on, _ in plan(models, rows)] == [("paid", False), ("gone", False), ("back", True)]
    talk = [{"id": "talk", "status": "ok", "free": "yes", "tools": "no"}]
    assert [(m["modelId"], on) for m, on, _ in plan([{"modelId": "talk", "enabled": True}], talk)] == [("talk", False)]
    print("ok")


if __name__ == "__main__":
    commands = {"test": test, "apply": apply, "check": check}
    command = commands.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if command is None:
        sys.exit("usage: health.py test [N]|apply|check")
    try:
        command(*sys.argv[2:3])
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        sys.exit(str(error))
