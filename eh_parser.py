"""
HTML and API parsers for E-Hentai/ExHentai.
Recreates the logic from the Android app's native Rust/Kotlin parsers
using Python regex and BeautifulSoup.
"""
import json
import re
import html
from bs4 import BeautifulSoup


# --- Favorites Parser (replaces native parseFav) ---

def parse_favorites(html_text):
    """
    Parse favorites page HTML.
    Returns dict with:
      - categories: list of {name, count, index} for each fav category
      - galleries: list of gallery info dicts
      - prev: prev page token or None
      - next: next page token or None
    """
    soup = BeautifulSoup(html_text, "lxml")

    # Save debug HTML on first run
    import os, config
    debug_path = os.path.join(config.DATA_DIR, "debug_fav.html")
    if not os.path.exists(debug_path):
        try:
            with open(debug_path, "w", encoding="utf-8") as f:
                f.write(html_text)
        except Exception:
            pass

    # Parse favorite category names and counts from the sidebar
    categories = _parse_fav_categories(soup)

    # Parse gallery list
    galleries = _parse_gallery_table(soup)

    # Parse pagination
    prev_token, next_token = _parse_pagination(soup)

    return {
        "categories": categories,
        "galleries": galleries,
        "prev": prev_token,
        "next": next_token,
    }


def _parse_fav_categories(soup):
    """
    Parse favorite category names and counts from the sidebar.
    
    ExHentai actual structure:
    <div class="fp" onclick="document.location='...?favcat=0'">
        <div style="...width:30px...">2228</div>           <!-- count -->
        <div class="i" title="Favoritos"></div>              <!-- icon with name in title -->
        <div style="...">Favoritos</div>                     <!-- name text -->
    </div>
    """
    categories = []

    # Find .fp divs with onclick containing favcat=N
    fav_divs = soup.select("div.fp[onclick*='favcat=']")
    for div in fav_divs:
        onclick = div.get("onclick", "")
        m = re.search(r'favcat=(\d+)', onclick)
        if not m:
            continue
        idx = int(m.group(1))
        if idx > 9:
            continue

        # Get count from the first child div (the one with width:30px)
        count = 0
        child_divs = div.find_all("div", recursive=False)
        for child in child_divs:
            style = child.get("style", "")
            if "width:30px" in style or "width: 30px" in style:
                try:
                    count = int(child.get_text(strip=True))
                except ValueError:
                    pass
                break

        # Get name from div.i title attribute, or from the last text div
        name = ""
        icon_div = div.select_one("div.i")
        if icon_div:
            name = icon_div.get("title", "")
        if not name:
            # Fallback: last child div text (skip count div and icon div)
            for child in reversed(child_divs):
                text = child.get_text(strip=True)
                if text and not text.isdigit() and "class" not in str(child.get("class", [])):
                    name = text
                    break

        if not name:
            name = f"Favorites {idx}"

        categories.append({"name": name, "count": count, "index": idx})

    # If no .fp[onclick] found, generate defaults
    if not categories:
        for i in range(10):
            categories.append({"name": f"Favorites {i}", "count": 0, "index": i})

    categories.sort(key=lambda x: x["index"])
    return categories


def _parse_gallery_table(soup):
    """Parse gallery entries from a table-based listing page."""
    galleries = []

    # Try extended/compact mode first (table rows)
    rows = soup.select("table.itg tr")
    if len(rows) > 1:
        for row in rows[1:]:  # skip header
            gallery = _parse_gallery_row(row)
            if gallery:
                galleries.append(gallery)
        return galleries

    # Try thumbnail mode (div-based)
    divs = soup.select("div.id1")
    if not divs:
        divs = soup.select("div.gl1t")
    for div in divs:
        gallery = _parse_gallery_div(div)
        if gallery:
            galleries.append(gallery)

    # Minimal mode (gl1m)
    if not galleries:
        rows_m = soup.select("table.itg > tbody > tr")
        for row in rows_m:
            gallery = _parse_gallery_row(row)
            if gallery:
                galleries.append(gallery)

    return galleries


