"""언어모델 호출. 응답은 항상 JSON 스키마에 맞춰 받는다."""
import json
import threading
import time
from urllib.parse import urlsplit

import httpx

from . import config

_picked = ""
_lock = threading.Lock()  # 로컬 GPU 하나를 여러 요청이 나눠 쓰지 않게 한다.


class LLMError(Exception):
    """사용자에게 그대로 보여줄 수 있는 모델 오류."""


def _choice_file():
    return config.DATA_DIR / "model.txt"


def model() -> str:
    """지금 쓰는 모델 이름."""
    global _picked
    if config.PROVIDER != "ollama":
        return config.API_MODEL
    ids = [m["id"] for m in config.OLLAMA_MODELS]
    if not _picked and _choice_file().exists():
        _picked = _choice_file().read_text(encoding="utf-8").strip()
    return _picked if _picked in ids else ids[0]


def pick_model(name: str) -> None:
    global _picked
    if config.PROVIDER != "ollama" or name not in [m["id"] for m in config.OLLAMA_MODELS]:
        raise LLMError("고를 수 없는 모델입니다.")
    _picked = name
    _choice_file().write_text(name, encoding="utf-8")


def _parse(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    value = json.loads(text[start:end + 1])
    if not isinstance(value, dict):
        raise ValueError("JSON 객체가 아님")
    return value


def _ollama(messages: list[dict], schema: dict, temperature: float, attempt: int = 0) -> str:
    res = httpx.post(f"{config.OLLAMA_URL}/api/chat", timeout=300, json={
        "model": model(), "messages": messages, "stream": False, "think": False, "format": schema,
        "keep_alive": "15m",
        "options": {"temperature": temperature, "repeat_penalty": 1 + 0.1 * attempt, "num_ctx": config.OLLAMA_NUM_CTX, "num_predict": 3000}})
    res.raise_for_status()
    return res.json()["message"]["content"]


def _portable(schema):
    """글자 수 제한은 받지 않는 외부 모델이 있어 뺀다."""
    if isinstance(schema, dict):
        return {k: _portable(v) for k, v in schema.items() if k != "minLength"}
    return [_portable(v) for v in schema] if isinstance(schema, list) else schema


def _openai(messages: list[dict], schema: dict, temperature: float, _attempt: int = 0) -> str:
    res = httpx.post(f"{config.API_BASE}/chat/completions", timeout=180,
                     headers={"Authorization": f"Bearer {config.API_KEY}"},
                     json={"model": config.API_MODEL, "messages": messages, "temperature": temperature,
                           "response_format": {"type": "json_schema", "json_schema": {
                               "name": "result", "strict": True, "schema": _portable(schema)}}})
    res.raise_for_status()
    return res.json()["choices"][0]["message"]["content"] or ""


def chat_json(system: str, user: str, schema: dict, temperature: float = 0.4) -> dict:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    call = _ollama if config.PROVIDER == "ollama" else _openai
    for attempt in range(3):
        try:
            with _lock:
                # 같은 글자를 되풀이하다 끊긴 답은 조건이 같으면 또 끊긴다. 다시 할 때는 조금 다르게 뽑는다.
                text = call(messages, schema, min(1.0, temperature + 0.3 * attempt), attempt)
            return _parse(text)
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in (401, 403):
                raise LLMError("API 키가 올바르지 않습니다. .env 의 CHAEUM_API_KEY 를 확인해 주세요.") from exc
            if code == 402:
                raise LLMError("API 크레딧이 부족합니다.") from exc
            if code == 404:
                raise LLMError(f"모델을 찾을 수 없습니다: {model()}") from exc
            if attempt == 2:
                raise LLMError("API 사용량 제한에 걸렸습니다. 잠시 뒤 다시 시도해 주세요." if code == 429
                               else f"모델 서버가 오류를 돌려주었습니다({code}).") from exc
            if "repeat limit" not in exc.response.text:
                time.sleep(3 * (attempt + 1))
        except httpx.HTTPError as exc:
            if attempt == 2:
                raise LLMError("모델 서버에 연결할 수 없습니다. 실행 중인지 확인해 주세요.") from exc
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            if attempt == 2:
                raise LLMError("모델이 형식에 맞지 않는 답을 돌려주었습니다. 다시 시도해 주세요.") from exc
    raise LLMError("모델 호출에 실패했습니다.")


def status() -> dict:
    out = {"provider": config.PROVIDER, "model": model(), "ready": False, "message": "", "models": [],
           "host": "" if config.PROVIDER == "ollama" else urlsplit(config.API_BASE).hostname or ""}
    if config.PROVIDER == "ollama":
        try:
            res = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=3)
            res.raise_for_status()
            names = [m["name"] for m in res.json().get("models", [])]
            out["models"] = [m for m in config.OLLAMA_MODELS if m["id"] in names]
            out["ready"] = out["model"] in names
            out["message"] = "" if out["ready"] else "모델이 설치되어 있지 않습니다."
        except (httpx.HTTPError, ValueError, KeyError):
            out["message"] = "Ollama가 실행 중이 아닙니다."
    else:
        out["ready"] = bool(config.API_KEY and config.API_MODEL)
        out["message"] = "" if out["ready"] else ".env 에 API 키와 모델 이름이 필요합니다."
    return out
