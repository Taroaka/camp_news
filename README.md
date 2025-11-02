# Camp News

キャンプブランドの Instagram アカウントを管理し、最新投稿をニュースとして収集するためのミニツールです。Streamlit 製のフロントエンドと、同じ機能を CLI から実行できる 2 本のスクリプトを用意しています。

## 主な機能
- Excel (`.xlsx`) からブランドの Instagram アカウント情報を読み込み、PostgreSQL に UPSERT（`instagram_user_id` が欠けている場合はユーザー名から自動取得可能）
- 登録済みアカウントの直近投稿（標準で 7 日以内）を instagrapi 経由で取得し、別テーブルへ保存
- 投稿を期間単位で束ねる「ニュースバッチ」を作成し、ドラフト本文やステータスを管理
- Streamlit アプリで「アカウント登録」「ニュース取得」「データ閲覧」をサイドバーから切り替え
- CLI スクリプト `import_accounts.py` / `fetch_news.py` によりバッチ運用も可能

## 動作環境
- Python 3.11 以上（3.12 で開発）
- PostgreSQL 15 以降を推奨
- Instagrapi がアクセス可能な Instagram アカウント（2FA 設定に応じて追加設定が必要な場合があります）

## 初期セットアップ
1. 仮想環境を作成し、依存関係をインストールします。
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
   > 既存環境からアップデートした場合も、新しい依存関係（sentence-transformers / faiss-cpu / openai / anthropic / google-generativeai 等）を取得するため再度実行してください。

2. `.env` ファイルを作成し、接続情報と認証情報を定義します（既に存在する場合は編集してください）。
   ```env
   DATABASE_URL=postgresql+psycopg2://user:password@localhost:5432/camp_news
   INSTAGRAM_USERNAME=your_instagram_username
   INSTAGRAM_PASSWORD=your_instagram_password
   INSTAGRAM_SESSIONID=your_instagram_sessionid   # 任意 (cookie から取得)
   INSTAGRAM_PROXY=http://user:pass@proxy.example.com:1234   # 任意
   INSTAGRAM_SETTINGS_PATH=.instagram/session.json           # 任意 (セッションキャッシュ保存先)
   INSTAGRAM_DELAY_MIN=1                                     # 任意 (遅延レンジ下限, 秒)
   INSTAGRAM_DELAY_MAX=3                                     # 任意 (遅延レンジ上限, 秒)
   OPENAI_API_KEY=sk-xxxx                                     # 任意 (OpenAI を使う場合)
   ANTHROPIC_API_KEY=sk-ant-xxxx                              # 任意 (Claude を使う場合)
   GOOGLE_API_KEY=ya29.xxx                                    # 任意 (Gemini を使う場合)
   ```
   - `DATABASE_URL` は必須です。
   - `INSTAGRAM_*` は Streamlit 画面や CLI オプションで入力することも可能です。Excel に `instagram_user_id` が含まれない場合は、ここで設定した認証情報を使って数値 ID を自動取得します。
   - セッション ID (`sessionid` cookie) を登録すると、Instagrapi のログイン成功率が向上します。ブラウザから Instagram にログイン後、開発者ツールの Application/Storage で `sessionid` の値を確認できます。
   - `INSTAGRAM_PROXY` を設定するとクライアントが指定プロキシ経由で通信します。アカウントごとに固定 IP を割り当てることでログインアラートを減らせます。
   - `INSTAGRAM_SETTINGS_PATH` を設定すると、ログイン後にセッション情報を保存し次回以降再利用します。
   - `INSTAGRAM_DELAY_MIN` / `INSTAGRAM_DELAY_MAX` を設定すると、API リクエスト間にランダムな遅延を挿入して実ユーザーに近い動きを再現します。
   - 認証情報を含むため、`.env` はリポジトリにコミットしないでください（`.gitignore` に登録済み）。

3. PostgreSQL に接続し、必要ならロールとデータベースを作成します。
   ```sql
   CREATE ROLE "user" WITH LOGIN PASSWORD 'password';
   CREATE DATABASE camp_news OWNER "user";
   ```

## Streamlit アプリの起動
`.env` の読み込みとテーブル初期化を自動で行うシェルスクリプトを用意しています。
```bash
chmod +x run_streamlit.sh    # 初回のみ
./run_streamlit.sh
```
スクリプトは次の処理を順番に実行します。
1. `.env` を読み込み、環境変数へエクスポート
2. `python -c "from camp_news.db import ensure_schema; ensure_schema()"` を実行してテーブルとカラムを整備
3. `streamlit run streamlit_app.py` を起動

