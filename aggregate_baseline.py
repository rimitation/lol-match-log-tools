#!/usr/bin/env python3
"""Aggregate matches from riot-data/*.riot.json into baseline rows.

Reads the JSON files written by riot_fetch.py and writes
baseline_aggregates.json: per queue x lane averages (win rate, KDA,
CS/min, kill participation, vision/min, GD@15, ...) plus a champion
breakdown. Useful as a "before" baseline for tracking your own progress.

Usage:
  python aggregate_baseline.py [--datadir riot-data] [--out FILE]
                               [--before YYYY-MM-DD]
--before limits aggregation to matches before that date (UTC), e.g. the
day you started a new training routine. Default: all matches.
Queues: 420=ranked, 400/490=normal; others (ARAM/bot) counted but excluded.
"""
import argparse
import collections
import datetime
import glob
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument("--datadir", default="riot-data")
ap.add_argument("--out", default="baseline_aggregates.json")
ap.add_argument("--before", default=None,
                help="only matches before this date (YYYY-MM-DD, UTC)")
args = ap.parse_args()

CUTOFF = None
if args.before:
    CUTOFF = datetime.datetime.fromisoformat(args.before).replace(
        tzinfo=datetime.timezone.utc).timestamp() * 1000
LANE = {"TOP": "TOP", "JUNGLE": "JG", "MIDDLE": "MID", "BOTTOM": "ADC", "UTILITY": "SUP"}


def queue_of(qid):
    if qid == 420:
        return "ranked"
    if qid in (400, 490):
        return "normal"
    return "other"


groups = collections.defaultdict(lambda: collections.Counter())
champs = collections.defaultdict(collections.Counter)
remakes = []
total = 0
for path in glob.glob(os.path.join(args.datadir, "*.riot.json")):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    dv = data.get("derived", {})
    info = data.get("match", {}).get("info", {})
    if not dv.get("gameCreation") or (CUTOFF is not None and dv["gameCreation"] >= CUTOFF):
        continue
    q = queue_of(dv.get("queueId"))
    if q == "other":
        groups[("other", None)]["games"] += 1
        continue
    total += 1
    lane = LANE.get(dv.get("teamPosition"))
    dur_min = (dv.get("gameDurationSec") or 0) / 60
    me = next((p for p in info.get("participants", [])
               if p.get("championName") == dv.get("champion")
               and p.get("kills") == dv.get("kills")
               and p.get("deaths") == dv.get("deaths")), {})
    if info.get("gameDuration", 9999) < 300 or me.get("gameEndedInEarlySurrender"):
        remakes.append({"matchId": dv.get("matchId"),
                        "date": datetime.datetime.fromtimestamp(
                            dv["gameCreation"] / 1000).isoformat(),
                        "queue": q, "champion": dv.get("champion"),
                        "durationSec": info.get("gameDuration")})
    for key in [(q, None), (q, lane)]:
        g = groups[key]
        g["games"] += 1
        g["wins"] += 1 if dv.get("win") else 0
        g["kills"] += dv.get("kills", 0)
        g["deaths"] += dv.get("deaths", 0)
        g["assists"] += dv.get("assists", 0)
        g["cs"] += dv.get("cs", 0)
        g["minutes"] += dur_min
        g["teamKills"] += dv.get("teamKills", 0)
        g["vision"] += dv.get("visionScore", 0) or 0
        at = dv.get("at15") or {}
        if at.get("goldDiff") is not None:
            g["gd15_sum"] += at["goldDiff"]
            g["gd15_n"] += 1
            g["lv15_sum"] += at.get("levelDiff", 0)
            g["cs15_sum"] += at.get("csDiff", 0)
    c = champs[(q, dv.get("champion"))]
    c["games"] += 1
    c["wins"] += 1 if dv.get("win") else 0

rows = []
for (q, lane), g in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
    if q == "other":
        continue
    n = g["games"]
    rows.append({
        "queue": q, "lane": lane, "games": n,
        "wins": g["wins"], "losses": n - g["wins"],
        "winRate": round(100 * g["wins"] / n, 1),
        "kills": round(g["kills"] / n, 2),
        "deaths": round(g["deaths"] / n, 2),
        "assists": round(g["assists"] / n, 2),
        "csPerMin": round(g["cs"] / g["minutes"], 2) if g["minutes"] else None,
        "killParticipation": round(100 * (g["kills"] + g["assists"]) / g["teamKills"])
        if g["teamKills"] else None,
        "visionPerMin": round(g["vision"] / g["minutes"], 2) if g["minutes"] else None,
        "gd15Avg": round(g["gd15_sum"] / g["gd15_n"]) if g["gd15_n"] else None,
        "levelDiff15Avg": round(g["lv15_sum"] / g["gd15_n"], 2) if g["gd15_n"] else None,
        "csDiff15Avg": round(g["cs15_sum"] / g["gd15_n"], 1) if g["gd15_n"] else None,
        "gd15Games": g["gd15_n"],
    })

out = {
    "computedAt": datetime.datetime.now().isoformat(),
    "cutoff": (f"matches before {args.before} (UTC)" if args.before else "all matches"),
    "baselineMatches": total,
    "excludedOtherQueueGames": groups[("other", None)]["games"],
    "remakes": remakes,
    "rows": rows,
    "champions": [{"queue": q, "champion": c, "games": v["games"], "wins": v["wins"]}
                  for (q, c), v in sorted(champs.items(), key=lambda kv: -kv[1]["games"])],
}
with open(args.out, "w", encoding="utf-8") as fh:
    json.dump(out, fh, ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
