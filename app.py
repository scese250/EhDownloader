"""
EhViewer Windows Port — Main Application
Flask web server with Cookie Editor JSON import for login.
"""
import json
import os
import sys
import threading
import webbrowser
import time
import hashlib

from flask import Flask, render_template, request, jsonify, send_file, redirect, url_for, Response

import config
import eh_client
import eh_parser
import downloader

app = Flask(__name__)


@app.context_processor
def inject_auth_status():
    """Make login status available in ALL templates (for navbar badge)."""
    return {
        "logged_in": config.has_signed_in(),
        "exh_access": config.has_exhentai_access(),
    }


# --- Login via Cookie Editor JSON paste ---

def _import_cookie_editor_json(json_text):
    """
    Parse Cookie Editor JSON format and save cookies.
    Cookie Editor exports an array of objects with: domain, name, value, etc.
    """
    try:
        cookies_list = json.loads(json_text)
    except json.JSONDecodeError as e:
        return {"success": False, "error": f"Invalid JSON: {e}"}

    if not isinstance(cookies_list, list):
        return {"success": False, "error": "Expected a JSON array of cookies"}

    e_cookies = {}
    ex_cookies = {}

    for cookie in cookies_list:
        name = cookie.get("name", "")
        value = cookie.get("value", "")
        domain = cookie.get("domain", "")

        if not name or not value:
            continue

        if "exhentai" in domain:
            ex_cookies[name] = value
        elif "e-hentai" in domain:
            e_cookies[name] = value

    # ExHentai cookies also work for E-Hentai auth
    if not e_cookies.get(config.KEY_IPB_MEMBER_ID) and ex_cookies.get(config.KEY_IPB_MEMBER_ID):
        e_cookies[config.KEY_IPB_MEMBER_ID] = ex_cookies[config.KEY_IPB_MEMBER_ID]
    if not e_cookies.get(config.KEY_IPB_PASS_HASH) and ex_cookies.get(config.KEY_IPB_PASS_HASH):
        e_cookies[config.KEY_IPB_PASS_HASH] = ex_cookies[config.KEY_IPB_PASS_HASH]

    has_auth = config.KEY_IPB_MEMBER_ID in (e_cookies | ex_cookies) and config.KEY_IPB_PASS_HASH in (e_cookies | ex_cookies)
    if not has_auth:
        return {"success": False, "error": "Missing required cookies: ipb_member_id and ipb_pass_hash"}

    if e_cookies:
        config.set_cookies_for_domain(config.DOMAIN_E, e_cookies)
    if ex_cookies:
        config.set_cookies_for_domain(config.DOMAIN_EX, ex_cookies)

    has_igneous = config.KEY_IGNEOUS in ex_cookies and ex_cookies[config.KEY_IGNEOUS] not in ("", "mystery")

    return {
        "success": True,
        "has_igneous": has_igneous,
        "e_count": len(e_cookies),
        "ex_count": len(ex_cookies),
    }


@app.route("/")
def index():
    if config.has_signed_in():
        return redirect(url_for("favorites"))
    site = config.get_site()
    return render_template("index.html", site=site)


@app.route("/login/import", methods=["POST"])
def login_import():
    """Import cookies from Cookie Editor JSON."""
    json_text = request.json.get("cookies_json", "")
    result = _import_cookie_editor_json(json_text)
    return jsonify(result)


@app.route("/login/status")
def login_status():
    return jsonify({
        "logged_in": config.has_signed_in(),
        "exh_access": config.has_exhentai_access(),
    })


@app.route("/logout", methods=["POST"])
def logout():
    config.clear_cookies()
    return jsonify({"status": "ok"})


@app.route("/set_site", methods=["POST"])
def set_site():
    site = request.json.get("site", config.SITE_E)
    config.set_site(site)
    return jsonify({"status": "ok", "site": site})


# --- Favorites ---

@app.route("/favorites")
def favorites():
    if not config.has_signed_in():
        return redirect(url_for("index"))

    fav_cat = request.args.get("favcat", -1, type=int)
    page_next = request.args.get("next", None)
    page_prev = request.args.get("prev", None)

    url = config.build_fav_url(fav_cat, page_next=page_next, page_prev=page_prev)

    try:
        html_text = eh_client.get_favorites(url)
        result = eh_parser.parse_favorites(html_text)
    except Exception as e:
        return render_template("error.html", error=str(e))

    downloaded = config.get_downloaded_gids()
    for g in result["galleries"]:
        g["is_downloaded"] = g["gid"] in downloaded

    return render_template("favorites.html",
                           galleries=result["galleries"],
                           categories=result["categories"],
                           current_cat=fav_cat,
                           prev_token=result["prev"],
                           next_token=result["next"],
                           site=config.get_site())


# --- Thumbnails ---

