import logging
import re

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

from monitor.filter import is_relevant, is_within_days, parse_pub_date

logger = logging.getLogger(__name__)

SEARCH_QUERIES = [
    "네오배터리머티리얼즈",
    "네오배터리",
    "허성범 대표",  # 동명이인이 많아 filter.is_relevant에서 사업 관련 단어로 한 번 더 거른다
]

_JS_EXTRACT = r"""
() => {
    const container = document.querySelector('.fds-news-item-list-tab');
    if (!container) return null;  // 검색 결과 구조가 바뀜

    // Date pattern: "5일 전", "1주 전", "3개월 전", "2026.03.08."
    const dateRe = /^\d+[시분초]\s*전$|^\d+일\s*전$|^\d+주\s*전$|^\d+개월\s*전$|^\d{4}\.\d{2}\.\d{2}/;
    const skip = (h) => !h || h === '#' || h.includes('n.news.naver.com') || h.includes('search.naver.com')
                        || h.includes('media.naver.com') || h.includes('keep.');

    // 기사 하나에 같은 href 링크가 여러 개 있다: 썸네일, 제목, 본문 스니펫
    const byHref = new Map();
    for (const a of container.querySelectorAll('a')) {
        const href = a.getAttribute('href');
        if (skip(href)) continue;
        // 스크린리더용 "새 창 열림" 문구 제거 (언론사명 링크는 이걸로 10자 미만이 되어 걸러짐)
        const text = a.innerText.replace(/새 창 열림/g, '').replace(/\s+/g, ' ').trim();
        if (!byHref.has(href)) byHref.set(href, { anchor: a, texts: [] });
        if (text) byHref.get(href).texts.push(text);
    }

    const results = [];
    for (const [href, { anchor, texts }] of byHref) {
        const title = texts.find(t => t.length >= 10);
        if (!title) continue;
        const snippet = texts.filter(t => t !== title).join(' ');

        // Walk up to find a container that has a date span
        let date = '';
        let parent = anchor.parentElement;
        for (let i = 0; i < 8 && parent && !date; i++, parent = parent.parentElement) {
            for (const sp of parent.querySelectorAll("span[class*='sds-comps-text-type-body2']")) {
                const txt = sp.innerText.trim();
                if (dateRe.test(txt)) { date = txt; break; }
            }
        }
        results.push({ href, title, snippet, date });
    }
    return results;
}
"""

# 본문 언급 시 메일에 보여줄 문장을 찾기 위한 패턴
_NAME_RE = re.compile(r"네오\s?[배베]터리|NEO\s?배터리|NEO[\s-]?Battery|Spencer Huh|허성범", re.I)


def _excerpt(snippet: str, width: int = 60) -> str:
    m = _NAME_RE.search(snippet)
    if not m:
        return snippet[: width * 2]
    s, e = max(0, m.start() - width), min(len(snippet), m.end() + width)
    return ("…" if s > 0 else "") + snippet[s:e].strip() + ("…" if e < len(snippet) else "")


def fetch_news() -> list[dict]:
    """실패 시 예외를 던진다 (호출자가 연속 실패를 추적해 알림)."""
    seen_guids: set[str] = set()
    all_articles: list[dict] = []
    missing_container = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for query in SEARCH_QUERIES:
            url = f"https://search.naver.com/search.naver?where=news&query={query}&sort=1"
            page = browser.new_page()
            try:
                page.goto(url, timeout=30000)
                page.wait_for_load_state("networkidle", timeout=15000)
            except PlaywrightTimeoutError:
                logger.warning("Naver playwright: page load timed out for '%s', proceeding with partial content", query)

            articles = page.evaluate(_JS_EXTRACT)
            page.close()
            if articles is None:
                logger.warning("Naver playwright: result container not found for '%s'", query)
                missing_container += 1
                continue
            for art in articles:
                href = art.get("href", "")
                if href and href not in seen_guids:
                    seen_guids.add(href)
                    all_articles.append(art)
        browser.close()

    if missing_container == len(SEARCH_QUERIES):
        raise RuntimeError("검색 결과 영역(.fds-news-item-list-tab)을 찾지 못함 — 네이버 페이지 구조 변경 가능성")

    items = []
    for art in all_articles:
        href, title, snippet = art.get("href", ""), art.get("title", ""), art.get("snippet", "")
        date = art.get("date", "")
        if not href or not title or not is_within_days(date, days=7):
            continue
        # "5일 전" 같은 상대 날짜는 나중에 보면 의미가 없으므로 절대 날짜로 저장
        parsed = parse_pub_date(date)
        item = {
            "guid": href,
            "title": title,
            "link": href,
            "pub_date": parsed.date().isoformat() if parsed else date,
            "description": "",
        }
        if is_relevant(title):
            items.append({**item, "match": "title"})
        elif snippet and is_relevant(snippet):
            # 제목엔 없고 본문에만 회사/대표 이름이 나오는 기사
            items.append({**item, "match": "body", "excerpt": _excerpt(snippet)})

    logger.info(
        "Naver playwright: %d articles fetched, %d title matches, %d body-only mentions (within 7 days)",
        len(all_articles), sum(i["match"] == "title" for i in items), sum(i["match"] == "body" for i in items),
    )
    return items
