#!/usr/bin/env python3
"""Fetch the user's own LoL match data from the Riot API (match-v5).

Runs on the user's PC. The API key never leaves the PC:
  - read from --key-file, else env RIOT_API_KEY, else riot_api_key.txt
    next to this script. The key is never printed or written to output.

For each recent match not yet downloaded, saves one JSON file:
  <matchId>.riot.json  = { match: <match-v5 detail>, timeline: <timeline>,
                           derived: <computed summary for the target player> }
Also saves rank_snapshot.json (current solo/flex rank + LP) once per run.

Usage:
  python riot_fetch.py --riot-id "YourName#TAG" [--count 20]
                       [--outdir DIR] [--days 7]

Development keys expire after 24 hours; a 403 usually means the key
expired and must be regenerated on developer.riotgames.com.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

try:
    import requests
except ImportError:
    print("requests is required: pip install requests", file=sys.stderr)
    raise SystemExit(1)

REGIONAL = "https://asia.api.riotgames.com"   # account-v1, match-v5 (JP/KR)
PLATFORM = "https://jp1.api.riotgames.com"    # summoner-v4, league-v4


def load_key(key_file: str | None) -> str:
    if key_file:
        return Path(key_file).read_text(encoding="utf-8").strip()
    env = os.environ.get("RIOT_API_KEY", "").strip()
    if env:
        return env
    default = Path(__file__).parent / "riot_api_key.txt"
    if default.exists():
        return default.read_text(encoding="utf-8").strip()
    raise SystemExit("API key not found: put it in riot_api_key.txt next to "
                     "this script, or set RIOT_API_KEY, or pass --key-file.")


class Riot:
    def __init__(self, key: str):
        self.s = requests.Session()
        self.s.headers["X-Riot-Token"] = key

    def get(self, url: str):
        for attempt in range(4):
            r = self.s.get(url, timeout=30)
            if r.status_code == 200:
                return r.json()
            if r.status_code == 429:
                wait = int(r.headers.get("Retry-After", "5"))
                print(f"  rate limited, waiting {wait}s")
                time.sleep(wait + 1)
                continue
            if r.status_code == 403:
                raise SystemExit("403 Forbidden: the API key is invalid or "
                                 "expired (development keys expire after 24h). "
                                 "Regenerate it on developer.riotgames.com.")
            if r.status_code == 404:
                return None
            print(f"  HTTP {r.status_code} for {url}, retry {attempt + 1}")
            time.sleep(3)
        raise SystemExit(f"failed after retries: {url}")


def frame_at(frames, target_ms: int):
    best = None
    for f in frames:
        if best is None or abs(f["timestamp"] - target_ms) < abs(best["timestamp"] - target_ms):
            best = f
    return best


def derive(match: dict, timeline: dict, puuid: str) -> dict:
    info = match.get("info", {})
    parts = info.get("participants", [])
    me = next((p for p in parts if p.get("puuid") == puuid), None)
    if me is None:
        return {}
    my_team = me.get("teamId")
    enemy_jg = next((p for p in parts
                     if p.get("teamId") != my_team and p.get("teamPosition") == "JUNGLE"), None)
    d = {
        "matchId": match.get("metadata", {}).get("matchId"),
        "gameCreation": info.get("gameCreation"),
        "gameDurationSec": info.get("gameDuration"),
        "queueId": info.get("queueId"),
        "champion": me.get("championName"),
        "teamPosition": me.get("teamPosition"),
        "win": me.get("win"),
        "kills": me.get("kills"), "deaths": me.get("deaths"), "assists": me.get("assists"),
        "cs": (me.get("totalMinionsKilled", 0) + me.get("neutralMinionsKilled", 0)),
        "goldEarned": me.get("goldEarned"),
        "damageToChampions": me.get("totalDamageDealtToChampions"),
        "visionScore": me.get("visionScore"),
        "wardsPlaced": me.get("wardsPlaced"),
        "wardsKilled": me.get("wardsKilled"),
        "controlWardsBought": me.get("visionWardsBoughtInGame"),
        "soloKills": (me.get("challenges") or {}).get("soloKills"),
        "firstBloodKill": me.get("firstBloodKill"),
        "firstBloodAssist": me.get("firstBloodAssist"),
        "totalTimeSpentDead": me.get("totalTimeSpentDead"),
        "teamKills": sum(p.get("kills", 0) for p in parts if p.get("teamId") == my_team),
    }
    # --- timeline-derived: GD@15 etc. and the epic event list ---
    tinfo = (timeline or {}).get("info", {})
    frames = tinfo.get("frames", [])
    if frames and enemy_jg is not None:
        f15 = frame_at(frames, 900_000)
        if f15 is not None:
            pf = f15["participantFrames"]
            a = pf.get(str(me["participantId"]), {})
            b = pf.get(str(enemy_jg["participantId"]), {})
            if a and b:
                d["at15"] = {
                    "frameTimestampMs": f15["timestamp"],
                    "goldDiff": a.get("totalGold", 0) - b.get("totalGold", 0),
                    "levelDiff": a.get("level", 0) - b.get("level", 0),
                    "csDiff": (a.get("minionsKilled", 0) + a.get("jungleMinionsKilled", 0))
                              - (b.get("minionsKilled", 0) + b.get("jungleMinionsKilled", 0)),
                    "enemyJungler": enemy_jg.get("championName"),
                }
    events = []
    for f in frames:
        for e in f.get("events", []):
            if e.get("type") == "ELITE_MONSTER_KILL":
                events.append({
                    "timestampMs": e.get("timestamp"),
                    "monsterType": e.get("monsterType"),
                    "monsterSubType": e.get("monsterSubType"),
                    "killerId": e.get("killerId"),
                    "killerTeamId": e.get("killerTeamId"),
                })
    d["epicEvents"] = events
    # involved kills before 15:00 (kill or assist), from timeline events
    inv = 0
    for f in frames:
        for e in f.get("events", []):
            if e.get("type") == "CHAMPION_KILL" and e.get("timestamp", 0) < 900_000:
                if e.get("killerId") == me["participantId"] or \
                        me["participantId"] in (e.get("assistingParticipantIds") or []):
                    inv += 1
    d["involvedKillsBefore15"] = inv
    return d


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--riot-id", required=True,
                    help="your Riot ID, e.g. \"YourName#JP1\"")
    ap.add_argument("--count", type=int, default=100,
                    help="match ids per page (API max 100); pages are followed "
                         "until a page contains no new matches")
    ap.add_argument("--days", type=int, default=None, help="only matches from the last N days")
    ap.add_argument("--outdir", default=str(Path(__file__).parent / "riot-data"))
    ap.add_argument("--key-file", default=None)
    args = ap.parse_args()

    api = Riot(load_key(args.key_file))
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    name, _, tag = args.riot_id.partition("#")
    cache_path = Path(__file__).parent / "puuid_cache.json"
    puuid = None
    if cache_path.exists():
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
        puuid = cache.get(args.riot_id)
    if not puuid:
        acct = api.get(f"{REGIONAL}/riot/account/v1/accounts/by-riot-id/"
                       f"{requests.utils.quote(name)}/{requests.utils.quote(tag or 'JP1')}")
        puuid = acct["puuid"]
        cache_path.write_text(json.dumps({args.riot_id: puuid}), encoding="utf-8")
    print(f"puuid resolved for {args.riot_id}")

    # rank snapshot (best effort)
    try:
        entries = api.get(f"{PLATFORM}/lol/league/v4/entries/by-puuid/{puuid}") or []
        snap = {"fetchedAt": int(time.time()), "entries": entries}
        (outdir / "rank_snapshot.json").write_text(
            json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
        print("rank snapshot saved")
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print(f"rank snapshot skipped: {e}")

    # Page through match ids until a whole page is already downloaded,
    # so a day with more matches than one page never leaves a gap.
    ids = []
    start = 0
    for _page in range(10):  # safety cap: 10 pages x 100 = 1000 matches
        url = (f"{REGIONAL}/lol/match/v5/matches/by-puuid/{puuid}/ids"
               f"?start={start}&count={args.count}")
        if args.days:
            start_time = int(time.time()) - args.days * 86400
            url += f"&startTime={start_time}"
        page = api.get(url) or []
        if not page:
            break
        ids.extend(page)
        if all((outdir / f"{mid}.riot.json").exists() for mid in page):
            break
        start += len(page)
        time.sleep(0.2)
    print(f"{len(ids)} match ids")
    new = 0
    for mid in ids:
        out_path = outdir / f"{mid}.riot.json"
        if out_path.exists():
            continue
        match = api.get(f"{REGIONAL}/lol/match/v5/matches/{mid}")
        time.sleep(0.2)
        timeline = api.get(f"{REGIONAL}/lol/match/v5/matches/{mid}/timeline")
        payload = {"match": match, "timeline": timeline,
                   "derived": derive(match or {}, timeline or {}, puuid)}
        out_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        new += 1
        dv = payload["derived"]
        print(f"saved {mid}: {dv.get('champion')} "
              f"{dv.get('kills')}/{dv.get('deaths')}/{dv.get('assists')} "
              f"win={dv.get('win')} GD@15={dv.get('at15', {}).get('goldDiff')}")
        time.sleep(0.2)
    print(f"done: {new} new, {len(ids) - new} already had")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
