"""A discovery receipt supports exactly one selection — including concurrently.

Third independent audit, finding A: ``Execution.select`` verified the receipt and
only consumed it at the *end* of the selection.  The verification released the
ledger lock, the selection ran outside it, and ``mark_consumed`` came last.  Two
callers could therefore both observe a valid, unconsumed receipt and both produce
a selection from one discovery.

Reproduced against ``9536392`` before the fix with a probe that widened the
window (a 50 ms sleep patched into the discovery-level ``select``, eight threads
released from one barrier):

    run 1: 8 selections succeeded from 1 receipt
    run 2: 8 selections succeeded from 1 receipt
    run 3: 8 selections succeeded from 1 receipt

3/3 attempts.  The fix takes the claim *atomically* before any selection work
(``ReceiptLedger.claim`` re-checks and marks in a single critical section) and
releases it on failure.  The same probe now yields one success and seven
``RECEIPT_IN_USE`` refusals, 3/3.

These tests do not rely on timing to be correct: the barrier makes every thread
arrive at the door simultaneously, which is a *necessary* condition for the race,
and the outcome being asserted is a state invariant (one success, one consumption,
no leaked claim) rather than an ordering.
"""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from support import REPO_ROOT

import personal_setup.execution as execution_module
from personal_setup.errors import PersonalSetupError, ReceiptError
from personal_setup.policy import HostPolicy, ReceiptLedger, profile_permissions
from personal_setup.session import PersonalSetupSession


TASK = "Desenvolva uma campanha de anúncios para um produto digital."


def _session() -> PersonalSetupSession:
    """A session whose policy grants everything a selection needs."""
    authority = profile_permissions("operator")
    policy = HostPolicy(
        authority=authority,
        default_profile="default",
        allow_profiles=frozenset(["readonly", "default", "analyst", "builder", "operator"]),
        grantable=authority,
        label="concurrency-test",
    )
    return PersonalSetupSession(
        REPO_ROOT, journal_root=Path(tempfile.mkdtemp(prefix="ps-conc-")), policy=policy
    )


def _detail_code(exc: BaseException) -> str | None:
    details = getattr(exc, "details", None) or {}
    return details.get("detail_code")


# ---------------------------------------------------------------------------
# Ledger level: the claim is the atomic primitive
# ---------------------------------------------------------------------------


class TestClaimIsAtomic(unittest.TestCase):
    """``ReceiptLedger.claim`` is check-and-mark in one critical section."""

    def setUp(self):
        self.ledger = ReceiptLedger()
        self.receipt = self.ledger.issue(
            execution_id="exec.1",
            session_id="sess",
            component_ids=["a.b"],
            task_id="t",
            discovery_ref="d",
            candidates=[],
        )

    def test_claim_marks_the_receipt_immediately(self):
        self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")
        self.assertEqual(self.ledger.stats()["claimed"], 1)

    def test_second_claim_is_refused_while_the_first_is_open(self):
        self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")
        with self.assertRaises(ReceiptError) as ctx:
            self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")
        self.assertEqual(_detail_code(ctx.exception), "RECEIPT_IN_USE")

    def test_release_leaves_the_receipt_usable(self):
        self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")
        self.ledger.release(self.receipt.token)
        self.assertEqual(self.ledger.stats()["claimed"], 0)
        # Reclaiming after release is legitimate: the first attempt failed.
        self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")

    def test_claim_after_consumption_reports_replay_not_in_use(self):
        self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")
        self.ledger.mark_consumed(self.receipt.token, "exec.1")
        with self.assertRaises(ReceiptError) as ctx:
            self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")
        self.assertEqual(_detail_code(ctx.exception), "RECEIPT_REPLAYED")

    def test_consumption_clears_the_claim(self):
        """A consumed receipt must not stay claimed: that would leak a slot."""
        self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")
        self.ledger.mark_consumed(self.receipt.token, "exec.1")
        self.assertEqual(self.ledger.stats()["claimed"], 0)

    def test_revocation_clears_the_claim(self):
        self.ledger.claim(self.receipt.token, execution_id="exec.1", session_id="sess")
        self.ledger.revoke_execution("exec.1")
        self.assertEqual(self.ledger.stats()["claimed"], 0)

    def test_expiry_is_not_silently_claimable(self):
        ledger = ReceiptLedger(ttl_seconds=0)
        receipt = ledger.issue(
            execution_id="exec.1", session_id="sess", component_ids=["a.b"],
            task_id="t", discovery_ref="d", candidates=[],
        )
        with self.assertRaises(ReceiptError) as ctx:
            ledger.claim(receipt.token, execution_id="exec.1", session_id="sess")
        self.assertEqual(_detail_code(ctx.exception), "RECEIPT_EXPIRED")
        self.assertEqual(ledger.stats()["claimed"], 0)


