import json, os, subprocess
import urllib.request
from pathlib import Path
from permissions import WORKSPACE, resolve_in_workspace
from skills import discover, parse_skill

MAX_OUTPUT = 8000
TOOLS = {}


def tool(name, description, parameters):
    def decorator(func):
        TOOLS[name] = {
            "schema": {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": parameters
                },
            },
            "func": func
        }
        return func
    return decorator

def get_schemas():
    return [t["schema"] for t in TOOLS.values()]

def _params(**props):
    return {
        "type": "object",
        "properties": {k: {"type": "string", "description": v} for k, v in props.items()},
        "required": list(props)
    }

@tool("list_dir", "列出某个目录下的文件和子目录", _params(path="目录路径，当前目录写."))
def list_dir(path="."):
    p = resolve_in_workspace(path)
    if p is None:
        return "[错误] 路径在工作区外！"
    return "\n".join(sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir())) or "(空目录)"

@tool("read_files", "读取一个文本文件的内容。", _params(path="文件路径"))
def read_files(path: str) -> str:
    p = resolve_in_workspace(path)
    if p is None:
        return "[错误] 路径在工作区外！"
    return p.read_text(encoding="utf-8")


@tool("write_files", "把内容写入文件，已存在则覆盖，目录不存在会自动创建。", _params(path="文件路径", content="要写入的完整内容"))
def write_files(path, content):
    p = resolve_in_workspace(path)
    if p is None:
        return "[错误] 路径在工作区外！"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"已写入 {path}（{len(content)} 字符）"

def edit_files(path, old, new):
    return None

@tool("run_shell", "在当前目录执行一条 shell 命令，返回退出码、标准输出和错误输出。", _params(command="要执行的命令"))
def run_shell(command: str, timeout=30) -> str:
    try:
        p = subprocess.run(command, shell=True, cwd=WORKSPACE, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return f"[超时] 命令执行超过 {timeout} 秒，已终止。"
    return f"[exit {p.returncode}]\n{p.stdout}{p.stderr}"

@tool("fetch_url", "抓取一个网页或接口的文本内容。url 必须以 http 或 https 开头。", _params(url="完整的URL"))
def fetch_url(url):
    req = urllib.request.Request(url, headers={"User-Agent": "RiverAT"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read().decode("utf-8", errors="replace")

@tool(
    name="load_skill",
    description="读取一个技能的完整说明。任务和「可用技能」列表里某个技能的用途匹配时调用。",
    parameters={"type": "object",
                "properties": {"name": {"type": "string", "description": "技能名"}},
                "required": ["name"]},
)
def load_skill(name):
    found = discover()
    if name not in found:
        return f"Error: 没有名为 {name!r} 的技能，可用：{', '.join(found) or '无'}"
    path = found[name]["path"]
    _, body = parse_skill(path.read_text(encoding="utf-8"))
    extras = sorted(p.name for p in path.parent.iterdir() if p.name != "SKILL.md")
    rel = path.parent.relative_to(WORKSPACE)
    note = f"\n\n（技能目录 {rel}/ 下还有：{', '.join(extras)}）" if extras else ""
    return f"{SKILL_MARK} {name}\n{body}{note}"

@tool(
    name="schedule_task",
    description=("创建一个定时任务，到时间后 Agent 会在无人值守的情况下执行 prompt，并把结果发给用户。"
                 "spec 写法：every 30m / every 2h / daily 09:00。"
                 "kind=heartbeat 表示例行检查，没有需要汇报的内容时不打扰用户。"
                 "allow 是逗号分隔的预授权工具，只能从 fetch_url、write_file 中选，可以为空。"),
    parameters={"type": "object", "properties": {
        "spec": {"type": "string"}, "prompt": {"type": "string"},
        "kind": {"type": "string", "enum": ["task", "heartbeat"]},
        "allow": {"type": "string"}}, "required": ["spec", "prompt"]},
)
def schedule_task(spec, prompt, kind="task", allow=""):
    if CURRENT["chat_id"] is None:
        return "Error: 只能在消息渠道里创建定时任务"
    allow_set = {a.strip() for a in allow.split(",") if a.strip()}
    try:
        t = get_scheduler().add(spec, prompt, CURRENT["chat_id"], allow_set, kind)
    except ValueError as e:
        return f"Error: {e}"
    return f"已创建任务 {t['id']}，下次执行：{t['next_run']}"

def format_tasks(tasks):
    if not tasks:
        return "当前没有定时任务。"
    return "\n".join(f"{t['id']}  {t['spec']}  下次 {t['next_run']}  "
                     f"{'[心跳] ' if t['kind'] == 'heartbeat' else ''}{t['prompt'][:40]}"
                     + (f"  预授权：{','.join(t['allow'])}" if t["allow"] else "")
                     for t in tasks)


@tool("list_tasks", "列出当前聊天的所有定时任务。", {"type": "object", "properties": {}})
def list_tasks():
    return format_tasks([t for t in get_scheduler().tasks if t["chat_id"] == CURRENT["chat_id"]])


@tool("cancel_task", "取消一个定时任务。", {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]})
def cancel_task(task_id):
    ok = get_scheduler().remove(task_id, CURRENT["chat_id"])
    return f"已取消 {task_id}" if ok else f"Error: 没有找到任务 {task_id}"

def execute(name, args):
    if name not in TOOLS:
        return f"Error: 不存在工具 '{name}'，可用工具：{', '.join(TOOLS)}"
    try:
        result = str(TOOLS[name]["func"](**args))
    except Exception as e:
        return f"Error: {type(e).__name__}: {e}"
    if len(result) > MAX_OUTPUT:
        result = result[:MAX_OUTPUT] + f"\n...（已截断，共 {len(result)} 字符）"
    return result

