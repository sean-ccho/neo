import html
import logging
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import requests

from monitor.filter import is_relevant, is_within_days, strip_source_suffix

logger = logging.getLogger(__name__)

BASE_URL = "https://news.google.com/rss/search"

_EN = {"hl": "en-US", "gl": "US", "ceid": "US:en"}
_KO = {"hl": "ko", "gl": "KR", "ceid": "KR:ko"}

# 검색어는 넓게 잡고, 실제 발송 여부는 filter.is_relevant가 제목으로 판단한다
QUERIES = [
    {"q": "neo battery materials", **_EN},
    {"q": '"NEO Battery"', **_EN},            # 보도자료는 "NEO Battery ..."로 시작하는 경우가 많음
    {"q": '"Spencer Huh"', **_EN},            # 허성범 대표 영문명
    {"q": "네오배터리머티리얼즈", **_KO},
    {"q": "네오 배터리 머티리얼즈", **_KO},
    {"q": "네오배터리", **_KO},
    {"q": "허성범 대표", **_KO},
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}


def fetch_news(days: int = 7) -> list[dict]:
    seen_guids: set[str] = set()
    all_items: list[dict] = []
    errors: list[str] = []

    for params in QUERIES:
        try:
            results = _fetch_query(params)
        except Exception as e:
            logger.warning("Google News query '%s' failed: %s", params.get("q"), e)
            errors.append(str(e))
            continue
        for item in results:
            if item["guid"] not in seen_guids:
                seen_guids.add(item["guid"])
                all_items.append(item)

    if len(errors) == len(QUERIES):
        raise RuntimeError(f"모든 쿼리 실패: {errors[0]}")

    filtered = [item for item in all_items if is_relevant(item["title"], item["description"])]
    filtered = [item for item in filtered if is_within_days(item["pub_date"], days=days)]
    logger.info("Google News: %d articles fetched, %d passed filter", len(all_items), len(filtered))
    return filtered


def _fetch_query(params: dict) -> list[dict]:
    resp = requests.get(BASE_URL, params=params, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)

    items = []
    for item_el in root.iter("item"):
        title = _text(item_el, "title")
        link = _text(item_el, "link")
        guid = _text(item_el, "guid") or link
        pub_date = _text(item_el, "pubDate")
        # description은 <a href="news.google.com/...">제목</a> 형태의 HTML이다.
        # 링크 URL의 랜덤 문자열이 키워드(예: "nbm")와 우연히 일치하지 않도록 텍스트만 남긴다.
        description = _html_to_text(_text(item_el, "description"))
        source = _text(item_el, "source")

        if not guid:
            continue

        # 제목 끝의 " - 언론사명"은 메일에서 따로 표시하므로 떼어낸다
        if source and title.endswith(f" - {source}"):
            title = title[: -len(f" - {source}")].strip()
        elif not source:
            title = strip_source_suffix(title)

        # Convert RFC 2822 pubDate ("Sun, 06 Apr 2026 12:00:00 GMT") to ISO for filter.py
        if pub_date:
            try:
                pub_date = parsedate_to_datetime(pub_date).isoformat()
            except Exception:
                pass

        items.append({
            "guid": guid,
            "title": title,
            "source": source,
            "link": link,
            "pub_date": pub_date,
            "description": description,
        })

    logger.info("Google News query '%s': %d results", params.get("q"), len(items))
    return items


def _html_to_text(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def _text(element: ET.Element, tag: str) -> str:
    child = element.find(tag)
    return (child.text or "").strip() if child is not None else ""
