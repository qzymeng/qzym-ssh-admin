import test from "node:test";
import assert from "node:assert/strict";
import { build } from "../src/server.js";
import { createHmac } from "node:crypto";
import WebSocket from "ws";
const env = {
  ORIGIN: "https://ssh.qzym.top",
  ISSUER: "https://login.example/oidc",
  CLIENT_ID: "app",
  CLIENT_SECRET: "test",
  ADMINS: "admin",
  SESSION_SECRET: "x".repeat(48),
};
test("require HTTPS and private config", () => {
  assert.throws(() =>
    build({ ...env, ORIGIN: "http://test" }, null, ":memory:"),
  );
});
test("deny visitors, enforce origin, whitelist and expiry, omit passwords from operations", async (t) => {
  let calls = 0;
  let unavailable = false;
  const { server, db, io } = build(
    env,
    async (op, data) => {
      calls++;
      if (unavailable) throw Error("Agent offline");
      if (op === "history_snapshot") {
        assert.equal(data.user, "ai-002");
        assert.equal(data.ses, "44");
        assert.equal(data.offset, undefined);
        return { total: 201, until: 201 };
      }
      if (op === "history_export") {
        assert.equal(data.until, 201);
        assert.equal(data.user, "ai-002");
        assert.equal(data.ses, "44");
        return Array.from({length: Math.min(200, 201-data.after)}, (_,i) => ({
          id: data.after+i+1, ts: 100, type:"exec", user:"ai-002",
          detail:'=test,"data"', audit:{ses:"44",cwd:"/tmp/工作",tty:"(none)"}
        }));
      }
      if (op === "snapshot") {
        if (data.rec === "missing") throw Error("录像已被清理");
        return {
          rec: data.rec,
          user: "root",
          sid: "7",
          start: 0,
          duration: 101000,
          active: true,
          total: 101,
          until: 101,
        };
      }
      if (op === "export_frames") {
        assert.equal(data.until, 101);
        const build = /^build-(\d+)-(finished|pending)$/.exec(data.rec);
        if (build) {
          const steps = Number(build[1]);
          const suffix = build[2] === "finished" ? " FINISHED" : "";
          return Array.from({ length: Math.min(100, 101 - data.after) }, (_, i) => {
            const id = data.after + i + 1;
            const output = id < 101 - steps ? "normal" :
              id === 101 - steps ? "[+] Building 1.0s (2/2)" + suffix :
              " => exporting step " + id + " 0.2s";
            return { id, pos: id, output: output + "\n", timing: "" };
          });
        }
        if (data.rec === "multi") {
          const special = new Map([
            [1, "[+] Building 1.1s (13/13) FINISHED"],
            [2, " => exporting to image 0.3s"],
            [3, "[+] up 0/2"],
            [4, "⠋ Container db Starting 0.0s"],
            [97, "✔ Container db Started 5.0s"],
            [98, "⠋ Container api Waiting 6.1s"],
            [99, ""],
            [100, "  "],
            [101, "✔ Container api Healthy 6.2s"],
          ]);
          return Array.from(
            { length: Math.min(100, 101 - data.after) },
            (_, i) => {
              const id = data.after + i + 1;
              return {
                id,
                pos: id * 1000,
                timing: "",
                output:
                  (special.get(id) ??
                    (id % 2 ? "" : "⠋ Container api Waiting 5.0s")) + "\r\n",
              };
            },
          );
        }
        return Array.from(
          { length: Math.min(100, 101 - data.after) },
          (_, idx) => {
            const id = data.after + idx + 1;
            return {
              id,
              pos: id * 1000,
              timing: "",
              output:
                id === 1
                  ? "<script>alert('bad')</script>\r\n"
                  : id === 101
                    ? "✔ Container test Healthy 101.0s\r\nlast"
                    : "⠋ Container test Waiting " + id + ".0s\r\n",
            };
          },
        );
      }
      if (op === "overview")
        return {
          sessions: [{ user: "root", ip: "private" }],
          account: { exists: true },
          sshUsers: ["root"],
          records: [{ rec: "test" }],
          policy: { record: true },
          trends: [],
          health: { ssh: "active" },
        };
      if (op === "hostAccounts") return [{ username: "demo", uid: 1002 }];
      if (op === "loginDisplay" || op === "setLoginDisplay") return data;
      if (op === "purgeAccount") {
        assert.deepEqual(data, {
          username: "demo",
          uid: 1002,
          confirm: "demo",
          archived: true,
        });
        return { ok: true };
      }
      if (op === "removeAccount") {
        assert.deepEqual(data, {
          username: "demo",
          uid: 1002,
          confirm: "demo",
        });
        return { ok: true };
      }
      if (op === "grant.reset") return { allowAdmin: data.allowAdmin };
      if (op === "grant.on")
        return {
          credentials: [{ username: "ai-001", password: "no-log" }],
          leases: [{ id: "a".repeat(32), username: "ai-001", mode: "on" }],
          names: data.usernames,
        };
      return {};
    },
    ":memory:",
  );
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => {
    io.close();
    db.close();
  });
  const url = "http://127.0.0.1:" + server.address().port;
  assert.equal((await fetch(url + "/healthz")).status, 200);
  assert.equal((await fetch(url + "/api/overview")).status, 401);
  const sid = "fixture";
  const cookie =
    "__Host-qzym-ssh=" +
    encodeURIComponent(
      "s:" +
        sid +
        "." +
        createHmac("sha256", env.SESSION_SECRET)
          .update(sid)
          .digest("base64")
          .replace(/=+$/, ""),
    );
  function login(user, deadline = Date.now() + 60000) {
    db.prepare(
      "INSERT OR REPLACE INTO sessions VALUES(?,unixepoch()+60,?)",
    ).run(
      sid,
      JSON.stringify({
        cookie: {
          expires: new Date(Date.now() + 60000),
          secure: true,
          path: "/",
        },
        user,
        logtoName: "原昵称",
        deadline,
      }),
    );
  }
  const request = (path, origin = env.ORIGIN, body) =>
    fetch(url + "/api/" + path, {
      headers: {
        cookie,
        origin,
        "x-forwarded-proto": "https",
        "content-type": "application/json",
      },
      method: path === "on" || body ? "POST" : "GET",
      body: JSON.stringify(body),
    });
  login("guest");
  assert.equal((await request("on")).status, 401);
  login("admin", 1);
  assert.equal((await request("on")).status, 401);
  login("admin");
  assert.equal((await request("on", "https://elsewhere.test")).status, 403);
  assert.equal(calls, 0);
  assert.equal((await request("overview")).status, 200);
  const stream = new WebSocket(
    url.replace("http:", "ws:") + "/socket.io/?EIO=4&transport=websocket",
    {
      headers: {
        Cookie: cookie,
        Origin: env.ORIGIN,
        "X-Forwarded-Proto": "https",
      },
    },
  );
  t.after(() => stream.terminate());
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(Error("WebSocket timeout")), 2500);
    stream.on("error", reject);
    stream.on("message", (packet) => {
      if (String(packet).startsWith("0")) stream.send("40");
      if (String(packet).startsWith("40")) {
        clearTimeout(timeout);
        resolve();
      }
    });
  });
  stream.close();
  assert.equal(
    (await (await request("on")).json()).credentials[0].password,
    "no-log",
  );
  assert.doesNotMatch(await (await request("operations")).text(), /no-log/);
  assert.equal(calls, 2);
  const post = (path, body) => request(path, env.ORIGIN, body);
  const auditQuery = {user:"ai-002",ses:"44",zone:"Asia/Shanghai",q:"private-search",offset:200};
  const csv = await post("exportHistory",auditQuery);
  assert.equal(csv.status,200);
  assert.match(csv.headers.get("content-disposition"), /audit-ai-002-\d+\.csv/);
  const lines = (await csv.text()).trimEnd().split("\r\n");
  assert.equal(lines.length,202);
  assert.match(lines[201], /08:01:40.*"\t=test,""data""".*\/tmp\/工作.*"201"$/);
  const operations = await (await request("operations")).text();
  assert.doesNotMatch(operations,/private-search/);
  assert.match(operations,/成功 · 201 条/);
  assert.equal((await post("exportHistory",{ses:"51"})).status,400);
  const display = { username: "root", uid: 0, mode: "text", text: "private-login-message\n$(id)" };
  assert.deepEqual(await (await request("loginDisplay?username=root")).json(), { username: "root" });
  assert.deepEqual(await (await post("loginDisplay", { ...display, path: "/tmp/x" })).json(), display);
  assert.doesNotMatch(await (await request("operations")).text(), /private-login-message/);
  for (const text of ["\x1b[0m", "a\rb", " ", "a".repeat(1501)])
    assert.equal((await post("loginDisplay", { ...display, text })).status, 400);
  const removal = {
    username: "demo",
    uid: 1002,
    confirm: "demo",
    force: true,
    removeHome: true,
  };
  const prior = calls;
  for (const uid of [-1, 0, 1, 999, 27183, 60001, 65534]) {
    for (const action of ["removeAccount", "purgeAccount"]) {
      const response = await post(action, { ...removal, uid, purge: true, archived: false });
      assert.equal(response.status, 403, action + "/" + uid);
    }
  }
  for (const [username, uid] of [
    ["root", 1002],
    ["demo", 0],
    ["demo", 27183],
    ["daemon", 1],
  ]) {
    assert.equal(
      (await post("removeAccount", { username, uid, confirm: username }))
        .status,
      403,
    );
  }
  assert.equal(
    (await post("removeAccount", { ...removal, confirm: "other" })).status,
    400,
  );
  assert.equal(
    (await post("removeAccount", { ...removal, username: "-r", confirm: "-r" }))
      .status,
    400,
  );
  assert.equal(calls, prior);
  unavailable = true;
  for (const [action, body] of [
    ["removeAccount", removal],
    ["purgeAccount", { ...removal, purge: true, archived: true }],
    ["on", { usernames: ["dev"] }],
    ["reset", { id: "b".repeat(32) }],
  ]) {
    const response = await post(action, { ...body, password: "never-store" });
    assert.equal(response.status, 400);
    const [entry] = await (await request("operations")).json();
    assert.equal(entry.action, action);
    assert.equal(entry.result, "失败或未确认");
    assert.doesNotMatch(entry.detail, /never-store/);
  }
  unavailable = false;
  assert.equal((await post("removeAccount", removal)).status, 200);
  assert.equal((await post("purgeAccount", removal)).status, 400);
  assert.equal(
    (await post("purgeAccount", { ...removal, purge: true, archived: true }))
      .status,
    200,
  );
  assert.equal(
    (
      await post("purgeAccount", {
        username: "root",
        uid: 0,
        confirm: "root",
        purge: true,
        archived: false,
      })
    ).status,
    403,
  );
  assert.ok(
    (await (await request("operations")).json()).some(
      (r) =>
        r.action === "removeAccount" &&
        r.result === "成功" &&
        JSON.parse(r.detail).uid === 1002,
    ),
  );
  assert.match(await (await request("operations")).text(), /ai-001/);
  assert.equal((await request("inspect?id=root")).status, 400);
  assert.equal((await request("inspect?id=" + "a".repeat(32))).status, 200);
  assert.equal((await post("on-admin", { usernames: ["test"] })).status, 400);
  for (const usernames of [
    [],
    Array(11).fill(""),
    ["../bad"],
    [null],
    ["-opt"],
  ])
    assert.equal((await post("on", { usernames })).status, 400);
  assert.deepEqual(
    (await (await post("on", { usernames: ["dev", ""] })).json()).names,
    ["dev", ""],
  );
  const exp = (format, rec = "0-session") =>
    post("export", { rec, format, zone: "UTC" });
  assert.equal((await exp("unknown")).status, 400);
  assert.equal((await exp("html", "missing")).status, 400);
  const raw = await exp("raw");
  assert.match(
    raw.headers.get("content-disposition"),
    /ssh_root_19700101_000000_raw\.txt/,
  );
  const rawText = await raw.text();
  assert.equal((rawText.match(/Waiting/g) || []).length, 99);
  assert.match(rawText, /\[00:01:41\] last/);
  assert.match(rawText, /快照截至/);
  const smart = await (await exp("smart")).text();
  assert.match(smart, /Healthy.*合并 100 行/);
  assert.doesNotMatch(smart, /Waiting/);
  const html = await (await exp("html")).text();
  assert.match(html, /&lt;script&gt;/);
  assert.doesNotMatch(html, /<script>/);
  assert.match(html, /<details><summary>.*Healthy/);
  assert.equal((html.match(/Waiting/g) || []).length, 99);
  assert.match(html, /last[\s\S]*<\/html>$/);
  const logs = await (await request("operations")).json();
  assert.equal(
    logs.filter((x) => x.action === "export" && x.result === "成功").length,
    3,
  );
  assert.ok(
    logs.some((x) => x.action === "export" && x.result === "失败或中断"),
  );
  const multi = await (await exp("smart", "multi")).text();
  assert.match(multi, /FINISHED/);
  assert.doesNotMatch(multi, /exporting to image|Waiting|Starting/);
  assert.match(multi, /\[00:01:37\] ✔ Container db Started/);
  assert.match(multi, /\[00:01:41\] ✔ Container api Healthy/);
  const multiHtml = await (await exp("html", "multi")).text();
  assert.match(
    multiHtml,
    /<summary>[^<]*<time>.*db Started.*<br>.*api Healthy/,
  );
  assert.match(multiHtml, /exporting to image/);
  assert.equal((multiHtml.match(/<details>/g) || []).length, 2);
  const multiRaw = await (await exp("raw", "multi")).text();
  assert.equal((multiRaw.match(/^\[\d\d:\d\d:\d\d\]/gm) || []).length, 101);
  for (const steps of [1, 2, 4, 50, 100]) {
    for (const state of ["finished", "pending"]) {
      const rec = "build-" + steps + "-" + state;
      for (const format of ["smart", "raw", "html"]) {
        const response = await exp(format, rec);
        assert.equal(response.status, 200);
        const content = await response.text();
        const omit = state === "finished" && format === "smart";
        assert.equal((content.match(/exporting step/g) || []).length, omit ? 0 : steps, rec + format);
        assert.equal((content.match(/normal/g) || []).length, 100 - steps);
      }
    }
  }
  assert.equal(
    (await post("role", { id: "guest", role: "auditor" })).status,
    200,
  );
  login("guest");
  assert.equal((await exp("smart")).status, 200);
  login("admin");
  assert.equal(
    (await post("role", { id: "admin", role: "disabled" })).status,
    400,
  );
  assert.equal(
    (await post("role", { id: "guest", role: "viewer" })).status,
    200,
  );
  login("guest");
  assert.equal((await exp("smart")).status, 403);
  for (const path of [
    "frames",
    "history",
    "inspect?id=" + "a".repeat(32),
    "hostAccounts",
    "members",
    "directory",
    "operations",
    "on",
  ]) {
    assert.equal((await request(path)).status, 403);
  }
  assert.equal(
    (await post("role", { id: "guest", role: "admin" })).status,
    403,
  );
  assert.equal((await post("nickname", { nickname: "甲" })).status, 200);
  assert.equal((await (await request("me")).json()).nickname, "甲");
  assert.equal((await post("nickname", { nickname: " " })).status, 200);
  const profile = await (await request("me")).json();
  assert.equal(profile.nickname, "");
  assert.equal(profile.logtoName, "原昵称");
  assert.equal((await request("roles")).status, 403);
  assert.equal(
    (await post("roles", { name: "越权", permissions: ["manage", "members"] }))
      .status,
    403,
  );
  login("admin");
  const { roles } = await (await request("roles")).json();
  const admin = roles.find((r) => r.id === "admin");
  const update = (r, permissions) =>
    post("roles", {
      id: r.id,
      name: r.name,
      revision: r.revision,
      permissions,
    });
  assert.equal((await update(admin, ["overview"])).status, 400);
  const custom = await post("roles", {
    name: "巡检",
    permissions: [
      "overview",
      "access",
      "reset",
      "members",
      "on",
      "hostAccounts",
    ],
  });
  const created = await custom.json();
  const role = created.roles.find((r) => r.id === created.id);
  assert.equal(
    (await post("role", { id: "guest", role: role.id })).status,
    200,
  );
  login("guest");
  const restricted = await (await request("overview")).json();
  assert.equal((await post("exportHistory",auditQuery)).status,403);
  assert.equal((await request("loginDisplay?username=root")).status, 403);
  assert.equal((await post("loginDisplay", display)).status, 403);
  assert.equal(restricted.sessionCount, 1);
  assert.equal(restricted.sessions, undefined);
  assert.equal(restricted.policy, undefined);
  assert.equal(restricted.records, undefined);
  assert.equal(
    (
      await (
        await post("reset", { id: "a".repeat(32), allowAdmin: true })
      ).json()
    ).allowAdmin,
    false,
  );
  assert.equal((await request("hostAccounts")).status, 200);
  const before = calls;
  assert.equal(
    (await post("purgeAccount", { ...removal, purge: true, archived: false }))
      .status,
    403,
  );
  assert.equal((await request("reusable")).status, 403);
  assert.equal(
    (
      await post("on", {
        reuse: { username: "root", uid: 0, archived: false },
        allowReuse: true,
      })
    ).status,
    403,
  );
  assert.equal((await post("removeAccount", removal)).status, 403);
  assert.equal(
    (await post("on", { usernames: ["", ""], allowBatch: true })).status,
    403,
  );
  assert.equal(
    (await post("on", { usernames: ["dev"], allowCustom: true })).status,
    403,
  );
  assert.equal((await post("off", { id: "a".repeat(32) })).status, 403);
  assert.equal(
    (await post("reset", { username: "root", allowAdmin: true })).status,
    400,
  );
  assert.equal(calls, before);
  assert.equal((await post("on", {})).status, 200);
  assert.equal((await request("members")).status, 200);
  assert.equal(
    (await post("role", { id: "other", role: "admin" })).status,
    403,
  );
  assert.equal((await post("disconnect", { confirm: "root" })).status, 403);
  assert.equal((await post("on-admin", {})).status, 403);
  login("admin");
  assert.equal((await update(role, ["frames"])).status, 200);
  login("guest");
  assert.equal((await request("frames")).status, 200);
  assert.equal((await exp("raw")).status, 403);
  assert.equal((await request("trends")).status, 403);
  assert.deepEqual(Object.keys(await (await request("overview")).json()), [
    "records",
  ]);
  login("admin");
  assert.equal(
    (await update(admin, ["members", "assign", "manage"])).status,
    200,
  );
  assert.equal((await request("me")).status, 401);
  login("admin");
  assert.equal((await request("overview")).status, 403);
  assert.equal((await post("check", {})).status, 403);
  assert.equal((await post("logout", {})).status, 200);
  assert.equal((await request("me")).status, 401);
});