def _parse_gallery_row(row):
    """Parse a single gallery table row."""
    # Find the gallery link
    link = row.select_one("a[href*='/g/']")
    if not link:
        return None

    href = link.get("href", "")
    gid, token = _extract_gid_token(href)
    if not gid:
        return None

    # Title
    title = link.get_text(strip=True)
    if not title:
        title_el = row.select_one(".glink")
        if title_el:
            title = title_el.get_text(strip=True)

    # Thumbnail
    thumb = ""
    img = row.select_one("img")
    if img:
        thumb = img.get("data-src") or img.get("src") or ""
    # Sometimes thumb is in inline style
    if not thumb:
        style_el = row.select_one("[style*='background']")
        if style_el:
            m = re.search(r'url\(([^)]+)\)', style_el.get("style", ""))
            if m:
                thumb = m.group(1)

    # Category
    category = ""
    cat_el = row.select_one("td.gl1c div, .cs, .cn, .ct")
    if cat_el:
        category = cat_el.get_text(strip=True)

    # Pages
    pages = 0
    pages_el = row.select_one("td.gl4c div, .ir") or row.select_one("[id^='posted_']")
    # Look for page count text
    cells = row.select("td")
    for cell in cells:
        text = cell.get_text()
        m = re.search(r'(\d+)\s*pages?', text, re.IGNORECASE)
        if m:
            pages = int(m.group(1))
            break

    # Posted time
    posted = ""
    posted_el = row.select_one("[id^='posted_']")
    if posted_el:
        posted = posted_el.get_text(strip=True)

    # Uploader
    uploader = ""
    uploader_el = row.select_one("td.gl3c a, td.gl4c a") or row.select_one("a[href*='uploader']")
    if uploader_el:
        uploader = uploader_el.get_text(strip=True)

    # Favorite slot
    fav_slot = -1
    fav_el = row.select_one("[id^='fav']")
    if fav_el:
        fav_style = fav_el.get("style", "")
        # The fav icon border-color indicates which category
        # We can also check parent for data
        fav_el_id = fav_el.get("id", "")

    return {
        "gid": gid,
        "token": token,
        "title": title,
        "thumb": thumb,
        "category": category,
        "pages": pages,
        "posted": posted,
        "uploader": uploader,
    }


def _parse_gallery_div(div):
    """Parse a gallery from thumbnail/div mode."""
    link = div.select_one("a[href*='/g/']")
    if not link:
        parent = div.parent
        if parent:
            link = parent.select_one("a[href*='/g/']")
    if not link:
        return None

    href = link.get("href", "")
    gid, token = _extract_gid_token(href)
    if not gid:
        return None

    title = ""
    title_el = div.select_one(".glink") or link
    if title_el:
        title = title_el.get_text(strip=True)

    thumb = ""
    img = div.select_one("img")
    if img:
        thumb = img.get("data-src") or img.get("src") or ""

    return {
        "gid": gid,
        "token": token,
        "title": title,
        "thumb": thumb,
        "category": "",
        "pages": 0,
        "posted": "",
        "uploader": "",
    }


def _parse_pagination(soup):
    """Parse prev/next pagination tokens."""
    prev_token = None
    next_token = None

    # Look for pagination links
    prev_link = soup.select_one("a#dprev, a[id='dprev']")
    next_link = soup.select_one("a#dnext, a[id='dnext']")

    # Fallback: look for prev/next in table navigation
    if not prev_link:
        prev_link = soup.select_one("a.ptds + a, a[href*='prev=']")
    if not next_link:
        next_link = soup.select_one("a[href*='next=']")

    if prev_link:
        href = prev_link.get("href", "")
        m = re.search(r'prev=([^&]+)', href)
        if m:
            prev_token = m.group(1)

    if next_link:
        href = next_link.get("href", "")
        m = re.search(r'next=([^&]+)', href)
        if m:
            next_token = m.group(1)

    return prev_token, next_token


def _extract_gid_token(url):
    """Extract gid and token from a gallery URL like /g/12345/abcdef0123/"""
    m = re.search(r'/g/(\d+)/([0-9a-f]+)', url)
    if m:
        return int(m.group(1)), m.group(2)
    return None, None


# --- Gallery Page Parser (from GalleryPageParser.kt - pure regex) ---

# These regex patterns are directly translated from the Kotlin source
_PATTERN_IMAGE_URL = re.compile(r'<img[^>]*src="([^"]+)" style')
_PATTERN_SKIP_HATH_KEY = re.compile(r"onclick=\"return nl\('([^)]+)'\)")
_PATTERN_ORIGIN_IMAGE_URL = re.compile(r'<a href="([^"]+/fullimg/[^"]+)">')
_PATTERN_SHOW_KEY = re.compile(r'var showkey="([0-9a-z]+)";')


def parse_gallery_page(body):
    """
    Parse a gallery page HTML for image URL.
    Returns dict with imageUrl, skipHathKey, originImageUrl, showKey.
    Directly mirrors GalleryPageParser.kt.
    """
    image_url = None
    m = _PATTERN_IMAGE_URL.search(body)
    if m:
        image_url = html.unescape(m.group(1))

    skip_hath_key = None
    m = _PATTERN_SKIP_HATH_KEY.search(body)
    if m:
        skip_hath_key = m.group(1)

    origin_image_url = None
    m = _PATTERN_ORIGIN_IMAGE_URL.search(body)
    if m:
        origin_image_url = html.unescape(m.group(1))

    show_key = None
    m = _PATTERN_SHOW_KEY.search(body)
    if m:
        show_key = m.group(1)

    if not image_url:
        raise ValueError("Failed to parse image URL from gallery page")

    return {
        "imageUrl": image_url,
        "skipHathKey": skip_hath_key,
        "originImageUrl": origin_image_url,
        "showKey": show_key,
    }


