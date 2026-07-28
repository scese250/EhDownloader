"""
Download engine for E-Hentai/ExHentai galleries.
Uses curl_cffi for image downloads with ThreadPoolExecutor for parallelism.

Key behaviors:
- Sequential gallery queue (1 manga at a time)
- Parallel page downloads within a manga (ThreadPoolExecutor)
- Standard (1280px resampled) images by default
- Files named 00000001.ext, 00000002.ext, etc.
"""
import os
import re
import time
import threading
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed

import config
import eh_client
import eh_parser


# --- Download state tracking ---
class DownloadProgress:
    """Thread-safe download progress tracker."""

    def __init__(self):
        self._lock = threading.Lock()
        # Condition so subscribers can wait for state changes without polling.
        self._cond = threading.Condition(self._lock)
        # Monotonic counter; bumped once per logical mutation. Subscribers
        # diff this on each wake to know whether to push a new snapshot.
        self._version = 0
        self._galleries = {}  # gid -> {status, title, total, done, failed, ...}
        self._active_gid = None
        self._queue = []  # list of gallery dicts to download

    # ----- internal -----
    def _notify(self):
        # MUST be called while holding self._lock.
        self._version += 1
        self._cond.notify_all()

    # ----- subscribers -----
    def get_version(self):
        with self._lock:
            return self._version

    def wait_for_change(self, last_version, timeout):
        """Block until _version != last_version OR timeout. Returns new version.

        Caller should then call get_status() to read the snapshot.
        """
        with self._lock:
            if self._version != last_version:
                return self._version
            self._cond.wait(timeout=timeout)
            return self._version

    # ----- mutators -----
    def add_to_queue(self, gallery):
        with self._lock:
            gid = gallery["gid"]
            if gid in [g["gid"] for g in self._queue]:
                return
            if gid == self._active_gid:
                return
            self._queue.append(gallery)
            # Preserve existing progress on resume; only insert if new.
            if gid not in self._galleries:
                total = gallery.get("pages", 0)
                self._galleries[gid] = {
                    "status": "queued",
                    "title": gallery.get("title", ""),
                    "total": total,
                    "done": 0,
                    "failed": 0,
                    "pending": total,
                    "dl_dir": "",
                    "token": gallery.get("token", ""),
                    "fav_cat": gallery.get("fav_cat"),
                }
            else:
                # Refresh bookkeeping the worker cares about without nuking counters.
                info = self._galleries[gid]
                info["token"] = gallery.get("token", info.get("token", ""))
                if "fav_cat" in gallery:
                    info["fav_cat"] = gallery["fav_cat"]
                info["status"] = "queued"
            self._notify()

    def get_next(self):
        with self._lock:
            if self._queue:
                gallery = self._queue.pop(0)
                self._active_gid = gallery["gid"]
                self._notify()
                return gallery
            self._active_gid = None
            # Notify so SSE clients drop the stale `active` when the queue
            # drains with no follow-up set_status from a completed gallery.
            self._notify()
            return None

    def set_status(self, gid, status, total=None, dl_dir=None):
        with self._lock:
            if gid not in self._galleries:
                self._galleries[gid] = {
                    "status": status,
                    "title": "",
                    "total": 0,
                    "done": 0,
                    "failed": 0,
                    "pending": 0,
                    "dl_dir": "",
                }
            self._galleries[gid]["status"] = status
            if total is not None:
                self._galleries[gid]["total"] = total
                self._galleries[gid]["pending"] = max(0, total - self._galleries[gid]["done"])
            if dl_dir is not None:
                self._galleries[gid]["dl_dir"] = dl_dir
            self._notify()

    def page_done(self, gid):
        with self._lock:
            if gid in self._galleries:
                self._galleries[gid]["done"] += 1
                self._galleries[gid]["pending"] = max(
                    0,
                    self._galleries[gid]["total"] - self._galleries[gid]["done"],
                )
                self._notify()

    def page_failed(self, gid):
        with self._lock:
            if gid in self._galleries:
                self._galleries[gid]["failed"] += 1
                self._galleries[gid]["pending"] = max(
                    0,
                    self._galleries[gid]["total"] - self._galleries[gid]["done"],
                )
                self._notify()

    def get_status(self):
        # Deep-copy inner info dicts so concurrent mutators cannot tear the
        # snapshot while the SSE generator serializes JSON.
        with self._lock:
            return {
                "active": self._active_gid,
                "queue": [g["gid"] for g in self._queue],
                "galleries": {gid: dict(info) for gid, info in self._galleries.items()},
            }

    def clear_finished(self):
        with self._lock:
            # Only clear entries marked "done" (fully finished) or errored.
            # Keep "done-pending" so user can see remaining pages + resume button.
            to_remove = [gid for gid, info in self._galleries.items()
                         if info["status"] in ("done", "error")]
            for gid in to_remove:
                del self._galleries[gid]


