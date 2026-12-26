"""Run against the built static site on localhost, with all API responses intercepted."""

from playwright.sync_api import sync_playwright
import time
import json
import re
import subprocess
from urllib.parse import urlparse, parse_qs
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from functools import partial
from threading import Thread
from pathlib import Path

now = int(time.time())
access = json.loads(
    subprocess.check_output(
        [
            "node",
            "--input-type=module",
            "-e",
            """
import {DatabaseSync} from 'node:sqlite';
import {accounts} from './qzym-ssh-backend/src/accounts.js';
import {catalog} from './qzym-ssh-backend/src/roles.js';
const db=new DatabaseSync(':memory:');
db.exec('CREATE TABLE sessions(body TEXT)');
console.log(JSON.stringify({catalog,roles:accounts(db,new Set(['fixture'])).roles('fixture')}));
""",
        ]
    )
)
host = dict(
    sessionCount=1,
    onlineUsers=1,
    sessions=[
        dict(
            id="7",
            auditId="42",
            since=now - 300,
            key="7-10",
            user="root",
            tty="pts/1",
            ip="192.0.2.1",
            start="2026-12-25 08:10",
            state="active",
        ),
        dict(id="9", key="9-12", user="ai-003", tty="", auditId="91",
             since=now-300, start="2026-12-25 08:11", ip="192.0.2.2", state="active"),
    ],
    account=dict(
        items=[
            dict(
                id="a" * 32,
                username="dev-one",
                mode="on",
                start=now,
                until=now + 3600,
                note="版本联调",
            ),
            dict(
                id="b" * 32,
                username="ai-003",
                mode="on-admin",
                start=now,
                until=now + 5400,
                note="系统维护",
            ),
        ],
        next="ai-004",
    ),
    sshUsers=["root", "ai-readonly"],
    health=dict(ssh="active", journal="运行中", storage="正常"),
    policy=dict(record=False, mb=1024, days=30, reserve=128, overrides={}),
    database=dict(version="3", bytes=1024),
    bytes=80000,
    free=90000000,
    records=[
        dict(rec="test", sid="7", user="root", active=True, start=now, duration=3000)
    ],
    trends=[
        dict(
            hour=now // 3600 - i,
            type=kind,
            count=(i * 569) % k if kind == "failed" else int(i % 3 == 0),
        )
        for i in range(24)
        for kind, k in [("success", 7), ("failed", 2300)]
    ],
)


