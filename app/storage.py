"""项目文件夹管理、统一命名规范与原子持久化状态存储（支持中断恢复）。"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from app.models import ProjectState, SHOT_STATUS_LABELS, ShotRecord, now_iso

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECTS_ROOT = BASE_DIR / "projects"
RUNTIME_DIR = BASE_DIR / "runtime"
EXAMPLES_DIR = BASE_DIR / "examples"

STANDARD_SUBDIRS = (
    "00_task",
    "01_images",
    "02_videos",
    "03_inbox",
    "04_post_production",
    "04_post_production/audio",
    "04_post_production/subtitles",
    "04_post_production/logs",
    "05_exports",
)


def ensure_root_dirs() -> None:
    PROJECTS_ROOT.mkdir(parents=True, exist_ok=True)
    (RUNTIME_DIR / "chrome_profile").mkdir(parents=True, exist_ok=True)
    EXAMPLES_DIR.mkdir(parents=True, exist_ok=True)


def get_project_dir(project_id: str) -> Path:
    safe_id = Path(project_id).name
    return PROJECTS_ROOT / safe_id


def ensure_project_structure(project_id: str) -> Path:
    pdir = get_project_dir(project_id)
    pdir.mkdir(parents=True, exist_ok=True)
    for sub in STANDARD_SUBDIRS:
        (pdir / sub).mkdir(parents=True, exist_ok=True)
    return pdir


def canonical_asset_filename(
    project_code: str,
    shot_id: str,
    kind: str,
    version: int,
    ext: str,
) -> str:
    """统一素材命名规则：<project_code>_<shot_id>_<img|vid|vo>_v<VV>.<ext>

    示例：ep05_matcha_S01_img_v01.png / ep05_matcha_S01_vid_v01.mp4
    """
    clean_ext = ext.lstrip(".").lower()
    return f"{project_code}_{shot_id.upper()}_{kind}_v{version:02d}.{clean_ext}"


def save_project_state(state: ProjectState, checkpoint_action: str | None = None) -> Path:
    """使用临时文件 + os.replace 原子写入 state.json，保证断电或进程中断不损坏状态。"""
    pdir = ensure_project_structure(state.project_id)
    state.updated_at = now_iso()
    if checkpoint_action:
        state.last_checkpoint_action = checkpoint_action

    state_path = pdir / "state.json"
    tmp_path = pdir / "state.json.tmp"
    payload = state.model_dump(mode="json")

    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, state_path)

    # 同步保存一份标准任务定义副本在 00_task/task_spec.json
    spec_path = pdir / "00_task" / "task_spec.json"
    spec_tmp = pdir / "00_task" / "task_spec.json.tmp"
    with open(spec_tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(spec_tmp, spec_path)
    return state_path


def create_new_project(state: ProjectState, raw_text: str) -> ProjectState:
    """创建新项目目录（若同名已存在则自动附加递增后缀避免覆盖）。"""
    ensure_root_dirs()
    base_id = state.project_id
    candidate_id = base_id
    suffix = 2
    while (PROJECTS_ROOT / candidate_id).exists():
        candidate_id = f"{base_id}_{suffix:02d}"
        suffix += 1
    state.project_id = candidate_id

    pdir = ensure_project_structure(state.project_id)
    raw_ext = "json" if state.source_format == "json" else "md"
    (pdir / "00_task" / f"raw_gpt_import.{raw_ext}").write_text(raw_text, encoding="utf-8")
    save_project_state(state)
    return state


def reconcile_disk_files(state: ProjectState) -> bool:
    """中断恢复自检：校验 state.json 中记录的图片/视频/成片文件在磁盘上是否真实存在且非空。"""
    pdir = get_project_dir(state.project_id)
    mutated = False

    for shot in state.shots:
        if shot.image_file:
            fpath = pdir / shot.image_file
            if not fpath.exists() or fpath.stat().st_size == 0:
                shot.image_file = None
                if shot.status in ("image_downloaded", "image_approved", "video_prompt_filled", "video_submitted", "video_downloaded"):
                    shot.status = "prompt_ready" if state.review_gates.topic_review.status == "approved" else "pending"
                    shot.record_event("recovery_rollback", "检测到分镜图片文件缺失或为空，自动回退状态以便续传")
                    mutated = True

        if shot.video_file:
            fpath = pdir / shot.video_file
            if not fpath.exists() or fpath.stat().st_size == 0:
                shot.video_file = None
                if shot.status == "video_downloaded":
                    shot.status = "image_approved" if shot.image_file else "prompt_ready"
                    shot.record_event("recovery_rollback", "检测到分镜视频文件缺失或为空，自动回退至待生视频状态")
                    mutated = True

    if state.post_job.preview_sub_file:
        if not (pdir / state.post_job.preview_sub_file).exists():
            state.post_job.preview_sub_file = None
            mutated = True

    return mutated


def load_project_state(project_id: str) -> ProjectState:
    pdir = get_project_dir(project_id)
    state_path = pdir / "state.json"
    if not state_path.exists():
        raise FileNotFoundError(f"项目不存在或缺少 state.json: {project_id}")
    data = json.loads(state_path.read_text(encoding="utf-8"))
    state = ProjectState.model_validate(data)
    if reconcile_disk_files(state):
        save_project_state(state, checkpoint_action="启动自检：已自动修正缺失素材对应的断点状态")
    return state


def list_projects() -> list[dict[str, Any]]:
    ensure_root_dirs()
    items: list[dict[str, Any]] = []
    for pdir in sorted(PROJECTS_ROOT.iterdir(), reverse=True):
        if not pdir.is_dir():
            continue
        state_file = pdir / "state.json"
        if not state_file.exists():
            continue
        try:
            state = load_project_state(pdir.name)
            resume = compute_resume_plan(state)
            items.append({
                "project_id": state.project_id,
                "project_code": state.project_code,
                "project_name": state.project_name,
                "updated_at": state.updated_at,
                "shot_count": len(state.shots),
                "ready_videos": sum(1 for s in state.shots if s.video_file),
                "approved_images": sum(1 for s in state.shots if s.status in ("image_approved", "video_prompt_filled", "video_submitted", "video_downloaded")),
                "review_gates": state.review_gates.model_dump(),
                "next_step": resume["next_action_label"],
            })
        except Exception:
            continue
    return items


def compute_resume_plan(state: ProjectState) -> dict[str, Any]:
    """计算项目当前进度与中断后继续执行的精确下一步建议。"""
    total = len(state.shots)
    imgs_downloaded = sum(1 for s in state.shots if s.image_file is not None)
    imgs_approved = sum(
        1 for s in state.shots
        if s.status in ("image_approved", "video_prompt_filled", "video_submitted", "video_downloaded")
    )
    vids_ready = sum(1 for s in state.shots if s.video_file is not None)

    # 自动同步图片总闸门提示
    all_imgs_approved = (total > 0 and imgs_approved == total)

    if state.review_gates.topic_review.status != "approved":
        return {
            "phase": "gate_topic",
            "next_shot_id": None,
            "next_action_label": "人工审核节点 1：请先审阅并通过【选题与分镜脚本】",
            "progress": {
                "total_shots": total,
                "images_downloaded": imgs_downloaded,
                "images_approved": imgs_approved,
                "videos_ready": vids_ready,
            },
        }

    # 查找第一个图片未过审的镜头
    for s in state.shots:
        if s.status in ("pending", "prompt_ready", "image_rejected", "image_prompt_filled", "image_submitted"):
            return {
                "phase": "flow_image",
                "next_shot_id": s.shot_id,
                "next_action_label": f"继续分镜生图：{s.shot_id}《{s.scene_title}》（当前：{SHOT_STATUS_LABELS.get(s.status, s.status)}）",
                "progress": {
                    "total_shots": total,
                    "images_downloaded": imgs_downloaded,
                    "images_approved": imgs_approved,
                    "videos_ready": vids_ready,
                },
            }
        if s.status == "image_downloaded":
            return {
                "phase": "gate_image",
                "next_shot_id": s.shot_id,
                "next_action_label": f"人工审核节点 2：请审核 {s.shot_id} 分镜图片",
                "progress": {
                    "total_shots": total,
                    "images_downloaded": imgs_downloaded,
                    "images_approved": imgs_approved,
                    "videos_ready": vids_ready,
                },
            }

    # 所有图片已过审，检查图片总审核节点与视频进度
    if not all_imgs_approved or state.review_gates.images_review.status != "approved":
        return {
            "phase": "gate_images_all",
            "next_shot_id": state.shots[0].shot_id if state.shots else None,
            "next_action_label": "人工审核节点 2：全部分镜图片已就绪，请确认通过【图片总审核】进入生视频阶段",
            "progress": {
                "total_shots": total,
                "images_downloaded": imgs_downloaded,
                "images_approved": imgs_approved,
                "videos_ready": vids_ready,
            },
        }

    for s in state.shots:
        if s.status != "video_downloaded" and not state.full_scene_video_file:
            return {
                "phase": "flow_video",
                "next_shot_id": s.shot_id,
                "next_action_label": f"继续图生视频：{s.shot_id}《{s.scene_title}》（当前：{SHOT_STATUS_LABELS.get(s.status, s.status)}）",
                "progress": {
                    "total_shots": total,
                    "images_downloaded": imgs_downloaded,
                    "images_approved": imgs_approved,
                    "videos_ready": vids_ready,
                },
            }

    if state.post_job.submission_status not in ("completed",):
        return {
            "phase": "post_production",
            "next_shot_id": None,
            "next_action_label": "全部分镜视频已齐备：可一键生成并提交【Antigravity 后期配音字幕合成任务】",
            "progress": {
                "total_shots": total,
                "images_downloaded": imgs_downloaded,
                "images_approved": imgs_approved,
                "videos_ready": vids_ready,
            },
        }

    if state.review_gates.final_video_review.status != "approved":
        return {
            "phase": "gate_final",
            "next_shot_id": None,
            "next_action_label": "人工审核节点 3：后期成片已输出，请预览并完成【成片人工审核】",
            "progress": {
                "total_shots": total,
                "images_downloaded": imgs_downloaded,
                "images_approved": imgs_approved,
                "videos_ready": vids_ready,
            },
        }

    return {
        "phase": "done",
        "next_shot_id": None,
        "next_action_label": "本项目全流程已完成并通过全部三道人工审核节点",
        "progress": {
            "total_shots": total,
            "images_downloaded": imgs_downloaded,
            "images_approved": imgs_approved,
            "videos_ready": vids_ready,
        },
    }


def find_shot(state: ProjectState, shot_id: str) -> ShotRecord:
    norm = shot_id.strip().upper()
    for s in state.shots:
        if s.shot_id.upper() == norm:
            return s
    raise KeyError(f"未找到镜头 {shot_id}")