# ---------------------------------------------------------------------------
# Execution level: one receipt, one selection, under real contention
# ---------------------------------------------------------------------------


class ConcurrencyCase(unittest.TestCase):
    def setUp(self):
        self.session = _session()
        self.execution = self.session.start_execution(TASK, permissions_profile="default")
        self.discovery = self.execution.discover(limit=25)
        self.assertTrue(self.discovery.candidates, "the shipped registry must offer candidates")
        self.token = self.discovery.discovery_receipt_token
        self.ids = [c.id for c in self.discovery.candidates]

    def tearDown(self):
        self.execution.close()


class TestOneReceiptOneSelection(ConcurrencyCase):
    """Eight simultaneous selections on one receipt produce exactly one."""

    def _race(self, select_fn) -> tuple[list, list]:
        barrier = threading.Barrier(8)

        def attempt(_: int):
            barrier.wait(timeout=10)
            return select_fn()

        outcomes: list = []
        failures: list = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(attempt, n) for n in range(8)]
            for future in futures:
                try:
                    outcomes.append(future.result(timeout=30))
                except BaseException as exc:  # noqa: BLE001 - asserted below
                    failures.append(exc)
        return outcomes, failures

    def test_concurrent_selection_yields_one_success(self):
        outcomes, failures = self._race(
            lambda: self.execution.select(None, discovery_receipt=self.token,
                                          requested=list(self.ids))
        )
        self.assertEqual(len(outcomes) + len(failures), 8)
        self.assertEqual(len(outcomes), 1, f"exactly one selection must succeed, got {len(outcomes)}")
        self.assertEqual(len(failures), 7, failures)
        for exc in failures:
            self.assertIsInstance(exc, ReceiptError)
            self.assertIn(
                _detail_code(exc), {"RECEIPT_IN_USE", "RECEIPT_REPLAYED"},
                f"unexpected refusal reason: {exc}",
            )

    def test_concurrent_selection_produces_one_consumption(self):
        self._race(
            lambda: self.execution.select(None, discovery_receipt=self.token,
                                          requested=list(self.ids))
        )
        stats = self.session.receipts.stats()
        self.assertEqual(stats["consumed"], 1)
        self.assertEqual(stats["claimed"], 0, "a claim leaked after the race")

    def test_selection_count_matches_the_number_of_successes(self):
        """The counter is a statement about how many selections happened."""
        outcomes, _ = self._race(
            lambda: self.execution.select(None, discovery_receipt=self.token,
                                          requested=list(self.ids))
        )
        self.assertEqual(self.execution.selection_count, len(outcomes))
        self.assertEqual(self.execution.selection_count, 1)

    def test_the_implicit_latest_discovery_path_is_also_claimed(self):
        """No explicit token: taking the latest discovery is still a claim."""
        outcomes, failures = self._race(lambda: self.execution.select(None, requested=list(self.ids)))
        self.assertEqual(len(outcomes), 1, "latest-discovery path allowed two selections")
        self.assertEqual(len(failures), 7)
        self.assertEqual(self.session.receipts.stats()["consumed"], 1)


