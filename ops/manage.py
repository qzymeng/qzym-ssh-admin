"""Single-host lifecycle for QZYM SSH. Run through the three root scripts."""

import os, sys, subprocess, shutil, json, platform, socket, re, time, secrets, tempfile, getpass, shlex
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from archive import sha, pack, verify, check, snapshot, TABLES

BASE = Path.cwd()
R = BASE / ".runtime"
HOST = R / "host"
DATA = R / "database"
CONF = BASE / ".env"
BACK = BASE / "backups"
ACTIVE = R / "active"
LINK = Path("/var/lib/qzym-ssh")
OPT = Path("/opt/qzym-ssh")
NAME = "qzym-ssh-backend"
SCRIPT = BASE / "ops"
PROFILE = Path("/etc/profile.d")
KEYS = "ORIGIN ISSUER CLIENT_ID CLIENT_SECRET ADMINS SESSION_SECRET".split()
DIRECTORY_KEYS = ["M2M_ID", "M2M_SECRET", "M2M_SCOPE"]
HELP = """bash deploy.sh [init|update|publish|start|status|directory]
bash backup.sh
bash restore.sh [--verify] [backups/file.tar.gz]
首次运行自动初始化，以后默认快进更新。publish 不拉取代码。仅使用可信备份。"""


def cmd(*args, capture=False, ok=True, **kwargs):
    res = subprocess.run(
        list(map(str, args)),
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        **kwargs,
    )
    if ok and res.returncode:
        raise RuntimeError(str(args[0]) + " 执行失败 " + (res.stderr or "")[-500:])
    return (
        res.stdout.strip()
        if capture and not res.returncode
        else ("" if capture else res.returncode)
    )


def out(*args, **opts):
    return cmd(*args, capture=True, **opts)


def compose(release, *args):
    files = ["-f", BASE / "docker-compose.yml"]
    if cfg.get("PANEL_NETWORK") == "1":
        check(
            out(
                "docker",
                "network",
                "ls",
                "--filter",
                "name=^1panel-network$",
                "--format",
                "{{.Name}}",
            )
            == "1panel-network",
            "找不到 1panel-network，请检查 PANEL_NETWORK 配置",
        )
        files += ["-f", SCRIPT / "panel-network.yml"]
    cmd(
        "docker",
        "compose",
        "-p",
        "qzym-ssh",
        *files,
        *args,
        env=dict(os.environ, RELEASE=release, PORT=cfg["PORT"], APP_ID=cfg["APP_ID"]),
    )


