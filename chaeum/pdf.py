"""인쇄 화면을 PDF 로 만든다. 화면과 종이가 똑같도록 컴퓨터에 있는 Edge(또는 Chrome)로 찍는다."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

BROWSERS = ("Microsoft/Edge/Application/msedge.exe", "Google/Chrome/Application/chrome.exe")
FAILED = "PDF를 만들지 못했습니다. 다시 시도하거나 인쇄 화면에서 'PDF로 저장'을 골라 주세요."


class PdfError(Exception):
    """사용자에게 그대로 보여줄 수 있는 오류."""


def _browser() -> str | None:
    roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData")]
    found = next((str(Path(r) / b) for b in BROWSERS for r in roots if r and (Path(r) / b).is_file()), None)
    return found or next(filter(None, map(shutil.which, ("msedge", "google-chrome", "chromium", "chrome"))), None)


def render(url: str) -> bytes:
    browser = _browser()
    if not browser:
        raise PdfError("PDF를 만들 Edge나 Chrome을 찾지 못했습니다. 인쇄 화면에서 'PDF로 저장'을 골라 주세요.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        out = Path(tmp) / "out.pdf"
        try:
            subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
                            f"--user-data-dir={Path(tmp) / 'profile'}", "--no-pdf-header-footer",
                            "--virtual-time-budget=10000", f"--print-to-pdf={out}", url],
                           timeout=60, capture_output=True, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PdfError(FAILED) from exc
        if not out.is_file():
            raise PdfError(FAILED)
        return out.read_bytes()
