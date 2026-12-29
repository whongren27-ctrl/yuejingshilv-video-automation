"""Antigravity 桌面端与 `agy` CLI 后期任务生成与自动提交通道。

经本机实测确认的 Antigravity 真实入口：
1. Antigravity CLI (`~/.local/bin/agy`, v1.5.4)：
   - 已登录 Google AI Pro 模型权限，支持 `--print` 后台非交互自动执行与 `--prompt-interactive` 终端交互启动。
2. Antigravity Desktop Connect API (`ConversationService/CreateConversation`)：
   - 当进程具备 `ANTIGRAVITY_LS_ADDRESS` 与 `ANTIGRAVITY_CSRF_TOKEN` 环境变量时，可直接通过 HTTP+JSON 在桌面端侧边栏创建会话并注入后期指令。
3. Antigravity Desktop 应用唤起 (`/Applications/Antigravity.app` + 剪贴板复制指令)：
   - 任何情况下均可先生成完整的 `04_post_production/ANTIGRAVITY_POST_TASK.md` 与 `post_manifest.json` 及双击运行脚本 `submit_to_antigravity.command`。
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

from app.flow_connector import copy_to_macos_clipboard
from app.models import ProjectState, now_iso
from app.storage import get_project_dir, save_project_state

AGY_CLI_PATH = Path(shutil.which("agy") or (Path.home() / ".local" / "bin" / "agy"))
ANTIGRAVITY_APP_PATH = Path("/Applications/Antigravity.app")
ANTIGRAVITY_IDE_PATH = Path("/Applications/Antigravity IDE.app")

# 追踪正在后台执行的 agy 子进程
_RUNNING_AGY_PROCS: dict[str, subprocess.Popen[str]] = {}


def inspect_antigravity_capabilities() -> dict[str, Any]:
    """实时检查本机可用的 Antigravity 自动化入口。"""
    cli_exists = AGY_CLI_PATH.exists() and os.access(AGY_CLI_PATH, os.X_OK)
    cli_version = ""
    if cli_exists:
        try:
            res = subprocess.run(
                [str(AGY_CLI_PATH), "--version"],
                capture_output=True,
                text=True,
                timeout=4,
            )
            cli_version = (res.stdout or res.stderr).strip()
        except Exception:
            pass

    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    has_csrf = bool(os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip())

    return {
        "agy_cli": {
            "available": cli_exists,
            "path": str(AGY_CLI_PATH),
            "version": cli_version,
            "modes": ["agy_cli_background", "agy_cli_terminal"] if cli_exists else [],
        },
        "desktop_app": {
            "antigravity_app_installed": ANTIGRAVITY_APP_PATH.exists(),
            "antigravity_ide_installed": ANTIGRAVITY_IDE_PATH.exists(),
            "connect_service_attached": bool(ls_addr and has_csrf),
        },
    }


def generate_post_production_package(state: ProjectState) -> dict[str, str]:
    """生成完整的后期任务文件包（Markdown 任务书 + JSON 清单 + 双击提交脚本）。"""
    pdir = get_project_dir(state.project_id)
    post_dir = pdir / "04_post_production"
    post_dir.mkdir(parents=True, exist_ok=True)

    manifest_rel = "04_post_production/post_manifest.json"
    task_md_rel = "04_post_production/ANTIGRAVITY_POST_TASK.md"
    launcher_rel = "04_post_production/submit_to_antigravity.command"

    req = state.post_requirements
    out_sub_rel = f"05_exports/{state.project_code}_final_sub.mp4"
    out_nosub_rel = f"05_exports/{state.project_code}_final_nosub.mp4"
    out_srt_rel = f"04_post_production/subtitles/{state.project_code}.srt"
    out_ass_rel = f"04_post_production/subtitles/{state.project_code}.ass"

    manifest_payload = {
        "project_id": state.project_id,
        "project_code": state.project_code,
        "project_name": state.project_name,
        "project_dir": str(pdir),
        "generated_at": now_iso(),
        "visual_style": state.visual_style,
        "full_scene_video_file": state.full_scene_video_file,
        "post_requirements": req.model_dump(),
        "expected_outputs": {
            "final_with_subtitles": out_sub_rel,
            "final_without_subtitles": out_nosub_rel,
            "srt_subtitles": out_srt_rel,
            "ass_subtitles": out_ass_rel,
        },
        "shots": [
            {
                "shot_id": s.shot_id,
                "index": s.index,
                "duration_sec": s.duration_sec,
                "scene_title": s.scene_title,
                "narration": s.narration,
                "tts_text": s.tts_text or s.narration,
                "subtitle_lines": s.subtitle_lines,
                "highlight_keywords": s.highlight_keywords,
                "camera_transition": s.camera_transition,
                "image_file": s.image_file,
                "video_file": s.video_file,
            }
            for s in state.shots
        ],
    }
    (pdir / manifest_rel).write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    shots_md_lines: list[str] = []
    for s in state.shots:
        kw_str = "、".join(s.highlight_keywords) if s.highlight_keywords else "（自动提取核心词）"
        sub_str = " / ".join(s.subtitle_lines) if s.subtitle_lines else s.narration
        shots_md_lines.append(
            f"### {s.shot_id}｜{s.scene_title}（目标时长：{s.duration_sec}s）\n"
            f"- **视频素材**：`{s.video_file or state.full_scene_video_file or '待补充'}`\n"
            f"- **首帧图片**：`{s.image_file or '无'}`\n"
            f"- **口播文案**：{s.narration}\n"
            f"- **发音校准 (`tts_text`)**：{s.tts_text or s.narration}\n"
            f"- **双行字幕分段**：{sub_str}\n"
            f"- **高亮关键词**：{kw_str}\n"
            f"- **运镜/音效备注**：{s.camera_transition or '自然衔接'}\n"
        )

    shots_block = "\n".join(shots_md_lines)
    md_content = f"""# 越境食旅 AI 后期合成任务书：{state.project_name}

