"""
twitter_api.py
---------------
Twitter (X) API へのアクセス機能をまとめたモジュール。

本モジュールは「API 呼び出し」のみに責務を限定し、
設定値の読み込み・ローカルデータ管理・ビジネスロジックは扱わない。

提供する関数:
  - create_client()
  - build_search_query(...)
  - search_tweets(...)
  - search_all_tweets(...)
  - retweet(...)
  - is_account_error(...)
  - tweet_rate_limit_exceeded_notice(...)

設計方針:
  - 認証情報は config.load_twitter_auth に集約する
  - Tweepy Response は動的属性を持つため getattr を用いて安全に扱う
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple, Union, cast
from datetime import datetime
import logging

import tweepy

from config import load_twitter_auth, TwitterAuth, EXCLUDE_KEYWORDS

logger = logging.getLogger(__name__)

# 検索条件: YouTube の動画リンクを含む投稿
YOUTUBE_URL_CONDITION = '(url:"youtube.com" OR url:"youtu.be")'

# 検索条件: ショート動画（/shorts/）と配信（/live/）のリンクを含む投稿を除外する。
# 本文の記載に関係なくリンクの形式で除外でき、読み取り費用もかからない（2026-11-07 に実データで確認）。
# youtu.be 形式のショートは URL から判別できないため除外されない。
YOUTUBE_EXCLUDE_URL_CONDITION = '-url:"youtube.com/live" -url:"youtube.com/shorts"'

# 取得するツイートの項目。entities は投稿データの一部（追加費用なし）で、展開済み URL の取得に使う。
TWEET_FIELDS = ["id", "text", "author_id", "created_at", "entities"]


# --------------------------------------------------------------------------
# 1) Tweepy クライアント生成
# --------------------------------------------------------------------------
def create_client(suffix: str | None = None) -> tweepy.Client:
    """
    config.load_twitter_auth を用いて Twitter API 認証情報を取得し、
    Tweepy.Client を生成して返す。

    認証情報の妥当性チェックは load_twitter_auth 側で完結しているため、
    本関数では Client 初期化のみを責務とする。

    Args:
        suffix (str | None):
            使用する Twitter アカウント識別子。
            None の場合はサフィックスなしの環境変数を使用する。

    Returns:
        tweepy.Client:
            認証済み Tweepy クライアント。

    Raises:
        ValueError:
            環境変数が未設定・不正な場合。
        tweepy.TweepyException:
            クライアント初期化時に Tweepy 側で例外が発生した場合。
    """
    auth: TwitterAuth = load_twitter_auth(suffix)

    try:
        return tweepy.Client(
            bearer_token=auth.bearer_token,
            consumer_key=auth.api_key,
            consumer_secret=auth.api_secret,
            access_token=auth.access_token,
            access_token_secret=auth.access_secret,
            wait_on_rate_limit=True,
        )
    except tweepy.TweepyException as e:
        logger.error("Tweepy.Client の初期化に失敗しました: %s", e)
        raise


# --------------------------------------------------------------------------
# 2) 検索クエリ生成
# --------------------------------------------------------------------------
def build_search_query(
    usernames: Sequence[str],
    keywords: Sequence[str],
    exclude_retweets: bool = True,
    exclude_replies: bool = True,
    start_date: str | None = None,
    end_date: str | None = None,
) -> str:
    """
    Twitter 検索 API（v2）用の検索クエリ文字列を組み立てる。
    
    Args:
        usernames (Sequence[str]):
            '@' を含まない Twitter username（screen_name）のリスト。
            'from:username' 形式に変換して OR 結合する。
        keywords (Sequence[str]):
            検索キーワードのリスト。
            各要素は OR 条件として結合される。
        exclude_retweets (bool):
            True の場合、リツイート（-is:retweet）を除外する。
        exclude_replies (bool):
            True の場合、リプライ（-is:reply）を除外する。
        start_date (str | None):
            検索開始日（YYYY-MM-DD）。
        end_date (str | None):
            検索終了日（YYYY-MM-DD）。

    Returns:
        str:
            Twitter API に渡す検索クエリ文字列。
            条件が一切指定されない場合は空文字列を返す。
    """
    parts: list[str] = []

    # --- ユーザー条件 ---
    if usernames:
        user_parts = [f"from:{u}" for u in usernames]
        parts.append("(" + " OR ".join(user_parts) + ")")
        
    # --- 必須条件: YouTube リンク ---
    # 検索 API では単語 "youtube" は本文の文字にしか当たらず、リンクだけを貼った
    # 告知を取りこぼす（Phase 0 の調査で確認）。url: は展開済み URL に当たる。
    parts.append(YOUTUBE_URL_CONDITION)
    parts.append(YOUTUBE_EXCLUDE_URL_CONDITION)

    # --- キーワード条件 ---
    if keywords:
        keyword_parts = [str(k) for k in keywords]
        parts.append("(" + " OR ".join(keyword_parts) + ")")

    # --- 除外条件 ---
    if exclude_retweets:
        parts.append("-is:retweet")
    if exclude_replies:
        parts.append("-is:reply")
    if EXCLUDE_KEYWORDS:
        exclude_parts = [f'-{keyword}' for keyword in EXCLUDE_KEYWORDS]
        parts.append(" ".join(exclude_parts))


    # --- 日付条件 ---
    if start_date:
        parts.append(f"since:{start_date}")
    if end_date:
        parts.append(f"until:{end_date}")

    return " ".join(parts)



# --------------------------------------------------------------------------
# 3) ツイート検索
# --------------------------------------------------------------------------
def search_tweets(
    client: tweepy.Client,
    query: str,
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    max_results: int = 50,
    return_raw: bool = False,
) -> Union[List[tweepy.Tweet], tweepy.Response]:
    """
    Twitter API v2 の search_recent_tweets を実行する。

    Args:
        client (tweepy.Client):
            認証済みクライアント。
        query (str):
            検索クエリ文字列。
        start_time (datetime | None):
            検索開始時刻（UTC）。
        end_time (datetime | None):
            検索終了時刻（UTC）。
        max_results (int):
            取得件数（最大 100）。
        return_raw (bool):
            True の場合、Tweepy Response をそのまま返す。

    Returns:
        List[tweepy.Tweet] | tweepy.Response:
            return_raw=False の場合は Tweet のリスト。
            True の場合は API 生レスポンス。

    Raises:
        ValueError:
            query が空の場合。
        tweepy.TweepyException:
            API 呼び出しに失敗した場合。
    """
    if not query:
        raise ValueError("検索クエリが空です。")

    params = {
        "query": query,
        "max_results": max_results,
        "tweet_fields": TWEET_FIELDS,
    }
    if start_time:
        params["start_time"] = start_time
    if end_time:
        params["end_time"] = end_time

    try:
        resp = client.search_recent_tweets(**params)
    except tweepy.TweepyException as e:
        logger.error("search_recent_tweets に失敗しました: %s", e)
        raise

    if return_raw:
        return cast(tweepy.Response, resp)

    return getattr(resp, "data", None) or []


def search_all_tweets(
    client: tweepy.Client,
    query: str,
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    page_size: int = 100,
    max_pages: int = 10,
) -> Tuple[List[tweepy.Tweet], dict]:
    """
    next_token をたどって、検索条件に当たる投稿をすべて取得する。

    X API の読み取り料金は「返ってきた投稿の件数」で決まり、リクエスト回数には
    かからないため、ページを分けても費用は変わらない。

    Args:
        client (tweepy.Client): 認証済みクライアント。
        query (str): 検索クエリ文字列。
        start_time / end_time (datetime | None): 検索期間（UTC）。
        page_size (int): 1 回のリクエストで取得する件数（10〜100）。
        max_pages (int):
            たどるページ数の上限。想定外に大量の投稿が当たった場合に
            費用が膨らむのを防ぐ安全装置（既定 10 ページ = 最大 1,000 件）。

    Returns:
        (List[tweepy.Tweet], dict):
            取得した投稿と、集計情報
            {"result_count": 件数, "pages": ページ数, "next_token": 打ち切った場合のトークン}。
    """
    tweets: List[tweepy.Tweet] = []
    pages = 0
    next_token: Optional[str] = None

    while True:
        params: dict = {
            "query": query,
            "max_results": page_size,
            "tweet_fields": TWEET_FIELDS,
        }
        if start_time:
            params["start_time"] = start_time
        if end_time:
            params["end_time"] = end_time
        if next_token:
            params["next_token"] = next_token

        try:
            resp = client.search_recent_tweets(**params)
        except tweepy.TweepyException as e:
            logger.error("search_recent_tweets に失敗しました: %s", e)
            raise

        pages += 1
        tweets.extend(getattr(resp, "data", None) or [])
        next_token = (getattr(resp, "meta", None) or {}).get("next_token")
        if not next_token or pages >= max_pages:
            break

    return tweets, {"result_count": len(tweets), "pages": pages, "next_token": next_token}


# --------------------------------------------------------------------------
# 4) リツイート
# --------------------------------------------------------------------------
def retweet(client: tweepy.Client, tweet_id: Union[str, int]) -> Optional[dict]:
    """
    指定されたツイート ID をリツイートする。

    Args:
        client (tweepy.Client):
            認証済みクライアント。
        tweet_id (str | int):
            リツイート対象のツイート ID。

    Returns:
        dict | None:
            API レスポンスの data 部分。
            失敗時は例外が送出される。

    Raises:
        tweepy.TweepyException:
            リツイートに失敗した場合。
    """
    try:
        resp = client.retweet(tweet_id)
        return getattr(resp, "data", None)
    except tweepy.TweepyException as e:
        logger.error("retweet に失敗しました (tweet_id=%s): %s", tweet_id, e)
        raise


def is_account_error(error: BaseException) -> bool:
    """
    個々の投稿ではなく、アカウント全体に関わるエラーかどうかを返す。

    対象は 401（認証エラー）、402（クレジット切れ）、429（レート制限）。
    続けて呼び出しても失敗するため、呼び出し側はその回の処理を打ち切る。
    """
    status = getattr(getattr(error, "response", None), "status_code", None)
    return status in (401, 402, 429)


# --------------------------------------------------------------------------
# 5) レート制限超過時の通知ツイート
# --------------------------------------------------------------------------
def tweet_rate_limit_exceeded_notice(
    client: tweepy.Client,
    message: str | None = None,
) -> Optional[dict]:
    """
    Twitter API の読み取り上限（Rate Limit）超過時に、
    その旨を通知するツイートを投稿する。

    Args:
        client (tweepy.Client):
            認証済みクライアント。
        message (str | None):
            投稿する文言。
            None の場合はデフォルト文言を使用する。

    Returns:
        dict | None:
            投稿結果の data 部分。

    Raises:
        tweepy.TweepyException:
            ツイート投稿に失敗した場合。
    """
    text = message or (
        "【自動通知】\n"
        "Twitter API の読み取り上限に達したため、"
        "一時的に検索処理を停止しています。"
    )

    try:
        resp = client.create_tweet(text=text)
        return getattr(resp, "data", None)
    except tweepy.TweepyException as e:
        logger.error("レート制限通知ツイートに失敗しました: %s", e)
        raise


# ------------------------------------------------------------
# 接続確認（課金クエリを使わない）
# ------------------------------------------------------------
def verify_connection(client: tweepy.Client) -> bool:
    """
    Twitter API へ正常接続できるかを確認する。

    本関数は検索系エンドポイントを使用せず、
    軽量な `get_me()` のみを呼び出す。

    これにより課金系検索クエリを発生させず、
    API認証情報の有効性のみを確認できる。

    Args:
        client (tweepy.Client):
            認証済みの Twitter API クライアント

    Returns:
        bool:
            接続成功なら True
            認証失敗・課金エラー等が発生した場合は False

    Raises:
        例外は内部で捕捉し、False を返す設計
    """
    try:
        response = client.get_me()

        if response and getattr(response, "data", None):
            print("✅ Twitter API 接続成功")
            print(f"認証アカウント: {getattr(getattr(response, 'data', None), 'username', None)}")
            return True
        else:
            print("⚠️ 接続は成功したがデータが取得できませんでした")
            return False

    except Exception as e:
        print("❌ Twitter API 接続失敗")
        print(f"エラー内容: {e}")
        return False
