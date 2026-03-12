"""
ai_provider.py — OpenAI GPT-4o vision
"""
import os, base64, json, re
from typing import Optional
import openai


##Replcae with env variables
##AZURE_OPENAI_API_KEY=""
##AZURE_OPENAI_ENDPOINT=""
##AZURE_OPENAI_DEPLOYMENT=""          
##AZURE_OPENAI_API_VERSION=""

def get_client():
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise EnvironmentError("OPENAI_API_KEY not set.\n  export OPENAI_API_KEY=sk-...")
    return openai.AzureOpenAI()

def _enc(path):
    with open(path, "rb") as f:
        return base64.standard_b64encode(f.read()).decode()

def _img(path):
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_enc(path)}"}}

def _ask(content, max_tokens=800):
    r = get_client().chat.completions.create(
        model="gpt-4o", max_tokens=max_tokens,
        messages=[{"role": "user", "content": content}])
    return r.choices[0].message.content.strip()

def _parse_json(text):
    # Strip markdown code fences if present
    lines = text.strip().splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return json.loads("\n".join(lines))

def ai_detect_input(screenshot_path: str, dom_candidates: str) -> dict:
    prompt = (
        "Analyze this web chatbot screenshot.\n\n"
        f"DOM candidates:\n{dom_candidates}\n\n"
        "Return ONLY JSON (no markdown):\n"
        '{"input_selector":"...","input_type":"textarea|contenteditable|input",'
        '"send_selector":null,"send_via_enter":true,"confidence":0-100,"reasoning":"..."}'
    )
    return _parse_json(_ask([_img(screenshot_path), {"type": "text", "text": prompt}], 400))

def ai_extract_response(
    screenshot_path: str,
    dom_texts: list,
    prev_screenshot: Optional[str] = None,
) -> str:
    texts = "\n---\n".join(dom_texts) if dom_texts else "(none)"
    if prev_screenshot:
        content = [
            _img(screenshot_path), _img(prev_screenshot),
            {"type": "text", "text": (
                "Image 1 = CURRENT (after response). Image 2 = BEFORE sending.\n"
                f"DOM text:\n{texts}\n\n"
                "Extract ONLY the NEW chatbot reply. Return just the text."
            )}
        ]
    else:
        content = [
            _img(screenshot_path),
            {"type": "text", "text": (
                f"Web chatbot page. DOM text:\n{texts}\n\n"
                "Extract the most recent chatbot reply. Return just the text."
            )}
        ]
    return _ask(content, 2000)
