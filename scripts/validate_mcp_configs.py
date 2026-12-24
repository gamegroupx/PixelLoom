#!/usr/bin/env python3
"""校验 examples/mcp-configs/*.json 为合法 JSON 且具备 mcpServers.pixelloom 基本结构。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = ROOT / "examples" / "mcp-configs"


def validate_dir(directory: Path) -> list[dict]:
    results: list[dict] = []
    files = sorted(directory.glob("*.json"))
    if not files:
        raise SystemExit(f"未找到配置 JSON：{directory}")
    for path in files:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)  # 语法不合法会抛 JSONDecodeError
        if not isinstance(data, dict):
            raise ValueError(f"{path.name}: 顶层必须为对象")
        servers = data.get("mcpServers")
        if not isinstance(servers, dict) or not isinstance(servers.get("pixelloom"), dict):
            raise ValueError(f"{path.name}: 缺少 mcpServers.pixelloom")
        cfg = servers["pixelloom"]
        if "url" in cfg:
            if not str(cfg["url"]).startswith(("http://", "https://")):
                raise ValueError(f"{path.name}: url 必须是 http(s) 地址")
            kind = "http"
            detail = cfg["url"]
        else:
            if not isinstance(cfg.get("command"), str) or not cfg["command"]:
                raise ValueError(f"{path.name}: stdio 配置缺少 command")
            args = cfg.get("args")
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                raise ValueError(f"{path.name}: args 必须为字符串数组")
            if "mcp" not in args or "pixelloom" not in args:
                raise ValueError(f"{path.name}: args 需包含 -m pixelloom mcp")
            kind = "stdio"
            detail = " ".join([cfg["command"], *args])
        results.append({"file": path.name, "transport": kind, "detail": detail, "ok": True})
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dir", default=str(DEFAULT_DIR), help="配置目录（默认 examples/mcp-configs）")
    args = ap.parse_args()
    try:
        rows = validate_dir(Path(args.dir))
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    for row in rows:
        print(f"PASS {row['file']} [{row['transport']}] {row['detail']}")
    print(f"PASS {len(rows)} configs valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