# Global progress tracker
progress = DownloadProgress()
_download_thread = None
_stop_event = threading.Event()


def start_download_queue():
    """Start the download queue processor in a background thread."""
    global _download_thread
    if _download_thread and _download_thread.is_alive():
        return
    _stop_event.clear()
    _download_thread = threading.Thread(target=_queue_worker, daemon=True)
    _download_thread.start()


def stop_download_queue():
    _stop_event.set()


def queue_gallery(gallery):
    progress.add_to_queue(gallery)
    start_download_queue()


def _queue_worker():
    """Background worker: processes galleries one at a time."""
    while not _stop_event.is_set():
        gallery = progress.get_next()
        if gallery is None:
            break

        gid = gallery["gid"]
        token = gallery["token"]
        title = gallery["title"]
        fav_cat = gallery.get("fav_cat")

        try:
            progress.set_status(gid, "preparing")
            _download_gallery(gid, token, title, fav_cat)
        except Exception as e:
            progress.set_status(gid, f"error: {e}")
            return

        # Read final counters under the lock to avoid races
        with progress._lock:
            snapshot = dict(progress._galleries.get(gid, {}))
        total = snapshot.get("total", 0)
        done = snapshot.get("done", 0)

        if total <= 0 or done < total:
            # Some pages still missing. Mark as done-pending so UI can show
            # the red resume button. Do NOT mark gid as downloaded yet
            # (favorites/Home keep showing it as not-downloaded).
            progress.set_status(gid, "done-pending")
        else:
            config.mark_downloaded(gid)
            progress.set_status(gid, "done")


def _download_gallery(gid, token, title, fav_cat=None):
    """Download all pages of a gallery."""
    # Step 1: Get gallery detail (page count + initial pTokens)
    detail_html = eh_client.get_gallery_detail(gid, token)
    detail = eh_parser.parse_gallery_detail(detail_html)

    pages = detail["pages"]
    if pages == 0:
        raise ValueError(f"Gallery {gid} has 0 pages")

    gallery_title = detail.get("title") or title
    progress.set_status(gid, "downloading", total=pages)

    # Step 2: Gather all pTokens
    ptokens = detail["ptokens"]

    # Try MPV first (gets all tokens at once)
    if len(ptokens) < pages:
        try:
            mpv_html = eh_client.get_mpv_page(gid, token)
            mpv_tokens = eh_parser.parse_mpv_ptokens(mpv_html)
            for i, t in enumerate(mpv_tokens):
                ptokens[i] = t
        except Exception:
            pass

    # Fetch additional preview pages if still missing tokens
    if len(ptokens) < pages:
        preview_per_page = detail["preview_per_page"] or 20
        total_preview_pages = detail["total_preview_pages"]
        for p in range(1, total_preview_pages):
            if len(ptokens) >= pages:
                break
            try:
                preview_html = eh_client.get_gallery_detail(gid, token, page=p)
                more_tokens = eh_parser.parse_preview_page(preview_html)
                ptokens.update(more_tokens)
            except Exception:
                pass

    # Step 3: Create download directory
    dl_dir = config.get_download_dir(gallery_title, fav_cat=fav_cat)
    os.makedirs(dl_dir, exist_ok=True)
    progress.set_status(gid, "downloading", dl_dir=dl_dir)

    # Step 4: Download pages in parallel using ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=config.get_parallel_pages()) as executor:
        futures = {}
        for index in range(pages):
            # Check if already downloaded
            existing = _find_existing_page(dl_dir, index)
            if existing:
                progress.page_done(gid)
                continue

            ptoken = ptokens.get(index)
            if not ptoken:
                progress.page_failed(gid)
                continue

            future = executor.submit(
                _download_single_page, gid, token, index, ptoken, dl_dir
            )
            futures[future] = index

        for future in as_completed(futures):
            try:
                future.result()
                progress.page_done(gid)
            except Exception as e:
                progress.page_failed(gid)


