#!/usr/bin/env python3
"""Parse a League of Legends .rofl replay file's metadata (statsJson).

The .rofl payload (game simulation stream) is proprietary and is NOT parsed.
Only the JSON metadata block (end-of-game stats for all 10 players) is read.

Usage:
    python3 parse_rofl.py <file.rofl> --player YourName [--outdir DIR]

Outputs:
    <stem>.raw.json      full metadata + statsJson, untouched
    <stem>.summary.json  hub-ready computed summary for the target player
    <stem>.summary.md    human-readable summary
"""
import argparse
import json
import struct
import sys
from pathlib import Path


def extract_metadata(data: bytes) -> dict:
    """Locate and parse the metadata JSON inside a .rofl file.

    Strategy 1: header length table. After the 4-byte magic, 2 bytes and the
    256-byte signature block, a 26-byte length table starts at offset 262;
    little-endian u32 at table[6:10] = metadata offset, table[10:14] = length.
    Strategy 2 (fallback): scan for a JSON object containing "statsJson".
    """
    if data[:4] != b"RIOT":
        raise ValueError("not a .rofl file (missing RIOT magic)")

    # Strategy 1: header offsets
    try:
        table = data[262:288]
        if len(table) == 26:
            meta_off, meta_len = struct.unpack_from("<II", table, 6)
            raw = data[meta_off:meta_off + meta_len]
            meta = json.loads(raw.decode("utf-8"))
            if isinstance(meta, dict) and "statsJson" in meta:
                return meta
    except Exception:
        pass

    # Strategy 2: scan for the metadata JSON
    for marker in (b'"statsJson"', b'"gameLength"'):
        idx = data.find(marker)
        if idx == -1:
            continue
        start = data.rfind(b"{", 0, idx)
        while start != -1:
            try:
                text = data[start:start + 2_000_000].decode("utf-8", errors="strict")
                obj, _ = json.JSONDecoder().raw_decode(text)
                if isinstance(obj, dict) and "statsJson" in obj:
                    return obj
            except Exception:
                pass
            start = data.rfind(b"{", 0, start)
    raise ValueError("metadata JSON not found in file")


def num(row: dict, *keys: str) -> float:
    for k in keys:
        if k in row and row[k] is not None:
            try:
                return float(row[k])
            except (TypeError, ValueError):
                continue
    return 0.0


