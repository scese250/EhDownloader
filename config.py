"""
Configuration and state management for EhViewer Windows Port.
Mirrors EhUrl.kt constants and EhCookieStore cookie management.
"""
import json
import os
import re

# --- Base directory (where this script lives) ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
CACHE_DIR = os.path.join(BASE_DIR, "cache")
THUMB_DIR = os.path.join(CACHE_DIR, "thumbs")
DOWNLOADS_DIR = os.path.join(BASE_DIR, "Downloads")
COOKIES_FILE = os.path.join(DATA_DIR, "cookies.json")
STATE_FILE = os.path.join(DATA_DIR, "state.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")

# Default settings
DEFAULT_SETTINGS = {
    "parallel_pages": 3,       # Android default: Settings.multiThreadDownload = 3
    "download_delay_ms": 1000, # Android default: Settings.downloadDelay = 1000
    "default_download_dir": "",
    "category_folders": {},
}

# Ensure directories exist
for d in [DATA_DIR, CACHE_DIR, THUMB_DIR, DOWNLOADS_DIR]:
    os.makedirs(d, exist_ok=True)

# --- E-Hentai / ExHentai constants (from EhUrl.kt) ---
SITE_E = 0
SITE_EX = 1

DOMAIN_E = "e-hentai.org"
DOMAIN_EX = "exhentai.org"
HOST_E = f"https://{DOMAIN_E}/"
HOST_EX = f"https://{DOMAIN_EX}/"
API_E = "https://api.e-hentai.org/api.php"
API_EX = "https://s.exhentai.org/api.php"

FAV_PATH = "favorites.php"

URL_SIGN_IN = "https://forums.e-hentai.org/index.php?act=Login"
API_SIGN_IN = "https://forums.e-hentai.org/index.php?act=Login&CODE=01"

URL_UCONFIG_E = HOST_E + "uconfig.php"
URL_UCONFIG_EX = HOST_EX + "uconfig.php"

# Cookie keys (from EhCookieStore.kt)
KEY_IPB_MEMBER_ID = "ipb_member_id"
KEY_IPB_PASS_HASH = "ipb_pass_hash"
KEY_IGNEOUS = "igneous"

# Download settings (defaults, overridden by settings.json)
MAX_API_BATCH = 25  # from EhEngine MAX_REQUEST_SIZE


def get_parallel_pages():
    return get_setting("parallel_pages", 4)


def get_download_delay_ms():
    return get_setting("download_delay_ms", 100)

# --- User-Agent ---
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def get_site():
    """Get current site setting (SITE_E or SITE_EX)."""
    state = load_state()
    return state.get("site", SITE_E)


def set_site(site):
    """Set site to SITE_E or SITE_EX."""
    state = load_state()
    state["site"] = site
    save_state(state)


def get_domain():
    return DOMAIN_EX if get_site() == SITE_EX else DOMAIN_E


def get_host():
    return HOST_EX if get_site() == SITE_EX else HOST_E


def get_api_url():
    return API_EX if get_site() == SITE_EX else API_E


def get_referer():
    return f"https://{get_domain()}"


def get_origin():
    return get_referer()


# --- Favorites URL builder (from FavListUrlBuilder.kt) ---
def build_fav_url(fav_cat=-1, page_next=None, page_prev=None):
    """Build favorites URL. fav_cat: 0-9 for specific, -1 for all."""
    base = f"https://{get_domain()}/{FAV_PATH}"
    params = []
    if 0 <= fav_cat <= 9:
        params.append(f"favcat={fav_cat}")
    elif fav_cat == -1:
        params.append("favcat=all")
    if page_next:
        params.append(f"next={page_next}")
    if page_prev:
        params.append(f"prev={page_prev}")
    if params:
        return base + "?" + "&".join(params)
    return base


def get_gallery_detail_url(gid, token, page=0):
    url = f"https://{get_domain()}/g/{gid}/{token}"
    if page > 0:
        url += f"?p={page}"
    return url


def get_page_url(gid, index, ptoken, nl=None):
    url = f"https://{get_domain()}/s/{ptoken}/{gid}-{index + 1}"
    if nl:
        url += f"?nl={nl}"
    return url


def get_mpv_url(gid, token):
    return f"https://{get_domain()}/mpv/{gid}/{token}"


