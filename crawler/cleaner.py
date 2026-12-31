"""
IRIS - text cleaning and duplicate helpers used by the crawler.

extract_page(html, url) -> dict with title, text, description, language, word_count, emphasis, image_url
                           (or None when the page has too little real text)
canonicalize(url)       -> one standard form of a URL, so the same page is not crawled twice
content_hash(text)      -> fingerprint of the page text, so copies at different URLs are skipped
"""

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import lxml.html

MIN_WORDS = 30  # pages with fewer words are menus, redirects or empty pages

# Elements that never contain article text
DROP_TAGS = [
    "script",
    "style",
    "noscript",
    "template",
    "svg",
    "canvas",
    "iframe",
    "nav",
    "header",
    "footer",
    "aside",
    "form",
    "button",
    "select",
    "input",
    "textarea",
    "address",
]
# ARIA roles used for menus, site headers and footers
DROP_ROLES = {"navigation", "banner", "contentinfo", "search", "complementary", "dialog"}
# class / id words that mark boilerplate (menus, sidebars, cookie bars, ads, edit links ...)
BOILERPLATE = re.compile(
    r"(?:^|[\s_-])(?:sidebar|sidebar-inner|menu|navbar|navbox|nav|breadcrumbs?|cookie|banner|advert|ads|"
    r"social|share|sharing|related|footer|header|toc|skip|popup|newsletter|comments?|"
    r"editsection|mw-editsection|reflist|noprint|mw-jump-link|catlinks|printfooter)(?:$|[\s_-])",
    re.IGNORECASE,
)
PROTECTED = {"html", "body", "main", "article"}
# Where the real content usually lives, most specific first
MAIN_SELECTORS = [
    "//main",
    "//article",
    "//*[@role='main']",
    "//*[@id='main-content']",
    "//*[@id='mw-content-text']",
    "//*[@id='bodyContent']",
    "//*[@id='content']",
]
BLOCK_TAGS = {
    "p",
    "div",
    "li",
    "ul",
    "ol",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "br",
    "tr",
    "td",
    "th",
    "pre",
    "section",
    "dd",
    "dt",
    "dl",
    "blockquote",
    "table",
    "figcaption",
    "hr",
}
# Words the page itself marks as important: bold, italic, underlined, and sub-headings of the main content.
# The ranker gives a small bonus to a query word found here (supervisor's request, December 2026).
EMPHASIS_TAGS = ("b", "strong", "i", "em", "u", "h2", "h3", "h4")
MAX_EMPHASIS_CHARS = 20000
# The picture shown next to a result: the page's own share image (og:image), else the first real picture of its
# main content. Logos, icons and tiny images are skipped.
IMAGE_METAS = [
    "//meta[@property='og:image']/@content",
    "//meta[@property='og:image:url']/@content",
    "//meta[@name='twitter:image']/@content",
    "//link[@rel='image_src']/@href",
]
NOT_A_PICTURE = re.compile(r"logo|icon|avatar|sprite|badge|spinner|pixel|blank|emoji|button|banner", re.IGNORECASE)
MIN_IMAGE_SIDE = 80  # pixels, when the page states the size
TRACKING_PARAMS = re.compile(r"^(utm_\w+|fbclid|gclid|mc_cid|mc_eid|ref|source)$", re.IGNORECASE)


# LaTeX2HTML pages (the IR book) wrap their Next / Up / Previous links between these comments
NAV_COMMENTS = [("navigation panel", "end of navigation panel")]


def _drop_between_comments(doc, start_text, end_text):
    """Remove everything between <!--start_text--> and <!--end_text--> that share a parent."""
    starts = [c for c in doc.iter(lxml.etree.Comment) if (c.text or "").strip().lower() == start_text]
    for start in starts:
        parent = start.getparent()
        if parent is None:
            continue
        doomed, node, end = [start], start.getnext(), None
        while node is not None:
            if isinstance(node, lxml.etree._Comment) and (node.text or "").strip().lower() == end_text:
                end = node
                break
            doomed.append(node)
            node = node.getnext()
        if end is None:  # no closing comment: leave the page untouched
            continue
        keep_tail = end.tail  # text after the closing comment is real content
        before = start.getprevious()
        for el in doomed + [end]:
            parent.remove(el)  # in lxml the tail text goes with the element
        if keep_tail:
            if before is not None:
                before.tail = (before.tail or "") + keep_tail
            else:
                parent.text = (parent.text or "") + keep_tail


