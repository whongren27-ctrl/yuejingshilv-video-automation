"""Google Flow 智能接力自动填词队列与 Flow Agent 整单指令生成器。

【已核实的 Google Flow 平台级硬限制说明】：
经解析 Google Flow 前端生产包 (`flow-base-prompt-box.prototype.submit`)，Google Flow 在提交函数内硬编码了
浏览器原生硬件事件校验：`if (... || event != null && event.isTrusted)` 并配合 reCAPTCHA Enterprise。
根据 W3C 浏览器安全规范，任何自动化脚本 (`btn.click()` / `dispatchEvent` / Chrome 扩展脚本) 触发的点击
`event.isTrusted` 恒为 `false`，会被 Flow 直接丢弃，无法由脚本代替人工点击「开始生成」箭头。

【最优合规自动化方案 — 免切屏智能接力自动填词队列】：
1. 程序后台自动通过 ProseMirror `ClipboardEvent('paste')` 将当前镜头（如 S02）完整填入 Flow 输入框，并在 Flow 右上角显示悬浮提示；
2. 用户无需切回控制台、无需复制粘贴，只需在 Flow 页面亲手点一下「开始生成」箭头（满足 `isTrusted === true`）；
3. 程序实时监测到输入框清空 / `<flow-stop-icon-button>` 生成状态出现后，自动将本镜记为 `image_submitted`，
   并在本镜生成结束的瞬间自动将下一镜（S03 → S04 → ... → S12）填入输入框！
"""
from __future__ import annotations

import asyncio
from typing import Any, Literal

from app.chrome_applescript import (
    read_flow_box_state,
    send_prompt_to_chrome_flow,
    show_banner_in_flow_tab,
)
from app.ext_bridge import ext_bridge, open_url_in_regular_chrome
from app.flow_connector import copy_to_macos_clipboard
from app.models import ProjectState, ShotRecord
from app.storage import find_shot, load_project_state, save_project_state


def compose_shot_prompt(state: ProjectState, shot: ShotRecord, stage: Literal["image", "video"]) -> str:
    raw = (shot.image_prompt if stage == "image" else shot.video_prompt).strip()
    vs = state.visual_style.strip()
    if vs and not vs.startswith("{") and vs not in raw and len(raw) < 180:
        return f"{raw}\n\n[统一视觉风格]: {vs}"
    return raw


def compose_flow_agent_pack(state: ProjectState, stage: Literal["image", "video"]) -> str:
    """生成适合直接发给 Google Flow Agent 对话框的整套多镜批量生成指令（只需人工点 1 次发送即可让 Agent 连续处理多镜）。"""
    if stage == "image":
        header = (
            f"请为《{state.project_name}》按顺序生成以下共 {len(state.shots)} 个镜头的 9:16 竖屏分镜首帧图片"
            "（使用图片生成模型，严禁出现任何文字、数字、字幕或水印）："
        )
    else:
        header = (
            f"请基于当前项目中你刚生成的各分镜图片作为对应镜头的首帧参考（First Frame），"
            f"按顺序为《{state.project_name}》生成以下共 {len(state.shots)} 段 5 秒 9:16 竖屏分镜动画视频"
            "（严格锁定对应分镜首帧图的画风、构图、配色与主体形态，无文字、无字幕、无水印）："
        )
    lines = [header, ""]
    for s in state.shots:
        p = compose_shot_prompt(state, s, stage)
        lines.append(f"【{s.shot_id}｜{s.scene_title}】")
        lines.append(p)
        lines.append("")
    return "\n".join(lines).strip()


