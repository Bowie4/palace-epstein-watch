# palace-epstein-watch

Checks the Austrian Parliament's tour calendar every ~10 minutes for free seats (2+) on the
Palais Epstein tours of 19.12.2026 and sends a push via ntfy (topic in the workflow env, or the `NTFY_TOPIC` secret if set).
Daily "alive" push at 09:03 CET. Disables itself after 19.12.2026 12:30.

Manual run: Actions → "Palais Epstein 19.12" → Run workflow (mode: test | check | heartbeat).