class TestRaceWindowIsClosed(ConcurrencyCase):
    """The decisive test: widen the window, then check the invariant.

    Without a widened window the selection is fast enough that the threads may
    not overlap inside it, which would make a regression test that silently
    passes.  These tests insert a 50 ms sleep into the discovery-level ``select``
    -- exactly the probe that reproduced eight selections from one receipt before
    the fix -- so the window is unambiguously open for every thread.

    The assertion is a state invariant (one success, one consumption), so it does
    not depend on scheduling luck: with the claim in place the other seven threads
    are refused *before* they reach the sleep.
    """

    def _race_with_open_window(self, workers: int = 8):
        barrier = threading.Barrier(workers)
        original = execution_module.select

        def slow_select(*args, **kwargs):
            time.sleep(0.05)
            return original(*args, **kwargs)

        def attempt():
            barrier.wait(timeout=10)
            return self.execution.select(
                None, discovery_receipt=self.token, requested=list(self.ids)
            )

        succeeded: list = []
        refused: list = []
        execution_module.select = slow_select
        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(attempt) for _ in range(workers)]
                for future in futures:
                    try:
                        succeeded.append(future.result(timeout=60))
                    except BaseException as exc:  # noqa: BLE001
                        refused.append(exc)
        finally:
            execution_module.select = original
        return succeeded, refused

    def test_one_receipt_one_selection_with_the_window_open(self):
        succeeded, refused = self._race_with_open_window()
        self.assertEqual(
            len(succeeded), 1,
            f"{len(succeeded)} selections succeeded from one receipt "
            f"(refusals: {[str(e) for e in refused]})",
        )
        self.assertEqual(len(refused), 7)
        for exc in refused:
            self.assertIsInstance(exc, ReceiptError)
            self.assertIn(_detail_code(exc), {"RECEIPT_IN_USE", "RECEIPT_REPLAYED"})
        self.assertEqual(self.session.receipts.stats()["consumed"], 1)
        self.assertEqual(self.session.receipts.stats()["claimed"], 0)

    def test_the_race_is_reproducible_over_repeated_runs(self):
        """Three independent races, each with a fresh receipt: same invariant."""
        for run in range(3):
            with self.subTest(run=run):
                session = _session()
                execution = session.start_execution(TASK, permissions_profile="default")
                try:
                    discovery = execution.discover(limit=25)
                    token = discovery.discovery_receipt_token
                    ids = [c.id for c in discovery.candidates]
                    barrier = threading.Barrier(6)
                    original = execution_module.select

                    def slow_select(*args, **kwargs):
                        time.sleep(0.05)
                        return original(*args, **kwargs)

                    def attempt():
                        barrier.wait(timeout=10)
                        return execution.select(None, discovery_receipt=token,
                                                requested=list(ids))

                    succeeded, refused = [], []
                    execution_module.select = slow_select
                    try:
                        with ThreadPoolExecutor(max_workers=6) as pool:
                            futures = [pool.submit(attempt) for _ in range(6)]
                            for future in futures:
                                try:
                                    succeeded.append(future.result(timeout=60))
                                except BaseException as exc:  # noqa: BLE001
                                    refused.append(exc)
                    finally:
                        execution_module.select = original

                    self.assertEqual(len(succeeded), 1, f"run {run}: {len(succeeded)} succeeded")
                    self.assertEqual(len(refused), 5, f"run {run}: {len(refused)} refused")
                    self.assertEqual(session.receipts.stats()["consumed"], 1)
                    self.assertEqual(session.receipts.stats()["claimed"], 0)
                finally:
                    execution.close()


class TestClaimIsReleasedOnFailure(ConcurrencyCase):
    """A failed selection releases its claim; recovery must still be possible."""

    def test_a_raising_selection_releases_the_claim(self):
        """A real failure inside the claimed region must not burn the receipt."""
        original = execution_module.select

        def boom(*args, **kwargs):
            raise RuntimeError("injected failure inside the claimed region")

        execution_module.select = boom
        try:
            with self.assertRaises(RuntimeError):
                self.execution.select(None, discovery_receipt=self.token)
        finally:
            execution_module.select = original

        stats = self.session.receipts.stats()
        self.assertEqual(stats["claimed"], 0, "the claim leaked after a failure")
        self.assertEqual(stats["consumed"], 0, "a failed selection consumed the receipt")

    def test_recovery_after_failure_works_and_consumes_once(self):
        original = execution_module.select

        def boom(*args, **kwargs):
            raise RuntimeError("injected failure")

        execution_module.select = boom
        try:
            with self.assertRaises(RuntimeError):
                self.execution.select(None, discovery_receipt=self.token)
        finally:
            execution_module.select = original

        # Same receipt, second attempt, no injected failure: must work.
        result = self.execution.select(
            None, discovery_receipt=self.token, requested=list(self.ids)
        )

        self.assertTrue(result.selected)
        self.assertEqual(self.session.receipts.stats()["claimed"], 0)
        self.assertEqual(self.session.receipts.stats()["consumed"], 1)

    def test_replay_after_recovery_is_refused(self):
        self.execution.select(None, discovery_receipt=self.token, requested=list(self.ids))
        with self.assertRaises(ReceiptError) as ctx:
            self.execution.select(None, discovery_receipt=self.token, requested=list(self.ids))
        self.assertEqual(_detail_code(ctx.exception), "RECEIPT_REPLAYED")

    def test_caller_errors_do_not_burn_the_receipt(self):
        """Every refusal that is not a success leaves the discovery usable."""
        for kwargs in (
            {"ids": []},
            {"requested": []},
            {"ids": ["not.a.real.component"]},
            {"requested": ["not.a.real.component"]},
            {"ids": [], "requested": ["x"]},
        ):
            with self.subTest(case=kwargs):
                with self.assertRaises(PersonalSetupError):
                    self.execution.select(None, discovery_receipt=self.token, **kwargs)
                stats = self.session.receipts.stats()
                self.assertEqual(stats["claimed"], 0, f"claim leaked for {kwargs}")
                self.assertEqual(stats["consumed"], 0, f"receipt burned for {kwargs}")

    def test_empty_candidate_list_does_not_widen_into_all(self):
        with self.assertRaises(PersonalSetupError) as ctx:
            self.execution.select([], discovery_receipt=self.token)
        self.assertEqual(_detail_code(ctx.exception), "EMPTY_SELECTION")
        self.assertEqual(self.session.receipts.stats()["consumed"], 0)


