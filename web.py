"""
Internet access for the harness (standard library only): DuckDuckGo search + page fetch as text.
Used by the web_search / web_fetch tools so the model can look up things it doesn't know.
"""
import html
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Safari/605.1.15"


def _get(url, data=None, timeout=20):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(3_000_000)
        charset = r.headers.get_content_charset() or "utf-8"
        return r.geturl(), r.headers.get_content_type(), raw.decode(charset, "replace")


def _clean(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def _real_url(href):
    """DuckDuckGo wraps links as //duckduckgo.com/l/?uddg=<real url>."""
    if "uddg=" in href:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(href if href.startswith("http") else "https:" + href).query)
        return q.get("uddg", [href])[0]
    return "https:" + href if href.startswith("//") else href


def search(query, max_results=8):
    """Returns a list of {title, url, snippet}."""
    _, _, page = _get("https://html.duckduckgo.com/html/", data=urllib.parse.urlencode({"q": query}).encode())
    results = []
    blocks = re.split(r'<div class="result results_links', page)[1:]
    for b in blocks:
        a = re.search(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', b, re.S)
        if not a:
            continue
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', b, re.S)
        url = _real_url(html.unescape(a.group(1)))
        if "duckduckgo.com/y.js" in url:            # ads
            continue
        results.append({"title": _clean(a.group(2)), "url": url, "snippet": _clean(snip.group(1) if snip else "")})
        if len(results) >= max_results:
            break
    if not results:                                 # fallback: the lite page
        _, _, page = _get("https://lite.duckduckgo.com/lite/?" + urllib.parse.urlencode({"q": query}))
        links = re.findall(r'<a[^>]+href="([^"]+)"[^>]*class=.result-link.[^>]*>(.*?)</a>', page, re.S)
        snips = re.findall(r'class=.result-snippet.[^>]*>(.*?)</td>', page, re.S)
        for i, (href, title) in enumerate(links[:max_results]):
            results.append({"title": _clean(title), "url": _real_url(html.unescape(href)),
                            "snippet": _clean(snips[i]) if i < len(snips) else ""})
    return results


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "iframe", "template"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "pre", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip, self.title, self._in_title = [], 0, "", False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")
        if tag in ("h1", "h2", "h3"):
            self.parts.append("## ")
        if tag == "li":
            self.parts.append("- ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)


def fetch(url, max_chars=10_000):
    """Returns (final_url, title, text)."""
    if not re.match(r"^https?://", url):
        url = "https://" + url
    final, ctype, body = _get(url)
    if "html" not in ctype:
        return final, "", body[:max_chars]
    p = _TextExtractor()
    p.feed(body)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.parts))
    lines = [l.strip() for l in text.split("\n")]
    lines = [l for l in lines if l and l not in ("-", "##", "## -", "- ##") and len(l.strip("-#• ")) > 1]
    text = "\n".join(lines)
    return final, p.title.strip(), text[:max_chars]
