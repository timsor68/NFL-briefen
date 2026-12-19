#!/usr/bin/env python3
"""
Hamtar NFL/NCAA-nyheter server-side (inga CORS-restriktioner har, till skillnad
fran webblasaren) och skriver dem till news.json, som sidan sedan bara laser
som en vanlig statisk fil. Ersatter den tidigare klientsidan-losningen med
allorigins/codetabs/corsproxy.io - dessa gratisproxyer visade sig opalitliga
(nere/blockerade) och orsakade att nyhetsfliken antingen fastnade i evig
laddning eller foll tillbaka pa statiska exempelartiklar. Kors av
.github/workflows/news.yml en gang i timmen.
"""
import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

ESPN_NEWS_ENDPOINTS = {
    'nfl': 'https://site.api.espn.com/apis/site/v2/sports/football/nfl/news?limit=50',
    'ncaa': 'https://site.api.espn.com/apis/site/v2/sports/football/college-football/news?limit=50',
}
FOX_PARTNER_KEY = 'MB0Wehpmuj2lUhuRhQaafhBjAJqaPU244mlTDK1i'
FOX_RSS_ENDPOINTS = {
    'nfl': f'https://api.foxsports.com/v2/content/optimized-rss?partnerKey={FOX_PARTNER_KEY}&size=30&tags=fs/nfl',
    'ncaa': f'https://api.foxsports.com/v2/content/optimized-rss?partnerKey={FOX_PARTNER_KEY}&size=30&tags=fs/cfb',
}
LEGACY_RSS = {
    'nfl': [
        ('ESPN NFL', 'https://www.espn.com/espn/rss/nfl/news'),
        ('Yahoo NFL', 'https://sports.yahoo.com/nfl/rss/'),
    ],
    'ncaa': [
        ('ESPN College Football', 'https://www.espn.com/espn/rss/ncf/news'),
        ('CollegeFootballTalk', 'https://collegefootballtalk.nbcsports.com/feed/'),
    ],
    'insider': [
        ('ProFootballTalk', 'https://profootballtalk.nbcsports.com/feed/'),
        ('Bleacher Report Rykten', 'https://bleacherreport.com/articles/feed/nfl'),
    ],
}
ESPN_CONTRIBUTORS = [('adam-schefter', 'Adam Schefter'), ('ian-rapoport', 'Ian Rapoport')]
ALL_NAMED_INSIDERS = ['Adam Schefter', 'Ian Rapoport', 'Tom Pelissero', 'Mike Garafolo', 'Judy Battista', 'Jonathan Jones', 'Jay Glazer']
CBS_NFL_RSS = 'https://www.cbssports.com/rss/headlines/nfl/'
CBS_COLLEGE_RSS = 'https://www.cbssports.com/rss/headlines/college-football/'
NFL_NEWS_PAGE = 'https://www.nfl.com/news/'
INSIDER_SIGNAL_KEYWORDS = ['trade', 'rumor', 'signing', 'signs', 'agrees to terms', 'contract', 'sources',
                           'source:', 'reportedly', 'update', 'deal', 'holds out', 'free agency',
                           'negotiation', 'insider', 'suspended', 'released', 'waived']

HEADERS = {'User-Agent': 'Mozilla/5.0 (compatible; NFL-briefen-fetcher/1.0; '
                         '+https://timsor68.github.io/NFL-briefen/)'}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse_rfc822(date_str):
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return now_iso()


def strip_html(text):
    return re.sub('<[^<]+?>', '', text or '').strip()


def fetch_espn_news(sport_key, source_label):
    try:
        import xml.etree.ElementTree  # noqa (import kept local-scope clean)
        raw = http_get(ESPN_NEWS_ENDPOINTS[sport_key])
        data = json.loads(raw)
        out = []
        for a in data.get('articles', []):
            title = a.get('headline') or ''
            if not title:
                continue
            byline = a.get('byline')
            out.append({
                'title': title,
                'link': (a.get('links') or {}).get('web', {}).get('href', '#'),
                'description': a.get('description') or '',
                'pubDate': a.get('published') or a.get('lastModified') or now_iso(),
                'source': f"{source_label} · {byline}" if byline else source_label,
                'thumbnail': ((a.get('images') or [{}])[0]).get('url', ''),
            })
        return out
    except Exception as e:
        print(f"ESPN news error ({sport_key}): {e}", file=sys.stderr)
        return []


