"""通过 macOS 官方 AppleScript 与用户正常登录的 Google Chrome 中的 Google Flow 标签页直接通信。

针对 Google Flow (flow.google.com) 实测架构精准适配：
1. 输入框为 `flow-rich-text-editor` 内的 `div.ProseMirror[contenteditable="true"]`。
2. 关键机制：直接改 DOM (`replaceChildren`) 不会更新后台窗口中 ProseMirror 的内部 `EditorState.doc`，导致点击「开始生成」时编辑器读到空字符串而不发送！
   必须通过构造 `DataTransfer` + 派发 `ClipboardEvent('paste')` 触发 ProseMirror 原生 `handlePaste` 事务，才能在后台真正写入 `EditorState.doc`。
3. 闭环发送校验：点击 `button.generate-icon-button` 后，检查 `div.ProseMirror` 文本是否被 Flow 清空；只有真正被清空才判定为已成功发送。
"""
from __future__ import annotations

import asyncio
import base64
import json
import subprocess
from typing import Any


def _escape_applescript_str(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _run_js_in_flow_tab(js_single_line: str, activate_chrome: bool = False) -> dict[str, Any]:
    """在 Google Chrome 已打开的 flow.google.com 标签页中执行单行 JS（不可包含 // 单行注释），返回 JSON 结果。"""
    clean_js = " ".join(line.strip() for line in js_single_line.splitlines() if line.strip())
    escaped_js = _escape_applescript_str(clean_js)
    activate_line = "activate" if activate_chrome else ""
    applescript = f'''
tell application "Google Chrome"
    if (count of windows) is 0 then
        return "{{\\"ok\\": false, \\"error_code\\": \\"NO_CHROME_WINDOW\\", \\"message\\": \\"Google Chrome 当前未打开窗口\\"}}"
    end if
    set targetTab to missing value
    repeat with w in windows
        repeat with t in tabs of w
            set u to URL of t
            if (u contains "flow.google.com") or (u contains "labs.google/fx") then
                set targetTab to t
                exit repeat
            end if
        end repeat
        if targetTab is not missing value then exit repeat
    end repeat
    if targetTab is missing value then
        return "{{\\"ok\\": false, \\"error_code\\": \\"NO_FLOW_TAB\\", \\"message\\": \\"未在正常 Chrome 中找到已打开的 Google Flow 标签页\\"}}"
    end if
    {activate_line}
    set res to execute targetTab javascript "{escaped_js}"
    return res
end tell
'''
    proc = subprocess.run(
        ["/usr/bin/osascript", "-e", applescript],
        capture_output=True,
        text=True,
        timeout=12,
    )
    stderr = (proc.stderr or "").strip()
    stdout = (proc.stdout or "").strip()

    if proc.returncode != 0:
        if "允许 Apple 事件中的 JavaScript" in stderr or "Allow JavaScript from Apple Events" in stderr or "(12)" in stderr:
            return {
                "ok": False,
                "error_code": "APPLESCRIPT_JS_DISABLED",
                "message": "请在 Google Chrome 顶部菜单栏点击：【显示】→【开发者】→ 勾选【允许 Apple 事件中的 JavaScript】。",
            }
        return {
            "ok": False,
            "error_code": "APPLESCRIPT_ERROR",
            "message": f"调用 Chrome 失败: {stderr or stdout}",
        }

    if not stdout or stdout == "missing value":
        return {
            "ok": False,
            "error_code": "JS_EXEC_EMPTY",
            "message": "向 Flow 页面注入脚本返回为空，请确认 Google Flow 标签页已加载完成。",
        }

    try:
        parsed = json.loads(stdout)
        if isinstance(parsed, dict):
            return parsed
        return {"ok": False, "error_code": "UNEXPECTED_RETURN", "raw": stdout}
    except Exception:
        return {"ok": False, "error_code": "INVALID_JSON", "raw": stdout}


JS_PROBE_FLOW = (
    "(() => {"
    "  try {"
    "    const isVis = (el) => { if (!el || !el.getBoundingClientRect) return false; const r = el.getBoundingClientRect(); const st = window.getComputedStyle(el); return r.width > 12 && r.height > 10 && st.visibility !== 'hidden' && st.display !== 'none'; };"
    "    const inputs = Array.from(document.querySelectorAll('div.ProseMirror[contenteditable=true], div[contenteditable=true][role=textbox], textarea:not(.g-recaptcha-response)'))"
    "      .filter(isVis)"
    "      .map(el => { const r = el.getBoundingClientRect(); return { tag: el.tagName.toLowerCase(), aria_label: el.getAttribute('aria-label') || '', cls: (el.className || '').toString().slice(0, 40), width: Math.round(r.width), height: Math.round(r.height) }; });"
    "    const url = window.location.href;"
    "    const isLanding = url.includes('/about') || url.includes('accounts.google.com');"
    "    return JSON.stringify({ ok: true, current_url: url, page_title: document.title, is_landing_or_login: isLanding && inputs.length === 0, prompt_inputs: inputs });"
    "  } catch (e) { return JSON.stringify({ ok: false, message: String(e) }); }"
    "})()"
)

JS_CLEAR_BOX = (
    "(() => {"
    "  try {"
    "    const cb = document.querySelector('button.clear-button');"
    "    if (cb && !cb.disabled) { cb.click(); return JSON.stringify({ ok: true, cleared_via: 'clear_button' }); }"
    "    return JSON.stringify({ ok: true, cleared_via: 'already_empty' });"
    "  } catch (e) { return JSON.stringify({ ok: false, message: String(e) }); }"
    "})()"
)

JS_READ_BOX_LEN = (
    "(() => {"
    "  const pm = document.querySelector('div.ProseMirror[contenteditable=true], div[contenteditable=true][role=textbox]');"
    "  const gb = document.querySelector('button.generate-icon-button');"
    "  const stopBtn = document.querySelector('flow-stop-icon-button');"
    "  const txt = pm ? (pm.innerText || '').trim() : '';"
    "  const disabled = !gb || !!gb.disabled || gb.classList.contains('mat-mdc-button-disabled') || gb.getAttribute('aria-disabled') === 'true';"
    "  return JSON.stringify({ ok: true, text_len: txt.length, btn_ready: !disabled, is_generating: !!stopBtn });"
    "})()"
)


def show_banner_in_flow_tab(message: str, is_waiting: bool = False) -> None:
    b64 = base64.b64encode(message.encode("utf-8")).decode("ascii")
    bg = "#1e3a8a" if is_waiting else "#065f46"
    border = "#60a5fa" if is_waiting else "#34d399"
    js = (
        "(() => {"
        "  try {"
        f"    const msg = new TextDecoder().decode(Uint8Array.from(atob('{b64}'), c => c.charCodeAt(0)));"
        "    let el = document.getElementById('__yjsl_relay_banner');"
        "    if (!el) {"
        "      el = document.createElement('div');"
        "      el.id = '__yjsl_relay_banner';"
        "      Object.assign(el.style, { position: 'fixed', top: '16px', right: '18px', zIndex: '2147483647', padding: '11px 16px', borderRadius: '10px', color: '#fff', fontSize: '13px', fontWeight: '600', fontFamily: '-apple-system, PingFang SC, sans-serif', boxShadow: '0 8px 24px rgba(0,0,0,0.45)', maxWidth: '430px', pointerEvents: 'none' });"
        "      document.body.appendChild(el);"
        "    }"
        f"    el.style.background = '{bg}';"
        f"    el.style.border = '1.5px solid {border}';"
        "    el.textContent = msg;"
        "    return JSON.stringify({ ok: true });"
        "  } catch (e) { return JSON.stringify({ ok: false }); }"
        "})()"
    )
    _run_js_in_flow_tab(js, activate_chrome=False)


def read_flow_box_state() -> dict[str, Any]:
    return _run_js_in_flow_tab(JS_READ_BOX_LEN, activate_chrome=False)


async def batch_click_flow_downloads(media_filter: str = "video") -> dict[str, Any]:
    """按画布从上到下、从左到右顺序点击 Flow 项目中的『下载』按钮（flow-video-hotbar / flow-image-hotbar 在未悬停时宽高为 0，故按外层卡片容器坐标排序）。"""
    selector_map = {
        "video": "flow-video-hotbar button.download-button",
        "image": "flow-image-hotbar button.download-button",
        "all": "flow-video-hotbar button.download-button, flow-image-hotbar button.download-button",
    }
    sel = selector_map.get(media_filter, selector_map["video"])
    js_prepare = (
        "(() => {"
        f"  const raw = Array.from(document.querySelectorAll('{sel}'));"
        "  const items = raw.map(b => {"
        "    const card = b.closest('div.container') || b.parentElement;"
        "    const r = card ? card.getBoundingClientRect() : { top: 0, left: 0, width: 100 };"
        "    return { btn: b, top: r.top + window.scrollY, left: r.left + window.scrollX, w: r.width };"
        "  }).filter(x => x.w > 20);"
        "  items.sort((a, b) => (Math.abs(a.top - b.top) > 40 ? a.top - b.top : a.left - b.left));"
        "  window.__yjslDlBtns = items.map(x => x.btn);"
        "  return JSON.stringify({ ok: true, count: items.length });"
        "})()"
    )
    cnt_res = await asyncio.to_thread(_run_js_in_flow_tab, js_prepare, False)
    if not cnt_res.get("ok"):
        return cnt_res
    total = int(cnt_res.get("count", 0))
    if total == 0:
        kind_cn = "视频" if media_filter == "video" else "图片"
        return {"ok": False, "triggered_count": 0, "message": f"当前 Flow 页面画布上暂未找到已生成的{kind_cn}卡片。"}

    triggered = 0
    for i in range(total):
        click_one = (
            f"(() => {{"
            f"  const b = (window.__yjslDlBtns || [])[{i}];"
            "  if (!b) return JSON.stringify({ ok: false });"
            "  b.click();"
            "  return JSON.stringify({ ok: true });"
            "})()"
        )
        r = await asyncio.to_thread(_run_js_in_flow_tab, click_one, False)
        if r.get("ok"):
            triggered += 1
            # 若视频下载按钮弹出清晰度菜单（如 720p / 1080p），0.35s 后自动点第一个下载项
            await asyncio.sleep(0.35)
            click_menu_if_any = (
                "(() => {"
                "  const item = document.querySelector('.mat-mdc-menu-panel button.mat-mdc-menu-item');"
                "  if (item) { item.click(); return JSON.stringify({ ok: true, menu_clicked: true }); }"
                "  return JSON.stringify({ ok: true, menu_clicked: false });"
                "})()"
            )
            await asyncio.to_thread(_run_js_in_flow_tab, click_menu_if_any, False)
        await asyncio.sleep(1.5)

    return {
        "ok": True,
        "triggered_count": triggered,
        "message": f"已按画布顺序自动触发 {triggered} 个素材下载到 ~/Downloads。",
    }


def _build_paste_js(prompt_text: str) -> str:
    b64 = base64.b64encode(prompt_text.encode("utf-8")).decode("ascii")
    return (
        "(() => {"
        "  try {"
        f"    const text = new TextDecoder().decode(Uint8Array.from(atob('{b64}'), c => c.charCodeAt(0)));"
        "    const isVis = (el) => { if (!el || !el.getBoundingClientRect) return false; const r = el.getBoundingClientRect(); const st = window.getComputedStyle(el); return r.width > 20 && r.height > 10 && st.visibility !== 'hidden' && st.display !== 'none'; };"
        "    const pm = Array.from(document.querySelectorAll('div.ProseMirror[contenteditable=true], div[contenteditable=true][role=textbox]')).find(isVis);"
        "    if (pm) {"
        "      pm.scrollIntoView({ behavior: 'smooth', block: 'center' });"
        "      pm.focus();"
        "      const sel = window.getSelection();"
        "      const range = document.createRange();"
        "      range.selectNodeContents(pm);"
        "      sel.removeAllRanges();"
        "      sel.addRange(range);"
        "      const dt = new DataTransfer();"
        "      dt.setData('text/plain', text);"
        "      const pasteEvt = new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt });"
        "      const notCancelled = pm.dispatchEvent(pasteEvt);"
        "      pm.style.outline = '3px solid #34d399';"
        "      setTimeout(() => { pm.style.outline = ''; }, 2500);"
        "      return JSON.stringify({ ok: true, filled_tag: 'div.ProseMirror', handled_by_pm: !notCancelled, length: (pm.innerText || '').trim().length });"
        "    }"
        "    const ta = Array.from(document.querySelectorAll('textarea:not(.g-recaptcha-response)')).find(isVis);"
        "    if (ta) {"
        "      ta.focus();"
        "      const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value')?.set;"
        "      if (setter) setter.call(ta, text); else ta.value = text;"
        "      ta.dispatchEvent(new InputEvent('input', { bubbles: true, composed: true, data: text, inputType: 'insertText' }));"
        "      ta.dispatchEvent(new Event('change', { bubbles: true }));"
        "      return JSON.stringify({ ok: true, filled_tag: 'textarea', handled_by_pm: true, length: ta.value.length });"
        "    }"
        "    return JSON.stringify({ ok: false, error_code: 'NO_INPUT_BOX', message: '当前 Flow 页面未找到可见的提示词输入框。' });"
        "  } catch (e) {"
        "    return JSON.stringify({ ok: false, error_code: 'FILL_EXCEPTION', message: String(e) });"
        "  }"
        "})()"
    )


JS_CLICK_SUBMIT = (
    "(() => {"
    "  try {"
    "    const isVis = (el) => { if (!el || !el.getBoundingClientRect) return false; const r = el.getBoundingClientRect(); const st = window.getComputedStyle(el); return r.width > 10 && r.height > 10 && st.visibility !== 'hidden' && st.display !== 'none'; };"
    "    const isDisabled = (btn) => !btn || !!btn.disabled || btn.classList.contains('mat-mdc-button-disabled') || btn.getAttribute('aria-disabled') === 'true';"
    "    let btn = document.querySelector('button.generate-icon-button');"
    "    if (!btn || !isVis(btn)) {"
    "      const genIcon = Array.from(document.querySelectorAll('mat-icon.generate-icon')).find(isVis);"
    "      if (genIcon) btn = genIcon.closest('button, [role=button]');"
    "    }"
    "    if (!btn) {"
    "      btn = Array.from(document.querySelectorAll('button[aria-label*=\"开始生成\"], button[aria-label*=\"Generate\" i], button[aria-label*=\"Send\" i], button[aria-label*=\"发送\"]')).find(isVis) || null;"
    "    }"
    "    if (!btn) return JSON.stringify({ ok: false, clicked: false, reason: 'NO_BTN', message: '未找到开始生成按钮' });"
    "    if (isDisabled(btn)) return JSON.stringify({ ok: false, clicked: false, reason: 'BTN_BUSY', message: '生成按钮当前处于忙碌/禁用状态（上一镜可能仍在生成中）' });"
    "    const desc = (btn.getAttribute('aria-label') || btn.innerText || '开始生成').trim().slice(0, 32);"
    "    btn.click();"
    "    return JSON.stringify({ ok: true, clicked: true, button: desc });"
    "  } catch (e) {"
    "    return JSON.stringify({ ok: false, clicked: false, reason: 'ERR', message: String(e) });"
    "  }"
    "})()"
)


def probe_chrome_flow_via_applescript() -> dict[str, Any]:
    return _run_js_in_flow_tab(JS_PROBE_FLOW, activate_chrome=False)


async def send_prompt_to_chrome_flow(
    prompt_text: str,
    shot_label: str,
    auto_click_submit: bool = False,
    activate_chrome: bool = False,
    wait_until_accepted_sec: int = 90,
) -> dict[str, Any]:
    """通过 ProseMirror ClipboardEvent 粘贴事务写入提示词，并在开启自动发送时轮询等待按钮可用且确认输入框被清空（真正送出）。"""
    # 1. 先点一次清除按钮，避免旧草稿残留叠加
    await asyncio.to_thread(_run_js_in_flow_tab, JS_CLEAR_BOX, False)
    await asyncio.sleep(0.35)

    # 2. 通过原生 ClipboardEvent('paste') 写入 ProseMirror EditorState.doc
    fill_res = await asyncio.to_thread(
        _run_js_in_flow_tab,
        _build_paste_js(prompt_text),
        activate_chrome,
    )
    if not fill_res.get("ok"):
        return fill_res

    if not auto_click_submit:
        return {
            "ok": True,
            "channel": "applescript_direct",
            "filled": True,
            "filled_length": fill_res.get("length", 0),
            "clicked_generate": False,
            "button": "",
            "detail": "",
        }

    # 3. 闭环自动发送：等待上一镜生成完毕（按钮可用）-> 点击「开始生成」-> 验证输入框文本被 Flow 清空（长度归 0）
    deadline = asyncio.get_event_loop().time() + max(5, wait_until_accepted_sec)
    last_reason = ""
    button_desc = "开始生成"

    await asyncio.sleep(0.6)
    while asyncio.get_event_loop().time() < deadline:
        click_res = await asyncio.to_thread(_run_js_in_flow_tab, JS_CLICK_SUBMIT, False)
        if click_res.get("clicked"):
            button_desc = click_res.get("button") or "开始生成"
            # 等待 1.2s 检查输入框是否已被 Flow 接收并清空
            await asyncio.sleep(1.2)
            box_state = await asyncio.to_thread(_run_js_in_flow_tab, JS_READ_BOX_LEN, False)
            if box_state.get("ok") and int(box_state.get("text_len", 999)) == 0:
                return {
                    "ok": True,
                    "channel": "applescript_direct",
                    "filled": True,
                    "filled_length": fill_res.get("length", 0),
                    "clicked_generate": True,
                    "verified_cleared": True,
                    "button": button_desc,
                    "detail": "",
                }
            last_reason = "已触发点击，等待 Flow 接收队列释放..."
        else:
            last_reason = click_res.get("message") or "等待上一镜生成完成..."

        await asyncio.sleep(3.0)

    return {
        "ok": False,
        "error_code": "SUBMIT_TIMEOUT",
        "filled": True,
        "clicked_generate": False,
        "message": f"{shot_label} 提示词已填入输入框，但在 {wait_until_accepted_sec}s 内未能完成自动发送（原因：{last_reason}）。",
    }
