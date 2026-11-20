"""Phase 11B unit tests: Live Sync & Collaboration Protocol Engine.

Verifies operational locking, vector clocks, change delta calculation,
collision detection, and multi-peer synchronization.
"""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from cli.sync_session import (
    OperationalLock,
    LockManager,
    VectorClock,
    ChangeDelta,
    compute_scene_diff,
    detect_collisions,
    resolve_collisions,
    SyncSession,
)


class TestOperationalLocking(unittest.TestCase):
    def test_acquire_and_release(self):
        mgr = LockManager(default_ttl=30.0)
        self.assertFalse(mgr.is_locked("Workspace/Arena"))

        # Acquire lock
        ok = mgr.acquire("Workspace/Arena", owner_id="user_1")
        self.assertTrue(ok)
        self.assertTrue(mgr.is_locked("Workspace/Arena"))

        # Check metadata
        lock = mgr.get_lock("Workspace/Arena")
        self.assertIsNotNone(lock)
        self.assertEqual(lock.owner_id, "user_1")

        # Release lock
        released = mgr.release("Workspace/Arena", owner_id="user_1")
        self.assertTrue(released)
        self.assertFalse(mgr.is_locked("Workspace/Arena"))

    def test_competing_owner_rejection(self):
        mgr = LockManager()
        self.assertTrue(mgr.acquire("Workspace/Shop", owner_id="client_A"))

        # Another client cannot acquire the locked path
        self.assertFalse(mgr.acquire("Workspace/Shop", owner_id="client_B"))

        # Another client cannot release the locked path
        self.assertFalse(mgr.release("Workspace/Shop", owner_id="client_B"))
        self.assertTrue(mgr.is_locked("Workspace/Shop"))

    def test_reentrant_refresh(self):
        mgr = LockManager()
        self.assertTrue(mgr.acquire("Workspace/Map", owner_id="client_A", current_time=100.0))
        # Re-entrant acquire refreshes
        self.assertTrue(mgr.acquire("Workspace/Map", owner_id="client_A", current_time=115.0))
        lock = mgr.get_lock("Workspace/Map", current_time=115.0)
        self.assertEqual(lock.acquired_at, 115.0)

    def test_lock_ttl_expiration(self):
        mgr = LockManager(default_ttl=10.0)
        mgr.acquire("Workspace/Temporary", owner_id="client_A", current_time=100.0)
        self.assertTrue(mgr.is_locked("Workspace/Temporary", current_time=105.0))

        # After TTL expires
        self.assertFalse(mgr.is_locked("Workspace/Temporary", current_time=111.0))
        # Now another client can acquire
        self.assertTrue(mgr.acquire("Workspace/Temporary", owner_id="client_B", current_time=112.0))


class TestVectorClock(unittest.TestCase):
    def test_clock_increment(self):
        clock = VectorClock()
        self.assertEqual(clock.get("client_1"), 0)
        s1 = clock.increment("client_1")
        self.assertEqual(s1, 1)
        s2 = clock.increment("client_1")
        self.assertEqual(s2, 2)
        clock.increment("client_2")
        self.assertEqual(clock.to_dict(), {"client_1": 2, "client_2": 1})

    def test_clock_merge_update(self):
        c1 = VectorClock({"A": 3, "B": 1})
        c2 = VectorClock({"A": 1, "B": 4, "C": 2})
        c1.update(c2)
        self.assertEqual(c1.to_dict(), {"A": 3, "B": 4, "C": 2})

    def test_clock_dominance_and_concurrency(self):
        c_base = VectorClock({"A": 1, "B": 1})
        c_dom = VectorClock({"A": 2, "B": 1})
        self.assertTrue(c_dom.dominates(c_base))
        self.assertFalse(c_base.dominates(c_dom))
        self.assertFalse(c_dom.is_concurrent(c_base))

        # Concurrent clocks: A advanced on one, B advanced on the other
        c_branch1 = VectorClock({"A": 2, "B": 1})
        c_branch2 = VectorClock({"A": 1, "B": 2})
        self.assertTrue(c_branch1.is_concurrent(c_branch2))
        self.assertFalse(c_branch1.dominates(c_branch2))


