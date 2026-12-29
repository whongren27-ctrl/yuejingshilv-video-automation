"""正常 Google Chrome (Manifest V3 扩展) 本地桥接状态队列。

解决原因：
Google 账号安全机制会拦截所有嵌入 WebView 或带 `--enable-automation` (Playwright/Selenium) 的受控浏览器登录，
提示「无法登录：此浏览器或应用可能不安全」。
改为：直接使用用户日常已登录的原生 `/Applications/Google Chrome.app` + 官方 Manifest V3 扩展桥接，
无需二次登录、不触碰任何 Cookie/密码，100% 符合 Google 浏览器安全规范。
"""
from __future__ import annotations

import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from app.asset_matcher import bind_asset_to_shot, classify_media_ext
from app.models import ProjectState, now_iso
from app.storage import BASE_DIR, find_shot, load_project_state, save_project_state

EXTENSION_DIR = BASE_DIR / "chrome_extension"


class ChromeExtensionBridge:
    def __init__(self) -> None:
        self.last_seen_ts: float = 0.0
        self.last_tab_url: str = ""
        self.last_dom: dict[str, Any] = {}
        self.pending_command: dict[str, Any] | None = None
        self.command_results: dict[str, dict[str, Any]] = {}
        self.active_project_id: str | None = None
        self.active_waiting_shot: tuple[str, str] | None = None  # (project_id, shot_id)

    def is_connected(self) -> bool:
        return (time.time() - self.last_seen_ts) < 8.0

    def status_summary(self) -> dict[str, Any]:
        connected = self.is_connected()
        inputs = self.last_dom.get("prompt_inputs", []) if connected else []
        is_landing = bool(self.last_dom.get("is_landing_or_login")) if connected else False
        return {
            "extension_connected": connected,
            "extension_dir": str(EXTENSION_DIR),
            "last_seen_seconds_ago": round(time.time() - self.last_seen_ts, 1) if self.last_seen_ts else None,
            "tab_url": self.last_tab_url if connected else "",
            "auth_status": (
                "not_connected"
                if not connected
                else ("unauthenticated" if is_landing else ("authenticated_editor_ready" if inputs else "authenticated_dashboard"))
            ),
            "input_area_detected": len(inputs) > 0,
            "dom": self.last_dom if connected else {},
        }

    def record_sync(self, tab_url: str, dom: dict[str, Any]) -> dict[str, Any] | None:
        self.last_seen_ts = time.time()
        self.last_tab_url = tab_url
        self.last_dom = dom or {}
        cmd = self.pending_command
        self.pending_command = None
        return cmd

    def enqueue_fill_command(
        self,
        project_id: str,
        shot_id: str,
        stage: str,
        prompt: str,
        auto_submit: bool = False,
    ) -> str:
        cid = uuid.uuid4().hex[:12]
        self.active_project_id = project_id
        self.active_waiting_shot = (project_id, shot_id)
        self.pending_command = {
            "command_id": cid,
            "project_id": project_id,
            "shot_id": shot_id,
            "stage": stage,
            "prompt": prompt,
            "auto_submit": auto_submit,
            "created_at": now_iso(),
        }
        return cid

    def record_ack(self, command_id: str, result: dict[str, Any]) -> None:
        self.command_results[command_id] = result

    def handle_download_complete(self, full_filename: str) -> dict[str, Any] | None:
        """当正常 Chrome 从 Flow 下载完成图片/视频时，自动按当前活跃项目与镜头归档重命名。"""
        if not full_filename or not self.active_project_id:
            return None
        fpath = Path(full_filename).expanduser()
        if not fpath.exists() or not fpath.is_file():
            return None
        kind = classify_media_ext(fpath)
        if not kind:
            return None

        try:
            state = load_project_state(self.active_project_id)
            target_shot_id: str | None = None
            if self.active_waiting_shot and self.active_waiting_shot[0] == state.project_id:
                cand_shot = find_shot(state, self.active_waiting_shot[1])
                if (kind == "image" and cand_shot.status in ("image_prompt_filled", "image_submitted", "prompt_ready", "image_rejected")) or (
                    kind == "video" and cand_shot.status in ("video_prompt_filled", "video_submitted", "image_approved")
                ):
                    target_shot_id = cand_shot.shot_id

            if not target_shot_id:
                for s in state.shots:
                    if kind == "image" and s.status in ("image_prompt_filled", "image_submitted"):
                        target_shot_id = s.shot_id
                        break
                    if kind == "video" and s.status in ("video_prompt_filled", "video_submitted"):
                        target_shot_id = s.shot_id
                        break

            if not target_shot_id:
                return None

            return bind_asset_to_shot(
                state,
                shot_id=target_shot_id,
                source_path=fpath,
                asset_kind=kind,
                source_label="chrome_ext_auto_download",
                move_source=False,
            )
        except Exception:
            return None


def open_url_in_regular_chrome(url: str) -> None:
    """使用 macOS 原生命令在用户平时的正常 Google Chrome 中打开链接（无任何自动化受控标记，不会触发 Google 登录拦截）。"""
    subprocess.run(
        ["/usr/bin/open", "-a", "/Applications/Google Chrome.app", url],
        check=False,
    )


ext_bridge = ChromeExtensionBridge()
