# lol-match-log-tools

League of Legendsの自分の試合データをローカルに蓄積・集計するための小さなツール集です。
AIコーチング実験（自分の試合を記録して振り返る）の基盤として作りました。

## ツール一覧

| ファイル | 役割 |
|---|---|
| `riot_fetch.py` | Riot API（match-v5）から自分の試合詳細＋タイムラインを取得し、1試合1JSONで保存。GD@15（15分時点の対面ジャングラーとのゴールド差）などの派生指標も計算 |
| `aggregate_baseline.py` | 保存済みJSONをキュー×レーン別に集計（勝率・KDA・CS/分・KP・視界/分・GD@15平均など）。「改善前のベースライン」作りに |
| `parse_rofl.py` | `.rofl`リプレイファイルのメタデータ（試合後スタッツJSON）を読み取り、要約を出力 |
| `replay_capture.py` | クライアントにリプレイを再生させ、指定時刻（既定10:00/15:00/20:00）の全10人の状態とイベント一覧を保存（Windows専用・実験的） |

## 必要なもの

- Python 3.10以上
- `pip install -r requirements.txt`（requestsのみ）
- Riot APIキー（`riot_fetch.py`使用時）

## Riot APIキーについて

[developer.riotgames.com](https://developer.riotgames.com/) で取得してください。

- 開発用キー（Development API Key）は24時間で失効します。403エラーが出たら再生成してください
- 継続利用する場合は Personal API Key の申請を推奨します（審査に数日〜2週間程度）
- キーは個人・非商用利用の範囲で、Riotの規約に従って使ってください
- キーの置き場所（いずれか）: スクリプトと同じフォルダの `riot_api_key.txt`、環境変数 `RIOT_API_KEY`、`--key-file` 引数
- **キーはコードや出力JSONに書き込まれません。** `riot_api_key.txt` は `.gitignore` 済みです。絶対にコミット・共有しないでください

なお、現在の実装はJPサーバー（asiaリージョン / jp1プラットフォーム）前提です。
他リージョンで使う場合は `riot_fetch.py` 冒頭の `REGIONAL` / `PLATFORM` を書き換えてください。

## 使い方

```bash
# 試合データの取得（未取得分だけ追加取得。100件ずつページングします）
python riot_fetch.py --riot-id "YourName#JP1"

# 直近7日分だけに絞る場合
python riot_fetch.py --riot-id "YourName#JP1" --days 7

# ベースライン集計（riot-data/ を読んで baseline_aggregates.json を出力）
python aggregate_baseline.py

# 特定日より前の試合だけを集計（例: 練習法を変えた日を境にする）
python aggregate_baseline.py --before 2026-12-09
```

Windowsでは `run_riot.bat --riot-id "YourName#JP1"` でも実行できます。

保存されるJSONは `riot-data/<matchId>.riot.json` で、`match`（試合詳細）、
`timeline`（タイムライン）、`derived`（自分の派生指標）の3部構成です。
他プレイヤーのIDも含まれるため、**公開リポジトリにコミットしないでください**（`.gitignore` 済み）。

### parse_rofl.py

```bash
python parse_rofl.py <file.rofl> --player YourName
```

`.rofl` のメタデータブロックだけを読みます（試合シミュレーション部分は解析しません）。
`<stem>.raw.json` / `<stem>.summary.json` / `<stem>.summary.md` を出力します。

### replay_capture.py（実験的）

Leagueクライアントを起動・ログインした状態で実行します。

```bash
python replay_capture.py [--times 600,900,1200] [--metadata-only]
```

既定ではキャプチャ後にゲームプロセスを終了します（`--no-kill` で無効化）。
**プレイ中には実行しないでください。** LCUのリプレイ用エンドポイントは
クライアントのバージョンで変わるため、実機で動かない可能性があります。
`build_exe.bat` でPyInstallerによるexe化もできます。

## ライセンス

MIT License（[LICENSE](LICENSE)）

本ツールはRiot Gamesとは無関係の非公式ツールです。
League of LegendsおよびRiot GamesはRiot Games, Inc.の商標です。
