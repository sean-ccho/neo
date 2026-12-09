import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from monitor import naver_playwright, nbm_website, youtube as yt_module, google_news as gn_module, notifier, state
from monitor.dedupe import TitleIndex, split_duplicates

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

STATE_PATH = Path(__file__).parent.parent / "state" / "seen_items.json"

# 한 소스가 이만큼 연속으로 실패하면 메일로 알린다 (하루 7회 실행 → 약 하루).
# 이후에는 일주일마다 한 번씩 다시 알린다.
HEALTH_ALERT_AFTER = 7
HEALTH_REMIND_EVERY = HEALTH_ALERT_AFTER * 7

# 본문에만 언급된 기사는 그것만으로 메일을 보내지 않고 다음 알림에 묶어 보낸다.
# 다른 알림이 이 기간 동안 없으면 그때 따로 보낸다.
MENTION_MAX_WAIT = timedelta(days=3)


def _run(name: str, fn: Callable, health: dict):
    """fn을 실행하고 연속 실패 횟수를 health에 기록한다. 실패하면 None을 반환한다."""
    _ran.add(name)
    try:
        result = fn()
    except Exception as e:
        entry = health.setdefault(name, {"fails": 0})
        entry["fails"] += 1
        entry["last_error"] = f"{type(e).__name__}: {e}"[:300]
        logger.warning("%s failed (%d in a row): %s", name, entry["fails"], e)
        return None
    if name in health:
        logger.info("%s recovered after %d failures", name, health[name]["fails"])
        del health[name]
    return result


_ran: set[str] = set()


def _health_alerts(health: dict) -> list[dict]:
    alerts = []
    for name, entry in health.items():
        fails = entry.get("fails", 0)
        if fails == HEALTH_ALERT_AFTER or (fails > HEALTH_ALERT_AFTER and fails % HEALTH_REMIND_EVERY == 0):
            alerts.append({"name": name, "fails": fails, "error": entry.get("last_error", "")})
    return alerts


def main() -> int:
    youtube_api_key = os.environ.get("YOUTUBE_API_KEY", "")
    gmail_user = os.environ.get("GMAIL_USER", "")
    gmail_password = os.environ.get("GMAIL_APP_PASSWORD", "")
    notify_email = os.environ.get("NOTIFY_EMAIL", "")

    if not all([gmail_user, gmail_password, notify_email]):
        logger.error("Missing required env vars: GMAIL_USER, GMAIL_APP_PASSWORD, NOTIFY_EMAIL")
        return 1

    _ran.clear()
    seen = state.load_state(str(STATE_PATH))
    health = seen["health"]

    # 중복 판단 기준: 지금까지 보낸 모든 뉴스 제목
    titles = TitleIndex()
    for section in ("nbm", "naver", "google_news"):
        titles.add_seen(seen[section])

    new_items: dict[str, list] = {"naver": [], "youtube": [], "nbm": [], "nbm_pages": [], "google_news": [], "mentions": []}

    # --- NBM 공식 웹사이트: 보도자료 + 언론보도 (중복 제거 대상 아님, 항상 우선) ---
    nbm_items: list[dict] = []
    for name, fn in (("NBM 보도자료", nbm_website.fetch_news_releases),
                     ("NBM 언론보도", nbm_website.fetch_media_coverage)):
        nbm_items += _run(name, fn, health) or []
    new_nbm = state.find_new_items(_unique_by(nbm_items, "guid"), seen["nbm"], "guid")
    for item in new_nbm:
        titles.add(item["title"])
    new_items["nbm"] = new_nbm
    state.update_seen(seen["nbm"], new_nbm, "guid")
    logger.info("NBM website: %d new / %d total", len(new_nbm), len(nbm_items))

    # --- NBM 웹사이트 페이지 변경 감지 (seen["nbm_pages"]를 직접 갱신) ---
    pages = _run("NBM 웹페이지 변경 감지", lambda: nbm_website.check_page_changes(seen["nbm_pages"]), health)
    new_items["nbm_pages"] = pages or []
    logger.info("NBM pages: %d changed", len(new_items["nbm_pages"]))

    # --- 뉴스: Naver(원문 링크) → Google News → 본문 언급 순으로 중복 제거 ---
    naver_items = _run("Naver 뉴스", naver_playwright.fetch_news, health) or []
    gn_items = _run("Google News", gn_module.fetch_news, health) or []
    streams = (
        ("naver", "naver", [i for i in naver_items if i.get("match") != "body"]),
        ("google_news", "google_news", gn_items),
        ("mentions", "naver", [i for i in naver_items if i.get("match") == "body"]),
    )
    for key, seen_key, fetched in streams:
        candidates = state.find_new_items(fetched, seen[seen_key], "guid")
        fresh, dupes = split_duplicates(candidates, titles)
        new_items[key] = fresh
        # 중복으로 걸러진 것도 seen에 기록해 다음 실행에서 다시 평가하지 않는다
        state.update_seen(seen[seen_key], candidates, "guid")
        logger.info("%s: %d new, %d duplicates skipped / %d fetched", key, len(fresh), len(dupes), len(fetched))

    # 본문 언급은 대기열에 쌓아뒀다가 아래에서 보낼지 결정
    pending = seen["pending_mentions"]
    now = datetime.now(timezone.utc)
    for item in new_items.pop("mentions"):
        pending[item["guid"]] = {**item, "queued_at": now.isoformat()}

    # --- YouTube ---
    if youtube_api_key:
        yt_items = _run("YouTube", lambda: yt_module.search_videos(youtube_api_key), health) or []
        new_items["youtube"] = state.find_new_items(yt_items, seen["youtube"], "video_id")
        state.update_seen(seen["youtube"], new_items["youtube"], "video_id")
        logger.info("YouTube: %d new / %d total", len(new_items["youtube"]), len(yt_items))
    else:
        logger.warning("YOUTUBE_API_KEY not set — skipping YouTube")

    # 이번에 실행하지 않은 소스(삭제·이름 변경·키 미설정)의 오류 기록은 지운다
    for name in [n for n in health if n not in _ran]:
        del health[name]
    alerts = _health_alerts(health)
    total_new = sum(len(v) for v in new_items.values())

    if pending:
        oldest = min(datetime.fromisoformat(i["queued_at"]) for i in pending.values())
        if total_new or alerts or now - oldest >= MENTION_MAX_WAIT:
            new_items["mentions"] = sorted(pending.values(), key=lambda i: i.get("pub_date", ""), reverse=True)
            pending.clear()  # 메일 발송이 실패하면 state가 커밋되지 않으므로 다음 실행에서 다시 시도됨
        else:
            logger.info("Holding %d body-only mentions until the next alert", len(pending))
    total_new = sum(len(v) for v in new_items.values())

    state.save_state(seen, str(STATE_PATH))

    if total_new == 0 and not alerts:
        logger.info("No new content found.")
        return 0

    logger.info("Found %d new items, %d source alerts — sending email", total_new, len(alerts))

    # Send email (fatal on failure → state commit step is skipped, so the run is retried)
    try:
        notifier.send_notification(new_items, notify_email, gmail_user, gmail_password, alerts=alerts)
    except Exception as e:
        logger.error("Failed to send notification email: %s", e)
        return 1

    return 0


def _unique_by(items: list[dict], key: str) -> list[dict]:
    seen_keys: set = set()
    result = []
    for item in items:
        if item.get(key) not in seen_keys:
            seen_keys.add(item.get(key))
            result.append(item)
    return result


if __name__ == "__main__":
    sys.exit(main())
