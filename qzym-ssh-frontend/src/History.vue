<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from "vue";
import { ElMessage } from "element-plus";
import { Download, Search } from "@element-plus/icons-vue";
import { api, date, downloadFile } from "./api";
import AuditReplay, { type AuditEvent } from "./AuditReplay.vue";

const props = defineProps<{
  scope: {
    user?: string;
    ses?: string;
    since?: number;
    type?: string;
    replay?: boolean;
  };
  canExport: boolean;
  health?: { auditd?: string };
}>();
const types: Record<string, string> = {
  success: "登录成功",
  failed: "登录失败",
  logout: "退出",
  exec: "程序执行",
  file: "文件审计",
  grant: "临时授权",
  account: "主机账号",
};
const replay = ref(!!props.scope.replay);
const rows = ref<AuditEvent[]>([]),
  more = ref(false),
  page = ref(0),
  live = ref(true),
  error = ref(""),
  loading = ref(false),
  downloading = ref(false),
  updated = ref("");
const user = ref(props.scope.user || ""),
  ses = ref(props.scope.ses || ""),
  kind = ref(props.scope.type || ""),
  q = ref(""),
  ai = ref(false);
const period = ref(props.scope.since ? "since" : "all");
const customStart = ref(""),
  customEnd = ref("");
const params = computed(() => {
  const range: { start?: number; end?: number } = {};
  if (period.value === "since") range.start = props.scope.since;
  else if (period.value === "custom") {
    if (customStart.value) range.start = Date.parse(customStart.value) / 1000;
    if (customEnd.value) range.end = Date.parse(customEnd.value) / 1000 + 59;
  }
  return {
    type: kind.value ?? "",
    ai: ai.value ? "1" : "",
    user: user.value.trim(),
    ses: ses.value,
    q: q.value.trim(),
    ...range,
  };
});
function filters() {
  const p = { ...params.value };
  if (/^\d+$/.test(period.value))
    p.start = Math.floor(Date.now() / 1000) - Number(period.value);
  if ((p.start ?? 0) < 0 || (p.start ?? 0) > (p.end ?? Infinity))
    throw Error("请选择有效的时间范围");
  return p;
}
let sequence = 0,
  timer: number,
  debounce: number;
