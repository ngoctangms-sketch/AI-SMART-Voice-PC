"""Mở website hoặc kết quả Google, không tìm API, đọc trang hay chạy shell."""
from dataclasses import dataclass
import logging
import re
import unicodedata
from urllib.parse import quote, unquote, urlencode, urlsplit, urlunsplit
import webbrowser


def folded(text):
    text = unicodedata.normalize('NFKC', text).casefold().replace('đ', 'd')
    return ''.join(c for c in unicodedata.normalize('NFD', text)
                   if unicodedata.category(c) != 'Mn')


# Chỉ URL đã được người dùng chỉ định và đối chiếu với trang chính thức.
SITES = {
    'baomoi': ('Báo Mới', 'https://baomoi.com', ('bao moi', 'baomoi', 'baomoi.com')),
    '24h': ('Báo 24h', 'https://www.24h.com.vn', ('bao 24h', '24h', 'bao 24 gio', '24 gio', '24 h', '24h.net', '24h.com.vn', 'www.24h.com.vn')),
    'vnexpress': ('VnExpress', 'https://vnexpress.net', ('vnexpress', 'vn express', 'v n express', 'bao vnexpress', 'vnexpress.net')),
    'tuoitre': ('Tuổi Trẻ', 'https://tuoitre.vn', ('tuoi tre', 'bao tuoi tre', 'tuoitre', 'tuoitre.vn')),
    'dantri': ('Dân Trí', 'https://dantri.com.vn', ('dan tri', 'bao dan tri', 'dantri', 'dantri.com.vn')),
    'thanhnien': ('Thanh Niên', 'https://thanhnien.vn', ('thanh nien', 'bao thanh nien', 'thanhnien', 'thanhnien.vn')),
    'vietnamnet': ('VietnamNet', 'https://vietnamnet.vn', ('vietnamnet', 'vietnam net', 'viet nam net', 'bao vietnamnet', 'vietnamnet.vn')),
    'google': ('Google', 'https://www.google.com', ('google', 'gu go', 'gu gol', 'google.com', 'www.google.com')),
    'youtube': ('YouTube', 'https://www.youtube.com', ('youtube', 'you tube', 'youtube.com', 'www.youtube.com')),
}
# Public service websites also work with 'vào', 'trang' and spoken domains.
SITES.update({
    'olm': ('OLM', 'https://olm.vn', ('olm', 'o l m', 'o el em', 'o eo em', 'o lo mo', 'olm.vn')),
    'vtvgo': ('VTV Go', 'https://vtvgo.vn', ('vtvgo', 'vtv go', 'v t v go', 've te ve go', 'vtvgo.vn')),
    'zing': ('Zing MP3', 'https://zingmp3.vn/', ('zing', 'zing mp3', 'zingmp3', 'zing mp 3', 'zing m p 3', 'zing em pi ba', 'zing em pe ba', 'nhac zing', 'zingmp3.vn', 'mp3.zing.vn')),
    'zalo': ('Zalo Web', 'https://chat.zalo.me/', ('zalo', 'za lo', 'zalo web', 'chat.zalo.me')),
})
NEWS_SITE_KEYS = frozenset({'baomoi','24h','vnexpress','tuoitre','dantri','thanhnien','vietnamnet'})
SITE_ALIASES = {alias: key for key, (_, _, aliases) in SITES.items() for alias in aliases}
DOWNLOAD_SUFFIXES = ('.exe', '.msi', '.msix', '.bat', '.cmd', '.ps1', '.vbs', '.js', '.apk',
                     '.zip', '.rar', '.7z', '.iso', '.pdf', '.mp3', '.mp4', '.doc', '.docx', '.xlsx')


def spoken_address(text):
    return re.sub(r'\s*\.\s*', '.', re.sub(r'\s+(?:chấm|cham)\s+', '.', text, flags=re.I))


def spoken_domain(text):
    return folded(spoken_address(text))


def safe_url(value):
    """Kiểm tra cú pháp URL; không DNS/request, không suy đoán server đang hoạt động."""
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise ValueError('Địa chỉ website không hợp lệ.')
    if re.search(r'[\s\x00-\x1f\x7f\\]', value):
        raise ValueError('Địa chỉ website chứa ký tự không hợp lệ.')
    if re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', value) and not re.match(r'^https?://', value, re.I):
        raise ValueError('Chỉ hỗ trợ website HTTP hoặc HTTPS.')
    parts = urlsplit(value if '://' in value else 'https://' + value)
    if parts.scheme.lower() not in ('http', 'https') or parts.username is not None or parts.password is not None:
        raise ValueError('Không mở địa chỉ chứa tài khoản hoặc giao thức khác HTTP/HTTPS.')
    try:
        host = (parts.hostname or '').encode('idna').decode('ascii').lower()
        port = parts.port
    except (ValueError, UnicodeError):
        raise ValueError('Tên miền không hợp lệ.') from None
    labels = host.split('.')
    if len(host) > 253 or len(labels) < 2 or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels):
        raise ValueError('Tên miền không hợp lệ.')
    if not re.fullmatch(r'(?:[a-z]{2,63}|xn--[a-z0-9-]{2,59})', labels[-1]) or port not in (None, 80, 443):
        raise ValueError('Chỉ mở tên miền website với cổng HTTP/HTTPS thông thường.')
    decoded_path = unquote(parts.path).lower()
    if decoded_path.endswith(DOWNLOAD_SUFFIXES) or re.search(r'(?:^|&)(?:download|attachment)=', parts.query, re.I):
        raise ValueError('Không tự mở liên kết tải tệp bằng lệnh website.')
    # Luôn dùng HTTPS; không hạ cấp HTTP khi TLS lỗi.
    return urlunsplit(('https', host, quote(parts.path, safe='/%:@!$&\'()*+,;=-._~'),
                       quote(parts.query, safe='=&%+/:?@!$\'()*,-._~'), quote(parts.fragment, safe='%/-._~')))


