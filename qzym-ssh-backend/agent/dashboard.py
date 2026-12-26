"""Post-authentication QZYM dashboard, adapted from qzym-ssh.sh. Runs as the login user."""

import datetime as dt
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import subprocess as sp
import sys
import time
import unicodedata

PUBLIC = Path("/run/qzym-ssh/public")
CFG = Path("/etc/qzym-ssh.json")
ORIGINAL = Path("/etc/profile.d/90-qzym-ssh.sh.qzym-original")
DISPLAYS = Path("/run/qzym-ssh-login")

ZH = """ ██████╗ ███████╗██╗   ██╗███╗   ███╗
██╔═══██╗╚══███╔╝╚██╗ ██╔╝████╗ ████║
██║   ██║  ███╔╝  ╚████╔╝ ██╔████╔██║
██║▄▄ ██║ ███╔╝    ╚██╔╝  ██║╚██╔╝██║
╚██████╔╝███████╗   ██║   ██║ ╚═╝ ██║
 ╚══▀▀═╝ ╚══════╝   ╚═╝   ╚═╝     ╚═╝"""
EN = """  #####   #######  ##   ##  ##    ##
 ##   ##      ##    ## ##   ###  ###
 ##   ##    ###      ###    ## ## ##
 ##  ###   ##         #     ##    ##
  ######  #######     #     ##    ##
       ##"""
MODES = ("auto", "zh", "ascii")


