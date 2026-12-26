import { pipeline } from "node:stream/promises";

const labels = new Map(
  Object.entries({
    success: "登录成功",
    failed: "登录失败",
    logout: "退出",
    exec: "程序执行",
    file: "文件审计",
    grant: "临时授权",
    account: "主机账号",
  }),
);

function csv(...cells) {
  return (
    cells
      .map((v) => {
        let value = String(v ?? "").replace(/[\x00-\x1f\x7f]/g, " ");
        if (/^\s*[=+\-@＝＋－＠]/u.test(value)) value = "\t" + value;
        return '"' + value.replaceAll('"', '""') + '"';
      })
      .join(",") + "\r\n"
  );
}

async function* generate(call, filters, clock, zone, snapshot, check) {
  const { total, until } = snapshot;
  let last = -1,
    after = 0,
    count = 0;
  yield (
    "\uFEFF" +
    csv(
      "时间 (" + zone + ")",
      "账号",
      "事件",
      "操作摘要",
      "工作目录",
      "目标文件",
      "审计会话",
      "终端",
      "进程号",
      "父进程号",
      "程序路径",
      "登录 UID",
      "有效 UID",
      "系统调用成功",
      "系统调用返回值",
      "事件编号",
    )
  );
  while (count < total) {
    check();
    const rows = await call("history_export", {
      ...filters,
      until,
      last,
      after,
    });
    check();
    if (!rows.length || count + rows.length > total)
      throw Error("审计记录已变更，请重新导出");
    let chunk = "";
    for (const row of rows) {
      if (
        row.id > until ||
        row.ts < last ||
        (row.ts === last && row.id <= after)
      )
        throw Error("审计记录顺序异常");
      after = row.id;
      last = row.ts;
      const a = row.audit ?? {};
      chunk += csv(
        clock.format(row.ts * 1000),
        row.user,
        labels.get(row.type) ?? row.type,
        row.detail,
        a.cwd,
        a.path,
        a.ses,
        a.tty,
        a.pid,
        a.ppid,
        a.exe,
        a.auid,
        a.euid,
        a.success,
        a.exit,
        row.id,
      );
    }
    count += rows.length;
    yield chunk;
  }
}

export async function exportHistory(req, res, call, db, log, valid) {
  const check = () => {
    const rights = valid(req.session)?.permissions;
    if (
      res.destroyed ||
      !rights?.includes("history") ||
      !rights.includes("exportHistory") ||
      !db
        .prepare("SELECT 1 FROM sessions WHERE id=? AND expires>unixepoch()")
        .get(req.sessionID)
    )
      throw Error("登录已过期或权限已变更");
  };
  check();
  const {
    zone = "UTC",
    user = "",
    type = "",
    ai = "",
    ses = "",
    q = "",
    start = 0,
    end = 9999999999,
  } = req.body;
  if (
    ![user, type, ai, ses, q, zone].every(
      (v) => typeof v === "string" && v.length <= 160,
    ) ||
    (type && !labels.has(type)) ||
    !["", "1"].includes(ai) ||
    (ses && (!user || !/^\d{1,10}$/.test(ses))) ||
    ![start, end].every(
      (v) => Number.isSafeInteger(v) && v >= 0 && v <= 9999999999,
    ) ||
    end < start
  )
    throw Error("导出筛选条件无效");
  const clock = new Intl.DateTimeFormat("sv-SE", {
    timeZone: zone,
    dateStyle: "short",
    timeStyle: "medium",
  });
  const filters = { user, type, ai, ses, q, start, end };
  const { lastInsertRowid } = log.run(
    req.session.user,
    "exportHistory",
    JSON.stringify({ ...filters, q: q ? "已筛选" : "" }),
    "导出中",
  );
  const mark = (result) =>
    db
      .prepare("UPDATE operations SET result=? WHERE id=?")
      .run(result, lastInsertRowid);
  try {
    const snapshot = await call("history_snapshot", filters);
    check();
    if (!snapshot.total) throw Error("当前筛选范围内没有可导出的审计记录");
    const target = /^[a-zA-Z0-9_-]+$/.test(user) ? user : ai ? "ai" : "all";
    res.set(
      "Content-Disposition",
      'attachment; filename="audit-' + target + "-" + Date.now() + '.csv"',
    );
    res.set("Content-Type", "text/csv; charset=utf-8");
    res.set("Cache-Control", "no-store");
    await pipeline(generate(call, filters, clock, zone, snapshot, check), res);
    mark("成功 · " + snapshot.total + " 条");
  } catch (err) {
    mark("失败或中断");
    if (res.destroyed || res.headersSent) return res.destroy();
    throw err;
  }
}