def fetch_espn_contributor(slug, display_name):
    """Use ESPN's reporter pages as a server-side source, not a browser proxy."""
    url = f'https://site.web.api.espn.com/apis/v2/flex?contributor={slug}&limit=25&pubkey=contributor-page'
    page_url = f'https://www.espn.com/contributor/{slug}'
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)
    out = []
    try:
        data = json.loads(http_get(url, timeout=8))
        for column in data.get('columns', []):
            for section in column.get('items') or []:
                for item in section.get('feed') or []:
                    desc = item.get('descriptions') or {}
                    title = strip_html(desc.get('headline') or desc.get('title') or '')
                    title = re.sub(r'\s+', ' ', title)
                    raw_date = (item.get('dates') or {}).get('created')
                    if not title or not raw_date:
                        continue
                    try:
                        date = datetime.fromisoformat(raw_date.replace('Z', '+00:00'))
                    except (ValueError, AttributeError):
                        continue
                    if date.tzinfo is None or date < cutoff:
                        continue
                    out.append({
                        'title': title,
                        'link': page_url,
                        'description': '',
                        'pubDate': date.isoformat(),
                        'source': f'ESPN · {display_name}s flöde',
                        'thumbnail': '',
                    })
    except (OSError, ValueError, TypeError, AttributeError) as e:
        print(f"ESPN contributor error ({slug}): {e}", file=sys.stderr)
    return out


def editorial_link(base, href, prefix):
    url = urlsplit(urljoin(base, href.strip()))
    if (url.scheme != 'https' or url.hostname != urlsplit(base).hostname
            or not re.fullmatch(re.escape(prefix) + r'[a-z0-9][a-z0-9-]*/?', url.path)):
        return ''
    return f'https://{url.hostname}{url.path}'


def editorial_entry(title, link, description, published, source):
    title = re.sub(r'\s+', ' ', strip_html(title))
    if not (title and link and published):
        return None
    if re.search(r'\b(?:promo code|bonus bets|best bets|betting promos?|picks against the spread|odds|sportsbook)\b', title, re.I):
        return None
    try:
        try:
            date = datetime.fromisoformat(published.strip().replace('Z', '+00:00'))
        except ValueError:
            date = parsedate_to_datetime(published.strip())
        if date.tzinfo is None:
            return None
        now = datetime.now(timezone.utc)
        if not now - timedelta(days=14) <= date <= now + timedelta(minutes=5):
            return None
    except (ValueError, TypeError, AttributeError):
        return None
    return {'title': title, 'link': link, 'description': strip_html(description)[:200],
            'pubDate': date.isoformat(), 'source': source, 'thumbnail': ''}


