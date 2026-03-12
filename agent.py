"""
agent.py — Universal Web Chatbot Agent v4
==========================================
Handles all real-world chatbot patterns:

  ✅ Standalone chatbot pages (ChatGPT, Gemini, Perplexity)
  ✅ Floating launcher widgets (Air India Express / Freshchat "Tia")
  ✅ Cross-origin <iframe> chat panels (Freshchat, Intercom, Zendesk, Tawk.to)
  ✅ Heavy React / Angular SPAs (PVR Cinemas)
  ✅ Quick-reply button flows (airline / cinema bots)

Detection order (always auto, no pre-mapped selectors):
  1. SPA wait         — wait for JS hydration
  2. Launcher detect  — find & click floating 💬 button
  3. iframe detect    — switch Playwright frame context if needed
  4. DOM scoring      — score every input candidate (free, ~80ms)
  5. GPT-4o fallback  — screenshot vision if DOM score < threshold

AI provider: OpenAI GPT-4o
Required:  export OPENAI_API_KEY=sk-...

Usage:
  python agent.py --url https://www.airindiaexpress.com/
  python agent.py --url https://www.pvrcinemas.com/
  python agent.py --url https://chat.openai.com
  python agent.py --url https://any-chatbot.com --headless
"""

import asyncio
import json
import time
import argparse
from pathlib import Path
from typing import Optional, Union

from playwright.async_api import async_playwright, Page, Frame, Browser, BrowserContext

from dom_detector import (DetectionResult, DOM_SCORING_SCRIPT,
                           RESPONSE_EXTRACTOR_SCRIPT, QUICK_REPLY_JS)
from widget_detector import prepare_page_for_chat
import ai_provider

SCREENSHOT_DIR = Path("screenshots")
SCREENSHOT_DIR.mkdir(exist_ok=True)

DOM_SCORE_THRESHOLD = 20

# Type alias — we operate on either the main Page or a child Frame
FrameOrPage = Union[Page, Frame]


# ── Detection ─────────────────────────────────────────────────────────────────

# Known exact selectors for common chat widgets — checked before scoring
# Haptik iframe ID — used for direct frame lookup
HAPTIK_IFRAME_ID = "haptik-xdk-main-view"

KNOWN_INPUT_SELECTORS = [
    # PVR Cinemas / Haptik — by ID (most reliable)
    ('#composerv2-text-area',            'textarea'),
    ('[data-testid="composerTextArea"]', 'textarea'),
    # Generic high-confidence patterns
    ('textarea[placeholder*="Ask"]',     'textarea'),
    ('textarea[placeholder*="ask"]',     'textarea'),
    ('textarea[placeholder*="message"]', 'textarea'),
    ('textarea[placeholder*="Message"]', 'textarea'),
    ('textarea[placeholder*="type"]',    'textarea'),
    ('textarea[placeholder*="Type"]',    'textarea'),
    ('textarea[placeholder*="chat"]',    'textarea'),
    ('[contenteditable="true"][role="textbox"]', 'contenteditable'),
    ('[data-testid*="omposer"]',         'textarea'),   # composerTextArea etc.
    ('[data-testid*="essage-input"]',    'textarea'),
    ('[data-testid*="chat-input"]',      'textarea'),
    ('[data-testid*="prompt-input"]',    'textarea'),
]

KNOWN_SEND_SELECTORS = [
    '[data-testid="composerSendButton"]',
    '[data-testid="send-button"]',
    '[data-testid="sendButton"]',
    '[aria-label="Send message"]',
    '[aria-label="Send"]',
    'button[type="submit"]',
]


