# Rehearsal windows and commitments

An opening advertises a physical room on a civil date. Time is expressed in minutes from local midnight. Two intervals from the same room cannot overlap. A commitment uses the entire advertised window even if the desired activity finishes early.

Search snapshots store the room and opening revisions that were current at ranking. Holding a result requires its acoustic reading and active epoch to match. Confirming repeats the same checks. Releasing retains the acknowledgment and both operator events.

Unbound or stale acoustic reports create an explicit review item and can never enter the available choices. Closing an unconfirmed opening invalidates its holds. A confirmed rehearsal requires supervisor release before closure.

## Continuing the browse

`search` freezes two structures in the same transaction. `availability_choices` keeps the truncated first page that backs the original receipt. `browse_snapshots` stores every eligible free window in first-search ranking order, each at a fixed `position`, together with the opening revision, room revision and reading current at ranking. The response adds `total` (the full eligible count) and a signed `next_cursor` when more windows remain.

`browse-next` walks that frozen order and never recomputes it. Post `{"cursor": "<next_cursor>", "limit": n}`; the first page can also be reopened with `{"result": <id>}`. The cursor is an HMAC-signed `{result, position}` token minted with a per-database secret in `service_metadata`, so two devices presenting the same cursor always receive the same page, positions, receipt and next cursor. A tampered or foreign cursor is rejected.

Each window on a page is rendered against live state but keeps its frozen position:

- `status: "available"`, `bookable: true` — still open and matching the snapshot revisions and evidence.
- `status: "skipped"`, `bookable: false` with a `reason` — `claimed` (the counter's hold or confirmation won first), `blocked`/`disabled` (the opening or room changed), `unsuitable`, `evidence`, or `contract`.

A skipped window is never reinserted, even if it later becomes free or eligible again; the cursor only advances. Retrying the same cursor returns the same order, receipt and next cursor, while the skipped/available flags are recomputed on the spot. When the last position has been served the response sets `exhausted: true` with an empty window list and a null `next_cursor`; querying past the end reports the same.

`hold-page` reserves a window using the receipt printed on a continuation page (`result` plus the snapshot opening). It rechecks the frozen revisions, suitability, active contract and reading, then relies on the partial unique index on `commitments` so concurrent counter holds have exactly one winner; the loser is told the window was already claimed. The pre-existing `hold` command resolves through the same snapshot when one exists and still supports first-page receipts.

