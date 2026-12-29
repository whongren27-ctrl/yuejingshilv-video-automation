"""Google Flow (flow.google.com) 本地浏览器连接器（Playwright + 本机 Google Chrome）。

安全与成本红线（严格执行）：
1. 绝不读取、解密或输出用户个人 Chrome 配置目录中的密码、Cookie、localStorage 令牌或钥匙串凭证。
2. 使用项目独立隔离的 Chrome 用户数据目录 (`runtime/chrome_profile`)，首次使用由用户在弹出的 Chrome 窗口自行登录一次 Google AI Pro 账号。
3. 探针测试（`probe_flow_ui`）仅打开页面与扫描输入区 DOM 结构，绝不点击任何生成按钮、绝不消耗 Flow 积分。
4. 首次实际执行镜头提示词提交/生成功能前，强制校验 `state.safety.first_live_generation_confirmed` 人工确认锁。
"""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any

from app.models import ProjectState, now_iso
from app.storage import RUNTIME_DIR, find_shot, get_project_dir, save_project_state

CHROME_EXECUTABLE = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
CHROME_PROFILE_DIR = RUNTIME_DIR / "chrome_profile"
SELECTOR_CONFIG_PATH = RUNTIME_DIR / "flow_selectors.json"
DEFAULT_FLOW_URL = "https://flow.google.com/"

DEFAULT_SELECTORS = {
    "prompt_inputs": [
        "textarea[aria-label*='prompt' i]",
        "textarea[aria-label*='提示' i]",
        "textarea[placeholder*='Describe' i]",
        "textarea[placeholder*='描述' i]",
        "textarea[placeholder*='Create' i]",
        "textarea",
        "div[contenteditable='true'][role='textbox']",
        "div[contenteditable='true']",
        "[role='textbox']",
    ],
    "file_inputs": [
        "input[type='file'][accept*='image']",
        "input[type='file']",
    ],
    "generate_buttons": [
        "button[aria-label*='Generate' i]",
        "button[aria-label*='Create' i]",
        "button[aria-label*='生成' i]",
        "button[aria-label*='发送' i]",
        "button[type='submit']",
    ],
}


def load_selector_config() -> dict[str, list[str]]:
    if SELECTOR_CONFIG_PATH.exists():
        try:
            custom = json.loads(SELECTOR_CONFIG_PATH.read_text(encoding="utf-8"))
            merged = dict(DEFAULT_SELECTORS)
            merged.update(custom)
            return merged
        except Exception:
            pass
    return dict(DEFAULT_SELECTORS)


def copy_to_macos_clipboard(text: str) -> bool:
    """将提示词同步复制到 macOS 剪贴板，作为半自动粘贴兜底保障。"""
    try:
        subprocess.run(["/usr/bin/pbcopy"], input=text.encode("utf-8"), check=True, timeout=3)
        return True
    except Exception:
        return False


# 只读 DOM 检查脚本：仅枚举交互控件标签与无障碍属性，绝不访问 document.cookie / localStorage / password value
SAFE_DOM_PROBE_JS = """
() => {
  const isVisible = (el) => {
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    return rect.width > 8 && rect.height > 8 && style.visibility !== 'hidden' && style.display !== 'none';
  };

  const summarize = (el) => {
    const rect = el.getBoundingClientRect();
    const tag = el.tagName.toLowerCase();
    const aria = el.getAttribute('aria-label') || '';
    const placeholder = el.getAttribute('placeholder') || '';
    const role = el.getAttribute('role') || '';
    const id = el.id || '';
    const text = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
    let selector = tag;
    if (id) selector = `${tag}#${CSS.escape(id)}`;
    else if (aria) selector = `${tag}[aria-label="${aria.replace(/"/g, '\\\\"')}"]`;
    else if (placeholder) selector = `${tag}[placeholder="${placeholder.replace(/"/g, '\\\\"')}"]`;
    else if (role) selector = `${tag}[role="${role}"]`;
    return {
      tag,
      aria_label: aria,
      placeholder,
      role,
      text_preview: tag === 'input' ? '' : text,
      width: Math.round(rect.width),
      height: Math.round(rect.height),
      suggested_selector: selector,
    };
  };

  const promptCandidates = [];
  document.querySelectorAll('textarea, [contenteditable="true"], [role="textbox"], input[type="text"]').forEach((el) => {
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'password' || type === 'email' || type === 'hidden') return;
    if (isVisible(el)) promptCandidates.push(summarize(el));
  });

  const fileInputs = [];
  document.querySelectorAll('input[type="file"]').forEach((el) => {
    fileInputs.push({
      accept: el.getAttribute('accept') || '*',
      multiple: el.hasAttribute('multiple'),
    });
  });

  const buttons = [];
  document.querySelectorAll('button, [role="tab"], [role="button"], a[href*="/project"]').forEach((el) => {
    if (!isVisible(el)) return;
    const info = summarize(el);
    if (info.aria_label || info.text_preview) {
      buttons.push(info);
    }
  });

  const url = window.location.href;
  const landingSignals = ['使用 Google Flow 创建', 'Create with Google Flow', 'Create with Flow', 'Try Google Flow', '试用 Google Flow', 'Sign in', '登录'];
  const hasLandingCta = buttons.some(b =>
    landingSignals.some(sig => (b.aria_label || '').includes(sig) || (b.text_preview || '').includes(sig))
  );
  const isLanding = url.includes('/about') || url.includes('accounts.google.com') || (hasLandingCta && promptCandidates.length === 0);
  const isBlankShell = promptCandidates.length === 0 && buttons.length === 0;

  return {
    current_url: url,
    page_title: document.title,
    is_landing_or_login: isLanding,
    is_blank_shell: isBlankShell,
    prompt_inputs: promptCandidates.slice(0, 12),
    file_inputs: fileInputs.slice(0, 8),
    notable_controls: buttons.slice(0, 30),
  };
}
"""