async def dispatch_single_prompt_to_flow(
    project_id: str,
    label: str,
    prompt_text: str,
    stage: Literal["image", "video"],
    auto_click_submit: bool = False,
    flow_url: str = "https://flow.google.com/",
    activate_chrome: bool = False,
) -> dict[str, Any]:
    """自动将提示词写入正常 Chrome 的 Google Flow ProseMirror 输入框（不伪造 isTrusted 点击，由人工在 Flow 点一次生成箭头）。"""
    clipboard_ok = copy_to_macos_clipboard(prompt_text)

    as_res = await send_prompt_to_chrome_flow(
        prompt_text=prompt_text,
        shot_label=label,
        auto_click_submit=False,
        activate_chrome=activate_chrome,
    )
    if as_res.get("ok"):
        await asyncio.to_thread(
            show_banner_in_flow_tab,
            f"越境食旅：已自动填好 {label} 提示词！请点右下角【开始生成 →】按钮",
            False,
        )
        return {
            "ok": True,
            "channel": "applescript_direct",
            "filled": True,
            "clicked_generate": False,
            "clipboard_copied": clipboard_ok,
            "message": f"已自动将 {label} 提示词填入 Google Flow 输入框！（受 Google Flow 平台 isTrusted 真人点击校验限制，请在 Chrome 点一下右下角【→ 开始生成】箭头）。",
        }

    if as_res.get("error_code") in ("NO_CHROME_WINDOW", "NO_FLOW_TAB"):
        open_url_in_regular_chrome(flow_url)
        await asyncio.sleep(2.5)
        as_retry = await send_prompt_to_chrome_flow(
            prompt_text=prompt_text,
            shot_label=label,
            auto_click_submit=False,
            activate_chrome=True,
        )
        if as_retry.get("ok"):
            return {
                "ok": True,
                "channel": "applescript_direct",
                "filled": True,
                "clicked_generate": False,
                "clipboard_copied": clipboard_ok,
                "message": f"已在正常 Chrome 打开 Flow 并自动填入 {label} 提示词，请点一下右下角【→ 开始生成】箭头。",
            }

    if activate_chrome:
        open_url_in_regular_chrome(flow_url)
    err_msg = as_res.get("message") or "未开启 Chrome 自动填词权限"
    return {
        "ok": False,
        "channel": "clipboard_fallback",
        "error_code": as_res.get("error_code", "NOT_CONNECTED"),
        "filled": False,
        "clicked_generate": False,
        "clipboard_copied": clipboard_ok,
        "message": f"{err_msg}（已将 {label} 提示词复制到剪贴板）。",
    }


