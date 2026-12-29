"""A free local model through Ollama (https://ollama.com) for fields the rules don't recognise.

The model only ever picks a key from your profile, or an option index. It never writes
answers of its own, and it is never asked about questions that are yours alone.
Everything stays on your computer: Ollama runs locally.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

DEFAULT_URL = "http://localhost:11434"
DEFAULT_MODEL = "llama3.2:3b"

MAP_SYSTEM = (
    "You map fields of a job application form to keys of a candidate profile. "
    'Reply with JSON only: {"key": "<one key from the list>"} or {"key": "none"}. '
    "Answer none for opinion or essay questions, legal, demographic, work authorization, "
    "sponsorship, salary, consent or signature questions, and for anything that is not clearly one of the keys."
)

OPTION_SYSTEM = (
    "You pick the dropdown option that means the same as a given value. "
    'Reply with JSON only: {"index": <number>} or {"index": -1} if none fits.'
)


class OllamaMapper:
    def __init__(self, url: str = DEFAULT_URL, model: str = DEFAULT_MODEL, timeout: float = 90):
        self.url = url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._cache: dict[str, object] = {}
        self.failures = 0  # in a row

    # -- plumbing
    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            self.url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        # Ollama is local; don't route it through any proxy settings.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def installed_models(self) -> list[str] | None:
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(self.url + "/api/tags", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8"))
            return [m.get("name", "") for m in data.get("models", [])]
        except (urllib.error.URLError, OSError, ValueError):
            return None

    def available(self) -> bool:
        self.failures = 0
        models = self.installed_models()
        if not models:
            return False
        want = self.model if ":" in self.model else self.model + ":latest"
        return any(m == want or m == self.model for m in models)

    def _chat_json(self, system: str, user: str) -> dict:
        if self.failures >= 3:
            raise TimeoutError("the model stopped answering; rules only for now")
        self.failures += 1
        data = self._post("/api/chat", {
            "model": self.model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        self.failures = 0
        content = (data.get("message") or {}).get("content") or "{}"
        try:
            out = json.loads(content)
        except ValueError:
            return {}
        return out if isinstance(out, dict) else {}

    # -- the two questions we ask
    def map_field(self, f: dict, keys: dict[str, str]) -> str | None:
        options = [o.get("text", "") for o in (f.get("options") or [])][:20]
        desc = (
            f"Field label: {f.get('label') or f.get('groupLabel') or f.get('aria') or ''}\n"
            f"Field name/id: {f.get('name') or ''} {f.get('idAttr') or ''}\n"
            f"Placeholder: {f.get('placeholder') or ''}\n"
            f"Type: {f.get('kind')} {f.get('type') or ''}\n"
            f"Section heading: {f.get('section') or ''}\n"
            + (f"Options: {options}\n" if options else "")
        )
        cache_key = "map|" + desc
        if cache_key in self._cache:
            return self._cache[cache_key]  # type: ignore[return-value]
        listing = "\n".join(f"- {k}: {v}" for k, v in keys.items())
        try:
            out = self._chat_json(MAP_SYSTEM, f"{desc}\nKeys:\n{listing}")
        except (urllib.error.URLError, OSError, ValueError, TimeoutError):
            return None
        key = str(out.get("key", "none")).strip()
        result = key if key in keys else None
        self._cache[cache_key] = result
        return result

    def pick_option(self, question: str, wanted: str, options: list[str]) -> int | None:
        if not options:
            return None
        listing = "\n".join(f"{i}: {o}" for i, o in enumerate(options[:200]))
        cache_key = f"opt|{question}|{wanted}|{listing}"
        if cache_key in self._cache:
            return self._cache[cache_key]  # type: ignore[return-value]
        try:
            out = self._chat_json(OPTION_SYSTEM, f"Question: {question}\nValue: {wanted}\nOptions:\n{listing}")
        except (urllib.error.URLError, OSError, ValueError, TimeoutError):
            return None
        try:
            idx = int(out.get("index", -1))
        except (TypeError, ValueError):
            idx = -1
        result = idx if 0 <= idx < min(len(options), 200) else None
        self._cache[cache_key] = result
        return result