class TestZeroResultReleasesTheClaim(ConcurrencyCase):
    """One rule: a receipt is consumed by a selection that selected something."""

    def test_a_filter_that_matches_nothing_keeps_the_receipt_usable(self):
        result = self.execution.select(
            None, discovery_receipt=self.token, types=["this-type-does-not-exist"]
        )
        self.assertEqual([s["id"] for s in result.selected], [])
        stats = self.session.receipts.stats()
        self.assertEqual(stats["consumed"], 0)
        self.assertEqual(stats["claimed"], 0)
        # ...and the discovery can still be used for a real selection.
        again = self.execution.select(
            None, discovery_receipt=self.token, requested=list(self.ids)
        )
        self.assertTrue(again.selected)
        self.assertEqual(self.session.receipts.stats()["consumed"], 1)

    def test_a_zero_result_selection_grants_no_activation_receipt(self):
        """Nothing was selected, so selection opened no door by itself."""
        before = set(self.session.activation_receipts)
        self.execution.select(
            None, discovery_receipt=self.token, types=["this-type-does-not-exist"]
        )
        self.assertEqual(
            set(self.session.activation_receipts), before,
            "a zero-result selection granted an activation receipt",
        )


class TestConcurrentIdentityIsNotForged(ConcurrencyCase):
    """A concurrent refusal must not hand back a second result object."""

    def test_refused_threads_never_fabricate_a_selection(self):
        barrier = threading.Barrier(4)
        results: list = []

        def attempt():
            barrier.wait(timeout=10)
            try:
                results.append(
                    ("ok", self.execution.select(
                        None, discovery_receipt=self.token, requested=list(self.ids)))
                )
            except BaseException as exc:  # noqa: BLE001
                results.append(("err", exc))

        threads = [threading.Thread(target=attempt) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        oks = [r for kind, r in results if kind == "ok"]
        errs = [r for kind, r in results if kind == "err"]
        self.assertEqual(len(oks), 1)
        self.assertEqual(len(errs), 3)
        # The single success is a real object with real selected entries.
        self.assertTrue(oks[0].selected)
        for exc in errs:
            self.assertIsInstance(exc, ReceiptError)


class TestConcurrencyContractSurface(ConcurrencyCase):
    """MCP and library share the same ledger, so they contend with each other."""

    def test_mcp_and_library_cannot_both_use_one_receipt(self):
        from personal_setup.mcp import McpFacade

        facade = McpFacade(self.session)
        barrier = threading.Barrier(2)
        outcomes: list = []

        def via_library():
            barrier.wait(timeout=10)
            try:
                outcomes.append(("library", self.execution.select(
                    None, discovery_receipt=self.token, requested=list(self.ids))))
            except BaseException as exc:  # noqa: BLE001
                outcomes.append(("library", exc))

        def via_mcp():
            barrier.wait(timeout=10)
            result = facade.handle("ps_select", {
                "execution_id": self.execution.execution_id,
                "candidate_ids": list(self.ids),
                "discovery_receipt": self.token,
            })
            outcomes.append(("mcp", result))

        threads = [threading.Thread(target=via_library), threading.Thread(target=via_mcp)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        successes = 0
        for kind, value in outcomes:
            if kind == "library" and not isinstance(value, BaseException):
                successes += 1
            if kind == "mcp" and isinstance(value, dict) and value.get("ok"):
                successes += 1
        self.assertEqual(successes, 1, f"both surfaces selected from one receipt: {outcomes}")
        self.assertEqual(self.session.receipts.stats()["consumed"], 1)


if __name__ == "__main__":
    unittest.main()
