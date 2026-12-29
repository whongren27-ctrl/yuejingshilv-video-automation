"""数据结构定义与镜头/项目审核状态机模型。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


ReviewStatus = Literal["pending_review", "approved", "changes_requested"]

ShotStatus = Literal[
    "pending",              # 已导入，等待选题与脚本人工审核
    "prompt_ready",         # 选题已通过，提示词就绪，待生成分镜图
    "image_prompt_filled",  # 图片提示词已填入 Flow 输入区，待人工确认/点击生成
    "image_submitted",      # 已提交分镜图生成，等待下载匹配
    "image_downloaded",     # 分镜图已归档落盘，等待图片人工审核节点
    "image_approved",       # 分镜图人工审核通过，可进入图生视频
    "image_rejected",       # 分镜图驳回，需修改提示词或重新生成
    "video_prompt_filled",  # 图生视频提示词已填入 Flow 输入区，待确认生成
    "video_submitted",      # 已提交分镜视频生成，等待下载匹配
    "video_downloaded",     # 分镜视频已归档落盘，本镜头素材就绪
]


SHOT_STATUS_LABELS: dict[str, str] = {
    "pending": "待选题审核",
    "prompt_ready": "待生分镜图",
    "image_prompt_filled": "已填图词·待生成",
    "image_submitted": "生图中·待下载",
    "image_downloaded": "图已落盘·待审图",
    "image_approved": "图已过审·待生视频",
    "image_rejected": "图已驳回·待重绘",
    "video_prompt_filled": "已填视频词·待生成",
    "video_submitted": "生视频中·待下载",
    "video_downloaded": "本镜视频就绪",
}


class GateRecord(BaseModel):
    status: ReviewStatus = "pending_review"
    note: str = ""
    reviewed_at: Optional[str] = None


class ReviewGates(BaseModel):
    """默认保留的三个核心人工审核节点：选题、图片、成片。"""
    topic_review: GateRecord = Field(default_factory=GateRecord)
    images_review: GateRecord = Field(default_factory=GateRecord)
    final_video_review: GateRecord = Field(default_factory=GateRecord)


class SafetyControls(BaseModel):
    """积分与自动化安全阀：首次实际触发 Flow 生成功能前必须经过用户明确解锁确认。"""
    first_live_generation_confirmed: bool = False
    confirmed_at: Optional[str] = None
    # fill_only: 仅打开页面并填入提示词，由人工点击生成按钮（推荐默认）
    # auto_submit: 用户确认解锁后，尝试自动触发提交按钮
    flow_submission_mode: Literal["fill_only", "auto_submit"] = "fill_only"


class PostProductionRequirements(BaseModel):
    aspect_ratio: str = "9:16"
    resolution: str = "1080x1920"
    fps: int = 30
    target_duration_sec: float = 60.0
    voice_name: str = "zh-CN-XiaoxiaoNeural"
    voice_rate: str = "-4%"
    bgm_style: str = "日式复古轻爵士/自然环境声，旁白出现时自动闪避（Ducking）"
    subtitle_style: str = "底部安全区双行字幕 + 关键词芥末黄高亮，同步导出无字幕纯净版"
    brand_watermark: str = "越境食旅轮换防盗水印 + 片尾居中 LOGO"
    preferred_engine: Literal["antigravity_python_ffmpeg", "antigravity_remotion"] = "antigravity_python_ffmpeg"
    extra_notes: str = ""


class ShotRecord(BaseModel):
    shot_id: str                       # 规范化编号，如 S01, S02
    index: int                         # 1-based 序号
    duration_sec: float = 5.0
    scene_title: str = ""
    narration: str = ""                # 口播旁白文案
    tts_text: str = ""                 # 可选同音字校准文案（留空则使用 narration）
    subtitle_lines: list[str] = Field(default_factory=list)
    highlight_keywords: list[str] = Field(default_factory=list)
    image_prompt: str = ""
    video_prompt: str = ""
    camera_transition: str = ""        # 运镜 / 转场 / 音效要求
    status: ShotStatus = "pending"
    image_version: int = 0
    video_version: int = 0
    image_file: Optional[str] = None   # 相对项目目录路径，如 01_images/ep05_S01_img_v01.png
    video_file: Optional[str] = None   # 相对项目目录路径，如 02_videos/ep05_S01_vid_v01.mp4
    vo_file: Optional[str] = None      # 相对项目目录路径，如 04_post_production/audio/...
    image_source: str = ""             # flow / upload / inbox / mock
    video_source: str = ""             # flow / upload / inbox / mock
    image_review_note: str = ""
    updated_at: str = Field(default_factory=now_iso)
    history: list[dict[str, Any]] = Field(default_factory=list)

    def record_event(self, action: str, detail: str = "") -> None:
        ts = now_iso()
        self.updated_at = ts
        self.history.append({
            "time": ts,
            "status": self.status,
            "action": action,
            "detail": detail,
        })
        if len(self.history) > 50:
            self.history = self.history[-50:]


class PostJobStatus(BaseModel):
    package_generated: bool = False
    task_markdown_file: Optional[str] = None
    manifest_file: Optional[str] = None
    launcher_script_file: Optional[str] = None
    submission_status: Literal["not_submitted", "package_ready", "running", "completed", "failed"] = "not_submitted"
    submission_channel: str = ""
    external_ref: str = ""             # PID 或 Conversation ID
    preview_sub_file: Optional[str] = None
    clean_nosub_file: Optional[str] = None
    srt_file: Optional[str] = None
    ass_file: Optional[str] = None
    last_message: str = ""
    updated_at: Optional[str] = None


class ProjectState(BaseModel):
    project_id: str                    # 目录名，如 20261229_ep05_matcha
    project_code: str                  # 统一文件名前缀，如 ep05_matcha
    project_name: str
    topic_summary: str = ""
    visual_style: str = ""
    flow_project_url: str = "https://flow.google.com/"
    source_format: str = "json"
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)
    last_checkpoint_action: str = "项目初始化"
    review_gates: ReviewGates = Field(default_factory=ReviewGates)
    safety: SafetyControls = Field(default_factory=SafetyControls)
    post_requirements: PostProductionRequirements = Field(default_factory=PostProductionRequirements)
    full_scene_video_file: Optional[str] = None  # 可选：Flow Agent 整段导出视频
    post_job: PostJobStatus = Field(default_factory=PostJobStatus)
    shots: list[ShotRecord] = Field(default_factory=list)
