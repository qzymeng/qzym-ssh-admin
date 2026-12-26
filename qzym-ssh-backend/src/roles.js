import { randomUUID } from "node:crypto";

export const catalog = [
  [
    "主机与会话",
    [
      ["overview", "运行概览与登录趋势"],
      ["sessions", "查看会话与进程"],
      ["disconnect", "断开普通会话", "sessions"],
      ["root", "断开 root 会话", "disconnect", true],
      ["hostAccounts", "查看主机账号"],
      ["removeAccount", "移除本地主机账号", "hostAccounts", true],
      ["purgeAccount", "彻底清理账号及文件", "removeAccount", true],
    ],
  ],
  [
    "录像与审计",
    [
      ["frames", "实时旁观与录像回放"],
      ["export", "导出录像", "frames", true],
      ["history", "查看审计记录"],
      ["exportHistory", "导出审计记录", "history", true],
      ["operations", "查看操作日志"],
    ],
  ],
  [
    "临时授权",
    [
      ["access", "查看授权与账号状态"],
      ["on", "创建普通账号", "access", true],
      ["on-admin", "授予 sudo 权限", "access", true],
      ["customName", "自定义用户名", "access", true],
      ["reuseAccount", "重新授权保留账号", "access", true],
      ["batchGrant", "批量创建账号", "access", true],
      ["extend", "延长授权", "access"],
      ["reset", "重置临时密码", "access", true],
      ["off", "回收授权", "access"],
    ],
  ],
  [
    "系统设置",
    [
      ["settings", "查看系统与录制设置"],
      ["policy", "修改录制与清理策略", "settings", true],
      ["loginDisplay", "管理 SSH 登录显示", "settings", true],
      ["clean", "执行数据清理", "settings", true],
      ["check", "检查管理数据库", "settings"],
    ],
  ],
  [
    "用户与权限",
    [
      ["members", "查看用户与角色"],
      ["assign", "分配成员角色", "members", true],
      ["manage", "管理角色权限", "assign", true],
    ],
  ],
].map(([title, items]) => ({
  title,
  items: items.map(([key, label, requires, risk]) => ({
    key,
    label,
    requires,
    risk,
  })),
}));

const permissions = catalog.flatMap((group) => group.items);
const all = permissions.map((p) => p.key);
export function canAssign(rights, target) {
  return (
    rights.includes("assign") &&
    (rights.includes("manage") || target.every((key) => rights.includes(key)))
  );
}
const defaults = new Map([
  ["admin", ["管理员", all]],
  ["operator", ["运维员", ["overview", "sessions", "disconnect"]]],
  [
    "auditor",
    [
      "审计员",
      ["overview", "sessions", "frames", "export", "history", "operations"],
    ],
  ],
  ["viewer", ["观察员", ["overview", "sessions"]]],
]);
function validate(input) {
  if (
    !Array.isArray(input) ||
    !input.length ||
    input.length > all.length ||
    input.some((p) => !all.includes(p))
  )
    throw Error("请选择有效的权限");
  if (
    input.some((k) =>
      ["batchGrant", "customName", "reuseAccount"].includes(k),
    ) &&
    !input.some((k) => k === "on" || k === "on-admin")
  )
    throw Error("重新授权、自定义用户名和批量创建需先选择一种账号创建权限");
  for (const item of permissions) {
    if (
      input.includes(item.key) &&
      item.requires &&
      !input.includes(item.requires)
    )
      throw Error("请先启用「" + item.label + "」的前置权限");
  }
  return all.filter((key) => input.includes(key));
}