`.env` を使わず手動で環境変数を設定している場合は、従来通り `streamlit run streamlit_app.py` を実行しても構いません。

### 画面の使い方
- **アカウント登録**: `brand_uuid` は必須、`instagram_user_id` か `instagram_username` のどちらかを指定してください。`instagram_user_id` が空の場合、入力された認証情報で instagrapi にログインし、ユーザー名から自動的に数値 ID を取得します。セッション ID を優先し、なければユーザー名とパスワードでログインします。
- アカウント登録ページでは、画面内の「instagram_user_id を自動取得する場合は認証情報を入力してください」セクションで、`.env` の内容を上書きしてログイン情報を指定できます。
- **ニュース取得**: 対象アカウントと取得日数を選択し、Instagrapi で取得した投稿を `instagram_posts` テーブルに保存します。既存の `instagram_media_id` は重複登録されません。`.env` に設定した `INSTAGRAM_PROXY` `INSTAGRAM_SETTINGS_PATH` `INSTAGRAM_DELAY_*` がある場合は自動で適用されます。`is_private=True` のアカウントは自動的にスキップされます。
- **データ閲覧**: DB に保存済みのアカウントと投稿を一覧表示できます。投稿数の上限スライダーで表示件数を調整し、テーブルの内容をその場で確認できます。また、同画面でニュースバッチの新規作成・編集・投稿紐づけ・ステータス更新が可能です。
- **自動ニュース生成**: 指定期間の投稿をもとに、ブランド担当Aと聞き手Bの 2〜3ターン会話台本を AI が生成し、新規ニュースバッチとして保存できます（OpenAI / Claude / Gemini のいずれかの API キーが必要）。Sentence-Transformers による類似度チェックで重複投稿を自動的に除外します。画像URLもプロンプトに含まれるため、会話内でビジュアルの言及が可能です。

## CLI スクリプト
Streamlit を使わずに同じ機能をバッチ実行できます。`.venv` をアクティベートした状態で利用してください。

### アカウント登録
```bash
python import_accounts.py path/to/accounts.xlsx
```
- Excel フォーマットは Streamlit 画面と同じです。
- `instagram_user_id` が空の場合は `.env` の Instagram 認証情報を使って数値 ID を自動取得します（`INSTAGRAM_SESSIONID` を優先使用）。
- テーブルが存在しない場合は自動的に作成されます。

### ニュース取得
```bash
python fetch_news.py --instagram-username YOUR_ID --instagram-password YOUR_PASS --days 7
```
- 認証情報はオプション未指定の場合 `.env` / 環境変数を参照します。`--instagram-sessionid` を指定するか `.env` に `INSTAGRAM_SESSIONID` を設定すると、セッションベースのログインを利用できます。
- 指定日数以内の投稿をまとめて保存し、処理件数を表示します。
- プロキシ・セッションキャッシュ・遅延を CLI でも利用したい場合は `.env` に `INSTAGRAM_PROXY`・`INSTAGRAM_SETTINGS_PATH`・`INSTAGRAM_DELAY_MIN/MAX` を設定してください。

## ニュースバッチ運用例
1. `fetch_news.py` あるいは Streamlit の「ニュース取得」で投稿を取得し、`instagram_posts` に蓄積。
2. 「データ閲覧」ページで対象期間を指定してニュースバッチを作成。
3. 自動抽出された投稿候補から必要なものを選択し、バッチに紐づけ（紐づけ済み投稿は `summarized` フラグが立ちます）。
4. バッチに対して LangChain などで生成したドラフト本文を貼り付け、ステータスを `reviewed`→`published` へ更新。
5. 必要に応じてバッチと紐づけ投稿をエクスポートし、配信や CMS 連携に利用します。

## 自動ニュース生成タブの使い方
1. `.env` に以下のいずれかの LLM キーを設定し、依存関係を最新にするため `pip install -r requirements.txt` を再実行してください。
   - `OPENAI_API_KEY` (例: GPT-4o-mini)
   - `ANTHROPIC_API_KEY` (Claude 3.5 Sonnet など)
   - `GOOGLE_API_KEY` (Gemini 1.5 Flash など)
   キーが複数ある場合はフォールバックしながら順番に利用します。
