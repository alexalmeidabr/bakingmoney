# Move BakingMoney and its MCP tunnel to another Windows PC

1. On the old PC, update BakingMoney to this version. In Backup, select **Include .env**, then export a fresh ZIP. The ZIP contains the database, `.env`, and the MCP tunnel identity if the tunnel is configured. Treat it as a secret because `.env` may contain API keys.
2. Copy `tunnel-client.exe` from `Documents\tunnel-client` on the old PC to `Documents\tunnel-client` on the new PC. This is a one-time executable transfer; the app backup does not include programs. Keep the old tunnel stopped while testing the new one.
3. On the new PC, clone BakingMoney, create `venv`, and install `requirements.txt`. Start the app with `venv\Scripts\python.exe web_server.py` and use Backup → Restore, selecting **Restore .env**. You need the running app to reach Restore.
4. Stop the app and run `venv\Scripts\python.exe start.py` from the new checkout. The launcher creates `bakingmoney-tunnel.yaml` beside `start.py` with paths for that PC and starts the app and tunnel. The tunnel ID comes from the ZIP; the control-plane key comes from restored `.env`.

If the backup predates this change and lacks `mcp-tunnel.json`, export again from the old PC after updating. If `start.py` reports that the tunnel client is missing, place `tunnel-client.exe` at the path it prints and retry. If your new Windows username or Documents location differs, place the executable under that user's `Documents\tunnel-client` folder.

Backups exported with the managed evaluation archive feature also include `bakingmoney.operations.db` and `Evaluations/`. Older packages omit these; restore displays a warning. Import saved ChatGPT reports/checkpoints using [evaluation-archive.md](evaluation-archive.md) before relying on app backups to protect them. Restored unfinished reviews require explicit reconciliation; no work resumes automatically.
