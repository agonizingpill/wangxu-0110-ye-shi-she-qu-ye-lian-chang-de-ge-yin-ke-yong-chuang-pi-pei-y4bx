# JSON transport

A client posts a JSON object with `role` and `password` to `/session`. Send the returned token as `Authorization: Bearer <token>`. `GET /commands` lists operations permitted for this role. `POST /commands/{operation}` accepts a JSON object. All successful responses contain JSON.

Supply an `Idempotency-Key` for a mutation that may be retried. The same operation, role and body return the stored result. Reusing the key with a different body returns 409. An operation that fails rolls back its mutation and its reply record.

Read commands that reflect live state — including `browse-next`, `search` and the book queries — bypass reply replay so a retried cursor always recomputes availability against the current counter instead of returning a stale cached page. `browse-next` is itself idempotent: the signed cursor pins the result and position, so retries and parallel devices get the same page, receipt and next cursor while skipped/available flags are refreshed. Use `hold-page` with an `Idempotency-Key` when reserving a window from a continuation receipt.

`GET /health` checks the database connection without requiring a session. Request bodies are limited to 256 KiB. Keep session responses out of logs.
