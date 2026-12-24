#!/usr/bin/env python3
"""PixelLoom MCP 跨平台冒烟脚本（仅标准库，不依赖 GUI 客户端）。

依次执行：initialize → tools/list → compose → render → export → check_style，
逐项输出 PASS/FAIL 与耗时。

示例：
    python scripts/smoke_mcp.py --transport stdio --toolset core
    python scripts/smoke_mcp.py --transport stdio --toolset full
    python scripts/smoke_mcp.py --transport http --url http://127.0.0.1:3000/mcp --toolset core

与服务端使用同一个 PIXELLOOM_HOME（默认 ~/PixelLoom）。
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "http://127.0.0.1:3000/mcp"
RECIPE_ID = "explosion_core"
SLOTS = {"palette": "fire_ember", "power": 0.6, "seed": 11}
REQUIRED_TOOLS = ("compose_effect", "render_effect", "export_asset", "check_style")
FULL_SENTINELS = ("library_stats", "sync_library", "describe_capabilities")


class SmokeError(RuntimeError):
    pass


class HttpTransport:
    def __init__(self, url: str, timeout: float):
        self.url = url
        self.timeout = timeout
        self.session_id = ""
        self._id = 0

    def request(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        body = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
                if sid:
                    self.session_id = sid
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            status = exc.code
        except urllib.error.URLError as exc:
            raise SmokeError(f"无法连接 {self.url}: {exc.reason}（确认服务已启动：python -m pixelloom serve）") from exc
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SmokeError(f"HTTP {status} 响应不是合法 JSON: {raw[:200]!r}") from exc
        if status != 200:
            raise SmokeError(f"HTTP {status}: {json.dumps(data, ensure_ascii=False)[:300]}")
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            raise SmokeError(f"JSON-RPC 错误 {err.get('code')}: {err.get('message')}")
        return data.get("result") or {}

    def close(self) -> None:
        return None


class StdioTransport:
    def __init__(self, toolset: str, home: str | None, timeout: float):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        if home:
            env["PIXELLOOM_HOME"] = str(Path(home).expanduser().resolve())
        self.timeout = timeout
        self._id = 0
        self._stdout_q: queue.Queue = queue.Queue()
        self._stderr_lines: list[str] = []
        cmd = [sys.executable, "-m", "pixelloom", "mcp", "--toolset", toolset]
        try:
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                cwd=str(ROOT),
            )
        except OSError as exc:
            raise SmokeError(f"无法启动 stdio 子进程: {exc}") from exc
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self._stdout_q.put(line)
        self._stdout_q.put(None)

    def _read_stderr(self) -> None:
        assert self.proc.stderr is not None
        for line in self.proc.stderr:
            self._stderr_lines.append(line.rstrip())

    def request(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        req_id = self._id
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise SmokeError(f"stdio 子进程已退出: {exc}") from exc
        deadline = time.time() + self.timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                stderr = "\n".join(self._stderr_lines[-5:])
                raise SmokeError(f"等待 {method} 响应超时（{self.timeout}s）{(': ' + stderr) if stderr else ''}")
            try:
                line = self._stdout_q.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                stderr = "\n".join(self._stderr_lines[-5:])
                raise SmokeError(f"stdio 子进程提前退出（code={self.proc.poll()}）{(': ' + stderr) if stderr else ''}")
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                # 忽略非 JSON 日志行，继续等待目标响应
                continue
            if isinstance(data, dict) and data.get("id") == req_id:
                if data.get("error"):
                    err = data["error"]
                    raise SmokeError(f"JSON-RPC 错误 {err.get('code')}: {err.get('message')}")
                return data.get("result") or {}

    def close(self) -> None:
        proc = getattr(self, "proc", None)
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def _tool_payload(result: dict) -> dict:
    content = result.get("content") or []
    if not content or not isinstance(content[0], dict):
        raise SmokeError(f"tools/call 返回缺少 content: {result}")
    text = content[0].get("text") or "{}"
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SmokeError(f"工具返回文本不是 JSON: {text[:200]!r}") from exc
    if result.get("isError") or payload.get("ok") is False:
        err = payload.get("error") or {}
        msg = f"{err.get('code', 'TOOL_ERROR')}: {err.get('message', '工具调用失败')}"
        if err.get("hint"):
            msg += f"（hint: {err['hint']}）"
        raise SmokeError(msg)
    return payload


def run_smoke(transport: str, url: str, toolset: str, home: str | None, timeout: float) -> int:
    started = time.perf_counter()
    passed = 0
    total = 6
    client = HttpTransport(url, timeout) if transport == "http" else StdioTransport(toolset, home, timeout)

    def step(name: str, fn):
        nonlocal passed
        t0 = time.perf_counter()
        try:
            detail = fn()
        except Exception as exc:  # noqa: BLE001
            elapsed = (time.perf_counter() - t0) * 1000
            print(f"[FAIL] {name} ({elapsed:.0f} ms): {exc}")
            return None
        elapsed = (time.perf_counter() - t0) * 1000
        passed += 1
        suffix = f" — {detail}" if detail else ""
        print(f"[PASS] {name} ({elapsed:.0f} ms){suffix}")
        return detail

    state: dict = {}
    try:
        def do_initialize():
            res = client.request(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "pixelloom-smoke", "version": "0.2.0"},
                },
            )
            info = res.get("serverInfo") or {}
            if info.get("name") != "pixelloom":
                raise SmokeError(f"serverInfo.name 异常: {info}")
            return f"server={info.get('name')} version={info.get('version')} protocol={res.get('protocolVersion')}"

        step("initialize", do_initialize)

        def do_tools_list():
            res = client.request("tools/list", {})
            names = [t.get("name") for t in (res.get("tools") or []) if isinstance(t, dict)]
            missing = [n for n in REQUIRED_TOOLS if n not in names]
            if missing:
                raise SmokeError(f"tools/list 缺少核心工具: {missing}")
            if toolset == "full":
                missing_full = [n for n in FULL_SENTINELS if n not in names]
                if missing_full:
                    raise SmokeError(f"toolset=full 缺少工具: {missing_full}（HTTP 服务需以 PIXELLOOM_TOOLSET=full 启动）")
            return f"{len(names)} tools"

        step("tools/list", do_tools_list)

        def do_compose():
            res = client.request(
                "tools/call",
                {"name": "compose_effect", "arguments": {"recipe_id": RECIPE_ID, "slots": SLOTS}},
            )
            payload = _tool_payload(res)
            if not payload.get("spec_hash"):
                raise SmokeError("compose_effect 未返回 spec_hash")
            return f"recipe={RECIPE_ID} spec_hash={str(payload.get('spec_hash'))[:12]}"

        step("compose (compose_effect)", do_compose)

        def do_render():
            res = client.request(
                "tools/call",
                {"name": "render_effect", "arguments": {"recipe_id": RECIPE_ID, "slots": SLOTS}},
            )
            payload = _tool_payload(res)
            aid = payload.get("asset_id")
            if not aid:
                raise SmokeError("render_effect 未返回 asset_id")
            state["asset_id"] = aid
            files = payload.get("files") or {}
            sheet = files.get("spritesheet") or ""
            if sheet and str(sheet).startswith(("/", "\\")):
                raise SmokeError(f"render_effect 返回了绝对路径 spritesheet: {sheet}")
            return f"asset_id={aid}"

        step("render (render_effect)", do_render)

        def do_export():
            aid = state.get("asset_id")
            if not aid:
                raise SmokeError("缺少 render 产出的 asset_id")
            res = client.request(
                "tools/call",
                {"name": "export_asset", "arguments": {"asset_id": aid, "format": "zip"}},
            )
            payload = _tool_payload(res)
            return f"format={payload.get('format', 'zip')} filename={payload.get('filename', '')}"

        step("export (export_asset)", do_export)

        def do_check_style():
            aid = state.get("asset_id")
            if not aid:
                raise SmokeError("缺少 render 产出的 asset_id")
            res = client.request(
                "tools/call",
                {"name": "check_style", "arguments": {"scope": "asset", "asset_id": aid}},
            )
            payload = _tool_payload(res)
            summary = payload.get("summary") or {}
            return f"issues={summary.get('issues', len(payload.get('issues') or []))} style={summary.get('style_id', '')}"

        step("check_style", do_check_style)
    finally:
        client.close()
    total_ms = (time.perf_counter() - started) * 1000
    ok = passed == total
    print(f"{'PASS' if ok else 'FAIL'} smoke_mcp: {passed}/{total} steps in {total_ms:.0f} ms ({transport}, toolset={toolset})")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="PixelLoom MCP 冒烟测试（initialize → tools/list → compose → render → export → check_style）")
    ap.add_argument("--transport", choices=["stdio", "http"], default="stdio", help="传输方式（默认 stdio）")
    ap.add_argument("--url", default=DEFAULT_URL, help=f"HTTP 模式下的 MCP 地址（默认 {DEFAULT_URL}）")
    ap.add_argument("--toolset", choices=["core", "full"], default="core", help="期望的工具面档位（默认 core）")
    ap.add_argument("--home", default=None, help="可选：stdio 子进程使用的 PIXELLOOM_HOME（默认沿用环境/~/PixelLoom）")
    ap.add_argument("--timeout", type=float, default=60.0, help="单步请求超时秒数（默认 60）")
    args = ap.parse_args()
    return run_smoke(args.transport, args.url, args.toolset, args.home, args.timeout)


if __name__ == "__main__":
    raise SystemExit(main())
