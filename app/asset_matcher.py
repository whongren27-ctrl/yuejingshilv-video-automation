"""素材下载监控、自动匹配与统一命名归档模块。"""
from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from app.models import ProjectState, ShotRecord
from app.storage import (
    canonical_asset_filename,
    find_shot,
    get_project_dir,
    save_project_state,
)

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".mov", ".webm"}


def classify_media_ext(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    return None


def infer_shot_id_from_filename(filename: str, valid_shot_ids: set[str]) -> str | None:
    """从文件名中尝试识别镜头号，例如 S01 / shot_01 / 镜头1 / scene-02。"""
    stem = Path(filename).stem
    patterns = [
        r"(?:^|[_\-\s])S(\d{1,2})(?:$|[_\-\s.])",
        r"(?:shot|scene|seg|镜头|分镜)[_\-\s]?0*(\d{1,2})(?:$|\D)",
    ]
    for pat in patterns:
        m = re.search(pat, stem, flags=re.IGNORECASE)
        if m:
            cand = f"S{int(m.group(1)):02d}"
            if cand in valid_shot_ids:
                return cand
    return None


def bind_asset_to_shot(
    state: ProjectState,
    shot_id: str,
    source_path: Path,
    asset_kind: str | None = None,
    source_label: str = "upload",
    move_source: bool = False,
) -> dict[str, Any]:
    """将任意外部图片/视频文件按统一命名规范归档到 01_images 或 02_videos 并更新断点状态。"""
    if not source_path.exists():
        raise FileNotFoundError(f"素材文件不存在: {source_path}")

    detected_kind = asset_kind or classify_media_ext(source_path)
    if detected_kind not in ("image", "video"):
        raise ValueError(f"不支持的媒体格式: {source_path.suffix}")

    shot = find_shot(state, shot_id)
    pdir = get_project_dir(state.project_id)
    ext = source_path.suffix.lower()

    if detected_kind == "image":
        shot.image_version += 1
        fname = canonical_asset_filename(state.project_code, shot.shot_id, "img", shot.image_version, ext)
        rel_path = f"01_images/{fname}"
        dest_path = pdir / rel_path
        if move_source:
            shutil.move(str(source_path), str(dest_path))
        else:
            shutil.copy2(str(source_path), str(dest_path))
        shot.image_file = rel_path
        shot.image_source = source_label
        shot.status = "image_downloaded"
        shot.record_event("image_archived", f"已归档分镜图 {fname}（来源：{source_label}），进入【图片待审核】")
        # 新导入图片后，项目级图片总审核恢复为待确认
        if state.review_gates.images_review.status == "approved":
            state.review_gates.images_review.status = "pending_review"
        save_project_state(state, checkpoint_action=f"{shot.shot_id} 分镜图已归档为 {fname}")
        return {"shot_id": shot.shot_id, "kind": "image", "saved_as": rel_path, "status": shot.status}

    # 视频归档
    shot.video_version += 1
    fname = canonical_asset_filename(state.project_code, shot.shot_id, "vid", shot.video_version, ext)
    rel_path = f"02_videos/{fname}"
    dest_path = pdir / rel_path
    if move_source:
        shutil.move(str(source_path), str(dest_path))
    else:
        shutil.copy2(str(source_path), str(dest_path))
    shot.video_file = rel_path
    shot.video_source = source_label
    shot.status = "video_downloaded"
    shot.record_event("video_archived", f"已归档分镜视频 {fname}（来源：{source_label}）")
    save_project_state(state, checkpoint_action=f"{shot.shot_id} 分镜视频已归档为 {fname}")
    return {"shot_id": shot.shot_id, "kind": "video", "saved_as": rel_path, "status": shot.status}


def bind_full_scene_video(state: ProjectState, source_path: Path, move_source: bool = False) -> str:
    """支持导入 Google Flow Agent Scene Builder 一次性导出的整段合集视频。"""
    pdir = get_project_dir(state.project_id)
    ext = source_path.suffix.lower()
    if ext not in VIDEO_EXTS:
        raise ValueError(f"整段场景文件必须是视频格式 ({', '.join(VIDEO_EXTS)})")
    fname = f"{state.project_code}_FLOW_FULL_SCENE{ext}"
    rel_path = f"02_videos/{fname}"
    dest_path = pdir / rel_path
    if move_source:
        shutil.move(str(source_path), str(dest_path))
    else:
        shutil.copy2(str(source_path), str(dest_path))
    state.full_scene_video_file = rel_path
    save_project_state(state, checkpoint_action=f"已归档 Flow Agent 整段导出视频 {fname}")
    return rel_path


def scan_candidate_downloads(
    state: ProjectState,
    include_system_downloads: bool = True,
    recent_minutes: int = 120,
) -> list[dict[str, Any]]:
    """扫描项目 03_inbox 与本机 ~/Downloads 中近期新增的媒体素材并给出智能镜头匹配建议。"""
    pdir = get_project_dir(state.project_id)
    inbox_dir = pdir / "03_inbox"
    valid_ids = {s.shot_id for s in state.shots}

    # 寻找当前等待下载图片的镜头与等待下载视频的镜头
    waiting_img_shots = [
        s.shot_id for s in state.shots
        if s.status in ("image_prompt_filled", "image_submitted", "prompt_ready", "image_rejected")
    ]
    waiting_vid_shots = [
        s.shot_id for s in state.shots
        if s.status in ("video_prompt_filled", "video_submitted", "image_approved")
    ]

    candidates: list[dict[str, Any]] = []
    now_ts = datetime.now().timestamp()
    cutoff_ts = now_ts - (recent_minutes * 60)

    def collect_from(folder: Path, origin: str, enforce_cutoff: bool) -> None:
        if not folder.exists():
            return
        files = sorted(
            (f for f in folder.iterdir() if f.is_file() and not f.name.startswith(".")),
            key=lambda x: x.stat().st_mtime,
            reverse=True,
        )
        for f in files[:30]:
            kind = classify_media_ext(f)
            if not kind:
                continue
            stat = f.stat()
            if enforce_cutoff and stat.st_mtime < cutoff_ts:
                continue

            suggested_shot = infer_shot_id_from_filename(f.name, valid_ids)
            match_reason = "文件名包含镜头号" if suggested_shot else ""
            if not suggested_shot:
                if kind == "image" and waiting_img_shots:
                    suggested_shot = waiting_img_shots[0]
                    match_reason = f"按当前待生图队列顺序推荐 ({suggested_shot})"
                elif kind == "video" and waiting_vid_shots:
                    suggested_shot = waiting_vid_shots[0]
                    match_reason = f"按当前待生视频队列顺序推荐 ({suggested_shot})"

            candidates.append({
                "filename": f.name,
                "full_path": str(f),
                "origin": origin,
                "kind": kind,
                "size_kb": round(stat.st_size / 1024, 1),
                "modified_at": datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "suggested_shot_id": suggested_shot,
                "match_reason": match_reason or "可手动指定镜头",
            })

    collect_from(inbox_dir, "project_inbox", enforce_cutoff=False)
    if include_system_downloads:
        dl_dir = Path.home() / "Downloads"
        collect_from(dl_dir, "macos_downloads", enforce_cutoff=True)

    return candidates


def auto_ingest_inbox(state: ProjectState) -> list[dict[str, Any]]:
    """自动归档 03_inbox 中已能明确匹配镜头的素材文件。"""
    pdir = get_project_dir(state.project_id)
    inbox_dir = pdir / "03_inbox"
    valid_ids = {s.shot_id for s in state.shots}
    results: list[dict[str, Any]] = []

    if not inbox_dir.exists():
        return results

    waiting_img = [
        s.shot_id for s in state.shots
        if s.status in ("image_prompt_filled", "image_submitted")
    ]
    waiting_vid = [
        s.shot_id for s in state.shots
        if s.status in ("video_prompt_filled", "video_submitted")
    ]

    for f in sorted(inbox_dir.iterdir(), key=lambda x: x.stat().st_mtime):
        if not f.is_file() or f.name.startswith("."):
            continue
        kind = classify_media_ext(f)
        if not kind:
            continue
        target_shot = infer_shot_id_from_filename(f.name, valid_ids)
        if not target_shot:
            if kind == "image" and waiting_img:
                target_shot = waiting_img.pop(0)
            elif kind == "video" and waiting_vid:
                target_shot = waiting_vid.pop(0)

        if target_shot:
            res = bind_asset_to_shot(
                state,
                shot_id=target_shot,
                source_path=f,
                asset_kind=kind,
                source_label="flow_inbox",
                move_source=True,
            )
            results.append(res)
    return results


def auto_bind_recent_system_downloads(
    state: ProjectState,
    media_kind: str = "video",
    recent_minutes: int = 90,
) -> list[dict[str, Any]]:
    """无需人工逐个上传：自动从本机 ~/Downloads 抓取最近下载的 N 个视频（或图片），按下载时间从早到晚依次匹配归档到待入库镜头 S01..S12。"""
    dl_dir = Path.home() / "Downloads"
    if not dl_dir.exists():
        return []

    cutoff_ts = datetime.now().timestamp() - (recent_minutes * 60)
    valid_ids = {s.shot_id for s in state.shots}

    # 按文件修改时间从早到晚排序（对应用户在 Flow 从上到下依次下载 S01 -> S12 的顺序）
    files = sorted(
        (
            f for f in dl_dir.iterdir()
            if f.is_file()
            and not f.name.startswith(".")
            and not f.name.endswith(".crdownload")
            and classify_media_ext(f) == media_kind
            and f.stat().st_mtime >= cutoff_ts
        ),
        key=lambda x: x.stat().st_mtime,
    )

    if media_kind == "video":
        waiting_shots = [s.shot_id for s in state.shots if not s.video_file]
    else:
        waiting_shots = [s.shot_id for s in state.shots if not s.image_file]

    results: list[dict[str, Any]] = []
    # 取最近与待归档镜头数匹配的片段（若下载了超过镜头数的文件，优先取最新一批 N 个）
    if len(files) > len(waiting_shots) and len(waiting_shots) > 0:
        files = files[-len(waiting_shots):]

    for f in files:
        explicit_shot = infer_shot_id_from_filename(f.name, valid_ids)
        target_shot = explicit_shot
        if not target_shot and waiting_shots:
            target_shot = waiting_shots.pop(0)
        elif target_shot in waiting_shots:
            waiting_shots.remove(target_shot)

        if target_shot:
            res = bind_asset_to_shot(
                state,
                shot_id=target_shot,
                source_path=f,
                asset_kind=media_kind,
                source_label="auto_downloads_sync",
                move_source=False,
            )
            results.append(res)
    return results
