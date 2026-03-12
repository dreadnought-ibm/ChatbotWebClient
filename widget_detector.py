"""
widget_detector.py
==================
Handles real-world chatbot patterns:

  Pattern D — Pre-load blockers  ← NEW (runs FIRST)
              City/location pickers (PVR Cinemas)
              Cookie consent banners
              Age verification gates
              Newsletter / promo popups

  Pattern C — SPA delayed render  (PVR Cinemas / React apps)
  Pattern A — Floating launcher button  (Air India Express / Freshchat)
  Pattern B — Cross-origin iframe  (Freshchat, Intercom, Zendesk, Tawk.to)
"""

import asyncio
import json
from typing import Optional
from playwright.async_api import Page, Frame


# ── Known widget iframe providers ────────────────────────────────────────────
WIDGET_IFRAME_PATTERNS = [
    "freshchat.com", "freshdesk.com", "intercom.io", "intercomcdn.com",
    "zopim.com", "zendesk.com", "tawk.to", "tawkto.com", "crisp.chat",
    "drift.com", "livechat.com", "tidio.co", "hubspot.com",
    "salesforce.com/chat", "botgo", "botx",
    "haptik.ai", "haptik.co", "hellohaptik",
]

# Match iframes by id/title/class when URL matching fails
WIDGET_IFRAME_ATTRS = [
    "haptik",      # id="haptik-xdk-main-view", title="haptik-xdk"
    "xdk-iframe",  # class="xdk-iframe"
    "freshchat",
    "intercom",
    "zendesk",
    "tawk",
    "crisp",
    "drift",
    "livechat",
    "tidio",
    "botgo",
]