2. Streamlit の「自動ニュース生成」タブで期間・ブランド・最低いいね数などの条件を設定し、「AIでニュース案を生成」をクリック。
3. 投稿は Sentence-Transformers (`all-MiniLM-L6-v2`) によるコサイン類似度で重複チェックされ、除外された投稿と一致度も表示されます。画像URLもプロンプトに添付されるため、ビジュアルの特徴を会話に織り込めます。
4. 生成結果は Pydantic バリデーション済みの JSON として受け取り、A/B の会話プレビューと Markdown に整形した台本を確認できます。
5. 保存後は「データ閲覧」タブから加筆・ステータス更新が可能です。OGP 生成などはお好みで追加してください。
6. 自動生成時に参照した投稿の画像は一時ディレクトリにダウンロードされ、保存後に自動削除されます。必要であればその場でダウンロードできます。

## Instagrapi 利用時のベストプラクティス
- **プロキシの活用**: `INSTAGRAM_PROXY` を設定し、アカウントごとに固定 IP を用意するとログイン警告や rate limit を受けづらくなります。
- **ランダムディレイ**: `INSTAGRAM_DELAY_MIN` / `INSTAGRAM_DELAY_MAX` で `Client.delay_range` を設定し、実際のユーザー操作に近いリズムで API を呼び出します。
- **セッション再利用**: `INSTAGRAM_SETTINGS_PATH` にセッションファイルを保管しておくと、毎回のフルログインを避けられます。セッションが失効した際は自動で再ログインし、ファイルも更新されます。
- **sessionid の再利用**: ブラウザから取得した `INSTAGRAM_SESSIONID` があれば、即時にログインして API を呼び出せます。無効化された場合は自動的に通常ログインへ切り替わります。
- **LLM API キーの準備**: 自動ニュース生成を使う場合は `OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`GOOGLE_API_KEY` のいずれか（複数可）を設定するとフォールバック付きで安全に生成できます。

## Excel フォーマット
| 列名                | 型              | 必須 | 説明                                 |
|---------------------|-----------------|------|--------------------------------------|
| `brand_uuid`        | UUID            | ✔    | ブランドの識別子                     |
| `instagram_user_id` | 数値            | △    | Instagrapi が要求する数値のユーザー ID（未指定なら自動取得）|
| `instagram_username`| 文字列          | △    | 表示名として使われるユーザー名（自動取得時は必須） |
| `follower_count`    | 整数            | -    | 最新のフォロワー数                   |
| `is_private`        | true/false      | -    | 非公開アカウントなら `true`（投稿取得対象外） |

`brand_uuid` は UUID 形式を推奨していますが、任意の文字列を指定した場合でも同じ文字列から決定的に生成した UUID に変換されます。`instagram_user_id` はユーザー名ではなく数値 ID です。Excel で省略した場合は `instagram_username` を指定し、`.env` などで設定した認証情報を使って自動取得します。

## データベーススキーマ
- `instagram_accounts`
  - `brand_uuid` (UUID, unique)
  - `instagram_user_id` (String, unique)
  - `instagram_username`
  - `follower_count`
  - `created_at`, `updated_at`
- `instagram_posts`
  - `brand_uuid` (UUID, FK)
  - `instagram_media_id` (String, unique)
  - `caption`, `permalink`, `like_count`, `comment_count`, `media_type`
  - `taken_at`, `fetched_at`, `summarized`
- `instagram_news_batches`
  - `id` (UUID, PK)
  - `title`, `draft`, `status`
  - `period_start`, `period_end`
  - `created_by`, `created_at`, `updated_at`
- `news_batch_posts`
  - `news_batch_id` (UUID, FK)
  - `post_id` (INT, FK)
  - `added_at`

## 運用上の注意
- Instagram の仕様変更や 2FA 設定によっては、Instagrapi でのログインがブロックされることがあります。必要に応じて設定を調整してください。
- 投稿の取得は最大 50 件を対象にしており、日数指定でフィルタリングしています。件数を増やしたい場合は `camp_news/instagram_service.py` の `fetch_recent_posts` を調整してください。
- `camp_news.db.ensure_schema()` がテーブル作成と `instagram_posts.summarized` カラム追加を自動適用します。追加のスキーマ変更が必要な場合は手動で対応してください。

## ライセンス
本リポジトリは MIT License を想定しています。必要に応じて `LICENSE` ファイルを整備してください。
