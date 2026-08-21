#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
项目进度台 - 本地后端服务（零依赖，仅用 Python 标准库）

职责：
  - 托管前端 index.html
  - 提供 REST API，读写 D:\Survey_Hub 下的 .md 文件（人机共读，无数据库）
  - 日报写入严格沿用现有格式，且「追加不覆盖」，保护工作日报生成器等自动化已写入内容

运行：
  python server.py            # 默认 vault=D:\Survey_Hub, 端口 8777
  WB_VAULT="D:/Survey_Hub" WB_PORT=8777 python server.py
"""

import os
import re
import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, date

# ----------------------------- 配置 -----------------------------
VAULT = os.environ.get("WB_VAULT", r"D:\Survey_Hub")
PORT = int(os.environ.get("WB_PORT", "8777"))
APP_DIR = os.path.dirname(os.path.abspath(__file__))

PROJECTS_FILE = os.path.join(VAULT, "03_Projects", "01 项目进展", "看板项目.md")
TASKS_FILE = os.path.join(VAULT, "03_Projects", "01 项目进展", "看板任务.md")
DIARY_DIR = os.path.join(VAULT, "101_工作日报")

PROJECT_FIELDS = ["状态", "阶段", "协作方", "关键节点", "隐藏", "备注"]
TASK_FIELDS = ["id", "项目", "标题", "优先级", "截止", "完成"]

PROJECT_HEADER = (
    "# 项目看板数据\n\n"
    "> 本文件由「项目进度台」前端看板自动维护，也可手动编辑。\n"
    "> 每个项目以 `## 项目号 | 类型 | 名称` 开头，下方为 `- 字段: 值`。\n"
    "> 字段：状态 / 阶段 / 协作方 / 关键节点 / 隐藏(true|false) / 备注。\n"
    "> 关键节点格式：YYYY-MM-DD 或留空。隐藏=true 的项目在看板中默认不显示（可手动展开）。\n"
)
TASK_HEADER = (
    "# 看板任务\n\n"
    "> 由「项目进度台」维护。每个任务以 `## 任务` 开头，下方为 `- 字段: 值`。\n"
    "> 字段：id / 项目 / 标题 / 优先级(P0|P1|P2) / 截止(YYYY-MM-DD，留空表示无期限) / 完成(true|false)。\n"
    "> 「今天要处理」置顶区会自动聚合：未完成且（截止<=今天 或 无截止）的任务，逾期项标红。\n"
)


# ----------------------------- 路径安全 -----------------------------
def safe_path(*parts):
    """拼接并校验路径必须落在 VAULT 内，防止路径穿越。"""
    target = os.path.normpath(os.path.join(VAULT, *parts))
    if not (target == VAULT or target.startswith(VAULT + os.sep)):
        raise PermissionError("路径越界: " + target)
    return target


def read_text(path):
    if not os.path.exists(path):
        return ""
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def write_text(path, text):
    """原子化写入：先写临时文件，再 os.replace，防写入中间态被读 / 防权限瞬态错误。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


# ----------------------------- 解析 / 序列化：项目 -----------------------------
def parse_blocks(text, header_marker):
    """通用解析：以 `## xxx` 开头的块，下方 `- 键: 值` 行。返回 list[(title, {key:value})]"""
    blocks = []
    lines = text.split("\n")
    cur_title = None
    cur_dict = None
    for line in lines:
        m = re.match(r"^##\s+(.*)$", line)
        if m:
            if cur_title is not None:
                blocks.append((cur_title, cur_dict))
            cur_title = m.group(1).strip()
            cur_dict = {}
            continue
        if cur_title is None:
            continue
        fm = re.match(r"^-\s*([^:：]+)[:：]\s*(.*)$", line)
        if fm:
            key = fm.group(1).strip()
            val = fm.group(2).strip()
            cur_dict[key] = val
    if cur_title is not None:
        blocks.append((cur_title, cur_dict))
    return blocks