# ── Pattern D: Pre-load blocker detection JS ─────────────────────────────────
BLOCKER_DETECT_JS = """
(preferredCity) => {
    // ── FAST PATH: exact PVR Cinemas city search input ────────────────────────
    const cityInput = document.querySelector('input[placeholder="Search for city"]') ||
                      document.querySelector('input[placeholder*="city"]') ||
                      document.querySelector('input[placeholder*="City"]');
    if (cityInput) {
        const s = window.getComputedStyle(cityInput);
        const r = cityInput.getBoundingClientRect();
        if (s.display !== 'none' && r.width > 30) {
            return JSON.stringify({
                blockerFound: true,
                actions: [{ type: 'search_input', selector: 'input[placeholder="Search for city"]',
                             placeholder: 'Search for city', score: 100,
                             rect: {x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height)} }]
            });
        }
    }
    const CITY_KW = ['cookie','consent','gdpr','privacy','age','verify',
                     'newsletter','subscribe','location','city','select city',
                     'choose city','where are you','pick a city','region'];
    const DISMISS_KW = ['accept','agree','ok','got it','continue','proceed',
                        'close','dismiss','skip','no thanks','allow','confirm'];

    // ── 1. Detect blocker overlay ─────────────────────────────────────────────
    let blockerEl = null;
    const candidates = document.querySelectorAll(
        '[class*="modal"],[class*="overlay"],[class*="popup"],[class*="dialog"],' +
        '[class*="consent"],[class*="cookie"],[class*="location"],[class*="city"],' +
        '[role="dialog"],[role="alertdialog"],[aria-modal="true"]'
    );
    candidates.forEach(el => {
        const s = window.getComputedStyle(el);
        if (s.display === 'none' || s.visibility === 'hidden') return;
        const r = el.getBoundingClientRect();
        if (r.width < 100 || r.height < 50) return;
        const text = (el.innerText || '').toLowerCase();
        if (CITY_KW.some(k => text.includes(k))) blockerEl = el;
    });

    // Also check large fixed overlays
    if (!blockerEl) {
        document.querySelectorAll('*').forEach(el => {
            const s = window.getComputedStyle(el);
            if (s.position !== 'fixed' && s.position !== 'absolute') return;
            if (s.display === 'none' || s.visibility === 'hidden') return;
            const r = el.getBoundingClientRect();
            if (r.width > window.innerWidth * 0.4 && r.height > window.innerHeight * 0.3) {
                const text = (el.innerText || '').toLowerCase();
                if (CITY_KW.some(k => text.includes(k))) blockerEl = el;
            }
        });
    }

    if (!blockerEl) return null;

    const actions = [];
    const cityLower = (preferredCity || 'mumbai').toLowerCase();

    // ── 2a. IMAGE CARD city picker (PVR style) ────────────────────────────────
    // City tiles are divs/spans with city name as text overlaid on an image
    blockerEl.querySelectorAll('*').forEach(el => {
        const s = window.getComputedStyle(el);
        if (s.display === 'none' || s.visibility === 'hidden') return;
        const r = el.getBoundingClientRect();
        if (r.width < 60 || r.height < 40) return;
        const text = (el.innerText || el.textContent || '').trim().toLowerCase();
        // Must contain city name and be smallish (a tile, not a container)
        if (text.length > 0 && text.length < 60 && text.includes(cityLower)) {
            // Exclude inputs/textareas
            if (['INPUT','TEXTAREA','SELECT'].includes(el.tagName)) return;
            let sel = el.tagName.toLowerCase();
            if (el.id) sel = '#' + CSS.escape(el.id);
            else if (el.getAttribute('data-testid')) sel = '[data-testid="' + el.getAttribute('data-testid') + '"]';
            actions.push({
                type: 'click_city_card',
                selector: sel,
                text: text.slice(0, 40),
                score: 80,
                rect: {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)}
            });
        }
    });

    // ── 2b. City search INPUT ─────────────────────────────────────────────────
    blockerEl.querySelectorAll('input[type=text], input[type=search], input:not([type])').forEach(inp => {
        const s = window.getComputedStyle(inp);
        if (s.display === 'none' || s.visibility === 'hidden') return;
        const r = inp.getBoundingClientRect();
        if (r.width < 50) return;
        const ph = (inp.placeholder || inp.getAttribute('aria-label') || '').toLowerCase();
        if (['city','location','search','where'].some(k => ph.includes(k))) {
            let sel = inp.tagName.toLowerCase();
            if (inp.id) sel = '#' + CSS.escape(inp.id);
            else if (inp.placeholder) sel = 'input[placeholder="' + inp.placeholder + '"]';
            actions.push({ type: 'search_input', selector: sel, placeholder: ph, score: 70,
                           rect: {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)} });
        }
    });

    // ── 2c. Generic dismiss buttons ───────────────────────────────────────────
    blockerEl.querySelectorAll('button, a, [role="button"]').forEach(btn => {
        const s = window.getComputedStyle(btn);
        if (s.display === 'none' || s.visibility === 'hidden') return;
        const r = btn.getBoundingClientRect();
        if (r.width < 20 || r.height < 10) return;
        const text = (btn.innerText || btn.getAttribute('aria-label') || '').toLowerCase().trim();
        let score = 0;
        if (DISMISS_KW.some(k => text.includes(k))) score += 50;
        if (text.length < 30) score += 10;
        if (score >= 40) {
            let sel = btn.tagName.toLowerCase();
            if (btn.id) sel = '#' + CSS.escape(btn.id);
            else if (btn.getAttribute('aria-label')) sel = '[aria-label="' + btn.getAttribute('aria-label') + '"]';
            actions.push({ type: 'click', selector: sel, text, score,
                           rect: {x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)} });
        }
    });

    actions.sort((a, b) => b.score - a.score);
    return JSON.stringify({ blockerFound: true, actions: actions.slice(0, 8) });
}
"""