def _download_single_page(gid, token, index, ptoken, dl_dir):
    """Download a single page image using curl_cffi (sync)."""
    # Small stagger to avoid hammering the server
    time.sleep(config.get_download_delay_ms() / 1000.0)

    image_url = None
    skip_hath_key = None

    for retry in range(3):
        try:
            # Get image URL from the HTML page
            page_url = config.get_page_url(gid, index, ptoken)
            resp = eh_client.get(page_url, referer=config.get_gallery_detail_url(gid, token))
            result = eh_parser.parse_gallery_page(resp.text)
            image_url = result["imageUrl"]
            skip_hath_key = result.get("skipHathKey")

            # Check for 509 (bandwidth exceeded)
            if image_url and re.search(r'509s?\.gif', image_url):
                raise Exception("509 - Image quota exceeded")

            break
        except Exception:
            if retry == 2:
                raise
            time.sleep(1)

    if not image_url:
        raise ValueError(f"Failed to get image URL for page {index}")

    # Download the actual image
    for retry in range(3):
        try:
            resp = eh_client.download_image(image_url, referer=config.get_referer())

            ext = _get_extension(image_url, resp.headers.get("content-type", ""))
            filename = config.per_filename(index, ext)
            filepath = os.path.join(dl_dir, filename)

            temp_path = filepath + ".tmp"
            with open(temp_path, "wb") as f:
                f.write(resp.content)

            if os.path.exists(filepath):
                os.remove(filepath)
            os.rename(temp_path, filepath)
            return
        except Exception:
            if retry == 2:
                raise
            # On retry, try with skip hath key
            if skip_hath_key and retry == 1:
                try:
                    page_url = config.get_page_url(gid, index, ptoken, nl=skip_hath_key)
                    re_resp = eh_client.get(page_url, referer=config.get_gallery_detail_url(gid, token))
                    result = eh_parser.parse_gallery_page(re_resp.text)
                    image_url = result["imageUrl"]
                except Exception:
                    pass
            time.sleep(1)


def _find_existing_page(dl_dir, index):
    """Check if a page file already exists."""
    prefix = f"{index + 1:08d}"
    if os.path.exists(dl_dir):
        for f in os.listdir(dl_dir):
            if f.startswith(prefix) and not f.endswith(".tmp"):
                return os.path.join(dl_dir, f)
    return None


def _get_extension(url, content_type=""):
    """Get file extension from URL or content-type."""
    path = urlparse(url).path
    if '.' in path:
        ext = path.rsplit('.', 1)[-1].split('?')[0].lower()
        if ext in ("jpg", "jpeg", "png", "gif", "webp", "avif"):
            return ext

    ct_map = {
        "image/jpeg": "jpg",
        "image/png": "png",
        "image/gif": "gif",
        "image/webp": "webp",
        "image/avif": "avif",
    }
    for ct, ext in ct_map.items():
        if ct in content_type:
            return ext

    return "jpg"


def get_progress():
    return progress.get_status()
