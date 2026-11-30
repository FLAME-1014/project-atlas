import json
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from atlas.experiments import ExperimentCoordinator
from atlas.runtime import Runtime


def until(read, predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = read()
        if predicate(value):
            return value
        time.sleep(0.02)
    pytest.fail(f"condition not reached; last observation: {value}")


def test_secondary_cannot_pause_stop_or_resume_live_automatic_writer(tmp_path):
    database = tmp_path / "live.sqlite3"
    with Runtime(database) as primary, Runtime(database) as observer:
        run_id = primary.create(max_ticks=200)["id"]
        primary.resume(run_id)
        for command in (observer.pause, observer.stop, observer.resume, observer.advance):
            with pytest.raises(RuntimeError, match="busy|owner|writer"):
                command(run_id)
        assert observer.get(run_id)["status"] == "running"
        primary.close()
        assert observer.get(run_id)["status"] == "paused"


def test_concurrent_manual_advances_commit_each_hour_once(tmp_path):
    database = tmp_path / "manual.sqlite3"
    with Runtime(database) as first, Runtime(database) as second:
        run_id = first.create(max_ticks=12)["id"]
        barrier = threading.Barrier(2)
        def advance(runtime):
            barrier.wait(timeout=3)
            runtime.advance(run_id, 5)

        with ThreadPoolExecutor(2) as pool:
            list(pool.map(advance, (first, second)))
        assert [row["tick"] for row in second.metrics(run_id)] == list(range(11))
        assert [row["tick"] for row in first.stream(run_id=run_id)] == list(range(11))


def test_batch_claim_close_and_recover_after_first_run_acknowledged(tmp_path):
    database = tmp_path / "batch.sqlite3"
    with Runtime(database) as primary, Runtime(database) as observer:
        owner = ExperimentCoordinator(primary)
        try:
            batch = owner.create(replicates=1, treatments=["new_shop"], max_ticks=169)
            batch_id = batch["id"]
            intervention = batch["pairs"][0]["intervention_id"]
            until(lambda: owner.get(batch_id), lambda value: value["completed_runs"] == 1)
            other = ExperimentCoordinator(observer)
            other.close()
            progress = until(lambda: owner.get(batch_id), lambda value: (value["current_run"] or {}).get("tick", 0) > 1)
            assert progress["status"] == "running" and progress["current_run"]["id"] == intervention
            assert progress["summary"] == {} and "delta" not in progress["pairs"][0]
            with pytest.raises(RuntimeError):
                observer.advance(intervention)
        finally:
            owner.close()
        saved = observer.get(intervention)
        assert 0 < saved["tick"] < 169 and saved["status"] == "paused"
        assert owner.get(batch_id)["status"] == "queued"
        digest = observer.digest(intervention)
        with pytest.raises(RuntimeError):
            observer.advance(intervention)
        successor = ExperimentCoordinator(observer)
        try:
            finished = until(lambda: successor.get(batch_id), lambda value: value["status"] == "completed")
            assert finished["completed_runs"] == 2 and finished["pairs"][0]["pre_equal"] is True
            assert observer.digest(intervention, saved["tick"]) == digest
            assert len(observer.digests(intervention, 169)) == 170
            with sqlite3.connect(database) as reader:
                assert reader.execute("SELECT next_index FROM experiment_batches").fetchone() == (2,)
                assert reader.execute("SELECT count(*) FROM runs").fetchone() == (2,)
        finally:
            successor.close()


def test_process_exit_between_last_tick_and_job_ack_recovers_once(tmp_path):
    database = tmp_path / "crash.sqlite3"
    child = subprocess.run([sys.executable, "-c", """
import os, sys, time
from atlas.experiments import ExperimentCoordinator
from atlas.runtime import Runtime
class Interrupted(Runtime):
    def advance(self, *args, **kwargs):
        result = super().advance(*args, **kwargs)
        if result['status'] == 'completed':
            os._exit(17)
        return result
runtime = Interrupted(sys.argv[1]); queue = ExperimentCoordinator(runtime)
queue.create(replicates=1, treatments=['road_closure'], max_ticks=169)
time.sleep(40)
""", str(database)], timeout=45, check=False)
    assert child.returncode == 17
    with sqlite3.connect(database) as reader:
        batch_id, status, index = reader.execute("SELECT id,status,next_index FROM experiment_batches").fetchone()
        assert (status, index) == ("running", 0)
        assert reader.execute("SELECT status,tick FROM runs").fetchone() == ("completed", 169)
    with Runtime(database) as restored:
        worker = ExperimentCoordinator(restored)
        try:
            batch = until(lambda: worker.get(batch_id), lambda value: value["status"] == "completed")
            assert batch["completed_runs"] == 2 and batch["pairs"][0]["pre_equal"] is True
            with sqlite3.connect(database) as reader:
                assert reader.execute("SELECT count(*) FROM stream WHERE kind='tick'").fetchone() == (338,)
                assert reader.execute("SELECT next_index FROM experiment_batches").fetchone() == (2,)
        finally:
            worker.close()


def test_external_reader_cannot_interrupt_live_process_or_claim_its_batch(tmp_path):
    database = tmp_path / "live-process.sqlite3"
    process = subprocess.Popen([sys.executable, "-u", "-c", """
import json, sys, time
from atlas.runtime import Runtime
from atlas.experiments import ExperimentCoordinator
from atlas.engine import Engine
step = Engine.step
def delayed_step(engine):
    step(engine)
    time.sleep(0.05)
Engine.step = delayed_step
with Runtime(sys.argv[1]) as runtime:
    worker = ExperimentCoordinator(runtime)
    try:
        batch = worker.create(replicates=1, treatments=['road_closure'], max_ticks=720)
        identifier = batch['pairs'][0]['baseline_id']
        while not (batch['current_run'] and batch['current_run']['tick'] >= 2):
            time.sleep(.02); batch = worker.get(batch['id'])
        print(json.dumps([batch['id'], identifier]), flush=True); sys.stdin.readline()
    finally:
        worker.close()
""", str(database)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        with ThreadPoolExecutor(1) as pool:
            line = pool.submit(process.stdout.readline)
            try:
                batch_id, run_id = json.loads(line.result(timeout=20))
            except BaseException:
                process.kill()
                raise
        with Runtime(database) as reader:
            secondary = ExperimentCoordinator(reader)
            try:
                tick = reader.get(run_id)["tick"]
                for command in (reader.resume, reader.pause, reader.stop, reader.advance):
                    with pytest.raises(RuntimeError):
                        command(run_id)
                secondary.close()
                assert secondary.get(batch_id)["status"] == "running"
                until(lambda: reader.get(run_id)["tick"], lambda value: value > tick)
            finally:
                secondary.close()
        process.communicate("close\n", timeout=10)
        assert process.returncode == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