class TestChangeDeltaDiffing(unittest.TestCase):
    def test_detect_created_instance(self):
        base = {"Workspace/Baseplate": {"name": "Baseplate", "className": "Part"}}
        curr = {
            "Workspace/Baseplate": {"name": "Baseplate", "className": "Part"},
            "Workspace/NewPart": {"name": "NewPart", "className": "Part", "properties": {"anchored": True}},
        }
        deltas = compute_scene_diff(base, curr, client_id="user_1", seq=5)
        self.assertEqual(len(deltas), 1)
        self.assertEqual(deltas[0].action, "create")
        self.assertEqual(deltas[0].path, "Workspace/NewPart")
        self.assertEqual(deltas[0].seq, 5)

    def test_detect_modified_properties(self):
        base = {
            "Workspace/Building": {
                "name": "Building",
                "className": "Part",
                "properties": {"anchored": False, "transparency": 0.0},
            }
        }
        curr = {
            "Workspace/Building": {
                "name": "Building",
                "className": "Part",
                "properties": {"anchored": True, "transparency": 0.5},
            }
        }
        deltas = compute_scene_diff(base, curr, client_id="user_1")
        self.assertEqual(len(deltas), 2)
        prop_names = {d.property_name for d in deltas}
        self.assertEqual(prop_names, {"anchored", "transparency"})

    def test_detect_deleted_instance(self):
        base = {
            "Workspace/Part1": {"name": "Part1", "className": "Part"},
            "Workspace/Part2": {"name": "Part2", "className": "Part"},
        }
        curr = {
            "Workspace/Part1": {"name": "Part1", "className": "Part"},
        }
        deltas = compute_scene_diff(base, curr)
        self.assertEqual(len(deltas), 1)
        self.assertEqual(deltas[0].action, "delete")
        self.assertEqual(deltas[0].path, "Workspace/Part2")


class TestCollisionDetectionAndResolution(unittest.TestCase):
    def test_detect_conflicting_property_mutation(self):
        ld = ChangeDelta(action="update", path="Workspace/Light", property_name="color", old_value="White", new_value="Red", seq=2)
        rd = ChangeDelta(action="update", path="Workspace/Light", property_name="color", old_value="White", new_value="Blue", seq=3)
        cols = detect_collisions([ld], [rd])
        self.assertEqual(len(cols), 1)
        self.assertEqual(cols[0]["type"], "property_conflict")

    def test_detect_delete_modify_conflict(self):
        ld = ChangeDelta(action="update", path="Workspace/Tree", property_name="size", old_value={"x": 1}, new_value={"x": 2})
        rd = ChangeDelta(action="delete", path="Workspace/Tree", old_value={"name": "Tree"})
        cols = detect_collisions([ld], [rd])
        self.assertEqual(len(cols), 1)
        self.assertEqual(cols[0]["type"], "delete_modify_conflict")

    def test_resolve_last_write_wins(self):
        ld = ChangeDelta(action="update", path="Workspace/Part", property_name="anchored", new_value=True, seq=5, client_id="A")
        rd = ChangeDelta(action="update", path="Workspace/Part", property_name="anchored", new_value=False, seq=8, client_id="B")
        cols = detect_collisions([ld], [rd])
        winning = resolve_collisions(cols, strategy="last_write_wins")
        self.assertEqual(len(winning), 1)
        self.assertEqual(winning[0].client_id, "B")
        self.assertFalse(winning[0].new_value)

    def test_resolve_local_and_remote_wins(self):
        ld = ChangeDelta(action="update", path="Workspace/Part", property_name="anchored", new_value=True, seq=5, client_id="local")
        rd = ChangeDelta(action="update", path="Workspace/Part", property_name="anchored", new_value=False, seq=8, client_id="remote")
        cols = detect_collisions([ld], [rd])

        local_win = resolve_collisions(cols, strategy="local_wins")
        self.assertEqual(local_win[0].new_value, True)

        remote_win = resolve_collisions(cols, strategy="remote_wins")
        self.assertEqual(remote_win[0].new_value, False)





if __name__ == "__main__":
    unittest.main()
