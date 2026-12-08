import logging
import smtplib
import time
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from zoneinfo import ZoneInfo

from jinja2 import Environment, BaseLoader

from monitor.filter import parse_pub_date

logger = logging.getLogger(__name__)

EMAIL_TEMPLATE = """
<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; max-width: 700px; margin: 0 auto; color: #333; }
  h1 { background: #1a73e8; color: white; padding: 16px 20px; margin: 0; font-size: 18px; }
  .timestamp { background: #f8f9fa; padding: 8px 20px; font-size: 13px; color: #666; border-bottom: 1px solid #e0e0e0; }
  .section { padding: 16px 20px; border-bottom: 1px solid #eee; }
  .section-title { font-size: 15px; font-weight: 600; margin: 0 0 12px; }
  .item { margin: 10px 0; padding: 10px 12px; background: #f8f9fa; border-left: 3px solid #1a73e8; border-radius: 2px; }
  .item a { color: #1a73e8; text-decoration: none; font-weight: 500; }
  .item a:hover { text-decoration: underline; }
  .item .meta { font-size: 12px; color: #888; margin-top: 4px; }
  .footer { padding: 12px 20px; font-size: 12px; color: #aaa; text-align: center; }
  .count { font-weight: bold; color: #1a73e8; }
  .alert { margin: 12px 20px; padding: 10px 12px; background: #fff4e5; border-left: 3px solid #f29900; font-size: 13px; }
  .mention .excerpt { font-size: 12px; color: #555; margin-top: 4px; padding-left: 8px; border-left: 2px solid #ddd; }
  .alert .err { font-family: monospace; font-size: 11px; color: #888; margin-top: 2px; word-break: break-all; }
</style>
</head>
<body>
<h1>네오배터리 모니터링 알림</h1>
<div class="timestamp">{{ timestamp }} {{ tz_abbr }} &nbsp;|&nbsp; 총 <span class="count">{{ total }}건</span>의 새로운 콘텐츠</div>

{% if alerts %}
<div class="alert">
  <b>⚠️ 수집 오류</b> — 아래 소스가 계속 실패하고 있어 새 소식을 놓치고 있을 수 있습니다.
  {% for a in alerts %}
  <div style="margin-top:6px;"><b>{{ a.name }}</b> · 연속 {{ a.fails }}회 실패<div class="err">{{ a.error }}</div></div>
  {% endfor %}
</div>
{% endif %}

{% if nbm %}
<div class="section">
  <div class="section-title">🌐 Neo Battery 공식 뉴스 ({{ nbm|length }}건)</div>
  {% for item in nbm %}
  <div class="item">
    <a href="{{ item.link }}" target="_blank">{{ item.title }}</a>
    <div class="meta">{{ item.pub_date | date }}</div>
  </div>
  {% endfor %}
</div>
{% endif %}

{% if nbm_pages %}
<div class="section">
  <div class="section-title">⚠️ 공식 웹사이트 변경 감지 ({{ nbm_pages|length }}건)</div>
  {% for item in nbm_pages %}
  <div class="item">
    <a href="{{ item.link }}" target="_blank">{{ item.title }}</a>
    <div class="meta">{{ item.pub_date | date }}</div>
    {% if item.diff_html %}
    <div style="margin-top:10px;">
      <div style="font-size:12px;font-weight:600;color:#555;margin-bottom:4px;">📋 변경 내용 (빨강: 삭제 / 초록: 추가)</div>
      {{ item.diff_html | safe }}
    </div>
    {% else %}
    <div class="meta" style="margin-top:6px;">※ 이전 스냅샷 없음 — 다음 변경부터 diff가 표시됩니다.</div>
    {% endif %}
  </div>
  {% endfor %}
</div>
{% endif %}

{% if google_news %}
<div class="section">
  <div class="section-title">🌍 글로벌 뉴스 ({{ google_news|length }}건)</div>
  {% for item in google_news %}
  <div class="item">
    <a href="{{ item.link }}" target="_blank">{{ item.title }}</a>
    <div class="meta">{% if item.source %}{{ item.source }} &nbsp;·&nbsp; {% endif %}{{ item.pub_date | date }}</div>
  </div>
  {% endfor %}
</div>
{% endif %}

{% if naver %}
<div class="section">
  <div class="section-title">📰 Naver 뉴스 ({{ naver|length }}건)</div>
  {% for item in naver %}
  <div class="item">
    <a href="{{ item.link }}" target="_blank">{{ item.title }}</a>
    <div class="meta">{{ item.pub_date | date }}</div>
  </div>
  {% endfor %}
</div>
{% endif %}

{% if youtube %}
<div class="section">
  <div class="section-title">🎬 YouTube ({{ youtube|length }}건)</div>
  {% for item in youtube %}
  <div class="item">
    <a href="{{ item.url }}" target="_blank">{{ item.title }}</a>
    <div class="meta">{{ item.channel_title }} &nbsp;·&nbsp; {{ item.published_at[:10] if item.published_at else '' }}</div>
  </div>
  {% endfor %}
</div>
{% endif %}

{% if mentions %}
<div class="section">
  <div class="section-title">📎 본문 언급 ({{ mentions|length }}건)</div>
  <div class="meta" style="font-size:12px;color:#888;margin:-6px 0 8px;">제목에는 없지만 기사 본문에 회사·대표 이름이 나온 기사입니다.</div>
  {% for item in mentions %}
  <div class="item mention" style="border-left-color:#bbb;">
    <a href="{{ item.link }}" target="_blank">{{ item.title }}</a>
    <div class="excerpt">{{ item.excerpt }}</div>
    <div class="meta">{{ item.pub_date | date }}</div>
  </div>
  {% endfor %}
</div>
{% endif %}

<div class="footer">이 이메일은 자동으로 발송되었습니다 · Neo Battery Monitor</div>
</body>
</html>
"""

