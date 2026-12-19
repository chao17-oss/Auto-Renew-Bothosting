#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os, random, re, shutil, subprocess, sys, time, requests
from datetime import date
from seleniumbase import SB

EMAIL = os.environ.get("EMAIL") or ""
PASSWORD = os.environ.get("PASSWORD") or ""
TG_CHAT_ID = os.environ.get("TG_CHAT_ID") or ""
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN") or ""
BASE_URL = "https://bot-hosting.net"

if not (EMAIL and PASSWORD):
    print("未配置 EMAIL 和 PASSWORD，脚本终止。")
    sys.exit(1)

MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}
COOLDOWN_PATTERNS = [
    r"Renewal cooldown:\s*(\d{1,2}:\d{2}:\d{2})",
    r"renew again in\s*(\d{1,2}:\d{2}:\d{2})",
    r"(\d{1,2}:\d{2}:\d{2})\s*后可再次续期",
    r"冷却[^0-9]*(\d{1,2}:\d{2}:\d{2})",
]

def send_telegram_message(message):
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("Telegram 未配置，跳过通知")
        return
    try:
        requests.post(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
                      json={"chat_id": TG_CHAT_ID, "text": message}, timeout=10)
        print("Telegram 通知已发送")
    except Exception as e:
        print(f"Telegram 发送失败: {e}")

def notify(status, expiry="", error=""):
    now = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 8 * 3600))
    lines = ["Bot-hosting 续期通知", status]
    if expiry:
        lines.append(f"到期时间: {expiry}")
    if error:
        lines.append(f"错误信息: {error}")
    lines.append(f"时间: {now}")
    send_telegram_message("\n".join(lines))

def js(sb, script, default=None):
    try:
        return sb.execute_script(script)
    except Exception:
        return default

def save_debug(sb):
    try:
        sb.save_screenshot("debug.png")
        print("已保存失败截图 debug.png")
    except Exception:
        pass

def parse_date(text):
    if not text:
        return None
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", text)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{4})", text)
    if m:
        return date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
    m = re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2}),?\s+(\d{4})", text)
    if m:
        return date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)))
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if m:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    return None

def body_text(sb):
    return js(sb, "return document.body ? document.body.innerText : ''", "") or ""

def extract_expiry(sb):
    metas = js(sb, "return [...document.querySelectorAll('[class*=\"st-meta\"]')].map(e=>e.innerText||'')", []) or []
    for t in metas:
        d = parse_date(t)
        if d:
            return d
    return parse_date(body_text(sb))

def extract_cooldown(text):
    for pat in COOLDOWN_PATTERNS:
        m = re.search(pat, text or "", re.I)
        if m:
            return m.group(1)
    return None

def turnstile_tokens(sb):
    vals = js(sb, "return [...document.querySelectorAll('input[name=\"cf-turnstile-response\"]')].map(e=>e.value||'')", []) or []
    return {v for v in vals if v and len(v) > 10}

def solve_turnstile(sb, previous_tokens=None, timeout=90):
    previous_tokens = previous_tokens or set()
    if turnstile_tokens(sb) - previous_tokens:
        print("人机验证已通过（新 token）")
        return True
    print("等待人机验证...")
    start = time.time()
    while time.time() - start < timeout:
        if turnstile_tokens(sb) - previous_tokens:
            print("人机验证通过（新 token）")
            return True
        try:
            click_turnstile(sb)
        except Exception:
            pass
        time.sleep(3)
    print("人机验证超时，未获得新 token")
    return False

def modal_button_state(sb):
    return js(sb, """const dlg=document.querySelector('div[role="dialog"]');
        const root=dlg||document;
        const btns=[...root.querySelectorAll('button')];
        const b=btns.find(x=>/renew|续期/i.test(x.innerText||''))||root.querySelector('button.btn-primary');
        if(!b) return null;
        return {text:(b.innerText||'').trim(),
                disabled:!!b.disabled||b.getAttribute('aria-disabled')==='true'||b.classList.contains('disabled')};""")