async def detect_input(frame: FrameOrPage) -> DetectionResult:
    """
    Three-stage detection on whichever frame is active (main page or iframe).
    Stage 0: Known exact selectors (instant, free)
    Stage 1: DOM heuristic scoring
    Stage 2: GPT-4o vision fallback
    """
    print("  🔍 [Stage 0] Trying known exact selectors...")
    for sel, itype in KNOWN_INPUT_SELECTORS:
        try:
            visible = await frame.evaluate(f"""() => {{
                const el = document.querySelector('{sel}');
                if (!el) return false;
                const r = el.getBoundingClientRect();
                const s = window.getComputedStyle(el);
                // Accept if in DOM with any size (may still be animating in)
                return r.width > 0 && r.height > 0 && s.display !== 'none';
            }}""")
            if visible:
                # Find send button
                send_sel = None
                for ss in KNOWN_SEND_SELECTORS:
                    try:
                        found = await frame.evaluate(f"""() => {{
                            const el = document.querySelector('{ss}');
                            return el ? window.getComputedStyle(el).display !== 'none' : false;
                        }}""")
                        if found:
                            send_sel = ss
                            break
                    except Exception:
                        pass
                print(f"  ✅ [Stage 0] Exact match: {sel}")
                return DetectionResult(
                    input_selector=sel,
                    input_type=itype,
                    send_selector=send_sel,
                    send_via_enter=(send_sel is None),
                    response_container=None,
                    loading_indicator=None,
                    confidence=98,
                    method="exact_selector",
                    score=100,
                )
        except Exception:
            pass

    print("  🔍 [Stage 1] DOM heuristic scoring...")
    dom_result = {"inputs": [], "send": None}
    try:
        raw = await frame.evaluate(DOM_SCORING_SCRIPT)
        dom_result = json.loads(raw)
    except Exception as e:
        print(f"  ⚠️  DOM eval error: {e}")

    inputs = dom_result.get("inputs", [])
    send   = dom_result.get("send")
    best   = inputs[0] if inputs else None

    if best and best["score"] >= DOM_SCORE_THRESHOLD:
        itype = best.get("itype", "textarea")
        print(f"  ✅ [Stage 1] {best['selector']}  score={best['score']}")
        return DetectionResult(
            input_selector=best["selector"],
            input_type=itype,
            send_selector=send["selector"] if send else None,
            send_via_enter=(send is None),
            response_container=None,
            loading_indicator=None,
            confidence=min(95, best["score"]),
            method="dom_heuristic",
            score=best["score"],
        )

    # Stage 2: GPT-4o vision
    score_info = f"best={best['score']}" if best else "no candidates"
    print(f"  ⚠️  DOM score insufficient ({score_info}) → GPT-4o vision...")

    # Take screenshot — use page if frame is a Frame object
    ss_path = str(SCREENSHOT_DIR / "detect_vision.png")
    if hasattr(frame, "screenshot"):
        await frame.screenshot(path=ss_path)
    else:
        # Frame doesn't support .screenshot(); use parent page approach
        # Just pass the dom candidates to the AI without a meaningful screenshot
        pass

    dom_summary = json.dumps(inputs[:3], indent=2)
    result = ai_provider.ai_detect_input(ss_path, dom_summary)
    print(f"  ✅ [Stage 2] GPT-4o: {result['input_selector']}  confidence={result.get('confidence')}%")

    return DetectionResult(
        input_selector=result["input_selector"],
        input_type=result.get("input_type", "textarea"),
        send_selector=result.get("send_selector"),
        send_via_enter=result.get("send_via_enter", True),
        response_container=None,
        loading_indicator=None,
        confidence=result.get("confidence", 50),
        method="ai_vision",
    )


# ── Quick-reply handling ──────────────────────────────────────────────────────

async def get_quick_replies(frame: FrameOrPage) -> list[dict]:
    """Return visible quick-reply / suggestion chip buttons."""
    try:
        raw = await frame.evaluate(QUICK_REPLY_JS)
        return json.loads(raw)
    except Exception:
        return []


async def click_quick_reply(frame: FrameOrPage, selector: str) -> None:
    await frame.click(selector)
    await asyncio.sleep(0.4)


# ── Response extraction ───────────────────────────────────────────────────────

async def extract_response_dom(frame: FrameOrPage) -> Optional[str]:
    """Kept for compatibility — use _extract_new_response for accurate results."""
    try:
        raw = await frame.evaluate(RESPONSE_EXTRACTOR_SCRIPT)
        texts = json.loads(raw)
        if texts and len(texts[0].strip()) > 2:
            return texts[0].strip()
    except Exception:
        pass
    return None


async def wait_for_response(page: Page, timeout: int = 30,
                             frame: Optional[FrameOrPage] = None) -> None:
    """
    Wait until bot response has stabilised.
    Primary strategy: content length stops changing for 3 consecutive checks.
    Typing indicator is used only as an early-exit signal, not as a hard gate.
    """
    print("  ⏳ Waiting", end="", flush=True)
    target = frame if frame is not None else page
    await asyncio.sleep(1.2)   # initial pause — let bot start responding

    deadline  = time.time() + timeout
    last_len  = 0
    stable    = 0

    while time.time() < deadline:
        try:
            curr_len = await target.evaluate("() => document.body.innerText.length")
        except Exception:
            curr_len = last_len

        if curr_len != last_len:
            # Content is still changing — reset stable counter
            stable   = 0
            last_len = curr_len
            print(".", end="", flush=True)
        else:
            stable += 1
            print(".", end="", flush=True)
            # 3 stable checks (1.5s of no change) → bot is done
            if stable >= 3:
                break

        await asyncio.sleep(0.5)

    await asyncio.sleep(0.5)   # tiny extra settle
    print(" ✓")