def route(r):
    name = r.request.url.split("?")[0].split("/")[-1]
    if name == "exportHistory":
        data = r.request.post_data_json
        assert data["user"] == "root" and data["ses"] == "42" and data["start"] == now - 300
        r.fulfill(body="测试导出", headers={"Content-Disposition": 'attachment; filename="audit-root.csv"'})
        return
    if name == "history":
        query = parse_qs(urlparse(r.request.url).query)
        if query.get("type") and query["type"] != ["failed"]:
            r.fulfill(json=[])
        elif query.get("ses") == ["42"]:
            assert query["user"] == ["root"]
            r.fulfill(json=[dict(id=1, ts=now, user="root", type="exec", detail="git status",
                                 audit=dict(tty="(none)", ses="42", cwd="/opt/app", pid="128"))])
        elif query.get("ai") == ["1"] or query.get("user") == ["ai-003"]:
            commands = ["git status", "ls -la /opt", "systemctl restart nginx.service",
                        "sudo …", "cat ./config.yml", "npm run …", "git diff", "bash -c …"]
            r.fulfill(json=[dict(id=220-i, ts=now-5*i, user="ai-003", type="exec", detail=cmd,
                                audit=dict(tty="(none)", ses="91", pid=str(220-i),
                                           ppid="217" if i == 2 else "213" if i < 7 else "12",
                                           success="no" if i == 4 else "yes", exit="-13" if i==4 else "0",
                                           cwd="/home/ai-003/project" if i < 7 else "/home/ai-003",
                                           euid="0" if i == 2 else "1002", auid="1002"))
                            for i,cmd in enumerate(commands)])
        else:
            r.fulfill(json=[dict(id=1,ts=now, user="tester", type="failed", detail="event-8")])
        return
    if name == "loginDisplay":
        if r.request.method == "POST":
            item = r.request.post_data_json
            assert item["username"] == "ai-readonly" and item["uid"] == 1002
            assert (item["mode"], item["text"]) in [
                ("text", "测试登录\n$(id)"), ("original", "")
            ]
            r.fulfill(json=dict(item, original="off"))
        else:
            username = parse_qs(urlparse(r.request.url).query)["username"][0]
            root = username == "root"
            r.fulfill(json=dict(username=username, uid=0 if root else 1002,
                                mode="original", original="panel" if root else "off", text=""))
        return
    if name == "hostAccounts":

        def account(user, uid, shell="/bin/bash", reason="", managed=False):
            return dict(
                username=user,
                uid=uid,
                shell=shell,
                home="/root" if uid == 0 else "/home/" + user,
                reason=reason,
                managed=managed,
                local=True,
                interactive="nologin" not in shell,
                password="locked" if user == "ops" else "set",
                expired=False,
            )

        r.fulfill(
            json=[
                account("root", 0, reason="根账号受保护"),
                account("ops", 1001, "/usr/bin/zsh"),
                account("dev-one", 1002, reason="请先回收临时授权", managed=True),
                account("staging", 1003),
                dict(account("former", 1004, ""), archived=True),
                account("daemon", 1, "/usr/sbin/nologin", "系统账号受保护"),
            ]
        )
        return
    if name == "reusable":
        r.fulfill(
            json=[
                dict(username="former", uid=uid, archived=True) for uid in (1004, 1014)
            ]
            + [
                dict(username="retired", uid=1005, archived=False),
                dict(username="removed", uid=1006, archived=True),
            ]
        )
        return
    if name == "purgeAccount":
        assert r.request.post_data_json == dict(
            username="former", uid=1004, archived=True, confirm="former", purge=True
        )
        r.fulfill(json=dict(ok=True))
        return
    if name == "removeAccount":
        assert r.request.post_data_json == dict(username="ops", uid=1001, confirm="ops")
        r.fulfill(json={"ok": True})
        return
    if name == "on":
        if "reuse" in r.request.post_data_json:
            payload = r.request.post_data_json
            assert "usernames" not in payload
            assert payload["reuse"] in [
                dict(username="former", uid=1004, archived=True),
                dict(username="removed", uid=1006, archived=True),
            ]
            r.fulfill(
                json=dict(
                    credentials=[
                        dict(
                            username=payload["reuse"]["username"], password="mock-three"
                        )
                    ]
                )
            )
            return
        assert r.request.post_data_json["usernames"] == ["dev-team", ""]
        r.fulfill(
            json={
                "credentials": [
                    dict(username="dev-team", password="mock-one"),
                    dict(username="ai-004", password="mock-two"),
                ]
            }
        )
        return
    if name == "role":
        assert r.request.post_data_json == {
            "id": "other",
            "role": "viewer",
            "revision": 1,
        }
        r.fulfill(json={"ok": True})
        return
    if name == "roles":
        if r.request.method == "POST":
            body = r.request.post_data_json
            assert body["name"] == "夜间巡检" and set(body["permissions"]) == {
                "frames",
                "export",
            }
            r.fulfill(
                json={
                    "id": "night",
                    "roles": [
                        *access["roles"],
                        dict(**body, id="night", count=0, revision=1),
                    ],
                }
            )
        else:
            r.fulfill(json=access)
        return
    if name == "export":
        data = r.request.post_data_json
        assert data["rec"] == "test" and data["zone"]
        fmt = data["format"]
        ext = "html" if fmt == "html" else "txt"
        r.fulfill(
            headers={
                "Content-Disposition": f'attachment; filename="ssh_demo_{fmt}.{ext}"'
            },
            body="fixture file",
        )
        return
    if name == "trends":
        q = parse_qs(urlparse(r.request.url).query)
        a, b, step, offset = [
            int(q[key][0]) for key in ("start", "end", "step", "offset")
        ]
        first = (a + offset) // step * step - offset
        r.fulfill(
            json=[
                dict(
                    bucket=t,
                    type=k,
                    count=(i * 569) % 2300 if k == "failed" else int(i % 3 == 0),
                )
                for i, t in enumerate(range(first, b, step))
                for k in ("success", "failed")
            ]
        )
        return
    r.fulfill(
        json={
            "me": {
                "user": "fixture",
                "role": "admin",
                "roleName": "管理员",
                "permissions": access["roles"][0]["permissions"],
                "logtoName": "测试用户",
                "nickname": "",
            },
            "members": [dict(id="fixture", role="admin", nickname="")],
            "directory": [dict(id="other", name="测试成员")],
            "nickname": r.request.post_data_json if name == "nickname" else {},
            "logout": {"ok": True},
            "overview": host,
            "operations": [
                dict(
                    ts=now,
                    actor="tester",
                    action="export",
                    detail="job-7",
                    result="成功",
                )
            ],
            "frames": [
                dict(
                    id=1,
                    pos=0,
                    output="first\r\n[+] up 0/2\r\n⠋ Container demo Waiting 1.0s\r\n\r\n⠙ Container worker Starting 1.1s\r\n[+] up 2/2\r\n✔ Container demo Healthy 1.2s\r\n✔ Container worker Started 1.3s\r\nremote: Counting objects: 12% (1/8)\rremote: Counting objects: 100% (8/8), done.\r\nsecond",
                    timing=">7+2000",
                )
            ]
            if "after=0" in r.request.url
            else [],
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
    browser = p.chromium.launch(
        channel="chrome",
        headless=True,
        ignore_default_args=["--hide-scrollbars"],
        args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    )
    for width in (1366, 390):
        page = browser.new_page(viewport={"width": width, "height": 880})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/api/**", route)
        page.goto(f"http://127.0.0.1:{srv.server_port}/", wait_until="networkidle")
        page.get_by_text("管理授权", exact=False).first.wait_for(timeout=6000)
        page.locator("canvas").first.wait_for(timeout=6000)
        page.wait_for_timeout(450)
        page.screenshot(path=".play/ui-" + str(width) + ".png", full_page=True)
        if width == 1366:

            def layout():
                return page.evaluate("""() => {
                    const root = document.documentElement, side = document.querySelector('aside')
                    return {
                        widths: ['main', 'nav', '.body', '.stats'].map(selector => {
                            const rect = document.querySelector(selector).getBoundingClientRect()
                            return [rect.left, rect.width]
                        }),
                        overflow: [root, side].map(el => el.scrollHeight > el.clientHeight)
                    }
                }""")

            page.set_viewport_size({"width": width, "height": 1400})
            tall = layout()
            assert tall["overflow"] == [False, False], tall
            for height in (480, 560, 620, 800, 1000, 1200):
                page.set_viewport_size({"width": width, "height": height})
                short = layout()
                if height <= 620:
                    assert short["overflow"] == [True, True], short
                assert tall["widths"] == short["widths"], (height, tall, short)
            page.set_viewport_size({"width": width, "height": 880})
        page.locator(".controls .el-select").first.click()
        page.get_by_role("option", name="近 7 天", exact=True).click(timeout=4000)
        page.locator(".controls .el-select").last.click()
        page.get_by_role("option", name="每 12 小时", exact=True).click(timeout=4000)
        page.get_by_text("· 每 12 小时 ·", exact=False).first.wait_for(timeout=4000)
        page.locator(".controls .el-select").first.click()
        page.get_by_role("option", name="自定义", exact=True).click(timeout=4000)
        page.get_by_label("开始时间").fill("2026-12-01T09:00")
        page.get_by_label("结束时间").fill("2026-12-03T09:00")
        page.get_by_text("12/01 09:00", exact=False).first.wait_for(timeout=4000)
        if width < 780:
            page.locator(".mobile").click()
        link = page.get_by_role("link", name="账号与安全")
        assert link.get_attribute("href") == "https://auth.qzym.top/account/security"
        assert link.get_attribute("target") == "_blank"
        assert page.get_by_text("切换用户", exact=True).count() == 0
        assert "fixture" not in page.locator("footer").inner_text()
        main_width = page.locator("main").evaluate("el => el.clientWidth")
        page.get_by_text("测试用户", exact=True).click()
        page.get_by_placeholder("留空使用 Logto 昵称").fill("管理员甲")
        assert page.locator("main").evaluate("el => el.clientWidth") == main_width
        page.get_by_text("保存昵称").click()
        page.wait_for_timeout(450)
        if width < 780:
            page.locator(".mobile").click()
        page.locator("footer").get_by_text("管理员甲").click(timeout=4000)
        page.get_by_text("恢复默认", exact=True).click()
        page.wait_for_timeout(450)
        assert "测试用户" in page.locator("footer").text_content()
        for label in (
            "在线会话",
            "临时授权",
            "主机账号",
            "终端录像",
            "审计记录",
            "操作日志",
            "系统设置",
            "用户管理",
            "角色权限",
        ):
            if width < 780:
                page.locator(".mobile").click()
            page.locator("nav button").filter(has_text=label).click()
            if label == "用户管理":
                page.get_by_text("测试成员").first.wait_for(timeout=3000)
                page.get_by_role("row").filter(has_text="测试成员").locator(
                    ".el-select"
                ).click()
                page.get_by_role("option", name="观察员", exact=True).click()
                page.get_by_role("button", name="确定", exact=True).click(timeout=4000)
                page.get_by_text("权限已更新", exact=True).wait_for(timeout=4000)
            else:
                page.locator("h1").filter(has_text=label).wait_for(timeout=3000)
            if label == "在线会话":
                page.get_by_role("button", name="操作记录").first.click()
                page.get_by_text("git status", exact=True).wait_for(timeout=4000)
                with page.expect_download(timeout=6000) as download:
                    page.get_by_role("button", name="导出全部匹配 CSV").click()
                assert download.value.suggested_filename == "audit-root.csv"
                if width < 780:
                    page.locator(".mobile").click()
                page.locator("nav button").filter(has_text="在线会话").click()
                page.get_by_role("button", name="过程回放", exact=True).click(timeout=4000)
                replay = page.locator(".replay")
                replay.get_by_text("git status", exact=True).wait_for(timeout=4000)
                assert replay.locator(".command").count() == 8
                assert replay.locator(".branch").count() == 7
                assert "bash -c" in replay.locator(".command").first.inner_text()
                page.locator(".el-message").first.wait_for(state="hidden", timeout=5000)
                page.screenshot(path=f".play/replay-{width}.png", full_page=True)
                replay.locator(".current").click()
                assert replay.locator(".detail").evaluate(
                    "el => el.getBoundingClientRect().bottom <= el.parentElement.getBoundingClientRect().bottom + 1"
                )
                replay.get_by_role("slider", name="回放进度").press("Home")
                assert replay.locator(".command").count() == 1
                replay.get_by_role("slider", name="回放进度").press("End")
                assert replay.locator(".command").count() == 8
                replay.get_by_role("button", name="root 执行 1").click()
                assert "nginx.service" in replay.locator(".current").inner_text()
                replay.locator(".current").click()
                assert "父进程 217" in replay.locator(".detail").inner_text()
                replay.get_by_role("button", name="重播").click()
                replay.get_by_role("button", name="暂停").click()
                assert replay.locator(".command").count() == 1
                replay.get_by_role("button", name="下一条").click()
                assert replay.locator(".command").count() == 2
                replay.get_by_role("button", name="跟到最新").click()
                assert replay.locator(".command").count() == 8
                if width < 780:
                    page.locator(".mobile").click()
                page.locator("nav button").filter(has_text="在线会话").click()
            if label == "审计记录":
                event = page.locator(".events article").first
                event.get_by_text("event-8").wait_for(timeout=4000)
                assert "tester" in event.inner_text() and "登录失败" in event.inner_text()
                kind = page.locator(".activity .filters .el-select").first
                kind.click()
                page.get_by_role("option", name="程序执行", exact=True).click()
                page.get_by_text("当前范围内没有审计记录").wait_for(timeout=4000)
                kind.hover()
                with page.expect_request("**/api/history?*", timeout=4000) as cleared:
                    kind.locator(".el-select__clear").click(timeout=4000)
                assert not parse_qs(urlparse(cleared.value.url).query).get("type"), cleared.value.url
                event.get_by_text("event-8").wait_for(timeout=4000)
                page.get_by_role("button", name="仅看 ai-* 账号").click()
                page.get_by_text("git status", exact=True).wait_for(timeout=4000)
                assert page.get_by_text("以 root 执行").count() == 1
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.screenshot(path=f".play/activity-{width}.png", full_page=True)
            if label == "操作日志":
                expected = ["tester", "导出录像", "job-7", "成功"]
                row = page.locator(".el-table__body tr").first
                row.get_by_text("tester", exact=True).wait_for(timeout=4000)
                assert row.locator("td").all_inner_texts()[1:] == expected
            if label == "主机账号":
                listings = page.locator(".directory .entry")
                page.get_by_text("根账号受保护", exact=True).wait_for(timeout=4000)
                assert (
                    listings.filter(has_text="根账号")
                    .get_by_text("移除", exact=True)
                    .count()
                    == 0
                )
                assert page.get_by_text("daemon", exact=True).count() == 0
                assert page.get_by_text("密码锁定", exact=True).count() == 1
                assert page.get_by_text("管理授权", exact=True).count() == 1
                page.screenshot(path=f".play/host-{width}.png", full_page=True)
                page.get_by_role("button", name="全部账号").click(timeout=4000)
                page.get_by_text("daemon", exact=True).wait_for(timeout=4000)
                page.get_by_role("button", name="切换排序方向").click()
                assert (
                    page.locator(
                        ".directory .entry:not(.labels) strong"
                    ).last.inner_text()
                    == "daemon"
                )
                listings.filter(has_text="former").get_by_text(
                    "彻底清理", exact=True
                ).click()
                page.get_by_placeholder("输入 former 确认彻底清理").fill("former")
                page.get_by_role("button", name="确认彻底清理", exact=True).click()
                page.get_by_text("已彻底清理 former").wait_for(timeout=4000)
                page.wait_for_timeout(410)
                page.get_by_placeholder("搜索用户名、UID 或 Shell").fill("zsh")
                page.get_by_role("button", name="移除", exact=True).click(timeout=4000)
                confirm = page.get_by_role("button", name="确认移除", exact=True)
                field = page.get_by_placeholder("输入 ops 确认移除")
                field.fill("root")
                assert confirm.is_disabled()
                field.fill("ops")
                confirm.click(timeout=4000)
                page.get_by_text("已移除 ops，家目录已保留").wait_for(timeout=4000)
                page.wait_for_timeout(400)
                page.get_by_placeholder("搜索用户名、UID 或 Shell").fill("root")
                page.get_by_role("button", name="录制设置", exact=True).click(
                    timeout=4000
                )
                assert page.get_by_placeholder("搜索主机账号").input_value() == "root"
                page.get_by_text("查看主机账号 →").click(timeout=4000)
                page.get_by_text("管理授权", exact=True).click(timeout=4000)
                assert (
                    page.get_by_placeholder("搜索用户名或用途").input_value()
                    == "dev-one"
                )
            if label == "临时授权":
                page.get_by_text("dev-one", exact=True).first.wait_for(timeout=4000)
                page.screenshot(path=f".play/list-{width}.png", full_page=True)
                page.get_by_text("新建授权", exact=True).click(timeout=4000)
                page.locator(
                    ".el-dialog:visible .el-input-number__increase"
                ).last.click(timeout=4000)
                page.get_by_label("用户名 1", exact=True).fill("dev-team", timeout=4000)
                second = page.get_by_label("用户名 2", exact=True)
                second.fill("removed")
                page.get_by_text("查看冲突", exact=True).click(timeout=4000)
                page.get_by_text("本批未创建任何账号", exact=False).wait_for(
                    timeout=4000
                )
                page.get_by_role("button", name="返回修改").click(timeout=4000)
                assert second.input_value() == "removed"
                second.fill("")
                page.wait_for_timeout(350)
                page.screenshot(path=f".play/grants-{width}.png")
                page.get_by_text("创建 2 个账号", exact=True).click(timeout=4000)
                page.get_by_text("ssh dev-team@qzym.top", exact=True).wait_for(
                    timeout=4000
                )
                page.get_by_text("mock-two", exact=True).wait_for(timeout=4000)
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)
                page.get_by_text("新建授权", exact=True).click(timeout=4000)
                field = page.get_by_label("用户名 1", exact=True)
                field.fill("retired")
                page.get_by_role("button", name="重新授权", exact=True).click(
                    timeout=4000
                )
                page.get_by_text("retired（UID 1005）已回收", exact=False).wait_for(
                    timeout=4000
                )
                page.locator(".el-message-box").get_by_role(
                    "button", name="取消"
                ).click(timeout=4000)
                assert field.input_value() == "retired"
                field.fill("removed")
                page.get_by_role("button", name="重新授权", exact=True).click(
                    timeout=4000
                )
                page.get_by_text("removed（UID 1006）已移除", exact=False).wait_for(
                    timeout=4000
                )
                page.get_by_role("button", name="确认重新授权").click(timeout=4000)
                page.get_by_text("ssh removed@qzym.top", exact=True).wait_for(
                    timeout=4000
                )
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)
                page.get_by_text("新建授权", exact=True).click(timeout=4000)
                field.fill("former")
                page.get_by_text("查看冲突", exact=True).click(timeout=4000)
                page.get_by_text("存在多条同名记录", exact=False).wait_for(timeout=4000)
                page.get_by_role("button", name="返回修改").click(timeout=4000)
                page.locator(".el-dialog:visible .el-select").first.click()
                page.get_by_role(
                    "option", name="former · UID 1014", exact=False
                ).wait_for(timeout=4000)
                page.get_by_role("option", name="former · UID 1004", exact=False).click(
                    timeout=4000
                )
                page.get_by_role("button", name="重新授权", exact=True).click(
                    timeout=4000
                )
                page.get_by_text("former（UID 1004）", exact=False).wait_for(
                    timeout=4000
                )
                page.get_by_role("button", name="确认重新授权").click(timeout=4000)
                page.get_by_text("mock-three", exact=True).wait_for(timeout=4000)
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)
                page.locator(".grant").filter(has_text="ai-003").get_by_role("button", name="操作记录").click()
                page.get_by_text("git status", exact=True).wait_for(timeout=4000)
                assert page.get_by_placeholder("精确账号").input_value() == "ai-003"
                page.get_by_text("审计会话 91", exact=True).first.click()
                page.get_by_text("审计会话 91 · 程序与文件").wait_for(timeout=4000)
            if label == "系统设置":
                page.get_by_text("SSH 账号录制").first.wait_for(timeout=3000)
                card = page.locator(".login-display")
                card.get_by_text("原始显示 · QZYM 动态面板").wait_for()
                card.locator(".el-select").first.click()
                page.get_by_role("option", name="ai-readonly").click()
                card.get_by_text("原始显示 · 不显示").wait_for()
                card.locator(".el-select").last.click()
                page.get_by_role("option", name="仅显示文本").click()
                card.locator("textarea").fill("测试登录\n$(id)")
                card.screenshot(path=f".play/login-{width}.png")
                for action, toast in [("保存显示", "已保存登录显示"), ("恢复原始", "已恢复原始显示")]:
                    card.get_by_role("button", name=action).click()
                    page.get_by_role("button", name="确认", exact=True).click()
                    page.get_by_text(toast, exact=True).wait_for()
                assert card.locator("textarea").count() == 0
            if label == "角色权限":
                page.get_by_role("checkbox", name="管理角色权限").wait_for()
                assert page.get_by_role("checkbox", name="管理角色权限").is_disabled()
                page.screenshot(path=f".play/roles-{width}.png", full_page=True)
                page.get_by_role("button", name="新建角色").click()
                page.get_by_label("角色名称").fill("夜间巡检")
                delete_account = page.get_by_role("checkbox", name="移除本地主机账号")
                view_accounts = page.get_by_role("checkbox", name="查看主机账号")
                delete_account.check()
                assert view_accounts.is_checked()
                view_accounts.uncheck()
                assert not delete_account.is_checked()
                batch = page.get_by_role("checkbox", name="批量创建账号")
                assert batch.is_disabled()
                page.get_by_role("checkbox", name="创建普通账号").check()
                batch.check()
                page.get_by_role("checkbox", name="查看授权与账号状态").uncheck()
                assert batch.is_disabled() and not batch.is_checked()
                page.get_by_role("checkbox", name="导出录像").check()
                assert page.get_by_role(
                    "checkbox", name="实时旁观与录像回放"
                ).is_checked()
                page.get_by_role("checkbox", name="实时旁观与录像回放").uncheck()
                assert not page.get_by_role("checkbox", name="导出录像").is_checked()
                page.get_by_role("checkbox", name="导出录像").check()
                page.get_by_role("button", name="创建角色").click()
                page.get_by_role("button", name="确认保存").click()
                page.locator(".choices button").filter(has_text="夜间巡检").wait_for()
                page.wait_for_timeout(500)
            if label == "在线会话":
                page.get_by_text("详情", exact=True).first.click()
                page.get_by_text("会话详情").wait_for()
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)
            if label in ("在线会话", "终端录像"):
                page.get_by_text("实时旁观", exact=True).first.click()
                page.get_by_text("second", exact=True).wait_for(timeout=4000)
                assert page.locator(".transcript details").count() == 2
                assert "折叠 6 行" in page.locator(".info").inner_text()
                summary = page.locator(".transcript summary").first
                assert "demo Healthy" in summary.inner_text()
                assert "worker Started" in summary.inner_text()
                assert "Waiting" not in summary.inner_text()
                assert (
                    page.locator(".transcript progress").get_attribute("value") == "100"
                )
                assert page.locator(".transcript").evaluate(
                    "el=>el.scrollWidth<=el.clientWidth"
                )
                page.locator(".transcript summary").first.click()
                page.get_by_text("⠋ Container demo Waiting 1.0s", exact=True).wait_for()
                page.locator(".el-dialog:visible").screenshot(
                    path=f".play/recording-{width}.png"
                )
                page.get_by_text("原始过程", exact=True).click()
                assert page.locator(".transcript .output time").count() == 11
                page.get_by_text("智能过程", exact=True).click()
                if label == "在线会话":
                    for title, filename in [
                        ("智能过程 TXT", "smart.txt"),
                        ("原始过程 TXT", "raw.txt"),
                        ("完整过程 HTML", "html.html"),
                    ]:
                        page.get_by_text("导出", exact=True).click()
                        with page.expect_download(timeout=5000) as download:
                            page.get_by_text(title, exact=True).click()
                        assert (
                            download.value.suggested_filename == "ssh_demo_" + filename
                        )
                        assert download.value.path().read_text() == "fixture file"
                page.get_by_text("终端回放", exact=True).click()
                page.locator(".xterm").wait_for(timeout=5000)
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)
            assert page.evaluate("document.documentElement.scrollWidth") <= width, label
        if width < 780:
            page.locator(".mobile").click()
        page.route(re.compile(r"^https://"), lambda r: r.fulfill(body="mock logout"))
        page.locator("footer").get_by_text("退出登录").click()
        if width == 1366:
            page.get_by_text("统一退出", exact=True).click()
            page.wait_for_url("https://zhou.qzym.top/auth/logout", timeout=5000)
        else:
            page.get_by_text("仅退出本站", exact=True).click()
            page.wait_for_url("**/?auth=logout", timeout=5000)
        assert not errors, errors
        print("UI OK", width)
        page.close()
    # 64c99a2: the choice determines the destination independently of screen size.
    for width, choice in [
        (390, "统一退出"),
        (1366, "仅退出本站"),
        (1024, "统一退出"),
        (640, "仅退出本站"),
    ]:
        page = browser.new_page(viewport={"width": width, "height": 800})
        page.route("**/api/**", route)
        page.route(re.compile(r"^https://"), lambda r: r.fulfill(body="mock logout"))
        home = f"http://127.0.0.1:{srv.server_port}/"
        page.goto(home + "?auth=expired")
        page.locator("footer").wait_for(state="attached", timeout=6000)
        if page.locator(".mobile").is_visible():
            page.locator(".mobile").click()
        page.locator("footer").get_by_text("退出登录").click()
        with page.expect_response("**/api/logout") as response:
            page.get_by_text(choice, exact=True).click()
        assert response.value.request.method == "POST" and response.value.ok
        page.wait_for_url(
            "https://zhou.qzym.top/auth/logout"
            if choice == "统一退出"
            else home + "?auth=logout",
            timeout=5000,
        )
        if choice == "统一退出":
            assert page.locator("body").inner_text() == "mock logout"
        page.close()
    restricted = browser.new_page()
    restricted.route("**/api/**", route)
    restricted.route(
        "**/api/me",
        lambda r: r.fulfill(
            json=dict(
                user="demo",
                roleName="仅操作日志",
                role="custom",
                permissions=["operations"],
            )
        ),
    )
    restricted.goto(f"http://127.0.0.1:{srv.server_port}/", wait_until="networkidle")
    assert restricted.locator("nav button").all_text_contents() == ["操作日志"]
    assert restricted.locator("h1").inner_text() == "操作日志"
    restricted.route(
        "**/api/me",
        lambda r: r.fulfill(
            json=dict(
                user="demo",
                roleName="普通账号管理",
                role="custom",
                permissions=["access", "on", "reset", "off"],
            )
        ),
    )
    restricted.reload(wait_until="networkidle")
    restricted.get_by_text("dev-one", exact=True).first.wait_for(timeout=4000)
    restricted.screenshot(path=".play/restricted.png")
    for target, expected in [
        ("dev-one", ["详情", "重置密码", "回收"]),
        ("ai-003", ["详情"]),
    ]:
        buttons = (
            restricted.locator(".grant")
            .filter(has_text=target)
            .get_by_role("button")
            .all_text_contents()
        )
        assert buttons == expected, buttons

    restricted.get_by_text("新建授权", exact=True).click(timeout=4000)
    restricted.get_by_text("创建 1 个账号", exact=True).wait_for(timeout=4000)
    assert restricted.locator(".names").count() == 0
    assert restricted.get_by_text("账号数量").count() == 0
    restricted.route(
        "**/api/me",
        lambda r: r.fulfill(
            json=dict(
                user="demo",
                roleName="主机只读",
                role="custom",
                permissions=["hostAccounts"],
            )
        ),
    )
    restricted.reload(wait_until="networkidle")
    restricted.get_by_text("根账号受保护", exact=True).wait_for(timeout=4000)
    assert restricted.locator("nav button").all_text_contents() == ["主机账号"]
    for action in ["移除", "录制设置", "管理授权"]:
        assert restricted.get_by_role("button", name=action, exact=True).count() == 0
    restricted.close()
    browser.close()
    srv.shutdown()
