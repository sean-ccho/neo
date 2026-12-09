import re
from datetime import datetime, timedelta, timezone

# 회사 정식 명칭: 있으면 무조건 관련 기사.
# 띄어쓰기·문장부호를 없앤 형태로 비교한다 ("네오 배터리 머티리얼즈", "NEO배터리머티리얼즈" 등)
COMPANY_NAMES = ["네오배터리머티리얼즈", "neo배터리머티리얼즈", "neobatterymaterials"]

# 약칭: 다른 뜻으로도 쓰여서(맥북 네오, REDMI Headphones Neo 등) 제외어·기기명 검사를 거친다.
# 문장부호를 건너뛰면 "Headphones Neo – 배터리 잔량"이 걸리므로 띄어쓰기 한 칸만 허용한다.
_SHORT_NAME_KO_RE = re.compile(r"네오\s?[배베]터리|NEO\s?배터리", re.I)
# 영문 약칭은 대문자 B로 고유명사처럼 쓴 경우만 ("Edge 70 Neo battery life" 같은 기기 리뷰 제외)
_SHORT_NAME_EN_RE = re.compile(r"\b(?:NEO|Neo)[\s-]?Battery\b")
# 이름에 "Neo"가 들어간 기기들 — 약칭으로 매칭됐을 때 제목에 있으면 제외
_DEVICE_RE = re.compile(
    r"\b(?:macbook|motorola|moto|dji|galaxy|iqoo|realme|vivo|oppo|oneplus|xiaomi|redmi|poco|"
    r"huawei|pixel|iphone|ipad|xperia|nokia|tecno|infinix|fosi|smartphone|phone|laptop|"
    r"earbuds|headphones?|tablet|smartwatch|e-?bike|scooter)\b"
    r"|헤드폰|이어폰|이어버드|스마트폰|휴대폰|갤럭시|아이폰|아이패드|레드미|샤오미|노트북|태블릿|스마트워치",
    re.I,
)

BLOCKLIST = [
    "맥북", "macbook", "mac book", "자전거", "소셜라이딩",
    "치과", "dental", "doctus", "덴티미", "보조배터리",
]

# 대표 이름: 동명이인(KAIST 출신 방송인 허성범 등)이 많아 사업 관련 단어가 함께 있을 때만
CEO_NAMES = ["허성범", "spencerhuh"]
# 주의: "전지"는 넣지 않는다 — 방송인 허성범이 출연한 '전지적 참견 시점' 기사가 걸림
CEO_CONTEXT = ["배터리", "battery", "음극", "anode", "실리콘", "silicon", "드론", "drone",
               "방산", "defen", "이차전지", "파운드리", "foundry", "전극", "논차이나", "ndaa", "nbm"]


def _compact(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


# Yahoo Finance / TradingView 등의 주식 시세·재무 데이터 페이지 (뉴스가 아님)
#   "NEO Battery Materials Ltd (1BC.HM) options chain"
#   "NEO Battery Materials Ltd. (NBMFF) Analyst Insights, Price Targets & Recommendations"
#   "1BC.HA interactive stock chart | NEO Battery Materials Ltd. R stock"
#   "Debt to assets ratio of NEO Battery Materials Ltd – DUS:1BC"
# "(NBM) Wins Korean Defense Battery Contract" 처럼 티커 뒤에 동사가 오는 실제 뉴스는 통과한다.
_QUOTE_PAGE_RE = re.compile(
    r"\([A-Z0-9]{2,6}(?:\.[A-Z]{1,3})?\)\s*"
    r"(?:stock\s+(?:price|major|historical|forum)|company\s+profile|latest\s+(?:stock|press)|"
    r"recent\s+insider|insider\s+(?:transactions|ownership)|options\s+chain|balance\s+sheet|"
    r"income\s+statement|cash\s+flow|valuation|analyst\s+(?:ratings|insights)|"
    r"interactive\s+(?:stock\s+)?chart|seasonal\s+returns|major\s+holders|"
    r"historical\s+(?:prices|data)|key\s+statistics|financials|profile|statistics)"
    r"|^[A-Z0-9]{2,6}\.[A-Z]{1,3}\s"
    r"|\s[–—-]\s[A-Z]{2,5}:[A-Z0-9]{2,6}$",
    re.I,
)

# 사진 캡션이 기사처럼 색인된 경우: "사진 왼쪽부터 ... 대표"
_PHOTO_CAPTION_RE = re.compile(r"^\W*(?:사진\s*)?(?:왼쪽|오른쪽)(?:부터|에서)")


def strip_source_suffix(title: str) -> str:
    """Google News 제목 끝의 " - 언론사명"을 제거한다."""
    head, sep, tail = title.rpartition(" - ")
    if sep and head and len(tail) <= 40:
        return head.strip()
    return title


def is_junk(title: str) -> bool:
    title = title.strip()
    candidates = {title, strip_source_suffix(title)}
    return any(_QUOTE_PAGE_RE.search(t) or _PHOTO_CAPTION_RE.search(t) for t in candidates)


def is_relevant(title: str, description: str = "") -> bool:
    if is_junk(title):
        return False
    raw = title + " " + description
    text = _compact(raw)

    if any(name in text for name in COMPANY_NAMES):
        return True

    if any(bl in raw.lower() for bl in BLOCKLIST):
        return False
    if (_SHORT_NAME_KO_RE.search(raw) or _SHORT_NAME_EN_RE.search(raw)) and not _DEVICE_RE.search(title):
        return True
    if any(name in text for name in CEO_NAMES):
        return any(word in text for word in CEO_CONTEXT)
    return False


def parse_pub_date(date_str: str) -> datetime | None:
    """Parse various date string formats into a UTC-aware datetime."""
    if not date_str:
        return None
    s = date_str.strip()

    # Naver relative: "5일 전", "1주 전", "3개월 전", "2시간 전"
    m = re.match(r"^(\d+)(시간|분|초)\s*전$", s)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        delta = timedelta(hours=n) if unit == "시간" else timedelta(minutes=n) if unit == "분" else timedelta(seconds=n)
        return datetime.now(timezone.utc) - delta

    m = re.match(r"^(\d+)일\s*전$", s)
    if m:
        return datetime.now(timezone.utc) - timedelta(days=int(m.group(1)))

    m = re.match(r"^(\d+)주\s*전$", s)
    if m:
        return datetime.now(timezone.utc) - timedelta(weeks=int(m.group(1)))

    m = re.match(r"^(\d+)개월\s*전$", s)
    if m:
        return datetime.now(timezone.utc) - timedelta(days=int(m.group(1)) * 30)

    # Naver absolute: "2026.03.08." or "2026.03.08"
    m = re.match(r"^(\d{4})\.(\d{2})\.(\d{2})", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
        except ValueError:
            return None

    # ISO: "2026-04-01" or "2026-04-01T00:00:00" or with timezone
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=timezone.utc)
        except ValueError:
            return None

    # English long form: "April 1, 2026" / "March 19, 2026"
    try:
        dt = datetime.strptime(s, "%B %d, %Y")
        return dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    return None


def is_within_days(date_str: str, days: int = 7) -> bool:
    """Return True if the date is within the last `days` days. Returns True on parse failure (safe include)."""
    dt = parse_pub_date(date_str)
    if dt is None:
        return True
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return dt >= cutoff
