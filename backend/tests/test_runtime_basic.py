import threading
import time
import types

import pytest


class FakeEngine:
    def __init__(self, seed, scenario_id, treatment, config=None):
        self.seed = seed
        self.scenario_id = scenario_id
        self.treatment = treatment
        self.config = config or {"scenario_id": scenario_id, "policy_version": 1}
        self.tick = 0
        self.value = 0
        self.fail_on_step = False

    @classmethod
    def new(cls, seed, scenario_id="harbor_town_v001", treatment="baseline", config=None):
        return cls(seed, scenario_id, treatment, config)

    @classmethod
    def restore(cls, snapshot):
        obj = cls(
            snapshot["seed"],
            snapshot["scenario_id"],
            snapshot["treatment"],
            snapshot.get("config"),
        )
        obj.tick = snapshot["tick"]
        obj.value = snapshot["value"]
        return obj

    def snapshot(self):
        return {
            "seed": self.seed,
            "scenario_id": self.scenario_id,
            "treatment": self.treatment,
            "tick": self.tick,
            "value": self.value,
            "config": self.config,
        }

    def step(self):
        if self.fail_on_step:
            raise RuntimeError("injected step failure")
        self.tick += 1
        self.value += 1
        return [
            {
                "id": f"evt-{self.tick}",
                "tick": self.tick,
                "kind": "hour",
                "actor": None,
                "location": None,
                "summary": f"hour {self.tick}",
                "data": {"value": self.value},
            }
        ]

    def metrics(self):
        return {"tick": self.tick, "population": 1, "value": self.value}

    def world_view(self):
        return {"tick": self.tick, "value": self.value}

    def agent_views(self):
        return [{"id": "a1", "tick": self.tick, "value": self.value}]

    def core_digest(self):
        return f"{self.tick:064x}"


@pytest.fixture
def runtime_module(monkeypatch):
    from atlas import runtime

    monkeypatch.setitem(
        __import__("sys").modules,
        "atlas.engine",
        types.SimpleNamespace(Engine=FakeEngine),
    )
    return runtime


def test_create_advance_restart_and_history(tmp_path, runtime_module):
    db = tmp_path / "atlas.sqlite"
    runtime = runtime_module.Runtime(db)
    run = runtime.create(seed=7, max_ticks=3, run_id="fixed")
    assert run["id"] == "fixed"
    assert run["status"] == "paused"
    assert run["tick"] == 0
    assert runtime.state("fixed") == {"tick": 0, "value": 0}

    advanced = runtime.advance("fixed", 2)
    assert advanced["tick"] == 2
    assert advanced["status"] == "paused"
    assert runtime.state("fixed", tick=1)["value"] == 1
    assert runtime.metrics("fixed", after=-1) == [
        {"tick": 0, "population": 1, "value": 0},
        {"tick": 1, "population": 1, "value": 1},
        {"tick": 2, "population": 1, "value": 2},
    ]
    assert [item["tick"] for item in runtime.events("fixed")] == [1, 2]
    assert [item["tick"] for item in runtime.stream()] == [0, 1, 2]
    assert runtime.digest("fixed", 1) == f"{1:064x}"
    assert runtime.digests("fixed", 1) == [f"{0:064x}", f"{1:064x}"]
    runtime.close()

    reopened = runtime_module.Runtime(db)
    assert reopened.get("fixed")["tick"] == 2
    assert reopened.state("fixed")["value"] == 2
    reopened.close()


def test_advance_failure_rolls_back_tick(tmp_path, runtime_module, monkeypatch):
    db = tmp_path / "atlas.sqlite"
    runtime = runtime_module.Runtime(db)
    runtime.create(seed=7, max_ticks=3, run_id="fixed")

    original_restore = FakeEngine.restore

    def restore_that_fails(snapshot):
        engine = original_restore(snapshot)
        engine.fail_on_step = True
        return engine

    monkeypatch.setattr(FakeEngine, "restore", staticmethod(restore_that_fails))
    runtime._engine_cache.pop("fixed", None)
    with pytest.raises(RuntimeError, match="injected"):
        runtime.advance("fixed")
    assert runtime.get("fixed")["tick"] == 0
    assert runtime.events("fixed") == []