class FlowBrowserManager:
    """管理与本机 Google Chrome 专属自动化窗口的持久连接。"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None
        self._active_project_id: str | None = None
        self._download_hooked_pages: set[int] = set()

    def set_active_project(self, project_id: str) -> None:
        self._active_project_id = project_id

    async def _ensure_page(self, headless: bool = False) -> Any:
        if not CHROME_EXECUTABLE.exists():
            raise RuntimeError(f"未检测到本机 Google Chrome: {CHROME_EXECUTABLE}")

        CHROME_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

        # 若已有存活页面且模式匹配则直接复用
        if self._context is not None and self._page is not None and not self._page.is_closed():
            return self._page

        await self._close_unlocked()

        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(CHROME_PROFILE_DIR),
            executable_path=str(CHROME_EXECUTABLE),
            headless=headless,
            viewport={"width": 1440, "height": 920},
            accept_downloads=True,
            args=[
                "--no-first-run",
                "--no-default-browser-check",
            ],
        )
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()
        self._attach_download_listener(self._page)
        self._context.on("page", lambda p: self._attach_download_listener(p))
        return self._page

    def _attach_download_listener(self, page: Any) -> None:
        pid = id(page)
        if pid in self._download_hooked_pages:
            return
        self._download_hooked_pages.add(pid)

        async def _on_download(download: Any) -> None:
            try:
                target_dir = RUNTIME_DIR / "downloads"
                if self._active_project_id:
                    target_dir = get_project_dir(self._active_project_id) / "03_inbox"
                target_dir.mkdir(parents=True, exist_ok=True)
                suggested = download.suggested_filename or f"flow_asset_{int(asyncio.get_event_loop().time())}.bin"
                dest = target_dir / suggested
                if dest.exists():
                    dest = target_dir / f"{dest.stem}_{int(asyncio.get_event_loop().time())}{dest.suffix}"
                await download.save_as(str(dest))
            except Exception:
                pass

        page.on("download", lambda d: asyncio.create_task(_on_download(d)))

    async def _close_unlocked(self) -> None:
        try:
            if self._context is not None:
                await self._context.close()
        except Exception:
            pass
        try:
            if self._playwright is not None:
                await self._playwright.stop()
        except Exception:
            pass
        self._context = None
        self._page = None
        self._playwright = None
        self._download_hooked_pages.clear()

    async def close(self) -> None:
        async with self._lock:
            await self._close_unlocked()

    async def probe_flow_ui(
        self,
        target_url: str = DEFAULT_FLOW_URL,
        headless: bool = False,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """打开 Google Flow 页面并识别登录态与输入区域（零积分消耗，绝不点击生成按钮）。"""
        async with self._lock:
            if project_id:
                self._active_project_id = project_id
            page = await self._ensure_page(headless=headless)
            current = page.url or ""
            if not current.startswith("https://flow.google") or (
                target_url and target_url != DEFAULT_FLOW_URL and target_url not in current
            ):
                await page.goto(target_url or DEFAULT_FLOW_URL, wait_until="domcontentloaded", timeout=30000)
                try:
                    await page.wait_for_function(
                        "() => document.querySelectorAll('button, textarea, [contenteditable=\"true\"], a[href]').length > 0",
                        timeout=12000,
                    )
                except Exception:
                    pass
                await page.wait_for_timeout(1500)
            else:
                await page.wait_for_timeout(600)

            dom_report = await page.evaluate(SAFE_DOM_PROBE_JS)

            # 保存界面诊断截图（不含任何凭证文本）
            shot_dir = RUNTIME_DIR
            if project_id:
                shot_dir = get_project_dir(project_id) / "04_post_production" / "logs"
            shot_dir.mkdir(parents=True, exist_ok=True)
            screenshot_path = shot_dir / "flow_probe_latest.png"
            try:
                await page.screenshot(path=str(screenshot_path), full_page=False)
            except Exception:
                pass

            prompt_inputs = dom_report.get("prompt_inputs", [])
            if dom_report.get("is_landing_or_login"):
                auth_status = "unauthenticated"
            elif dom_report.get("is_blank_shell"):
                auth_status = "loading_or_unauthenticated_shell"
            elif len(prompt_inputs) > 0:
                auth_status = "authenticated_editor_ready"
            else:
                auth_status = "authenticated_dashboard"

            # 如果识别到了有效输入区，记录首选选择器以便后续填入提示词
            if prompt_inputs:
                best_sel = prompt_inputs[0].get("suggested_selector")
                if best_sel:
                    cfg = load_selector_config()
                    if best_sel not in cfg["prompt_inputs"]:
                        cfg["prompt_inputs"].insert(0, best_sel)
                        SELECTOR_CONFIG_PATH.write_text(
                            json.dumps(cfg, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )

            if auth_status == "unauthenticated":
                summary_msg = (
                    "已成功启动本机 Google Chrome 并打开 Google Flow 官网（当前为未登录引导页 `/about`，已识别到『使用 Google Flow 创建』入口；"
                    "请在弹出的独立 Chrome 窗口手动登录一次 Google AI Pro 账号并进入项目，再点『探测输入区域』即可自动绑定编辑框）。"
                )
            elif auth_status == "loading_or_unauthenticated_shell":
                summary_msg = (
                    "已启动本机 Google Chrome 访问 flow.google.com，当前页面尚处于前端加载壳层（未出现编辑框），请检查网络代理并在打开的 Chrome 窗口登录 Google 账号后重试探测。"
                )
            elif auth_status == "authenticated_editor_ready":
                summary_msg = (
                    f"已连通已登录的 Google Flow 项目编辑页，成功识别到 {len(prompt_inputs)} 个提示词输入区域与 {len(dom_report.get('file_inputs', []))} 个参考图上传入口。"
                )
            else:
                summary_msg = (
                    "已连通 Google Flow 页面（尚未进入具体项目编辑页，当前未见提示词输入框；请在 Chrome 窗口中打开或新建一个 Flow 项目后再点『探测输入区域』）。"
                )

            return {
                "checked_at": now_iso(),
                "chrome_executable": str(CHROME_EXECUTABLE),
                "isolated_profile_dir": str(CHROME_PROFILE_DIR),
                "headless": headless,
                "auth_status": auth_status,
                "input_area_detected": len(prompt_inputs) > 0,
                "summary": summary_msg,
                "screenshot_path": str(screenshot_path),
                "dom": dom_report,
            }

    async def prepare_shot_in_flow(
        self,
        state: ProjectState,
        shot_id: str,
        stage: str = "image",
        allow_auto_click_generate: bool = False,
    ) -> dict[str, Any]:
        """在已打开的 Google Flow 窗口中填入指定镜头的图片或视频提示词（受三道安全阀保护）。"""
        # 1. 人工审核节点校验
        if state.review_gates.topic_review.status != "approved":
            raise PermissionError("【选题人工审核节点】尚未通过：请先在界面顶部审核通过选题与脚本。")

        shot = find_shot(state, shot_id)
        if stage == "video" and shot.status not in (
            "image_approved",
            "video_prompt_filled",
            "video_submitted",
            "video_downloaded",
        ):
            raise PermissionError(f"【图片人工审核节点】拦截：{shot.shot_id} 的分镜图片尚未通过人工审核，不能提交图生视频。")

        # 2. 首次实际运行人工确认锁（硬性成本要求）
        if not state.safety.first_live_generation_confirmed:
            return {
                "ok": False,
                "requires_first_run_confirmation": True,
                "message": "首次实际向 Google Flow 提交生成操作前需要您确认（防止消耗 Flow 积分）。请在弹窗中确认开启。",
            }

        raw_prompt = shot.image_prompt if stage == "image" else shot.video_prompt
        if not raw_prompt.strip():
            raise ValueError(f"{shot.shot_id} 的 {'图片' if stage == 'image' else '视频'}提示词为空。")

        composed_prompt = (
            f"{raw_prompt.strip()}\n\n[Global Visual Style]: {state.visual_style.strip()}"
            if state.visual_style.strip() and state.visual_style.strip() not in raw_prompt
            else raw_prompt.strip()
        )

        # 同步复制到 macOS 剪贴板作为可靠兜底
        clipboard_ok = copy_to_macos_clipboard(composed_prompt)

        async with self._lock:
            self._active_project_id = state.project_id
            page = await self._ensure_page(headless=False)
            if not (page.url or "").startswith("https://flow.google"):
                await page.goto(state.flow_project_url or DEFAULT_FLOW_URL, wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(1800)

            dom_report = await page.evaluate(SAFE_DOM_PROBE_JS)
            if dom_report.get("is_landing_or_login") or dom_report.get("is_blank_shell"):
                return {
                    "ok": False,
                    "auth_required": True,
                    "clipboard_copied": clipboard_ok,
                    "composed_prompt": composed_prompt,
                    "message": "当前专属 Chrome 窗口尚未登录 Google Flow 或页面尚未加载完毕（提示词已为您复制到系统剪贴板）。请先在该 Chrome 窗口登录并打开 Flow 项目，随后即可一键填入。",
                }

            cfg = load_selector_config()
            filled_selector = None
            for sel in cfg.get("prompt_inputs", []):
                try:
                    loc = page.locator(sel).first
                    if await loc.count() > 0 and await loc.is_visible():
                        await loc.click(timeout=2500)
                        tag_name = await loc.evaluate("el => el.tagName.toLowerCase()")
                        if tag_name in ("textarea", "input"):
                            await loc.fill(composed_prompt)
                        else:
                            await page.keyboard.press("Meta+A")
                            await page.keyboard.press("Backspace")
                            await page.keyboard.insert_text(composed_prompt)
                        filled_selector = sel
                        break
                except Exception:
                    continue

            # 图生视频阶段：若页面存在文件上传 input 且本地已有过审分镜图，则尝试挂载参考首帧图
            attached_image = False
            pdir = get_project_dir(state.project_id)
            if stage == "video" and shot.image_file:
                img_abs = pdir / shot.image_file
                if img_abs.exists():
                    for fsel in cfg.get("file_inputs", []):
                        try:
                            floc = page.locator(fsel).first
                            if await floc.count() > 0:
                                await floc.set_input_files(str(img_abs))
                                attached_image = True
                                break
                        except Exception:
                            continue

            if not filled_selector:
                return {
                    "ok": False,
                    "selector_missing": True,
                    "clipboard_copied": clipboard_ok,
                    "composed_prompt": composed_prompt,
                    "message": "已打开 Flow 页面但未匹配到可见输入框（平台界面可能处于项目列表页或折叠面板）。完整提示词已复制到系统剪贴板，请进入具体项目编辑页后点击『探测输入区域』或在输入框直接 Cmd+V。",
                }

            # 是否自动点击生成按钮（仅当用户开启 auto_submit 且明确请求时才点击）
            clicked_generate = False
            if allow_auto_click_generate and state.safety.flow_submission_mode == "auto_submit":
                for gsel in cfg.get("generate_buttons", []):
                    try:
                        gloc = page.locator(gsel).first
                        if await gloc.count() > 0 and await gloc.is_visible() and await gloc.is_enabled():
                            await gloc.click(timeout=2500)
                            clicked_generate = True
                            break
                    except Exception:
                        continue

            if stage == "image":
                shot.status = "image_submitted" if clicked_generate else "image_prompt_filled"
                shot.record_event(
                    "flow_image_prepared",
                    f"提示词已填入 Flow ({filled_selector})，自动点击生成={'是' if clicked_generate else '否（人工确认点击）'}",
                )
            else:
                shot.status = "video_submitted" if clicked_generate else "video_prompt_filled"
                shot.record_event(
                    "flow_video_prepared",
                    f"视频提示词已填入 Flow ({filled_selector})，挂载首帧图={'成功' if attached_image else '需手动拖入'}，自动点击生成={'是' if clicked_generate else '否'}",
                )

            # 记录当前活跃项目 URL 方便中断续连
            if (page.url or "").startswith("https://flow.google"):
                state.flow_project_url = page.url

            save_project_state(
                state,
                checkpoint_action=f"{shot.shot_id} {'图片' if stage == 'image' else '视频'}提示词已送达 Flow",
            )

            return {
                "ok": True,
                "shot_id": shot.shot_id,
                "stage": stage,
                "filled_selector": filled_selector,
                "attached_reference_image": attached_image,
                "clicked_generate": clicked_generate,
                "clipboard_copied": clipboard_ok,
                "shot_status": shot.status,
                "message": (
                    f"{shot.shot_id} 提示词已填入并触发 Flow 生成，下载素材将自动进入 03_inbox。"
                    if clicked_generate
                    else f"{shot.shot_id} 提示词已填入 Flow 输入框（同时已复制剪贴板）。请在 Chrome 窗口核对模型/画幅后点击生成，下载后系统可自动匹配归档。"
                ),
            }


flow_manager = FlowBrowserManager()