@app.route("/thumb/<path:thumb_url>")
def thumb_proxy(thumb_url):
    """Proxy and cache thumbnail images."""
    cache_key = hashlib.md5(thumb_url.encode()).hexdigest()
    cache_path = os.path.join(config.THUMB_DIR, cache_key + ".jpg")

    if os.path.exists(cache_path):
        return send_file(cache_path, mimetype="image/jpeg")

    try:
        resp = eh_client.get(thumb_url, referer=config.get_referer())
        with open(cache_path, "wb") as f:
            f.write(resp.content)
        return send_file(cache_path, mimetype=resp.headers.get("content-type", "image/jpeg"))
    except Exception:
        return "", 404


# --- Downloads ---

@app.route("/download", methods=["POST"])
def download():
    galleries = request.json.get("galleries", [])
    for g in galleries:
        downloader.queue_gallery(g)
    return jsonify({"status": "ok", "queued": len(galleries)})


@app.route("/download/resume", methods=["POST"])
def download_resume():
    """
    Re-queue a previously partially-downloaded gallery.
    Frontend passes {gid, token, title, pages, fav_cat}.
    Same _download_gallery flow skips files already present on disk,
    so only missing pages get fetched.
    """
    g = request.json or {}
    try:
        gid = int(g.get("gid"))
    except (TypeError, ValueError):
        return jsonify({"status": "error", "error": "Invalid gid"}), 400

    gallery = {
        "gid": gid,
        "token": g.get("token", ""),
        "title": g.get("title", ""),
        "pages": int(g.get("pages") or 0),
        "fav_cat": g.get("fav_cat"),
    }
    downloader.queue_gallery(gallery)
    return jsonify({"status": "ok", "queued": [gid]})


@app.route("/download/progress")
def download_progress():
    return jsonify(downloader.get_progress())


@app.route("/download/stream")
def download_stream():
    """Server-Sent Events stream of /download progress.

    Sends an initial snapshot, then waits on DownloadProgress.wait_for_change
    so the client is pushed a fresh JSON snapshot the moment any mutator
    notifies. Emits an SSE comment frame every 15s as a keep-alive so proxies
    never drop the idle connection. Closes cleanly when the client disconnects.
    """
    def gen():
        last = downloader.progress.get_version()
        # Initial snapshot so the page paints on subscribe, not on first event.
        snapshot = downloader.get_progress()
        yield "data: " + json.dumps(snapshot) + "\n\n"
        try:
            while True:
                # 15s heartbeat ceiling: if no mutation arrives within that
                # window, wake with the same version and emit a comment frame.
                v = downloader.progress.wait_for_change(last, timeout=15.0)
                if v == last:
                    yield ": heartbeat\n\n"
                    continue
                last = v
                snapshot = downloader.get_progress()
                yield "data: " + json.dumps(snapshot) + "\n\n"
        except GeneratorExit:
            # Client closed the connection; werkzeug tears the generator down.
            return
    return Response(
        gen(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # disable nginx buffering if fronted
            "Connection": "keep-alive",
        },
    )


@app.route("/downloads")
def downloads_page():
    return render_template("downloads.html")

# --- Settings ---

@app.route("/settings")
def settings_page():
    settings = config.load_settings()
    cat_folders = settings.get("category_folders", {})
    site = config.get_site()

    # Try to get category names from cached debug HTML
    categories = []
    import os
    debug_path = os.path.join(config.DATA_DIR, "debug_fav.html")
    if os.path.exists(debug_path):
        try:
            with open(debug_path, "r", encoding="utf-8") as f:
                html_text = f.read()
            result = eh_parser.parse_favorites(html_text)
            categories = result["categories"]
        except Exception:
            pass

    if not categories:
        for i in range(10):
            categories.append({"name": f"Favorites {i}", "count": 0, "index": i})

    return render_template("settings.html",
                           settings=settings,
                           cat_folders=cat_folders,
                           categories=categories,
                           site=site)


@app.route("/settings/save", methods=["POST"])
def settings_save():
    data = request.json
    settings = config.load_settings()
    settings["parallel_pages"] = max(1, min(8, int(data.get("parallel_pages", 4))))
    settings["download_delay_ms"] = max(0, min(5000, int(data.get("download_delay_ms", 100))))
    settings["default_download_dir"] = data.get("default_download_dir", "").strip()
    settings["category_folders"] = data.get("category_folders", {})
    config.save_settings(settings)
    return jsonify({"status": "ok"})


# --- Main ---

def main():
    port = 5000
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        while s.connect_ex(("127.0.0.1", port)) == 0:
            port += 1

    print(f"EhViewer Windows Port starting on http://localhost:{port}")
    print("Opening browser...")

    def _open_browser():
        time.sleep(1.5)
        webbrowser.open(f"http://localhost:{port}")

    threading.Thread(target=_open_browser, daemon=True).start()
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
