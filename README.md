# 🤖 Universal Web Chatbot Agent v4

Works with floating widgets, iframes, and heavy SPAs —
specifically built for **Air India Express (Tia / Freshchat)**
and **PVR Cinemas (Tawk.to / custom widget)**.

---

## What's new in v4

### Three new patterns handled

**Pattern A — Floating launcher button** (Air India Express)
```
Page loads → 💬 button visible bottom-right (position:fixed)
                   ↓  agent clicks it
              chat panel slides open
                   ↓
              detect input inside panel
```

**Pattern B — Cross-origin iframe** (Freshchat, Intercom, Zendesk, Tawk.to)
```
Chat panel is an <iframe src="*.freshchat.com">
                   ↓
Playwright switches frame context into the iframe
                   ↓
DOM scoring runs INSIDE the iframe
```

**Pattern C — SPA delayed render** (PVR Cinemas, React/Angular apps)
```
page.goto() returns → DOM is empty React shell
                   ↓  poll until innerText.length > 100 AND >5 elements
              real content appears
                   ↓
proceed with launcher / input detection
```

### Quick-reply button support
Airline/cinema bots often show buttons instead of free-text input first.
The agent detects and exposes them:
```
You: quickreplies
→ Available: ['Track booking', 'Cancel flight', 'Baggage info']

You: click Track booking
→ Bot: Please enter your PNR number...
```

---

## Setup

```bash
pip install -r requirements.txt
python -m playwright install chromium

export OPENAI_API_KEY=sk-...
```

---

## Usage

```bash
# Air India Express — Tia chatbot
python agent.py --url https://www.airindiaexpress.com/

# PVR Cinemas — support widget  
python agent.py --url https://www.pvrcinemas.com/

# Any other chatbot
python agent.py --url https://chat.openai.com
python agent.py --url https://perplexity.ai --headless
```

> **Tip:** Use visible browser (no `--headless`) for sites that require login
> or have bot-detection on first load.

### Session commands

| Command | Effect |
|---|---|
| any text | send message to chatbot |
| `quickreplies` | list visible quick-reply buttons |
| `click <text>` | click a quick-reply chip |
| `reset` | re-run full SPA wait + launcher + detection |
| `screenshot` | save `screenshots/manual_<ts>.png` |
| `end of message` / `exit` / `quit` | close session |

---

## Files

```
agent.py           — Main agent + orchestration
widget_detector.py — SPA wait, launcher click, iframe switching
dom_detector.py    — DOM scoring JS, quick-reply detector
ai_provider.py     — OpenAI GPT-4o vision (fallback only)
requirements.txt
screenshots/       — Auto-saved before/after each message
```

---

## Detection flow (complete)

```
URL given
  │
  ├─ 1. SPA wait         poll until JS-rendered content appears (up to 15s)
  │
  ├─ 2. Launcher scan    find fixed/sticky 💬 buttons → click if found
  │
  ├─ 3. iframe check     did a chat iframe appear? → switch frame context
  │
  ├─ 4. DOM scoring      score every input in active frame (~80ms, free)
  │        score ≥ 28 → use it ✓
  │        score < 28 ↓
  │
  └─ 5. GPT-4o vision    screenshot analysis (~3s, API call)
```
