<script setup lang="ts">
import { ref, computed, onMounted, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  Monitor,
  Connection,
  Key,
  VideoCamera,
  Files,
  Setting,
  Refresh,
  SwitchButton,
  Menu,
  ArrowRight,
  Lock,
  Clock,
  User,
  TopRight,
  UserFilled,
} from "@element-plus/icons-vue";
import Members from "./Members.vue";
import Roles from "./Roles.vue";
import RecordingPolicy from "./RecordingPolicy.vue";
import { io } from "socket.io-client";
import { api, date, duration } from "./api";
import { defineAsyncComponent } from "vue";
const Trend = defineAsyncComponent(() => import("./Trend.vue"));
const Player = defineAsyncComponent(() => import("./Player.vue"));
const menu = [
  "运行概览",
  "在线会话",
  "临时授权",
  "终端录像",
  "审计记录",
  "操作日志",
  "系统设置",
  "用户管理",
  "角色权限",
];
const icons = [
  Monitor,
  Connection,
  Key,
  VideoCamera,
  Files,
  Clock,
  Setting,
  User,
  UserFilled,
];
const pages = [
  "overview",
  "sessions",
  "access",
  "frames",
  "history",
  "operations",
  "settings",
  "members",
  "members",
];
function can(key: string): boolean {
  return user.value?.permissions?.includes(key) ?? false;
}
const audit = computed(() => can("frames"));
const operate = computed(() => can("disconnect"));
function visible(n: number) {
  return can(pages[n]);
}
function heading(i: number) {
  const start = i >= 6 ? 6 : i >= 3 ? 3 : 0;
  if (pages.slice(start, i).some(can)) return "";
  return ["主机管理", "安全审计", "配置"][start / 3];
}
const profile = ref(false),
  nickname = ref("");
const exitDialog = ref(false),
  leaving = ref(false);
