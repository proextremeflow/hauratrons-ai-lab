"""Scripted test double that speaks the Ollama /api/tags and /api/chat protocol.

TEST DOUBLE - NOT AN AI PROVIDER. It returns fixed, pre-written JSON answers so the
end-to-end test can exercise the real platform (job engine, worker, approvals,
isolated runner, artifacts) without API keys. Results obtained with it say nothing
about the quality of any real model, and must never be reported as such.

The first implementation it returns contains a deliberate bug, so the run also
proves that a failing test in the isolated runner sends feedback back to the
implementation stage and that the corrected code then passes.

Run:  python -I scripted_ollama.py 127.0.0.1 11999
"""

from __future__ import annotations

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "scripted-test-double"

LIB_BUGGY = '''"""Text statistics."""
import re
from collections import Counter

WORD = re.compile(r"[A-Za-z']+")


def words(text: str) -> list[str]:
    return WORD.findall(text)  # BUG: not lower-cased


def summary(text: str, top: int = 3) -> dict:
    w = words(text)
    return {"words": len(w), "unique": len(set(w)), "top": Counter(w).most_common(top)}
'''

LIB_FIXED = LIB_BUGGY.replace("return WORD.findall(text)  # BUG: not lower-cased", "return [m.lower() for m in WORD.findall(text)]")

TESTS = '''from textstats import summary, words


def test_words_are_lower_case():
    assert words("The cat THE") == ["the", "cat", "the"]


def test_summary_counts():
    s = summary("a b a c a b", top=2)
    assert s["words"] == 6
    assert s["unique"] == 3
    assert s["top"] == [("a", 3), ("b", 2)]


def test_empty_text():
    assert summary("") == {"words": 0, "unique": 0, "top": []}
'''

ANSWERS = {
    "requirements": {
        "summary": "A small Python library that reports word statistics for a text.",
        "target_users": ["Developers who need quick text statistics"],
        "functional_requirements": [
            {"id": "FR1", "text": "Split text into case-insensitive words", "priority": "must"},
            {"id": "FR2", "text": "Report word count, unique word count and the most frequent words", "priority": "must"},
        ],
        "non_functional_requirements": ["Standard library only"],
        "acceptance_criteria": ["words('The THE') returns ['the', 'the']", "summary('') returns zero counts"],
        "out_of_scope": ["Natural-language tokenisation"],
        "open_questions": ["Should numbers count as words?"],
    },
    "market_analysis": {
        "market_summary": "Utility code; no commercial market assumed.",
        "differentiation": ["Zero dependencies"],
        "risks": ["Low value on its own"],
        "assumptions_to_verify": ["That no existing helper in the project already does this"],
    },
    "creative_direction": {
        "concept": "No visual interface; plain, documented functions.",
        "tone": "Plain",
        "asset_requests": [],
    },
    "architecture": {
        "overview": "One package textstats with two functions and a pytest suite.",
        "components": [{"name": "textstats", "responsibility": "Word splitting and statistics"}],
        "implementation_tasks": [
            {"id": "T1", "title": "Implement textstats", "description": "words() and summary() with tests",
             "acceptance_criteria": ["All tests pass"]},
        ],
    },
    "review": {"verdict": "approve", "summary": "Small, readable, tested.", "issues": []},
}


def answer_for(prompt: str) -> dict:
    if "Write the requirements for this product" in prompt:
        return ANSWERS["requirements"]
    if "Give a market view" in prompt:
        return ANSWERS["market_analysis"]
    if "Define the creative direction" in prompt:
        return ANSWERS["creative_direction"]
    if "Design the architecture" in prompt:
        return ANSWERS["architecture"]
    if "Review the code before it is executed" in prompt:
        return ANSWERS["review"]
    if "Implement the task with tests" in prompt:
        fixed = "Fix these problems found in your previous version" in prompt
        return {"summary": "textstats module with tests" + (" (case bug fixed)" if fixed else ""),
                "files": [{"path": "textstats/__init__.py", "content": LIB_FIXED if fixed else LIB_BUGGY},
                          {"path": "tests/test_textstats.py", "content": TESTS}]}
    return {"error": "the scripted test double has no answer for this prompt"}


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: dict, code: int = 200) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/tags":
            self._send({"models": [{"name": MODEL}]})
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/chat":
            self._send({"error": "not found"}, 404)
            return
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        prompt = "\n".join(m.get("content", "") for m in req.get("messages", []))
        content = json.dumps(answer_for(prompt))
        self._send({"model": MODEL, "message": {"role": "assistant", "content": content}, "done": True,
                    "done_reason": "stop", "prompt_eval_count": len(prompt) // 4, "eval_count": len(content) // 4})

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("scripted-test-double: " + fmt % args + "\n")


if __name__ == "__main__":
    host, port = sys.argv[1], int(sys.argv[2])
    ThreadingHTTPServer((host, port), Handler).serve_forever()