# ── Pattern A: Launcher button JS ────────────────────────────────────────────
LAUNCHER_DETECT_JS = """
() => {
    const results = [];
    const CHAT_KW = ['chat','help','support','message','talk','tia','bot','assist','query','ask','mj','mjbot'];

    document.querySelectorAll('*').forEach(el => {
        try {
            const s = window.getComputedStyle(el);
            if (s.position !== 'fixed' && s.position !== 'sticky') return;
            if (s.display === 'none' || s.visibility === 'hidden') return;
            const rect = el.getBoundingClientRect();
            if (rect.width < 20 || rect.height < 20) return;

            const text  = (el.innerText || el.textContent || '').toLowerCase().trim().slice(0,80);
            const aria  = (el.getAttribute('aria-label') || '').toLowerCase();
            const cls   = (el.className || '').toString().toLowerCase();
            const id    = (el.id || '').toLowerCase();
            const title = (el.getAttribute('title') || '').toLowerCase();
            const allText = text + ' ' + aria + ' ' + cls + ' ' + id + ' ' + title;

            const isChatLike    = CHAT_KW.some(k => allText.includes(k));
            const isBottomCorner = rect.bottom > window.innerHeight * 0.7 &&
                                   (rect.right > window.innerWidth * 0.7 || rect.left < window.innerWidth * 0.3);
            let score = 0;
            if (isChatLike)     score += 40;
            if (isBottomCorner) score += 30;
            if (el.tagName === 'BUTTON' || el.getAttribute('role') === 'button') score += 15;
            if (el.querySelector('svg') || el.querySelector('img')) score += 10;

            // Boost score for known chat widget class names
            if (typeof el.className === 'string') {
                const clsL = el.className.toLowerCase();
                if (clsL.includes('mjbot') || clsL.includes('mjbotshow') ||
                    clsL.includes('mj-chat') || clsL.includes('fc-widget') ||
                    clsL.includes('intercom') || clsL.includes('tawk') ||
                    clsL.includes('crisp') || clsL.includes('chat-widget') ||
                    clsL.includes('chat-launcher') || clsL.includes('chat-icon')) score += 50;
            }

            if (score >= 25) {
                let sel = el.tagName.toLowerCase();
                if (el.id) sel = '#' + CSS.escape(el.id);
                else if (el.getAttribute('data-testid')) sel = '[data-testid="' + el.getAttribute('data-testid') + '"]';
                else if (el.getAttribute('aria-label')) sel = '[aria-label="' + el.getAttribute('aria-label') + '"]';
                else if (el.className && typeof el.className === 'string' && el.className.trim()) {
                    const cls1 = el.className.trim().split(' ')[0];
                    if (cls1.length > 2) sel = el.tagName.toLowerCase() + '.' + CSS.escape(cls1);
                }
                results.push({ score, selector: sel, tag: el.tagName,
                               text: text.slice(0,40), aria, id, cls: cls.slice(0,60),
                               rect: {x:Math.round(rect.x),y:Math.round(rect.y),
                                      w:Math.round(rect.width),h:Math.round(rect.height)} });
            }
        } catch(e) {}
    });
    results.sort((a,b) => b.score - a.score);
    return JSON.stringify(results.slice(0, 8));
}
"""

# ── Pattern C: SPA ready check JS ────────────────────────────────────────────
SPA_READY_JS = """
() => {
    const body = document.body;
    if (!body) return false;
    const text = body.innerText.split('\n').join(' ').trim();
    if (text.length < 100) return false;
    const hasContent = document.querySelectorAll('a,h1,h2,button,img').length > 5;
    return hasContent;
}
"""


# ── Pattern D: dismiss pre-load blocker ──────────────────────────────────────

