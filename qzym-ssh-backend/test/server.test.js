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
  const { server, db, io } = build(
    env,
    async (op, data) => {
      calls++;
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
      return op === "overview" ? {} : { password: "no-log" };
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
  assert.equal((await (await request("on")).json()).password, "no-log");
  assert.doesNotMatch(await (await request("operations")).text(), /no-log/);
  assert.equal(calls, 2);
  const post = (path, body) => request(path, env.ORIGIN, body);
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
  assert.equal((await post("logout", {})).status, 200);
  assert.equal((await request("me")).status, 401);
});
