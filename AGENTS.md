# `HibiRhythm`（日々リズム）プロジェクト専用 AGENTS.md

## 1. プロジェクト概要

1. **名称**：日々リズム（フォルダ名：`HibiRhythm`）
2. **目的**：睡眠（Notion「健康記録」「睡眠セッション」）とPC利用時間（ActivityWatch）を1日単位で統合し、濱田くんが選んだ相手へ共有できる合言葉つきの静的サイトとして GitHub Pages へ公開する。
   - リポジトリは公開されるため、共有相手の属性や健康状態など、個人の事情が分かる記述をリポジトリ内の文書・コメント・コミットメッセージへ書かないこと。
3. **正本仕様書**：`C:\Project\HibiRhythm\project_context.md`。作業前に必ず読むこと。

## 2. Git 管理

1. 独立した Git リポジトリ（ブランチ：`main`）。Git 操作・ビルド・テストは必ず `C:\Project\HibiRhythm` へ移動してから実行する。
2. GitHub のリポジトリは**公開**である。`main` に置いてよいのはプログラムと説明書だけ。
3. `gh-pages` ブランチは `pipeline/deploy.py` だけが書き換える。手作業でコミットや push をしない。

## 3. 絶対に守ること（個人の健康記録を扱うため）

1. `data/`、`dist/`、`dist.tmp/`、`dist-sample/`、`dist-sample.tmp/`、`.env`、`.state/` をコミットしない。`.gitignore` からこれらを外さない。
2. 実際の記録（日付ごとの睡眠・PC時間・アプリ名・Notionのメモ）を、テスト、フィクスチャ、ドキュメント、コミットメッセージ、チャットへの貼り付けに使わない。テストは合成データだけで書く。
3. 合言葉（`SITE_PASSPHRASE`）と Notion のシークレット（`NOTION_TOKEN`）を、ソース・ログ・ドキュメント・チャットへ書かない。表示もしない。
4. `pipeline.deploy`（`--dry-run` なし）と `pipeline.daily` は、公開中のサイトを即座に書き換える外部公開操作である。濱田くんの明示的な指示があるときだけ実行する。確認には `pipeline.deploy --dry-run` を使う。
5. 暗号形式は `pipeline/encrypt.py` と `site/app.js` の `decrypt` が対になっている。片方だけを変更しない。合言葉の前後から除く文字（`EDGE_CHARS` と `EDGE`）、値が分かっているかの判定（`merge.py` の `sleep_range`・`pc_state` と `app.js` の `sleepRange`・`pcKind`）も同じく対である。
6. 判定できない値・記録のない値は記録しない（ActivityWatch が起動していなかった時間、記録なし・未同期・未取得の睡眠など）。0や推測で補わない。PCは記録できた時間だけを残し、睡眠とPCの両方が分からない日はレコードを作らない。睡眠時間は Notion の暦日集計をそのまま使い、再計算しない。
7. PC活動はアプリ名と時間だけを扱う。ウィンドウタイトル・URL・入力内容を取り込む変更をしない。
8. Notion へは読み取りだけを行う。書き込み処理を追加しない。
9. 画面（`site/`）に外部のスクリプト・フォント・解析タグを追加しない。`index.html` の Content-Security-Policy を緩めない。`noindex` を外さない（検索除外はこれだけが効いている）。
10. 公開するファイルを増やすときは `pipeline/config.py` の `STATIC_FILES` に足す。`pipeline/deploy.py` の `inspect`（公開前の検査）を緩めたり、迂回したりしない。
11. 画面で合言葉を `sessionStorage` などへ自動保存しない。保存は「この端末に記憶する」を選んだときの `localStorage` だけ。

## 4. 主要なファイル

- `pipeline/config.py`：パスと設定値、`.env` の読み込み
- `pipeline/collect_pc.py`：`C:\Project\ActivityWarch\activitywatch_to_json.py` をその venv で実行して PC 集計を受け取る
- `pipeline/collect_sleep.py`：Notion API から2つのデータソースを読み取る
- `pipeline/merge.py`：1日1レコードへの統合と値の検証
- `pipeline/encrypt.py`：PBKDF2-SHA256（60万回）→ AES-256-GCM
- `pipeline/build.py`：収集 → 統合 → 検証 → 暗号化 → `dist/` 生成
- `pipeline/deploy.py`：`dist/` の写しを検査し、`gh-pages` へ履歴なしの単一コミットで force push
- `pipeline/daily.py`：自動実行の入口（ビルド成功時のみ公開）
- `pipeline/sample.py`：画面確認用の合成データ
- `site/`：画面（`index.html`、`app.js`、`style.css`、`icon.svg`（タブ・ブックマーク用アイコン）、`robots.txt`）
- `tests/test_pipeline.py`：統合・検証・暗号化・Notion行の解釈のテスト
- `run_daily.ps1`、`register_task.ps1`：Windows タスク（`HibiRhythm-Daily`、毎日 14:00）用

## 5. 実行コマンド

Python は `C:\Project\HibiRhythm\.venv\Scripts\python.exe`（3.12）。依存は `cryptography` と `tqdm`。

1. テスト：
   `Set-Location "C:\Project\HibiRhythm"; & ".\.venv\Scripts\python.exe" -X utf8 -m unittest discover -s tests`
2. 合成データでビルド（画面確認用・公開不可。出力先は `dist-sample/`）：
   `Set-Location "C:\Project\HibiRhythm"; & ".\.venv\Scripts\python.exe" -X utf8 -m pipeline.build --sample`
3. 実データでビルド（直近14日を取り直す。`--since YYYY-MM-DD` で過去分）：
   `Set-Location "C:\Project\HibiRhythm"; & ".\.venv\Scripts\python.exe" -X utf8 -m pipeline.build`
4. 公開内容の確認（送信しない）：
   `Set-Location "C:\Project\HibiRhythm"; & ".\.venv\Scripts\python.exe" -X utf8 -m pipeline.deploy --dry-run`
5. 画面のローカル確認：ビルド後に `dist/` を `http://127.0.0.1:8765/` で配信する（`C:\Project\.claude\launch.json` の `hibi-rhythm-preview`）。合成データは `dist-sample/` を `http://127.0.0.1:8766/` で配信する（同 `hibi-rhythm-sample`）。

## 6. 関連プロジェクトと同期対象

1. PC 集計の正本は `C:\Project\ActivityWarch` にある。集計ロジックを本プロジェクトへ複製しない。JSON の項目を変えるときは `activitywatch_to_json.py` と `pipeline/merge.py` を同時に直す。
2. 本プロジェクトは XO の仕様書同期（ミラー：`C:\Project\XObsidian\Topics\HibiRhythm\project_context.md`）、`add_update.py`（`--project HibiRhythm`）、Gemini Book（ID：`HibiRhythm`）に登録済み。ルートの一括 push / pull バッチ（`push_all_to_github.bat` / `pull_all_from_github.bat`）にも8件目として登録済み。
3. Gemini Book のバンドルは `.json` を含めず、`data/`・`dist/`・`dist-sample/`・`.state/`・`.env` を除外している（`XObsidian\sync_gemini_book.py` の `exclude_dirs`）。記録を含むファイルの種類やフォルダを増やすときは、この除外も合わせて直す。
4. XO 側の関連ノート：`Topics\HibiRhythm\Update_History.md`（履歴）、`Topics\HibiRhythm\Knowledge_Stock.md`（知見）、`reviews\`（レビュー記録）。
