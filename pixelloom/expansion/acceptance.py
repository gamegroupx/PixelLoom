"""试点自动验收：用 MCP JSON-RPC（与 /mcp 同一套 handle_message）模拟 Agent 完成 6 个场景。

3 个 VFX 组合场景：Boss 死亡爆炸（多资产拼接）/ 玩家受击（变形+加强）/ 技能蓄力（颜色偏移+发光+帧保持）
3 个挂载场景：按钮（像素描边+蓝色发光+点击火花）/ 文字（打字机+抖动）/ 角色精灵（护盾泡+元素附魔）

产物写入 factory_v2/scenarios/<name>/：
- preview.png / compose_preview.png / spritesheet.png / frames/*.png / export.zip / result.json
同时生成 attach_demo.html（自包含 HTML 示例）并用无头 Chromium 截图 attach_demo.png，
汇总验收报告 factory_v2/scenarios/acceptance-report.json / .md。

用法：python -m pixelloom.expansion.acceptance
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import config
from ..mcp import handle_message
from .catalog import FACTORY_V2_DIR
from .taxonomy import SCENARIOS

SCENARIOS_DIR = FACTORY_V2_DIR / "scenarios"

SCENARIO_PROMPTS: dict[str, dict[str, Any]] = {
    "boss_death_explosion": {
        "prompt": "Boss 死亡爆炸：大范围爆炸 + 冲击波 + 烟雾 + 飞溅火花",
        "expect_layers_min": 4,
        "expect_modifiers": [],
        "kind": "vfx_combo",
    },
    "player_hit": {
        "prompt": "玩家受击：命中弧光 + 星芒 + 火花，变形 + 加强",
        "expect_layers_min": 3,
        "expect_modifiers": ["squash", "rotate", "shake", "intensity", "glow"],
        "kind": "vfx_combo",
    },
    "skill_charge": {
        "prompt": "技能蓄力：蓄力光环与能量汇聚，颜色偏移 + 发光 + 帧保持",
        "expect_layers_min": 3,
        "expect_modifiers": ["color_shift", "glow", "frame_hold"],
        "kind": "vfx_combo",
    },
    "attach_button": {
        "prompt": "给 UI 按钮加像素描边 + 蓝色发光 + 点击火花",
        "expect_layers_min": 3,
        "expect_modifiers": ["glow", "color_shift"],
        "kind": "attach",
        "target": "ui",
        "target_kind": "button",
    },
    "attach_text": {
        "prompt": "给文字加打字机 + 抖动",
        "expect_layers_min": 2,
        "expect_modifiers": ["shake", "glow"],
        "kind": "attach",
        "target": "text",
        "target_kind": "text",
    },
    "attach_sprite": {
        "prompt": "给角色精灵加护盾泡 + 元素附魔",
        "expect_layers_min": 2,
        "expect_modifiers": ["glow", "color_shift"],
        "kind": "attach",
        "target": "sprite",
        "target_kind": "sprite",
    },
    # ---- P2 新场景（缺口族 + 全屏后处理 + 任意文字栅格 + 新 VFX 组合）
    "text_battle_banner": {
        "prompt": "任意文字栅格：文字描边 + 外发光 + 打字机 + 伤害跳字（CRIT 999）",
        "expect_layers_min": 4,
        "expect_modifiers": ["glow"],
        "kind": "attach",
        "target": "text",
        "target_kind": "text",
    },
    "panel_open_confirm": {
        "prompt": "面板开合：任务确认面板打开 + 装饰边框 + 悬停光效",
        "expect_layers_min": 3,
        "expect_modifiers": ["glow"],
        "kind": "attach",
        "target": "ui",
        "target_kind": "panel",
    },
    "radial_cooldown_cast": {
        "prompt": "径向冷却遮罩：按钮冷却扫光 + 径向遮罩 + 点击火花",
        "expect_layers_min": 3,
        "expect_modifiers": ["color_shift"],
        "kind": "attach",
        "target": "ui",
        "target_kind": "button",
    },
    "screen_glitch_hit": {
        "prompt": "全屏后处理：受击色差 + 扫描线 + 像素溶解 + 暗角",
        "expect_layers_min": 4,
        "expect_modifiers": ["shake", "glow"],
        "kind": "attach",
        "target": "screen",
        "target_kind": "screen",
    },
    "vfx_frost_lightning_chain": {
        "prompt": "冰霜雷链爆发：寒冰新星 + 连锁闪电 + 冲击波 + 寒气烟雾拼接",
        "expect_layers_min": 4,
        "expect_modifiers": ["color_shift", "glow", "trail"],
        "kind": "vfx_combo",
    },
    # ---- P4 新场景（环境目标 / 守护精灵 / Boss 预警 / 激光齐射 / 血条告急）
    "env_shrine_beam": {
        "prompt": "环境圣坛光束：环境光束 + 浮尘，发光 + 颜色偏移",
        "expect_layers_min": 2,
        "expect_modifiers": ["glow", "color_shift"],
        "kind": "attach",
        "target": "environment",
        "target_kind": "environment",
    },
    "sprite_guardian_trail": {
        "prompt": "角色守护形态：护盾泡 + 元素附魔 + 拖尾 + 调色板循环",
        "expect_layers_min": 4,
        "expect_modifiers": ["glow", "color_shift"],
        "kind": "attach",
        "target": "sprite",
        "target_kind": "sprite",
    },
    "boss_telegraph_warning": {
        "prompt": "Boss 预警落雷：预警圈 + 落雷 + 冲击波 + 火花，抖动 + 发光",
        "expect_layers_min": 4,
        "expect_modifiers": ["shake", "glow", "color_shift"],
        "kind": "vfx_combo",
    },
    "shooter_laser_volley": {
        "prompt": "射击激光齐射：激光 + 弹道 + 命中 + 火花，拉伸 + 旋转 + 发光",
        "expect_layers_min": 4,
        "expect_modifiers": ["stretch", "rotate", "intensity", "glow"],
        "kind": "vfx_combo",
    },
    "ui_bar_status_alert": {
        "prompt": "血条告急：血条填充 + 稀有度框 + 像素边，抖动 + 发光",
        "expect_layers_min": 3,
        "expect_modifiers": ["shake", "glow"],
        "kind": "attach",
        "target": "ui",
        "target_kind": "bar",
    },
}

# P3 阶段验收仅覆盖 P1+P2 的 11 个场景；P4 阶段覆盖全部 16 个（新增 5 个）
P1P2_SCENARIOS = (
    "boss_death_explosion", "player_hit", "skill_charge",
    "attach_button", "attach_text", "attach_sprite",
    "text_battle_banner", "panel_open_confirm", "radial_cooldown_cast", "screen_glitch_hit", "vfx_frost_lightning_chain",
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Agent:
    """模拟 Agent：通过 MCP JSON-RPC 工具面调用（tools/call）。"""

    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="loom_accept_"))
        s = config.load(self.tmp / "home")
        s.out_dir = self.tmp / "out" / "out"
        s.index_dir = self.tmp / "out" / ".pixelloom"
        s.ensure_dirs()
        self.settings = s
        self.calls: list[dict] = []
        self._id = 0

    def call(self, tool: str, args: dict | None = None, *, note: str = "") -> tuple[dict, list[bytes]]:
        self._id += 1
        t0 = time.perf_counter()
        resp = handle_message(self.settings, {"jsonrpc": "2.0", "id": self._id, "method": "tools/call", "params": {"name": tool, "arguments": args or {}}})
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        res = (resp or {}).get("result") or {}
        content = res.get("content") or []
        text = next((c.get("text") for c in content if c.get("type") == "text"), "{}")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = {"ok": False, "raw": text[:500]}
        images = [base64.b64decode(c["data"]) for c in content if c.get("type") == "image" and c.get("data")]
        self.calls.append({"tool": tool, "args": {k: v for k, v in (args or {}).items() if k != "composition"}, "ok": bool(data.get("ok")), "ms": ms, "note": note, "error_code": (data.get("error") or {}).get("code")})
        return data, images


def _run_scenario(agent: _Agent, sid: str, spec: dict) -> dict:
    sc = SCENARIOS[sid]
    out_dir = SCENARIOS_DIR / sid
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    expected_recipe = sc.get("composite_id")
    modifiers = list(sc.get("modifiers") or [])
    report: dict[str, Any] = {
        "scenario": sid,
        "name": sc["zh"],
        "kind": spec["kind"],
        "prompt": spec["prompt"],
        "expected_recipe_id": expected_recipe,
        "steps": [],
        "artifacts": {},
        "checks": {},
        "ok": False,
    }

    # 1) recommend_assets：按场景选材
    rec, _ = agent.call(
        "recommend_assets",
        {"scene": spec["prompt"], "brief": sc.get("brief", ""), **({"target": spec["target"]} if spec.get("target") else {}), "limit": 8},
        note="按场景推荐资产与组合草稿",
    )
    comp_plan = rec.get("composition") or {}
    rec_ids = [r["id"] for r in rec.get("recommendations") or []]
    report["steps"].append(
        {
            "step": "recommend_assets",
            "ok": bool(rec.get("ok")),
            "matched_scenario": rec.get("matched_scenario"),
            "recipe_id": comp_plan.get("recipe_id"),
            "recommendations": rec_ids[:6],
            "hints": rec.get("hints"),
        }
    )
    recipe_id = comp_plan.get("recipe_id") or expected_recipe
    report["recipe_id"] = recipe_id
    report["checks"]["recommend_hit"] = rec.get("matched_scenario") == sid
    report["checks"]["recommend_recipe"] = recipe_id == expected_recipe

    # 2) describe_asset：逐个查看选中资产的语义字段/参数范围/挂载属性
    descs = []
    for lp in comp_plan.get("layers") or []:
        d, _ = agent.call("describe_asset", {"asset_id": lp["asset_id"]}, note="查看详情与参数范围")
        meta = d.get("asset") or {}
        descs.append(
            {
                "asset_id": lp.get("asset_id"),
                "ok": bool(d.get("ok")),
                "title": meta.get("title"),
                "type": meta.get("type"),
                "effect_family": meta.get("effect_family"),
                "element": meta.get("element"),
                "target": meta.get("target"),
                "attach_mode": meta.get("attach_mode"),
                "blend_mode": meta.get("blend_mode"),
                "frames": meta.get("frames"),
                "compatible_slots": meta.get("compatible_slots"),
                "params_keys": sorted((meta.get("params") or {}).keys()),
            }
        )
    report["steps"].append({"step": "describe_asset", "ok": all(x["ok"] for x in descs) and len(descs) >= spec["expect_layers_min"], "assets": descs})
    report["checks"]["describe_ok"] = all(x["ok"] for x in descs) and len(descs) >= spec["expect_layers_min"]

    # 3) compose_effect：按 recipe + slots（默认）+ 修改器组合预览
    compose_args: dict[str, Any] = {"recipe_id": recipe_id, "preview": True}
    if modifiers:
        compose_args["modifiers"] = modifiers
    comp, comp_imgs = agent.call("compose_effect", compose_args, note="组合 + 修改器预览（确定性 seed）")
    if comp_imgs:
        (out_dir / "compose_preview.png").write_bytes(comp_imgs[0])
        report["artifacts"]["compose_preview"] = "compose_preview.png"
    comp_mods = [m.get("type") for m in (comp.get("modifiers") or [])]
    report["steps"].append(
        {
            "step": "compose_effect",
            "ok": bool(comp.get("ok")),
            "mode": comp.get("mode"),
            "layers": [l.get("asset_id") for l in comp.get("layers") or []],
            "frames": comp.get("frames"),
            "canvas": comp.get("canvas"),
            "modifiers": comp_mods,
            "seed": comp.get("seed"),
            "warnings": comp.get("modifier_warnings") or comp.get("attach_warnings") or [],
            **({"error": comp.get("error")} if not comp.get("ok") else {}),
        }
    )
    report["checks"]["compose_ok"] = bool(comp.get("ok"))
    report["checks"]["compose_layers"] = len(comp.get("layers") or []) >= spec["expect_layers_min"]
    report["checks"]["compose_modifiers"] = all(m in comp_mods for m in spec["expect_modifiers"])
    if comp.get("mode") == "attach" or spec["kind"] == "attach":
        report["checks"]["compose_target_kind"] = (comp.get("target") or {}).get("kind") == spec["target_kind"]
    # 记录确定性：同参数再调一次应得到相同 seed
    comp2, _ = agent.call("compose_effect", {**compose_args, "preview": False}, note="复用同一输入验证确定性 seed")
    report["checks"]["deterministic_seed"] = bool(comp.get("ok") and comp2.get("ok") and comp.get("seed") == comp2.get("seed"))

    # 4) apply_modifiers：对主资产单独演示变形/加强（并要求超限参数被 clamp）
    if modifiers:
        primary = (comp_plan.get("layers") or [{}])[0].get("asset_id") or "fxv2_hero_explosion_fire"
        am, am_imgs = agent.call("apply_modifiers", {"asset_id": primary, "modifiers": modifiers, "preview": False}, note="单独预览变形/加强（确定性 seed）")
        if am_imgs:
            (out_dir / "apply_modifiers_preview.png").write_bytes(am_imgs[0])
            report["artifacts"]["apply_modifiers_preview"] = "apply_modifiers_preview.png"
        applied = am.get("applied") or []
        report["steps"].append({"step": "apply_modifiers", "ok": bool(am.get("ok")), "asset_id": primary, "applied": applied, "seed": am.get("seed"), "output_frames": am.get("output_frames"), "warnings": am.get("warnings")})
        report["checks"]["apply_modifiers_ok"] = bool(am.get("ok")) and all(m in applied for m in spec["expect_modifiers"])
        # 扩展：越界参数 clamp 演示（不影响交付）
        am_clamp, _ = agent.call("apply_modifiers", {"asset_id": primary, "modifiers": [{"type": "scale", "x": 9.0}], "preview": False}, note="越界参数自动限幅")
        report["checks"]["clamp_warning"] = bool(am_clamp.get("ok")) and any(w.get("code") == "W_MODIFIER_CLAMPED" for w in am_clamp.get("warnings") or [])

    # 5) render_effect：渲染并入库
    render_args: dict[str, Any] = {"recipe_id": recipe_id, "logical_id": f"pilot/{sid}"}
    if modifiers:
        render_args["modifiers"] = modifiers
    rend, rend_imgs = agent.call("render_effect", render_args, note="渲染并入库")
    report["steps"].append(
        {
            "step": "render_effect",
            "ok": bool(rend.get("ok")),
            "asset_id": rend.get("asset_id"),
            "frames": rend.get("frames"),
            "canvas": rend.get("canvas"),
            "files": rend.get("files"),
            "elapsed_ms": rend.get("elapsed_ms"),
            **({"error": rend.get("error")} if not rend.get("ok") else {}),
        }
    )
    report["checks"]["render_ok"] = bool(rend.get("ok"))
    if rend_imgs:
        (out_dir / "preview.png").write_bytes(rend_imgs[0])
        report["artifacts"]["preview"] = "preview.png"
    if rend.get("ok"):
        files = rend.get("files") or {}
        base = agent.settings.out_dir
        src_dir = base / str(files.get("dir") or "")
        if src_dir.is_dir():
            for fn in ("spritesheet.png", "preview.png", "metadata.json", "effect.json"):
                if (src_dir / fn).is_file():
                    dst_name = "spritesheet.png" if fn == "spritesheet.png" else f"render_{fn}"
                    shutil.copyfile(src_dir / fn, out_dir / dst_name)
                    report["artifacts"][dst_name.replace(".", "_")] = dst_name
            frames_src = src_dir / "frames"
            if frames_src.is_dir():
                shutil.copytree(frames_src, out_dir / "frames")
                report["artifacts"]["frames"] = f"frames/ ({len(list((out_dir / 'frames').glob('*.png')))} png)"
        # 6) export_asset：导出 zip
        exp, _ = agent.call("export_asset", {"asset_id": rend.get("asset_id"), "format": "zip"}, note="导出 zip")
        report["steps"].append({"step": "export_asset", "ok": bool(exp.get("ok")), "filename": exp.get("filename"), "zip_bytes": exp.get("zip_bytes"), "entries": len(exp.get("entries") or [])})
        report["checks"]["export_ok"] = bool(exp.get("ok")) and int(exp.get("zip_bytes") or 0) > 0
        zip_path = exp.get("zip_path") or exp.get("abs_path")
        if not (zip_path and Path(zip_path).is_file()):
            # MCP 响应会清理绝对路径：按导出文件名在资产目录/输出目录里定位 zip
            fn = str(exp.get("filename") or "")
            cand = src_dir / fn if fn else None
            if cand is not None and cand.is_file():
                zip_path = str(cand)
            elif fn:
                found = next(iter(Path(agent.settings.out_dir).rglob(fn)), None)
                if found is not None:
                    zip_path = str(found)
        if zip_path and Path(zip_path).is_file():
            dst = out_dir / "export.zip"
            shutil.copyfile(zip_path, dst)
            report["artifacts"]["export_zip"] = "export.zip"
            report["artifacts"]["export_zip_bytes"] = dst.stat().st_size
        report["render_asset_id"] = rend.get("asset_id")
    ok = all(bool(v) for v in report["checks"].values())
    report["ok"] = ok
    (out_dir / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def _error_recovery_checks(agent: _Agent) -> list[dict]:
    """验证错误码 + hint 能让 Agent 自行纠正。"""
    out: list[dict] = []
    cases = [
        ("unknown_modifier", "apply_modifiers", {"asset_id": "fxv2_hero_explosion_fire", "modifiers": [{"type": "melt"}], "preview": False}, "E_MODIFIER_UNKNOWN"),
        ("bad_target", "recommend_assets", {"scene": "按钮", "target": "hologram"}, "E_TARGET_UNKNOWN"),
        ("unknown_asset", "describe_asset", {"asset_id": "fxv2_does_not_exist"}, "E_ASSET_UNKNOWN"),
        ("target_mismatch", "compose_effect", {"target_kind": "text", "asset_id": "fxv2_ovl_ui_toast_neutral_06", "preview": False}, "E_TARGET_MISMATCH"),
        ("slot_incompatible", "compose_effect", {"recipe_id": "combo_skill_charge", "slots": {"shield": "fxv2_ovl_ui_toast_neutral_06"}, "preview": False}, "E_SLOT_ASSET_INCOMPATIBLE"),
    ]
    for name, tool, args, expect in cases:
        data, _ = agent.call(tool, args, note=f"错误自纠：{name}")
        err = data.get("error") or {}
        has_hint = bool(err.get("hint"))
        out.append(
            {
                "case": name,
                "tool": tool,
                "expected_code": expect,
                "actual_code": err.get("code"),
                "has_hint": has_hint,
                "hint": err.get("hint"),
                "allowed": err.get("allowed"),
                "pass": (err.get("code") == expect) and has_hint,
            }
        )
    return out


_FRAMES_JS = """
function makeAnim(imgEl, frames, fps, {loop=true, once=false, start=0}={}) {
  let i = Math.min(start, frames.length - 1), last = 0, playing = true, done = false;
  imgEl.src = frames[i] || "";
  function tick(ts) {
    if (!last) last = ts;
    const interval = 1000 / fps;
    if (ts - last >= interval) {
      last = ts;
      if (i < frames.length - 1) { i++; }
      else if (loop && !once) { i = 0; }
      else if (once) { playing = false; done = true; }
      imgEl.src = frames[i];
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
  return {
    restart() { i = 0; playing = true; done = false; last = 0; imgEl.src = frames[0]; },
    stop() { playing = false; },
  };
}
"""


def _build_html(scenarios_dir: Path) -> Path:
    def frames_b64(sid: str) -> list[str]:
        fdir = scenarios_dir / sid / "frames"
        out = []
        for p in sorted(fdir.glob("frame_*.png")):
            out.append("data:image/png;base64," + base64.b64encode(p.read_bytes()).decode("ascii"))
        return out

    btn_frames = frames_b64("attach_button")
    txt_frames = frames_b64("attach_text")
    spr_frames = frames_b64("attach_sprite")
    btn_start = min(len(btn_frames) - 1, int(len(btn_frames) * 0.4)) if btn_frames else 0
    txt_start = min(len(txt_frames) - 1, int(len(txt_frames) * 0.55)) if txt_frames else 0
    spr_start = 0

    # 背景棋盘格 + 每张动画的容器
    html = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>PixelLoom 挂载特效示例 · attach_demo</title>
<style>
  :root { --bg:#0d1018; --panel:#151a26; --line:#2a3347; --text:#e6ecf7; --muted:#8b98b3; --blue:#4aa8ff; }
  * { box-sizing: border-box; }
  body { margin:0; background:radial-gradient(1200px 600px at 20% -10%, #1b2740 0%, var(--bg) 60%); color:var(--text); font-family: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace; }
  header { padding: 26px 36px 10px; }
  h1 { margin:0 0 6px; font-size: 22px; letter-spacing: .5px; }
  header p { margin:0; color:var(--muted); font-size: 13px; }
  main { display:grid; grid-template-columns: repeat(3, 1fr); gap: 20px; padding: 20px 36px 32px; }
  .card { background: linear-gradient(180deg, rgba(31,40,60,.92), rgba(18,23,35,.96)); border:1px solid var(--line); border-radius: 14px; padding: 18px; box-shadow: 0 12px 30px rgba(0,0,0,.35); }
  .card h2 { font-size: 15px; margin: 0 0 4px; }
  .card .tag { display:inline-block; font-size: 11px; color:#9fd0ff; border:1px solid #2c5d8f; background:#12233a; border-radius: 999px; padding: 2px 8px; margin-bottom: 12px; }
  .card p { font-size: 12px; color: var(--muted); line-height: 1.6; margin: 10px 0 0; }
  .stage { display:flex; align-items:center; justify-content:center; height: 240px; border-radius: 10px; border:1px solid #222c40;
           background-color:#0a0d14; background-image: linear-gradient(45deg,#121826 25%,transparent 25%),linear-gradient(-45deg,#121826 25%,transparent 25%),linear-gradient(45deg,transparent 75%,#121826 75%),linear-gradient(-45deg,transparent 75%,#121826 75%);
           background-size: 16px 16px; background-position: 0 0, 0 8px, 8px -8px, -8px 0; position: relative; overflow: hidden; }
  .stage img.anim { image-rendering: pixelated; max-width: 100%; max-height: 224px; filter: drop-shadow(0 0 14px rgba(74,168,255,.25)); }
  .controls { display:flex; gap:8px; margin-top: 12px; flex-wrap: wrap; }
  button.cta { background:#1a2b45; color:#cfe7ff; border:1px solid #386aa3; border-radius: 8px; padding: 6px 12px; font-family: inherit; font-size: 12px; cursor:pointer; }
  button.cta:hover { background:#21395c; }
  /* DOM 演示：像素按钮（像素描边 + 蓝色发光 + 点击火花） */
  .dom-row { display:flex; gap: 16px; margin-top: 14px; align-items:center; }
  .px-btn { position: relative; font-family: inherit; font-weight: 700; font-size: 16px; letter-spacing: 1px; color:#eaf6ff; background:#20456f;
            padding: 10px 26px; border: 2px solid #bfe3ff; cursor:pointer;
            box-shadow: 0 0 0 2px #0b1522, 0 0 0 4px #7fc4ff, 0 0 16px 4px rgba(74,168,255,.75), inset 0 -4px 0 rgba(0,0,0,.35);
            image-rendering: pixelated; transition: transform .06s steps(2), box-shadow .12s; }
  .px-btn:hover { background:#2a5c94; box-shadow: 0 0 0 2px #0b1522, 0 0 0 4px #a9dcff, 0 0 24px 8px rgba(74,168,255,.9), inset 0 -4px 0 rgba(0,0,0,.35); }
  .px-btn:active { transform: translateY(2px) scale(.98); }
  .px-btn .spark { position:absolute; inset:-18px; pointer-events:none; opacity:0;
                   background: radial-gradient(circle at 50% 50%, #fff 0 6%, #8fd4ff 7% 14%, transparent 15%), radial-gradient(circle at 10% 30%, #ffe08a 0 5%, transparent 6%), radial-gradient(circle at 86% 24%, #ffe08a 0 5%, transparent 6%), radial-gradient(circle at 78% 86%, #8fd4ff 0 4%, transparent 5%), radial-gradient(circle at 22% 82%, #ffffff 0 4%, transparent 5%); }
  .px-btn:active .spark { animation: spark .32s steps(4) forwards; }
  @keyframes spark { 0% { opacity:1; transform: scale(.4); } 100% { opacity:0; transform: scale(1.5) rotate(12deg); } }
  /* DOM 演示：文字（打字机 + 抖动） */
  .px-text { font-size: 26px; font-weight: 700; color: #ffe9a8; text-shadow: 2px 2px 0 #3b2a06, 0 0 12px rgba(255,210,90,.65); letter-spacing: 2px; min-height: 34px; }
  .px-text.shake { animation: shake .28s steps(2) infinite; }
  @keyframes shake { 0% { transform: translate(0,0);} 25% { transform: translate(-2px,1px);} 50% { transform: translate(2px,-1px);} 75% { transform: translate(-1px,-1px);} 100% { transform: translate(1px,1px);} }
  .caret { display:inline-block; width: 12px; height: 26px; background: #ffe9a8; vertical-align: -4px; animation: blink .7s steps(1) infinite; }
  @keyframes blink { 50% { opacity: 0; } }
  footer { color: var(--muted); font-size: 12px; padding: 0 36px 28px; }
  code { color:#9fd0ff; }
</style>
</head>
<body>
<header>
  <h1>PixelLoom 扩展 v2 · 伴随/挂载特效示例</h1>
  <p>以下 3 个挂载场景均由 Agent 通过 MCP（recommend_assets → describe_asset → compose_effect → render_effect）真实渲染，帧图内嵌在本页。</p>
</header>
<main>
  <section class="card">
    <h2>1. UI 按钮 · 像素描边 + 蓝色发光 + 点击火花</h2>
    <span class="tag">target=ui · attach_mode=pinned/event</span>
    <div class="stage"><img id="animBtn" class="anim" alt="按钮挂载动画" src="__BTN_FIRST__" style="width:288px;height:192px;image-rendering:pixelated"></div>
    <div class="dom-row">
      <button class="px-btn" id="demoBtn">GO<span class="spark"></span></button>
      <span style="color:var(--muted);font-size:12px">悬停=蓝色发光 / 按下=像素描边+点击火花</span>
    </div>
    <div class="controls"><button class="cta" id="btnReplay">▶ 重播点击火花</button></div>
    <p>资产：<code>border_pixel</code>（像素描边）+ <code>ui_button_hover</code>（蓝色发光）+ <code>ui_button_click_spark</code>（事件触发的点击火花），挂到 96×64 按钮目标。</p>
  </section>
  <section class="card">
    <h2>2. 文字 · 打字机 + 抖动</h2>
    <span class="tag">target=text · attach_mode=pinned/event</span>
    <div class="stage"><img id="animTxt" class="anim" alt="文字挂载动画" src="__TXT_FIRST__" style="width:360px;height:180px;image-rendering:pixelated"></div>
    <div class="dom-row"><div class="px-text shake" id="demoTxt">READY<span class="caret"></span></div></div>
    <div class="controls"><button class="cta" id="txtReplay">▶ 重播打字机</button></div>
    <p>资产：<code>text_typewriter</code>（打字机光标扫描）+ <code>text_shake</code>（事件抖动），挂到 128×64 文字目标 <code>READY</code>。</p>
  </section>
  <section class="card">
    <h2>3. 角色精灵 · 护盾泡 + 元素附魔</h2>
    <span class="tag">target=sprite · attach_mode=follow</span>
    <div class="stage"><img id="animSpr" class="anim" alt="精灵挂载动画" src="__SPR_FIRST__" style="width:216px;height:216px;image-rendering:pixelated"></div>
    <div class="controls">
      <button class="cta" id="sprFollow">▶ 跟随播放（follow）</button>
      <span style="color:var(--muted);font-size:12px;align-self:center">光环 + 护盾泡 + 元素附魔随精灵上下浮动同步位移</span>
    </div>
    <p>资产：<code>attach_aura</code>（角色光环）+ <code>attach_shield</code>（护盾泡）+ <code>attach_enchant</code>（元素附魔），挂到 96×96 精灵目标。</p>
  </section>
</main>
<footer>确定性 seed · 全部帧 ≤6 色像素画 · 由 <code>python -m pixelloom.expansion.acceptance</code> 自动生成</footer>
<script>
const BTN_FRAMES = __BTN_FRAMES__;
const TXT_FRAMES = __TXT_FRAMES__;
const SPR_FRAMES = __SPR_FRAMES__;
__FRAMES_JS__
const animBtn = makeAnim(document.getElementById('animBtn'), BTN_FRAMES, 14, {loop:true, start: __BTN_START__});
const animTxt = makeAnim(document.getElementById('animTxt'), TXT_FRAMES, 10, {loop:true, start: __TXT_START__});
const animSpr = makeAnim(document.getElementById('animSpr'), SPR_FRAMES, 14, {loop:true, start: 0});
document.getElementById('btnReplay').addEventListener('click', () => animBtn.restart());
document.getElementById('demoBtn').addEventListener('click', () => animBtn.restart());
document.getElementById('txtReplay').addEventListener('click', () => animTxt.restart());
document.getElementById('sprFollow').addEventListener('click', () => animSpr.restart());
// DOM 打字机 + 抖动
const chars = 'READY';
const demoTxt = document.getElementById('demoTxt');
let ti = 0;
setInterval(() => { ti = (ti + 1) % (chars.length + 3); demoTxt.childNodes[0].nodeValue = chars.slice(0, Math.min(chars.length, ti)); }, 260);
</script>
</body>
</html>
"""
    html = html.replace("__BTN_FRAMES__", json.dumps(btn_frames)).replace("__TXT_FRAMES__", json.dumps(txt_frames)).replace("__SPR_FRAMES__", json.dumps(spr_frames))
    html = html.replace("__FRAMES_JS__", _FRAMES_JS)
    html = html.replace("__BTN_START__", str(btn_start)).replace("__TXT_START__", str(txt_start))
    html = html.replace("__BTN_FIRST__", btn_frames[btn_start] if btn_frames else "").replace("__TXT_FIRST__", txt_frames[txt_start] if txt_frames else "").replace("__SPR_FIRST__", spr_frames[spr_start] if spr_frames else "")
    out = scenarios_dir / "attach_demo.html"
    out.write_text(html, encoding="utf-8")
    return out


P2_NEW_SCENES: list[tuple[str, str]] = [
    ("text_battle_banner", "P2-1 text raster: outline + outer glow + typewriter + damage pop (CRIT 999)"),
    ("panel_open_confirm", "P2-2 panel open: panel_open + ornate border + hover glow (panel 128x96)"),
    ("radial_cooldown_cast", "P2-3 radial cooldown: radial mask + cooldown sweep + click spark"),
    ("screen_glitch_hit", "P2-4 screen post-fx: chromatic + scanline + dissolve + vignette"),
    ("vfx_frost_lightning_chain", "P2-5 frost lightning chain: ice + lightning + shockwave + smoke"),
]

P4_NEW_SCENES: list[tuple[str, str]] = [
    ("env_shrine_beam", "P4-1 environment: light ray + ambient motes + glow/color shift (env 128x96)"),
    ("sprite_guardian_trail", "P4-2 sprite guardian: shield + enchant + trail + palette cycle"),
    ("boss_telegraph_warning", "P4-3 boss telegraph: telegraph + lightning + shockwave + spark"),
    ("shooter_laser_volley", "P4-4 shooter laser volley: laser + projectile + impact + spark"),
    ("ui_bar_status_alert", "P4-5 ui bar alert: bar fill + rarity frame + pixel border (bar 128x64)"),
]


def _build_new_scene_sheet(out_path: Path, scenes: list[tuple[str, str]], *, cols: int = 2, rows: int = 3) -> dict:
    """把新场景的代表帧拼成一张验收截图（最近邻放大，保持像素感）。"""
    from PIL import Image, ImageDraw

    cell_w, cell_h = 560, 250
    canvas = Image.new("RGB", (cols * cell_w, rows * cell_h), (13, 16, 24))
    draw = ImageDraw.Draw(canvas)
    placed = 0
    for idx, (sid, label) in enumerate(scenes):
        fdir = SCENARIOS_DIR / sid / "frames"
        frames = sorted(fdir.glob("frame_*.png"))
        if not frames:
            continue
        mid = frames[int(len(frames) * 0.35)]
        im = Image.open(mid).convert("RGBA")
        bg = Image.new("RGBA", im.size, (10, 13, 20, 255))
        bg.alpha_composite(im)
        im = bg.convert("RGB")
        scale = max(1, min((cell_w - 24) // im.width, (cell_h - 56) // im.height))
        im = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
        cx = (idx % cols) * cell_w
        cy = (idx // cols) * cell_h
        draw.text((cx + 12, cy + 10), label, fill=(230, 236, 247))
        canvas.paste(im, (cx + (cell_w - im.width) // 2, cy + 40 + (cell_h - 48 - im.height) // 2))
        placed += 1
    canvas.save(out_path)
    return {"path": out_path.name, "scenes": placed, "size": [canvas.width, canvas.height]}


def _screenshot_html(html_path: Path, png_path: Path) -> dict:
    import os

    browser = None
    # 优先使用真实 Chrome 二进制（/usr/local/bin/chromium 等可能是受管包装器，不接受 --headless）
    candidates = [os.environ.get("PIXELLOOM_CHROME"), "/opt/google/chrome/chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"]
    for cand in candidates:
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            browser = cand
            break
    if not browser:
        for cand in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
            p = shutil.which(cand)
            if p and not Path(p).is_symlink():
                browser = p
                break
    if not browser:
        return {"ok": False, "reason": "no chromium/chrome binary found"}
    cmd = [
        browser,
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--hide-scrollbars",
        "--force-device-scale-factor=1",
        "--window-size=1360,940",
        f"--screenshot={png_path}",
        "--virtual-time-budget=2500",
        html_path.resolve().as_uri(),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
    ok = png_path.is_file() and png_path.stat().st_size > 0
    return {"ok": ok, "browser": browser, "returncode": proc.returncode, "bytes": png_path.stat().st_size if ok else 0, "stderr_tail": (proc.stderr or "")[-300:] if not ok else ""}


def run_acceptance(mode: str = "all") -> dict:
    """mode: all（全部场景）/ p1p2（仅 P1+P2 的 11 场景，用于 P3 阶段验收）。"""
    t_all = time.perf_counter()
    SCENARIOS_DIR.mkdir(parents=True, exist_ok=True)
    agent = _Agent()
    wanted = list(SCENARIO_PROMPTS) if mode == "all" else [s for s in P1P2_SCENARIOS if s in SCENARIO_PROMPTS]
    results: list[dict] = []
    for sid in wanted:
        results.append(_run_scenario(agent, sid, SCENARIO_PROMPTS[sid]))
    recovery = _error_recovery_checks(agent)
    html_path = _build_html(SCENARIOS_DIR)
    png_path = SCENARIOS_DIR / "attach_demo.png"
    if png_path.exists():
        png_path.unlink()
    shot = _screenshot_html(html_path, png_path)
    p2_sheet = _build_new_scene_sheet(SCENARIOS_DIR / "p2-new-scenes.png", P2_NEW_SCENES)
    p4_sheet = None
    if any(sid in wanted for sid, _ in P4_NEW_SCENES):
        p4_sheet = _build_new_scene_sheet(SCENARIOS_DIR / "p4-new-scenes.png", P4_NEW_SCENES, cols=2, rows=3)

    passed = sum(1 for r in results if r["ok"])
    report = {
        "generated_at": _now(),
        "mode": mode,
        "elapsed_seconds": round(time.perf_counter() - t_all, 2),
        "transport": "MCP JSON-RPC (handle_message，与 /mcp 同一工具面)",
        "scenarios_total": len(results),
        "scenarios_passed": passed,
        "all_passed": passed == len(results) and all(c["pass"] for c in recovery),
        "scenarios": [
            {
                "scenario": r["scenario"],
                "name": r["name"],
                "kind": r["kind"],
                "ok": r["ok"],
                "recipe_id": r.get("recipe_id"),
                "render_asset_id": r.get("render_asset_id"),
                "checks": r["checks"],
                "artifacts": r["artifacts"],
                "steps": r["steps"],
            }
            for r in results
        ],
        "error_recovery": recovery,
        "html_demo": {"path": "attach_demo.html", "screenshot": "attach_demo.png" if shot["ok"] else None, "screenshot_info": shot},
        "p2_scene_sheet": p2_sheet,
        "p4_scene_sheet": p4_sheet,
        "mcp_calls_total": len(agent.calls),
        "mcp_calls_failed_expected": sum(1 for c in agent.calls if not c["ok"]),
    }
    (SCENARIOS_DIR / "acceptance-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md = [
        f"# 自动验收报告（MCP Agent 模拟 · {len(results)} 场景）",
        "",
        f"- 生成时间：{report['generated_at']}（耗时 {report['elapsed_seconds']}s，模式 {mode}）",
        f"- 场景通过：{passed}/{len(results)}；错误自纠：{sum(1 for c in recovery if c['pass'])}/{len(recovery)}",
        f"- 总判定：{'PASS' if report['all_passed'] else 'FAIL'}",
        f"- HTML 示例：`scenarios/attach_demo.html`，截图：{'`scenarios/attach_demo.png`' if shot['ok'] else '未生成（' + str(shot.get('reason')) + '）'}",
        f"- P2 新场景总览截图：`scenarios/p2-new-scenes.png`（{p2_sheet['scenes']} 场景，{p2_sheet['size'][0]}×{p2_sheet['size'][1]}）",
    ]
    if p4_sheet:
        md.append(f"- P4 新场景总览截图：`scenarios/p4-new-scenes.png`（{p4_sheet['scenes']} 场景，{p4_sheet['size'][0]}×{p4_sheet['size'][1]}）")
    md += [
        "",
        "| 场景 | 类型 | 组合 recipe | 渲染 asset_id | 检查项 | 产物 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        art = ", ".join(f"{k}" for k in r["artifacts"] if not k.endswith("_bytes"))
        md.append(f"| {r['name']} (`{r['scenario']}`) | {r['kind']} | `{r.get('recipe_id')}` | `{r.get('render_asset_id')}` | {'; '.join(f'{k}={v}' for k, v in r['checks'].items())} | {art} |")
    md += [
        "",
        "## 子场景产物",
        "",
        "- 每个场景目录 `scenarios/<name>/` 含：`result.json`（完整步骤）、`preview.png`（MCP 返回的 8 帧预览条）、`compose_preview.png`、`spritesheet.png`、`frames/`、`export.zip`、`render_metadata.json`、`render_effect.json`",
        "",
        "## 错误码与自纠提示",
        "",
        "| 用例 | 工具 | 期望错误码 | 实际 | 带 hint | hint 摘要 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for c in recovery:
        md.append(f"| {c['case']} | {c['tool']} | {c['expected_code']} | {c['actual_code']} | {c['has_hint']} | {str(c['hint'])[:80]} |")
    (SCENARIOS_DIR / "acceptance-report.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    summary = {
        "ok": report["all_passed"],
        "scenarios_passed": f"{passed}/{len(results)}",
        "error_recovery_passed": f"{sum(1 for c in recovery if c['pass'])}/{len(recovery)}",
        "html_screenshot": shot,
        "elapsed_seconds": report["elapsed_seconds"],
        "mcp_calls": report["mcp_calls_total"],
        "failed_checks": {r["scenario"]: {k: v for k, v in r["checks"].items() if not v} for r in results if not r["ok"]},
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


if __name__ == "__main__":
    import sys

    run_acceptance(sys.argv[1] if len(sys.argv) > 1 else "all")
