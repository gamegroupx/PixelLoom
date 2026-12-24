"""可选的云端大模型查询解析（BYOK）。

模型配置来源按优先级：
1. `PIXELLOOM_LLM_*` 环境变量
2. `pixelloom.toml` 的 `[llm]`

未配置时全程本地规则、不联网；没有内置供应商或默认 key。
模型只做"理解"，不接触也不上传任何素材文件。
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from ..config import Settings

SYSTEM_PROMPT = """你是本地素材库的检索助手。用户会用一句话描述他想要的声音/图片/视频/模型素材。
请把它拆成检索要素，只输出 JSON，不要解释。

输出格式：
{"keywords":["原文中的关键名词，中文，2-4个"],"synonyms":["这些关键词的同义词或更专业的说法，可以中英混排，6-12个"],
"modality":"audio|image|video|model3d|motion 之一，无法判断填 null",
"slots":{"gender":"男声/女声，没有则省略","environment":"环境词，没有则省略","action":"动作词，没有则省略"}}

注意：keywords 必须来自用户原话，synonyms 才允许你联想。
用户要的是"素材列表"，不是"生成"，所以不要输出如何制作的内容。"""

PROTOCOLS = {"openai", "anthropic"}
ANTHROPIC_VERSION = "2023-06-01"


def _normalize_protocol(value: str) -> str:
    proto = (value or "").strip().lower()
    return proto if proto in PROTOCOLS else "openai"


def effective(settings: Settings) -> dict | None:
    """当前生效的模型配置；都没有则返回 None（本地规则降级）。"""
    if settings.llm_base_url and settings.llm_api_key and settings.llm_model:
        return {
            "protocol": _normalize_protocol(settings.llm_protocol),
            "base_url": settings.llm_base_url,
            "api_key": settings.llm_api_key,
            "model": settings.llm_model,
            "source": settings.llm_source,
        }
    return None


def available(settings: Settings) -> bool:
    return effective(settings) is not None


def status(settings: Settings) -> dict:
    cfg = effective(settings)
    if cfg:
        return {
            "enabled": True,
            "source": cfg["source"],
            "protocol": cfg["protocol"],
            "model": cfg["model"],
            "hint": "",
        }
    hint = "未配置模型：可在 pixelloom.toml 的 [llm] 或 PIXELLOOM_LLM_* 环境变量中配置；当前使用内置规则。"
    return {
        "enabled": False,
        "source": "",
        "protocol": "",
        "model": "",
        "hint": hint,
    }


def _post(url: str, headers: dict, payload: dict, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _call_openai(cfg: dict, query: str) -> str:
    data = _post(
        cfg["base_url"].rstrip("/") + "/chat/completions",
        {"Authorization": f"Bearer {cfg['api_key']}"},
        {
            "model": cfg["model"],
            "temperature": 0.1,
            "max_tokens": 400,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": query},
            ],
        },
    )
    return data["choices"][0]["message"]["content"]


def _call_anthropic(cfg: dict, query: str) -> str:
    base = cfg["base_url"].rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    data = _post(
        base + "/messages",
        {"x-api-key": cfg["api_key"], "anthropic-version": ANTHROPIC_VERSION},
        {
            "model": cfg["model"],
            "temperature": 0.1,
            "max_tokens": 400,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": query}],
        },
    )
    return data["content"][0]["text"]


def _extract_json(content: str) -> dict | None:
    content = content.strip()
    content = re.sub(r"^```(?:json)?|```$", "", content, flags=re.MULTILINE).strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if not m:
            return None
        try:
            return json.loads(m.group())
        except json.JSONDecodeError:
            return None


def parse_query(query: str, settings: Settings) -> dict | None:
    cfg = effective(settings)
    if not cfg:
        return None
    try:
        if cfg["protocol"] == "anthropic":
            content = _call_anthropic(cfg, query)
        else:
            content = _call_openai(cfg, query)
    except (urllib.error.URLError, KeyError, IndexError, TimeoutError, json.JSONDecodeError, OSError):
        return None

    parsed = _extract_json(content)
    if not isinstance(parsed, dict):
        return None

    keywords = [str(k).strip() for k in parsed.get("keywords", []) if str(k).strip()]
    synonyms = [str(s).strip() for s in parsed.get("synonyms", []) if str(s).strip()]
    modality = parsed.get("modality")
    if modality not in {"audio", "image", "video", "model3d", "motion"}:
        modality = None

    return {
        "keywords": keywords[:6],
        "synonyms": synonyms[:14],
        "modality": modality,
        "slots": parsed.get("slots") or {},
    }
