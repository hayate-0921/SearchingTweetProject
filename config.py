import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class TwitterAuth:
    api_key: str
    api_secret: str
    access_token: str
    access_secret: str
    bearer_token: str



def load_twitter_auth(suffix: str | None = None) -> TwitterAuth:
    """
    環境変数から Twitter API 認証情報を読み込み、
    必須情報がすべて揃っていることを保証したうえで
    TwitterAuth オブジェクトとして返す。

    本関数は、以下 2 つの運用形態に対応する。

    1. 単一アカウント運用（suffix=None の場合）
       環境変数名はサフィックスを持たず、以下を参照する。

         - API_KEY
         - API_SECRET
         - ACCESS_TOKEN
         - ACCESS_SECRET
         - BEARER_TOKEN

    2. 複数アカウント運用（suffix に識別子を指定する場合）
       環境変数名の末尾に、意味を持つ識別用サフィックスを付与する。

       例: suffix="COVER" の場合

         - API_KEY_COVER
         - API_SECRET_COVER
         - ACCESS_TOKEN_COVER
         - ACCESS_SECRET_COVER
         - BEARER_TOKEN_COVER

    `os.getenv()` の戻り値は仕様上 `str | None` であるため、
    本関数では内部ヘルパー関数を用いて
    「必ず str を返す」ことを型・実行時の両面で保証する。

    Args:
        suffix (str | None):
            環境変数名の末尾に付与する識別子。
            None を指定した場合はサフィックスなしの環境変数名を使用する。

    Returns:
        TwitterAuth:
            すべての認証情報が `str` 型として揃った状態の
            TwitterAuth オブジェクト。

    Raises:
        ValueError:
            以下のいずれかに該当する場合に送出される。
            - suffix が空文字列で指定された場合
            - 必要な環境変数が未定義、または空文字である場合

            設定ミスや設定漏れをアプリケーション起動時に
            即座に検出することを目的とする。
    """

    if suffix == "":
        raise ValueError("suffix に空文字列は指定できません。")

    suffix_part = f"_{suffix}" if suffix is not None else ""

    def require_env(name: str) -> str:
        """
        必須環境変数を取得し、値が存在しない場合は例外を送出する。

        Args:
            name (str):
                取得対象の環境変数名。

        Returns:
            str:
                環境変数の値。
                正常終了時、この戻り値は必ず str 型である。

        Raises:
            ValueError:
                環境変数が未定義、または空文字の場合。
        """
        value = os.getenv(name)
        if value is None or value == "":
            raise ValueError(f"環境変数 {name} が設定されていません。")
        return value

    api_key = require_env(f"API_KEY{suffix_part}")
    api_secret = require_env(f"API_SECRET{suffix_part}")
    access_token = require_env(f"ACCESS_TOKEN{suffix_part}")
    access_secret = require_env(f"ACCESS_SECRET{suffix_part}")
    bearer_token = require_env(f"BEARER_TOKEN{suffix_part}")

    return TwitterAuth(
        api_key=api_key,
        api_secret=api_secret,
        access_token=access_token,
        access_secret=access_secret,
        bearer_token=bearer_token,
    )



# アカウントごとに異なる定数
KEYWORDS = ["cover", "covered", "歌ってみた", "カバー"]     # 検索キーワード（「カバー」は 2026-11-21 追加: 「〇〇カバー」表記の告知を取りこぼしていたため）

KEYWORDS_COVER = ["cover", "covered", "歌ってみた", "カバー"]         # COVERアカウント用検索キーワード
KEYWORDS_ORIGINAL = ["オリジナル曲", "original"] # ORIGINALアカウント用検索キーワード
KEYWORDS_STREAM = ["カラオケ", "歌枠"]           # STREAMアカウント用検索キーワード

EXCLUDE_KEYWORDS = ["万再生", "万回再生", "short", "shorts"]   # 除外キーワード

# 全体共通定数
MAX_USERS_PER_SEARCH = 10                        # 一度に検索するユーザー数
RETWEET_MAX_ATTEMPTS = 3                        # 個別の理由（投稿の削除など）で失敗したリツイートを試す回数（1 実行につき 1 回）
LOOKBACK_DAYS = 1                               # 遡る日数
RETWEET_LIMIT = 30                               # 1回の実行あたりのリツイート上限（超えた分は翌日に回す。暴走防止の安全装置）
MAX_TWEETS_PER_SEARCH = 100                     # 1 リクエストで取得する件数（続きのページも読む。料金は件数のみで決まる）
MAX_PAGES_PER_SEARCH = 10                       # 1 クエリでたどるページ数の上限（想定外の大量ヒット時の費用対策）
MAX_LOOKBACK_DAYS = 7                           # 前回の実行から遡る最大日数（検索 API の上限が 7 日）

