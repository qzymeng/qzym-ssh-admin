"""Self-contained snapshots. Decode only known regular files into a fresh directory."""

import gzip, hashlib, json, platform, re, shutil, sqlite3, tarfile
from pathlib import Path

REQUIRED = {
    "main.db",
    "events.db",
    "config.env",
    "image.tar",
    "compose.yml",
    "web/index.html",
    "agent/agent.py",
    "agent/access.py",
}
TABLES = {"main.db": ["operations"], "events.db": ["events", "frames", "state"]}


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate(path):
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        check(db.execute("PRAGMA integrity_check").fetchone() == ("ok",), "数据库损坏")
        return {
            name: db.execute("SELECT COUNT(*) FROM " + name).fetchone()[0]
            for name in TABLES[path.name]
        }


def snapshot(src, target):
    check(src.is_file(), "数据库缺失")
    with (
        sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True) as db,
        sqlite3.connect(target) as out,
    ):
        db.backup(out, pages=1024)
        if target.name == "main.db":
            out.execute("DELETE FROM sessions")
            out.commit()
        else:
            out.execute("DELETE FROM state WHERE name='cursor'")
            out.commit()
        out.execute("PRAGMA journal_mode=DELETE")
    return validate(target.resolve())


def pack(base, output, metadata):
    files = {}
    for entry in base.rglob("*"):
        check(not entry.is_symlink(), "备份不允许链接")
        if entry.is_file():
            files[entry.relative_to(base).as_posix()] = sha(entry)
    check(REQUIRED <= files.keys(), "备份缺少关键文件")
    manifest = dict(
        metadata,
        version=1,
        arch=platform.machine(),
        sqlite=sqlite3.sqlite_version,
        files=files,
    )
    (base / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf8"
    )
    with tarfile.open(output, "x:gz", compresslevel=3) as tar:
        for name in ["manifest.json", *files]:
            tar.add(base / name, arcname=name, recursive=False)


def verify(path, dest):
    side = Path(str(path) + ".sha256")
    if side.exists():
        check(side.read_text().split()[0] == sha(path), "外部 SHA-256 不匹配")
    dest.mkdir(mode=0o700)
    with gzip.open(path, "rb") as stream:
        while stream.read(1024 * 1024):
            pass
    with tarfile.open(path, "r:gz") as tar:
        seen = set()
        for member in tar:
            name = member.name
            check(
                member.isreg()
                and not member.issparse()
                and name not in seen
                and (
                    name in REQUIRED
                    or name in ("agent/dashboard.py", "agent/recorder.py", "agent/activity.py")
                    or name == "manifest.json"
                    or re.fullmatch(r"web/assets/[A-Za-z0-9_.-]+", name)
                )
                and name.split("/")[-1] not in (".", ".."),
                "非法或重复归档项 " + name,
            )
            check(
                member.size < shutil.disk_usage(dest).free - 32 * 1024**2,
                "校验磁盘空间不足",
            )
            seen.add(name)
            target = dest / name
            target.parent.mkdir(exist_ok=True)
            with tar.extractfile(member) as src, target.open("xb") as out:
                shutil.copyfileobj(src, out)
    check(REQUIRED <= seen and "manifest.json" in seen, "备份不完整")
    m = json.loads((dest / "manifest.json").read_text(encoding="utf8"))
    check(
        m["version"] == 1 and set(m["files"]) == seen - {"manifest.json"},
        "格式或清单不匹配",
    )
    for name, digest in m["files"].items():
        check(sha(dest / name) == digest, name + " SHA-256 校验失败")
    for name in TABLES:
        check(validate((dest / name).resolve()) == m["counts"][name], "记录数量不一致")
    check(
        re.fullmatch(r"[a-z0-9]{6,40}", m["release"])
        and re.fullmatch(r"sha256:[a-f0-9]{64}", m["image"]),
        "镜像元数据无效",
    )
    return m
