"""Time the real Agent on a disposable database. Run from the project root on Linux."""

import sqlite3, sys, tempfile
from contextlib import closing
from pathlib import Path
from statistics import median
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qzym-ssh-backend/agent"))
import access, agent


def run(root, size):
    agent.ROOT = access.ROOT = root
    agent.DB = root / "events.db"
    agent.FLAG = root / "record"
    if hasattr(agent, "dashboard"):
        agent.dashboard.DISPLAYS = root / "displays"
    agent.initialize()
    with closing(agent.connect()) as db, db:
        db.executemany(
            "INSERT INTO events(ts,type,user,detail) VALUES(?,?,?,?)",
            (
                (
                    1700000000 + i // 8,
                    "failed" if i % 5 else "success",
                    f"user{i % 113}",
                    "192.0.2.1 · publickey",
                )
                for i in range(size)
            ),
        )
    print(
        f"SQLite {sqlite3.sqlite_version}, {size} events, {agent.DB.stat().st_size} bytes"
    )
    for kind in ("", "failed"):
        query = dict(type=kind, q="", offset="0")
        expected = [i + 1 for i in range(size - 1, -1, -1) if not kind or i % 5][:200]
        times = []
        for _ in range(10):
            start = perf_counter()
            rows = agent.dispatch("history", query)
            times.append((perf_counter() - start) * 1000)
            assert [r["id"] for r in rows] == expected
        print(f"{kind or 'all'} median of 9 after warmup: {median(times[1:]):.3f} ms")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory), int(sys.argv[1]) if len(sys.argv) > 1 else 300000)