# --------------------------------------------------------------------------- URLs
def canonicalize(url):
    """Lower-case scheme and host, drop #fragment, default ports and tracking params, sort the query."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    path = parts.path or "/"
    query = urlencode(
        sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k))
    )
    return urlunsplit((scheme, host, path, query, ""))


# --------------------------------------------------------------------------- text
def normalize_text(text):
    """Collapse spaces inside each line, drop empty lines."""
    lines = (re.sub(r"\s+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def content_hash(text):
    """SHA-1 of the text with case and whitespace ignored."""
    key = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def _first_text(doc, xpaths):
    for xp in xpaths:
        found = doc.xpath(xp)
        if found:
            value = found[0] if isinstance(found[0], str) else found[0].text_content()
            value = re.sub(r"\s+", " ", value).strip()
            if value:
                return value
    return ""


def _is_boilerplate(el):
    if el.tag in PROTECTED:
        return False
    if (el.get("role") or "").lower() in DROP_ROLES:
        return True
    if el.get("aria-hidden") == "true" or el.get("hidden") is not None:
        return True
    marks = f"{el.get('class') or ''} {el.get('id') or ''}"
    return bool(marks.strip()) and bool(BOILERPLATE.search(marks))


def _find_main(doc):
    for xp in MAIN_SELECTORS:
        found = doc.xpath(xp)
        if found:
            return found[0]
    return None


def _emphasis_text(main):
    """Text of the bold, italic, underlined and sub-heading elements inside the main content, one per line."""
    parts = []
    for el in main.iter(*EMPHASIS_TAGS):
        if any(parent.tag in EMPHASIS_TAGS for parent in el.iterancestors()):
            continue  # <b><i>word</i></b>: count the word once
        value = re.sub(r"\s+", " ", el.text_content()).strip()
        if value:
            parts.append(value)
    return "\n".join(parts)[:MAX_EMPHASIS_CHARS]


def _usable_image(src, base_url):
    """Absolute http(s) URL of a picture, or "" for data: URIs, SVG icons and other non-pictures."""
    src = (src or "").strip()
    if not src or src.startswith("data:") or len(src) > 1000:
        return ""
    absolute = urljoin(base_url, src)
    if not absolute.startswith(("http://", "https://")):
        return ""
    path = urlsplit(absolute).path.lower()
    if path.endswith((".svg", ".ico", ".gif")) or NOT_A_PICTURE.search(path.rsplit("/", 1)[-1]):
        return ""
    return absolute


def _first_picture(main, base_url):
    """The first real picture inside the main content ("" if none)."""
    for img in main.iter("img"):
        marks = f"{img.get('class') or ''} {img.get('id') or ''} {img.get('alt') or ''}"
        if NOT_A_PICTURE.search(marks):
            continue
        too_small = False
        for side in ("width", "height"):
            value = re.match(r"\d+", img.get(side) or "")
            if value and int(value.group()) < MIN_IMAGE_SIDE:
                too_small = True
        if too_small:
            continue
        found = _usable_image(img.get("src") or img.get("data-src"), base_url)
        if found:
            return found
    return ""


def _main_text(doc, protect_main=False):
    """Clean text of the main content area of a parsed page."""
    return _main_content(doc, protect_main)[0]


def _main_content(doc, protect_main=False, base_url=""):
    """(clean text, emphasized text, picture URL) of the main content area of a parsed page."""
    protected = set()
    if protect_main:
        main = _find_main(doc)
        while main is not None:
            protected.add(main)
            main = main.getparent()

    # 0. remove navigation panels marked by comments (IR book)
    for start_text, end_text in NAV_COMMENTS:
        _drop_between_comments(doc, start_text, end_text)
    # 1. remove tags that never hold content
    for el in doc.xpath("//" + " | //".join(DROP_TAGS)):
        if el not in protected and el.getparent() is not None:
            el.drop_tree()
    # 2. remove menus, sidebars, cookie bars, ... found by role / class / id
    for el in [e for e in doc.iter() if isinstance(e.tag, str) and _is_boilerplate(e)]:
        if el not in protected and el.getparent() is not None:
            el.drop_tree()

    # 3. keep only the main content area when the page marks one
    main = _find_main(doc)
    if main is None:
        body = doc.xpath("//body")
        main = body[0] if body else doc

    # 4. emphasized words, read before the line breaks below are added
    emphasis = _emphasis_text(main)
    picture = _first_picture(main, base_url) if base_url else ""
    # 5. block elements end with a line break so words from different paragraphs don't stick together
    for el in main.iter():
        if isinstance(el.tag, str) and el.tag in BLOCK_TAGS:
            el.tail = "\n" + (el.tail or "")
    return normalize_text(main.text_content()), emphasis, picture


def extract_page(html, url, min_words=MIN_WORDS):
    """Return the clean content of one HTML page, or None if it is too thin to index."""
    if not html or not html.strip():
        return None
    try:
        doc = lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return None

    title = _first_text(doc, ["//title", "//meta[@property='og:title']/@content", "//h1"])
    description = _first_text(
        doc,
        [
            "//meta[@name='description']/@content",
            "//meta[@property='og:description']/@content",
        ],
    )
    language = (doc.get("lang") or doc.get("xml:lang") or "").split("-")[0].lower() or "unknown"

    image = ""
    for xp in IMAGE_METAS:  # read before cleaning: <head> is untouched by it
        for value in doc.xpath(xp):
            image = image or _usable_image(value, url)
    text, emphasis, picture = _main_content(doc, base_url=url)
    if len(text.split()) < min_words:
        # Some themes (e.g. Read the Docs) put the article inside a wrapper whose class looks like
        # navigation ("wy-nav-content"). Try again, this time protecting the main area and its parents.
        retry, retry_emphasis, retry_picture = _main_content(
            lxml.html.fromstring(html), protect_main=True, base_url=url
        )
        if len(retry.split()) > len(text.split()):
            text, emphasis, picture = retry, retry_emphasis, retry_picture
    word_count = len(text.split())
    if word_count < min_words:
        return None

    return {
        "url": url,
        "title": title[:500],
        "description": description[:1000],
        "language": language,
        "text": text,
        "word_count": word_count,
        "content_hash": content_hash(text),
        "emphasis": emphasis,
        "image_url": (image or picture)[:1000],
    }


# The website's own icon (shown next to a result that has no picture). A big touch icon looks best, then the
# largest declared icon; /favicon.ico is the fallback every browser uses.
_ICON_RELS = ("apple-touch-icon", "apple-touch-icon-precomposed", "icon", "shortcut icon")


def site_icon(html, url):
    """Absolute URL of the website's icon declared in this page ("" if the page declares none)."""
    try:
        doc = lxml.html.fromstring(html)
    except (ValueError, lxml.etree.ParserError):
        return ""
    best, best_rank = "", None
    for link in doc.xpath("//link[@rel][@href]"):
        rel = " ".join((link.get("rel") or "").lower().split())
        if rel not in _ICON_RELS:
            continue
        href = urljoin(url, (link.get("href") or "").strip())
        if not href.startswith(("http://", "https://")) or len(href) > 1000:
            continue
        sizes = [int(n) for n in re.findall(r"(\d+)x\d+", link.get("sizes") or "")]
        size = max(sizes) if sizes else (180 if rel.startswith("apple") else 32)
        if "any" in (link.get("sizes") or "") or href.lower().endswith(".svg"):
            size = max(size, 120)  # a drawing scales to any size
        rank = (size, rel.startswith("apple"))
        if best_rank is None or rank > best_rank:
            best, best_rank = href, rank
    return best


def favicon_url(page_url):
    """Where every browser looks for a website's icon when the page declares none."""
    parts = urlsplit(page_url or "")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}/favicon.ico"
