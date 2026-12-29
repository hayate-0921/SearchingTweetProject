"""
observation.py
---------------
Phase 0（計測）用の観測記録モジュール。

本番の実行中に「何を検索し、何件読み、何をリツイートし、何を見送ったか」を
data/observations/YYYY-MM-DD.json（JST の実行日）に記録する。
API を追加で呼び出すことはないため、記録による費用は発生しない。

公開リポジトリに保存されるため、X の規約に配慮してツイート本文は保存しない。
代わりに、ツイート ID（URL で開ける）と、本文から機械的に求めた
判定材料（一致したキーワード、YouTube 動画 ID など）だけを保存する。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from config import (
    COST_POST_READ_USD,
    COST_RETWEET_USD,
    EXCLUDE_KEYWORDS,
    KEYWORD_CANDIDATES,
)
from .core import DATA_PATH
from .video_filter import expanded_urls as _expanded_urls
from .youtube_url import extract_video_refs, is_youtube_url

OBSERVATION_DIR = DATA_PATH / "observations"
JST = timezone(timedelta(hours=9))


def _matched(text: str, words: Sequence[str]) -> List[str]:
    """text に含まれる語を（大文字小文字を区別せず）返す。"""
    lowered = text.lower()
    return [w for w in words if w.lower() in lowered]


class RunRecorder:
    """
    1 回の実行分の観測記録を保持し、最後にファイルへ保存するクラス。

    使い方:
        recorder = RunRecorder(account_label, start_time, end_time, keywords)
        idx = recorder.add_search(query, users, meta, tweets)
        recorder.set_decision(tweet_id, "retweeted")
        recorder.finish(status="completed")
    """

    def __init__(
        self,
        account_label: str,
        start_time: Optional[datetime],
        end_time: Optional[datetime],
        keywords: Sequence[str],
        total_queries: int = 0,
    ) -> None:
        self.started_at = datetime.now(JST)
        self.run: Dict[str, Any] = {
            "account": account_label,
            "started_at": self.started_at.isoformat(),
            "search_window": {
                "start_utc": start_time.isoformat() if start_time else None,
                "end_utc": end_time.isoformat() if end_time else None,
            },
            "keywords": list(keywords),
            "exclude_keywords": list(EXCLUDE_KEYWORDS),
            "total_queries": total_queries,
            "searches": [],
            "tweets": [],
            "pending_processed": [],
        }
        self._tweet_index: Dict[str, Dict[str, Any]] = {}

    # ------------------------------------------------------------
    def set_total_queries(self, n: int) -> None:
        self.run["total_queries"] = n

    def add_search(
        self,
        query: str,
        usernames: Sequence[str],
        meta: Optional[dict],
        tweets: Sequence[Any],
        source: str = "keyword",
    ) -> int:
        """
        検索 1 回分の結果を記録する。

        source は検索の種類。"keyword"（通常の検索）または
        "youtube:video_search"（Phase 3 の告知探し。2026-12 までの記録では
        "youtube:youtube_url" / "youtube:full_scan"）。
        Phase 3 の検索では、読んだ件数（費用）は result_count に入るが、
        記録する投稿は対象の動画を含むものだけ（tweets に渡したもの）。

        meta に next_token がある場合は「取得件数の上限で打ち切られ、
        続きを読んでいない」ことを意味する（取りこぼしの証拠）。
        """
        meta = dict(meta or {})
        index = len(self.run["searches"])
        self.run["searches"].append(
            {
                "index": index,
                "source": source,
                "usernames": list(usernames),
                "query_length": len(query),
                "result_count": meta.get("result_count", len(tweets)),
                "pages": meta.get("pages", 1),
                "truncated": bool(meta.get("next_token")),
            }
        )

        for tw in tweets:
            tid = str(tw.id)
            if tid in self._tweet_index:
                continue
            text = getattr(tw, "text", "") or ""
            urls = _expanded_urls(tw)
            created_at = getattr(tw, "created_at", None)
            record = {
                "id": tid,
                "url": f"https://x.com/i/status/{tid}",
                "author_id": str(getattr(tw, "author_id", "") or ""),
                "created_at": created_at.isoformat() if created_at else None,
                "search_index": index,
                "has_youtube_url": any(is_youtube_url(u) for u in urls),
                "youtube": [
                    {"video_id": r.video_id, "kind": r.kind}
                    for r in extract_video_refs(urls)
                ],
                "other_url_hosts": sorted(
                    {u.split("/")[2] for u in urls if "://" in u and not is_youtube_url(u)}
                ),
                "matched_keywords": _matched(text, KEYWORD_CANDIDATES),
                "matched_exclude": _matched(text, EXCLUDE_KEYWORDS),
                "mentions_short": "short" in text.lower(),
                "decision": "not_processed",
            }
            self._tweet_index[tid] = record
            self.run["tweets"].append(record)
        return index

    def set_decision(self, tweet_id: str, decision: str, detail: str | None = None) -> None:
        """
        ツイートの処理結果を記録する。

        decision の値:
          - "retweeted"          : リツイートした
          - "failed"             : リツイートに失敗（再試行する場合は pending.json に入る）
          - "pending"            : 上限超過、またはクレジット切れなどで処理を打ち切ったため翌日に回した
          - "rejected:<理由>"     : 判定で除外（理由は tools/video_filter.py を参照）
          - "not_processed"      : 判定まで進まなかった（途中でエラーなど）
        """
        record = self._tweet_index.get(str(tweet_id))
        if record is None:
            return
        record["decision"] = decision
        if detail:
            record["detail"] = detail

    def set_video(self, tweet_id: str, video_id: Optional[str]) -> None:
        """判定で採用・除外の根拠になった代表の動画 ID を記録する。"""
        record = self._tweet_index.get(str(tweet_id))
        if record is not None and video_id:
            record["judged_video_id"] = video_id

    def source_of(self, tweet_id: str) -> Optional[str]:
        """投稿を見つけた検索の種類（"keyword" / "youtube:video_search" など）。"""
        record = self._tweet_index.get(str(tweet_id))
        if record is None:
            return None
        return self.run["searches"][record["search_index"]].get("source", "keyword")

    def set_youtube(self, info: Dict[str, Any]) -> None:
        """Phase 3（YouTube を起点にした告知探し）の結果を記録する。"""
        self.run["youtube"] = info

    def add_pending_result(self, entry: Dict[str, Any], decision: str, detail: str | None = None) -> None:
        """前回の実行から持ち越した候補の処理結果を記録する。"""
        item = {
            "id": str(entry.get("tweet_id")),
            "video_ids": list(entry.get("video_ids", [])),
            "decision": decision,
        }
        if detail:
            item["detail"] = detail
        self.run["pending_processed"].append(item)

    # ------------------------------------------------------------
    def summary(self) -> Dict[str, Any]:
        searches = self.run["searches"]
        tweets = self.run["tweets"]
        posts_read = sum(s["result_count"] or 0 for s in searches)
        pending_done = self.run["pending_processed"]
        retweets = sum(1 for t in tweets if t["decision"] == "retweeted") + sum(
            1 for p in pending_done if p["decision"] == "retweeted"
        )
        rejected: Dict[str, int] = {}
        for t in tweets:
            if t["decision"].startswith("rejected:"):
                reason = t["decision"].split(":", 1)[1]
                rejected[reason] = rejected.get(reason, 0) + 1
        youtube_reads = sum(
            s["result_count"] or 0 for s in searches if str(s.get("source", "")).startswith("youtube")
        )
        return {
            "search_requests": len(searches),
            "youtube_search_requests": sum(
                1 for s in searches if str(s.get("source", "")).startswith("youtube")
            ),
            "youtube_posts_read": youtube_reads,
            "queries_not_executed": max(
                self.run["total_queries"]
                - sum(1 for s in searches if s.get("source", "keyword") == "keyword"),
                0,
            ),
            "posts_read": posts_read,
            "truncated_searches": sum(1 for s in searches if s["truncated"]),
            "retweets": retweets,
            "pending_tweets": sum(1 for t in tweets if t["decision"] == "pending"),
            "pending_processed": len(pending_done),
            "rejected_by_reason": rejected,
            "estimated_cost_usd": {
                "post_read": round(posts_read * COST_POST_READ_USD, 4),
                "retweet": round(retweets * COST_RETWEET_USD, 4),
                "total": round(
                    posts_read * COST_POST_READ_USD + retweets * COST_RETWEET_USD, 4
                ),
            },
        }

    def finish(self, status: str) -> Path:
        """
        記録をファイルへ保存し、保存先のパスを返す。

        同じ日に複数回実行した場合（手動実行など）は runs 配列に追記する。
        """
        self.run["status"] = status
        self.run["finished_at"] = datetime.now(JST).isoformat()
        self.run["summary"] = self.summary()

        OBSERVATION_DIR.mkdir(parents=True, exist_ok=True)
        path = OBSERVATION_DIR / f"{self.started_at.date().isoformat()}.json"

        data: Dict[str, Any] = {"runs": []}
        if path.exists():
            try:
                with path.open("r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, json.JSONDecodeError):
                data = {"runs": []}
        data.setdefault("runs", []).append(self.run)

        with path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return path
