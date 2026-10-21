"""TDD — engine-level bounded repair (E10's highest-leverage finding).

Red-first: compile/verification failures are currently terminal; with one
bounded repair round (feeding the error back to the proposer), a proposer
whose first attempt had a format error self-corrects and admits.
"""

import pytest

pytestmark = pytest.mark.unit

NOW = "2026-10-21T00:00:00Z"


def _stubs_with_flaky_backend():
    """Alpha backend whose FIRST proposal has the E10 t01-style config
    nesting error; the repair round produces the correct trace."""
    from tests.unit.test_engine import make_engine, make_task, stubs

    st = stubs()

    class FlakyBackend:
        def __init__(self):
            from verge.backends import make_alpha

            self._alpha = make_alpha()
            self.calls = 0

        def identity(self):
            return self._alpha.identity()

        def reference(self, tt, inp):
            return self._alpha.reference(tt, inp)

        def solve(self, task, *, seed=0, now=None):
            self.calls += 1
            trace = self._alpha.solve(task, seed=seed, now=now)
            if self.calls == 1:
                # Corrupt the config nesting (top-level key instead of
                # nested config) — exactly the E10 t01 failure class.
                for step in trace["steps"]:
                    if step.get("config", {}).get("op") == "string.trim":
                        step["config"] = {"op": "map.get", "key": "emails"}
            return trace

        def repair(self, task, prior_trace, feedback, *, seed=0, now=None):
            self.calls += 1
            assert "config" in " ".join(feedback), "feedback must carry the error"
            return self._alpha.solve(task, seed=seed, now=now)

    engine = make_engine(st, backend=FlakyBackend())
    return st, engine


def test_repair_round_recovers_from_compile_failure():
    st, engine = _stubs_with_flaky_backend()
    from tests.unit.test_engine import make_task

    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "ok", result.error
    assert result.created_capability is True
    assert result.llm_calls == 2  # solve + repair


def test_repair_exhaustion_is_a_clean_error():
    from tests.unit.test_engine import make_engine, make_task, stubs

    st = stubs()

    class AlwaysBroken:
        def identity(self):
            return {"identity": "broken:1", "kind": "real-api"}

        def solve(self, task, *, seed=0, now=None):
            from verge.backends import make_alpha

            trace = make_alpha().solve(task, seed=seed, now=now)
            for step in trace["steps"]:
                if step.get("config", {}).get("op") == "string.trim":
                    step["config"] = {"op": "map.get", "key": "emails"}
            return trace

        def repair(self, task, prior_trace, feedback, *, seed=0, now=None):
            return self.solve(task, seed=seed, now=now)

    engine = make_engine(st, backend=AlwaysBroken())
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "error"
    assert "compile" in (result.error or "").lower()
    assert result.llm_calls == 2  # solve + one repair, then gave up


def test_backend_without_repair_keeps_single_attempt_behavior():
    from tests.unit.test_engine import make_engine, make_task, stubs

    st = stubs()

    class NoRepair:
        def __init__(self):
            from verge.backends import make_alpha

            self._alpha = make_alpha()
            self.calls = 0

        def identity(self):
            return self._alpha.identity()

        def reference(self, tt, inp):
            return self._alpha.reference(tt, inp)

        def solve(self, task, *, seed=0, now=None):
            self.calls += 1
            trace = self._alpha.solve(task, seed=seed, now=now)
            if self.calls == 1:
                for step in trace["steps"]:
                    if step.get("config", {}).get("op") == "string.trim":
                        step["config"] = {"op": "map.get", "key": "emails"}
            return trace
            # no repair() method

    engine = make_engine(st, backend=NoRepair())
    task = make_task("data.string.normalize_email_list",
                     {"emails": ["  Alice@Example.COM "]})
    result = engine.submit(task, now=NOW, seed=0)
    assert result.status == "error"
    assert result.llm_calls == 1