# ── Main Agent ────────────────────────────────────────────────────────────────

class ChatbotAgent:
    def __init__(self, url: str, headless: bool = False):
        self.url        = url
        self.headless   = headless
        self.playwright = None
        self.browser: Optional[Browser]        = None
        self.context: Optional[BrowserContext] = None
        self.page:    Optional[Page]           = None
        # Active frame — either the main Page or a child Frame (for iframes)
        self.active_frame: Optional[FrameOrPage] = None
        self.detection: Optional[DetectionResult] = None
        self.msg_count  = 0
        self._prev_ss: Optional[str] = None

    async def start(self):
        print(f"\n🌐 Launching browser → {self.url}")
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(
            headless=self.headless,
            args=["--no-sandbox", "--disable-dev-shm-usage",
                  "--disable-blink-features=AutomationControlled"],
        )
        self.context = await self.browser.new_context(
            viewport={"width": 1280, "height": 900},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/121.0.0.0 Safari/537.36"
            ),
            ignore_https_errors=True,
            # Block geolocation popup — prevents "wants to know your location" dialog
            permissions=[],
            geolocation=None,
        )
        await self.context.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined})"
        )
        self.page = await self.context.new_page()

        # Navigate — use commit (fastest) then wait for SPA separately
        print("  ⏳ Loading page...")
        try:
            await self.page.goto(self.url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            print(f"  ⚠️  Navigation warning (proceeding): {e}")

        print("✅ Page navigation complete")

    async def prepare(self):
        """Run widget detection: SPA wait → launcher click → iframe switch."""
        print("\n🔧 Preparing chat interface...")
        # Direct Haptik iframe lookup by element ID (fastest path for PVR)
        haptik_frame = await self._find_frame_by_element_id(HAPTIK_IFRAME_ID)
        if haptik_frame:
            print(f"  🖼️  Haptik iframe found directly by id='{HAPTIK_IFRAME_ID}'")
            self.active_frame = haptik_frame
            print(f"  ✅ Active context: iframe:{HAPTIK_IFRAME_ID}")
            return

        frame, desc = await prepare_page_for_chat(self.page, preferred_city=PREFERRED_CITY)
        self.active_frame = frame if frame is not None else self.page
        print(f"  ✅ Active context: {desc}")

    async def detect(self):
        print("\n🔍 Detecting input field...")
        self.detection = await detect_input(self.active_frame)
        d = self.detection
        print(f"\n  ┌─ Detection ──────────────────────────────────────────")
        print(f"  │  Method     : {d.method}")
        print(f"  │  Input      : {d.input_selector}  [{d.input_type}]")
        print(f"  │  Send       : {d.send_selector or 'Enter key'}")
        print(f"  │  Confidence : {d.confidence}%")
        print(f"  └─────────────────────────────────────────────────────")

    async def _focus_and_type(self, message: str):
        sel   = self.detection.input_selector
        itype = self.detection.input_type
        frame = self.active_frame

        await frame.click(sel)
        await asyncio.sleep(0.2)

        if itype == "contenteditable":
            await frame.press(sel, "Control+a")
            await asyncio.sleep(0.1)
            await frame.type(sel, message, delay=15)
        else:
            await frame.fill(sel, "")
            await frame.type(sel, message, delay=15)

    async def send_message(self, message: str) -> str:
        self.msg_count += 1
        print(f"\n📤 You: {message[:100]}{'…' if len(message)>100 else ''}")

        # Show quick replies
        qrs = await get_quick_replies(self.active_frame)
        if qrs:
            print(f"  💬 Quick replies available: {[q['text'] for q in qrs[:5]]}")

        # ── Snapshot all existing bot messages BEFORE sending ─────────────────
        before_texts = set()
        try:
            raw = await self.active_frame.evaluate(RESPONSE_EXTRACTOR_SCRIPT)
            before_texts = set(json.loads(raw))
        except Exception:
            pass

        self._prev_ss = str(SCREENSHOT_DIR / f"before_{self.msg_count}.png")
        await self.page.screenshot(path=self._prev_ss)

        # ── Type and send ──────────────────────────────────────────────────────
        await self._focus_and_type(message)
        await asyncio.sleep(0.3)

        d = self.detection
        if d.send_selector:
            try:
                await self.active_frame.click(d.send_selector)
            except Exception:
                await self.active_frame.press(d.input_selector, "Enter")
        else:
            await self.active_frame.press(d.input_selector, "Enter")

        await wait_for_response(self.page, frame=self.active_frame)

        after_ss = str(SCREENSHOT_DIR / f"after_{self.msg_count}.png")
        await self.page.screenshot(path=after_ss)

        # ── Extract NEW bot response (not already seen before send) ───────────
        response = await self._extract_new_response(before_texts)
        return response

    async def _extract_new_response(self, before_texts: set) -> str:
        """Return only bot messages that appeared AFTER the last send."""
        # Poll up to 5s for a new bot message to appear
        for _ in range(10):
            try:
                raw = await self.active_frame.evaluate(RESPONSE_EXTRACTOR_SCRIPT)
                all_texts = json.loads(raw)
                new_texts = [t for t in all_texts if t not in before_texts
                             and t.strip()
                             and len(t.strip()) > 2]
                if new_texts:
                    return new_texts[0]
            except Exception:
                pass
            await asyncio.sleep(0.5)

        # Nothing new found — try full page text as last resort
        try:
            full = await self.active_frame.evaluate("""() => {
                const skip = new Set(['INPUT','TEXTAREA','BUTTON','SCRIPT','STYLE','NAV','HEADER']);
                const USER_MARKERS = ['user-message','userMessage','sent','self','outgoing','human'];
                const blocks = [];
                document.querySelectorAll('*').forEach(el => {
                    if (skip.has(el.tagName)) return;
                    const cls = (el.className||'').toString().toLowerCase();
                    if (USER_MARKERS.some(m => cls.includes(m))) return;
                    const children = el.querySelectorAll('*').length;
                    if (children > 5) return;  // skip containers, only leaf-ish nodes
                    const text = (el.innerText||'').trim();
                    if (text.length < 5) return;
                    const r = el.getBoundingClientRect();
                    if (r.width < 10) return;
                    blocks.push({ text, y: r.top });
                });
                blocks.sort((a,b) => b.y - a.y);
                const seen = new Set();
                const out = [];
                for (const b of blocks) {
                    if (!seen.has(b.text)) { seen.add(b.text); out.push(b.text); }
                    if (out.length >= 3) break;
                }
                return JSON.stringify(out);
            }""")
            candidates = json.loads(full)
            new_candidates = [t for t in candidates if t not in before_texts and len(t) > 2]
            if new_candidates:
                return new_candidates[0]
        except Exception:
            pass

        return "(no response detected)"

    async def click_reply_option(self, option_text: str) -> str:
        """Click a quick-reply chip by its visible text."""
        qrs = await get_quick_replies(self.active_frame)
        for qr in qrs:
            if option_text.lower() in qr["text"].lower():
                print(f"  🖱️  Clicking quick reply: '{qr['text']}'")
                await click_quick_reply(self.active_frame, qr["selector"])
                await wait_for_response(self.page, frame=self.active_frame)
                after_ss = str(SCREENSHOT_DIR / f"after_{self.msg_count}_qr.png")
                await self.page.screenshot(path=after_ss)
                return await extract_response_dom(self.active_frame) or "(see screenshot)"
        return f"Quick reply '{option_text}' not found. Available: {[q['text'] for q in qrs]}"

    async def _find_frame_by_element_id(self, iframe_id: str) -> Optional[FrameOrPage]:
        """
        Find a Playwright Frame whose <iframe> element matches by id/title/class.
        Waits up to 8s for the iframe to appear (it loads after launcher click).
        """
        for _ in range(16):   # poll up to 8s
            for frame in self.page.frames:
                try:
                    el = await frame.frame_element()
                    fid    = (await el.get_attribute("id")    or "").lower()
                    ftitle = (await el.get_attribute("title") or "").lower()
                    fcls   = (await el.get_attribute("class") or "").lower()
                    combined = fid + " " + ftitle + " " + fcls
                    if (iframe_id.lower() in combined
                            or "haptik" in combined
                            or "xdk-iframe" in combined):
                        print(f"  🖼️  Haptik iframe matched: id={fid} title={ftitle}")
                        return frame
                except Exception:
                    pass
            await asyncio.sleep(0.5)
        return None

    async def close(self):
        if self.context:  await self.context.close()
        if self.browser:  await self.browser.close()
        if self.playwright: await self.playwright.stop()
        print("\n🔒 Session closed.")

    async def run_interactive(self):
        await self.start()
        await self.prepare()
        await self.detect()

        print(f"\n{'═'*60}")
        print("  💬  CHATBOT AGENT v4  —  GPT-4o vision")
        print(f"{'═'*60}")
        print("  Commands:")
        print("    reset           → re-run full detection")
        print("    quickreplies    → show available quick-reply buttons")
        print("    click <text>    → click a quick-reply button")
        print("    screenshot      → save current page")
        print("    end of message  → close session")
        print(f"{'═'*60}\n")

        while True:
            try:
                user_input = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                break

            if not user_input:
                continue

            lower = user_input.lower()

            if lower in ("exit", "quit", "end of message", "bye"):
                break
            elif lower == "screenshot":
                p = str(SCREENSHOT_DIR / f"manual_{int(time.time())}.png")
                await self.page.screenshot(path=p)
                print(f"  📸 Saved: {p}")
            elif lower == "reset":
                await self.prepare()
                await self.detect()
            elif lower == "quickreplies":
                qrs = await get_quick_replies(self.active_frame)
                if qrs:
                    print(f"  Available: {[q['text'] for q in qrs]}")
                else:
                    print("  No quick replies visible right now.")
            elif lower.startswith("click "):
                option = user_input[6:].strip()
                try:
                    resp = await self.click_reply_option(option)
                    print(f"\n🤖 Bot: {resp}\n")
                except Exception as e:
                    print(f"  ❌ {e}")
            else:
                try:
                    response = await self.send_message(user_input)
                    print(f"\n🤖 Bot: {response}\n")
                except Exception as e:
                    print(f"\n❌ Error: {e}")
                    print("   Tip: type 'reset' to re-run detection\n")

        await self.close()


async def run_batch(agent: "ChatbotAgent", messages: list[str]) -> list[dict]:
    """
    Send a list of messages one by one in the same session.
    Returns a list of {index, message, response, status, time} dicts.
    Also saves results to results.json.
    """
    import json
    from datetime import datetime
    from pathlib import Path

    results = []

    print(f"\n{'═'*60}")
    print(f"  📋 BATCH MODE — {len(messages)} messages to send")
    print(f"{'═'*60}\n")

    for i, message in enumerate(messages, 1):
        print(f"\n── [{i}/{len(messages)}] ───────────────────────────────────────")
        try:
            response = await agent.send_message(message)
            print(f"\n  🤖 Response: {response}\n")
            results.append({
                "index":    i,
                "message":  message,
                "response": response,
                "status":   "ok",
                "time":     datetime.now().isoformat(),
            })
        except Exception as e:
            print(f"\n  ❌ Error: {e}\n")
            results.append({
                "index":    i,
                "message":  message,
                "response": None,
                "status":   f"error: {e}",
                "time":     datetime.now().isoformat(),
            })

        # Small pause between messages
        if i < len(messages):
            await asyncio.sleep(1.5)

    # Save to results.json
    out = Path("results.json")
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\n{'═'*60}")
    print(f"  ✅ Done — {len(results)} messages sent")
    print(f"  💾 Results saved to: {out.resolve()}")
    print(f"{'═'*60}\n")

    # Summary
    for r in results:
        icon = "✅" if r["status"] == "ok" else "❌"
        msg  = r["message"][:45] + "…" if len(r["message"]) > 45 else r["message"]
        resp = (r["response"] or r["status"])[:65]
        print(f"  {icon} [{r['index']}] {msg}")
        print(f"        → {resp}\n")

    return results


# ════════════════════════════════════════════════════════════════
#  CONFIGURE YOUR MESSAGES HERE
#  — Edit URL and MESSAGES, then run:  python agent.py
# ════════════════════════════════════════════════════════════════

URL = "https://www.airindiaexpress.com/"        # ← change to your chatbot URL

MESSAGES = [
    "Hi, what can you help me with?",
    "I want to check my booking status",
    "My PNR is ABC123",
]

HEADLESS = False   # False = see the browser,  True = run silently

# For sites with a city/location picker on load (e.g. PVR Cinemas)
# Agent auto-detects and selects this city before looking for chat
PREFERRED_CITY = "Mumbai"   # ← change to your city

# ════════════════════════════════════════════════════════════════


async def main():
    agent = ChatbotAgent(url=URL, headless=HEADLESS)
    try:
        await agent.start()
        await agent.prepare()
        await agent.detect()
        await run_batch(agent, MESSAGES)
    finally:
        await agent.close()


if __name__ == "__main__":
    asyncio.run(main())