def txt(row: dict, *keys: str) -> str:
    for k in keys:
        if k in row and row[k]:
            return str(row[k])
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--player", required=True,
                    help="target summoner name (game name part of the Riot ID)")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()

    path = Path(args.file)
    data = path.read_bytes()
    meta = extract_metadata(data)

    stats = json.loads(meta["statsJson"])
    if not isinstance(stats, list) or len(stats) != 10:
        print(f"warning: statsJson has {len(stats) if isinstance(stats, list) else 'non-list'} rows", file=sys.stderr)

    outdir = Path(args.outdir) if args.outdir else path.parent
    outdir.mkdir(parents=True, exist_ok=True)
    stem = path.stem

    raw_path = outdir / f"{stem}.raw.json"
    raw_path.write_text(json.dumps({"metadata": meta, "stats": stats}, ensure_ascii=False, indent=1), encoding="utf-8")

    def name_of(row):
        return txt(row, "RIOT_ID_GAME_NAME", "NAME", "SUMMONER_NAME")

    target = None
    for row in stats:
        if name_of(row).lower() == args.player.lower():
            target = row
            break
    if target is None:
        print(f"target player '{args.player}' not found; players: {[name_of(r) for r in stats]}", file=sys.stderr)
        return 2

    team = num(target, "TEAM")
    allies = [r for r in stats if num(r, "TEAM") == team]
    game_len_s = num(meta, "gameLength") / 1000.0 if num(meta, "gameLength") > 10000 else num(meta, "gameLength")
    if game_len_s == 0:
        game_len_s = num(target, "TIME_PLAYED")
    mins = game_len_s / 60.0 if game_len_s else 0

    def ssum(rows, *keys):
        return sum(num(r, *keys) for r in rows)

    me = {
        "champion": txt(target, "SKIN"),
        "win": txt(target, "WIN") in ("Win", "true", "True"),
        "kills": num(target, "CHAMPIONS_KILLED"),
        "deaths": num(target, "NUM_DEATHS"),
        "assists": num(target, "ASSISTS"),
        "team_kills": ssum(allies, "CHAMPIONS_KILLED"),
        "cs": num(target, "MINIONS_KILLED") + num(target, "NEUTRAL_MINIONS_KILLED"),
        "gold": num(target, "GOLD_EARNED"),
        "team_gold": ssum(allies, "GOLD_EARNED"),
        "damage_champions": num(target, "TOTAL_DAMAGE_DEALT_TO_CHAMPIONS"),
        "team_damage_champions": ssum(allies, "TOTAL_DAMAGE_DEALT_TO_CHAMPIONS"),
        "team_deaths": ssum(allies, "NUM_DEATHS"),
        "vision_score": num(target, "VISION_SCORE"),
        "team_vision_score": ssum(allies, "VISION_SCORE"),
        "wards_placed_all": num(target, "WARD_PLACED"),
        "wards_killed": num(target, "WARD_KILLED"),
        "control_wards_bought": num(target, "VISION_WARDS_BOUGHT_IN_GAME"),
        "solo_kills": num(target, "SOLO_KILLS"),
        "first_blood_kill": num(target, "FIRST_BLOOD_KILL"),
        "first_blood_assist": num(target, "FIRST_BLOOD_ASSIST"),
        "objectives_stolen": num(target, "OBJECTIVES_STOLEN"),
        "total_dead_seconds": num(target, "TOTAL_TIME_SPENT_DEAD"),
    }
    derived = {}
    if mins:
        derived["cs_per_min"] = round(me["cs"] / mins, 2)
        derived["dpm"] = round(me["damage_champions"] / mins, 1)
        derived["vision_per_min"] = round(me["vision_score"] / mins, 2)
    if me["team_kills"]:
        derived["kill_participation_pct"] = round(100.0 * (me["kills"] + me["assists"]) / me["team_kills"], 1)
    if me["team_damage_champions"]:
        derived["damage_share_pct"] = round(100.0 * me["damage_champions"] / me["team_damage_champions"], 1)
    if me["team_gold"]:
        derived["gold_share_pct"] = round(100.0 * me["gold"] / me["team_gold"], 1)
    if me["team_deaths"]:
        derived["death_share_pct"] = round(100.0 * me["deaths"] / me["team_deaths"], 1)
    if me["team_vision_score"]:
        derived["vision_share_pct"] = round(100.0 * me["vision_score"] / me["team_vision_score"], 1)
    if game_len_s:
        derived["dead_time_pct"] = round(100.0 * me["total_dead_seconds"] / game_len_s, 1)

    summary = {
        "file": path.name,
        "game_length_sec": round(game_len_s, 1),
        "game_version": txt(meta, "gameVersion"),
        "player": name_of(target),
        "raw": me,
        "derived": derived,
        "all_stat_keys_of_target": sorted(target.keys()),
    }
    sum_path = outdir / f"{stem}.summary.json"
    sum_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = [
        f"# {path.name}",
        f"- 試合時間: {int(game_len_s // 60)}:{int(game_len_s % 60):02d} / バージョン: {summary['game_version']}",
        f"- {name_of(target)}（{me['champion']}）: {'勝利' if me['win'] else '敗北'} "
        f"{int(me['kills'])}/{int(me['deaths'])}/{int(me['assists'])}",
        f"- 生の値: {json.dumps(me, ensure_ascii=False)}",
        f"- 計算値: {json.dumps(derived, ensure_ascii=False)}",
        f"- 対象プレイヤーの全スタッツキー: {', '.join(summary['all_stat_keys_of_target'])}",
    ]
    (outdir / f"{stem}.summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"OK: {sum_path}")
    print(json.dumps(derived, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