def parse_projects():
    text = read_text(PROJECTS_FILE)
    if not text.strip():
        return []
    out = []
    for title, d in parse_blocks(text, "项目"):
        parts = [p.strip() for p in title.split("|")]
        no = parts[0] if len(parts) > 0 else ""
        ptype = parts[1] if len(parts) > 1 else ""
        name = parts[2] if len(parts) > 2 else ""
        hidden = str(d.get("隐藏", "false")).strip().lower() in ("true", "1", "是", "yes")
        out.append({
            "no": no,
            "type": ptype,
            "name": name,
            "status": d.get("状态", ""),
            "phase": d.get("阶段", ""),
            "partner": d.get("协作方", ""),
            "milestone": d.get("关键节点", ""),
            "hidden": hidden,
            "note": d.get("备注", ""),
        })
    return out


def serialize_projects(projects):
    lines = [PROJECT_HEADER.rstrip("\n")]
    for p in projects:
        lines.append("")
        lines.append(f"## {p.get('no','')} | {p.get('type','')} | {p.get('name','')}")
        lines.append(f"- 状态: {p.get('status','')}")
        lines.append(f"- 阶段: {p.get('phase','')}")
        lines.append(f"- 协作方: {p.get('partner','')}")
        lines.append(f"- 关键节点: {p.get('milestone','')}")
        lines.append(f"- 隐藏: {str(p.get('hidden', False)).lower()}")
        lines.append(f"- 备注: {p.get('note','')}")
    return "\n".join(lines) + "\n"


def parse_tasks():
    text = read_text(TASKS_FILE)
    if not text.strip():
        return []
    out = []
    for title, d in parse_blocks(text, "任务"):
        done = str(d.get("完成", "false")).strip().lower() in ("true", "1", "是", "yes")
        out.append({
            "id": d.get("id", ""),
            "project": d.get("项目", ""),
            "title": d.get("标题", ""),
            "priority": d.get("优先级", "P2"),
            "due": d.get("截止", ""),
            "done": done,
        })
    return out


def serialize_tasks(tasks):
    lines = [TASK_HEADER.rstrip("\n")]
    for t in tasks:
        lines.append("")
        lines.append("## 任务")
        lines.append(f"- id: {t.get('id','')}")
        lines.append(f"- 项目: {t.get('项目', t.get('project',''))}")
        lines.append(f"- 标题: {t.get('标题', t.get('title',''))}")
        lines.append(f"- 优先级: {t.get('优先级', t.get('priority','P2'))}")
        lines.append(f"- 截止: {t.get('截止', t.get('due',''))}")
        lines.append(f"- 完成: {str(t.get('完成', t.get('done', False))).lower()}")
    return "\n".join(lines) + "\n"


# ----------------------------- 日报 -----------------------------
def diary_path(d):
    """d: YYYY-MM-DD -> 101_工作日报/YYYY-MM/YYYYMMDD.md，带安全校验"""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", d or ""):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    ym = d[:7]
    ymd = d.replace("-", "")
    return safe_path("101_工作日报", ym, ymd + ".md")


def build_block_text(block):
    """block: {project_no, type, name, items:[...]} -> 标准日报块文本"""
    no = (block.get("project_no") or "").strip()
    ptype = (block.get("type") or "").strip()
    name = (block.get("name") or "").strip()
    items = [i.strip() for i in (block.get("items") or []) if str(i).strip()]
    lines = []
    header = (no + " " + ptype).strip()
    lines.append(header)
    if name:
        lines.append(name)
    lines.append("工作内容：")
    for i, it in enumerate(items, 1):
        lines.append(f"{i}.{it}")
    return "\n".join(lines)


def _split_blocks(text):
    """按空行切分为块，返回 [(block_text, start, end)]，保留原文偏移。"""
    blocks = []
    pos = 0
    for part in re.split(r"\n\n+", text):
        if part.strip() == "":
            pos += len(part) + 2
            continue
        start = text.find(part, pos)
        if start < 0:
            start = pos
        blocks.append((part, start, start + len(part)))
        pos = start + len(part) + 2
    return blocks


