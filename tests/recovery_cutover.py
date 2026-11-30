"""Take a disposable deployment down and restore its database at the same gateway."""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from measure import ROOT, STATE, readback, request, save_result, sensor_readings, utc_now, write_csv
from recovery import fingerprint, operator


NODES = ("kiln-1", "kiln-2")
PRIMARY = STATE / "data.sqlite3"
CHECKPOINT = STATE / "backups/checkpoint.sqlite3"


def runtime_record(name):
    return json.loads((STATE / (name + ".json")).read_text(encoding="utf-8"))


def control(action):
    def invoke(node):
        subprocess.run([sys.executable, "-B", str(ROOT / "ops/lifecycle.py"), action, node],
                       check=True, capture_output=True, timeout=25)
    with ThreadPoolExecutor(max_workers=len(NODES)) as pool:
        list(pool.map(invoke, NODES))


def wait_for(event, description):
    if not event.wait(5):
        raise RuntimeError(f"did not observe {description} at the gateway")


def main(port, output):
    gateway = runtime_record("kiln-gateway")
    if (int(gateway["spec"]["PORT"]) != port or
            gateway["spec"]["BACKENDS"] != f"{port + 1},{port + 2}" or
            any(int(runtime_record(node)["spec"]["PORT"]) != port + i
                for i, node in enumerate(NODES, 1))):
        raise RuntimeError("use a matching disposable Terraform deployment with two collectors")
    if CHECKPOINT.exists():
        raise FileExistsError("the backup directory already contains an operator checkpoint")
    code, _, body, _ = request(port, "GET", "/api/summary")
    if code != 200 or body.get("simulated") is not True:
        raise RuntimeError("the disposable synthetic deployment is not ready")
    output.mkdir(parents=True)
    preserved = ROOT / ".runs" / f"cutover-{uuid.uuid4().hex[:12]}"
    preserved.mkdir(parents=True)
    original = preserved / "original.sqlite3"
    token = (STATE / "credential/sensor.token").read_text(encoding="ascii").strip()
    firing = "backup-cutover"

    def write(rows, expected):
        code, _, response, _ = request(port, "POST", "/api/readings", {"readings": rows}, token)
        counts = (response.get("accepted"), response.get("duplicates"))
        wanted = (6, 0) if expected == 201 else (0, 6)
        if code != expected or counts != wanted:
            raise RuntimeError(f"unexpected cutover write receipt: HTTP {code}, {counts}")
        return response

    before = write(sensor_readings(firing, 1, utc_now()), 201)
    snapshot = operator("backup", PRIMARY, "--to", CHECKPOINT)
    if before["revision"] != snapshot["revision"]:
        raise RuntimeError("run without other writers")
    expected_hash = fingerprint(CHECKPOINT)
    time.sleep(1)
    replay = sensor_readings(firing, 2, utc_now())
    later = write(replay, 201)
    revision, count = snapshot["revision"], snapshot["reading_count"]
    if later["revision"] != revision + 1:
        raise RuntimeError("another writer changed the disposable deployment")
    clock = time.perf_counter()
    timeline, probes = [], []
    stopped, failed, recovered = threading.Event(), threading.Event(), threading.Event()

    def mark(event):
        timeline.append({"event": event, "utc": utc_now(), "t_s": round(time.perf_counter() - clock, 4)})

    def observe():
        while not stopped.is_set():
            start = time.perf_counter()
            code, node, data, _ = request(port, "GET", "/api/summary", timeout=1)
            probes.append({"start_s": round(start - clock, 4), "end_s": round(time.perf_counter() - clock, 4),
                           "status": code, "node": node, "revision": data.get("revision"),
                           "reading_count": data.get("reading_count")})
            if code == 503:
                failed.set()
            if failed.is_set() and code == 200 and node in NODES:
                if (data.get("revision"), data.get("reading_count")) == (revision, count):
                    recovered.set()
            stopped.wait(max(0.0, 0.1 - (time.perf_counter() - start)))

    mark("outage_requested")
    watcher = threading.Thread(target=observe, daemon=True)
    watcher.start()
    try:
        control("stop-api")
        mark("both_collectors_stopped")
        wait_for(failed, "HTTP 503")
        if any(PRIMARY.with_name(PRIMARY.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise RuntimeError("database side files still exist after collector shutdown")
        os.replace(PRIMARY, original)
        mark("primary_removed_from_live_path")
        restored = operator("restore", PRIMARY, "--from", CHECKPOINT)
        restored_hash = fingerprint(PRIMARY)
        if (restored["revision"], restored["reading_count"], restored_hash) != (revision, count, expected_hash):
            raise RuntimeError("restore does not match the checkpoint")
        mark("restore_verified")
        control("start-api")
        wait_for(recovered, "the restored checkpoint")
        mark("collectors_ready_and_gateway_verified")
        original_markers = {(f"K{i:02d}", n) for i in range(1, 7) for n in (1, 2)}
        checkpoint_markers = {key for key in original_markers if key[1] == 1}
        original_check = readback(original, firing, original_markers)
        checkpoint_check = readback(PRIMARY, firing, checkpoint_markers)
        stored = write(replay, 201)
        repeated = write(replay, 200)
        final_check = readback(PRIMARY, firing, original_markers)
        if (stored["revision"] != repeated["revision"] or gateway != runtime_record("kiln-gateway") or
                any(c[k] for c in (original_check, checkpoint_check, final_check)
                    for k in ("missing", "unexpected", "duplicate_rows"))):
            raise RuntimeError("gateway was replaced or post-cutover data failed verification")
        mark("source_records_replayed_once")
    except BaseException:
        if original.exists():
            control("stop-api")
            os.replace(original, PRIMARY)
        control("start-api")
        raise
    finally:
        stopped.set()
        watcher.join(timeout=2)
        write_csv(output / "gateway-probes.csv", probes,
                  ["start_s", "end_s", "status", "node", "revision", "reading_count"])

    fault = next(row for row in probes if row["status"] == 503)
    reply = next(row for row in probes if row["end_s"] > fault["end_s"] and row["status"] == 200
                 and (row["revision"], row["reading_count"]) == (revision, count))
    declared = datetime.fromisoformat(timeline[0]["utc"].replace("Z", "+00:00"))
    committed = datetime.fromisoformat(before["updated_at"].replace("Z", "+00:00"))
    save_result(output, {
        "scope": "Disposable single-host Terraform deployment; both collectors stop, the live DB is moved "
                 "aside and the checkpoint is restored. The same running gateway serves the recovery.",
        "start_utc": timeline[0]["utc"], "gateway_port": port, "gateway_process_unchanged": True,
        "failure_status": fault["status"], "restored_status": reply["status"], "first_restored_node": reply["node"],
        "checkpoint_rows": count, "pre_outage_rows": count + len(replay), "post_checkpoint_rows": len(replay),
        "checkpoint_revision": revision, "pre_outage_revision": later["revision"],
        "rto_from_stop_request_s": round(reply["end_s"] - timeline[0]["t_s"], 4),
        "observed_503_to_restored_200_s": round(reply["end_s"] - fault["end_s"], 4),
        "rpo_from_last_checkpoint_commit_s": round((declared - committed).total_seconds(), 4),
        "checkpoint_logical_sha256": expected_hash, "restored_logical_sha256": restored_hash,
        "original_preserved_in_ignored_local_run": original.is_file(), "marker_check_at_cutover": checkpoint_check,
        "replay": {"write_status": 201, "repeat_status": 200, "rows": stored["accepted"],
                   "duplicate_rows_acknowledged": repeated["duplicates"], "db_check": final_check},
        "timeline": timeline,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--disposable", action="store_true", help="confirm that this copy contains synthetic lab data")
    args = parser.parse_args()
    if not args.disposable or not 1024 <= args.port <= 65532 or args.port == 18340:
        parser.error("use a separate Terraform deployment and confirm it with --disposable")
    main(args.port, args.out)
