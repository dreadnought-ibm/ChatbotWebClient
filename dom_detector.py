"""
dom_detector.py — DOM heuristic chat input detector
=====================================================
Works on both the main page frame AND inside iframes.
No pre-mapped fingerprints — always detects fresh from live DOM.

Stages:
  1. DOM heuristic scoring  (~80ms, free, works 90%+ of cases)
  2. GPT-4o vision fallback (~3s, only if DOM score < threshold)
"""

from dataclasses import dataclass
from typing import Optional


@dataclass
class DetectionResult:
    input_selector: str
    input_type: str            # textarea | contenteditable | input
    send_selector: Optional[str]
    send_via_enter: bool
    response_container: Optional[str]
    loading_indicator: Optional[str]
    confidence: int
    method: str                # dom_heuristic | ai_vision
    score: int = 0


# ── DOM scoring JS (injected into the active frame) ──────────────────────────

DOM_SCORING_SCRIPT = """
() => {
    const CHAT_KW = ['message','ask','chat','type','say','talk','query','prompt','reply','write','anything'];
    const results = [];
    const candidates = new Set();

    document.querySelectorAll('textarea, input[type="text"], input:not([type])').forEach(e => candidates.add(e));
    document.querySelectorAll('[contenteditable="true"], [contenteditable=""]').forEach(e => candidates.add(e));
    document.querySelectorAll('[role="textbox"],[role="searchbox"],[role="combobox"]').forEach(e => candidates.add(e));
    // Wider data-testid net — catches composerTextArea, inputField etc.
    document.querySelectorAll('[data-testid*="input"],[data-testid*="message"],[data-testid*="prompt"],[data-testid*="composer"],[data-testid*="Composer"],[data-testid*="textarea"],[data-testid*="TextArea"]').forEach(e => candidates.add(e));
    // Direct fallback — always include ALL textareas
    document.querySelectorAll('textarea').forEach(e => candidates.add(e));

    for (const el of candidates) {
        const rect  = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        if (rect.width < 60 || rect.height < 16) continue;
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') continue;

        let score = 0;

        // Placeholder text — strongest signal
        const ph = (el.placeholder || el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || '').toLowerCase();
        if (CHAT_KW.some(w => ph.includes(w))) score += 45;
        else if (ph.length > 0) score += 8;

        // aria-label
        const aria = (el.getAttribute('aria-label') || '').toLowerCase();
        if (CHAT_KW.some(w => aria.includes(w))) score += 38;

        // data-testid
        const tid = (el.getAttribute('data-testid') || '').toLowerCase();
        if (['input','message','prompt','chat','query','compose','Compose','composer','Composer','textarea','TextArea','text-area'].some(w => tid.includes(w))) score += 48;

        // Element type
        if (el.tagName === 'TEXTAREA')       score += 28;
        else if (el.contentEditable==='true') score += 22;
        else if (el.getAttribute('role')==='textbox') score += 18;

        // id / name
        const idn = ((el.id||'') + ' ' + (el.name||'')).toLowerCase();
        if (CHAT_KW.some(w => idn.includes(w))) score += 22;
        if (idn.includes('prompt') || idn.includes('query')) score += 18;

        // Vertical position (chat inputs live near bottom)
        const yRatio = rect.bottom / (document.documentElement.clientHeight || window.innerHeight || 600);
        if (yRatio > 0.65) score += 22;
        else if (yRatio > 0.45) score += 10;

        // Width (chat inputs are wide)
        if (rect.width / (document.documentElement.clientWidth || window.innerWidth || 400) > 0.4) score += 12;

        // Penalise search boxes
        const idLow  = (el.id || '').toLowerCase();
        const namLow = (el.getAttribute('name') || '').toLowerCase();
        if (idLow.includes('search') || namLow.includes('search') || el.type === 'search') score -= 35;

        // Class hints (weak)
        const cls = (el.className || '').toString().toLowerCase();
        if (['chat','message','prompt','input','compose'].some(w => cls.includes(w))) score += 8;

        // Build stable selector
        let selector = el.tagName.toLowerCase();
        if (el.id) selector = '#' + CSS.escape(el.id);
        else if (el.getAttribute('data-testid')) selector = '[data-testid="' + el.getAttribute('data-testid') + '"]';
        else if (el.getAttribute('aria-label'))  selector = '[aria-label="' + el.getAttribute('aria-label') + '"]';
        else if (el.placeholder)                 selector = el.tagName.toLowerCase() + '[placeholder="' + el.placeholder + '"]';
        else if (el.getAttribute('data-placeholder')) selector = el.tagName.toLowerCase() + '[data-placeholder="' + el.getAttribute('data-placeholder') + '"]';
        else if (el.contentEditable === 'true') {
            const role = el.getAttribute('role');
            selector = role ? 'div[contenteditable="true"][role="' + role + '"]' : 'div[contenteditable="true"]';
        }

        const itype = el.tagName === 'TEXTAREA' ? 'textarea'
                    : el.contentEditable === 'true' ? 'contenteditable'
                    : 'input';

        results.push({ score, selector, tag: el.tagName, itype, ph, aria, tid, id: el.id,
                       rect:{x:Math.round(rect.x),y:Math.round(rect.y),w:Math.round(rect.width),h:Math.round(rect.height)} });
    }

    // ── Send button ──────────────────────────────────────────────────────────
    const sendCandidates = [];
    document.querySelectorAll('button,[role="button"],input[type="submit"]').forEach(btn => {
        const r = btn.getBoundingClientRect();
        const s = window.getComputedStyle(btn);
        if (r.width < 10 || r.height < 10) return;
        if (s.display === 'none' || s.visibility === 'hidden') return;

        let bs = 0;
        const bAria = (btn.getAttribute('aria-label')||'').toLowerCase();
        const bTid  = (btn.getAttribute('data-testid')||'').toLowerCase();
        const bCls  = (btn.className||'').toString().toLowerCase();
        const bText = (btn.innerText||'').toLowerCase().trim();
        const bType = (btn.type||'').toLowerCase();

        if (bType==='submit')           bs += 18;
        if (bAria.includes('send'))     bs += 55;
        if (bAria.includes('submit'))   bs += 42;
        if (bTid.includes('send'))      bs += 55;
        if (bTid.includes('submit'))    bs += 42;
        if (bCls.includes('send'))      bs += 30;
        if (bText==='send')             bs += 45;
        if (bText==='submit')           bs += 35;
        if (btn.querySelector('svg'))   bs += 8;
        if (r.bottom > (window.innerHeight||600)*0.5 && r.right > (window.innerWidth||400)*0.5) bs += 10;
        if (bs < 18) return;

        let bSel = btn.tagName.toLowerCase();
        if (btn.getAttribute('data-testid')) bSel = '[data-testid="' + btn.getAttribute('data-testid') + '"]';
        else if (btn.getAttribute('aria-label')) bSel = '[aria-label="' + btn.getAttribute('aria-label') + '"]';
        else if (btn.id) bSel = '#' + CSS.escape(btn.id);
        else if (bType==='submit') bSel = 'button[type="submit"]';

        sendCandidates.push({ score: bs, selector: bSel, text: bText, aria: bAria });
    });

    sendCandidates.sort((a,b) => b.score - a.score);
    results.sort((a,b) => b.score - a.score);
    return JSON.stringify({ inputs: results.slice(0,5), send: sendCandidates[0]||null });
}
"""


