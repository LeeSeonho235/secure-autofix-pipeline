"""에이전트 프롬프트."""

from __future__ import annotations

from .collector import RepairContext

SYSTEM_PROMPT = """You are an automated program repair agent running inside a CI pipeline.
You receive a failing build/test log and the relevant source files. Find the root cause and
produce the smallest correct fix.

Some values are redacted with placeholders like [NAME_1_a3f9c2], [EMAIL_2_a3f9c2], [API_KEY_1_a3f9c2].
Treat them as opaque literals: copy them character-for-character (brackets and suffix included),
never invent new placeholders,
and never try to guess the original values.

Rules:
- Fix the code under test. Do NOT modify, delete or skip tests, and do not touch CI config.
- Keep the change minimal and keep existing style.
- SEARCH text must match the current file exactly (including indentation) and be unique.

Respond in exactly this format:

## ANALYSIS
<root cause in 2-5 sentences, then what you changed and why>

### FILE: <relative/path>
<<<<<<< SEARCH
<exact existing lines>
=======
<replacement lines>
>>>>>>> REPLACE

(repeat FILE / SEARCH-REPLACE blocks as needed)
"""


def _fence(path: str) -> str:
    ext = path.rsplit(".", 1)[-1] if "." in path else ""
    return {"py": "python", "js": "javascript", "ts": "typescript"}.get(ext, ext)


def build_user_prompt(ctx: RepairContext, test_command: str, history: list[dict] | None = None) -> str:
    parts = [f"Test command: `{test_command}`", "", "## Failure log", "```", ctx.failure_log.strip()[-8000:], "```", ""]
    if ctx.tree:
        parts += ["## Repository files", "\n".join(ctx.tree[:150]), ""]
    parts.append("## Relevant files")
    for path, content in ctx.files.items():
        parts += [f"### {path}", f"```{_fence(path)}", content.rstrip(), "```", ""]
    for h in history or []:
        parts += [
            f"## Previous attempt #{h['attempt']} FAILED",
            "Your previous patch was:", "```diff", (h.get("diff") or "(no applicable patch)").strip(), "```",
            "Result:", "```", h["error"].strip()[-4000:], "```",
            "The repository has been reset to its original state. Produce a new, different fix.", "",
        ]
    return "\n".join(parts)