class FlowBatchQueueManager:
    """免切屏智能接力自动填词队列：自动填好当前镜 -> 监测用户在 Flow 点击生成 -> 等待生成结束 -> 自动填入下一镜。"""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self.running: bool = False
        self.project_id: str = ""
        self.stage: Literal["image", "video"] = "image"
        self.current_shot_id: str = ""
        self.completed_shots: list[str] = []
        self.total_target: int = 0
        self.interval_sec: int = 0
        self.last_message: str = "空闲"

    def status_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "project_id": self.project_id,
            "stage": self.stage,
            "current_shot_id": self.current_shot_id,
            "completed_count": len(self.completed_shots),
            "completed_shots": self.completed_shots,
            "total_target": self.total_target,
            "interval_sec": self.interval_sec,
            "last_message": self.last_message,
        }

    def stop(self) -> dict[str, Any]:
        self.running = False
        if self._task and not self._task.done():
            self._task.cancel()
        self.last_message = f"已停止智能接力队列（已完成 {len(self.completed_shots)}/{self.total_target}，下次可从断点继续）"
        return self.status_dict()

    def start_batch(
        self,
        project_id: str,
        stage: Literal["image", "video"],
        interval_sec: int = 45,
        auto_click_submit: bool = True,
        only_unfinished: bool = True,
    ) -> dict[str, Any]:
        if self.running:
            raise RuntimeError("智能接力队列已在运行中。")

        state = load_project_state(project_id)
        if state.review_gates.topic_review.status != "approved":
            raise PermissionError("请先通过【审核节点 1：选题与脚本】。")

        targets: list[str] = []
        for s in state.shots:
            if stage == "image":
                if not only_unfinished or s.status in ("pending", "prompt_ready", "image_rejected", "image_prompt_filled"):
                    targets.append(s.shot_id)
            else:
                if s.status in ("image_approved", "video_prompt_filled") or (not only_unfinished and s.image_file):
                    targets.append(s.shot_id)

        if not targets:
            raise ValueError("没有待投喂的分镜。")

        self.running = True
        self.project_id = project_id
        self.stage = stage
        self.interval_sec = interval_sec
        self.completed_shots = []
        self.total_target = len(targets)
        self.current_shot_id = targets[0]
        self.last_message = f"正在启动免切屏智能接力（共 {len(targets)} 镜，首镜 {targets[0]}）..."

        self._task = asyncio.create_task(self._run_relay_loop(project_id, stage, targets))
        return self.status_dict()

    async def _run_relay_loop(
        self,
        project_id: str,
        stage: Literal["image", "video"],
        targets: list[str],
    ) -> None:
        try:
            for idx, sid in enumerate(targets):
                if not self.running:
                    break
                self.current_shot_id = sid

                # 1. 如果上一镜仍在生成 (<flow-stop-icon-button> 存在)，等待它先生成完再填下一镜
                while self.running:
                    st_box = await asyncio.to_thread(read_flow_box_state)
                    if not st_box.get("is_generating"):
                        break
                    self.last_message = f"等待上一镜生成完毕后自动填入 {sid} ({idx + 1}/{len(targets)})..."
                    await asyncio.sleep(1.5)

                if not self.running:
                    break

                await asyncio.sleep(0.8)
                state = load_project_state(project_id)
                shot = find_shot(state, sid)
                prompt_text = compose_shot_prompt(state, shot, stage)

                # 2. 自动填入当前镜提示词（首镜激活切到 Chrome，后续用户一直留在 Chrome 无需再切屏！）
                res = await send_prompt_to_chrome_flow(
                    prompt_text=prompt_text,
                    shot_label=sid,
                    auto_click_submit=False,
                    activate_chrome=(idx == 0),
                )
                if not res.get("ok"):
                    self.running = False
                    self.last_message = f"在 {sid} 处暂停：{res.get('message')}"
                    return

                shot.status = "image_prompt_filled" if stage == "image" else "video_prompt_filled"
                shot.record_event(f"relay_fill_{stage}", f"智能接力已自动填入 {sid} 提示词，等待人工点击生成")
                save_project_state(state, checkpoint_action=f"智能接力已填入 {sid} ({idx + 1}/{len(targets)})")

                banner_msg = f"越境食旅接力 ({idx + 1}/{len(targets)})：已自动填好 {sid}《{shot.scene_title}》，请点右下角【→ 开始生成】"
                await asyncio.to_thread(show_banner_in_flow_tab, banner_msg, False)
                self.last_message = f"已自动填好 {sid}《{shot.scene_title}》({idx + 1}/{len(targets)}) — 请在 Chrome 点一下【→ 开始生成】，点完后下一镜会自动接力填入！"

                # 3. 监测用户在 Flow 页面点击【开始生成】（触发后 is_generating 变 True 或输入框清空归 0）
                submitted = False
                while self.running:
                    await asyncio.sleep(1.2)
                    st_box = await asyncio.to_thread(read_flow_box_state)
                    if not st_box.get("ok"):
                        continue
                    if st_box.get("is_generating") or int(st_box.get("text_len", 999)) == 0:
                        # 再等 0.6s 确认是点发送进入生成，还是用户点清除
                        await asyncio.sleep(0.6)
                        st_box2 = await asyncio.to_thread(read_flow_box_state)
                        if st_box2.get("is_generating") or int(st_box2.get("text_len", 999)) == 0:
                            submitted = True
                            break

                if not self.running or not submitted:
                    break

                # 4. 记录本镜已发送，等待本镜生成完成后自动循环填下一镜！
                state = load_project_state(project_id)
                shot = find_shot(state, sid)
                shot.status = "image_submitted" if stage == "image" else "video_submitted"
                shot.record_event(f"relay_submitted_{stage}", f"监测到 {sid} 已在 Flow 开始生成")
                save_project_state(state, checkpoint_action=f"{sid} 已在 Flow 开始生成 ({idx + 1}/{len(targets)})")
                self.completed_shots.append(sid)

                if idx < len(targets) - 1:
                    next_sid = targets[idx + 1]
                    wait_banner = f"✓ {sid} 生成中 ({idx + 1}/{len(targets)})... 生成完毕后将自动为您填入下一镜 {next_sid}"
                    await asyncio.to_thread(show_banner_in_flow_tab, wait_banner, True)
                    self.last_message = wait_banner
                    # 等待 <flow-stop-icon-button> 出现并结束
                    await asyncio.sleep(2.0)
                    while self.running:
                        st_gen = await asyncio.to_thread(read_flow_box_state)
                        if not st_gen.get("is_generating"):
                            break
                        await asyncio.sleep(1.8)

            if self.running:
                self.running = False
                done_msg = f"🎉 全部 {len(self.completed_shots)}/{len(targets)} 个镜头已完成接力投喂！"
                self.last_message = done_msg
                await asyncio.to_thread(show_banner_in_flow_tab, done_msg, False)
        except asyncio.CancelledError:
            self.running = False
        except Exception as e:
            self.running = False
            self.last_message = f"接力队列中断: {e}"


batch_queue = FlowBatchQueueManager()