# ------------------------------------------------------------
# Phase 3: YouTube を起点にした取りこぼし対策
# ------------------------------------------------------------
# タレントの YouTube チャンネルの RSS（API キー不要・無料）から歌ってみたを見つけ、
# 通常の検索で告知が見つからなかった動画について、X で本人の告知を探し直す。
# チャンネルの対応表 data/youtube_channels.json は build_youtube_channels.py で作る。
YOUTUBE_FALLBACK_ENABLED = True
# 歌ってみたと判定する動画タイトルの語（大文字小文字を区別しない正規表現）。
# 「ver.」は「QUEEN/Kanaria ver.」のようにカバーを表す表記のため含める。ただし「Ver.3.4」のような版数、
# 「【A Ver.】」のような PV の種別、「English Ver.」のような言語違いは、それだけではカバーとみなさない。
YOUTUBE_COVER_TITLE_PATTERN = r"歌ってみた|うたってみた|cover|カバー|(?<!【[a-z] )(?<!\benglish )(?<!\bjapanese )\bver\.(?!\s*\d)"
# 上のどれかに当たっても、配信のアーカイブと思われるタイトルは除く。
# 「Cover After Party」「cover after talk」は、歌ってみた公開後の感想配信（EN のタレントに多い）。
YOUTUBE_EXCLUDE_TITLE_PATTERN = r"歌枠|カラオケ|karaoke|singing stream|弾き語り配信|cover\s+after[\s-]*(?:party|talk)|告知PV"
# タイトルに上の語がなくても、説明文がここに挙げたすべての語に当たれば歌ってみたとみなす
# （例: 七次元生徒会「トンツカタンタン / レオス・ヴィンセント×三枝明那×叶」は説明文にだけ #歌ってみた がある）。
# 「#歌ってみた」は配信の説明文にも定型文として入っていることがあるため、原曲・ミックスなどのクレジットと組み合わせる。
YOUTUBE_COVER_DESCRIPTION_PATTERNS = [
    r"[#＃](?:歌ってみた|うたってみた|covered|cover)(?![0-9A-Za-z_])",
    r"本家|原曲|original\s*(?:song|music)|\bmix\b|\bvocal\b",
]
# 告知は公開日時より前に投稿されることがある（プレミア公開の予告）ため、何日前から探すか。
YOUTUBE_ANNOUNCE_LOOKBACK_DAYS = 3
# 告知を探し続ける期間（公開日時からの日数）。X の検索 API で遡れる上限も 7 日。
YOUTUBE_WATCH_DAYS = 7
# 1 回の実行で告知を探すタレントの上限（費用の安全装置）。
YOUTUBE_MAX_USERS_PER_RUN = 10
# 告知を探すときに、動画のリンク（動画 ID）と or で組み合わせる検索語。
# 対象の動画のリンクを含む投稿だけを候補にするため、通常の検索（KEYWORDS）には広すぎる語も使える。
# KEYWORDS には加えないこと（オリジナル曲などの告知までリツイートしてしまう）。
YOUTUBE_SEARCH_KEYWORDS = KEYWORDS + ["ver", "premiere", "premieres", "プレミア"]
# 1 人分の検索で読む投稿の上限（費用の安全装置）。
YOUTUBE_SEARCH_MAX_POSTS = 100
# RSS を同時に取得する数と、1 チャンネルあたりのタイムアウト（秒）。
YOUTUBE_FEED_WORKERS = 8
YOUTUBE_FEED_TIMEOUT = 20

# ------------------------------------------------------------
# Phase 0（計測）用の設定
# ------------------------------------------------------------
# 観測記録で「本文に含まれていたか」を調べる語の一覧。
# 検索条件には使わず、記録・分析のためだけに使う（API 費用には影響しない）。
KEYWORD_CANDIDATES = [
    "cover", "covered", "歌ってみた", "#歌ってみた", "カバー",
    "歌わせていただきました", "歌いました", "歌みた",
    "オリジナル曲", "original", "MV",
    "プレミア", "公開しました", "投稿しました",
    "カラオケ", "歌枠", "配信", "live",
]

# X API の従量課金の単価（米ドル）。概算費用の計算にのみ使う。
# 出典: https://docs.x.com/x-api/getting-started/pricing （2026-11-07 時点）
#   - Posts: Read = 1 件あたり $0.005（同じ投稿を UTC の同じ日に再取得しても追加課金なし）
#   - リツイートは料金表に専用の行がなく、"User Interaction: Create"（$0.015）と仮定
COST_POST_READ_USD = 0.005
COST_RETWEET_USD = 0.015
COST_COUNTS_REQUEST_USD = 0.005  # Counts: Recent（件数だけを数える API）1 リクエストあたり

# フォルダ設定
DATA_DIR = "data"
LOG_DIR = "logs"