def read(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return default


def cmd(args, timeout=1):
    env = dict(os.environ, LC_ALL="C", LANG="C", PATH="/usr/sbin:/usr/bin:/sbin:/bin")
    try:
        p = sp.run(
            args,
            stdin=sp.DEVNULL,
            stdout=sp.PIPE,
            stderr=sp.PIPE,
            text=True,
            errors="replace",
            timeout=timeout,
            env=env,
        )
        if not p.returncode:
            return p.stdout.strip()
    except (OSError, sp.TimeoutExpired):
        pass
    return None


def safe(s):
    return "".join(c for c in str(s) if c.isprintable() and c != "\x1b")


def now():
    return dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def numeric(s):
    try:
        addr = ipaddress.ip_address(str(s))
        return str(getattr(addr, "ipv4_mapped", None) or addr)
    except ValueError:
        return ""


def public_ip(s):
    if "%" in str(s) or not numeric(s):
        return ""
    a = ipaddress.ip_address(numeric(s))
    if not a.is_global or a.is_multicast or a.is_reserved or a.is_loopback or a.is_link_local:
        return ""
    if a.version == 6 and a not in ipaddress.ip_network("2000::/3"):
        return ""
    return str(a)


def logo(zh, width, paint=lambda code, value: value):
    lines = (ZH if zh else EN).splitlines()
    if width < 41:
        return [paint("1;96", " Q Z Y M ")]
    indent = " " * max(1, (min(72, width) - 37) // 2)
    return [indent + paint("1;96", line) for line in lines]


def connection():
    parts = os.environ.get("SSH_CONNECTION", "").split()
    tty = os.environ.get("SSH_TTY", "").removeprefix("/dev/")
    if (
        len(parts) == 4
        and numeric(parts[0])
        and parts[1].isdigit()
        and re.fullmatch(r"pts/\d+", tty)
    ):
        return tty, pwd.getpwuid(os.getuid()).pw_name, numeric(parts[0]), parts[1]
    return None


def proc_ssh(pid):
    try:
        return os.readlink("/proc/" + pid + "/exe").removesuffix(" (deleted)") in (
            "/usr/sbin/sshd",
            "/usr/lib/openssh/sshd-session",
            "/usr/libexec/openssh/sshd-session",
        )
    except OSError:
        return False


def shell_metadata(pid, known_ip):
    # 只查询 sshd 直接启动、持有 PTY 的进程。无 utmp 地址时读取其 SSH_CONNECTION。
    try:
        with open("/proc/" + pid + "/cmdline", "rb") as f:
            argv = f.read(4096).split(b"\0")
        if b"-c" in argv[1:3] and not argv[0].startswith(b"-"):
            return False, ""
        if known_ip:
            return True, known_ip
        with open("/proc/" + pid + "/environ", "rb") as f:
            for field in f.read(131072).split(b"\0"):
                if field.startswith(b"SSH_CONNECTION="):
                    v = field.partition(b"=")[2].split()
                    if len(v) == 4:
                        return True, numeric(v[0].decode("ascii", "ignore"))
    except OSError:
        pass
    return True, ""


def sessions(current):
    # 一条 pts 算一个终端。who 只提供补充信息，避免把本地终端或 tmux 窗格计入。
    utmp = {}
    for line in (cmd(["who"]) or "").splitlines():
        cols = line.split()
        if len(cols) >= 2 and re.fullmatch(r"pts/\d+", cols[1]):
            utmp[cols[1]] = (safe(cols[0]), numeric(cols[-1].strip("()")))
    ps = cmd(["ps", "-e", "-o", "pid=,ppid=,uid=,tty=,comm="])
    if ps is None:
        raise RuntimeError("ps unavailable")
    rows = {}
    for line in ps.splitlines():
        p = line.split(None, 4)
        if len(p) != 5 or not re.fullmatch(r"pts/\d+", p[3]) or not p[1].isdigit():
            continue
        pid, ppid, uid, tty, _ = p
        if not (pid.isdigit() and uid.isdigit() and proc_ssh(ppid)):
            continue
        name, addr = utmp.get(tty, ("", ""))
        interactive, source = shell_metadata(pid, addr)
        if not interactive:
            continue
        if not name:
            try:
                name = pwd.getpwuid(int(uid)).pw_name
            except KeyError:
                name = uid
        rows[tty] = (safe(name), source or addr or "?")
    if current:  # 已登录且已分配终端，即便 utmp 此时还没有写入，也只计一次。
        rows[current[0]] = current[1:3]
    return sorted(
        rows.items(), key=lambda row: (not (current and row[0] == current[0]), int(row[0][4:]))
    )


ACCEPT = re.compile(r"^Accepted \S+ for (\S+) from (\S+) port (\d+)(?: |$)")


def accepted_records():
    # 使用 sshd 成功认证事件，排除失败尝试。日志不可读时不猜测。
    out = cmd(
        [
            "journalctl",
            "--no-pager",
            "-q",
            "-r",
            "-n",
            "16",
            "-o",
            "json",
            "--output-fields=MESSAGE",
            "--grep=^Accepted ",
            "_COMM=sshd",
            "_COMM=sshd-session",
        ],
        1.1,
    )
    records = []
    for line in (out or "").splitlines():
        try:
            item = json.loads(line)
            m = ACCEPT.match(item["MESSAGE"])
            if m and numeric(m[2]):
                stamp = dt.datetime.fromtimestamp(int(item["__REALTIME_TIMESTAMP"]) / 1e6)
                records.append((safe(m[1]), numeric(m[2]), m[3], stamp))
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
    if records:
        return records
    for path in ("/var/log/auth.log", "/var/log/auth.log.1"):
        for line in reversed((cmd(["tail", "-n", "1500", path], 0.3) or "").splitlines()):
            parts = re.split(r"\bsshd(?:-session)?\[\d+\]: ", line, 1)
            if len(parts) != 2:
                continue
            m = ACCEPT.match(parts[1])
            if not m or not numeric(m[2]):
                continue
            try:
                stamp = (
                    dt.datetime.fromisoformat(parts[0].split()[0]).astimezone().replace(tzinfo=None)
                )
            except (ValueError, IndexError):
                try:
                    today = dt.datetime.now()
                    stamp = dt.datetime.strptime(
                        str(today.year) + " " + parts[0][:15], "%Y %b %d %H:%M:%S"
                    )
                    if stamp > today + dt.timedelta(days=1):
                        stamp = stamp.replace(year=today.year - 1)
                except ValueError:
                    continue
            records.append((safe(m[1]), numeric(m[2]), m[3], stamp))
    return records


def previous(current):
    events = accepted_records()
    if not current:
        return events[0] if events else None
    for i, row in enumerate(events):
        if row[:3] == current[1:]:
            return events[i + 1] if i + 1 < len(events) else None
    return None


def cpu_sample():
    try:
        fields = list(map(int, read("/proc/stat").splitlines()[0].split()[1:9]))
        return sum(fields), sum(fields[3:5])
    except (IndexError, ValueError):
        return 0, 0


def memory():
    info = {
        k: int(v) * 1024 for k, v in re.findall(r"^(\w+):\s*(\d+)", read("/proc/meminfo"), re.M)
    }
    return [
        (info[k] - info[f], info[k])
        for k, f in [("MemTotal", "MemAvailable"), ("SwapTotal", "SwapFree")]
    ]


def size(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.1f} {unit}"
        n /= 1024


def updates():
    cache = Path("/var/lib/update-notifier/updates-available")
    body = read(cache)
    total = re.search(r"(?im)^\s*(\d+)\s+(?:updates? can|packages? can)", body)
    sec = re.search(r"(?im)^\s*(\d+).*?security update", body)
    if total and sec:
        try:
            stamp = dt.datetime.fromtimestamp(cache.stat().st_mtime).strftime("%m-%d %H:%M")
            return int(total[1]), int(sec[1]), stamp
        except OSError:
            pass
    return None


def unicode_mode(mode):
    if mode != "auto":
        return mode == "zh"
    lang = next((os.getenv(k) for k in ("LC_ALL", "LC_CTYPE", "LANG") if os.getenv(k)), "")
    return "utf8" in lang.lower().replace("-", "") and os.getenv("TERM") != "dumb"


def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def dashboard(mode, ips):
    zh = unicode_mode(mode)
    cols = min(72, max(28, shutil.get_terminal_size((72, 24)).columns - 1))
    color = (
        sys.stdout.isatty()
        and mode != "ascii"
        and os.getenv("TERM", "dumb") != "dumb"
        and "NO_COLOR" not in os.environ
    )

    def tr(a, b):
        return a if zh else b

    def paint(code, s):
        return f"\033[{code}m{s}\033[0m" if code and color else str(s)

    lines = [""] + logo(zh, cols, paint)

    def section(a, b):
        name = tr(a, b)
        d = tr("─", "-")
        lines.append("")
        lines.append(
            "  "
            + paint("36", d * 3)
            + " "
            + paint("1;95", name)
            + " "
            + paint("36", d * max(1, cols - width(name) - 7))
        )

    def row(a, b, value, code=""):
        label = tr(a, b)
        text = safe(value)
        gap = " " * max(1, 14 - width(label))
        prefix = "   " + label + gap
        if width(prefix + text) > cols and label:
            lines.append("   " + label)
            prefix = "     "
        lines.append(prefix + paint(code, text))

    def gauge(a, b, frac, detail=""):
        p = int(round(100 * max(0, min(1, frac))))
        n = max(6, min(18, cols - 25 - width(detail)))
        filled = round(p * n / 100)
        bar = tr("█", "#") * filled + tr("░", ".") * (n - filled)
        row(a, b, f"[{bar}] {p:3d}%" + detail, "91" if p >= 90 else "93" if p >= 70 else "92")

    na = tr("暂无数据", "unavailable")
    c0, t0 = cpu_sample(), time.monotonic()
    current = connection()
    section("系统信息", "System")
    row("主机名称", "Host", socket.gethostname(), "1;96")
    release = re.search(r'^PRETTY_NAME="?(.*?)"?$', read("/etc/os-release"), re.M)
    row("操作系统", "OS", release[1] if release else "Linux")
    row("内核版本", "Kernel", os.uname().release + " / " + os.uname().machine)
    row("系统时间", "Server time", now())
    uptime = int(float(read("/proc/uptime", "0").split()[0]))
    d, h, m = uptime // 86400, uptime // 3600 % 24, uptime // 60 % 60
    row("运行时间", "Uptime", tr(f"{d} 天 {h:02} 小时 {m:02} 分", f"{d}d {h:02}h {m:02}m"))
    for j, ip in enumerate(ips or [na]):
        row("公网入口" if not j else "", "Public IP" if not j else "", ip, "96")
    try:
        online = sessions(current) if os.getuid() == 0 else None
    except RuntimeError:
        online = None
    time.sleep(max(0, 0.14 - (time.monotonic() - t0)))
    c1 = cpu_sample()
    section("资源状态", "Resources")
    row("逻辑处理器", "CPUs", os.cpu_count() or na)
    if c1[0] > c0[0]:
        gauge("处理器", "CPU", 1 - (c1[1] - c0[1]) / (c1[0] - c0[0]))
    else:
        row("处理器", "CPU", na)
    mem, swap = memory()
    disk = shutil.disk_usage("/")
    for a, b, (used, total) in [
        ("内存", "Memory", mem),
        ("根分区", "Disk /", (disk.used, disk.total)),
        ("交换空间", "Swap", swap),
    ]:
        if total:
            gauge(a, b, used / total, f"  {size(used)} / {size(total)}")
        else:
            row(a, b, tr("未启用", "disabled"))
    row("系统负载", "Load 1/5/15", " / ".join(f"{v:.2f}" for v in os.getloadavg()))
    row("进程数量", "Processes", sum(x.isdigit() for x in os.listdir("/proc")))
    if os.getuid() == 0 and Path("/var/run/docker.sock").is_socket() and shutil.which("docker"):
        data = cmd(
            [
                "docker",
                "--host",
                "unix:///var/run/docker.sock",
                "ps",
                "-a",
                "--format",
                "{{.State}}",
            ],
            0.8,
        )
        if data is not None:
            states = data.splitlines()
            running = states.count("running")
            remaining = len(states) - running
            row(
                "容器状态",
                "Docker",
                tr(f"{running} 运行 / {remaining} 其他", f"{running} running / {remaining} other"),
            )
        else:
            row("容器状态", "Docker", na)
    section("登录信息", "SSH login")
    if current:
        row("本次登录", "Current", f"{current[1]}  /  {current[2]}  /  {current[0]}", "96")
    last = previous(current) if os.getuid() == 0 else None
    if last:
        row("上次用户", "Previous user", last[0])
        row("上次来源", "Previous IP", last[1])
        row(
            "上次登录" if current else "最近登录",
            "Previous time" if current else "Latest time",
            last[3].strftime("%Y-%m-%d %H:%M:%S"),
        )
    elif os.getuid() == 0:
        row("上次登录", "Last login", tr("未找到可核实的成功登录记录", "no verified record"))
    if online is None and os.getuid() == 0:
        row("在线终端", "Terminals", na)
    elif online is not None:
        n = len(online)
        suffix = tr("（含本次）", " (including this one)") if current else ""
        row("在线终端", "Terminals", tr(f"{n} 个 SSH 终端", f"{n} SSH terminals") + suffix, "1;92")
        if online:
            lines.append("")
            lines.append(
                paint(
                    "36",
                    tr(
                        "   用户名          终端       来源 IP",
                        "   User            TTY        Source IP",
                    ),
                )
            )
        for tty, (user, addr) in online:
            active = current and tty == current[0]
            label = "   " + user + " " * max(1, 16 - width(user)) + f"{tty:<11}" + addr
            lines.append(
                paint(
                    "1;96" if active else "",
                    label + (tr("  ← 本次", "  < current") if active else ""),
                )
            )
    section("系统提醒", "Maintenance")
    counts = updates()
    if counts:
        total, security, stamp = counts
        row(
            "更新缓存",
            "Updates",
            tr(
                f"{total} 个可用 / {security} 个安全更新  ({stamp})",
                f"{total} available / {security} security  ({stamp})",
            ),
            "93" if security else "",
        )
    else:
        row(
            "更新缓存",
            "Updates",
            tr("暂无缓存，可用 apt list --upgradable 查看", "no cache; use apt list --upgradable"),
        )
    reboot = Path("/run/reboot-required").exists()
    row(
        "重启提示",
        "Restart",
        tr("需要重启", "required") if reboot else tr("无需重启", "not required"),
        "91" if reboot else "92",
    )
    lines += ["  " + paint("36", tr("─", "-") * (cols - 2)), ""]
    output = "\n".join(lines)
    print(output if zh else output.encode("ascii", "replace").decode("ascii"))


def original_mode(uid):
    return "panel" if uid == 0 and ORIGINAL.is_file() else "off"


def validate_display(mode, text):
    if mode not in ("panel", "text", "off", "original"):
        raise ValueError("登录显示模式无效")
    if (
        not isinstance(text, str)
        or len(text) > 1500
        or any(c != "\n" and not c.isprintable() for c in text)
    ):
        raise ValueError("登录文本限 1500 字，只允许可打印字符和换行")
    if mode == "text" and not text.strip():
        raise ValueError("请输入登录文本")
    if mode in ("off", "original") and text:
        raise ValueError("该模式不接受登录文本")


def show():
    uid = os.getuid()
    mode, text = original_mode(uid), ""
    path = DISPLAYS / str(uid)
    if path.is_file():
        with path.open("rb") as stream:
            item = json.loads(stream.read(8192))
        if item["username"] == pwd.getpwuid(uid).pw_name and item["uid"] == uid:
            mode, text = item["mode"], item["text"]
            validate_display(mode, text)
    if text:
        print(text, flush=True)
    if mode == "panel":
        style = "auto"
        if uid == 0:
            try:
                style = json.loads(read(CFG))["mode"]
            except (ValueError, KeyError, TypeError):
                pass
        ips = [ip for x in read(PUBLIC).splitlines() if (ip := public_ip(x))]
        dashboard(style if style in MODES else "auto", ips)


if __name__ == "__main__":
    show()
