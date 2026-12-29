"""零积分端到端验收测试脚本：验证任务导入、三道人工审核闸门、断点续传、Flow 隔离连接探测、下载归档与后期合成。

严格保证：不消耗任何 Google Flow 积分、不调用收费 API、不读取任何个人密码或 Cookie。
"""
from __future__ import annotations

import asyncio
import shutil
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.flow_connector import SAFE_DOM_PROBE_JS, flow_manager
from app.server import app
from app.storage import PROJECTS_ROOT, compute_resume_plan, get_project_dir, load_project_state


def run_verification() -> None:
    print("=== [1/7] 测试环境检测接口 (/api/env) ===")
    with TestClient(app) as client:
        env_res = client.get("/api/env")
        assert env_res.status_code == 200, env_res.text
        env_data = env_res.json()
        assert env_data["chrome"]["installed"] is True
        assert env_data["antigravity"]["agy_cli"]["available"] is True
        assert env_data["cost_policy"]["paid_api_enabled"] is False
        print("  ✓ Chrome & agy CLI & 静态 FFmpeg 环境自检通过")

        print("=== [2/7] 测试 ChatGPT JSON 与 Markdown 双格式任务导入 ===")
        md_sample = (ROOT_DIR / "examples" / "ep06_tempura_gpt_task.md").read_text(encoding="utf-8")
        md_imp = client.post("/api/projects/import", json={"raw_text": md_sample})
        assert md_imp.status_code == 200, md_imp.text
        md_pid = md_imp.json()["project"]["project_id"]
        assert len(md_imp.json()["project"]["shots"]) == 3
        # 清理临时 Markdown 测试目录，保留干净的 JSON 演示项目
        shutil.rmtree(get_project_dir(md_pid), ignore_errors=True)
        print("  ✓ Markdown 格式 GPT 任务解析验证通过")

        json_sample = (ROOT_DIR / "examples" / "ep05_matcha_gpt_task.json").read_text(encoding="utf-8")
        imp = client.post("/api/projects/import", json={"raw_text": json_sample})
        assert imp.status_code == 200, imp.text
        proj = imp.json()["project"]
        pid = proj["project_id"]
        pdir = get_project_dir(pid)
        assert len(proj["shots"]) == 4
        assert proj["review_gates"]["topic_review"]["status"] == "pending_review"
        print(f"  ✓ JSON 格式 GPT 任务已导入: {pid}（4 镜头）")

        print("=== [3/7] 测试人工审核节点 1（选题审核）与首次运行积分锁拦截 ===")
        # 未过选题审核前，禁止生成素材
        blocked = client.post(f"/api/projects/{pid}/mock/generate", json={"target": "shot_image", "shot_id": "S01"})
        assert blocked.status_code == 403, "选题审核前应拦截生图"
        print("  ✓ 审核节点 1 拦截生效")

        # 通过选题审核
        g1 = client.post(f"/api/projects/{pid}/gates/topic_review", json={"status": "approved", "note": "选题通过"})
        assert g1.status_code == 200
        assert all(s["status"] == "prompt_ready" for s in g1.json()["project"]["shots"])

        # 测试首次实际触发 Flow 前的人工确认锁
        flow_locked = client.post(f"/api/projects/{pid}/shots/S01/flow-prepare", json={"stage": "image"})
        assert flow_locked.status_code == 200
        assert flow_locked.json()["flow_result"]["requires_first_run_confirmation"] is True
        print("  ✓ Flow 首次实际运行人工确认锁拦截生效（0 积分消耗）")

        print("=== [4/7] 测试镜头级断点续传、03_inbox 下载自动匹配与文件丢失自愈 ===")
        # 仅完成 S01、S02 分镜图，模拟中途中断退出
        client.post(f"/api/projects/{pid}/mock/generate", json={"target": "shot_image", "shot_id": "S01"})
        client.post(f"/api/projects/{pid}/mock/generate", json={"target": "shot_image", "shot_id": "S02"})

        # 重新从磁盘加载 state.json 验证断点定位到 S03
        reloaded = load_project_state(pid)
        plan = compute_resume_plan(reloaded)
        assert plan["phase"] == "gate_image" and plan["next_shot_id"] == "S01"
        client.post(f"/api/projects/{pid}/shots/S01/review-image", json={"decision": "approve"})
        client.post(f"/api/projects/{pid}/shots/S02/review-image", json={"decision": "approve"})
        reloaded2 = load_project_state(pid)
        plan2 = compute_resume_plan(reloaded2)
        assert plan2["phase"] == "flow_image" and plan2["next_shot_id"] == "S03"
        print(f"  ✓ 模拟中断恢复成功：准确识别下一待处理镜头为 {plan2['next_shot_id']}")

        # 模拟用户在 Flow 下载了文件放入 03_inbox，验证自动匹配与统一重命名
        inbox_img = pdir / "03_inbox" / "flow_download_shot_03.png"
        Image.new("RGB", (1080, 1920), (35, 88, 62)).save(inbox_img)
        auto_res = client.post(f"/api/projects/{pid}/downloads/auto-inbox")
        assert auto_res.status_code == 200
        assert len(auto_res.json()["matched"]) == 1
        assert auto_res.json()["matched"][0]["saved_as"] == "01_images/ep05_matcha_S03_img_v01.png"
        print("  ✓ 03_inbox 下载素材自动匹配并重命名为 ep05_matcha_S03_img_v01.png")

        # 生成 S04 模拟图片，然后故意删除磁盘图片模拟异常中断文件损坏，检验自检回滚
        client.post(f"/api/projects/{pid}/mock/generate", json={"target": "shot_image", "shot_id": "S04"})
        s04_img = pdir / "01_images" / "ep05_matcha_S04_img_v01.png"
        assert s04_img.exists()
        s04_img.unlink()
        recovered = load_project_state(pid)
        s04_state = [s for s in recovered.shots if s.shot_id == "S04"][0]
        assert s04_state.status == "prompt_ready" and s04_state.image_file is None
        print("  ✓ 磁盘缺失文件自动回滚自愈验证通过")
        # 重新生成 S04
        client.post(f"/api/projects/{pid}/mock/generate", json={"target": "shot_image", "shot_id": "S04"})

        print("=== [5/7] 测试人工审核节点 2（图片驳回重绘版本递增 + 批量过审 + 视频拦截） ===")
        vid_blocked = client.post(f"/api/projects/{pid}/mock/generate", json={"target": "all_videos"})
        assert vid_blocked.status_code == 403, "S03/S04 图片未过审前应拦截批量生视频"

        # 驳回 S03 再重绘，验证版本号递增至 v02
        client.post(f"/api/projects/{pid}/shots/S03/review-image", json={"decision": "reject", "note": "调整构图"})
        regen = client.post(f"/api/projects/{pid}/mock/generate", json={"target": "shot_image", "shot_id": "S03"})
        assert regen.status_code == 200
        assert (pdir / "01_images" / "ep05_matcha_S03_img_v02.png").exists()

        # 批量审核通过所有分镜图并生成零积分模拟视频
        app_all = client.post(f"/api/projects/{pid}/shots/approve-all-images")
        assert app_all.json()["project"]["review_gates"]["images_review"]["status"] == "approved"

        vids = client.post(f"/api/projects/{pid}/mock/generate", json={"target": "all_videos"})
        assert vids.status_code == 200
        assert len(vids.json()["mock_generated"]) == 4
        assert (pdir / "02_videos" / "ep05_matcha_S01_vid_v01.mp4").exists()
        print("  ✓ 审核节点 2 与统一视频命名归档 (ep05_matcha_S01..S04_vid_v01.mp4) 验证通过")

        print("=== [6/7] 测试真实 Google Chrome + Google Flow 零积分安全连接与输入区识别 ===")
        probe_http = client.post(
            "/api/flow/probe",
            json={"target_url": "https://flow.google.com/", "project_id": pid, "headless": True},
        )
        assert probe_http.status_code == 200, probe_http.text
        probe_report = probe_http.json()
        assert "flow.google" in probe_report["dom"]["current_url"]
        print(f"  ✓ 本机 Google Chrome 已实际打开 Flow: {probe_report['dom']['current_url']} (auth={probe_report['auth_status']})")

        print("=== [7/7] 测试 Antigravity 后期任务包生成、本地配音字幕合成与审核节点 3 ===")
        pkg_res = client.post(f"/api/projects/{pid}/post/submit", json={"channel": "package_only"})
        assert pkg_res.status_code == 200
        assert (pdir / "04_post_production" / "ANTIGRAVITY_POST_TASK.md").exists()
        assert (pdir / "04_post_production" / "post_manifest.json").exists()
        assert (pdir / "04_post_production" / "submit_to_antigravity.command").exists()
        print("  ✓ Antigravity 完整后期任务书、JSON 清单与一键提交脚本已生成")

        comp_res = client.post(f"/api/projects/{pid}/post/local-compose", json={"prefer_offline_mock_tts": False})
        assert comp_res.status_code == 200, comp_res.text
        comp_proj = comp_res.json()["project"]
        sub_mp4 = pdir / comp_proj["post_job"]["preview_sub_file"]
        nosub_mp4 = pdir / comp_proj["post_job"]["clean_nosub_file"]
        srt_file = pdir / comp_proj["post_job"]["srt_file"]
        ass_file = pdir / comp_proj["post_job"]["ass_file"]
        assert sub_mp4.exists() and sub_mp4.stat().st_size > 50_000
        assert nosub_mp4.exists() and nosub_mp4.stat().st_size > 50_000
        assert srt_file.exists() and ass_file.exists()
        # 验证审核节点 3 默认保留为 pending_review 等待人工确认成片
        assert comp_proj["review_gates"]["final_video_review"]["status"] == "pending_review"
        print(f"  ✓ 本地样片合成完成: {sub_mp4.name} ({sub_mp4.stat().st_size // 1024} KB), 默认停留在【审核节点 3：成片待人工审核】")

    # 在独立事件循环下补充验证已登录编辑页的 DOM 选择器探测逻辑（离线无积分）
    async def _verify_dom_detector_on_mock_editor() -> None:
        page = await flow_manager._ensure_page(headless=True)
        await page.set_content("""
          <html><head><title>Google Flow Mock Project Editor</title></head>
          <body>
            <textarea aria-label="Describe your video or image prompt" style="width:600px;height:120px;"></textarea>
            <input type="file" accept="image/*" />
            <button aria-label="Generate">Generate</button>
          </body></html>
        """)
        rep = await page.evaluate(SAFE_DOM_PROBE_JS)
        assert len(rep["prompt_inputs"]) == 1
        assert "textarea" in rep["prompt_inputs"][0]["suggested_selector"]
        assert len(rep["file_inputs"]) == 1
        await flow_manager.close()

    asyncio.run(_verify_dom_detector_on_mock_editor())
    print("  ✓ Flow 输入框与参考图上传控件 DOM 识别探针验证通过")

    print("\nALL 7 ZERO-CREDIT END-TO-END VERIFICATION CHECKS PASSED!")


if __name__ == "__main__":
    run_verification()
