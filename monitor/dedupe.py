"""제목 기반 중복 제거.

Google News는 같은 기사를 다른 guid로 다시 내보내고, 지역 언론사들은 같은 보도자료를
제목만 조금 바꿔 수십 건씩 싣는다. guid만으로는 이를 걸러낼 수 없어 제목으로 비교한다.
"""
import re
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher

from monitor.filter import strip_source_suffix

# 이 기간 안에 본 제목과 이 비율 이상 비슷하면 같은 기사로 본다.
# 기간을 두는 이유: "Q2 Net Loss Widens" / "Q3 Net Loss Widens" 같은 정기 기사를 막지 않기 위해.
SIMILAR_WINDOW = timedelta(days=3)
SIMILAR_RATIO = 0.8
# 잘린 제목("...로 끝남")을 접두어로 비교할 때의 최소 길이
MIN_PREFIX_LEN = 15


def _key(title: str) -> tuple[str, bool]:
    t = title.replace("새 창 열림", "").strip()
    truncated = t.endswith(("...", "…"))
    t = strip_source_suffix(t)
    return re.sub(r"[\W_]+", "", t.lower()), truncated


def _parse_ts(ts: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class TitleIndex:
    def __init__(self) -> None:
        self._exact: set[str] = set()
        self._prefixes: list[str] = []  # 잘린 제목들
        self._recent: list[tuple[str, datetime]] = []
        self._now = datetime.now(timezone.utc)

    def add(self, title: str, first_seen: str | None = None) -> None:
        key, truncated = _key(title)
        if not key:
            return
        self._exact.add(key)
        if truncated and len(key) >= MIN_PREFIX_LEN:
            self._prefixes.append(key)
        seen_at = _parse_ts(first_seen) if first_seen else self._now
        if seen_at and self._now - seen_at <= SIMILAR_WINDOW:
            self._recent.append((key, seen_at))

    def add_seen(self, seen: dict) -> None:
        for item in seen.values():
            if item.get("title"):
                self.add(item["title"], item.get("first_seen"))

    def is_duplicate(self, title: str) -> bool:
        key, truncated = _key(title)
        if not key:
            return False
        if key in self._exact:
            return True
        # 잘린 제목 ↔ 전체 제목
        if any(key.startswith(p) for p in self._prefixes):
            return True
        if truncated and len(key) >= MIN_PREFIX_LEN and any(k.startswith(key) for k in self._exact):
            return True
        return any(SequenceMatcher(None, key, k).ratio() >= SIMILAR_RATIO for k, _ in self._recent)


def split_duplicates(items: list[dict], index: TitleIndex) -> tuple[list[dict], list[dict]]:
    """(새 기사, 중복 기사)로 나눈다. 새 기사는 index에 추가되어 같은 실행 안의 중복도 걸러진다."""
    fresh, dupes = [], []
    for item in items:
        if index.is_duplicate(item.get("title", "")):
            dupes.append(item)
        else:
            fresh.append(item)
            index.add(item.get("title", ""))
    return fresh, dupes
