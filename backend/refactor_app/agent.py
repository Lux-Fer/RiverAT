import os, sys, json
import skills
from tools import tools
from permissions import PermissionManager
from tools.tools import execute
from context import truncate_tool_result, clear_old_tool_result, compact, save_session, load_session



SOFT_LIMIT = 16000
HARD_LIMIT = 24000

SYSTEM = (
    "你是我的测试交付助手，你叫RiverAT。"
    "需要时调用工具，完成任务后直接用文字总结，不要再调用工具。"
)
MODEL = "deepseek-flash"
MAX_STEPS = 20
BASE_SYSTEM = (
    "你是一个能使用工具的助手，在用户的工作区内完成任务。"
    "必要时调用工具，完成后用简洁的语言汇报结果。"
)

class Session:

    def __init__(self, name, ask=None, persist=True):
        self.name = name
        self.persist = persist
        saved = load_session(name) if persist else None
        self.messages = saved or [{"role": "system", "content": ""}]
        self.messages[0] = {"role": "system", "content": build_system()}
        self.perms = PermissionManager(ask=ask)
        self.prompt_tokens = 0
    
    def save(self):
        if self.persist:
            save_session(self.name, self.messages)

def make_client():
    from openai import OpenAI
    return OpenAI(
        api_key=os.getenv("API_KEY"),
        base_url=os.getenv("BASE_URL")
    )

def handle_call(call, perms):
    name = call.function.name
    try:
        args = json.loads(call.function.arguments or "{}")
    except json.JSONDecodeError:
        return "Error: 参数不是合法的 JSON"
    decision = perms.check(name, args)
    if not decision.allowed:
        return f"[权限拒绝] {decision.reason}"
    return execute(name, args)

def build_system():
    return BASE_SYSTEM + skills.project_notes() + skills.skills_section()

def run(session, user_input, client, model=MODEL, log=print):
    messages = session.messages
    messages.append({"role": "user", "content": user_input})

    for _ in range(MAX_STEPS):
        if session.prompt_tokens > HARD_LIMIT:
            messages[:] = compact(client, model, messages)
        elif session.prompt_tokens > SOFT_LIMIT:
            clear_old_tool_result(messages)

        response = client.chat.completions.create(model=model, messages=messages, tools=tools.get_schemas())
        session.prompt_tokens = response.usage.prompt_tokens if response.usage else 0
        
        msg = response.choices[0].message
        messages.append(msg.model_dump(exclude_none=True))

        if not msg.tool_calls:
            return msg.content or ""
        
        for call in msg.tool_calls:
            log(f"🔧 {call.function.name}({call.function.arguments[:80]})")
            result = handle_call(call, session.perms)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": truncate_tool_result(result)})
    
    return "(达到最大步数，已停止)"

def main():
    client = make_client()
    session = Session("default")
    while True:
        q = input("你> ").strip()
        if q in ("exit", "quit"):
            break
        print("\n" + run(session, q, client) + "\n")
        session.save()

if __name__ == "__main__":
    main()