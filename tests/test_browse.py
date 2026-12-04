from concurrent.futures import ThreadPoolExecutor

from runtime.errors import BusinessError
from domain import browse
from tests.helpers import RehearsalCase


class BrowseContinuationTests(RehearsalCase):
    """续看：固定快照、游标翻页、并发跳过、回执预留与幂等重试。"""

    def publish_more(self):
        for code, room, starts, ends in (
            ("WIN-S2", "ROOM-SOUTH", 600, 660),
            ("WIN-S3", "ROOM-SOUTH", 680, 740),
            ("WIN-E2", "ROOM-EAST", 600, 680),
        ):
            self.call("publish-opening", {"code": code, "room": room, "day": "2026-12-18",
                                          "starts": starts, "ends": ends})

    def wide_need(self, **updates):
        base = {"day": "2026-12-18", "starts": 0, "ends": 1440, "group_size": 6,
                "minimum_duration": 30, "district": "South", "limit": 2}
        return {**base, **updates}

    def walk(self, first, page_limit=2):
        order = [entry["opening"] for entry in first["choices"]]
        pages, cursor = [], first["next_cursor"]
        last = None
        while cursor:
            page = self.call("browse-next", {"cursor": cursor, "limit": page_limit})
            pages.append(page)
            order.extend(entry["opening"] for entry in page["windows"])
            cursor = page["next_cursor"]
            last = page
        return order, pages, last

    def test_snapshot_freezes_every_eligible_window_beyond_first_page(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        self.assertEqual(first["total"], 5)
        self.assertEqual(len(first["choices"]), 2)
        self.assertIsNotNone(first["next_cursor"])
        order, pages, last = self.walk(first)
        # First-search ranking order is preserved across every continuation page.
        self.assertEqual(order, ["WIN-SOUTH", "WIN-S2", "WIN-S3", "WIN-EAST", "WIN-E2"])
        self.assertTrue(all(page["receipt"]["result"] == first["result"] for page in pages))
        self.assertTrue(last["exhausted"])
        self.assertIsNone(last["next_cursor"])

    def test_same_cursor_on_two_devices_returns_the_same_page(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        cursor = first["next_cursor"]
        page_a = self.call("browse-next", {"cursor": cursor, "limit": 2})
        page_b = self.call("browse-next", {"cursor": cursor, "limit": 2})
        self.assertEqual(
            [w["opening"] for w in page_a["windows"]],
            [w["opening"] for w in page_b["windows"]],
        )
        self.assertEqual(page_a["next_cursor"], page_b["next_cursor"])
        self.assertEqual(page_a["receipt"], page_b["receipt"])

    def test_concurrent_claim_skips_window_without_changing_order_or_cursor(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        cursor = first["next_cursor"]
        page = self.call("browse-next", {"cursor": cursor, "limit": 2})
        target = page["windows"][0]["opening"]
        # The counter claims it first.
        self.call("hold", {"reference": "HOLD-COUNTER", "opening": target,
                           "result": first["result"], "group_name": "Rival band"})
        retry = self.call("browse-next", {"cursor": cursor, "limit": 2})
        self.assertEqual(
            [w["opening"] for w in retry["windows"]],
            [w["opening"] for w in page["windows"]],
        )
        self.assertEqual(retry["next_cursor"], page["next_cursor"])
        self.assertEqual(retry["receipt"], page["receipt"])
        marked = retry["windows"][0]
        self.assertEqual(marked["opening"], target)
        self.assertFalse(marked["bookable"])
        self.assertEqual(marked["status"], "skipped")
        self.assertEqual(marked["reason"], "claimed")
        # Other entries on the same page remain bookable.
        self.assertTrue(any(w["bookable"] for w in retry["windows"]))

    def test_skipped_window_is_not_reinserted_when_it_becomes_free_again(self):
        self.publish_more()
        first = self.call("search", self.wide_need(limit=1), "viewer")
        self.call("interrupt-opening", {"opening": "WIN-SOUTH", "revision": 1,
                                        "blocked": True, "detail": "Power trip"})
        # A fresh continuation starting at position zero keeps WIN-SOUTH frozen in place.
        from runtime import storage
        with storage.transaction(self.db) as conn:
            token = browse.issue_token(conn, first["result"], 0)
        page = self.call("browse-next", {"cursor": token, "limit": 3})
        self.assertEqual(page["windows"][0]["opening"], "WIN-SOUTH")
        self.assertEqual(page["windows"][0]["reason"], "blocked")
        # Reopen the window: it is free again, but the snapshot never reinserts it.
        self.call("interrupt-opening", {"opening": "WIN-SOUTH", "revision": 2,
                                        "blocked": False, "detail": "Restored"})
        again = self.call("browse-next", {"cursor": token, "limit": 3})
        head = again["windows"][0]
        self.assertEqual(head["opening"], "WIN-SOUTH")
        self.assertEqual(head["position"], 0)
        self.assertFalse(head["bookable"])

    def test_page_receipt_reserves_a_window_and_conflicts_are_marked(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        page = self.call("browse-next", {"cursor": first["next_cursor"], "limit": 2})
        available = next(w for w in page["windows"] if w["bookable"])
        held = self.call("hold-page", {"reference": "HOLD-PAGE", "opening": available["opening"],
                                       "result": page["receipt"]["result"],
                                       "group_name": "Page ensemble"})
        self.assertEqual(held["state"], "held")
        self.assertEqual(held["opening"], available["opening"])
        # A second reservation on the same receipt window loses the race on the spot.
        with self.assertRaisesRegex(BusinessError, "already been claimed"):
            self.call("hold-page", {"reference": "HOLD-LATE", "opening": available["opening"],
                                    "result": page["receipt"]["result"],
                                    "group_name": "Late ensemble"})

    def test_parallel_holds_on_one_receipt_window_have_a_single_winner(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        page = self.call("browse-next", {"cursor": first["next_cursor"], "limit": 2})
        opening = page["windows"][0]["opening"]
        body = {"opening": opening, "result": first["result"], "group_name": "Race band"}

        def attempt(reference):
            try:
                self.call("hold-page", {**body, "reference": reference})
            except BusinessError as error:
                return str(error)
            return "held"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(attempt, ("HOLD-ONE", "HOLD-TWO")))
        self.assertEqual(outcomes.count("held"), 1)
        self.assertTrue(any("already been claimed" in value for value in outcomes))

    def test_retry_does_not_reissue_a_page(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        cursor = first["next_cursor"]
        one = self.call("browse-next", {"cursor": cursor, "limit": 2})
        two = self.call("browse-next", {"cursor": cursor, "limit": 2})
        self.assertEqual(one["position"], two["position"])
        self.assertEqual(one["next_cursor"], two["next_cursor"])
        self.assertEqual(
            [(w["opening"], w["position"]) for w in one["windows"]],
            [(w["opening"], w["position"]) for w in two["windows"]],
        )

    def test_walking_past_the_end_reports_exhausted(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        order, _pages, last = self.walk(first)
        self.assertEqual(len(order), first["total"])
        from runtime import storage
        with storage.transaction(self.db) as conn:
            end_token = browse.issue_token(conn, first["result"], last["total"])
        done = self.call("browse-next", {"cursor": end_token, "limit": 2})
        self.assertTrue(done["exhausted"])
        self.assertEqual(done["windows"], [])
        self.assertIsNone(done["next_cursor"])

    def test_tampered_or_foreign_cursor_is_rejected(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        cursor = first["next_cursor"]
        head, _, signature = cursor.partition(".")
        flipped = signature[:-1] + ("0" if signature[-1] != "0" else "1")
        with self.assertRaisesRegex(BusinessError, "not valid"):
            self.call("browse-next", {"cursor": f"{head}.{flipped}", "limit": 2})
        with self.assertRaisesRegex(BusinessError, "malformed"):
            self.call("browse-next", {"cursor": "not-a-cursor", "limit": 2})

    def test_contract_change_marks_snapshot_entries_unbookable(self):
        self.publish_more()
        first = self.call("search", self.wide_need(), "viewer")
        self.change_contract()
        from runtime import storage
        with storage.transaction(self.db) as conn:
            token = browse.issue_token(conn, first["result"], 0)
        page = self.call("browse-next", {"cursor": token, "limit": 5})
        self.assertTrue(page["windows"])
        self.assertTrue(all(w["reason"] == "contract" and not w["bookable"] for w in page["windows"]))
        with self.assertRaisesRegex(BusinessError, "Feature contract changed"):
            self.call("hold-page", {"reference": "HOLD-STALE", "opening": page["windows"][0]["opening"],
                                    "result": first["result"], "group_name": "Stale band"})

    def test_hold_from_legacy_first_page_still_validates_through_snapshot(self):
        first = self.search()
        held = self.call("hold", {"reference": "HOLD-LEGACY", "opening": "WIN-SOUTH",
                                  "result": first["result"], "group_name": "Legacy band"})
        self.assertEqual(held["opening"], "WIN-SOUTH")
        self.assertEqual(held["state"], "held")