def append_diary(d, blocks):
    path = diary_path(d)
    existing = read_text(path)
    result = existing
    for b in blocks:
        head = (b.get("project_no", "") + " " + b.get("type", "")).strip()
        name = (b.get("name", "") or "").strip()
        items = [str(i).strip() for i in b.get("items", []) if str(i).strip()]
        if (not head and not name) or not items:
            continue
        # 查找是否已存在同名项目块（首行匹配 head，且 name 在块内）
        found = None
        for blk, s, e in _split_blocks(result):
            first = blk.split("\n")[0].strip()
            if first == head or (head and head in first) or (name and name in blk):
                if name and name not in blk:
                    continue
                found = (blk, s, e)
                break
        if found is None:
            block_text = build_block_text(b)
            sep = "\n\n" if result.strip() else ""
            result = result.rstrip("\n") + sep + "\n\n" + block_text + "\n"
        else:
            blk, s, e = found
            new_items = [it for it in items if it not in blk]
            if not new_items:
                continue
            nums = [int(m) for m in re.findall(r"^(\d+)\.", blk, re.M)]
            nxt = (max(nums) if nums else 0) + 1
            add = "\n".join(f"{nxt + i}.{it}" for i, it in enumerate(new_items))
            result = result[:e] + "\n" + add + result[e:]
    write_text(path, result)
    return result


# ----------------------------- HTTP 处理 -----------------------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # 静默日志

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra_headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length == 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        try:
            return json.loads(raw)
        except Exception:
            return {}

    def _err(self, code, msg):
        """统一错误响应，附可读 message（前端 toast 直接取 message）"""
        self._send(code, {"ok": False, "error": str(msg)})

    def do_OPTIONS(self):
        self._send(204, b"")

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)
        try:
            if path in ("/", "/index.html"):
                html = read_text(os.path.join(APP_DIR, "index.html"))
                if not html:
                    self._send(404, "index.html 未找到，请确认与 server.py 同目录")
                    return
                # 禁止缓存，确保每次改动立即生效（前端调试期）
                self._send(200, html, "text/html; charset=utf-8", {
                    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                    "Pragma": "no-cache",
                    "Expires": "0",
                })
                return
            if path == "/api/projects":
                self._send(200, parse_projects())
                return
            if path == "/api/tasks":
                self._send(200, parse_tasks())
                return
            if path == "/api/diary":
                d = (qs.get("date", [""])[0])
                p = diary_path(d)
                self._send(200, {"date": d, "content": read_text(p)})
                return
            if path == "/api/health":
                self._send(200, {"ok": True, "vault": VAULT})
                return
            self._send(404, {"ok": False, "error": "not found"})
        except Exception as e:
            self._send(500, {"ok": False, "error": str(e)})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        try:
            data = self._read_body()
            if path == "/api/projects":
                write_text(PROJECTS_FILE, serialize_projects(data))
                self._send(200, {"ok": True})
                return
            if path == "/api/tasks":
                write_text(TASKS_FILE, serialize_tasks(data))
                self._send(200, {"ok": True})
                return
            if path == "/api/diary":
                d = data.get("date", "")
                mode = data.get("mode", "append")
                if mode == "raw":
                    p = diary_path(d)
                    write_text(p, data.get("text", ""))
                    self._send(200, {"ok": True, "content": data.get("text", "")})
                else:
                    result = append_diary(d, data.get("blocks", []))
                    self._send(200, {"ok": True, "content": result})
                return
            if path == "/api/import":
                # 整体替换项目与任务（来自导出 JSON）
                if "projects" in data:
                    write_text(PROJECTS_FILE, serialize_projects(data["projects"]))
                if "tasks" in data:
                    write_text(TASKS_FILE, serialize_tasks(data["tasks"]))
                self._send(200, {"ok": True})
                return
            self._send(404, {"ok": False, "error": "not found"})
        except Exception as e:
            self._send(500, {"ok": False, "error": str(e)})


def main():
    os.makedirs(VAULT, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"[项目进度台] 服务已启动: http://127.0.0.1:{PORT}")
    print(f"[项目进度台] 数据根目录: {VAULT}")
    print("[项目进度台] 按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[项目进度台] 已停止")
        server.shutdown()


if __name__ == "__main__":
    main()