@dataclass(frozen=True)
class WebIntent:
    url: str | None
    mode: str
    query: str = ''
    explicit: bool = True
    error: str = ''


def google_intent(query, explicit=True):
    query = query.strip()[:500]
    if not query:
        return WebIntent(None, 'invalid', error='Anh hãy nói từ khóa hoặc tên website cần tìm.')
    url = 'https://www.google.com/search?' + urlencode({'q': query})
    while len(url) > 2048:
        query = query[:-1]
        url = 'https://www.google.com/search?' + urlencode({'q': query})
    return WebIntent(url, 'google', query, explicit)


def url_intent(value):
    try:
        return WebIntent(safe_url(value), 'website')
    except ValueError as exc:
        return WebIntent(None, 'invalid', error=str(exc))


def parse_web_command(command):
    if not isinstance(command, str):
        return None
    original = re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', command)).strip().rstrip('?.!')
    q = folded(original)
    polite = re.match(r'^(?:hay|lam on|giup (?:anh|toi)|cho (?:anh|toi)(?! xem))\s+', q)
    if polite:
        original, q = original[polite.end():], q[polite.end():]
    search = re.match(r'^(?:tim(?: kiem)?(?: tren)?|tra cuu(?: tren)?)\s+google(?:\s+ve)?(?:\s+|$)', q)
    if search:
        return google_intent(original[search.end():])
    find_site = re.match(r'^tim(?: kiem)?\s+(?:trang web|website|web)\s+', q)
    opening = re.match(r'^(?:mo|vao|truy cap|bat|cho (?:anh|toi) xem)\s+', q)
    if not find_site and not opening:
        return None
    start = (find_site or opening).end()
    target = original[start:].strip()
    target_folded = folded(target)
    # Lệnh ứng dụng Windows chưa biết vẫn đi qua cơ chế ứng dụng cũ.
    if re.match(r'^(?:ung dung|phan mem|app)\b', target_folded):
        return None
    suffix = re.search(r'\s+(?:di|nhe|giup anh|giup toi|cho anh|cho toi|cho anh xem|cho toi xem)$', folded(target))
    if suffix:
        target = target[:suffix.start()]
    marker = re.match(r'^(?:trang web|website|web|trang)\s+', folded(target))
    if marker:
        target = target[marker.end():]
    target = re.sub(r'\s+(?:trên|bằng)\s+(?:trình duyệt|chrome|web)$', '', target, flags=re.I).strip()
    candidate = spoken_domain(target)
    site = SITE_ALIASES.get(candidate)
    if site:
        return WebIntent(SITES[site][1], 'website')
    # Không đưa scheme nguy hiểm, thông tin đăng nhập hoặc đường dẫn máy vào browser.
    if re.match(r'^[a-z][a-z0-9+.-]*:', candidate) or candidate.startswith(('//', '\\')) or '@' in candidate:
        return url_intent(spoken_address(target))
    if '.' in candidate and not re.search(r'\s', candidate):
        return url_intent(spoken_address(target))
    explicit = bool(find_site or marker or re.match(r'^(?:mot\s+)?(?:trang\s+)?bao\b', folded(target)) or q.startswith(('truy cap ', 'cho anh xem ', 'cho toi xem ')))
    return google_intent(target, explicit=explicit)


def requested_news_site(command):
    """Nhận diện nguồn báo được yêu cầu, không biến lệnh đọc thành lệnh mở."""
    q = folded(command).rstrip('?.!')
    match = re.search(r'\b(?:tren|tu)\s+(.+)$', q)
    if not match:
        return None
    key = SITE_ALIASES.get(spoken_domain(match.group(1)))
    return key if key in NEWS_SITE_KEYS else None


def launch_web(intent):
    if intent.url is None:
        logging.warning('[Web] %s', intent.error)
        print('[Web]: ' + intent.error)
        return False
    try:
        url = safe_url(intent.url)
        if not webbrowser.open(url):
            raise OSError('Trình duyệt chưa nhận lệnh.')
        print(f'[Web/{intent.mode}]: Đã gửi yêu cầu mở {url}')
        return True
    except (ValueError, OSError, webbrowser.Error) as exc:
        logging.warning('[Web] Không mở được trình duyệt: %s', exc)
        print('[Web]: Không mở được website; anh hãy thử lại.')
        return False