async function load(
  next = page.value,
  mode: "refresh" | "older" | "poll" = "refresh",
) {
  window.clearTimeout(debounce);
  const seq = ++sequence;
  loading.value = true;
  try {
    const search = new URLSearchParams();
    for (const [k, v] of Object.entries({ ...filters(), offset: next * 200 }))
      if (v != null && v !== "") search.set(k, String(v));
    if (mode === "older") {
      const last = rows.value.at(-1)!;
      search.set("beforeTs", String(last.ts));
      search.set("beforeId", String(last.id));
    }
    const data: AuditEvent[] = await api("history?" + search);
    if (seq !== sequence || (mode === "poll" && !live.value)) return;
    rows.value = mode === "older" ? rows.value.concat(data) : data;
    more.value = data.length === 200;
    page.value = next;
    error.value = "";
    updated.value = new Date().toLocaleTimeString("zh-CN", { hour12: false });
  } catch (e: any) {
    if (seq === sequence) error.value = e.message;
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
watch([params, period], () => {
  ++sequence;
  window.clearTimeout(debounce);
  page.value = 0;
  rows.value = [];
  more.value = false;
  loading.value = true;
  debounce = window.setTimeout(() => load(0), 260);
});
watch(live, (v) => {
  if (v) load(0);
});
function changeView(showReplay: boolean) {
  if (replay.value === showReplay) return;
  replay.value = showReplay;
  if (page.value || rows.value.length > 200) load(0);
}
function replaySession(row: AuditEvent) {
  focus(row.user, row.audit?.ses);
  q.value = "";
  changeView(true);
}
function olderEvents() {
  live.value = false;
  load(0, "older");
}
onMounted(() => {
  load();
  timer = window.setInterval(() => {
    if (live.value && !page.value && !loading.value && !document.hidden)
      load(0, "poll");
  }, 5000);
});
onUnmounted(() => {
  ++sequence;
  window.clearInterval(timer);
  window.clearTimeout(debounce);
});
defineExpose({ load });
function focus(name = "", session = "", onlyAi = false) {
  user.value = name;
  ses.value = session;
  ai.value = onlyAi;
  if (session) kind.value = "";
}
function reset() {
  focus();
  kind.value = q.value = "";
  period.value = "all";
  customStart.value = customEnd.value = "";
  if (page.value) load(0);
}
async function download() {
  downloading.value = true;
  try {
    await downloadFile("exportHistory", {
      ...filters(),
      zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });
  } catch (e: any) {
    ElMessage.error(
      e instanceof TypeError ? "导出中断，请重新下载" : e.message,
    );
  } finally {
    downloading.value = false;
  }
}
function terminal(tty?: string) {
  return !tty
    ? "终端未知"
    : ["(none)", "none", "?"].includes(tty)
      ? "无终端"
      : tty;
}
</script>
<template>
  <section class="activity">
    <div class="line top">
      <div class="views">
        <button :aria-pressed="!replay" @click="changeView(false)">
          操作时间线
        </button>
        <button :aria-pressed="replay" @click="changeView(true)">
          过程回放
        </button>
      </div>
      <el-button
        :type="ai ? 'primary' : 'default'"
        :plain="!ai"
        :aria-pressed="ai"
        @click="focus('', '', !ai)"
        >仅看 ai-* 账号</el-button
      >
      <span class="push"></span>
      <el-switch
        v-if="!replay || !rows.length"
        v-model="live"
        active-text="自动刷新"
      />
      <el-button
        v-if="canExport"
        type="primary"
        :icon="Download"
        :loading="downloading"
        @click="download"
        >导出全部匹配 CSV</el-button
      >
    </div>
    <div class="filters">
      <el-input
        v-model="user"
        placeholder="精确账号"
        clearable
        maxlength="128"
        @input="
          ses = '';
          ai = false;
        "
        @keyup.enter="load(0)"
      />
      <el-select
        v-model="kind"
        placeholder="全部事件"
        clearable
        value-on-clear=""
      >
        <el-option
          v-for="(v, k) in types"
          :key="k"
          :value="k"
          :label="v"
          :disabled="!!ses && !['exec', 'file'].includes(k)"
        />
      </el-select>
      <el-select v-model="period" aria-label="操作时间">
        <el-option
          v-if="scope.since"
          :label="scope.ses !== undefined ? '本次登录以来' : '本次授权以来'"
          value="since"
        />
        <el-option label="全部时间" value="all" />
        <el-option label="近 1 小时" value="3600" />
        <el-option label="近 24 小时" value="86400" />
        <el-option label="近 7 天" value="604800" />
        <el-option label="自定义时间" value="custom" />
      </el-select>
      <el-input
        v-model="q"
        :prefix-icon="Search"
        placeholder="程序 / 路径 / IP"
        clearable
        maxlength="160"
        @keyup.enter="load(0)"
      />
      <el-button @click="reset()">重置</el-button>
    </div>
    <div v-if="period === 'custom'" class="line custom">
      <label>开始 <input type="datetime-local" v-model="customStart" /></label>
      <label>结束 <input type="datetime-local" v-model="customEnd" /></label>
    </div>
    <div class="line status">
      <el-tag v-if="ses" closable @close="ses = ''"
        >审计会话 {{ ses }} · 程序与文件</el-tag
      >
      <small v-if="period === 'since' && scope.since"
        >从 {{ date(scope.since) }} 起</small
      >
      <small v-if="user && !ses">按账号汇总，包含同名账号的并行会话</small>
      <small v-if="page">翻页期间暂停刷新</small>
      <small v-else-if="updated"
        >更新于 {{ updated }}{{ live ? " · 每 5 秒刷新" : "" }}</small
      >
      <el-button v-if="page" link type="primary" @click="load(0)"
        >回到最新</el-button
      >
    </div>
    <el-alert
      v-if="error || (health?.auditd && health.auditd !== 'active')"
      type="warning"
      :closable="false"
      :title="error || 'auditd 未运行，操作记录可能不完整'"
    />
    <p v-if="!replay">
      无终端也可查看程序启动。文件审计范围为 /etc/ssh 和
      /etc/sudoers。省略号表示参数已隐藏，系统调用成功不代表命令最终成功。
    </p>
    <div v-if="!rows.length" class="empty">
      {{ loading ? "正在查询…" : error ? "查询失败" : "当前范围内没有审计记录"
      }}<el-button v-if="ses && !loading" link type="primary" @click="ses = ''"
        >查看该账号全部会话</el-button
      >
    </div>
    <AuditReplay
      v-else-if="replay"
      :rows="rows"
      :types="types"
      :more="more"
      :loading="loading"
      v-model:live="live"
      @older="olderEvents"
    />
    <div v-else class="events">
      <article
        v-for="row in rows"
        :key="row.id"
        :class="{
          failed: row.type === 'failed' || row.audit?.success === 'no',
        }"
      >
        <time>{{ date(row.ts) }}</time>
        <div class="identity">
          <button @click="focus(row.user)">{{ row.user }}</button>
          <small>{{ types[row.type] || row.type }}</small>
        </div>
        <div class="event">
          <code>{{ row.detail }}</code>
          <template v-if="row.audit">
            <strong v-if="row.audit.success === 'no'">系统调用失败</strong>
            <strong
              v-if="row.audit.euid === '0' && row.audit.auid !== '0'"
              class="privileged"
              >以 root 执行</strong
            >
            <div v-if="row.audit.path">目标 · {{ row.audit.path }}</div>
            <div v-if="row.audit.cwd">目录 · {{ row.audit.cwd }}</div>
            <div class="meta">
              <button
                v-if="row.audit.ses && row.audit.ses !== '4294967295'"
                @click="replaySession(row)"
              >
                回放此会话
              </button>
              <button
                v-if="row.audit.ses && row.audit.ses !== '4294967295'"
                @click="focus(row.user, row.audit.ses)"
              >
                审计会话 {{ row.audit.ses }}
              </button>
              <span>{{ terminal(row.audit.tty) }}</span>
              <span v-if="row.audit.pid">PID {{ row.audit.pid }}</span>
              <details>
                <summary>详情</summary>
                {{ row.audit.exe }} · 父进程 {{ row.audit.ppid || "未知" }} ·
                系统调用成功 {{ row.audit.success || "未知" }} · 返回值
                {{ row.audit.exit ?? "未知" }}
              </details>
            </div>
          </template>
        </div>
      </article>
    </div>
    <div v-if="!replay" class="line pager">
      <el-button :disabled="!page || loading" @click="load(page - 1)"
        >上一页</el-button
      >
      <small>第 {{ page + 1 }} 页 · {{ rows.length }} 条</small>
      <el-button
        :disabled="rows.length < 200 || loading"
        @click="load(page + 1)"
        >下一页</el-button
      >
    </div>
  </section>
</template>
<style scoped>
.activity {
  container-type: inline-size;
}
.views {
  display: flex;
  padding: 3px;
  background: #eff4f7;
  border-radius: 8px;
}
.views button {
  background: transparent;
  border: 0;
  padding: 6px 10px;
  border-radius: 6px;
  color: #516a7b;
  cursor: pointer;
  font: inherit;
  white-space: nowrap;
}
.views button[aria-pressed="true"] {
  color: #106e64;
  font-weight: 600;
  background: white;
  box-shadow: 0 1px 4px #12364920;
}
.top,
.custom,
.status,
.meta {
  flex-wrap: wrap;
}
.filters {
  display: grid;
  grid-template-columns: 1fr 1fr 1.35fr 1.6fr auto;
  gap: 10px;
  margin: 20px 0 12px;
}
.custom {
  margin-bottom: 12px;
}
input {
  border: 1px solid #d8e0e6;
  padding: 6px;
  border-radius: 6px;
  color: inherit;
}
p {
  font-size: 13px;
  margin: 8px 0 16px;
}
.events {
  border-top: 1px solid #e4ebf0;
}
article {
  position: relative;
  display: grid;
  grid-template-columns: 166px 125px minmax(0, 1fr);
  gap: 12px;
  padding: 17px 0 17px 22px;
  border-bottom: 1px solid #e4ebf0;
  line-height: 1.65;
  overflow-wrap: anywhere;
}
article::before {
  content: "";
  position: absolute;
  top: 24px;
  left: 2px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #179484;
}
.failed::before {
  background: #c54735;
}
time,
.event div {
  color: #556e81;
  font-size: 13px;
}
time {
  font-variant-numeric: tabular-nums;
}
article button {
  background: none;
  border: 0;
  padding: 0;
  color: #11796f;
  cursor: pointer;
  font: inherit;
  overflow-wrap: anywhere;
  text-align: left;
}
article button:hover,
summary:hover {
  text-decoration: underline;
}
.identity button,
code {
  font-weight: 600;
}
.identity small {
  display: block;
}
.failed small,
strong {
  color: #b13a2a;
}
strong {
  font-size: 12px;
  margin-left: 10px;
}
.privileged {
  color: #a15c10;
}
.meta {
  display: flex;
  gap: 3px 16px;
  margin-top: 4px;
}
summary {
  cursor: pointer;
  color: #11796f;
}
.empty,
.pager {
  text-align: center;
  justify-content: center;
  margin-top: 20px;
  color: #617588;
}
@container (max-width:820px) {
  .filters {
    grid-template-columns: 1fr 1fr;
  }
  article {
    grid-template-columns: 154px 98px minmax(0, 1fr);
  }
}
@container (max-width:580px) {
  article {
    display: block;
    padding: 12px 0 12px 16px;
  }
  article::before {
    top: 19px;
  }
  .identity,
  .identity small {
    display: inline;
    margin-left: 6px;
  }
  .event {
    margin-top: 5px;
  }
  .top {
    display: grid;
    grid-template-columns: auto auto;
    justify-content: space-between;
  }
  .views {
    grid-column: 1/-1;
  }
  .views button {
    flex: 1;
  }
  .top .el-button {
    margin: 0;
    justify-self: end;
  }
  .push {
    display: none;
  }
  .filters .el-button {
    grid-column: 1/-1;
  }
}
</style>