PLAIN_TEMPLATE = """네오배터리 모니터링 알림
{{ timestamp }} {{ tz_abbr }} | 총 {{ total }}건
{% if alerts %}
[⚠️ 수집 오류]
{% for a in alerts %}- {{ a.name }}: 연속 {{ a.fails }}회 실패 ({{ a.error }})
{% endfor %}{% endif %}
{% if nbm %}[Neo Battery 공식 뉴스 {{ nbm|length }}건]
{% for item in nbm %}- {{ item.title }}
  {{ item.link }}
  {{ item.pub_date | date }}
{% endfor %}{% endif %}
{% if nbm_pages %}[웹사이트 변경 감지 {{ nbm_pages|length }}건]
{% for item in nbm_pages %}- {{ item.title }}
  {{ item.link }}
{% endfor %}{% endif %}
{% if google_news %}[글로벌 뉴스 {{ google_news|length }}건]
{% for item in google_news %}- {{ item.title }}{% if item.source %} ({{ item.source }}){% endif %}
  {{ item.link }}
  {{ item.pub_date | date }}
{% endfor %}{% endif %}
{% if naver %}[Naver 뉴스 {{ naver|length }}건]
{% for item in naver %}- {{ item.title }}
  {{ item.link }}
  {{ item.pub_date | date }}
{% endfor %}{% endif %}
{% if youtube %}[YouTube {{ youtube|length }}건]
{% for item in youtube %}- {{ item.title }} ({{ item.channel_title }})
  {{ item.url }}
{% endfor %}{% endif %}
{% if mentions %}[본문 언급 {{ mentions|length }}건]
{% for item in mentions %}- {{ item.title }}
  ↳ {{ item.excerpt }}
  {{ item.link }}
{% endfor %}{% endif %}"""


def _fmt_date(value: str) -> str:
    dt = parse_pub_date(value or "")
    return dt.strftime("%Y-%m-%d") if dt else (value or "")


def _subject(sections: list[list[dict]], mentions: list[dict], total: int, alerts: list[dict]) -> str:
    """받은편지함에서 바로 내용을 알 수 있도록 가장 중요한 항목의 제목을 넣는다."""
    first = next((items[0] for items in sections if items), None)
    if first is None and mentions:
        return f"[네오배터리 알림] 본문 언급 {len(mentions)}건"
    if first is None:
        return f"[네오배터리 알림] ⚠️ 수집 오류: {', '.join(a['name'] for a in alerts)}"
    headline = first.get("title", "").replace("\n", " ").strip()
    if len(headline) > 70:
        headline = headline[:68].rstrip() + "…"
    suffix = f" 외 {total - 1}건" if total > 1 else ""
    warn = " ⚠️" if alerts else ""
    return f"[네오배터리 알림]{warn} {headline}{suffix}"


def send_notification(
    new_items: dict,
    recipient: str,
    gmail_user: str,
    gmail_password: str,
    alerts: list[dict] | None = None,
) -> None:
    alerts = alerts or []
    naver = new_items.get("naver", [])
    nbm = new_items.get("nbm", [])
    nbm_pages = new_items.get("nbm_pages", [])
    youtube = new_items.get("youtube", [])
    google_news = new_items.get("google_news", [])
    mentions = new_items.get("mentions", [])
    total = len(naver) + len(nbm) + len(nbm_pages) + len(youtube) + len(google_news) + len(mentions)

    tz = ZoneInfo("America/Toronto")
    now = datetime.now(tz)
    timestamp = now.strftime("%Y-%m-%d %I:%M %p")
    tz_abbr = now.strftime("%Z")

    context = dict(
        timestamp=timestamp,
        tz_abbr=tz_abbr,
        total=total,
        naver=naver,
        nbm=nbm,
        nbm_pages=nbm_pages,
        youtube=youtube,
        google_news=google_news,
        mentions=mentions,
        alerts=alerts,
    )

    html_env = Environment(loader=BaseLoader(), autoescape=True)
    plain_env = Environment(loader=BaseLoader())
    for env in (html_env, plain_env):
        env.filters["date"] = _fmt_date
    html_body = html_env.from_string(EMAIL_TEMPLATE).render(**context)
    plain_body = plain_env.from_string(PLAIN_TEMPLATE).render(**context)

    # 메일 본문과 같은 우선순위: 공식 뉴스 → 웹사이트 변경 → 뉴스 → YouTube
    subject = _subject([nbm, nbm_pages, google_news, naver, youtube], mentions, total, alerts)

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_user
    msg["To"] = recipient
    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    _send_with_retry(msg, gmail_user, gmail_password, recipient)
    logger.info("Email sent to %s: %d new items", recipient, total)


def _send_with_retry(
    msg: MIMEMultipart,
    gmail_user: str,
    gmail_password: str,
    recipient: str,
    max_retries: int = 3,
) -> None:
    delay = 2
    for attempt in range(1, max_retries + 1):
        try:
            with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
                server.ehlo()
                server.starttls()
                server.login(gmail_user, gmail_password)
                server.sendmail(gmail_user, [recipient], msg.as_string())
            return
        except Exception as e:
            logger.warning("Email attempt %d/%d failed: %s", attempt, max_retries, e)
            if attempt < max_retries:
                time.sleep(delay)
                delay *= 2
    raise RuntimeError(f"Failed to send email after {max_retries} attempts")