def click_modal_button(sb):
    state = modal_button_state(sb)
    print(f"弹窗续期按钮状态: {state}")
    if not state or state.get("disabled"):
        return False
    try:
        sb.click('div[role="dialog"] button.btn-primary', timeout=8)
        print("已真实点击弹窗续期按钮")
        return True
    except Exception as e:
        print(f"真实点击失败，改用 JS 点击: {type(e).__name__}")
    ok = js(sb, """const dlg=document.querySelector('div[role="dialog"]');
        const root=dlg||document;
        const btns=[...root.querySelectorAll('button')];
        const b=btns.find(x=>/renew|续期/i.test(x.innerText||''))||root.querySelector('button.btn-primary');
        if(!b||b.disabled) return false; b.click(); return true;""", False)
    print(f"JS 点击结果: {ok}")
    return bool(ok)

def log_relevant_lines(sb):
    keys = ("renew", "续期", "cooldown", "冷却", "error", "失败", "成功", "到期", "expir", "login", "登录")
    for line in body_text(sb).splitlines():
        line = line.strip()
        if line and any(k in line.lower() for k in keys):
            print(f"页面提示: {line[:200]}")

def find_outer_button(sb):
    selectors = [
        'button:contains("Renew free plan")',
        'button:contains("续期免费套餐")',
        'button:contains("Renew")',
        'button:contains("续期")',
    ]
    for sel in selectors:
        try:
            if sb.is_element_visible(sel):
                text = sb.get_text(sel).strip()
                print(f"找到外层按钮 [{sel}]: {text!r}")
                return sel, text
        except Exception:
            continue
    return None, ""

def login(sb):
    sb.uc_open_with_reconnect(f"{BASE_URL}/login", reconnect_time=4)
    sb.wait_for_ready_state_complete(timeout=30)
    time.sleep(5)
    if not sb.is_element_visible('input[type="password"]'):
        print("点击 Continue with email 进入邮箱登录表单...")
        sb.click('button[type="submit"]', timeout=10)
        time.sleep(5)
    sb.wait_for_element_visible('input[type="password"]', timeout=30)
    print("填写登录表单...")
    sb.input('input[type="email"]', EMAIL)
    time.sleep(1); sb.input('input[type="password"]', PASSWORD); time.sleep(3)
    prev = turnstile_tokens(sb)
    sb.execute_script('window.scrollTo(0, document.body.scrollHeight)'); time.sleep(2); wait_turnstile_present(sb, timeout=30); print('验证组件诊断:', diagnose_turnstile(sb)); solved = handle_turnstile(sb) and bool(turnstile_token(sb)); solved = solved or solve_turnstile(sb, set()); print('人机验证确认通过:' if solved else '人机验证未确认通过，仍尝试提交登录')
    if False:
        return False
    time.sleep(1)
    sb.click('button[type="submit"]', timeout=10)
    print("已提交登录，等待跳转...")
    time.sleep(10)
    if "/login" in sb.get_current_url():
        print("登录失败：仍停留在登录页")
        log_relevant_lines(sb)
        return False
    print("登录成功")
    return True

def main():
    print("启动浏览器...")
    sb_kwargs = {"uc": True, "headless": False, "locale_code": "en-US", "chromium_arg": "--disable-blink-features=AutomationControlled,--window-size=1365,900,--lang=en-US"}
    if str(os.environ.get("IS_PROXY")).lower() == "true":
        sb_kwargs["proxy"] = os.environ.get("PROXY_SERVER") or "127.0.0.1:1080"
    print("代理挂载:", "proxy" in sb_kwargs)
    with SB(**sb_kwargs) as sb:
        try:
            if not login(sb):
                save_debug(sb)
                notify("续期失败：登录失败")
                return 1
            original_expiry = None
            for attempt in (1, 2):
                print(f"--- 第 {attempt} 次尝试 ---")
                sb.open(f"{BASE_URL}/dash/billings")
                sb.wait_for_ready_state_complete(timeout=30)
                time.sleep(5)
                expiry = extract_expiry(sb)
                if original_expiry is None:
                    original_expiry = expiry
                print(f"当前到期日: {expiry}（原始: {original_expiry}）")
                if original_expiry and expiry and expiry > original_expiry:
                    print(f"续期成功：{original_expiry} -> {expiry}")
                    notify("续期成功", expiry=str(expiry))
                    return 0
                text = body_text(sb)
                cooldown = extract_cooldown(text)
                if cooldown:
                    if attempt == 1:
                        print(f"冷却中，剩余 {cooldown}，无需续期")
                        notify("冷却中，无需续期", expiry=str(expiry or ""))
                        return 0
                    print(f"点击后出现冷却 {cooldown} 但到期日未延长，判定失败")
                    break
                sel, btn_text = find_outer_button(sb)
                if not sel:
                    print("未找到续期按钮且无冷却信息，状态未知，判定失败")
                    log_relevant_lines(sb)
                    break
                if extract_cooldown(btn_text):
                    print(f"按钮显示冷却: {btn_text}")
                    notify("冷却中，无需续期", expiry=str(expiry or ""))
                    return 0
                prev_tokens = turnstile_tokens(sb)
                try:
                    sb.click(sel, timeout=10)
                except Exception as e:
                    print(f"外层按钮点击失败: {type(e).__name__}")
                    continue
                print("已点击外层续期按钮，等待弹窗...")
                try:
                    sb.wait_for_element_visible('div[role="dialog"]', timeout=15)
                except Exception:
                    print("弹窗未出现")
                    log_relevant_lines(sb)
                    continue
                time.sleep(5)
                if not solve_turnstile(sb, prev_tokens):
                    print("弹窗人机验证未通过")
                    log_relevant_lines(sb)
                    continue
                clicked = False
                for i in range(12):
                    state = modal_button_state(sb)
                    print(f"等待弹窗按钮启用 {i + 1}/12: {state}")
                    if state and not state.get("disabled"):
                        clicked = click_modal_button(sb)
                        break
                    time.sleep(5)
                if not clicked:
                    print("弹窗续期按钮未能点击（未启用或点击失败）")
                    log_relevant_lines(sb)
                    continue
                for i in range(6):
                    time.sleep(5)
                    new_expiry = extract_expiry(sb)
                    print(f"点击后复查 {i + 1}/6，到期日: {new_expiry}")
                    if original_expiry and new_expiry and new_expiry > original_expiry:
                        print(f"续期成功：{original_expiry} -> {new_expiry}")
                        notify("续期成功", expiry=str(new_expiry))
                        return 0
                    if not modal_button_state(sb):
                        break
                log_relevant_lines(sb)
            print("续期失败：到期日未延长")
            save_debug(sb)
            notify("续期失败：到期日未延长", expiry=str(original_expiry or ""))
            return 1
        except Exception as e:
            print(f"脚本异常: {type(e).__name__}: {e}")
            save_debug(sb)
            notify("续期失败：脚本异常", error=type(e).__name__)
            return 1

if __name__ == "__main__":
    pass

TURNSTILE_TOKEN_JS = r"""
(() => {
  try {
    if (window.turnstile && typeof window.turnstile.getResponse === 'function') {
      const v = window.turnstile.getResponse();
      if (v && String(v).length > 20) return String(v);
    }
  } catch (e) {}
  const sels = ['input[name="cf-turnstile-response"]', 'textarea[name="cf-turnstile-response"]', 'input[name="g-recaptcha-response"]', 'textarea[name="g-recaptcha-response"]'];
  for (const sel of sels) {
    for (const el of document.querySelectorAll(sel)) {
      const v = (el.value || '').trim();
      if (v.length > 20) return v;
    }
  }
  return '';
})()
"""

TURNSTILE_PRESENT_JS = r"""
(() => {
  if (document.querySelector('input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]')) return true;
  if (document.querySelector('.cf-turnstile, [data-sitekey]')) return true;
  const iframes = Array.from(document.querySelectorAll('iframe'));
  return iframes.some(f => (f.src || '').includes('challenges.cloudflare.com') || (f.title || '').toLowerCase().includes('cloudflare'));
})()
"""

TURNSTILE_WIDGET_BOX_JS = r"""
(() => {
  function visibleBox(el) {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const st = window.getComputedStyle(el);
    if (r.width < 20 || r.height < 20 || st.display === 'none' || st.visibility === 'hidden') return null;
    return {x: r.left, y: r.top, width: r.width, height: r.height};
  }
  function findWidget() {
    const candidates = [];
    document.querySelectorAll('.cf-turnstile, [data-sitekey]').forEach(el => candidates.push(el));
    document.querySelectorAll('iframe').forEach(el => {
      const src = el.src || '';
      const title = (el.title || '').toLowerCase();
      if (src.includes('challenges.cloudflare.com') || title.includes('cloudflare') || title.includes('challenge')) candidates.push(el);
    });
    for (const el of candidates) {
      const box = visibleBox(el);
      if (box) return box;
      if (el.parentElement) {
        const pbox = visibleBox(el.parentElement);
        if (pbox) return pbox;
      }
    }
    return null;
  }
  function boxFromTokenInput() {
    const input = document.querySelector('input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]');
    let el = input;
    for (let i = 0; el && i < 8; i++, el = el.parentElement) {
      const box = visibleBox(el);
      if (box && box.width >= 200 && box.height >= 40 && box.height <= 160) return box;
    }
    return null;
  }
  return findWidget() || boxFromTokenInput();
})()
"""


def turnstile_token(sb):
    try:
        return (sb.execute_script(f"return {TURNSTILE_TOKEN_JS}") or "").strip()
    except Exception:
        return ""


def turnstile_present(sb):
    try:
        return bool(sb.execute_script(f"return {TURNSTILE_PRESENT_JS}"))
    except Exception:
        return False


def wait_turnstile_present(sb, timeout=12):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if turnstile_present(sb):
            return True
        time.sleep(0.5)
    return turnstile_present(sb)


def _xdotool_click(x, y):
    if not shutil.which("xdotool"):
        return False
    try:
        # 分段随机轨迹移动，模拟真人鼠标
        steps = random.randint(8, 14)
        sx, sy = random.randint(80, 320), random.randint(80, 260)
        for i in range(1, steps + 1):
            t = i / steps
            ease = t * t * (3 - 2 * t)
            mx = sx + (x - sx) * ease + random.uniform(-4, 4) * (1 - t)
            my = sy + (y - sy) * ease + random.uniform(-4, 4) * (1 - t)
            subprocess.run(["xdotool", "mousemove", str(int(mx)), str(int(my))], check=True, timeout=5)
            time.sleep(random.uniform(0.03, 0.09))
        subprocess.run(["xdotool", "mousemove", str(int(x)), str(int(y))], check=True, timeout=5)
        time.sleep(random.uniform(0.25, 0.5))
        subprocess.run(["xdotool", "click", "1"], check=True, timeout=5)
        return True
    except Exception as e:
        print(f"xdotool 点击失败: {e}")
        return False


def click_turnstile(sb):
    try:
        box = sb.execute_script(f"return {TURNSTILE_WIDGET_BOX_JS}")
    except Exception:
        box = None
    if box:
        try:
            sb.execute_script("window.scrollBy(0, arguments[0])", max(0, box["y"] - 160))
            time.sleep(0.6)
            box = sb.execute_script(f"return {TURNSTILE_WIDGET_BOX_JS}") or box
        except Exception:
            pass
        x = box["x"] + min(36, max(18, box["width"] * 0.12))
        y = box["y"] + box["height"] / 2
        try:
            win_x = sb.execute_script("return window.screenX || 0") or 0
            win_y = sb.execute_script("return window.screenY || 0") or 0
            chrome_h = sb.execute_script("return Math.max(0, window.outerHeight - window.innerHeight)") or 0
        except Exception:
            win_x = win_y = chrome_h = 0
        if _xdotool_click(win_x + x, win_y + chrome_h + y):
            print("已用 xdotool 点击人机验证框")
            return True
        try:
            sb.cdp.gui_click_element("iframe")
            print("已用 CDP 点击人机验证 iframe")
            return True
        except Exception:
            pass
    try:
        sb.uc_gui_click_captcha()
        print("已用 uc_gui_click_captcha 点击人机验证")
        return True
    except Exception as e:
        print(f"点击人机验证失败: {e}")
        return False


def handle_turnstile(sb):
    if not turnstile_present(sb):
        print("未检测到人机验证组件")
        return True
    print("等待人机验证...")
    start = time.time()
    if turnstile_token(sb):
        print("人机验证已自动通过")
        return True
    time.sleep(8)
    if turnstile_token(sb):
        print("人机验证已自动通过")
        return True
    next_click_at = 0
    while time.time() - start < 90:
        if turnstile_token(sb):
            print("人机验证通过")
            return True
        now = time.time()
        if now >= next_click_at:
            click_turnstile(sb)
            next_click_at = now + 13
        time.sleep(1)
    if turnstile_token(sb):
        print("人机验证通过")
        return True
    print("人机验证超时，未获得 token")
    return False


if __name__ == "__main__":
    pass

TURNSTILE_PRESENT_JS = r"""
(() => {
  if (window.turnstile) return true;
  const els = Array.from(document.querySelectorAll('input, textarea, iframe, div, span'));
  return els.some(el => {
    const s = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.className || '') + ' ' + (el.src || '') + ' ' + (el.title || '')).toLowerCase();
    return s.includes('turnstile') || s.includes('captcha') || s.includes('challenges.cloudflare') || el.hasAttribute('data-sitekey');
  });
})()
"""

TURNSTILE_WIDGET_BOX_JS = r"""
(() => {
  function visibleBox(el) {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const st = window.getComputedStyle(el);
    if (r.width < 20 || r.height < 20 || st.display === 'none' || st.visibility === 'hidden') return null;
    return {x: r.left, y: r.top, width: r.width, height: r.height};
  }
  const candidates = [];
  document.querySelectorAll('iframe, .cf-turnstile, [data-sitekey], div, span').forEach(el => {
    const s = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.className || '') + ' ' + (el.src || '') + ' ' + (el.title || '')).toLowerCase();
    if (s.includes('turnstile') || s.includes('captcha') || s.includes('challenges.cloudflare') || el.hasAttribute('data-sitekey')) candidates.push(el);
  });
  for (const el of candidates) {
    const box = visibleBox(el);
    if (box && box.width >= 150 && box.height >= 30 && box.height <= 200) return box;
    if (el.parentElement) {
      const pbox = visibleBox(el.parentElement);
      if (pbox && pbox.width >= 150 && pbox.height >= 30 && pbox.height <= 200) return pbox;
    }
  }
  for (const f of document.querySelectorAll('iframe')) {
    const box = visibleBox(f);
    if (box && box.width >= 200 && box.width <= 420 && box.height >= 40 && box.height <= 120) return box;
  }
  const input = document.querySelector('input[name*="turnstile"], textarea[name*="turnstile"], input[name*="captcha"], textarea[name*="captcha"]');
  let el = input;
  for (let i = 0; el && i < 8; i++, el = el.parentElement) {
    const box = visibleBox(el);
    if (box && box.width >= 200 && box.height >= 40 && box.height <= 160) return box;
  }
  return null;
})()
"""


def diagnose_turnstile(sb):
    try:
        return sb.execute_script(r"""
        const iframes = Array.from(document.querySelectorAll('iframe')).map(f => {
          const r = f.getBoundingClientRect();
          return {src: (f.src || '').split('?')[0], title: f.title || '', w: Math.round(r.width), h: Math.round(r.height)};
        });
        const inputs = Array.from(document.querySelectorAll('input, textarea')).map(el => ({name: el.name || '', type: el.type || '', id: el.id || ''}));
        const marked = Array.from(document.querySelectorAll('[class*="turnstile"], [id*="turnstile"], [class*="captcha"], [id*="captcha"], [data-sitekey]')).map(el => el.tagName + '.' + (el.className || '') + '#' + (el.id || ''));
        return {hasTurnstileObj: !!window.turnstile, iframes: iframes, inputs: inputs, marked: marked.slice(0, 10)};
        """)
    except Exception as e:
        return f"诊断失败: {e}"


if __name__ == "__main__":
    pass

def turnstile_present(sb):
    try:
        return bool(sb.execute_script("return !!window.turnstile || !!document.querySelector('input[name=\"cf-turnstile-response\"]')"))
    except Exception:
        return False


def turnstile_token(sb):
    try:
        v = sb.execute_script("try { if (window.turnstile && window.turnstile.getResponse) { const r = window.turnstile.getResponse(); if (r) return r; } } catch (e) {} const el = document.querySelector('input[name=\"cf-turnstile-response\"]'); return el ? el.value : ''")
        return (v or "").strip()
    except Exception:
        return ""


def handle_turnstile(sb):
    print("等待人机验证（无iframe模式）...")
    start = time.time()
    time.sleep(8)
    next_try_at = 0
    while time.time() - start < 90:
        if turnstile_token(sb):
            print("人机验证通过")
            return True
        now = time.time()
        if now >= next_try_at:
            try:
                sb.execute_script("try { if (window.turnstile && window.turnstile.execute) window.turnstile.execute(); } catch (e) {}")
                print("已调用 turnstile.execute()")
            except Exception:
                pass
            click_turnstile(sb)
            next_try_at = now + 13
        time.sleep(1)
    if turnstile_token(sb):
        print("人机验证通过")
        return True
    print("人机验证超时，未获得 token")
    return False


if __name__ == "__main__":
    sys.exit(main())