export function roleStore(db) {
  db.exec(`CREATE TABLE IF NOT EXISTS roles(
    id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE NOT NULL,
    grants TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1
  )`);
  const seed = db.prepare(
    "INSERT OR IGNORE INTO roles(id,name,grants) VALUES(?,?,?)",
  );
  for (const [id, [name, grants]] of defaults)
    seed.run(id, name, JSON.stringify(grants));
  // Do not expand any delegated role when upgrading the old single-account model.
  if (db.prepare("PRAGMA user_version").get().user_version < 4) {
    const grants = JSON.parse(
      db.prepare("SELECT grants FROM roles WHERE id='admin'").get().grants,
    );
    if (grants.some((key) => key === "on" || key === "on-admin")) {
      db.prepare("UPDATE roles SET grants=? WHERE id='admin'").run(
        JSON.stringify([...new Set([...grants, "customName", "batchGrant"])]),
      );
    }
    db.exec("PRAGMA user_version=4");
  }
  const read = db.prepare("SELECT * FROM roles WHERE id=?");
  const version = db.prepare("PRAGMA user_version").get().user_version;
  if (version < 8) {
    const previous = JSON.parse(read.get("admin").grants);
    const added = ["exportHistory"];
    if (version < 7) added.push("loginDisplay");
    if (version < 6) added.push("reuseAccount", "purgeAccount");
    if (version < 5)
      added.push("hostAccounts", "removeAccount");
    // Only migrate an unrestricted built-in administrator. Respect narrowed roles.
    if (
      all.every((key) => added.includes(key) || previous.includes(key)) &&
      added.some((key) => !previous.includes(key))
    ) {
      db.prepare(
        "UPDATE roles SET grants=?,revision=revision+1 WHERE id='admin'",
      ).run(JSON.stringify(all));
    }
    db.exec("PRAGMA user_version=8");
  }
  const removeSessions = db.prepare(
    "DELETE FROM sessions WHERE json_extract(body,'$.user') IN (SELECT id FROM members WHERE role=?)",
  );
  function list() {
    return db
      .prepare(
        "SELECT roles.*, (SELECT count(*) FROM members WHERE role=roles.id) AS count FROM roles ORDER BY rowid",
      )
      .all()
      .map(({ id, name, grants, count, revision }) => ({
        id,
        name,
        count,
        revision,
        permissions: JSON.parse(grants),
        defaults: defaults.get(id)?.[1],
      }));
  }
  function save(actor, body, log) {
    const { id, name, permissions: input, revision, remove } = body;
    const previous =
      id !== undefined && typeof id === "string" ? read.get(id) : null;
    if (id !== undefined && (!previous || previous.revision !== revision))
      throw Error("角色已变更，请刷新后重试");
    const key = previous?.id ?? "custom-" + randomUUID();
    let action;
    if (remove === true) {
      if (!previous || defaults.has(key)) throw Error("不能删除内置角色");
      if (db.prepare("SELECT 1 FROM members WHERE role=?").get(key))
        throw Error("请先将该角色的用户转到其他角色");
      db.prepare("DELETE FROM roles WHERE id=?").run(key);
      action = "删除";
    } else {
      const grants = validate(input);
      if (
        typeof name !== "string" ||
        !name.trim() ||
        name.trim().length > 24 ||
        /[\x00-\x1f\x7f]/.test(name) ||
        name.trim() === "禁止访问"
      )
        throw Error("请输入 1 至 24 字的有效角色名");
      if (defaults.has(key) && name !== previous.name)
        throw Error("内置角色名称不可修改");
      if (
        db
          .prepare("SELECT 1 FROM roles WHERE name=? AND id<>?")
          .get(name.trim(), key)
      )
        throw Error("角色名已存在");
      if (
        previous &&
        !grants.includes("manage") &&
        db
          .prepare("SELECT 1 FROM members WHERE id=? AND role=?")
          .get(actor, key)
      )
        throw Error("不能移除自己所在角色的权限管理能力，请由其他管理员操作");
      if (previous) {
        db.prepare(
          "UPDATE roles SET name=?,grants=?,revision=revision+1 WHERE id=?",
        ).run(name.trim(), JSON.stringify(grants), key);
        removeSessions.run(key);
        action = "修改";
      } else {
        seed.run(key, name.trim(), JSON.stringify(grants));
        action = "创建";
      }
    }
    log.run(
      actor,
      "permissions",
      JSON.stringify({
        action,
        id: key,
        previous: previous?.name,
        before: previous ? JSON.parse(previous.grants) : [],
        name: remove === true ? undefined : name,
        after: remove === true ? [] : input,
      }),
      "成功",
    );
    return key;
  }
  return {
    list,
    save,
    exists: (id) => typeof id === "string" && !!read.get(id),
  };
}