# --- Cookie management ---
def load_cookies():
    """Load cookies from JSON file. Returns dict of {domain: {name: value}}."""
    if os.path.exists(COOKIES_FILE):
        with open(COOKIES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_cookies(cookies):
    """Save cookies dict to JSON file."""
    with open(COOKIES_FILE, "w", encoding="utf-8") as f:
        json.dump(cookies, f, indent=2)


def get_cookies_for_domain(domain):
    """Get cookies dict for a specific domain."""
    all_cookies = load_cookies()
    return all_cookies.get(domain, {})


def set_cookies_for_domain(domain, cookies_dict):
    """Set cookies for a specific domain."""
    all_cookies = load_cookies()
    all_cookies[domain] = cookies_dict
    save_cookies(all_cookies)


def has_signed_in():
    """Check if user is logged in (has required cookies)."""
    cookies = get_cookies_for_domain(DOMAIN_E)
    return bool(cookies.get(KEY_IPB_MEMBER_ID) and cookies.get(KEY_IPB_PASS_HASH))


def has_exhentai_access():
    """Check if user has ExHentai access (igneous cookie)."""
    cookies = get_cookies_for_domain(DOMAIN_EX)
    ign = cookies.get(KEY_IGNEOUS)
    return bool(ign and ign != "mystery")


def clear_cookies():
    """Clear all cookies."""
    save_cookies({})


# --- Download state ---
def load_state():
    """Load application state."""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state):
    """Save application state."""
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def get_downloaded_gids():
    """Get set of downloaded gallery GIDs."""
    state = load_state()
    return set(state.get("downloaded", []))


def mark_downloaded(gid):
    """Mark a gallery as downloaded."""
    state = load_state()
    downloaded = set(state.get("downloaded", []))
    downloaded.add(gid)
    state["downloaded"] = list(downloaded)
    save_state(state)


def is_downloaded(gid):
    """Check if a gallery is already downloaded."""
    return gid in get_downloaded_gids()


# --- File utilities (from FileUtils / SpiderDen) ---
def sanitize_filename(name):
    """Sanitize a filename for Windows filesystem."""
    # Replace invalid chars
    name = re.sub(r'[<>:"/\\|?*]', '_', name)
    # Remove leading/trailing dots and spaces
    name = name.strip('. ')
    # Limit length
    if len(name) > 200:
        name = name[:200]
    return name or "untitled"


def per_filename(index, extension=""):
    """Generate page filename. Mirrors EhViewer's perFilename()."""
    return f"{index + 1:08d}.{extension}" if extension else f"{index + 1:08d}"


def get_download_dir(title, fav_cat=None):
    """
    Get download directory for a gallery.
    If fav_cat is provided and has a mapped folder, use that folder.
    Otherwise use the default Downloads/ directory.
    """
    dirname = sanitize_filename(title)

    # Check category-to-folder mapping
    if fav_cat is not None:
        cat_folders = get_setting("category_folders", {})
        cat_key = str(fav_cat)
        if cat_key in cat_folders and cat_folders[cat_key].strip():
            folder = cat_folders[cat_key].strip()
            # If it's an absolute path, use it directly
            if os.path.isabs(folder):
                return os.path.join(folder, dirname)
            # Otherwise relative to Downloads/
            return os.path.join(DOWNLOADS_DIR, folder, dirname)

    # Check custom default download dir
    custom_dir = get_setting("default_download_dir", "")
    if custom_dir and custom_dir.strip():
        base = custom_dir.strip()
        if os.path.isabs(base):
            return os.path.join(base, dirname)
        return os.path.join(DOWNLOADS_DIR, base, dirname)

    return os.path.join(DOWNLOADS_DIR, dirname)


# --- Settings management ---
def load_settings():
    """Load settings from JSON file."""
    if os.path.exists(SETTINGS_FILE):
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return dict(DEFAULT_SETTINGS)


def save_settings(settings):
    """Save settings to JSON file."""
    with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2, ensure_ascii=False)


def get_setting(key, default=None):
    """Get a single setting value."""
    settings = load_settings()
    if default is None:
        default = DEFAULT_SETTINGS.get(key)
    return settings.get(key, default)


def set_setting(key, value):
    """Set a single setting value."""
    settings = load_settings()
    settings[key] = value
    save_settings(settings)
