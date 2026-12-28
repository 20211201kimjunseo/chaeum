"""환경 설정. 값은 프로젝트 폴더의 .env 에서 읽는다."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

WEB_DIR = ROOT / "web"
DATA_DIR = Path(os.getenv("CHAEUM_DATA_DIR") or ROOT / "data")

# ollama: 이 PC 에서 실행 / openai: OpenRouter 등 OpenAI 호환 API
PROVIDER = os.getenv("CHAEUM_PROVIDER", "ollama").strip().lower()
OLLAMA_URL = os.getenv("CHAEUM_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
# 앞의 것이 기본값. 두 번째 모델을 정하면 화면에서 바꿀 수 있다.
# 7.8B 모델은 틀린 정답을 내고 스스로 걸러내지도 못해 기본 선택지에 두지 않는다.
OLLAMA_MODELS = [m for m in (
    {"id": os.getenv("CHAEUM_OLLAMA_MODEL", "gemma4:26b-a4b-it-bf16").strip(), "label": "꼼꼼하게"},
    {"id": os.getenv("CHAEUM_OLLAMA_FAST_MODEL", "").strip(), "label": "빠르게"},
) if m["id"]]
OLLAMA_NUM_CTX = int(os.getenv("CHAEUM_OLLAMA_NUM_CTX", "8192"))
API_BASE = os.getenv("CHAEUM_API_BASE", "https://openrouter.ai/api/v1").rstrip("/")
API_KEY = os.getenv("CHAEUM_API_KEY", "").strip()
API_MODEL = os.getenv("CHAEUM_API_MODEL", "").strip()

# 컴퓨터 시험. 학생이 같은 네트워크에서 들어오므로 모든 주소에서 받는다. 교사 화면은 이 컴퓨터에서만 열린다.
EXAM_HOST = os.getenv("CHAEUM_EXAM_HOST", "0.0.0.0").strip()
EXAM_PORT = int(os.getenv("CHAEUM_EXAM_PORT", "8030"))

MAX_FILE_MB = 50
