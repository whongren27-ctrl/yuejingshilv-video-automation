"""越境食旅 AI 视频自动化（第一版）FastAPI 本地控制服务端。"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal, Optional

import imageio_ffmpeg
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.antigravity_bridge import (
    generate_post_production_package,
    inspect_antigravity_capabilities,
    refresh_agy_job_status,
    submit_to_antigravity,
)
from app.asset_matcher import (
    auto_bind_recent_system_downloads,
    auto_ingest_inbox,
    bind_asset_to_shot,
    bind_full_scene_video,
    scan_candidate_downloads,
)
from app.chrome_applescript import batch_click_flow_downloads, probe_chrome_flow_via_applescript
from app.ext_bridge import EXTENSION_DIR, ext_bridge, open_url_in_regular_chrome
from app.flow_connector import CHROME_EXECUTABLE, copy_to_macos_clipboard, flow_manager
from app.flow_queue import (
    batch_queue,
    compose_flow_agent_pack,
    compose_shot_prompt,
    dispatch_single_prompt_to_flow,
)
from app.local_composer import compose_local_preview
from app.mock_generator import generate_mock_shot_image, generate_mock_shot_video
from app.models import SHOT_STATUS_LABELS, now_iso
from app.storage import (
    BASE_DIR,
    EXAMPLES_DIR,
    compute_resume_plan,
    create_new_project,
    ensure_root_dirs,
    find_shot,
    get_project_dir,
    list_projects,
    load_project_state,
    save_project_state,
)
from app.task_parser import get_chatgpt_prompt_template, parse_gpt_task_content


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_root_dirs()
    yield
    await flow_manager.close()


app = FastAPI(
    title="越境食旅 AI 视频自动化控制台 v1",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_private_network_access_headers(request: Request, call_next):
    """允许从 https://*.github.io 在线控制台页面通过 Chrome Private Network Access 直连本机 127.0.0.1:8788。"""
    if request.method == "OPTIONS" and request.headers.get("access-control-request-private-network") == "true":
        return Response(
            status_code=204,
            headers={
                "Access-Control-Allow-Origin": request.headers.get("origin", "*"),
                "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
                "Access-Control-Allow-Headers": "*",
                "Access-Control-Allow-Private-Network": "true",
            },
        )
    response = await call_next(request)
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    response.headers["Access-Control-Allow-Origin"] = "*"
    return response

STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _build_project_response(project_id: str) -> dict[str, Any]:
    state = load_project_state(project_id)
    job_info = refresh_agy_job_status(state)
    resume = compute_resume_plan(state)
    return {
        "project": state.model_dump(mode="json"),
        "project_dir": str(get_project_dir(project_id)),
        "resume_plan": resume,
        "status_labels": SHOT_STATUS_LABELS,
        "agy_log_excerpt": job_info.get("log_excerpt", ""),
    }


@app.get("/standalone_engine.js")
async def serve_standalone_engine_js() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "standalone_engine.js"), media_type="application/javascript")


@app.get("/", response_class=HTMLResponse)
async def index_page() -> HTMLResponse:
    html_file = STATIC_DIR / "index.html"
    return HTMLResponse(html_file.read_text(encoding="utf-8"))


@app.get("/api/env")
async def get_environment_status() -> dict[str, Any]:
    chrome_ver = ""
    if CHROME_EXECUTABLE.exists():
        try:
            r = subprocess.run([str(CHROME_EXECUTABLE), "--version"], capture_output=True, text=True, timeout=3)
            chrome_ver = r.stdout.strip()
        except Exception:
            chrome_ver = "已安装"

    ffmpeg_path = ""
    try:
        ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass

    return {
        "chrome": {
            "installed": CHROME_EXECUTABLE.exists(),
            "path": str(CHROME_EXECUTABLE),
            "version": chrome_ver,
        },
        "chatgpt_desktop_installed": Path("/Applications/ChatGPT.app").exists(),
        "codex_installed": shutil.which("codex") is not None,
        "antigravity": inspect_antigravity_capabilities(),
        "video_toolchain": {
            "ffmpeg_exe": ffmpeg_path,
            "edge_tts": True,
            "macos_say": Path("/usr/bin/say").exists(),
            "videofusion_installed": Path("/Applications/VideoFusion-macOS.app").exists(),
        },
        "cost_policy": {
            "paid_api_enabled": False,
            "flow_credit_protection": "首次实际运行需手动解锁确认，测试默认零积分模拟",
        },
    }