- **项目目录**：`{pdir}`
- **结构化清单**：`{manifest_rel}`
- **画幅与帧率**：`{req.aspect_ratio}`（`{req.resolution}`，`{req.fps}fps`，H.264 `yuv420p`）
- **配音方案**：免费 `edge-tts`（音色：`{req.voice_name}`，语速：`{req.voice_rate}`；不调用任何收费商业 API）
- **背景音乐与混音**：{req.bgm_style}
- **字幕与包装规范**：{req.subtitle_style}
- **品牌水印要求**：{req.brand_watermark}
- **补充说明**：{req.extra_notes or '保持越境食旅栏目一致的科普纪实节奏'}

---

## 执行目标与交付产物

请在当前项目目录 `{pdir}` 下读取 `04_post_production/post_manifest.json`，完成配音生成、字幕时间轴对齐与视频合成，并将最终产物输出至：

1. **带字幕成片**：`{out_sub_rel}`
2. **无字幕纯净版**：`{out_nosub_rel}`
3. **外挂字幕文件**：`{out_srt_rel}` 与 `{out_ass_rel}`
4. **独立配音音轨**：`04_post_production/audio/{state.project_code}_voiceover_master.wav`

> 提示：本机可通过 `uv run --with edge-tts --with imageio-ffmpeg --with pillow --with soundfile --with numpy python3 ...` 直接调用免费 `edge-tts` 与静态 `ffmpeg`，严禁接入收费 API。

---

## 分镜清单与口播台本

{shots_block}
"""
    (pdir / task_md_rel).write_text(md_content, encoding="utf-8")

    prompt_one_liner = (
        f"请阅读工作区内的 {task_md_rel} 与 {manifest_rel}，"
        f"使用免费 edge-tts ({req.voice_name}) 和本地 imageio-ffmpeg 完成本期《{state.project_name}》的逐镜配音、SRT/ASS双行高亮字幕与视频合成，"
        f"输出带字幕成片到 {out_sub_rel}、无字幕版到 {out_nosub_rel}。"
    )

    launcher_script = f"""#!/bin/zsh
set -e
export PATH="$HOME/.local/bin:$HOME/Library/Python/3.9/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd {shlex.quote(str(pdir))}
echo "===================================================="
echo " 正在向 Google Antigravity (agy) 提交越境食旅后期任务"
echo " 项目：{state.project_name}"
echo "===================================================="
if command -v agy >/dev/null 2>&1; then
  agy --prompt-interactive {shlex.quote(prompt_one_liner)} --add-dir {shlex.quote(str(pdir))}
