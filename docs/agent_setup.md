# Agent package: API key and setup

Your agent package calls Gemini through LangChain. This page gets you from zero to a first answer, step by step.

**Two separate quotas.** `agy` (the coding agent) uses your Antigravity plan. Your agent package uses a **Gemini API key**. They don't share a quota.

## 1. Get a free API key

1. Open <https://aistudio.google.com/apikey> and sign in with a Google account (Google's terms: 18 or older).
2. Click **Create API key**. New to Google Cloud? AI Studio makes a project for you. Already use Google Cloud? It makes none: import a project that has **no billing account** (it may ask you to verify the project first).
3. Copy the key. It's a secret: anyone who has it can spend your quota.

Don't add a billing account to that project. With no billing, the key is on the **free tier** and can never cost you money.

## 2. Put the key in your shell, not in the repo

The code reads the key from the environment variable `GOOGLE_API_KEY`.

1. Make a file **outside the repo**, in an editor. Don't use `echo`: the key would stay in your shell history.

   ```bash
   nano ~/.gemini_key        # one line: export GOOGLE_API_KEY="your-key"
   chmod 600 ~/.gemini_key
   ```

2. Load it in each terminal that runs the agent:

   ```bash
   source ~/.gemini_key
   ```

3. Check it: `[ -n "$GOOGLE_API_KEY" ] && echo set` prints `set`.

**Never** write the key in a `.py` file, a test, a doc, `config/`, a prompt to `agy`, or your report. Read it only with `os.environ`. gitleaks runs on every commit, but it checks only what you `git add`, and only key formats it knows. Don't count on it.

**If the key leaks** (a commit, a screenshot, a chat): delete it in AI Studio and make a new one. Removing it from git later isn't enough: it stays in the history.

## 3. Install the two packages

In `pyproject.toml`, on your agent package's branch:

```toml
dependencies = ["langchain==1.5.2", "langchain-google-genai==4.5.2"]
```

Then, in the venv:

```bash
pip install -e ".[dev]"
```

## 4. First call

```bash
source ~/.gemini_key
python - <<'EOF'
from langchain.chat_models import init_chat_model
model = init_chat_model("google_genai:gemini-3.5-flash-lite", timeout=15, max_retries=3)
print(model.invoke("Say hi in 3 words.").text)
EOF
```

A short answer means the key works. Read answers with `.text` (the agent's last message too): for this model `.content` is a list of blocks, not a string.

`timeout` and `max_retries` matter: with no `timeout`, one stuck call hangs your route forever. `max_retries` counts tries (default 6). With the values above, a dead connection fails after about 47 s (3 tries x 15 s, plus the waits between tries).

## 5. Free-tier limits: be careful

- The free tier limits **requests per minute**, **input tokens per minute** and **requests per day**, for each model. They count per project: a second key in the same project adds nothing. Your numbers are in AI Studio, under your project's rate limits. Read them before you start.
- Over the limit you get **`429 RESOURCE_EXHAUSTED`**. It isn't a bug in your code. Wait a minute and try again; when the daily limit is gone, it comes back at midnight Pacific time (about 10:00 in Israel).
- **One agent run is many requests:** one per model call. Each round of tool calls costs one, and the final answer one more: 5 rounds use 6.
- So: **develop on the fake model** (L5; see section 6), which costs nothing, and call the real model only to check and to demo. Don't put the real model in `pytest`. Don't run it in a loop.
- Use `gemini-3.5-flash-lite` only. Some larger models (for example `gemini-3.1-pro-preview`) have no free tier at all.
- Give the agent a tool-call limit (L5 middleware), so a confused run stops by itself.
- Your code must handle a failed call: no key, no network or a 429 gives a clear `503` from your route, not a crash. Build the model inside the route, in the same `try` as the call: with no key, `init_chat_model` itself raises. Catch `Exception` there (network errors come from `httpx`, not LangChain).

## 6. Test with a fake model

LangChain's own fake chat models fail inside `create_agent` (`bind_tools` raises `NotImplementedError`). Use the L5 fake: a subclass whose `bind_tools` returns itself. It plays your script, one message per model call. For example, `tests/plugins/<name>/test_agent.py`:

```python
from langchain.agents import create_agent
from langchain.messages import AIMessage
from langchain.tools import tool
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel


class FakeModel(FakeMessagesListChatModel):
    """Plays a scripted list of answers, one per model call. No key, no network."""

    def bind_tools(self, tools, **kwargs):
        return self


@tool
def room_size(room_id: str) -> int:
    """How many people fit in a room."""
    return 30


def test_agent_calls_room_size():
    script = [
        AIMessage("", tool_calls=[{"name": "room_size", "args": {"room_id": "A210"}, "id": "c1"}]),
        AIMessage("A210 holds 30."),
    ]
    agent = create_agent(FakeModel(responses=script), [room_size])

    out = agent.invoke({"messages": [{"role": "user", "content": "How big is A210?"}]})

    tool_msgs = [m for m in out["messages"] if m.type == "tool"]
    assert [(m.name, m.content) for m in tool_msgs] == [("room_size", "30")]
    assert out["messages"][-1].text == "A210 holds 30."
```

## 7. Vertex AI (optional)

You don't need it. Use it only if the free tier isn't enough and you have Google Cloud credits that cover it. The $300 free-trial credit doesn't, if you signed up on or after 16 Nov 2026. The project needs billing, the Agent Platform (Vertex AI) API turned on, and the `gcloud` CLI. The code stays the same; only the environment changes:

```bash
gcloud auth application-default login
export GOOGLE_GENAI_USE_VERTEXAI=true
export GOOGLE_CLOUD_PROJECT=<your-project-id>
export GOOGLE_CLOUD_LOCATION=global
unset GOOGLE_API_KEY
```

Vertex is paid: every call bills the project's billing account. Your submitted code must still work with only `GOOGLE_API_KEY` set.

## Checklist

- [ ] `[ -n "$GOOGLE_API_KEY" ] && echo set` prints `set`; in the repo, `git grep -lF --untracked -e "$GOOGLE_API_KEY"` and `git log --all --oneline -S"$GOOGLE_API_KEY"` print nothing
- [ ] the first call (step 4) answers
- [ ] `unset GOOGLE_API_KEY; pytest` is still all green
- [ ] with no key, the app starts and your route answers `503`
