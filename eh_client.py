"""
HTTP client for E-Hentai/ExHentai API.
Uses curl_cffi for browser TLS fingerprinting and speed.
Mirrors EhRequestBuilder.kt and EhEngine.kt functionality.
"""
import threading
from curl_cffi import requests as curl_requests
import config

# Thread-local sessions for thread safety with Flask threaded mode
_thread_local = threading.local()


def _get_session():
    """Get or create a thread-local curl_cffi session with browser impersonation."""
    if not hasattr(_thread_local, "session"):
        _thread_local.session = curl_requests.Session(impersonate="chrome")
    session = _thread_local.session
    # Update cookies from stored cookies
    session.cookies.clear()
    for name, value in _build_cookies().items():
        session.cookies.set(name, value)
    return session


def _build_cookies():
    """Build cookies dict from stored cookies."""
    cookies = {}
    e_cookies = config.get_cookies_for_domain(config.DOMAIN_E)
    for name, value in e_cookies.items():
        cookies[name] = value
    ex_cookies = config.get_cookies_for_domain(config.DOMAIN_EX)
    for name, value in ex_cookies.items():
        cookies[name] = value
    cookies["nw"] = "1"
    return cookies


# --- Sync requests ---

def get(url, referer=None):
    """GET request with referer header."""
    session = _get_session()
    headers = {"User-Agent": config.USER_AGENT}
    if referer:
        headers["Referer"] = referer
    resp = session.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp


def post(url, data=None, json_data=None, referer=None, origin=None):
    """POST request with form data or JSON."""
    session = _get_session()
    headers = {"User-Agent": config.USER_AGENT}
    if referer:
        headers["Referer"] = referer
    if origin:
        headers["Origin"] = origin
    if json_data is not None:
        resp = session.post(url, json=json_data, headers=headers, timeout=30)
    else:
        resp = session.post(url, data=data, headers=headers, timeout=30)
    resp.raise_for_status()
    return resp


def get_no_redirect(url, referer=None):
    """GET request without following redirects."""
    session = _get_session()
    headers = {"User-Agent": config.USER_AGENT}
    if referer:
        headers["Referer"] = referer
    resp = session.get(url, headers=headers, allow_redirects=False, timeout=15)
    return resp


# --- Gallery API calls (from EhEngine.kt) ---

def get_favorites(url):
    """Fetch favorites page. Returns HTML text."""
    resp = get(url, referer=config.get_referer())
    return resp.text


def get_gallery_detail(gid, token, page=0):
    """Fetch gallery detail page. Returns HTML text."""
    url = config.get_gallery_detail_url(gid, token, page)
    resp = get(url, referer=config.get_referer())
    return resp.text


def get_gallery_page(url, gid, token):
    """Fetch individual gallery page (with image). Returns HTML text."""
    referer = config.get_gallery_detail_url(gid, token)
    resp = get(url, referer=referer)
    return resp.text


def get_gallery_page_api(gid, index, ptoken, show_key, prev_ptoken=None):
    """Fetch gallery page via API (showpage method)."""
    referer = None
    if index > 0 and prev_ptoken:
        referer = config.get_page_url(gid, index - 1, prev_ptoken)
    json_data = {
        "method": "showpage",
        "gid": gid,
        "page": index + 1,
        "imgkey": ptoken,
        "showkey": show_key,
    }
    resp = post(config.get_api_url(), json_data=json_data, referer=referer, origin=config.get_origin())
    return resp.json()


def get_mpv_page(gid, token):
    """Fetch multi-page viewer page. Returns HTML text."""
    url = config.get_mpv_url(gid, token)
    resp = get(url, referer=config.get_referer())
    return resp.text


def get_gallery_data_api(gid_token_list):
    """Fetch gallery metadata via API (gdata method)."""
    json_data = {
        "method": "gdata",
        "gidlist": [[gid, token] for gid, token in gid_token_list],
        "namespace": 1,
    }
    resp = post(config.get_api_url(), json_data=json_data, referer=config.get_referer(), origin=config.get_origin())
    return resp.json()


def get_original_image_url(url, referer):
    """Get original image URL by following redirect."""
    resp = get_no_redirect(url, referer=referer)
    location = resp.headers.get("Location")
    if location and "bounce_login.php" not in location:
        return location
    return None


def download_image(url, referer=None, timeout=120):
    """Download image bytes. Returns response object."""
    session = _get_session()
    headers = {"User-Agent": config.USER_AGENT}
    if referer:
        headers["Referer"] = referer
    resp = session.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp
