#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os, re, sys, time, random, requests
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
    clicked = False
    while time.time() - start < timeout:
        if turnstile_tokens(sb) - previous_tokens:
            print("人机验证通过（新 token）")
            return True
        if not clicked:
            try:
                sb.wait_for_element_visible('iframe[src*="challenges.cloudflare.com"]', timeout=15)
                rect = js(sb, """const f=document.querySelector('iframe[src*=\"challenges.cloudflare.com\"]');
                    if(!f) return null; const r=f.getBoundingClientRect();
                    return {x:r.x,y:r.y,w:r.width,h:r.height};""")
                if rect and rect.get("w"):
                    x = rect["x"] + 30 + random.randint(-3, 3)
                    y = rect["y"] + rect["h"] / 2 + random.randint(-3, 3)
                    print(f"点击人机验证复选框 ({x:.0f}, {y:.0f})")
                    sb.uc_click_at_point(x, y)
                    clicked = True
            except Exception as e:
                print(f"人机验证点击异常: {type(e).__name__}")
        time.sleep(2)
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
    keys = ("renew", "续期", "cooldown", "冷却", "error", "失败", "成功", "到期", "expir")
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

def main():
    print("启动浏览器...")
    with SB(uc=True, headless=False, locale="en-US") as sb:
        try:
            sb.uc_open_with_reconnect(f"{BASE_URL}/login", reconnect_time=4)
            sb.wait_for_ready_state_complete(timeout=30)
            time.sleep(3)
            print("填写登录表单...")
            sb.type('input[type="email"]', EMAIL)
            sb.type('input[type="password"]', PASSWORD)
            prev = turnstile_tokens(sb)
            if not solve_turnstile(sb, prev):
                save_debug(sb)
                notify("续期失败：登录人机验证未通过")
                return 1
            time.sleep(1)
            sb.click('button[type="submit"]', timeout=10)
            print("已提交登录，等待跳转...")
            time.sleep(8)
            if "/login" in sb.get_current_url():
                print("登录失败：仍停留在登录页")
                log_relevant_lines(sb)
                save_debug(sb)
                notify("续期失败：登录失败")
                return 1
            print("登录成功")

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
                time.sleep(3)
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
    sys.exit(main())
