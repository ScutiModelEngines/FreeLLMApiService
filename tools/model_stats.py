"""Bulk edit FreeLLMAPI model stats through a CSV: `pull`, edit the file, `push`.

`check` runs the offline self-check. Set FREELLMAPI_URL for another server.
"""
import csv
import getpass
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = os.environ.get("FREELLMAPI_URL", "http://scutiserver1.local:29652").rstrip("/")
CSV_PATH = Path(__file__).resolve().parent.parent / "_models.csv"

INFO = ["id", "platform", "modelId", "displayName"]
NUMBERS = ["intelligenceRank", "speedRank", "rpmLimit", "rpdLimit", "tpmLimit", "tpdLimit"]
LIMITS = set(NUMBERS[2:])  # an empty cell clears these; an empty rank is left alone
FLAGS = ["enabled"]
COLUMNS = INFO + ["sizeLabel"] + NUMBERS + FLAGS  # sizeLabel is "Capability tier" in the UI


def changes(row: dict, live: dict) -> dict:
    """Return the PATCH body for the cells of `row` that differ from `live`."""
    body = {}
    label = row["sizeLabel"].strip()
    if label != (live["sizeLabel"] or ""):
        body["sizeLabel"] = label
    for name in NUMBERS:
        text = row[name].strip()
        if not text and name not in LIMITS:
            continue
        value = int(text) if text else None
        if value != live[name]:
            body[name] = value
    for name in FLAGS:
        text = row[name].strip().lower()
        if text not in ("true", "false"):
            raise ValueError(f"{name} must be true or false, got {text!r}")
        if (text == "true") != live[name]:
            body[name] = text == "true"
    return body


def call(method: str, path: str, token: str = "", body: dict | None = None, timeout: int = 30):
    """Send one JSON request, waiting out the server's rate limit."""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(URL + path, data, headers, method=method)
    while True:
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            detail = error.read().decode()
            busy = re.search(r"requests per minute\. Retry in (\d+)", detail)  # the whole server is busy
            # Any other login 429 is a 15 minute lockout: report it, do not wait.
            if error.code != 429 or not (busy or token):
                raise RuntimeError(f"{method} {path}: {error.code} {detail}") from None
            wait = int(busy[1]) + 1 if busy else int(error.headers.get("Retry-After") or 5)
            print(f"server rate limit, waiting {wait}s")
            time.sleep(wait)


def dotenv(name: str) -> str:
    """Read one value from the service .env; the process environment wins."""
    if name in os.environ:
        return os.environ[name]
    try:
        for line in (CSV_PATH.parent / ".env").read_text(encoding="utf-8-sig").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip().strip("\"'")
    except OSError:
        pass
    return ""


def login() -> str:
    credentials = {"email": dotenv("DASHBOARD_EMAIL") or input("Dashboard email: "),
                   "password": dotenv("DASHBOARD_PASSWORD") or getpass.getpass("Password: ")}
    return call("POST", "/api/auth/login", body=credentials)["token"]


def pull(propose=lambda model: {}, extra: list[str] = []) -> None:
    """Write every model to the CSV; `propose` fills the `extra` columns."""
    models = call("GET", "/api/models", login())
    # utf-8-sig so Excel reads non-ASCII model names correctly.
    with CSV_PATH.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, COLUMNS + extra, extrasaction="ignore")
        writer.writeheader()
        for model in models:
            writer.writerow({**model, **propose(model), **{name: str(model[name]).lower() for name in FLAGS}})
    print(f"{len(models)} models written to {CSV_PATH}")


def push() -> None:
    with CSV_PATH.open(newline="", encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    token = login()
    live = {str(model["id"]): model for model in call("GET", "/api/models", token)}
    planned = []
    for row in rows:
        model = live.get(row["id"])
        if model is None:
            print(f"skip id {row['id']}: not on server")
        elif body := changes(row, model):
            planned.append((model, body))
    for model, body in planned:
        print(f"{model['platform']}/{model['modelId']}: {body}")
    if not planned or input(f"Apply {len(planned)} change(s)? [y/N] ").lower() != "y":
        print("Nothing changed.")
        return
    failed = 0
    for model, body in planned:
        try:
            call("PATCH", f"/api/models/{model['id']}", token, body)
        except RuntimeError as error:
            failed += 1
            print(error)
    print(f"Done: {len(planned) - failed} updated, {failed} failed.")


def check() -> None:
    live = {"sizeLabel": "Medium", "intelligenceRank": 77, "speedRank": 10, "rpmLimit": 30,
            "rpdLimit": None, "tpmLimit": None, "tpdLimit": None, "enabled": True}
    row = {"sizeLabel": "Medium", "intelligenceRank": "77", "speedRank": "", "rpmLimit": "30",
           "rpdLimit": "", "tpmLimit": "", "tpdLimit": "", "enabled": "TRUE"}
    assert changes(row, live) == {}
    row.update(speedRank="5", rpmLimit="", enabled="false", sizeLabel="Large")
    assert changes(row, live) == {"sizeLabel": "Large", "speedRank": 5, "rpmLimit": None, "enabled": False}
    print("ok")


if __name__ == "__main__":
    commands = {"pull": pull, "push": push, "check": check}
    command = commands.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if command is None:
        sys.exit("usage: model_stats.py pull|push|check")
    try:
        command()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
