"""Run against the built static site on localhost, with all API responses intercepted."""

from playwright.sync_api import sync_playwright
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
from threading import Thread
from pathlib import Path

now = int(time.time())
host = dict(
    sessions=[
        dict(
            id="7",
            key="7-10",
            user="root",
            tty="pts/1",
            ip="192.0.2.1",
            start="2026-12-25 08:10",
            state="active",
        )
    ],
    account=dict(exists=True, lease={}, groups="ai-readonly"),
    health=dict(ssh="active", journal="运行中", storage="正常"),
    policy=dict(record=False, mb=1024, days=30, reserve=128),
    database=dict(version="3", bytes=1024),
    bytes=80000,
    free=90000000,
    records=[
        dict(rec="test", sid="7", user="root", active=True, start=now, duration=3000)
    ],
    trends=[
        dict(hour=now // 3600 - i, type=kind, count=(i * 13) % k + 1)
        for i in range(24)
        for kind, k in [("success", 7), ("failed", 17)]
    ],
)


def route(r):
    name = r.request.url.split("?")[0].split("/")[-1]
    r.fulfill(
        json={
            "me": {"user": "fixture", "admins": ["fixture"]},
            "overview": host,
            "operations": [],
            "history": [],
            "frames": [],
        }.get(name, {})
    )


Path(".play").mkdir(exist_ok=True)
with (
    ThreadingHTTPServer(
        ("127.0.0.1", 0),
        partial(SimpleHTTPRequestHandler, directory="qzym-ssh-frontend/dist"),
    ) as srv,
    sync_playwright() as p,
):
    Thread(target=srv.serve_forever, daemon=True).start()
    browser = p.chromium.launch(channel="chrome", headless=True)
    for width in (1366, 390):
        page = browser.new_page(viewport={"width": width, "height": 880})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/api/**", route)
        page.goto(f"http://127.0.0.1:{srv.server_port}/", wait_until="networkidle")
        page.get_by_text("配置授权", exact=False).first.wait_for(timeout=6000)
        page.screenshot(path=".play/ui-" + str(width) + ".png", full_page=True)
        for label in (
            "在线会话",
            "临时授权",
            "终端录像",
            "审计记录",
            "操作日志",
            "系统设置",
        ):
            if width < 780:
                page.locator(".mobile").click()
            page.locator("nav button").filter(has_text=label).click()
            page.locator("h1").filter(has_text=label).wait_for(timeout=3000)
            if label == "在线会话":
                page.get_by_text("详情", exact=True).first.click()
                page.get_by_text("会话详情").wait_for()
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)
            if label == "终端录像":
                page.get_by_text("实时旁观", exact=True).first.click()
                page.locator(".xterm").wait_for(timeout=5000)
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)
            assert page.evaluate("document.documentElement.scrollWidth") <= width, label
        assert not errors, errors
        print("UI OK", width)
        page.close()
    browser.close()
    srv.shutdown()
