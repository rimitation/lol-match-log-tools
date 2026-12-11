#!/usr/bin/env python3
"""LoL replay batch capture tool (Windows, runs next to the League client).

Flow (per .rofl in the Replays folder):
  1. Parse the .rofl metadata locally (end-of-game stats, no client needed).
  2. Ask the client (LCU API) to play the replay.
  3. During playback, use the Replay API to seek to snapshot times
     (default 10:00 / 15:00 / 20:00) and save Live Client Data
     (all 10 players' gold / level / CS / KDA / items at that moment).
  4. Seek to the end and save the full event list (champion kills, epic
     kills with exact timestamps).
  5. Write <replay>.capture.json next to the .rofl (or --outdir).

Requirements: League client running and logged in. Python 3 with the
`requests` package, OR the frozen .exe build (see build_exe.bat).

Notes / unknowns to verify on a real client:
  - LCU replay endpoints differ by version: /lol-replays/v1 and /v2 are
    both tried.
  - Whether /liveclientdata/allgamedata answers during replay playback.
  - Exiting a replay: by default the game process is terminated after
    each capture (--no-kill to disable; do NOT run this while playing).
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

try:
    import requests
    import urllib3
    urllib3.disable_warnings()
except ImportError:
    print("requests is required: pip install requests", file=sys.stderr)
    raise SystemExit(1)

sys.path.insert(0, str(Path(__file__).parent))
from parse_rofl import extract_metadata  # noqa: E402

LCU_WATCH_PATHS = [
    "/lol-replays/v1/rofls/{gid}/watch",
    "/lol-replays/v2/rofls/{gid}/watch",
]
GAME_BASE = "https://127.0.0.1:2999"


def read_lockfile(client_dir: Path):
    lock = client_dir / "lockfile"
    parts = lock.read_text(encoding="utf-8").strip().split(":")
    # name : pid : port : password : protocol
    return int(parts[2]), parts[3], parts[4]


def lcu_session(port: int, password: str, protocol: str):
    s = requests.Session()
    s.auth = ("riot", password)
    s.verify = False
    return s, f"{protocol}://127.0.0.1:{port}"


def game_get(path: str, timeout=5):
    return requests.get(GAME_BASE + path, verify=False, timeout=timeout)


def game_post(path: str, payload: dict, timeout=5):
    return requests.post(GAME_BASE + path, json=payload, verify=False, timeout=timeout)


def wait_for_game_api(deadline_s: int = 120) -> bool:
    start = time.time()
    while time.time() - start < deadline_s:
        try:
            r = game_get("/liveclientdata/gamestats", timeout=3)
            if r.status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(2)
    return False


def seek_and_capture(target_s: float, tolerance_s: float = 6.0, deadline_s: int = 90):
    """Seek playback to target_s and return allgamedata once gameTime is close."""
    game_post("/replay/playback", {"time": float(target_s), "paused": False})
    start = time.time()
    best = None
    while time.time() - start < deadline_s:
        try:
            r = game_get("/liveclientdata/allgamedata", timeout=5)
            if r.status_code == 200:
                data = r.json()
                t = float(data.get("gameData", {}).get("gameTime", -1))
                if t >= 0:
                    best = data
                    if abs(t - target_s) <= tolerance_s:
                        break
        except requests.RequestException:
            pass
        time.sleep(1.5)
    return best


def game_process_running() -> bool:
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq League of Legends.exe"],
            capture_output=True, text=True, timeout=15,
        ).stdout
        return "League of Legends.exe" in out
    except Exception:
        return False


def kill_game_process():
    subprocess.run(["taskkill", "/IM", "League of Legends.exe", "/F"],
                   capture_output=True, timeout=30)


def game_id_from_name(p: Path):
    stem = p.stem  # e.g. "JP1-1234567890"
    digits = "".join(ch for ch in stem if ch.isdigit())
    return digits or None


def process_replay(rofl: Path, outdir: Path, session, lcu_base: str,
                   snapshot_times, kill_game: bool, force: bool) -> str:
    gid = game_id_from_name(rofl)
    out_path = outdir / f"{rofl.stem}.capture.json"
    if out_path.exists() and not force:
        return f"skip (already captured): {rofl.name}"

    result = {"file": rofl.name, "game_id": gid, "snapshots": {}, "events": None,
              "metadata_ok": False, "errors": []}

    # 1) metadata (local, no client)
    try:
        meta = extract_metadata(rofl.read_bytes())
        result["metadata"] = {k: meta.get(k) for k in ("gameLength", "gameVersion")}
        result["metadata_ok"] = True
    except Exception as e:  # noqa: BLE001
        result["errors"].append(f"metadata: {e}")

    if gid is None:
        result["errors"].append("game id not found in filename")
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        return f"metadata only (no game id): {rofl.name}"

    # 2) launch replay via LCU
    launched = False
    for tmpl in LCU_WATCH_PATHS:
        try:
            r = session.post(lcu_base + tmpl.format(gid=gid), json={}, timeout=15)
            if r.status_code in (200, 201, 204):
                launched = True
                break
            result["errors"].append(f"watch {tmpl}: HTTP {r.status_code}")
        except requests.RequestException as e:
            result["errors"].append(f"watch {tmpl}: {e}")
    if not launched:
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        return f"launch failed: {rofl.name}"

    try:
        # 3) wait for the game/replay API
        if not wait_for_game_api():
            result["errors"].append("game API (port 2999) did not come up")
        else:
            # 4) snapshots
            for t in snapshot_times:
                snap = seek_and_capture(t)
                if snap is None:
                    result["errors"].append(f"snapshot @{t}s: no data")
                else:
                    result["snapshots"][str(int(t))] = snap
            # 5) full event list from the end state
            end = seek_and_capture(99999, tolerance_s=99999, deadline_s=60)
            if end is not None:
                result["events"] = end.get("events", {}).get("Events")
    finally:
        # 6) exit the replay
        if kill_game and game_process_running():
            kill_game_process()
            time.sleep(5)

    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = "OK" if not result["errors"] else "OK(with errors)"
    return f"{ok}: {rofl.name} -> {out_path.name}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replays-dir", default=str(Path.home() / "Documents" / "League of Legends" / "Replays"))
    ap.add_argument("--client-dir", default=r"C:\Riot Games\League of Legends")
    ap.add_argument("--outdir", default=None, help="default: same folder as each .rofl")
    ap.add_argument("--times", default="600,900,1200", help="snapshot times in seconds, comma separated")
    ap.add_argument("--no-kill", action="store_true", help="do not terminate the game process after each replay")
    ap.add_argument("--force", action="store_true", help="recapture even if .capture.json exists")
    ap.add_argument("--metadata-only", action="store_true", help="only parse metadata, never launch replays")
    args = ap.parse_args()

    replays = sorted(Path(args.replays_dir).glob("*.rofl"))
    if not replays:
        print(f"no .rofl files in {args.replays_dir}")
        return 1
    outdir = Path(args.outdir) if args.outdir else Path(args.replays_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    times = [float(x) for x in args.times.split(",") if x.strip()]

    session = base = None
    if not args.metadata_only:
        port, password, protocol = read_lockfile(Path(args.client_dir))
        session, base = lcu_session(port, password, protocol)

    for rofl in replays:
        if args.metadata_only:
            out_path = outdir / f"{rofl.stem}.capture.json"
            res = {"file": rofl.name, "metadata_ok": False, "errors": []}
            try:
                meta = extract_metadata(rofl.read_bytes())
                res["metadata"] = {k: meta.get(k) for k in ("gameLength", "gameVersion")}
                res["metadata_ok"] = True
            except Exception as e:  # noqa: BLE001
                res["errors"].append(str(e))
            out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"metadata: {rofl.name}")
        else:
            print(process_replay(rofl, outdir, session, base, times,
                                 kill_game=not args.no_kill, force=args.force))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
