#!/usr/bin/env python3
"""Browser service: runs inside the sandbox, or on this computer in local mode.

Default mode "chrome": real (headful) Chrome on a virtual screen (Xvfb), or in a normal window when
SBX_VISIBLE=1, started like a desktop Chrome - no --headless, no --enable-automation - then driven over CDP.
Sites see a normal browser (navigator.webdriver is false). Mode "headless" is for quick local tests.
Driven over HTTP on 127.0.0.1 with a bearer token, through bctl.py. It never returns typed
secret values, and it blacks out secret fields in screenshots.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

HOME = Path(os.environ.get("SBX_HOME", str(Path.home() / ".sbx")))
PORT = int(os.environ.get("SBX_BROWSER_PORT", "9333"))
TOKEN = (HOME / "token").read_text().strip()
SHOT = HOME / "shot.png"

SECRET_FIELDS = (
    'input[type=password], input[autocomplete="one-time-code"], input[autocomplete^="cc-"], '
    '[data-sbx-secret], input[name*="card" i], input[name*="cvc" i], input[name*="cvv" i], '
    'input[name*="otp" i], input[name*="code" i]'
)
MASK_CSS = SECRET_FIELDS + (
    " { color: transparent !important; text-shadow: none !important;"
    " background: repeating-linear-gradient(135deg, #26272b 0 7px, #34353a 7px 14px) !important;"
    " caret-color: transparent !important; }"
)

# Every listed element gets a selector that finds exactly it: its id or name when unique, otherwise a ref
# (data-oi) set on the element. Short labels ("Remove", a checkbox) also get the text of the item around them.
ELEMENTS_JS = """fi => {
  const out = [];
  const visible = e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const unique = sel => { try { return document.querySelectorAll(sel).length === 1; } catch (x) { return false; } };
  let n = window.__oiRefs || 0;
  const selectorOf = e => {
    if (e.id && unique('#' + CSS.escape(e.id))) return '#' + CSS.escape(e.id);
    const name = e.getAttribute('name');
    const byName = name ? e.tagName.toLowerCase() + '[name="' + name.replace(/"/g, '\\\\"') + '"]' : '';
    if (byName && unique(byName)) return byName;
    if (!e.dataset.oi) e.dataset.oi = (fi ? 'f' + fi + '-' : '') + (++n);
    return '[data-oi="' + e.dataset.oi + '"]'; };
  const labelOf = e => (e.labels && e.labels.length ? e.labels[0].innerText.trim()
    : (e.getAttribute('aria-label') || e.getAttribute('placeholder') || e.innerText || '').trim());
  const nearOf = e => {
    for (let p = e.parentElement, i = 0; p && i < 8; p = p.parentElement, i++) {
      const t = (p.innerText || '').trim().replace(/\\s+/g, ' ');
      if (t.length > 25) return t.slice(0, 60);
    }
    return ''; };
  const query = 'input, textarea, select, button, a[href], [role=button], [role=checkbox], [role=radio], ' +
                '[role=switch], [role=tab], [role=option], [role=menuitem]';
  for (const e of document.querySelectorAll(query)) {
    if (out.length >= 80 || !visible(e)) continue;
    const tag = e.tagName.toLowerCase(), type = (e.getAttribute('type') || '').toLowerCase();
    const role = e.getAttribute('role') || '';
    if (type === 'hidden') continue;
    const item = {kind: role || tag, type: type, selector: selectorOf(e)};
    const toggle = ['checkbox', 'radio'].includes(type) || ['checkbox', 'radio', 'switch'].includes(role);
    if (!toggle && (tag === 'a' || tag === 'button' || type === 'submit' || ['button', 'tab', 'option', 'menuitem'].includes(role))) {
      item.text = (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().slice(0, 80);
    } else {
      item.label = labelOf(e).slice(0, 80);
      if (toggle) item.checked = type ? e.checked : e.getAttribute('aria-checked') === 'true';
    }
    const own = item.text || item.label || '';
    if (own.length < 15) { const near = nearOf(e); if (near && near !== own) item.near = near; }
    out.push(item);
  }
  window.__oiRefs = n;
  return out; }"""


DESCRIBE_JS = """e => ({tag: e.tagName.toLowerCase(), type: (e.getAttribute('type') || '').toLowerCase(),
  text: (e.innerText || '').trim().slice(0, 200),
  value: ['submit', 'button'].includes((e.getAttribute('type') || '').toLowerCase()) ? (e.value || '') : '',
  aria: e.getAttribute('aria-label') || '',
  form_action: e.form ? (e.form.getAttribute('action') || '') : ''})"""

if Path("/ms-playwright").is_dir():  # where the sbx-browser image installs Chromium
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/ms-playwright")

MODE = os.environ.get("SBX_BROWSER_MODE", "chrome")
CDP_PORT = int(os.environ.get("SBX_CDP_PORT", "9222"))
# Only wiring flags, nothing that changes what a site sees.
CHROME_FLAGS = [
    f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
    "--no-first-run", "--no-default-browser-check", "--window-size=1365,900", "--password-store=basic",
    "--disable-popup-blocking",  # pop-ups open like any tab; the agent follows the newest one
    f"--renderer-process-limit={os.environ.get('SBX_RENDERERS', '2')}",  # sites share page processes
]
# Lite: Chrome's own background work off and no autoplaying video/audio. Sites cannot see these.
if os.environ.get("SBX_LITE", "1") == "1":
    CHROME_FLAGS += [
        "--disable-background-networking", "--disable-component-update", "--disable-sync",
        "--disable-default-apps", "--no-pings", "--disable-breakpad", "--metrics-recording-only",
        "--disable-features=Translate,OptimizationHints,MediaRouter,AutofillServerCommunication",
        "--autoplay-policy=user-gesture-required",
    ]
if os.environ.get("SBX_NO_IMAGES") == "1":  # lightest, but breaks image captchas and QR codes
    CHROME_FLAGS.append("--blink-settings=imagesEnabled=false")
if os.environ.get("SBX_NO_GPU") == "1":  # no software GPU emulation; sites can notice WebGL is missing
    CHROME_FLAGS.append("--disable-gpu")
if sys.platform == "darwin":  # a separate profile: keep the macOS keychain out of it (no keychain prompts)
    CHROME_FLAGS.append("--use-mock-keychain")
VISIBLE = os.environ.get("SBX_VISIBLE") == "1"  # local mode on a desktop: a window you can watch
MAX_TABS = int(os.environ.get("SBX_MAX_TABS", "2"))
children: list[subprocess.Popen] = []


def start_real_chrome(executable: str) -> bool:
    """Start Chrome (on Xvfb unless VISIBLE); returns True if Chrome's own sandbox is on."""
    env = dict(os.environ)
    if not VISIBLE:
        display = os.environ.get("SBX_DISPLAY", ":99")
        children.append(subprocess.Popen(["Xvfb", display, "-screen", "0", "1365x900x24", "-nolisten", "tcp"],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        env["DISPLAY"] = display
    log = open(HOME / "chrome.log", "ab")
    # One fixed profile on disk (not /tmp: that is memory), so logins and cookies survive a browser
    # restart inside a saved session. Stale lock files from an unclean stop are removed first.
    # (Chromium exits silently with code 0 when it cannot write its profile, e.g. on a full disk.)
    profile = HOME / "chrome-profile"
    profile.mkdir(mode=0o700, exist_ok=True)
    for lock in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        (profile / lock).unlink(missing_ok=True)
    base = [executable, f"--user-data-dir={profile}", *CHROME_FLAGS]
    # Chrome's own sandbox first. Only if it cannot start inside this microVM, run without it
    # (the microVM is then the isolation layer) and report that in 'fingerprint'.
    notes = []
    for extra in ([], ["--no-sandbox"]):
        chrome = subprocess.Popen(base + extra + ["about:blank"], env=env, stdout=log, stderr=log)
        started = time.monotonic()
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/version", timeout=1)
                children.append(chrome)
                return not extra
            except OSError as err:
                last = err
                if chrome.poll() is not None:
                    break
                time.sleep(0.5)
        notes.append(f"{extra or 'with sandbox'}: exit={chrome.poll()} after {time.monotonic() - started:.1f}s, last={last}")
        chrome.kill()
    raise RuntimeError("Chromium did not start: " + " | ".join(notes))


def _record_crash(exc_type, exc, tb):
    import traceback
    (HOME / "browserd.err").write_text("".join(traceback.format_exception(exc_type, exc, tb)))


sys.excepthook = _record_crash
pw = sync_playwright().start()
if MODE == "headless":
    CHROME_SANDBOX = None
    browser = pw.chromium.launch(headless=True, executable_path=os.environ.get("SBX_CHROME_PATH"))
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
    first_page = context.new_page()
else:
    CHROME_SANDBOX = start_real_chrome(os.environ.get("SBX_CHROME_PATH") or pw.chromium.executable_path)
    browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{CDP_PORT}")
    context = browser.contexts[0]
    first_page = context.pages[0] if context.pages else context.new_page()
state = {"page": first_page}

# Every site permission is allowed, so no prompt can stop the agent (location, notifications, camera, microphone,
# clipboard...). SBX_PERMISSIONS="geolocation,notifications" limits the list. Location: SBX_GEO="lat,lon" sets a fixed
# one; otherwise Chrome uses the computer's own where it has one (a Mac with Location Services on for Chrome).
ALL_PERMISSIONS = ["geolocation", "notifications", "camera", "microphone", "clipboard-read", "clipboard-write",
                   "midi", "midi-sysex", "background-sync", "payment-handler", "storage-access", "local-fonts",
                   "screen-wake-lock", "accelerometer", "gyroscope", "magnetometer", "ambient-light-sensor"]
_wanted = os.environ.get("SBX_PERMISSIONS", "all")
_names = ALL_PERMISSIONS if _wanted == "all" else [p.strip() for p in _wanted.split(",") if p.strip()]
for _attempt in (_names, [n for n in ALL_PERMISSIONS[:6] if n in _names]):  # an older Playwright: the common ones
    try:
        context.clear_permissions()  # a failed grant leaves its names behind; start clean
        context.grant_permissions(_attempt)
        break
    except Exception:
        continue
try:
    if os.environ.get("SBX_GEO"):
        lat, lon = (float(x) for x in os.environ["SBX_GEO"].split(","))
        context.set_geolocation({"latitude": lat, "longitude": lon})
except ValueError:  # a bad value must not stop the browser
    pass

# Logins restored from a backup: cookies saved by 'export_cookies' come back into the live browser.
_saved_cookies = HOME / "chrome-profile" / "sbx-cookies.json"
if MODE != "headless" and _saved_cookies.exists():
    try:
        context.add_cookies(json.loads(_saved_cookies.read_text()))
    except Exception:  # a bad backup must not stop the browser
        pass
    _saved_cookies.unlink(missing_ok=True)


def _on_new_page(new_page):
    """Follow the newest tab. Close the oldest beyond MAX_TABS (saves memory), but never the tab that opened it,
    so a pop-up that shuts itself leaves the page the agent was working on."""
    state["page"] = new_page
    new_page.on("close", lambda _: _follow_open_tab())
    try:
        opener = new_page.opener()
    except PWError:
        opener = None
    extra = len(context.pages) - MAX_TABS
    for old in context.pages[:-1]:
        if extra <= 0:
            break
        if old is opener:
            continue
        try:
            old.close()
            extra -= 1
        except PWError:
            pass


def _follow_open_tab():
    """The current tab closed: carry on in the newest one still open."""
    if state["page"].is_closed():
        open_pages = [p for p in context.pages if not p.is_closed()]
        if open_pages:
            state["page"] = open_pages[-1]


context.on("page", _on_new_page)
first_page.on("close", lambda _: _follow_open_tab())


_prepared: set[int] = set()


def page():
    current = state["page"]
    if current.is_closed():  # every tab was closed: open a fresh one instead of failing every action
        open_pages = [p for p in context.pages if not p.is_closed()]
        current = state["page"] = open_pages[-1] if open_pages else context.new_page()
    if id(current) not in _prepared:  # once per page: timeout + auto-dismiss alert/confirm dialogs
        current.set_default_timeout(20000)
        current.on("dialog", lambda dialog: dialog.dismiss())
        _prepared.add(id(current))
    return current


def frames():
    """The main page plus only visible, reasonably large iframes (e.g. card payment boxes).
    Hidden ad/tracker iframes are skipped: scanning them made every read take ~6 s on busy sites."""
    current = page()
    main = current.main_frame
    useful = [main]
    for f in current.frames:
        if f is main or not f.url.startswith("http"):
            continue
        try:
            box = f.frame_element().bounding_box()
        except PWError:
            continue
        if box and box["width"] >= 150 and box["height"] >= 40:
            useful.append(f)
    return useful[:6]


def locate(target: str):
    """Find an element by CSS selector (any frame), else by visible text, label or placeholder."""
    target = (target or "").strip()
    if not target:
        raise ValueError("empty target")
    css = True
    # Exact names first, then names that start with the text, then any match. Otherwise "JW Marriott" finds the
    # "Save JW Marriott to your list" heart before the hotel's own link.
    starts = re.compile("^" + re.escape(target), re.IGNORECASE)
    getters = (
        lambda f: f.get_by_role("button", name=target, exact=True),  # a form's "Sign in" before the menu's link
        lambda f: f.get_by_role("link", name=target, exact=True),
        lambda f: f.get_by_text(target, exact=True),
        lambda f: f.get_by_role("link", name=starts),
        lambda f: f.get_by_role("button", name=starts),
        lambda f: f.get_by_role("button", name=target),
        lambda f: f.get_by_role("link", name=target),
        lambda f: f.get_by_label(target),
        lambda f: f.get_by_placeholder(target),
        lambda f: f.get_by_text(target),
    )
    deadline = time.monotonic() + 3  # content that is still loading gets a few seconds to appear
    while True:
        for frame in frames() if css else ():
            try:
                loc = frame.locator(target)
                if loc.count() > 0:
                    return loc.first
            except PWError:
                css = False  # not valid CSS: text matching only
                break
        for frame in frames():
            for getter in getters:
                try:
                    loc = getter(frame)
                    if loc.count() > 0:
                        return loc.first
                except PWError:
                    continue
        if time.monotonic() > deadline:
            break
        page().wait_for_timeout(300)
    raise LookupError(f"nothing matches {target!r} (tried CSS selector, button, link, label, placeholder, text)")


# Short wait for network calm after a page action: 0.8 s keeps pages reliable without slowing every step
# (3 s made busy sites like hotels ~2x slower: they never go fully quiet).
IDLE_WAIT_MS = int(os.environ.get("SBX_IDLE_WAIT_MS", "800"))


CONSENT_JS = """() => {
  const boxes = document.querySelectorAll('#onetrust-banner-sdk, #onetrust-consent-sdk, [id*="cookie" i],'
    + ' [class*="cookie" i], [id*="consent" i], [class*="consent" i], [id*="didomi" i], [aria-label*="cookie" i],'
    + ' [id*="privacy" i], [class*="privacy" i], [id*="gdpr" i], [class*="gdpr" i]');
  const ok = /^(accept|accept all|accept all cookies|accept cookies|allow all|allow|agree|i agree|got it|ok|okay|موافق|قبول|قبول الكل)$/i;
  for (const box of boxes) {
    for (const b of box.querySelectorAll('button, [role=button], a')) {
      const t = (b.innerText || b.value || '').trim(), r = b.getBoundingClientRect();
      if (t && ok.test(t) && r.width > 0 && r.height > 0) { b.click(); return t; }
    }
  }
  return null; }"""


def accept_cookie_banner():
    """Click 'Accept' inside a cookie/consent banner, so the agent never spends steps on it."""
    for frame in frames():
        try:
            if frame.evaluate(CONSENT_JS):
                return
        except PWError:
            continue


def settle():
    """Wait until the page has loaded, then briefly until network requests calm down (dynamic pages)."""
    for state, ms in (("domcontentloaded", 15000), ("networkidle", IDLE_WAIT_MS)):
        if ms <= 0:
            continue
        try:
            page().wait_for_load_state(state, timeout=ms)
        except PWError:  # a page that never goes idle (live updates) is fine: carry on
            pass
    accept_cookie_banner()


def summary():
    """A short view of the page, returned with every action so the agent rarely needs a separate read."""
    r = a_read({}, None)
    return {"url": r["url"], "title": r["title"], "text": r["text"][:800], "elements": r["elements"][:25]}


def a_ping(req, secret):
    return {"pong": True}


def a_goto(req, secret):
    page().goto(req["url"], wait_until="domcontentloaded", timeout=30000)
    settle()
    return {"page": summary()}


def a_back(req, secret):
    page().go_back(wait_until="domcontentloaded", timeout=15000)
    return {"url": page().url}


def a_describe(req, secret):
    return {"element": locate(req["target"]).evaluate(DESCRIBE_JS)}


ACT_TIMEOUT_MS = 5000  # a click or fill that cannot land fails fast instead of waiting 20 s


def _blocked(err: Exception) -> Exception:
    """Turn Playwright's timeout into a short reason, e.g. which element covers the target."""
    covering = re.search(r"(<[^>]{0,160}>)[^\n]* intercepts pointer events", str(err))
    if covering:
        return RuntimeError(f"the target is covered by {covering.group(1)}; close or dismiss that first")
    return RuntimeError(str(err).splitlines()[0][:300])


def a_click(req, secret):
    before = page()
    try:
        locate(req["target"]).click(timeout=ACT_TIMEOUT_MS)
    except PWError as err:
        raise _blocked(err) from None
    for _ in range(10):  # a click may open a new tab: give it a moment, then settle on that one
        if state["page"] is not before:
            break
        time.sleep(0.05)
    settle()
    return {"page": summary()}


def a_type(req, secret):
    loc = locate(req["target"])
    try:
        loc.fill(req.get("text", ""), timeout=ACT_TIMEOUT_MS)
    except PWError as err:
        raise _blocked(err) from None
    if req.get("press_enter"):
        loc.press("Enter")
        settle()
        return {"page": summary()}
    return {"url": page().url}


_NOT_TEXT = ":not([type=checkbox]):not([type=radio]):not([type=hidden]):not([type=submit]):not([type=search])"
# Username/email/phone boxes only - never a checkbox such as a brand filter on a login page.
USER_FIELDS = ", ".join(f"{s}{_NOT_TEXT}" for s in (
    "input[type=email]", "input[autocomplete=username]", "input[autocomplete=email]", "input[type=tel]",
    "input[name*=email i]", "input[name*=user i]", "input[name*=login i]", "input[id*=email i]", "input[id*=user i]"))


def visible_first(selector):
    for frame in frames():
        loc = frame.locator(selector)
        for i in range(min(loc.count(), 5)):
            if loc.nth(i).is_visible():
                return loc.nth(i)
    return None


def a_login(req, secret):
    """Sign in on the current page with a saved login (one-page or two-page forms like Google's).
    The secret is JSON {"user", "password"}; values are never returned."""
    creds = json.loads(secret or "{}")
    filled = []
    user_box, pass_box = visible_first(USER_FIELDS), visible_first("input[type=password]")
    if user_box and creds.get("user"):
        user_box.fill(creds["user"])
        filled.append("username")
        if not pass_box:  # two-page sign-in: send the username, wait for the password page
            user_box.press("Enter")
            settle()
            for _ in range(12):
                pass_box = visible_first("input[type=password]")
                if pass_box:
                    break
                page().wait_for_timeout(500)
    if pass_box and creds.get("password"):
        pass_box.fill(creds["password"])
        pass_box.evaluate("e => e.setAttribute('data-sbx-secret', '1')")
        pass_box.press("Enter")
        settle()
        filled.append("password")
    if not filled:
        raise LookupError("no sign-in form found on this page")
    # A password box still waiting: the caller asks the user once. None: the site signs in another way (a code, Google).
    return {"filled": filled, "password_field": bool(pass_box and "password" not in filled), "page": summary()}


def a_fill_secret(req, secret):
    if not secret:
        raise ValueError("no secret value was provided")
    # Keep hold of the element itself: re-finding it by label can fail once the page changes the label
    # after typing (noon's floating labels cost a 20 s timeout before this).
    field = locate(req["target"]).element_handle(timeout=10000)
    field.fill(secret)
    try:
        field.evaluate("e => e.setAttribute('data-sbx-secret', '1')")
    except PWError:
        pass
    return {"filled": req["target"]}


def a_press(req, secret):
    page().keyboard.press(req["key"])
    settle()
    return {"url": page().url}


def a_read(req, secret):
    try:
        text = page().inner_text("body")
    except PWError:
        text = ""
    elements = []
    for index, frame in enumerate(frames()):
        try:
            for item in frame.evaluate(ELEMENTS_JS, index):
                if index:
                    item["frame"] = index
                elements.append(item)
        except PWError:
            continue
    return {"url": page().url, "title": page().title(), "text": text[:4000], "elements": elements[:60]}



LINKS_JS = """word => {
  const out = [], seen = new Set(), w = word.toLowerCase();
  for (const a of document.querySelectorAll('a[href]')) {
    const text = (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
    const r = a.getBoundingClientRect();
    if (!text || !r.width || !r.height || (w && !text.toLowerCase().includes(w))) continue;
    let url; try { const u = new URL(a.href); url = u.origin + u.pathname; } catch (e) { continue; }
    if (seen.has(url)) continue;
    seen.add(url);
    out.push({text: text.slice(0, 100), url: url});
    if (out.length >= 15) break;
  }
  return out; }"""


def a_links(req, secret):
    """Links whose text contains a word, as clean URLs (no tracking query): up to 15."""
    return {"links": page().evaluate(LINKS_JS, str(req.get("contains", "")))}


CARD_FILLED_JS = """() => Array.from(document.querySelectorAll(
  'input[autocomplete^="cc-number"], input[name*="cardnumber" i], input[name*="card_number" i], input[name*="cc-number" i]'))
  .some(e => (e.value || '').replace(/\\D/g, '').length >= 12)"""


def a_payment_form_filled(req, secret):
    filled = False
    for frame in frames():
        try:
            filled = filled or bool(frame.evaluate(CARD_FILLED_JS))
        except PWError:
            continue
    return {"filled": filled}


def a_screenshot(req, secret):
    styles = []
    for frame in frames():
        try:
            styles.append(frame.add_style_tag(content=MASK_CSS))
        except PWError:
            continue
    try:
        page().screenshot(path=str(SHOT), full_page=False)
    finally:
        for style in styles:
            try:
                style.evaluate("e => e.remove()")
            except PWError:
                pass
    return {"path": str(SHOT), "url": page().url}


def a_wait_change(req, secret):
    """Watch the page until the URL or title changes, or until some text appears (max 3 minutes).
    Used after the user approves something on their phone (UAE PASS, Google prompts...)."""
    limit = min(int(req.get("timeout_ms", 60000)), 180000) / 1000
    until = (req.get("until_text") or "").strip().lower()
    start_url, start_title = page().url, page().title()
    started = time.monotonic()
    while time.monotonic() - started < limit:
        page().wait_for_timeout(2000)
        try:
            url, title = page().url, page().title()
            text = page().inner_text("body").lower() if until else ""
        except PWError:  # page is navigating right now: that counts as a change
            continue
        if (until and until in text) or (not until and (url != start_url or title != start_title)):
            return {"changed": True, "url": url, "title": title, "waited_s": round(time.monotonic() - started)}
    return {"changed": False, "url": page().url, "title": page().title(), "waited_s": round(limit)}



def a_fingerprint(req, secret):
    seen = page().evaluate("() => ({webdriver: navigator.webdriver, userAgent: navigator.userAgent})")
    return {**seen, "mode": MODE, "chrome_sandbox": CHROME_SANDBOX}


def a_export_cookies(req, secret):
    """Write all live cookies into the profile folder, so a profile backup has the newest logins."""
    cookies = context.cookies()
    _saved_cookies.write_text(json.dumps(cookies))
    _saved_cookies.chmod(0o600)
    return {"cookies": len(cookies)}


def a_quit(req, secret):
    return {"bye": True}


ACTIONS = {name[2:]: fn for name, fn in globals().items() if name.startswith("a_")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # never log request bodies
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + TOKEN):
            return self._send(401, {"ok": False, "error": "unauthorized"})
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self._send(400, {"ok": False, "error": "bad json"})
        secret = req.pop("secret", None)
        action = ACTIONS.get(req.get("action", ""))
        if action is None:
            return self._send(400, {"ok": False, "error": f"unknown action {req.get('action')!r}"})
        try:
            self._send(200, {"ok": True, **action(req, secret)})
        except Exception as exc:  # report every failure to the caller, with secrets removed
            message = f"{type(exc).__name__}: {exc}"
            if secret:
                message = message.replace(secret, "[REDACTED]")
            self._send(200, {"ok": False, "error": message[:600]})
        if action is a_quit:
            threading.Thread(target=self.server.shutdown, daemon=True).start()


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", PORT), Handler)
    try:
        server.serve_forever()
    finally:
        browser.close()
        pw.stop()
        for child in children:
            child.terminate()
