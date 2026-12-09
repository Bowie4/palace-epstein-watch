# palace-epstein-watch

Checks the Austrian Parliament's tour calendar every ~2 minutes for free seats (2+) on the
Palais Epstein tours of 19.12.2026 and the Parliament Photo Tours of 18.12 and 19.12.2026, and sends a push via ntfy (topic in the workflow env, or the `NTFY_TOPIC` secret if set).
Runs as a self-continuing loop (each run ~5.5 h, then dispatches the next; a 15-min cron restarts it if the chain breaks). Daily "alive" push at 9:xx CET. Disables itself after 19.12.2026 15:15.

Manual run: Actions → "Parlament Wien 18-19.12 (Epstein + Photo Tour)" → Run workflow (mode: loop | test | check | heartbeat).