def atomic(path, content, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(content.encode())
        os.fchmod(f.fileno(), mode)
        os.fsync(f.fileno())
    os.replace(f.name, path)


def load(path):
    env = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        k, v = line.split("=", 1)
        env[k] = v
    return env


def validate(env):
    if any(env.get(k) for k in DIRECTORY_KEYS):
        check(
            all(
                re.fullmatch(r"[a-zA-Z0-9._~+/=-]+", env.get(k, ""))
                for k in DIRECTORY_KEYS[:2]
            )
            and env.get("M2M_SCOPE", "read:users") in ("read:users", "all"),
            "请核对 Logto 机器应用配置",
        )
    check(
        all(
            env.get(k) and re.fullmatch(r"[A-Za-z0-9./:_~,+=@%-]+", env[k])
            for k in KEYS
        ),
        "配置缺失或含特殊字符",
    )
    check(
        env["ORIGIN"] == "https://ssh.qzym.top"
        and env["ISSUER"].startswith("https://")
        and len(env["SESSION_SECRET"]) >= 32,
        "认证配置不正确",
    )
    check(
        env["APP_ID"] == "27183" and 1024 <= int(env["PORT"]) <= 65535,
        "端口或运行身份不正确",
    )
    check(
        Path(env["SITE"]).is_absolute()
        and len(Path(env["SITE"]).parts) > 3
        and not any(c in env["SITE"] for c in "\n\r$#"),
        "请填写独立的网站根目录绝对路径",
    )


def config():
    conf = dict(
        ORIGIN="https://ssh.qzym.top",
        PORT="18301",
        PANEL_NETWORK="0",
        APP_ID="27183",
        SESSION_SECRET=secrets.token_hex(32),
        SITE=input("1Panel 静态网站根目录（绝对路径）: ").strip(),
        ISSUER=input("Logto issuer（含 /oidc）: ").strip().rstrip("/"),
        CLIENT_ID=input("应用 ID: ").strip(),
        CLIENT_SECRET=getpass.getpass("应用密钥: ").strip(),
        ADMINS=input("初始管理员 Logto 用户 ID（逗号分隔）: ").strip(),
    )
    if (
        out("docker", "network", "ls", "--format", "{{.Name}}")
        .splitlines()
        .count("1panel-network")
    ):
        if (
            input("OpenResty 使用 1panel-network 桥接网络吗？[y/N] ").strip().lower()
            == "y"
        ):
            conf["PANEL_NETWORK"] = "1"
    validate(conf)
    atomic(CONF, "".join(k + "=" + v + "\n" for k, v in conf.items()))


def preflight(fresh):
    validate(cfg)
    check_profile()
    check(
        BASE.stat().st_uid == 0 and not BASE.stat().st_mode & 0o022,
        "生产目录须归 root 所有且不能允许组或其他用户写入",
    )
    check(not LINK.is_symlink() or LINK.resolve() == HOST, "本机已有其他项目 Agent")
    check(not LINK.exists() or LINK.is_symlink(), "Agent 目录冲突")
    if not LINK.is_symlink():
        check(
            not OPT.exists() and not Path("/etc/profile.d/qzym-ssh.sh").exists(),
            "已有宿主机安装，请先核实",
        )
    for identity in ["passwd", "group"]:
        check(
            not out("getent", identity, cfg["APP_ID"], ok=False),
            "UID/GID 27183 已被使用",
        )
    cid = out("docker", "ps", "-aq", "--filter", "name=^/qzym-ssh-backend$")
    if cid:
        directory = out(
            "docker",
            "inspect",
            "-f",
            '{{ index .Config.Labels "com.docker.compose.project.working_dir" }}',
            cid,
        )
        check(not fresh and Path(directory) == BASE, "容器名称冲突")
    if not cid or out("docker", "inspect", "-f", "{{.State.Running}}", cid) != "true":
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", int(cfg["PORT"])))
    site = Path(cfg["SITE"])
    check(
        not site.is_symlink()
        and not site.resolve().is_relative_to(BASE)
        and not BASE.is_relative_to(site.resolve()),
        "站点必须独立于源码目录",
    )
    check(site.is_dir(), "请先创建独立的静态网站根目录，再填写实际路径")
    if (site / "index.html").exists() and not (site / ".qzym-managed").exists():
        check(not (site / "index.html").is_symlink(), "网站首页不能是软链接")
        check(
            input("将保留原 index.html 到 .runtime，再接管该站点。输入站点域名确认: ")
            == "ssh.qzym.top",
            "已取消",
        )
        shutil.copyfile(site / "index.html", R / "original-index.html")


def prepare():
    for path in [DATA, HOST, HOST / "socket", BACK, R / "releases"]:
        path.mkdir(parents=True, exist_ok=True)
    uid = int(cfg["APP_ID"])
    os.chown(DATA, uid, uid)
    os.chmod(DATA, 0o700)
    os.chown(HOST / "socket", 0, uid)
    os.chmod(HOST / "socket", 0o750)
    backend_env()
    if not LINK.is_symlink():
        LINK.symlink_to(HOST)


def backend_env():
    atomic(
        R / "backend.env",
        "".join(k + "=" + cfg[k] + "\n" for k in KEYS + DIRECTORY_KEYS if cfg.get(k)),
    )


def check_profile():
    legacy = PROFILE / "90-qzym-ssh.sh"
    saved = PROFILE / "90-qzym-ssh.sh.qzym-original"
    if os.path.lexists(legacy):
        check(
            not legacy.is_symlink() and legacy.is_file()
            and legacy.read_bytes() == (SCRIPT / "legacy-profile.txt").read_bytes()
            and not os.path.lexists(saved),
            f"已有自定义或重复的登录钩子，保留原文件，请先核对 {legacy} 和 {saved}",
        )
    return legacy, saved


def install_profile():
    legacy, saved = check_profile()
    hook = (SCRIPT / "record.sh").read_text()
    migrate = legacy.exists()
    if migrate:
        legacy.rename(saved)
    try:
        atomic(PROFILE / "qzym-ssh.sh", hook, 0o644)
    except OSError:
        if migrate:
            saved.rename(legacy)
        raise
    if migrate:
        print("已保留原登录面板钩子", saved)


def system():
    missing = [
        pkg
        for pkg, exe in [
            ("tlog", "tlog-rec"),
            ("auditd", "auditctl"),
            ("cron", "crontab"),
            ("sudo", "sudo"),
        ]
        if not shutil.which(exe)
    ]
    if missing:
        cmd("apt-get", "update")
        cmd("apt-get", "install", "-y", *missing)
    cmd("systemctl", "enable", "--now", "auditd")
    rules = [
        "-a always,exit -F arch=b64 -S execve,execveat -F auid!=unset -k qzym_exec",
        "-w /etc/ssh -p wa -k qzym_file",
        "-w /etc/sudoers -p wa -k qzym_file",
    ]
    f = Path("/etc/audit/rules.d/85-qzym-ssh.rules")
    atomic(f, "\n".join(rules) + "\n")
    current = out("auditctl", "-l")
    for rule in rules:
        ident = rule.split()[1] if rule.startswith("-w") else "qzym_exec"
        if not any(ident in line and "qzym_" in line for line in current.splitlines()):
            cmd("auditctl", *shlex.split(rule))
    install_profile()
    atomic(
        Path("/usr/local/sbin/qzym-ai-access"),
        (SCRIPT / "ai-access.sh").read_text(),
        0o700,
    )
    for unit in SCRIPT.glob("qzym-ssh-*.*"):
        content = unit.read_text().replace(
            "[Service]", "[Service]\nEnvironment=QZYM_GID=27183"
        )
        atomic(Path("/etc/systemd/system") / unit.name, content, 0o644)
    cmd("systemctl", "daemon-reload")
    cmd(
        "systemctl",
        "enable",
        "qzym-ssh-agent.service",
        "qzym-ssh-expire.service",
        "qzym-ssh-expire.timer",
    )
    cmd("systemctl", "start", "qzym-ssh-expire.timer")
    cmd("systemctl", "restart", "qzym-ssh-agent")


def agent_check():
    for _ in range(15):
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(10)
                s.connect(str(LINK / "socket/agent.sock"))
                s.sendall(b'{"op":"overview"}\n')
                result = json.load(s.makefile())
                check("data" in result, "Agent 健康检查失败")
                print("Agent 正常", result["data"]["health"])
                return
        except OSError:
            time.sleep(1)
    raise RuntimeError("无法连接 Agent")


def publish(web):
    site = Path(cfg["SITE"])
    site.mkdir(parents=True, exist_ok=True)
    assets = site / "assets"
    check(not assets.is_symlink(), "站点 assets 不能是链接")
    assets.mkdir(exist_ok=True)
    os.chmod(assets, 0o755)
    for item in (web / "assets").iterdir():
        dst = assets / item.name
        check(
            not dst.is_symlink() and (not dst.exists() or sha(dst) == sha(item)),
            "静态资源名称冲突",
        )
        if not dst.exists():
            shutil.copyfile(item, dst)
            os.chmod(dst, 0o644)
    atomic(site / "index.html", (web / "index.html").read_text(), 0o644)
    atomic(site / ".qzym-managed", "qzym-ssh\n")


def build(release):
    folder = R / "releases" / release
    folder.mkdir()
    shutil.copytree(
        BASE / "qzym-ssh-backend/agent",
        folder / "agent",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    web = folder / "web"
    web.mkdir()
    cmd(
        "docker",
        "run",
        "--rm",
        "-v",
        str(BASE / "qzym-ssh-frontend") + ":/src:ro",
        "-v",
        str(BASE / "qzym-ssh-backend/src/transcript.ts")
        + ":/qzym-ssh-backend/src/transcript.ts:ro",
        "-v",
        str(web) + ":/output",
        "node:24-bookworm-slim",
        "sh",
        "-ec",
        "mkdir /work; cd /work; cp -r /src/src /src/*.ts /src/*.json /src/index.html .; npm ci --no-audit; npm run build; cp -r dist/. /output/",
    )
    check((web / "index.html").stat().st_size > 0, "前端构建失败")
    compose(release, "build", "backend")
    check_backend_image(release)


def check_backend_image(release):
    """Exercise module loading and initialization before touching the running release."""
    uid = cfg["APP_ID"]
    print("检查新版后端镜像", release, "运行 UID", uid, flush=True)
    cmd(
        "docker", "run", "--rm", "--network", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
        "--user", uid + ":" + uid, "--env-file", R / "backend.env",
        NAME + ":" + release, "node", "--input-type=module", "-e",
        "import {build} from './src/server.js';"
        "const {db,io}=build(process.env,undefined,':memory:');"
        "await io.close();db.close();",
    )


def save_failure(release):
    """Persist diagnostics before Compose replaces the failed container."""
    try:
        result = subprocess.run(
            ["docker", "logs", "--tail", "100", NAME],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            errors="replace", timeout=10,
        )
        path = R / ("backend-failure-" + release + ".log")
        message = result.stdout
        for key in ("CLIENT_SECRET", "M2M_SECRET", "SESSION_SECRET"):
            if cfg.get(key):
                message = message.replace(cfg[key], "[已隐藏]")
        atomic(path, message)
        print("后端启动日志已保存至", path, flush=True)
    except Exception as exc:
        print("未能保存启动日志", exc, flush=True)


def activate(release, *, rollback=False):
    folder = R / "releases" / release
    OPT.mkdir(exist_ok=True)
    # Login helpers run unprivileged. Agent sources stay private (0600).
    OPT.chmod(0o711)
    for name in ("dashboard.py", "recorder.py"):
        helper = folder / "agent" / name
        # Pre-integration releases and backups do not contain these helpers.
        if not helper.exists():
            helper = SCRIPT.parent / "qzym-ssh-backend" / "agent" / name
        atomic(OPT / name, helper.read_text(), 0o644)
    for name in ("agent.py", "access.py"):
        atomic(OPT / name, (folder / "agent" / name).read_text())
    activity = folder / "agent/activity.py"
    if activity.exists():
        atomic(OPT / "activity.py", activity.read_text())
    system()
    agent_check()
    try:
        compose(release, "up", "-d", "--no-build", "--wait", "--wait-timeout", "100")
    except Exception:
        save_failure(release)
        raise
    publish(folder / "web")
    atomic(ACTIVE, release)
    atomic(
        CONF, "".join(k + "=" + v + "\n" for k, v in dict(cfg, RELEASE=release).items())
    )
    if rollback:
        print("已恢复旧版本", release, "本次更新未生效", flush=True)
    else:
        print("发布成功", release, cfg["ORIGIN"], "反向代理配置见 ops/openresty.conf")


def backup():
    release = ACTIVE.read_text()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = BACK / ("qzym-ssh-" + stamp + ".tar.gz")
    check(not target.exists(), "备份文件已存在")
    image = out("docker", "inspect", "-f", "{{.Image}}", NAME)
    tag = NAME + ":" + release
    check(
        out("docker", "image", "inspect", "-f", "{{.Id}}", tag) == image,
        "运行镜像与发布标签不一致",
    )
    size = int(out("docker", "image", "inspect", "-f", "{{.Size}}", image))
    check(
        shutil.disk_usage(R).free
        > 3
        * (
            size
            + (DATA / "main.db").stat().st_size
            + (HOST / "events.db").stat().st_size
        )
        + 128 * 1024**2,
        "备份空间不足",
    )
    with tempfile.TemporaryDirectory(dir=R) as tmp:
        base = Path(tmp) / "snapshot"
        base.mkdir()
        counts = {}
        for name in TABLES:
            counts[name] = snapshot(
                (DATA if name == "main.db" else HOST) / name, base / name
            )
        shutil.copyfile(CONF, base / "config.env")
        shutil.copyfile(BASE / "docker-compose.yml", base / "compose.yml")
        for name in ("agent", "web"):
            shutil.copytree(R / "releases" / release / name, base / name)
        cmd("docker", "image", "save", "-o", base / "image.tar", tag)
        archive = Path(tmp) / "backup.tar.gz"
        pack(
            base,
            archive,
            dict(
                image=image,
                release=release,
                time=stamp,
                counts=counts,
                git=out("git", "rev-parse", "HEAD", ok=False),
            ),
        )
        verify(archive, Path(tmp) / "verify")
        digest = sha(archive)
        archive.replace(target)
        atomic(Path(str(target) + ".sha256"), digest + "  " + target.name + "\n")
        print("备份完成", target, digest)


def choose():
    items = sorted(BACK.glob("*.tar.gz"), reverse=True)
    check(items, "未找到备份包")
    if len(items) == 1:
        return items[0]
    for i, p in enumerate(items, 1):
        print(i, p.name, p.stat().st_size, "bytes", time.ctime(p.stat().st_mtime))
    n = int(input("备份编号: "))
    check(1 <= n <= len(items), "编号错误")
    return items[n - 1]


def restore(path, verify_only):
    global cfg
    with tempfile.TemporaryDirectory(dir=R) as tmp:
        folder = Path(tmp) / "verified"
        m = verify(path, folder)
        print("校验通过", m["release"], m["arch"], m["counts"])
        if verify_only:
            return
        check(
            not any(f.exists() for f in [ACTIVE, CONF, DATA, HOST, R / "releases"]),
            "目标已有配置或数据，拒绝覆盖",
        )
        cfg = load(folder / "config.env")
        if (
            cfg.get("PANEL_NETWORK") == "1"
            and "1panel-network"
            not in out("docker", "network", "ls", "--format", "{{.Name}}").splitlines()
        ):
            cfg["PANEL_NETWORK"] = "0"
            print("未检测到旧面板网络，已切换到回环地址")
        if not Path(cfg["SITE"]).is_dir():
            cfg["SITE"] = (
                input("新站点根目录（回车沿用 " + cfg["SITE"] + "）: ").strip()
                or cfg["SITE"]
            )
        preflight(True)
        release = m["release"]
        tag = NAME + ":" + release
        existing = out("docker", "image", "inspect", "-f", "{{.Id}}", tag, ok=False)
        check(not existing or existing == m["image"], "同名镜像冲突")
        if m["arch"] == platform.machine():
            cmd("docker", "load", "-i", folder / "image.tar")
            check(
                out("docker", "image", "inspect", "-f", "{{.Id}}", tag) == m["image"],
                "镜像 ID 不匹配",
            )
        else:
            check(not existing, "请先处理同名镜像")
            cmd("docker", "build", "-t", tag, "qzym-ssh-backend")
        atomic(CONF, "".join(k + "=" + v + "\n" for k, v in cfg.items()))
        prepare()
        for name in TABLES:
            dest = (DATA if name == "main.db" else HOST) / name
            shutil.copyfile(folder / name, dest)
            if name == "main.db":
                os.chown(dest, 27183, 27183)
        dest = R / "releases" / release
        dest.mkdir()
        for name in ("agent", "web"):
            shutil.copytree(folder / name, dest / name)
        atomic(R / "pending", release)
        activate(release)
        (R / "pending").unlink()


def main(action, *args):
    global cfg
    if "--help" in args:
        print(HELP)
        return
    verify_only = action == "restore" and args[:1] == ("--verify",)
    mode = args[0] if args else ("update" if ACTIVE.exists() else "init")
    check(sys.version_info >= (3, 11), "需要 Python 3.11+")
    if not verify_only:
        check(os.geteuid() == 0, "请在宿主机使用 root 执行")
        check(
            all(shutil.which(x) for x in ("docker", "git", "systemctl")),
            "请安装 Git、Docker Engine 和 Compose V2，并使用 systemd",
        )
        cmd("docker", "compose", "version")
        cmd("docker", "info", capture=True)
    if action == "deploy" and mode == "update":
        check(ACTIVE.exists(), "尚未部署")
        check(not out("git", "status", "--porcelain"), "工作区有修改，停止更新")
        check(
            out("git", "remote", "get-url", "origin").startswith(
                ("https://github.com/", "git@github.com:")
            ),
            "请检查 GitHub origin",
        )
        cmd("git", "pull", "--ff-only")
        os.set_inheritable(lock.fileno(), True)
        os.execv(
            sys.executable,
            [
                sys.executable,
                "-I",
                "ops/manage.py",
                "deploy",
                "publish",
                "--locked",
                str(lock.fileno()),
            ],
        )
    if action == "restore":
        values = args[1:] if verify_only else args
        check(len(values) <= 1, HELP)
        return restore(Path(values[0]) if values else choose(), verify_only)
    if action == "backup":
        return backup()
    check(mode in ("init", "publish", "start", "status", "directory"), HELP)
    if mode == "init":
        check(not ACTIVE.exists(), "已部署，请执行 bash deploy.sh")
        check(
            not (DATA / "main.db").exists() or (R / "pending").exists(),
            "检测到已有数据库，停止初始化",
        )
        if not CONF.exists():
            config()
    cfg = load(CONF)
    if mode == "directory":
        check(ACTIVE.exists(), "请先完成部署")
        cfg["M2M_ID"] = input("Logto 机器应用 ID: ").strip()
        cfg["M2M_SECRET"] = getpass.getpass("机器应用密钥: ").strip()
        cfg["M2M_SCOPE"] = (
            input("Management API scope [read:users]: ").strip() or "read:users"
        )
        validate(cfg)
        atomic(CONF, "".join(k + "=" + v + "\n" for k, v in cfg.items()))
        backend_env()
        return compose(
            ACTIVE.read_text(), "up", "-d", "--no-build", "--force-recreate", "--wait"
        )
    validate(cfg)
    if mode in ("start", "status"):
        release = ACTIVE.read_text()
        if mode == "start":
            cmd("systemctl", "start", "qzym-ssh-agent", "qzym-ssh-expire.timer")
            compose(release, "up", "-d", "--no-build", "--wait")
        compose(release, "ps")
        return agent_check()
    old = ACTIVE.read_text() if ACTIVE.exists() else None
    pending = R / "pending"
    preflight(not old and not pending.exists())
    prepare()
    if pending.exists() and not old:
        activate(pending.read_text())
        pending.unlink()
        return
    release = secrets.token_hex(6)
    build(release)
    if old:
        snap = R / "rollback"
        snap.mkdir(exist_ok=True)
        snapshot(DATA / "main.db", snap / "main.db")
        atomic(snap / "previous", old)
    atomic(pending, release)
    try:
        activate(release)
    except Exception:
        if old:
            print("更新失败，尝试切回上个版本", old)
            activate(old, rollback=True)
            pending.unlink(missing_ok=True)
        raise
    pending.unlink()


if __name__ == "__main__":
    try:
        if "--help" in sys.argv:
            print(HELP)
            sys.exit()
        import fcntl

        os.umask(0o077)
        R.mkdir(exist_ok=True)
        if sys.argv[1:4] == ["deploy", "publish", "--locked"]:
            lock = os.fdopen(int(sys.argv[4]), "a")
        else:
            lock = (R / "ops.lock").open("a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main(*sys.argv[1:])
    except BlockingIOError:
        sys.exit("已有运维任务正在运行")
    except Exception as e:
        sys.exit("操作中止: " + str(e))
