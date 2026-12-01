import json
import re
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from context import STATE_DIR   # 第 4 课定义的状态目录，在工作区之外，Agent 不能直接改
from tools import tool

TASKS_FILE = STATE_DIR / "tasks.json"
MIN_INTERVAL = timedelta(minutes=5)
MAX_TASKS = 20
PREAUTHORIZABLE = {"fetch_url", "write_file"}  # run_shell 不能预授权
HEARTBEAT_OK = "HEARTBEAT_OK"

CURRENT = {"chat_id": None}   # 当前正在对话的聊天，由 bot.py 设置


def next_run(spec, after):
    """支持两种写法：every 30m / every 2h / daily 09:00"""
    spec = spec.strip().lower()
    m = re.fullmatch(r"every\s+(\d+)\s*([mh])", spec)
    if m:
        n = int(m[1])
        delta = timedelta(minutes=n) if m[2] == "m" else timedelta(hours=n)
        if delta < MIN_INTERVAL:
            raise ValueError(f"间隔不能小于 {MIN_INTERVAL}")
        return after + delta
    m = re.fullmatch(r"daily\s+(\d{1,2}):(\d{2})", spec)
    if m:
        h, mi = int(m[1]), int(m[2])
        if h > 23 or mi > 59:
            raise ValueError("时间不合法")
        t = after.replace(hour=h, minute=mi, second=0, microsecond=0)
        return t if t > after else t + timedelta(days=1)
    raise ValueError(f"看不懂的时间规则：{spec!r}，支持 every 30m / every 2h / daily 09:00")

class Scheduler:
    def __init__(self, path=TASKS_FILE, now=datetime.now):
        self.path = Path(path)
        self.now = now
        self.tasks = json.loads(self.path.read_text("utf-8")) if self.path.exists() else []

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.tasks, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)          # 原子替换：写一半崩溃也不会留下坏文件

    def add(self, spec, prompt, chat_id, allow=(), kind="task"):
        if len(self.tasks) >= MAX_TASKS:
            raise ValueError(f"最多 {MAX_TASKS} 个任务")
        bad = set(allow) - PREAUTHORIZABLE
        if bad:
            raise ValueError(f"这些工具不能预授权：{', '.join(sorted(bad))}")
        task = {"id": uuid.uuid4().hex[:6], "spec": spec, "prompt": prompt,
                "chat_id": chat_id, "allow": sorted(allow), "kind": kind,
                "next_run": next_run(spec, self.now()).isoformat(timespec="seconds")}
        self.tasks.append(task)
        self._save()
        return task

    def remove(self, task_id, chat_id=None):
        before = len(self.tasks)
        self.tasks = [t for t in self.tasks
                      if not (t["id"] == task_id and (chat_id is None or t["chat_id"] == chat_id))]
        self._save()
        return len(self.tasks) < before

    def due(self):
        now = self.now()
        return [t for t in self.tasks if datetime.fromisoformat(t["next_run"]) <= now]

    def mark_started(self, task):
        # 从"现在"算下一次，而不是从原定时间算：停机期间错过的不补跑
        task["next_run"] = next_run(task["spec"], self.now()).isoformat(timespec="seconds")
        self._save()


SCHED = None


def get_scheduler():
    global SCHED
    if SCHED is None:
        SCHED = Scheduler()
    return SCHED

def make_task_ask(task):
    """无人值守：只放行创建任务时预授权过的工具"""
    allowed = set(task.get("allow", []))

    def ask(name, args):
        if name in allowed:
            return "y", ""
        return "n", "这是无人值守的定时任务，该操作没有被预授权"
    return ask

HEARTBEAT_PROMPT = (f"这是一次例行检查。按下面的要求检查；如果没有任何需要告诉用户的内容，"
                    f"只回复 {HEARTBEAT_OK}，不要回复其他任何文字。\n要求：")


def task_input(task):
    head = f"[定时任务 {task['id']}，无人值守，需要确认的操作会被拒绝]\n"
    if task["kind"] == "heartbeat":
        return head + HEARTBEAT_PROMPT + task["prompt"]
    return head + task["prompt"]