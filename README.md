# FreeLLMApiService

FreeLLMAPI is an MIT-licensed, self-hosted router that puts free LLM provider tiers behind one OpenAI-compatible `/v1` endpoint. The dashboard and API share LAN port `29652`, served by a small nginx (`freellmapi_proxy`) in front of the app. It lets ServiceHub frame the dashboard by adding the hub origin to the CSP `frame-ancestors`; set `SERVICE_FRAME_ANCESTORS` in `.env` (default `http://scutiserver1.local:29880`, space separated). [Upstream FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi)

## Weekly benchmark and adjustments

Run `run.bat` and choose **2** (or `run.bat weekly`). It asks every provider for its current list and adds the new models of every type that are not known to be paid (it prints any the server refuses, such as video models on a custom provider), pulls every model into `_models.csv`, then sends one tiny request to each model. Switched-off models that are not known to be paid are switched on for the test and off again after it, so this takes much longer than testing only the enabled ones; a model with no published price is included, and could charge a key that has credit. It then asks two questions:

1. **Apply the results?** Yes disables `no`, `not_found`, `invalid`, `auth`, `no_credit` and disabled-source models, enables working ones (a backup CSV is saved), and pushes the chat combos. No leaves the server as it is.
2. **Score the sources?** Yes updates `_models_sources.csv` from this test.

A combo is a fallback chain, called as `auto:<name>`: `light`, `standard`, `heavy`, `extreme`, and `chats` for models that do not call tools. The tier comes from a score of the model's name (same limits as OmniRouteService). A model joins a chain only after it passed the test and is not paid. One already in a chain stays unless it is dead (`not_found`, `invalid`, `auth`, `no_credit`), paid, switched off or from a disabled source, so a rate limit or timeout does not remove it. Order is smartest first, then fastest. `default` is never pushed to. New chains use Manual order; existing chains keep their strategy, and only Manual order follows the pushed order. The script logs in with `DASHBOARD_EMAIL` and `DASHBOARD_PASSWORD` from `.env` and asks only if they are missing.

`_models_tests.csv` gets each model's status, whether it called the test tool, and a `free` column: `yes` (the provider publishes a price of zero), `likely` (a built-in free-tier platform, or "free" in the name), `no` (it has a price, or was refused for lack of credit) or `unknown`. The test uses provider quota and takes hours. `tools/model_test.py`, `tools/free.py` and `tools/tiers.py` are the same files as in OmniRouteService.

To edit combos or model stats by hand: `uv run --no-project tools\combos.py pull`, edit the `combo` column (or `sizeLabel`, limits, `enabled`) in `_models.csv`, then `uv run --no-project tools\combos.py push`. The next weekly run rewrites the file.

## Source reliability

A source is a built-in platform, or for a custom provider its key label (the gateway host). Answering yes to the score question scores every source into `_models_sources.csv`: the percent of its models that answered (`rate_limit` and cooldown replies do not count), plus up to 10 points for use in the last 7 days (requests that did not come from the test script). A score under 20 is a failing week and gives a warning. Two failing weeks in a row disable the source: the next weekly run then switches all its models off, so turn some back on to test the source again. `uv run --no-project tools\health.py score` scores the last test log again; scoring the same log twice changes nothing. `tools/sources.py` is the same file as in OmniRouteService; the limits are at its top.

## Deploy

From Windows, run `run.bat` and choose **1 Deploy**, or run `run.bat deploy`. This copies the folder to `lex@scutiserver1.local:/media/ZimaOS-HD/Apps/ModelEngines/` for manual startup on the server.

## First run on the server

1. Open `/media/ZimaOS-HD/Apps/ModelEngines/FreeLLMApiService` on the server. Copy `.env.example` to `.env`, restrict permissions with `chmod 600 .env`, and replace `ENCRYPTION_KEY` with the 64-character hex output of `openssl rand -hex 32`.
2. Run `docker compose up -d`.
3. Open [http://scutiserver1.local:29652](http://scutiserver1.local:29652) on your trusted LAN. Use `docker compose logs freellmapi` to find the one-time setup code when prompted, then create the first dashboard account and add your provider keys under **Keys**. [Upstream install guide](https://github.com/tashfeenahmed/freellmapi/blob/main/docs/en/install/01-install.md#docker-compose)

Back up `data/`, which holds SQLite and the encrypted provider keys. Keep a secure backup of `ENCRYPTION_KEY` separately so those keys can be decrypted after a restore.

Upstream recommends FreeLLMAPI for personal experimentation only. Pooling free accounts may violate some providers' terms of service. [Upstream disclaimer](https://github.com/tashfeenahmed/freellmapi#disclaimer)