class NFLArticleCards(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.card = None
        self.paragraph = None
        self.items = []

    def handle_starttag(self, tag, attribs):
        a = dict(attribs)
        if tag == 'a':
            label = a.get('aria-label') or ''
            link = editorial_link(NFL_NEWS_PAGE, a.get('href') or '', '/news/')
            marker = 'news - Read article: '
            self.card = dict(title=label[len(marker):], link=link, date='', paragraphs=[]) if link and label.startswith(marker) else None
        elif self.card and tag == 'time':
            self.card['date'] = a.get('datetime') or ''
        elif self.card and tag == 'p':
            self.paragraph = []

    def handle_data(self, text):
        if self.card and self.paragraph is not None:
            self.paragraph.append(text)

    def handle_endtag(self, tag):
        if self.card and tag == 'p' and self.paragraph is not None:
            self.card['paragraphs'].append(''.join(self.paragraph).strip())
            self.paragraph = None
        if tag == 'a' and self.card:
            card, self.card = self.card, None
            self.paragraph = None
            snippet = next((p for p in card['paragraphs'] if p and p != card['title']), '')
            item = editorial_entry(card['title'], card['link'], snippet, card['date'], 'NFL.com')
            if item:
                self.items.append(item)


def fetch_nfl_news():
    try:
        parser = NFLArticleCards()
        parser.feed(http_get(NFL_NEWS_PAGE, timeout=8).decode('utf-8', 'replace'))
        return parser.items
    except (OSError, ValueError, TypeError) as e:
        print(f"NFL.com news error: {e}", file=sys.stderr)
        return []


def fetch_cbs_news(sport='nfl'):
    import xml.etree.ElementTree as ET
    url = CBS_COLLEGE_RSS if sport == 'ncaa' else CBS_NFL_RSS
    prefix = '/college-football/news/' if sport == 'ncaa' else '/nfl/news/'
    try:
        root = ET.fromstring(http_get(url, timeout=8))
        out = []
        for node in root.findall('.//item'):
            author = (node.findtext('{http://purl.org/dc/elements/1.1/}creator') or '').strip()
            link = editorial_link(url, node.findtext('link') or '', prefix)
            item = editorial_entry(node.findtext('title') or '', link, node.findtext('description') or '',
                                   node.findtext('pubDate') or '', f'CBS Sports · {author}' if author else 'CBS Sports')
            if item:
                out.append(item)
        return out
    except (OSError, ValueError, ET.ParseError) as e:
        print(f"CBS Sports RSS error: {e}", file=sys.stderr)
        return []


def fetch_fox_rss(sport_key):
    import xml.etree.ElementTree as ET
    wanted_category = 'college-football' if sport_key == 'ncaa' else 'nfl'
    ns = {'media': 'http://search.yahoo.com/mrss/'}
    try:
        raw = http_get(FOX_RSS_ENDPOINTS[sport_key])
        root = ET.fromstring(raw)
        out = []
        for item in root.findall('.//item'):
            category = (item.findtext('category') or '').strip().lower()
            if category != wanted_category:
                continue
            title = (item.findtext('title') or '').strip()
            if not title:
                continue
            link = (item.findtext('link') or '#').strip()
            description = (item.findtext('description') or '').strip()
            pub_date_text = item.findtext('pubDate') or ''
            media = item.find('media:content', ns)
            if media is None:
                media = item.find('media:thumbnail', ns)
            thumbnail = media.get('url') if media is not None else ''
            out.append({
                'title': title,
                'link': link,
                'description': description,
                'pubDate': parse_rfc822(pub_date_text) if pub_date_text else now_iso(),
                'source': 'FOX Sports',
                'thumbnail': thumbnail,
            })
        return out
    except Exception as e:
        print(f"FOX RSS error ({sport_key}): {e}", file=sys.stderr)
        return []


def fetch_legacy_rss(feeds):
    import xml.etree.ElementTree as ET
    out = []
    for name, url in feeds:
        try:
            raw = http_get(url)
            root = ET.fromstring(raw)
            for item in root.findall('.//item'):
                title = (item.findtext('title') or '').strip()
                if not title:
                    continue
                link = (item.findtext('link') or '#').strip()
                desc = strip_html(item.findtext('description') or '')[:180]
                pub_date_text = item.findtext('pubDate') or ''
                out.append({
                    'title': title,
                    'link': link,
                    'description': (desc + '...') if desc else '',
                    'pubDate': parse_rfc822(pub_date_text) if pub_date_text else now_iso(),
                    'source': name,
                    'thumbnail': '',
                })
        except Exception as e:
            print(f"Legacy RSS error ({name}): {e}", file=sys.stderr)
    return out


def dedupe(articles):
    seen = set()
    out = []
    for a in articles:
        key = (a.get('title') or '').strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(a)
    return out


def sort_desc(articles):
    def keyfn(a):
        try:
            return datetime.fromisoformat(a['pubDate'].replace('Z', '+00:00'))
        except Exception:
            return datetime.min.replace(tzinfo=timezone.utc)
    return sorted(articles, key=keyfn, reverse=True)


THE_INSIDERS_RSS = ('https://www.omnycontent.com/d/playlist/e73c998e-6e60-432f-8610-ae210140c5b1/'
                    '0414225e-5167-477f-9f83-ae390070e4d2/3e412703-0644-468e-9001-ae390070e4db/podcast.rss')
PELISSERO_DID = 'did:plc:wyd67i6kjxrsvw5cs776uhe6'
PELISSERO_FEED = ('https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor=' +
                  PELISSERO_DID + '&filter=posts_no_replies&limit=18')


def fetch_pelissero():
    """Link to the reporter's own dated posts, not mentions or reposts."""
    out = []
    try:
        feed = json.loads(http_get(PELISSERO_FEED, timeout=8)).get('feed', [])
        for entry in feed:
            post = entry.get('post') or {}
            record = post.get('record') or {}
            if (entry.get('reason') or record.get('reply') or
                    (post.get('author') or {}).get('did') != PELISSERO_DID):
                continue
            match = re.fullmatch(r'at://' + re.escape(PELISSERO_DID) +
                                 r'/app\.bsky\.feed\.post/([a-z0-9]{13})', post.get('uri', ''))
            first = (record.get('text') or '').split('\n', 1)[0].strip()
            title = re.split(r'(?<=[.!?])\s+', first, maxsplit=1)[0]
            if not match or not re.search(
                    r'\b(?:sources?|reports?|reported|signs?|signing|agreed|extension|out for|trade|will start|suffered)\b',
                    title, re.I):
                continue
            if len(title) > 160:
                title = title[:157].rsplit(' ', 1)[0] + '…'
            item = editorial_entry(title, f'https://bsky.app/profile/{PELISSERO_DID}/post/{match[1]}',
                                   '', record.get('createdAt', ''), 'The Ringer · Tom Pelissero (Bluesky)')
            if item:
                out.append(item)
    except (OSError, ValueError, TypeError, AttributeError) as e:
        print(f"Tom Pelissero source error: {e}", file=sys.stderr)
    return sort_desc(out)[:5]


def fetch_nfl_insiders_podcast():
    """Use only the original show's episodes when Battista is on the listed panel."""
    import xml.etree.ElementTree as ET
    from html import unescape
    out = []
    try:
        root = ET.fromstring(http_get(THE_INSIDERS_RSS, timeout=8))
        for node in root.findall('./channel/item')[:60]:
            link = editorial_link('https://omny.fm', node.findtext('link') or '', '/shows/nfl-the-insiders/')
            if not link:
                continue
            description = ' '.join(unescape(strip_html(node.findtext('description') or '')).split())
            roster = re.search(r'\bjoined by\s+(?:the\s+)?NFL Insiders\s+([^.!?]{1,250}?)'
                               r'\s+to\b', description, re.I)
            if not roster or not re.search(r'\bJudy Battista\b', roster[1], re.I):
                continue
            title = node.findtext('title') or ''
            if not title.startswith('The Insiders Podcast:'):
                continue
            item = editorial_entry(title, link, '', node.findtext('pubDate') or '',
                                   'NFL Network · Podd med Judy Battista')
            if item:
                out.append(item)
    except (OSError, ValueError, TypeError, ET.ParseError) as e:
        print(f"NFL Network podcast error: {e}", file=sys.stderr)
    return sort_desc(out)[:4]


def recent_published_reporter_items():
    """A temporary source failure must not discard already published originals."""
    try:
        with open('news.json', encoding='utf-8') as f:
            entries = json.load(f).get('insider', [])
    except (OSError, ValueError, AttributeError):
        return [], []
    groups = [[], []]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        link = entry.get('link') or ''
        source = entry.get('source')
        if (source == 'The Ringer · Tom Pelissero (Bluesky)' and
                re.fullmatch(r'https://bsky\.app/profile/' + re.escape(PELISSERO_DID)
                             + r'/post/[a-z0-9]{13}', link)):
            index = 0
        elif (source == 'NFL Network · Podd med Judy Battista' and
              editorial_link('https://omny.fm', link, '/shows/nfl-the-insiders/') == link and link):
            index = 1
        else:
            continue
        item = editorial_entry(entry.get('title'), link, '', entry.get('pubDate'), source)
        if item:
            groups[index].append(item)
    return groups


def select_insider_articles(existing, new_groups):
    # Keep two current originals per added source even when one outlet floods the list.
    featured = dedupe([item for group in new_groups for item in group[:2]])
    featured_links = {item['link'] for item in featured}
    all_items = sort_desc(dedupe(featured + [item for group in new_groups for item in group] + existing))
    return sort_desc(featured + [item for item in all_items if item['link'] not in featured_links][:50 - len(featured)])


def build():
    espn_nfl = fetch_espn_news('nfl', 'ESPN NFL')
    fox_nfl = fetch_fox_rss('nfl')
    espn_ncaa = fetch_espn_news('ncaa', 'ESPN College Football')
    fox_ncaa = fetch_fox_rss('ncaa')

    legacy_nfl = fetch_legacy_rss(LEGACY_RSS['nfl'])
    legacy_ncaa = fetch_legacy_rss(LEGACY_RSS['ncaa'])
    legacy_insider = fetch_legacy_rss(LEGACY_RSS['insider'])
    nfl_official = fetch_nfl_news()
    cbs_nfl = fetch_cbs_news()
    cbs_ncaa = fetch_cbs_news('ncaa')
    contributor_news = [item for slug, name in ESPN_CONTRIBUTORS
                        for item in fetch_espn_contributor(slug, name)]

    nfl_articles = sort_desc(dedupe(espn_nfl + fox_nfl + nfl_official + cbs_nfl + legacy_nfl))
    ncaa_articles = sort_desc(dedupe(espn_ncaa + fox_ncaa + cbs_ncaa + legacy_ncaa))

    general_pool = espn_nfl + fox_nfl + nfl_official + cbs_nfl
    named_lower = [n.lower() for n in ALL_NAMED_INSIDERS]
    step1 = [a for a in general_pool if any(n in (a.get('source') or '').lower() for n in named_lower)]

    def has_signal(a):
        t = (a.get('title') or '').lower()
        d = (a.get('description') or '').lower()
        return any(k in t or k in d for k in INSIDER_SIGNAL_KEYWORDS)

    step2 = [a for a in general_pool if has_signal(a)]
    cached_pelissero, cached_battista = recent_published_reporter_items()
    insider_articles = select_insider_articles(
        contributor_news + step1 + step2 + legacy_insider,
        [sort_desc(dedupe(fetch_pelissero() + cached_pelissero))[:5],
         sort_desc(dedupe(fetch_nfl_insiders_podcast() + cached_battista))[:4]],
    )

    return {
        'generatedAt': now_iso(),
        'nfl': nfl_articles[:50],
        'ncaa': ncaa_articles[:50],
        'insider': insider_articles[:50],
    }


NEWS_SECTIONS = ('nfl', 'ncaa', 'insider')


def merge_news_sections(result, previous):
    """A failed section cannot erase or redate its last usable snapshot."""
    timestamps = {}
    previous_meta = previous.get('sectionStatus') or {}
    for key in NEWS_SECTIONS:
        if result[key]:
            timestamps[key] = {'status': 'fresh', 'updatedAt': result['generatedAt']}
            continue
        rows = previous.get(key)
        old_meta = previous_meta.get(key) or {}
        old_date = old_meta.get('updatedAt') or previous.get('generatedAt')
        if isinstance(rows, list) and rows and isinstance(old_date, str) and old_date:
            result[key] = rows
            timestamps[key] = {'status': 'saved', 'updatedAt': old_date}
        else:
            timestamps[key] = {'status': 'unavailable', 'updatedAt': None}
    result['sectionStatus'] = timestamps
    return result


def main():
    result = build()
    empty_sections = [section for section in NEWS_SECTIONS if not result[section]]
    if len(empty_sections) == len(NEWS_SECTIONS):
        print("::error::No usable NFL, NCAA or Insider articles; news.json left unchanged.", file=sys.stderr)
        return 1
    try:
        with open('news.json', encoding='utf-8') as f:
            previous = json.load(f)
        if not isinstance(previous, dict):
            previous = {}
    except (OSError, ValueError):
        previous = {}
    result = merge_news_sections(result, previous)
    if empty_sections:
        print("::warning::Could not refresh: " + ', '.join(
            key + ' (' + result['sectionStatus'][key]['status'] + ')' for key in empty_sections), file=sys.stderr)

    with open('news.json', 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"Wrote news.json: nfl={len(result['nfl'])} ncaa={len(result['ncaa'])} "
          f"insider={len(result['insider'])}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