def parse_gallery_page_api(json_data):
    """
    Parse showpage API JSON response.
    The JSON contains i3 (image HTML), i6 (original link HTML), i7 (NL button), s (showkey).
    """
    # i3 contains: <img id="img" src="..." ...>
    i3 = json_data.get("i3", "")
    image_url = None
    m = re.search(r'src="([^"]+)"', i3)
    if m:
        image_url = html.unescape(m.group(1))

    # i6 contains original image link
    i6 = json_data.get("i6", "")
    origin_image_url = None
    m = re.search(r'href="([^"]+)"', i6)
    if m:
        origin_image_url = html.unescape(m.group(1))

    # i7 contains skip hath key via onclick="nl('key')"
    i7 = json_data.get("i7", "")
    skip_hath_key = None
    m = re.search(r"nl\('([^']+)'\)", i7)
    if m:
        skip_hath_key = m.group(1)

    show_key = json_data.get("s", None)

    return {
        "imageUrl": image_url,
        "skipHathKey": skip_hath_key,
        "originImageUrl": origin_image_url,
        "showKey": show_key,
    }


# --- MPV pToken Parser (from GalleryMultiPageViewerPTokenParser.kt) ---

def parse_mpv_ptokens(body):
    """
    Parse all page tokens from multi-page viewer HTML.
    Returns list of pToken strings.
    """
    marker = "var imagelist = "
    idx = body.find(marker)
    if idx == -1:
        raise ValueError("Failed to find imagelist in MPV page")
    end = body.find(";", idx)
    json_str = body[idx + len(marker):end]
    items = json.loads(json_str)
    return [item["k"] for item in items]


# --- Gallery Detail/Preview Parser ---

def parse_gallery_detail(html_text):
    """
    Parse gallery detail page for page count and preview tokens.
    Returns dict with pages, ptokens dict, preview_per_page.
    """
    soup = BeautifulSoup(html_text, "lxml")

    # Page count: look for "Length: XX pages"
    pages = 0
    rows = soup.select("#gdd tr")
    for row in rows:
        label = row.select_one(".gdt1")
        value = row.select_one(".gdt2")
        if label and value:
            if "Length" in label.get_text():
                m = re.search(r'(\d+)', value.get_text())
                if m:
                    pages = int(m.group(1))

    # Parse preview thumbnails for pTokens
    ptokens = {}
    previews = soup.select("#gdt a[href*='/s/']")
    for preview in previews:
        href = preview.get("href", "")
        m = re.search(r'/s/([0-9a-f]+)/(\d+)-(\d+)', href)
        if m:
            ptoken = m.group(1)
            page_num = int(m.group(3)) - 1  # Convert to 0-indexed
            ptokens[page_num] = ptoken

    preview_per_page = len(previews) if previews else 20

    # Title
    title = ""
    title_el = soup.select_one("#gn")
    if title_el:
        title = title_el.get_text(strip=True)

    title_jpn = ""
    title_jpn_el = soup.select_one("#gj")
    if title_jpn_el:
        title_jpn = title_jpn_el.get_text(strip=True)

    # Thumb
    thumb = ""
    thumb_el = soup.select_one("#gd1 img, #gd1 div[style*='background']")
    if thumb_el:
        if thumb_el.name == "img":
            thumb = thumb_el.get("src", "")
        else:
            m = re.search(r'url\(([^)]+)\)', thumb_el.get("style", ""))
            if m:
                thumb = m.group(1)

    # Total preview pages (for pagination)
    total_preview_pages = 1
    pager = soup.select(".ptb td a")
    for a in pager:
        try:
            n = int(a.get_text(strip=True))
            total_preview_pages = max(total_preview_pages, n)
        except ValueError:
            pass

    return {
        "pages": pages,
        "ptokens": ptokens,
        "preview_per_page": preview_per_page,
        "total_preview_pages": total_preview_pages,
        "title": title,
        "title_jpn": title_jpn,
        "thumb": thumb,
    }


def parse_preview_page(html_text):
    """Parse a subsequent preview page for more pTokens."""
    soup = BeautifulSoup(html_text, "lxml")
    ptokens = {}
    previews = soup.select("#gdt a[href*='/s/']")
    for preview in previews:
        href = preview.get("href", "")
        m = re.search(r'/s/([0-9a-f]+)/(\d+)-(\d+)', href)
        if m:
            ptoken = m.group(1)
            page_num = int(m.group(3)) - 1
            ptokens[page_num] = ptoken
    return ptokens


# --- Gallery API Parser (from GalleryApiParser.kt) ---

def parse_gallery_data_api(json_data):
    """
    Parse gdata API response.
    Returns list of gallery info dicts.
    """
    items = json_data.get("gmetadata", [])
    result = []
    for item in items:
        result.append({
            "gid": item["gid"],
            "token": item.get("token", ""),
            "title": html.unescape(item.get("title", "")),
            "title_jpn": html.unescape(item.get("title_jpn", "")),
            "category": item.get("category", ""),
            "thumb": item.get("thumb", ""),
            "uploader": html.unescape(item.get("uploader", "") or ""),
            "posted": item.get("posted", ""),
            "pages": int(item.get("filecount", 0)),
            "rating": float(item.get("rating", 0)),
            "tags": item.get("tags", []),
        })
    return result