# ── Response text extractor (injected into the active frame) ─────────────────

RESPONSE_EXTRACTOR_SCRIPT = """
() => {
    // ── Haptik-specific: bot messages have different class from user messages ──
    // Bot messages: [class*="bot"], [class*="agent"], [class*="received"]
    // User messages: [class*="user"], [class*="sent"], [class*="self"]
    // Try Haptik pattern first
    const BOT_SELS = [
        // Haptik
        '[class*="bot-message"]','[class*="botMessage"]',
        '[class*="agent-message"]','[class*="agentMessage"]',
        '[class*="received"]','[class*="incoming"]',
        // Generic
        '[data-message-author-role="assistant"]',
        '[data-testid*="bot"]','[data-testid*="agent"]','[data-testid*="response"]',
        '[class*="assistant"]','[class*="response"]','[class*="answer"]',
        '[class*="fc-message"]','[class*="tawk-text"]',
    ];
    const USER_MARKERS = [
        'user-message','userMessage','user_message',
        'sent','self','outgoing','human',
    ];

    const SKIP = new Set(['INPUT','TEXTAREA','BUTTON','NAV','HEADER','ASIDE','SCRIPT','STYLE']);
    const seen = new Set();
    const blocks = [];

    // First pass: explicit bot selectors
    BOT_SELS.forEach(sel => {
        try {
            document.querySelectorAll(sel).forEach(el => {
                if (SKIP.has(el.tagName)) return;
                const text = (el.innerText||'').trim();
                if (text.length < 3 || seen.has(text)) return;
                // Skip if element or ancestor has user-message class
                const allCls = el.className + ' ' + (el.closest('[class]')||{className:''}).className;
                if (USER_MARKERS.some(m => allCls.toLowerCase().includes(m))) return;
                seen.add(text);
                const r = el.getBoundingClientRect();
                blocks.push({ text: text.substring(0,3000), y: r.top });
            });
        } catch(e) {}
    });

    // Second pass: any message container, but filter out user messages by class
    if (blocks.length === 0) {
        document.querySelectorAll('[class*="message"],[class*="bubble"],[class*="chat-item"]')
        .forEach(el => {
            if (SKIP.has(el.tagName)) return;
            const cls = (el.className||'').toLowerCase();
            if (USER_MARKERS.some(m => cls.includes(m))) return;
            const text = (el.innerText||'').trim();
            if (text.length < 3 || seen.has(text)) return;
            seen.add(text);
            const r = el.getBoundingClientRect();
            blocks.push({ text: text.substring(0,3000), y: r.top });
        });
    }

    // Return most recent bot message (highest y = lowest on screen = most recent)
    blocks.sort((a,b) => b.y - a.y);
    return JSON.stringify(blocks.slice(0,3).map(b => b.text));
}
"""

# ── Quick-reply button detector ───────────────────────────────────────────────
QUICK_REPLY_JS = """
() => {
    const results = [];
    // Common quick-reply / suggestion chip patterns
    const sels = [
        '[class*="quick-reply"]','[class*="quickreply"]','[class*="suggestion"]',
        '[class*="chip"]','[class*="option"]','[class*="reply-btn"]',
        '[data-testid*="quick"]','[data-testid*="suggestion"]',
        '[role="option"]',
    ];
    sels.forEach(sel => {
        document.querySelectorAll(sel).forEach(el => {
            const rect = el.getBoundingClientRect();
            if (rect.width < 20 || rect.height < 10) return;
            const s = window.getComputedStyle(el);
            if (s.display==='none' || s.visibility==='hidden') return;
            const text = (el.innerText||'').trim();
            if (text.length < 1 || text.length > 80) return;
            let selector = el.tagName.toLowerCase();
            if (el.id) selector = '#' + CSS.escape(el.id);
            else if (el.getAttribute('data-testid')) selector = '[data-testid="' + el.getAttribute('data-testid') + '"]';
            results.push({ selector, text, rect: {x:Math.round(rect.x),y:Math.round(rect.y)} });
        });
    });
    return JSON.stringify(results.slice(0,10));
}
"""