def test_run_controls_are_serialized_and_auto_complete(tmp_path, runtime_module, monkeypatch):
    db = tmp_path / "atlas.sqlite"
    runtime = runtime_module.Runtime(db)
    runtime.create(seed=7, max_ticks=3, run_id="one")
    runtime.create(seed=8, max_ticks=3, run_id="two")
    original_step = FakeEngine.step

    def delayed_step(engine):
        time.sleep(0.01)
        return original_step(engine)

    monkeypatch.setattr(FakeEngine, "step", delayed_step)
    resumed = runtime.resume("one")
    assert resumed["status"] in {"running", "completed"}
    with pytest.raises(RuntimeError, match="busy"):
        runtime.resume("two")
    deadline = time.monotonic() + 3
    while runtime.get("one")["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert runtime.get("one")["status"] == "completed"
    assert runtime.pause("one")["status"] == "completed"


def test_concurrent_advance_has_no_lost_ticks(tmp_path, runtime_module):
    db = tmp_path / "atlas.sqlite"
    first = runtime_module.Runtime(db)
    second = runtime_module.Runtime(db)
    first.create(seed=7, max_ticks=10, run_id="fixed")
    errors = []

    def advance(runtime):
        try:
            runtime.advance("fixed", ticks=3)
        except Exception as exc:  # noqa: BLE001  # pragma: no cover - assertion below explains failures
            errors.append(exc)

    threads = [threading.Thread(target=advance, args=(runtime,)) for runtime in (first, second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert first.get("fixed")["tick"] == 6


def test_successive_hour_transactions_reuse_same_seeded_engine_instance(tmp_path, runtime_module, monkeypatch):
    runtime = runtime_module.Runtime(tmp_path / "cached.sqlite")
    runtime.create(seed=7, max_ticks=10, run_id="fixed")
    calls = 0
    original = FakeEngine.restore

    def counted(snapshot):
        nonlocal calls
        calls += 1
        return original(snapshot)

    monkeypatch.setattr(FakeEngine, "restore", staticmethod(counted))
    for _ in range(10):
        runtime.advance("fixed", ticks=1)

    assert calls == 0
    assert runtime.get("fixed")["tick"] == 10
    runtime.close()


def test_sse_resume_cursor_is_global_not_the_per_run_domain_event_cursor(tmp_path):
    from atlas.runtime import Runtime

    runtime = Runtime(tmp_path / "global-cursor.sqlite")
    first = runtime.create(seed=13, max_ticks=10, run_id="first")
    second = runtime.create(seed=17, max_ticks=10, run_id="second")
    runtime.advance(first["id"], 1)
    runtime.advance(second["id"], 1)
    runtime.advance(first["id"], 1)

    last_for_first = runtime.stream(after=0, limit=20, run_id="first")[-1]
    all_for_first = runtime.stream(after=0, limit=20, run_id="first")
    resumed = runtime.stream(after=last_for_first["cursor"], limit=20, run_id="first")

    assert last_for_first["cursor"] == max(message["cursor"] for message in all_for_first)
    assert resumed == []
    runtime.close()


def test_stream_global_cursor_advances_for_ticks_without_domain_events(tmp_path):
    from atlas.runtime import Runtime

    runtime = Runtime(tmp_path / "empty-events.sqlite")
    run = runtime.create(seed=22, max_ticks=4)
    start = runtime.stream(after=0, limit=10, run_id=run["id"])
    advanced = runtime.advance(run["id"], ticks=2)
    all_messages = runtime.stream(after=0, limit=10, run_id=run["id"])

    assert advanced["tick"] == 2
    assert len(all_messages) > len(start)
    assert all(message["cursor"] > start[-1]["cursor"] for message in all_messages[len(start):])
    assert runtime.events(run["id"]) == []
    runtime.close()


def test_reopening_runtime_does_not_pause_a_live_writer_in_another_process(tmp_path):
    from atlas.runtime import Runtime

    database = tmp_path / "live.sqlite"
    primary = Runtime(database)
    run = primary.create(seed=44, max_ticks=24)
    primary.resume(run["id"])
    secondary = Runtime(database)
    try:
        assert secondary.get(run["id"])["status"] in {"running", "completed"}
    finally:
        secondary.close()
        primary.pause(run["id"])
        primary.close()


def test_memory_pressure_on_json_decoding_does_not_block_an_hourly_write(tmp_path, monkeypatch):
    import orjson

    from atlas.runtime import Runtime

    with Runtime(tmp_path / "encode-only.sqlite") as runtime:
        identifier = runtime.create(seed=2026, max_ticks=2)["id"]

        def out_of_memory(_data):
            raise MemoryError("duplicate JSON parse buffer")

        monkeypatch.setattr(orjson, "loads", out_of_memory)
        assert runtime.advance(identifier)["tick"] == 1
        assert runtime.state(identifier, 0)["tick"] == 0
        assert runtime.state(identifier, 1)["tick"] == 1