else
  echo "未找到 agy CLI，已打开项目文件夹并将任务指令复制到剪贴板。"
  printf %s {shlex.quote(prompt_one_liner)} | pbcopy
  open -a "Antigravity.app" {shlex.quote(str(pdir))}
fi
"""
    launcher_path = pdir / launcher_rel
    launcher_path.write_text(launcher_script, encoding="utf-8")
    launcher_path.chmod(launcher_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    state.post_job.package_generated = True
    state.post_job.task_markdown_file = task_md_rel
    state.post_job.manifest_file = manifest_rel
    state.post_job.launcher_script_file = launcher_rel
    if state.post_job.submission_status == "not_submitted":
        state.post_job.submission_status = "package_ready"
    state.post_job.last_message = "已生成完整后期任务包（ANTIGRAVITY_POST_TASK.md + post_manifest.json + 一键提交脚本）"
    state.post_job.updated_at = now_iso()
    save_project_state(state, checkpoint_action="已生成 Antigravity 后期任务包")

    return {
        "task_markdown_file": task_md_rel,
        "manifest_file": manifest_rel,
        "launcher_script_file": launcher_rel,
        "prompt": prompt_one_liner,
    }


def submit_to_antigravity(
    state: ProjectState,
    channel: str = "package_only",
) -> dict[str, Any]:
    """根据所选实际可用入口生成并提交后期任务。

    channel 可选值：
    - `package_only`: 仅生成完整后期任务文件包与一键脚本（最稳妥，随时可手动或双击启动）
    - `agy_cli_background`: 通过本机 `~/.local/bin/agy --print` 在后台自动启动后期 Agent
    - `agy_cli_terminal`: 唤起 macOS Terminal 窗口运行交互式 `agy --prompt-interactive`
    - `desktop_connect_api`: 若当前服务挂载了 Antigravity Desktop Connect 环境变量，直接在桌面端新建会话；否则自动打开 Antigravity.app 并复制任务指令
    """
    pkg = generate_post_production_package(state)
    pdir = get_project_dir(state.project_id)
    prompt_text = pkg["prompt"]

    if channel == "package_only":
        copy_to_macos_clipboard(prompt_text)
        return {
            "ok": True,
            "channel": "package_only",
            "package": pkg,
            "message": "已生成完整后期任务文件包，并将执行指令复制到剪贴板。",
        }

    if channel == "agy_cli_background":
        if not AGY_CLI_PATH.exists():
            raise RuntimeError(f"未检测到 agy CLI: {AGY_CLI_PATH}")
        log_path = pdir / "04_post_production" / "logs" / "agy_background.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_f = open(log_path, "w", encoding="utf-8")
        cmd = [
            str(AGY_CLI_PATH),
            "--print",
            prompt_text,
            "--add-dir",
            str(pdir),
            "--mode",
            "accept-edits",
        ]
        proc = subprocess.Popen(
            cmd,
            cwd=str(pdir),
            stdout=log_f,
            stderr=subprocess.STDOUT,
            text=True,
        )
        _RUNNING_AGY_PROCS[state.project_id] = proc
        state.post_job.submission_status = "running"
        state.post_job.submission_channel = "agy_cli_background"
        state.post_job.external_ref = f"pid:{proc.pid}"
        state.post_job.last_message = f"已通过本机 agy CLI 后台启动后期任务（PID {proc.pid}），日志写入 04_post_production/logs/agy_background.log"
        state.post_job.updated_at = now_iso()
        save_project_state(state, checkpoint_action=f"已向 agy CLI 提交后台后期任务 (PID {proc.pid})")
        return {
            "ok": True,
            "channel": "agy_cli_background",
            "pid": proc.pid,
            "log_file": "04_post_production/logs/agy_background.log",
            "package": pkg,
            "message": state.post_job.last_message,
        }

    if channel == "agy_cli_terminal":
        launcher_abs = pdir / pkg["launcher_script_file"]
        subprocess.run(["/usr/bin/open", "-a", "Terminal", str(launcher_abs)], check=True)
        state.post_job.submission_status = "running"
        state.post_job.submission_channel = "agy_cli_terminal"
        state.post_job.last_message = "已唤起 macOS 终端窗口运行交互式 agy 后期会话"
        state.post_job.updated_at = now_iso()
        save_project_state(state, checkpoint_action="已在 Terminal 启动交互式 agy 后期会话")
        return {
            "ok": True,
            "channel": "agy_cli_terminal",
            "package": pkg,
            "message": state.post_job.last_message,
        }

    if channel == "desktop_connect_api":
        ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        if ls_addr and csrf:
            url = f"http://{ls_addr}/product.v1.ConversationService/CreateConversation"
            body = json.dumps({
                "title": f"后期合成｜{state.project_name}",
                "tags": ["yuejingshilv", "post-production"],
                "prompt": [{"text": f"工作目录：{pdir}\n\n{prompt_text}"}],
            }).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                },
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp_data = json.loads(resp.read().decode("utf-8"))
            conv_id = resp_data.get("conversation", {}).get("id", "")
            state.post_job.submission_status = "running"
            state.post_job.submission_channel = "desktop_connect_api"
            state.post_job.external_ref = f"conversation:{conv_id}"
            state.post_job.last_message = f"已通过 Antigravity Desktop Connect API 直接创建后期会话 ({conv_id})"
            state.post_job.updated_at = now_iso()
            save_project_state(state, checkpoint_action="已通过 Connect API 提交至 Antigravity 桌面端")
            return {
                "ok": True,
                "channel": "desktop_connect_api",
                "conversation_id": conv_id,
                "package": pkg,
                "message": state.post_job.last_message,
            }

        # 若独立启动时无内部 LS 令牌，则优雅降级为打开 Antigravity.app 工作区并复制指令
        copy_to_macos_clipboard(prompt_text)
        if ANTIGRAVITY_APP_PATH.exists():
            subprocess.run(["/usr/bin/open", "-a", str(ANTIGRAVITY_APP_PATH), str(pdir)], check=False)
        state.post_job.submission_status = "package_ready"
        state.post_job.submission_channel = "desktop_open_workspace"
        state.post_job.last_message = "已唤起 Antigravity.app 打开项目目录，并将后期执行指令复制到剪贴板（直接粘贴发送即可）"
        state.post_job.updated_at = now_iso()
        save_project_state(state, checkpoint_action="已唤起 Antigravity.app 并复制后期任务指令")
        return {
            "ok": True,
            "channel": "desktop_open_workspace",
            "package": pkg,
            "message": state.post_job.last_message,
        }

    raise ValueError(f"未知的提交方式: {channel}")


def refresh_agy_job_status(state: ProjectState) -> dict[str, Any]:
    """检查后台 agy 进程与成片输出文件是否已生成完毕。"""
    pdir = get_project_dir(state.project_id)
    proc = _RUNNING_AGY_PROCS.get(state.project_id)
    if proc is not None:
        ret = proc.poll()
        if ret is not None:
            _RUNNING_AGY_PROCS.pop(state.project_id, None)
            if ret == 0:
                state.post_job.submission_status = "completed"
                state.post_job.last_message = "后台 agy 后期任务执行完成"
            else:
                state.post_job.submission_status = "failed"
                state.post_job.last_message = f"后台 agy 进程退出码: {ret}，请查看日志"

    # 扫描 05_exports 是否有已产出的 mp4 成片
    exports_dir = pdir / "05_exports"
    if exports_dir.exists():
        mp4s = sorted(exports_dir.glob("*.mp4"), key=lambda x: x.stat().st_mtime, reverse=True)
        for f in mp4s:
            rel = f"05_exports/{f.name}"
            if "nosub" in f.name or "无字幕" in f.name or "clean" in f.name:
                state.post_job.clean_nosub_file = rel
            elif not state.post_job.preview_sub_file or "sub" in f.name:
                state.post_job.preview_sub_file = rel
        if state.post_job.preview_sub_file and state.post_job.submission_status in ("running", "package_ready", "not_submitted"):
            if proc is None:
                state.post_job.submission_status = "completed"

    log_excerpt = ""
    log_file = pdir / "04_post_production" / "logs" / "agy_background.log"
    if log_file.exists():
        text = log_file.read_text(encoding="utf-8", errors="replace")
        log_excerpt = text[-3000:]

    save_project_state(state)
    return {
        "post_job": state.post_job.model_dump(),
        "log_excerpt": log_excerpt,
    }