@app.get("/api/gpt-template")
async def get_gpt_template() -> dict[str, Any]:
    examples = sorted(f.name for f in EXAMPLES_DIR.iterdir() if f.is_file() and not f.name.startswith("."))
    return {
        "prompt_template": get_chatgpt_prompt_template(),
        "examples": examples,
    }


@app.get("/api/examples/{filename}")
async def get_example_content(filename: str) -> dict[str, str]:
    safe_name = Path(filename).name
    fpath = EXAMPLES_DIR / safe_name
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="示例文件不存在")
    return {"filename": safe_name, "content": fpath.read_text(encoding="utf-8")}


@app.get("/api/projects")
async def api_list_projects() -> dict[str, Any]:
    return {"projects": list_projects()}


class ImportTextRequest(BaseModel):
    raw_text: str


@app.post("/api/projects/import")
async def api_import_project(req: ImportTextRequest) -> dict[str, Any]:
    try:
        parsed = parse_gpt_task_content(req.raw_text)
        created = create_new_project(parsed, req.raw_text)
        return _build_project_response(created.project_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/projects/import-file")
async def api_import_project_file(file: UploadFile = File(...)) -> dict[str, Any]:
    raw_bytes = await file.read()
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raw_text = raw_bytes.decode("gb18030", errors="replace")
    try:
        parsed = parse_gpt_task_content(raw_text)
        created = create_new_project(parsed, raw_text)
        return _build_project_response(created.project_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/projects/{project_id}")
async def api_get_project(project_id: str) -> dict[str, Any]:
    try:
        return _build_project_response(project_id)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.get("/api/projects/{project_id}/media/{rel_path:path}")
async def api_serve_project_media(project_id: str, rel_path: str) -> FileResponse:
    pdir = get_project_dir(project_id).resolve()
    target = (pdir / rel_path).resolve()
    if not str(target).startswith(str(pdir)) or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="媒体文件不存在")
    return FileResponse(str(target))


class OpenFinderRequest(BaseModel):
    subfolder: str = ""


@app.post("/api/projects/{project_id}/open-finder")
async def api_open_finder(project_id: str, req: OpenFinderRequest) -> dict[str, Any]:
    pdir = get_project_dir(project_id).resolve()
    target = (pdir / req.subfolder).resolve() if req.subfolder else pdir
    if not str(target).startswith(str(pdir)) or not target.exists():
        target = pdir
    subprocess.run(["/usr/bin/open", str(target)], check=False)
    return {"ok": True, "opened": str(target)}


class GateDecisionRequest(BaseModel):
    status: Literal["pending_review", "approved", "changes_requested"]
    note: str = ""


@app.post("/api/projects/{project_id}/gates/{gate_name}")
async def api_update_gate(project_id: str, gate_name: str, req: GateDecisionRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    if gate_name not in ("topic_review", "images_review", "final_video_review"):
        raise HTTPException(status_code=400, detail="未知的审核节点")

    gate = getattr(state.review_gates, gate_name)
    gate.status = req.status
    gate.note = req.note
    gate.reviewed_at = now_iso()

    if gate_name == "topic_review" and req.status == "approved":
        for s in state.shots:
            if s.status == "pending":
                s.status = "prompt_ready"
                s.record_event("topic_approved", "选题与脚本人工审核通过，镜头进入待生图状态")

    label_map = {
        "topic_review": "选题与脚本人工审核",
        "images_review": "分镜图片总审核",
        "final_video_review": "成片人工审核",
    }
    save_project_state(state, checkpoint_action=f"{label_map[gate_name]}更新为: {req.status}")
    return _build_project_response(project_id)


class SafetyConfirmRequest(BaseModel):
    confirmed: bool
    flow_submission_mode: Literal["fill_only", "auto_submit"] = "fill_only"


@app.post("/api/projects/{project_id}/safety/confirm")
async def api_update_safety(project_id: str, req: SafetyConfirmRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    state.safety.first_live_generation_confirmed = req.confirmed
    state.safety.flow_submission_mode = req.flow_submission_mode
    state.safety.confirmed_at = now_iso() if req.confirmed else None
    save_project_state(
        state,
        checkpoint_action=(
            f"用户已确认解锁首次 Flow 实际操作（模式：{req.flow_submission_mode}）"
            if req.confirmed
            else "已重新锁定 Flow 实际生成保护阀"
        ),
    )
    return _build_project_response(project_id)


class ShotUpdateRequest(BaseModel):
    scene_title: Optional[str] = None
    duration_sec: Optional[float] = None
    narration: Optional[str] = None
    tts_text: Optional[str] = None
    image_prompt: Optional[str] = None
    video_prompt: Optional[str] = None
    highlight_keywords: Optional[list[str]] = None
    flow_project_url: Optional[str] = None


@app.put("/api/projects/{project_id}/shots/{shot_id}")
async def api_update_shot(project_id: str, shot_id: str, req: ShotUpdateRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    shot = find_shot(state, shot_id)
    if req.scene_title is not None:
        shot.scene_title = req.scene_title
    if req.duration_sec is not None:
        shot.duration_sec = req.duration_sec
    if req.narration is not None:
        shot.narration = req.narration
    if req.tts_text is not None:
        shot.tts_text = req.tts_text
    if req.image_prompt is not None:
        shot.image_prompt = req.image_prompt
    if req.video_prompt is not None:
        shot.video_prompt = req.video_prompt
    if req.highlight_keywords is not None:
        shot.highlight_keywords = req.highlight_keywords
    if req.flow_project_url is not None:
        state.flow_project_url = req.flow_project_url
    shot.record_event("edited", "用户手动更新了镜头提示词或文案")
    save_project_state(state, checkpoint_action=f"已保存 {shot.shot_id} 提示词/文案修改")
    return _build_project_response(project_id)


class ImageReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    note: str = ""


@app.post("/api/projects/{project_id}/shots/{shot_id}/review-image")
async def api_review_shot_image(project_id: str, shot_id: str, req: ImageReviewRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    shot = find_shot(state, shot_id)
    if req.decision == "approve":
        if not shot.image_file:
            raise HTTPException(status_code=400, detail=f"{shot.shot_id} 尚未归档分镜图片，不能标记过审")
        shot.status = "image_approved" if not shot.video_file else "video_downloaded"
        shot.image_review_note = req.note
        shot.record_event("image_approved", f"分镜图人工审核通过。{req.note}".strip())
        # 若全部镜头图片均已通过，自动将项目图片总闸门置为 approved
        if all(
            s.status in ("image_approved", "video_prompt_filled", "video_submitted", "video_downloaded")
            for s in state.shots
        ):
            state.review_gates.images_review.status = "approved"
            state.review_gates.images_review.reviewed_at = now_iso()
    else:
        shot.status = "image_rejected"
        shot.image_review_note = req.note
        shot.record_event("image_rejected", f"分镜图驳回重绘。{req.note}".strip())
        state.review_gates.images_review.status = "changes_requested"

    save_project_state(state, checkpoint_action=f"{shot.shot_id} 分镜图审核: {req.decision}")
    return _build_project_response(project_id)


@app.post("/api/projects/{project_id}/shots/approve-all-images")
async def api_approve_all_images(project_id: str) -> dict[str, Any]:
    state = load_project_state(project_id)
    approved_cnt = 0
    for s in state.shots:
        # 支持两种常见工作流：① 已下载分镜图到本地 01_images 后过审；② 直接在 Google Flow 画布内审完图后一键确认过审进入生视频
        if s.status != "video_downloaded":
            s.status = "image_approved"
            s.record_event("image_approved", "人工确认分镜图审核通过（解锁图生视频阶段）")
        approved_cnt += 1
    if len(state.shots) > 0:
        state.review_gates.images_review.status = "approved"
        state.review_gates.images_review.reviewed_at = now_iso()
    save_project_state(state, checkpoint_action=f"已确认全部 {approved_cnt} 镜分镜图审核通过，已解锁图生视频")
    return _build_project_response(project_id)


class ExtSyncRequest(BaseModel):
    tab_id: int = 0
    tab_url: str = ""
    dom: dict[str, Any] = {}


@app.post("/api/ext/sync")
async def api_ext_sync(req: ExtSyncRequest) -> dict[str, Any]:
    cmd = ext_bridge.record_sync(req.tab_url, req.dom)
    return {"ok": True, "pending_command": cmd}


class ExtAckRequest(BaseModel):
    command_id: str
    result: dict[str, Any] = {}


@app.post("/api/ext/ack")
async def api_ext_ack(req: ExtAckRequest) -> dict[str, Any]:
    ext_bridge.record_ack(req.command_id, req.result)
    return {"ok": True}


class ExtDownloadCompleteRequest(BaseModel):
    filename: str
    mime: str = ""
    url_host: str = ""


@app.post("/api/ext/download-complete")
async def api_ext_download_complete(req: ExtDownloadCompleteRequest) -> dict[str, Any]:
    bound = ext_bridge.handle_download_complete(req.filename)
    return {"ok": True, "auto_bound": bound}


@app.get("/api/ext/status")
async def api_ext_status() -> dict[str, Any]:
    st = ext_bridge.status_summary()
    as_probe = await asyncio.to_thread(probe_chrome_flow_via_applescript)
    applescript_ok = bool(as_probe.get("ok"))
    st["applescript_ready"] = applescript_ok
    st["applescript_error_code"] = as_probe.get("error_code", "")
    st["direct_control_ready"] = applescript_ok or st["extension_connected"]
    if applescript_ok and not st["extension_connected"]:
        st["input_area_detected"] = len(as_probe.get("prompt_inputs", [])) > 0
        st["tab_url"] = as_probe.get("current_url", "")
        st["dom"] = as_probe
    st["batch_queue"] = batch_queue.status_dict()
    return st


@app.post("/api/ext/open-folder")
async def api_open_ext_folder() -> dict[str, Any]:
    subprocess.run(["/usr/bin/open", "-R", str(EXTENSION_DIR)], check=False)
    subprocess.run(
        ["/usr/bin/osascript", "-e", 'tell application "Google Chrome" to activate'],
        check=False,
    )
    return {"ok": True, "extension_dir": str(EXTENSION_DIR)}


class FlowProbeRequest(BaseModel):
    target_url: str = "https://flow.google.com/"
    project_id: Optional[str] = None
    headless: bool = False


@app.post("/api/flow/probe")
async def api_flow_probe(req: FlowProbeRequest) -> dict[str, Any]:
    try:
        if req.project_id:
            ext_bridge.active_project_id = req.project_id
            state = load_project_state(req.project_id)
            if req.target_url and req.target_url != "https://flow.google.com/":
                state.flow_project_url = req.target_url
                save_project_state(state)

        # 自动化测试使用 headless=True；用户交互点击时 (headless=False) 直接打开用户日常的正常 Google Chrome，避免触发 Google 登录「此浏览器不安全」拦截
        if req.headless:
            return await flow_manager.probe_flow_ui(
                target_url=req.target_url,
                headless=True,
                project_id=req.project_id,
            )

        await flow_manager.close()
        open_url_in_regular_chrome(req.target_url or "https://flow.google.com/")
        await asyncio.sleep(1.0)

        as_probe = await asyncio.to_thread(probe_chrome_flow_via_applescript)
        if as_probe.get("ok"):
            inputs_cnt = len(as_probe.get("prompt_inputs", []))
            return {
                "checked_at": now_iso(),
                "mode": "applescript_direct_chrome",
                "auth_status": "unauthenticated" if as_probe.get("is_landing_or_login") else "authenticated_ready",
                "input_area_detected": inputs_cnt > 0,
                "summary": (
                    f"已直连你的正常 Google Chrome！识别到 {inputs_cnt} 个 Flow 提示词输入框，现在可直接一键自动发送单镜或全套 12 镜提示词。"
                    if inputs_cnt > 0
                    else "已直连你的正常 Google Chrome！请在 Flow 页面点击进入或新建一个项目（让底部提示词输入框出现），即可全自动发送提示词。"
                ),
                "dom": as_probe,
            }

        st = ext_bridge.status_summary()
        if st["extension_connected"]:
            inputs_cnt = len(st["dom"].get("prompt_inputs", []))
            msg = (
                f"已连通你的正常 Google Chrome（桥接扩展在线）！当前页面已识别到 {inputs_cnt} 个提示词输入框。"
                if inputs_cnt > 0
                else "已连通你的正常 Google Chrome（桥接扩展在线）！请在 Chrome 中进入具体 Flow 项目编辑页，即可一键自动填入提示词。"
            )
            return {
                "checked_at": now_iso(),
                "mode": "regular_chrome_with_extension",
                "auth_status": st["auth_status"],
                "input_area_detected": st["input_area_detected"],
                "summary": msg,
                "dom": st["dom"],
            }

        return {
            "checked_at": now_iso(),
            "mode": "regular_chrome_needs_one_toggle",
            "auth_status": "needs_js_toggle",
            "input_area_detected": False,
            "summary": "已在你的正常 Chrome 打开 Google Flow！最后只需 1 秒开启自动控制：切到 Chrome，点屏幕最顶部菜单栏【查看】→【开发者】→ 勾选【允许 Apple 事件中的 JavaScript】（不用装任何插件，勾选后程序就能自己把全部提示词自动送进 Flow）！",
            "dom": {
                "current_url": req.target_url,
                "prompt_inputs": [],
                "file_inputs": [],
                "applescript_hint": as_probe.get("message", ""),
            },
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"打开 Google Flow 失败: {e}")


class FlowPrepareShotRequest(BaseModel):
    stage: Literal["image", "video"] = "image"
    allow_auto_click_generate: bool = False


@app.post("/api/projects/{project_id}/shots/{shot_id}/flow-prepare")
async def api_flow_prepare_shot(project_id: str, shot_id: str, req: FlowPrepareShotRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    if state.review_gates.topic_review.status != "approved":
        raise HTTPException(status_code=403, detail="【选题人工审核节点】尚未通过：请先在界面顶部审核通过选题与脚本。")

    shot = find_shot(state, shot_id)
    if req.stage == "video" and shot.status not in (
        "image_approved",
        "video_prompt_filled",
        "video_submitted",
        "video_downloaded",
    ):
        raise HTTPException(status_code=403, detail=f"【图片人工审核节点】拦截：{shot.shot_id} 的分镜图片尚未通过人工审核。")

    if not state.safety.first_live_generation_confirmed:
        payload = _build_project_response(project_id)
        payload["flow_result"] = {
            "ok": False,
            "requires_first_run_confirmation": True,
            "message": "首次实际向 Google Flow 提交生成操作前需要您确认（防止消耗 Flow 积分）。",
        }
        return payload

    raw_prompt = shot.image_prompt if req.stage == "image" else shot.video_prompt
    if not raw_prompt.strip():
        raise HTTPException(status_code=400, detail=f"{shot.shot_id} 的提示词为空。")

    composed_prompt = compose_shot_prompt(state, shot, req.stage)
    ext_bridge.active_project_id = project_id
    ext_bridge.active_waiting_shot = (project_id, shot.shot_id)

    pdir = get_project_dir(project_id)
    if req.stage == "video" and shot.image_file and (pdir / shot.image_file).exists():
        subprocess.run(["/usr/bin/open", "-R", str(pdir / shot.image_file)], check=False)

    auto_sub = bool(req.allow_auto_click_generate and state.safety.flow_submission_mode == "auto_submit")
    send_res = await dispatch_single_prompt_to_flow(
        project_id=project_id,
        label=shot.shot_id,
        prompt_text=composed_prompt,
        stage=req.stage,
        auto_click_submit=auto_sub,
        flow_url=state.flow_project_url or "https://flow.google.com/",
        activate_chrome=True,
    )

    clicked = bool(send_res.get("clicked_generate"))
    shot.status = (
        ("image_submitted" if clicked else "image_prompt_filled")
        if req.stage == "image"
        else ("video_submitted" if clicked else "video_prompt_filled")
    )
    shot.record_event(f"flow_{req.stage}", send_res.get("message", ""))
    save_project_state(state, checkpoint_action=f"{shot.shot_id} 提示词发送状态: {send_res.get('channel')}")
    payload = _build_project_response(project_id)
    payload["flow_result"] = send_res
    return payload


class FlowBatchStartRequest(BaseModel):
    stage: Literal["image", "video"] = "image"
    interval_sec: int = 25
    auto_click_submit: bool = True
    only_unfinished: bool = True


@app.post("/api/projects/{project_id}/flow/batch-start")
async def api_flow_batch_start(project_id: str, req: FlowBatchStartRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    if not state.safety.first_live_generation_confirmed:
        return {
            "ok": False,
            "requires_first_run_confirmation": True,
            "message": "首次实际向 Google Flow 自动发送提示词前需您确认解锁。",
        }
    try:
        q_status = batch_queue.start_batch(
            project_id=project_id,
            stage=req.stage,
            interval_sec=req.interval_sec,
            auto_click_submit=req.auto_click_submit,
            only_unfinished=req.only_unfinished,
        )
        return {"ok": True, "batch_queue": q_status}
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/flow/batch-stop")
async def api_flow_batch_stop() -> dict[str, Any]:
    return {"ok": True, "batch_queue": batch_queue.stop()}


class FlowAgentPackRequest(BaseModel):
    stage: Literal["image", "video"] = "image"
    auto_click_submit: bool = False


@app.post("/api/projects/{project_id}/flow/send-agent-pack")
async def api_flow_send_agent_pack(project_id: str, req: FlowAgentPackRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    if state.review_gates.topic_review.status != "approved":
        raise HTTPException(status_code=403, detail="请先通过【审核节点 1：选题与脚本】。")
    if req.stage == "video" and state.review_gates.images_review.status != "approved":
        raise HTTPException(
            status_code=403,
            detail="【图片人工审核节点】拦截：请先在上方『审核节点 2：分镜图片』点击『确认分镜图已过审（解锁生视频）』。",
        )
    if not state.safety.first_live_generation_confirmed:
        return {
            "ok": False,
            "requires_first_run_confirmation": True,
            "message": "首次实际向 Google Flow 发送提示词前需您确认解锁。",
        }
    pack_text = compose_flow_agent_pack(state, req.stage)
    stage_name = "图生视频" if req.stage == "video" else "分镜生图"
    res = await dispatch_single_prompt_to_flow(
        project_id=project_id,
        label=f"全套{len(state.shots)}镜{stage_name}Agent指令包",
        prompt_text=pack_text,
        stage=req.stage,
        auto_click_submit=req.auto_click_submit,
        flow_url=state.flow_project_url or "https://flow.google.com/",
        activate_chrome=True,
    )
    payload = _build_project_response(project_id)
    payload["flow_result"] = res
    return payload


class FlowBatchDownloadRequest(BaseModel):
    media_filter: Literal["all", "image", "video"] = "video"


@app.post("/api/projects/{project_id}/flow/batch-download")
async def api_flow_batch_download(project_id: str, req: FlowBatchDownloadRequest) -> dict[str, Any]:
    """一键从 Flow 页面自动触发批量下载，并在等待下载落盘后自动从 ~/Downloads 按序归档重命名进项目目录（彻底免去手动上传）。"""
    ext_bridge.active_project_id = project_id
    dl_before = set((Path.home() / "Downloads").glob("*")) if (Path.home() / "Downloads").exists() else set()

    res = await batch_click_flow_downloads(media_filter=req.media_filter)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("message") or "批量触发下载失败")

    # 等待 Chrome 把新触发的文件下载完成（没有 .crdownload 临时文件）
    dl_dir = Path.home() / "Downloads"
    expected_new = int(res.get("triggered_count", 0))
    for _ in range(25):
        await asyncio.sleep(1.0)
        if not dl_dir.exists():
            break
        in_progress = list(dl_dir.glob("*.crdownload"))
        current_files = set(dl_dir.glob("*")) - dl_before
        finished_new = [f for f in current_files if not f.name.endswith(".crdownload") and not f.name.startswith(".")]
        if not in_progress and len(finished_new) >= expected_new:
            break

    # 自动把刚刚新下载的文件按时间顺序归档入库 S01..S12
    state = load_project_state(project_id)
    kind = "image" if req.media_filter == "image" else "video"
    bound = auto_bind_recent_system_downloads(state, media_kind=kind, recent_minutes=15)
    payload = _build_project_response(project_id)
    payload["download_sync_result"] = {
        "triggered": expected_new,
        "auto_archived_count": len(bound),
        "archived_items": bound,
        "message": f"已从 Flow 自动下载并直接归档入库 {len(bound)} 个{ '图片' if kind == 'image' else '视频' }文件（无需手动上传）！",
    }
    return payload


class AutoSyncDownloadsRequest(BaseModel):
    media_kind: Literal["video", "image"] = "video"
    as_full_scene_video: bool = False


@app.post("/api/projects/{project_id}/downloads/auto-sync")
async def api_auto_sync_system_downloads(project_id: str, req: AutoSyncDownloadsRequest) -> dict[str, Any]:
    """将用户自己在浏览器点下载到 ~/Downloads 的素材一键按序自动入库（或一键导入单条 60s 整段导出视频）。"""
    state = load_project_state(project_id)
    dl_dir = Path.home() / "Downloads"
    if req.as_full_scene_video:
        mp4s = sorted(
            (f for f in dl_dir.glob("*.mp4") if f.is_file()),
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )
        if not mp4s:
            raise HTTPException(status_code=404, detail="在 ~/Downloads 中未找到 .mp4 视频文件")
        saved = bind_full_scene_video(state, mp4s[0], move_source=False)
        payload = _build_project_response(project_id)
        payload["sync_message"] = f"已自动从 ~/Downloads 抓取最新整段视频并归档为 {saved}"
        return payload

    bound = auto_bind_recent_system_downloads(state, media_kind=req.media_kind, recent_minutes=120)
    if not bound:
        raise HTTPException(status_code=404, detail="在 ~/Downloads 中未找到近期新下载的待归档素材")
    payload = _build_project_response(project_id)
    payload["sync_message"] = f"已自动从 ~/Downloads 按序归档 {len(bound)} 个素材到项目目录！"
    return payload


class CopyPromptRequest(BaseModel):
    stage: Literal["image", "video"] = "image"


@app.post("/api/projects/{project_id}/shots/{shot_id}/copy-prompt")
async def api_copy_shot_prompt(project_id: str, shot_id: str, req: CopyPromptRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    shot = find_shot(state, shot_id)
    raw = shot.image_prompt if req.stage == "image" else shot.video_prompt
    composed = (
        f"{raw.strip()}\n\n[Global Visual Style]: {state.visual_style.strip()}"
        if state.visual_style.strip() and state.visual_style.strip() not in raw
        else raw.strip()
    )
    ok = copy_to_macos_clipboard(composed)
    return {"ok": ok, "prompt": composed}


@app.post("/api/projects/{project_id}/shots/{shot_id}/upload-asset")
async def api_upload_shot_asset(
    project_id: str,
    shot_id: str,
    kind: Optional[str] = Form(default=None),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    state = load_project_state(project_id)
    pdir = get_project_dir(project_id)
    inbox = pdir / "03_inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename or "upload.bin").name
    tmp_dest = inbox / f"_upload_{safe_name}"
    tmp_dest.write_bytes(await file.read())
    try:
        bind_res = bind_asset_to_shot(
            state,
            shot_id=shot_id,
            source_path=tmp_dest,
            asset_kind=kind,
            source_label="manual_upload",
            move_source=True,
        )
        payload = _build_project_response(project_id)
        payload["bind_result"] = bind_res
        return payload
    except Exception as e:
        tmp_dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/projects/{project_id}/downloads/scan")
async def api_scan_downloads(project_id: str, include_system: bool = True) -> dict[str, Any]:
    state = load_project_state(project_id)
    items = scan_candidate_downloads(state, include_system_downloads=include_system)
    return {"candidates": items}


class BindDownloadRequest(BaseModel):
    full_path: str
    shot_id: Optional[str] = None
    as_full_scene_video: bool = False
    move_source: bool = False


@app.post("/api/projects/{project_id}/downloads/bind")
async def api_bind_download(project_id: str, req: BindDownloadRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    src = Path(req.full_path).expanduser().resolve()
    pdir = get_project_dir(project_id).resolve()
    dl_dir = (Path.home() / "Downloads").resolve()
    if not (str(src).startswith(str(pdir)) or str(src).startswith(str(dl_dir))):
        raise HTTPException(status_code=403, detail="仅允许从项目 03_inbox 或 ~/Downloads 目录归档媒体文件")

    try:
        if req.as_full_scene_video:
            saved = bind_full_scene_video(state, src, move_source=req.move_source)
            payload = _build_project_response(project_id)
            payload["bind_result"] = {"saved_as": saved, "kind": "full_scene_video"}
            return payload

        if not req.shot_id:
            raise ValueError("请指定要绑定的镜头编号（如 S01）")
        res = bind_asset_to_shot(
            state,
            shot_id=req.shot_id,
            source_path=src,
            source_label="downloads_matcher",
            move_source=req.move_source,
        )
        payload = _build_project_response(project_id)
        payload["bind_result"] = res
        return payload
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/projects/{project_id}/downloads/auto-inbox")
async def api_auto_inbox(project_id: str) -> dict[str, Any]:
    state = load_project_state(project_id)
    matched = auto_ingest_inbox(state)
    payload = _build_project_response(project_id)
    payload["matched"] = matched
    return payload


class MockGenerateRequest(BaseModel):
    target: Literal["all_images", "all_videos", "shot_image", "shot_video"]
    shot_id: Optional[str] = None


@app.post("/api/projects/{project_id}/mock/generate")
async def api_generate_mock_assets(project_id: str, req: MockGenerateRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    if state.review_gates.topic_review.status != "approved":
        raise HTTPException(status_code=403, detail="请先通过【审核节点 1：选题与分镜脚本】后再生成模拟素材")

    generated: list[dict[str, Any]] = []
    if req.target == "shot_image" and req.shot_id:
        generated.append(generate_mock_shot_image(state, req.shot_id))
    elif req.target == "shot_video" and req.shot_id:
        shot = find_shot(state, req.shot_id)
        if shot.status not in ("image_approved", "video_prompt_filled", "video_submitted", "video_downloaded"):
            raise HTTPException(status_code=403, detail=f"请先审核通过 {shot.shot_id} 的分镜图后再生成模拟视频")
        generated.append(generate_mock_shot_video(state, req.shot_id))
    elif req.target == "all_images":
        for s in state.shots:
            generated.append(generate_mock_shot_image(state, s.shot_id))
    elif req.target == "all_videos":
        unapproved = [
            s.shot_id for s in state.shots
            if s.status not in ("image_approved", "video_prompt_filled", "video_submitted", "video_downloaded")
        ]
        if unapproved:
            raise HTTPException(
                status_code=403,
                detail=f"【图片人工审核节点】拦截：以下镜头分镜图尚未审核通过: {', '.join(unapproved)}",
            )
        for s in state.shots:
            generated.append(generate_mock_shot_video(state, s.shot_id))

    payload = _build_project_response(project_id)
    payload["mock_generated"] = generated
    return payload


class AntigravitySubmitRequest(BaseModel):
    channel: Literal["package_only", "agy_cli_background", "agy_cli_terminal", "desktop_connect_api"] = "package_only"


@app.post("/api/projects/{project_id}/post/submit")
async def api_submit_post_production(project_id: str, req: AntigravitySubmitRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    try:
        res = submit_to_antigravity(state, channel=req.channel)
        payload = _build_project_response(project_id)
        payload["submit_result"] = res
        return payload
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class LocalComposeRequest(BaseModel):
    prefer_offline_mock_tts: bool = False


@app.post("/api/projects/{project_id}/post/local-compose")
async def api_local_compose(project_id: str, req: LocalComposeRequest) -> dict[str, Any]:
    state = load_project_state(project_id)
    try:
        res = await compose_local_preview(state, prefer_offline_mock_tts=req.prefer_offline_mock_tts)
        payload = _build_project_response(project_id)
        payload["compose_result"] = res
        return payload
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
