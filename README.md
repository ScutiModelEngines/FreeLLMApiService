# FreeLLMApiService

FreeLLMAPI is an MIT-licensed, self-hosted router that puts free LLM provider tiers behind one OpenAI-compatible `/v1` endpoint. The dashboard and API share LAN port `29652`, served by a small nginx (`freellmapi_proxy`) in front of the app. It lets ServiceHub frame the dashboard by adding the hub origin to the CSP `frame-ancestors`; set `SERVICE_FRAME_ANCESTORS` in `.env` (default `http://scutiserver1.local:29880`, space separated). [Upstream FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi)

## Bulk edit model stats

Run `run.bat` and choose **2** to pull every model into `_models.csv`. Edit the file in Excel (`sizeLabel` is the dashboard's **Capability tier**, an empty limit cell means no limit). The script logs in with `DASHBOARD_EMAIL` and `DASHBOARD_PASSWORD` from `.env` and asks only if they are missing. Choose **3** to review the changes and push them. Keep a copy of the pulled file if you want to undo.

## Test models and find the free ones

Run `run.bat` and choose **4** to send one tiny request to each enabled model (the server refuses disabled ones, so turn one back on with choice **3** to test it again); `_models_tests.csv` gets its status and a `free` column: `yes` (the provider publishes a price of zero), `likely` (a built-in free-tier platform, or "free" in the name), `no` (it has a price, or was refused for lack of credit) or `unknown` (the provider publishes no price). Choose **5** to disable models that did not call the test tool (FreeLLMAPI has no chat-only combo), `no`, `not_found`, `invalid`, `auth` and `no_credit` models; it shows the counts, asks first and saves a backup CSV. The test uses provider quota and takes hours. `tools/model_test.py` and `tools/free.py` are the same files as in OmniRouteService.

## Source reliability

A source is a built-in platform, or for a custom provider its key label (the gateway host). Each full test (choice **4**) scores every source into `_models_sources.csv`: the percent of its models that answered (`rate_limit` and cooldown replies do not count), plus up to 10 points for use in the last 7 days (requests that did not come from the test script). A score under 20 is a failing week and gives a warning. Two failing weeks in a row disable the source: choice **5** then switches all its models off, so turn some back on to test the source again. Choice **6** scores the last test log again; scoring the same log twice changes nothing. `tools/sources.py` is the same file as in OmniRouteService; the limits are at its top.

## Deploy

From Windows, run `run.bat` and choose **1 Deploy**, or run `run.bat deploy`. This copies the folder to `lex@scutiserver1.local:/media/ZimaOS-HD/Apps/ModelEngines/` for manual startup on the server.

## First run on the server

1. Open `/media/ZimaOS-HD/Apps/ModelEngines/FreeLLMApiService` on the server. Copy `.env.example` to `.env`, restrict permissions with `chmod 600 .env`, and replace `ENCRYPTION_KEY` with the 64-character hex output of `openssl rand -hex 32`.
2. Run `docker compose up -d`.
3. Open [http://scutiserver1.local:29652](http://scutiserver1.local:29652) on your trusted LAN. Use `docker compose logs freellmapi` to find the one-time setup code when prompted, then create the first dashboard account and add your provider keys under **Keys**. [Upstream install guide](https://github.com/tashfeenahmed/freellmapi/blob/main/docs/en/install/01-install.md#docker-compose)

Back up `data/`, which holds SQLite and the encrypted provider keys. Keep a secure backup of `ENCRYPTION_KEY` separately so those keys can be decrypted after a restore.

Upstream recommends FreeLLMAPI for personal experimentation only. Pooling free accounts may violate some providers' terms of service. [Upstream disclaimer](https://github.com/tashfeenahmed/freellmapi#disclaimer)
