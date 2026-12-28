"""채움 실행: python run.py [포트] [--open]

--open 을 붙이면 서버가 준비된 뒤 브라우저를 연다.
"""
import socket
import sys
import threading
import time
import webbrowser

import httpx
import uvicorn

from chaeum import llm


def running(url: str) -> bool:
    """이 주소에서 이미 채움이 돌고 있는가."""
    try:
        # localhost 는 윈도우에서 IPv6 부터 시도해 2초쯤 늦으므로 주소를 바로 쓴다.
        return "채움" in httpx.get(url.replace("localhost", "127.0.0.1"), timeout=3, trust_env=False).text
    except httpx.HTTPError:
        return False


def port_taken(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def open_when_ready(url: str) -> None:
    for _ in range(120):
        if running(url):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def wake_ai() -> None:
    try:
        llm.wake()
    except llm.LLMError as exc:
        print(exc)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--open"]
    port = int(args[0]) if args else 8020
    url, want_open = f"http://localhost:{port}", "--open" in sys.argv
    if port_taken(port):
        if not running(url):
            sys.exit(f"{port}번 포트를 다른 프로그램이 쓰고 있습니다. python run.py {port + 1} 처럼 다른 번호로 실행해 주세요.")
        print(f"채움이 이미 켜져 있습니다: {url}")
        if want_open:
            webbrowser.open(url)
        sys.exit()
    print(f"채움 주소: {url}\n이 창을 닫으면 채움이 꺼집니다.")
    if want_open:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    threading.Thread(target=wake_ai, daemon=True).start()
    uvicorn.run("chaeum.main:app", host="127.0.0.1", port=port, log_level="warning")