const displayName = computed(
  () => user.value?.nickname || user.value?.logtoName || "未设置昵称",
);
async function saveNickname() {
  try {
    const result = await api("nickname", { nickname: nickname.value });
    user.value.nickname = result.nickname;
    profile.value = false;
    ElMessage.success(result.nickname ? "昵称已保存" : "已恢复默认显示");
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
const page = ref(0),
  user = ref<any>(),
  data = ref<any>(),
  error = ref(""),
  ready = ref(false),
  busy = ref(false),
  mobile = ref(false),
  last = ref("");
const history = ref<any[]>([]),
  logs = ref<any[]>([]),
  kind = ref(""),
  query = ref(""),
  offset = ref(0),
  filter = ref(""),
  selected = ref<any[]>([]);
const minutes = ref(60),
  note = ref(""),
  secret = ref(""),
  details = ref<any>(),
  player = ref<any>(),
  policy = ref<any>(),
  now = ref(Date.now() / 1000);
const lease = computed(() => data.value.account?.lease || {}),
  rows = computed(() =>
    data.value.sessions.filter((s: any) =>
      [s.user, s.ip, s.tty].join(" ").includes(filter.value),
    ),
  );
const types: Record<string, string> = {
  success: "登录成功",
  failed: "登录失败",
  logout: "退出",
  exec: "程序执行",
  file: "文件变更",
  grant: "临时授权",
};
const actions: Record<string, string> = {
  login: "后台登录",
  nickname: "设置昵称",
  role: "变更角色",
  permissions: "角色权限",
  logout: "退出登录",
  play: "查看录像",
  export: "导出录像",
  on: "普通授权",
  "on-admin": "管理员授权",
  off: "回收权限",
  extend: "延长授权",
  reset: "重置密码",
  disconnect: "断开会话",
  clean: "清理数据",
  policy: "调整策略",
  check: "数据库检查",
};
const auth = new URLSearchParams(location.search).get("auth");
const socket = io({ autoConnect: false, transports: ["websocket"] });
const live = ref(false);
function expired() {
  exitDialog.value = false;
  profile.value = false;
  policy.value = null;
  page.value = 0;
  user.value = null;
  data.value = null;
  secret.value = "";
  player.value = null;
  details.value = null;
  history.value = [];
  logs.value = [];
  socket.disconnect();
}
window.addEventListener("expired", expired);
async function refresh() {
  if (!user.value) return;
  try {
    const needHost = [
      "overview",
      "sessions",
      "access",
      "frames",
      "settings",
    ].some(can);
    const result = needHost ? await api("overview") : (await api("me"), {});
    if (!user.value) return;
    data.value = result;
    if (!policy.value && result.policy)
      policy.value = {
        ...result.policy,
        overrides: { ...result.policy.overrides },
      };
    last.value = new Date().toLocaleTimeString();
    error.value = "";
  } catch (e: any) {
    error.value = e.message;
  }
}
async function records() {
  try {
    if (page.value === 5) logs.value = await api("operations");
    else
      history.value = await api(
        "history?" +
          new URLSearchParams({
            type: kind.value,
            q: query.value,
            offset: String(offset.value),
          }),
      );
  } catch (e: any) {
    ElMessage.error(e.message);
  }
}
function go(n: number) {
  if (!visible(n)) return;
  page.value = n;
  mobile.value = false;
  filter.value = "";
  selected.value = [];
}
watch(page, (n) => {
  if (n === 4 || n === 5) {
    offset.value = 0;
    records();
  }
});
onMounted(async () => {
  try {
    user.value = await api("me");
    page.value = pages.findIndex(can);
    await refresh();
    socket
      .on("connect", () => (live.value = true))
      .on("disconnect", () => (live.value = false))
      .on("tick", refresh)
      .on("changed", refresh)
      .on("revoked", expired)
      .connect();
    setInterval(() => {
      if (!live.value && user.value) refresh();
    }, 15000);
    setInterval(() => (now.value = Date.now() / 1000), 1000);
  } catch (e: any) {
    if (e.message !== "请登录") error.value = e.message;
  }
  ready.value = true;
});
async function logout(mode: "local" | "shared") {
  if (leaving.value) return;
  leaving.value = true;
  try {
    await api("logout", {});
    expired();
    // Navigate to the bridge so the browser can follow its Logto logout redirects.
    const destinations = {
      local: "/?auth=logout",
      shared: "https://zhou.qzym.top/auth/logout",
    };
    location.replace(destinations[mode]);
  } catch (e: any) {
    leaving.value = false;
    ElMessage.error(e.message);
  }
}
async function act(op: string, extra: any = {}) {
  if (busy.value) return;
  busy.value = true;
  try {
    let confirm =
      op === "on-admin" ? "sudo" : extra.user === "root" ? "root" : "";
    if (confirm)
      await ElMessageBox.prompt(
        "此操作涉及最高权限，请输入 " + confirm + " 确认。",
        actions[op],
        { inputValidator: (v) => v === confirm || "输入不一致" },
      );
    else
      await ElMessageBox.confirm(
        op === "policy"
          ? "保留策略会自动清理历史数据，录制开关仅影响新登录的交互式 Bash 会话。"
          : "确认" + actions[op] + "？",
        actions[op],
        { type: "warning" },
      );
    const result = await api(op, {
      minutes: minutes.value,
      note: note.value,
      ...extra,
      confirm,
    });
    if (result.password) secret.value = result.password;
    ElMessage.success(
      op === "check" ? "检查结果 " + result.quick_check : "操作完成",
    );
    if (op === "off") note.value = "";
    await refresh();
    if (page.value === 4) await records();
  } catch (e: any) {
    if (e.message) ElMessage.error(e.message);
  } finally {
    busy.value = false;
  }
}
async function batch() {
  const list = [...selected.value];
  if (!list.length || busy.value) return;
  busy.value = true;
  try {
    const root = list.some((r) => r.user === "root");
    await ElMessageBox.prompt(
      "将断开 " +
        list.length +
        " 个会话，输入 " +
        (root ? "root" : "确认") +
        " 继续",
      "批量断开",
      { inputValidator: (v) => v === (root ? "root" : "确认") || "输入不一致" },
    );
    for (const s of list)
      await api("disconnect", { key: s.key, confirm: root ? "root" : "" });
    ElMessage.success("已提交断开请求");
  } catch (e: any) {
    if (e.message) ElMessage.error(e.message);
  } finally {
    busy.value = false;
    await refresh();
  }
}
function count(k: string) {
  return data.value.trends
    .filter((r: any) => r.type === k)
    .reduce((a: number, r: any) => a + r.count, 0);
}
function recording(session: any) {
  return data.value.records?.find(
    (r: any) => r.sid === session.id && r.user === session.user && r.active,
  );
}
function bytes(n: number) {
  return (n / 1048576).toFixed(1) + " MB";
}
async function copy() {
  try {
    await navigator.clipboard.writeText(secret.value);
    ElMessage.success("密码已复制");
  } catch {
    ElMessage.warning("请手动复制");
  }
}
</script>
<template>
  <div v-if="!user" class="login">
    <section>
      <span class="mark">›_</span><small>QZYM / SSH</small>
      <h1>SSH 管理中心</h1>
      <p>
        {{
          error ||
          (auth === "logout"
            ? "已退出管理中心。登录时将重新验证身份。"
            : auth === "denied"
              ? "当前账号没有管理权限"
              : auth
                ? "登录未完成，请检查认证配置或重新登录。"
                : "使用统一身份验证后管理服务器会话和审计记录。")
        }}
      </p>
      <a :href="auth ? '/auth/login?reauth=1' : '/auth/login'" v-if="ready"
        ><el-button size="large" type="primary" :icon="Lock"
          >通过 Logto 登录</el-button
        ></a
      >
    </section>
  </div>
  <template v-else>
    <div v-if="mobile" class="shade" @click="mobile = false"></div>
    <aside :class="{ open: mobile }">
      <div class="brand">
        <span class="mark">›_</span> QZYM <small>SSH</small>
      </div>
      <nav>
        <template v-for="(item, i) in menu" :key="item">
          <template v-if="visible(i)"
            ><small v-if="heading(i)">{{ heading(i) }}</small>
            <button :class="{ active: page === i }" @click="go(i)">
              <el-icon><component :is="icons[i]" /></el-icon>{{ item }}
            </button></template
          >
        </template>
      </nav>
      <footer>
        <small>{{ user.roleName }}</small>
        <button
          class="profile"
          @click="
            nickname = user.nickname || '';
            profile = true;
            mobile = false;
          "
        >
          <el-icon><User /></el-icon>{{ displayName }}
        </button>
        <a
          class="profile"
          href="https://auth.qzym.top/account/security"
          target="_blank"
          rel="noopener noreferrer"
        >
          <el-icon><Lock /></el-icon>账号与安全<el-icon class="external"
            ><TopRight
          /></el-icon>
        </a>
        <button
          class="profile"
          @click="
            exitDialog = true;
            mobile = false;
          "
        >
          <el-icon><SwitchButton /></el-icon>退出登录
        </button>
      </footer>
    </aside>
    <main>
      <header>
        <el-button class="mobile" :icon="Menu" @click="mobile = true" /><strong
          >qzym.top</strong
        ><el-icon><ArrowRight /></el-icon>{{ menu[page] }}
        <span class="push"></span><small>{{ last }}</small
        ><el-button
          :icon="Refresh"
          circle
          aria-label="刷新"
          @click="
            refresh();
            [4, 5].includes(page) && records();
          "
        />
      </header>
      <div class="body">
        <el-alert
          v-if="error"
          type="error"
          :title="error + '，数据可能已过期'"
          :closable="false"
        />
        <Members
          v-if="page === 7 && can('members')"
          :me="user.user"
          :my-name="displayName"
          :editable="can('assign')"
          @roles="go(8)"
        /><Roles
          v-else-if="page === 8 && can('members')"
          :editable="can('manage')"
          :own="user.role"
          @members="go(7)"
          @revoked="expired"
        /><template v-else-if="data">
          <div class="line heading">
            <h1>{{ menu[page] }}</h1>
            <el-tag
              v-if="data.health"
              :type="data.health.ssh === 'active' ? 'success' : 'warning'"
              >SSH · {{ data.health.ssh || "未知" }}</el-tag
            ><span class="push"></span
            ><small>{{ live ? "实时更新" : "定时刷新" }}</small>
          </div>
          <el-alert
            v-if="
              data.health &&
              (data.health.storage !== '正常' ||
                data.health.audit ||
                data.health.journal !== '运行中')
            "
            type="warning"
            :closable="false"
            :title="
              [
                data.health.storage,
                data.health.audit,
                data.health.journal,
              ].join(' · ')
            "
          />
          <template v-if="page === 0">
            <section class="stats">
              <div
                v-for="(v, k) in {
                  在线会话: data.sessionCount,
                  登录成功: count('success'),
                  登录失败: count('failed'),
                  ...(audit
                    ? {
                        正在录制: data.records.filter((r: any) => r.active)
                          .length,
                      }
                    : {
                        在线账号: data.onlineUsers,
                      }),
                }"
                :key="k"
              >
                <small>{{ k }}</small><b>{{ v }}</b
                ><span>{{
                  String(k).startsWith("登录") ? "近 24 小时" : "当前"
                }}</span>
              </div>
            </section>
            <div :class="{ grid: can('access') }">
              <section>
                <h3>登录趋势</h3>
                <Trend :rows="data.trends" />
              </section>
              <section v-if="can('access')" class="access">
                <div class="line">
                  <h3>AI 临时授权</h3>
                  <span class="push"></span><el-icon><Key /></el-icon>
                </div>
                <code>ai-readonly @ qzym.top</code
                ><b>{{
                  lease.until ? duration(lease.until - now) : "未授权"
                }}</b>
                <p>
                  {{
                    lease.mode === "on-admin"
                      ? "管理员 · sudo"
                      : lease.until
                        ? "普通用户"
                        : "当前无托管授权"
                  }}
                </p>
                <el-button @click="go(2)"
                  >{{ lease.until ? "管理授权" : "配置授权" }} →</el-button
                >
              </section>
            </div>
          </template>
          <section v-if="page <= 1 && can('sessions')">
            <div class="line">
              <h3>在线会话</h3>
              <span class="push"></span>
              <el-button v-if="page === 0" link type="primary" @click="go(1)"
                >查看全部 →</el-button
              >
              <template v-else
                ><el-input
                  v-model="filter"
                  clearable
                  placeholder="用户 / IP / 终端"
                  style="width: 192px"
                /><el-button
                  type="danger"
                  plain
                  v-if="operate"
                  :disabled="!selected.length"
                  @click="batch"
                  >断开所选</el-button
                ></template
              >
            </div>
            <el-table
              :data="page ? rows : rows.slice(0, 6)"
              row-key="key"
              @selection-change="(s: any[]) => (selected = s)"
              empty-text="当前无可识别的 SSH 会话"
            >
              <el-table-column
                v-if="page === 1 && operate"
                :selectable="(r: any) => can('root') || r.user !== 'root'"
                reserve-selection
                type="selection"
                width="40"
              />
              <el-table-column
                prop="user"
                label="用户"
                min-width="110"
              /><el-table-column prop="ip" label="来源 IP" min-width="140" />
              <el-table-column
                prop="tty"
                label="终端"
                width="90"
              /><el-table-column
                label="登录时间"
                prop="start"
                min-width="200"
              />
              <el-table-column label="操作" width="205" fixed="right"
                ><template #default="{ row }">
                  <el-button link type="primary" @click="details = row"
                    >详情</el-button
                  ><el-button
                    v-if="recording(row)"
                    link
                    type="primary"
                    @click="player = recording(row)"
                    >实时旁观</el-button
                  >
                  <small v-if="audit && !recording(row)">未录制</small
                  ><el-button
                    v-if="can('root') || (operate && row.user !== 'root')"
                    link
                    type="danger"
                    @click="act('disconnect', { key: row.key, user: row.user })"
                    >断开</el-button
                  >
                </template></el-table-column
              ></el-table
            >
          </section>
          <div class="grid" v-if="page === 2 && can('access')">
            <section>
              <h3>ai-readonly</h3>
              <p>托管授权 · {{ lease.mode || "未开启" }} {{ lease.note }}</p>
              <h2 v-if="lease.until">
                {{ duration(lease.until - now) }} · {{ date(lease.until) }} 到期
              </h2>
              <p
                v-if="
                  lease.until ? can('extend') : can('on') || can('on-admin')
                "
              >
                授权时间（分钟）
              </p>
              <el-input-number
                v-if="
                  lease.until ? can('extend') : can('on') || can('on-admin')
                "
                v-model="minutes"
                :min="1"
                :max="10080"
              />
              <p v-if="!lease.until && (can('on') || can('on-admin'))">
                <el-input
                  v-model="note"
                  placeholder="填写授权用途"
                  maxlength="180"
                />
              </p>
              <p>
                普通账号仍可修改有写入权限的文件。管理员能改变系统配置，回收无法撤销已有更改。
              </p>
              <div class="line">
                <template v-if="!lease.until"
                  ><el-button type="primary" v-if="can('on')" @click="act('on')"
                    >开启普通权限</el-button
                  ><el-button
                    type="warning"
                    v-if="can('on-admin')"
                    @click="act('on-admin')"
                    >授予管理员</el-button
                  ></template
                >
                <template v-else
                  ><el-button
                    type="primary"
                    v-if="
                      can('extend') &&
                      (lease.mode !== 'on-admin' || can('on-admin'))
                    "
                    @click="act('extend')"
                    >延长时间</el-button
                  ><el-button
                    v-if="
                      can('reset') &&
                      (lease.mode !== 'on-admin' || can('on-admin'))
                    "
                    @click="act('reset')"
                    >重置密码</el-button
                  ></template
                >
                <el-button
                  type="danger"
                  plain
                  v-if="can('off')"
                  @click="act('off')"
                  >立即回收</el-button
                >
              </div>
              <el-button
                v-if="can('history')"
                link
                type="primary"
                @click="
                  kind = 'grant';
                  go(4);
                "
                >查看授权历史 →</el-button
              >
            </section>
            <section>
              <h3>账号检查</h3>
              <template v-if="data.account.exists"
                ><p>用户组 · {{ data.account.groups }}</p>
                <p>密码状态 · {{ data.account.password }}</p>
                <p>authorized_keys 字节数 · {{ data.account.keys }}</p>
                <p>定时任务 · {{ data.account.cron ? "存在" : "未发现" }}</p>
                <p>
                  用户服务 · {{ data.account.services ? "存在" : "未发现" }}
                </p></template
              >
              <p v-else>未找到账号</p>
            </section>
          </div>
          <section v-if="page === 3 && audit">
            <h3>最近 300 条录像</h3>
            <p>
              当前策略 ·
              {{
                data.policy?.record
                  ? "默认录制"
                  : can("settings")
                    ? "默认不录制"
                    : "按主机策略录制"
              }}。账号例外优先。仅保存终端输出，输出可能含敏感信息。
            </p>
            <el-table :data="data.records"
              ><el-table-column label="用户" prop="user" /><el-table-column
                label="会话"
                prop="sid"
              />
              <el-table-column label="开始时间" min-width="175"
                ><template #default="{ row }">{{
                  date(row.start)
                }}</template></el-table-column
              >
              <el-table-column label="时长"
                ><template #default="{ row }">{{
                  duration(row.duration / 1000)
                }}</template></el-table-column
              >
              <el-table-column fixed="right"
                ><template #default="{ row }"
                  ><el-button type="primary" link @click="player = row">{{
                    row.active ? "实时旁观" : "回放"
                  }}</el-button></template
                ></el-table-column
              ></el-table
            >
          </section>
          <section v-if="page === 4">
            <div class="line">
              <el-select
                clearable
                v-model="kind"
                placeholder="全部事件"
                style="width: 150px"
                ><el-option
                  v-for="(v, k) in types"
                  :key="k"
                  :value="k"
                  :label="v"
              /></el-select>
              <el-input
                style="width: 205px"
                clearable
                v-model="query"
                placeholder="用户 / IP / 程序"
                @keyup.enter="
                  offset = 0;
                  records();
                "
              /><el-button
                type="primary"
                @click="
                  offset = 0;
                  records();
                "
                >查询</el-button
              >
            </div>
            <p>
              程序和文件事件按系统审计规则采集。success 和 exit
              表示系统调用结果，无法据此判断命令最终结果。
            </p>
            <el-table :data="history"
              ><el-table-column label="时间" width="180"
                ><template #default="{ row }">{{
                  date(row.ts)
                }}</template></el-table-column
              ><el-table-column label="事件" width="100"
                ><template #default="{ row }">{{
                  types[row.type]
                }}</template></el-table-column
              ><el-table-column
                label="用户"
                prop="user"
                width="120" /><el-table-column
                prop="detail"
                label="内容"
                min-width="260"
            /></el-table>
            <el-button
              :disabled="offset === 0"
              @click="
                offset -= 200;
                records();
              "
              >上一页</el-button
            ><el-button
              :disabled="history.length < 200"
              @click="
                offset += 200;
                records();
              "
              >下一页</el-button
            >
          </section>
          <section v-if="page === 5">
            <h3>最近 500 次管理操作</h3>
            <el-table :data="logs"
              ><el-table-column label="时间" width="180"
                ><template #default="{ row }">{{
                  date(row.ts)
                }}</template></el-table-column
              ><el-table-column
                label="管理员"
                prop="actor"
                min-width="120" /><el-table-column label="操作" width="120"
                ><template #default="{ row }">{{
                  actions[row.action]
                }}</template></el-table-column
              ><el-table-column
                label="详情"
                prop="detail"
                min-width="150" /><el-table-column
                label="状态"
                prop="result"
                width="120"
            /></el-table>
          </section>
          <div v-if="page === 6 && can('settings')" class="grid">
            <section>
              <h3>录制与自动清理</h3>
              <p>默认规则包含 root。请事先告知使用者，录制不采集隐藏按键。</p>
              <el-form label-position="top" :disabled="!can('policy')"
                ><el-form-item label="默认录制新会话"
                  ><el-switch v-model="policy.record"
                /></el-form-item>
                <RecordingPolicy :policy="policy" :users="data.sshUsers" />
                <el-form-item label="审计保留天数"
                  ><el-input-number v-model="policy.days" :min="1" :max="3650"
                /></el-form-item>
                <el-form-item label="审计库容量上限（MB）"
                  ><el-input-number
                    v-model="policy.mb"
                    :min="64"
                    :max="1048576"
                /></el-form-item>
                <el-form-item label="磁盘预留空间（MB）"
                  ><el-input-number
                    v-model="policy.reserve"
                    :min="128"
                    :max="1048576" /></el-form-item
              ></el-form>
              <el-button
                type="primary"
                v-if="can('policy')"
                @click="act('policy', policy)"
                >保存策略</el-button
              ><el-button v-if="can('clean')" @click="act('clean')"
                >按已保存策略清理</el-button
              >
            </section>
            <div>
              <section>
                <h3>本机服务</h3>
                <p v-for="(v, k) in data.health" :key="k">{{ k }} · {{ v }}</p>
                <el-button
                  link
                  type="primary"
                  v-if="can('members')"
                  @click="go(7)"
                  >管理用户权限 →</el-button
                >
              </section>
              <section>
                <h3>SQLite {{ data.database.version }}</h3>
                <p>
                  管理库 {{ bytes(data.database.bytes) }} · 审计库
                  {{ bytes(data.bytes) }}
                </p>
                <el-progress
                  :percentage="
                    Math.min(
                      100,
                      Math.round(data.bytes / data.policy.mb / 10485.76),
                    )
                  "
                />
                <p>磁盘可用 {{ bytes(data.free) }}</p>
                <el-button v-if="can('check')" @click="act('check')"
                  >检查管理库</el-button
                >
              </section>
            </div>
          </div>
        </template>
      </div>
    </main>
    <el-dialog title="退出登录" width="min(92%,440px)" v-model="exitDialog">
      <p>
        统一退出会结束本站和当前浏览器的共享登录会话。独立登录的其他项目不受影响。
      </p>
      <template #footer>
        <el-button :disabled="leaving" @click="logout('local')"
          >仅退出本站</el-button
        >
        <el-button type="primary" :loading="leaving" @click="logout('shared')"
          >统一退出</el-button
        >
      </template>
    </el-dialog>
    <el-dialog title="个人账号" width="min(92%,440px)" v-model="profile"
      ><p>{{ user.roleName }} · Logto 昵称 {{ user.logtoName || "未设置" }}</p>
      <el-form label-position="top" @submit.prevent="saveNickname"
        ><el-form-item label="项目昵称"
          ><el-input
            v-model="nickname"
            clearable
            placeholder="留空使用 Logto 昵称"
            maxlength="32" /></el-form-item
        ><el-button
          v-if="user.nickname || nickname"
          @click="
            nickname = '';
            saveNickname();
          "
          >恢复默认</el-button
        >
        <el-button type="primary" native-type="submit"
          >保存昵称</el-button
        ></el-form
      ></el-dialog
    >
    <el-dialog
      title="临时密码 · 关闭后无法再次查看"
      :model-value="!!secret"
      @close="secret = ''"
      width="min(92%,480px)"
      destroy-on-close
      ><code>ssh ai-readonly@qzym.top</code>
      <pre>{{ secret }}</pre>
      <el-button type="primary" @click="copy">复制密码</el-button></el-dialog
    >
    <el-dialog
      title="会话详情"
      :model-value="!!details"
      @close="details = null"
      width="min(92%,600px)"
      ><template v-if="details"
        ><p>
          {{ details.user }} @ {{ details.ip }} · {{ details.state }} · PID
          {{ details.leader }}
        </p>
        <pre>{{ details.processes || "无可关联的终端进程" }}</pre>
      </template></el-dialog
    >
    <el-dialog
      destroy-on-close
      :title="
        player
          ? player.user +
            ' · 会话 ' +
            (player.sid || '—') +
            ' · ' +
            date(player.start)
          : '终端输出'
      "
      top="5vh"
      :model-value="!!player"
      @close="player = null"
      width="min(96%,940px)"
      ><Player v-if="player" :row="player" :can-export="can('export')"
    /></el-dialog>
  </template>
</template>