async def dismiss_blocker(page: Page, preferred_city: str = "Mumbai") -> bool:
    """
    Detect and dismiss any pre-load blocker:
      - Image card city picker (PVR Cinemas style)
      - City search input
      - Cookie / consent banner
      - Age gate / newsletter popup
    Returns True if a blocker was found and handled.
    """
    for attempt in range(8):
        try:
            raw = await page.evaluate(BLOCKER_DETECT_JS, preferred_city)
            if not raw:
                await asyncio.sleep(1)
                continue

            data = json.loads(raw)
            if not data or not data.get("blockerFound"):
                return False

            actions = data.get("actions", [])
            if not actions:
                print(f"  ⏳ Blocker visible, waiting for actions... (attempt {attempt+1})")
                await asyncio.sleep(1.5)
                continue

            best = actions[0]
            print(f"  🚧 Blocker: {best['type']} | '{best.get('text','')[:40]}' | {best['selector']}")

            if best["type"] == "click_city_card":
                # Image card — click by coordinates (most reliable for overlaid text tiles)
                r = best["rect"]
                cx, cy = r["x"] + r["w"] // 2, r["y"] + r["h"] // 2
                print(f"  🏙️  Clicking city card '{best['text']}' at ({cx},{cy})")
                try:
                    await page.click(best["selector"], timeout=4000)
                except Exception:
                    await page.mouse.click(cx, cy)
                print(f"  ✅ City selected: {best['text']}")

            elif best["type"] == "search_input":
                # Type city into search box, wait for results, click match
                await page.click(best["selector"])
                await asyncio.sleep(0.4)
                await page.fill(best["selector"], "")
                await page.type(best["selector"], preferred_city, delay=60)
                await asyncio.sleep(1.8)   # wait for dropdown/results to appear

                # Try clicking from dropdown suggestions first
                picked = await page.evaluate("""(city) => {
                    const sels = [
                        '[class*="suggestion"]', '[class*="dropdown"] li',
                        '[class*="autocomplete"] li', '[role="option"]',
                        '[class*="result"] li', '[class*="city-list"] li',
                        '[class*="cityList"] li', 'ul li', 'li'
                    ];
                    const cl = city.toLowerCase();
                    for (const s of sels) {
                        for (const item of document.querySelectorAll(s)) {
                            const st = window.getComputedStyle(item);
                            if (st.display === 'none' || st.visibility === 'hidden') continue;
                            const t = (item.innerText || '').trim().toLowerCase();
                            if (t.length > 0 && t.length < 60 && t.includes(cl)) {
                                item.click();
                                return item.innerText.trim();
                            }
                        }
                    }
                    return null;
                }""", preferred_city)

                if picked:
                    print(f"  ✅ City from dropdown: {picked}")
                else:
                    # Fallback: look for city card/link anywhere on page by text
                    picked2 = await page.evaluate("""(city) => {
                        const cl = city.toLowerCase();
                        const all = document.querySelectorAll('a, span, div, p');
                        for (const el of all) {
                            const s = window.getComputedStyle(el);
                            if (s.display === 'none' || s.visibility === 'hidden') continue;
                            const r = el.getBoundingClientRect();
                            if (r.width < 30) continue;
                            const t = (el.innerText || '').trim().toLowerCase();
                            // Exact or starts-with match for city name
                            if (t === cl || t.startsWith(cl)) {
                                el.click();
                                return el.innerText.trim();
                            }
                        }
                        return null;
                    }""", preferred_city)
                    if picked2:
                        print(f"  ✅ City clicked by text: {picked2}")
                    else:
                        await page.keyboard.press("Enter")
                        print(f"  ⚠️  Pressed Enter, no dropdown match for: {preferred_city}")

            else:
                # Generic dismiss button
                try:
                    await page.click(best["selector"], timeout=4000)
                except Exception:
                    r = best["rect"]
                    await page.mouse.click(r["x"] + r["w"]//2, r["y"] + r["h"]//2)
                print(f"  ✅ Dismissed: '{best.get('text','')}'")

            await asyncio.sleep(2)
            return True

        except Exception as e:
            print(f"  ⚠️  Blocker attempt {attempt+1} error: {e}")
            await asyncio.sleep(1)

    return False


# ── iframe helpers ────────────────────────────────────────────────────────────

async def find_chat_frame(page: Page) -> Optional[Frame]:
    """Find chat iframe by URL pattern first, then by id/title/class attribute."""
    # Pass 1: match by frame URL
    for frame in page.frames:
        url = (frame.url or "").lower()
        if url and url not in ("about:blank", ""):
            for pattern in WIDGET_IFRAME_PATTERNS:
                if pattern in url:
                    print(f"  🖼️  Matched iframe by URL pattern '{pattern}': {url[:60]}")
                    return frame

    # Pass 2: match by iframe element attributes (id, title, class)
    # This catches iframes whose src is blank or a data: URL (e.g. Haptik)
    for frame in page.frames:
        try:
            el = await frame.frame_element()   # ← was missing await
            attrs = await _get_iframe_attrs(el)
            combined = " ".join(attrs).lower()
            for pattern in WIDGET_IFRAME_ATTRS:
                if pattern in combined:
                    print(f"  🖼️  Matched iframe by attr '{pattern}': {attrs}")
                    return frame
        except Exception:
            continue
    return None


async def _get_iframe_attrs(el) -> list:
    """Return [id, title, class] of an iframe element."""
    try:
        result = []
        for attr in ("id", "title", "class"):
            try:
                val = await el.get_attribute(attr) or ""
                result.append(val)
            except Exception:
                result.append("")
        return result
    except Exception:
        return []


async def find_any_input_frame(page: Page) -> Optional[Frame]:
    for frame in page.frames:
        url = (frame.url or "").lower()
        if not url or url in ("about:blank", "") or frame.url == page.url:
            continue
        try:
            has_input = await frame.evaluate("""() => {
                const els = document.querySelectorAll(
                    'textarea, input[type=text], [contenteditable=true], [role=textbox]'
                );
                return Array.from(els).some(el => {
                    const r = el.getBoundingClientRect();
                    return r.width > 30 && r.height > 10;
                });
            }""")
            if has_input:
                return frame
        except Exception:
            pass
    return None


# ── SPA wait ──────────────────────────────────────────────────────────────────

async def wait_for_spa(page: Page, timeout: int = 20) -> bool:
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        try:
            if await page.evaluate(SPA_READY_JS):
                return True
        except Exception:
            pass
        await asyncio.sleep(0.6)
    return False


# ── Launcher click ────────────────────────────────────────────────────────────

async def detect_and_click_launcher(page: Page, timeout: int = 10) -> bool:
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        try:
            raw = await page.evaluate(LAUNCHER_DETECT_JS)
            launchers = json.loads(raw)
            if launchers:
                best = launchers[0]
                print(f"  🔘 Launcher: {best['selector']} (score={best['score']}, '{best['text']}')")
                try:
                    await page.click(best["selector"], timeout=5000)
                except Exception:
                    r = best["rect"]
                    await page.mouse.click(r["x"] + r["w"]//2, r["y"] + r["h"]//2)
                await asyncio.sleep(2)
                return True
        except Exception:
            pass
        await asyncio.sleep(0.8)
    return False


# ── Main orchestrator ─────────────────────────────────────────────────────────

async def prepare_page_for_chat(
    page: Page,
    preferred_city: str = "Mumbai",
) -> tuple[Optional[Frame], str]:
    """
    Runs all four patterns in order and returns (active_frame, description).
    active_frame = None means use the main page.

    preferred_city: used when a city/location picker is detected.
                    Change to your preferred city e.g. "Delhi", "Bangalore"
    """
    print("\n  🔎 Checking page...")

    # ── Pattern D: dismiss any blocker FIRST ─────────────────────────────────
    print("  🚧 Checking for blockers (city picker / cookie banner / popup)...")
    blocked = await dismiss_blocker(page, preferred_city=preferred_city)
    if blocked:
        print("  ⏳ Waiting for page to settle after blocker dismiss...")
        await asyncio.sleep(2)

    # ── Pattern C: wait for SPA render ───────────────────────────────────────
    print("  ⏳ Waiting for SPA/JS render...", end="", flush=True)
    ready = await wait_for_spa(page, timeout=15)
    print(f" {'ready' if ready else 'timed out'}")

    # ── Check if chat iframe already present ─────────────────────────────────
    chat_frame = await find_chat_frame(page)
    if chat_frame:
        print(f"  🖼️  Chat iframe: {chat_frame.url[:70]}")
        return chat_frame, f"iframe:{chat_frame.url[:60]}"

    # ── Pattern A: find & click launcher ─────────────────────────────────────
    print("  🔍 Looking for chat launcher button...")
    clicked = await detect_and_click_launcher(page, timeout=8)

    if clicked:
        # Wait for chat iframe OR textarea to appear (up to 12s)
        print("  ⏳ Waiting for chat panel to open...")
        panel_ready = False
        for tick in range(24):
            # Check 1: did a known chat iframe appear?
            chat_frame = await find_chat_frame(page)
            if chat_frame:
                print(f"  ✅ Chat iframe appeared after launcher click: {chat_frame.url[:60]}")
                return chat_frame, f"iframe:{chat_frame.url[:60]}"

            # Check 2: did any frame get an iframe with chat attrs?
            for frame in page.frames:
                try:
                    el = await frame.frame_element()
                    fid    = (await el.get_attribute("id")    or "").lower()
                    ftitle = (await el.get_attribute("title") or "").lower()
                    fcls   = (await el.get_attribute("class") or "").lower()
                    combined = fid + " " + ftitle + " " + fcls
                    for pat in WIDGET_IFRAME_ATTRS:
                        if pat in combined:
                            print(f"  ✅ Chat iframe by attr '{pat}': id={fid} title={ftitle}")
                            panel_ready = True
                            return frame, f"iframe:{fid or ftitle}"
                except Exception:
                    pass

            # Check 3: textarea visible in main page DOM
            try:
                found = await page.evaluate("""() => {
                    const el = document.querySelector(
                        '#composerv2-text-area, [data-testid="composerTextArea"], textarea[placeholder*="Ask"]'
                    );
                    if (!el) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }""")
                if found:
                    print("  ✅ Textarea visible in main page")
                    panel_ready = True
                    break
            except Exception:
                pass

            if tick % 4 == 0:
                print(f"    still waiting... ({tick//2}s)")
            await asyncio.sleep(0.5)

        if not panel_ready:
            print("  ⚠️  Chat panel not detected after wait, proceeding anyway")

        chat_frame = await find_chat_frame(page)
        if chat_frame:
            print(f"  🖼️  Chat iframe appeared: {chat_frame.url[:70]}")
            return chat_frame, f"iframe:{chat_frame.url[:60]}"
        input_frame = await find_any_input_frame(page)
        if input_frame:
            print(f"  🖼️  Input frame: {input_frame.url[:70]}")
            return input_frame, f"iframe:{input_frame.url[:60]}"
        print("  ℹ️  No iframe — using main page")

    return None, "main_page"