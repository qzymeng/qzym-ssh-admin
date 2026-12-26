<script lang="ts">
export interface AuditEvent {
  id: number;
  ts: number;
  type: string;
  user: string;
  detail: string;
  audit?: Record<string, string>;
}
</script>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import { date, duration } from "./api";
import {
  VideoPlay,
  VideoPause,
  RefreshLeft,
  ArrowLeft,
  ArrowRight,
} from "@element-plus/icons-vue";

const props = defineProps<{
  rows: AuditEvent[];
  types: Record<string, string>;
  more: boolean;
  loading: boolean;
}>();
const live = defineModel<boolean>("live", { required: true });
const emit = defineEmits(["older"]);
const viewport = ref<HTMLElement>();
const rate = ref(1);
const playing = ref(false);
const position = ref(props.rows.length - 1);
const expanded = ref<number>();
const clock = new Intl.DateTimeFormat("zh-CN", {
  timeStyle: "medium",
  hour12: false,
});
const day = new Intl.DateTimeFormat("zh-CN", { dateStyle: "short" });

// Audit events describe syscall attempts. Preserve their order even if siblings overlap.
const lines = computed(() => {
  const processes = new Map<string, { depth: number; name: string }>();
  let context = "",
    previousDay = "";
  return props.rows
    .slice()
    .reverse()
    .map((row) => {
      const a = row.audit;
      const session = a?.ses && a.ses !== "4294967295" ? a.ses : "";
      const key = JSON.stringify([row.user, session]);
      const parent =
        session && a?.ppid ? processes.get(key + ":" + a.ppid) : undefined;
      const depth = parent ? Math.min(parent.depth + 1, 6) : 0;
      if (session && a?.pid && row.type === "exec" && a.success === "yes")
        processes.set(key + ":" + a.pid, {
          depth,
          name: a.comm || a.exe || row.detail,
        });
      const stamp = row.ts * 1000;
      const today = day.format(stamp);
      const group = JSON.stringify([key, a?.tty, a?.cwd, today]);
      const heading = group !== context;
      const showDay = previousDay !== today;
      previousDay = today;
      context = group;
      const tty = ["(none)", "none", "?"].includes(a?.tty || "")
        ? "无终端"
        : a?.tty;
      return {
        row,
        session,
        tty,
        heading,
        depth,
        parent,
        time: clock.format(stamp),
        day: showDay ? today : "",
        elevated: a?.euid === "0" && a.auid !== "0",
        failed: row.type === "failed" || a?.success === "no",
      };
    });
});
const last = computed(() => lines.value.length - 1);
const visible = computed(() => lines.value.slice(0, position.value + 1));
const current = computed(() => lines.value[position.value]);
const failures = computed(
  () => lines.value.filter((line) => line.failed).length,
);
const elevated = computed(
  () => lines.value.filter((line) => line.elevated).length,
);
let timer: number | undefined;
function stop() {
  window.clearTimeout(timer);
  playing.value = false;
  live.value = false;
}
function bottom() {
  const el = viewport.value;
  if (el) el.scrollTop = el.scrollHeight;
}
function seek(index: number) {
  stop();
  expanded.value = undefined;
  position.value = Math.max(0, Math.min(index, last.value));
  nextTick(bottom);
}
function schedule() {
  window.clearTimeout(timer);
  if (!playing.value || !current.value || position.value >= last.value) {
    playing.value = false;
    return;
  }
  const gap = lines.value[position.value + 1].row.ts - current.value.row.ts;
  timer = window.setTimeout(
    () => {
      position.value++;
      nextTick(bottom);
      schedule();
    },
    Math.max(550, Math.min(3000, gap * 1000)) / rate.value,
  );
}
function play(fromStart = false) {
  seek(fromStart || position.value >= last.value ? 0 : position.value);
  playing.value = true;
  schedule();
}
function follow() {
  seek(last.value);
  live.value = true;
}
function jump(flag: "failed" | "elevated") {
  const next = lines.value.findIndex(
    (line, i) => i > position.value && line[flag],
  );
  seek(next < 0 ? lines.value.findIndex((line) => line[flag]) : next);
}
function inspect(id: number) {
  stop();
  expanded.value = expanded.value === id ? undefined : id;
  if (expanded.value === id) {
    nextTick(() => {
      const panel = viewport.value;
      const detail = panel?.querySelector(".detail");
      if (!panel || !detail) return;
      const overflow =
        detail.getBoundingClientRect().bottom -
        panel.getBoundingClientRect().bottom;
      if (overflow > 0) panel.scrollTop += overflow + 8;
    });
  }
}
function loadOlder() {
  stop();
  emit("older");
}
watch(rate, schedule);
watch(
  lines,
  (next, previous) => {
    const anchor = previous?.[position.value]?.row.id;
    const index = live.value
      ? -1
      : next.findIndex((line) => line.row.id === anchor);
    position.value = index < 0 ? next.length - 1 : index;
    if (index < 0) nextTick(bottom);
    else if (previous && next.length > previous.length) {
      const el = viewport.value;
      if (!el) return;
      const height = el.scrollHeight;
      nextTick(() => {
        el.scrollTop += el.scrollHeight - height;
      });
    }
  },
  { immediate: true },
);
onUnmounted(() => window.clearTimeout(timer));
</script>
<template>
  <div class="replay">
    <div class="line summary">
      <b>{{ lines.length }} 条记录</b>
      <button
        v-if="elevated"
        class="root"
        @click="jump('elevated')"
        title="跳到下一次 root 操作"
      >
        root 执行 {{ elevated }}
      </button>
      <button
        v-if="failures"
        class="bad"
        @click="jump('failed')"
        title="跳到下一条失败记录"
      >
        失败 {{ failures }}
      </button>
      <span class="push"></span>
      <el-button
        v-if="more"
        link
        type="primary"
        :disabled="loading"
        @click="loadOlder"
        >加载更早记录</el-button
      >
      <span class="state" :class="{ active: live }">{{
        live ? "跟随最新" : playing ? "回放中" : "已暂停"
      }}</span>
    </div>
    <div
      class="transcript"
      ref="viewport"
      tabindex="0"
      aria-label="审计过程"
      @wheel="$event.deltaY < 0 && stop()"
      @touchstart="stop"
      @keydown.up="stop"
      @keydown.page-up="stop"
    >
      <template v-for="(line, i) in visible" :key="line.row.id">
        <div v-if="line.heading" class="context">
          <span v-if="line.day">{{ line.day }}</span>
          <b>{{ line.row.user }}</b>
          <span v-if="line.session">会话 {{ line.session }}</span>
          <span v-if="line.tty">{{ line.tty }}</span>
          <code v-if="line.row.audit?.cwd">{{ line.row.audit.cwd }}</code>
        </div>
        <button
          class="command"
          :class="{ current: i === position }"
          :aria-expanded="expanded === line.row.id"
          @click="inspect(line.row.id)"
        >
          <time>{{ line.time }}</time>
          <span
            class="text"
            :style="{ paddingLeft: line.depth * 1.15 + 0.7 + 'em' }"
          >
            <span v-if="line.depth" class="branch">└─ </span>
            <span v-if="line.row.type !== 'exec'" class="kind"
              >{{ types[line.row.type] || line.row.type }} ·
            </span>
            <span v-if="line.elevated" class="root">[root] </span>
            <span>{{ line.row.detail }}</span>
            <span v-if="line.row.audit?.path" class="target">
              → {{ line.row.audit.path }}</span
            >
            <span v-if="line.row.audit?.success === 'no'" class="bad">
              系统调用失败 {{ line.row.audit.exit }}</span
            >
          </span>
          <span class="caret" aria-hidden="true">{{
            expanded === line.row.id ? "▾" : "›"
          }}</span>
        </button>
        <div v-if="expanded === line.row.id" class="detail">
          <span
            >{{ date(line.row.ts) }} · {{ types[line.row.type] }} · 事件 #{{
              line.row.id
            }}</span
          >
          <template v-if="line.row.audit">
            <span v-if="line.row.audit.exe">程序 {{ line.row.audit.exe }}</span>
            <span v-if="line.row.audit.pid">PID {{ line.row.audit.pid }}</span>
            <span v-if="line.row.audit.ppid"
              >父进程 {{ line.row.audit.ppid }} {{ line.parent?.name }}</span
            >
            <span v-if="line.row.audit.euid"
              >有效 UID {{ line.row.audit.euid }}</span
            >
            <span v-if="line.row.audit.success"
              >系统调用 {{ line.row.audit.success }} · 返回值
              {{ line.row.audit.exit ?? "未知" }}</span
            >
          </template>
        </div>
      </template>
    </div>
    <div class="progress">
      <input
        type="range"
        min="0"
        :max="last"
        :value="position"
        :disabled="!last"
        aria-label="回放进度"
        @input="seek(($event.target as HTMLInputElement).valueAsNumber)"
      />
      <code>{{ position + 1 }} / {{ lines.length }}</code>
    </div>
    <div class="line controls">
      <el-button
        type="primary"
        :icon="playing || live ? VideoPause : VideoPlay"
        @click="playing || live ? stop() : play()"
        >{{
          playing || live ? "暂停" : position === last ? "播放" : "继续"
        }}</el-button
      >
      <el-button :icon="RefreshLeft" @click="play(true)">重播</el-button>
      <el-button
        :icon="ArrowLeft"
        aria-label="上一条"
        :disabled="position === 0"
        @click="seek(position - 1)"
      />
      <el-button
        :icon="ArrowRight"
        aria-label="下一条"
        :disabled="position === last"
        @click="seek(position + 1)"
      />
      <el-select v-model="rate" aria-label="回放速度" style="width: 82px">
        <el-option
          v-for="v in [0.5, 1, 2, 4, 8]"
          :key="v"
          :label="v + '×'"
          :value="v"
        />
      </el-select>
      <el-button v-if="!live" @click="follow">跟到最新</el-button>
      <small v-if="current"
        >{{ current.time }} · 已过
        {{ duration(current.row.ts - lines[0].row.ts) }}</small
      >
    </div>
    <p>
      按审计事件还原，长间隔缩至 3
      秒。点击记录查看详情，缩进表示匹配到的父进程。省略号表示隐藏参数，命令输出和最终退出码未采集。
    </p>
  </div>
</template>
<style scoped>
.replay {
  margin-top: 12px;
}
.summary,
.controls {
  flex-wrap: wrap;
  gap: 8px;
}
.summary {
  font-size: 13px;
  margin: 0 0 10px;
}
.summary b {
  font-weight: 600;
  color: #314d60;
}
.summary button.root,
.summary button.bad {
  font: inherit;
  cursor: pointer;
  border: 0;
  border-radius: 5px;
  padding: 4px 8px;
  background: #fff2da;
  color: #90510e;
}
.summary button.bad {
  background: #ffedeb;
  color: #ac372c;
}
.state {
  color: #627789;
}
.active {
  color: #11796f;
}
.active:before {
  content: "";
  display: inline-block;
  vertical-align: 1px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  margin-right: 6px;
  background: #139b80;
}
.transcript {
  background: #112333;
  color: #e2eef4;
  overflow: auto;
  height: clamp(240px, 46vh, 620px);
  padding: 8px 0 14px;
  border-radius: 9px;
  font:
    14px/1.65 Consolas,
    monospace;
  overflow-anchor: none;
}
.context,
.detail {
  display: flex;
  align-items: baseline;
  gap: 3px 14px;
  flex-wrap: wrap;
  color: #99b7c9;
  overflow-wrap: anywhere;
  font:
    13px/1.5 Consolas,
    monospace;
}
.context {
  padding: 10px 16px 5px;
}
.context b {
  color: #7fe4cf;
}
.context code,
.target {
  color: #9fcaff;
}
.command {
  width: 100%;
  display: grid;
  grid-template-columns: 86px minmax(0, 1fr) 24px;
  padding: 3px 0;
  font: inherit;
  background: none;
  color: inherit;
  text-align: left;
  border: 0;
  cursor: pointer;
}
.command:hover,
.command[aria-expanded="true"] {
  background: #203f53;
}
.current {
  background: #173649;
  box-shadow: inset 3px 0 #50c7af;
}
.command time {
  text-align: center;
  color: #86cabb;
  font-size: 12px;
  border-right: 1px solid #345064;
  line-height: 23px;
}
.text {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.caret,
.branch,
.kind {
  color: #8cb2c9;
}
.root {
  color: #ffcb80;
}
.bad {
  color: #ff9c8f;
}
.detail {
  background: #192f42;
  padding: 8px 20px 10px 96px;
}
.progress {
  display: flex;
  align-items: center;
  gap: 16px;
  margin: 12px 0;
}
.progress input {
  min-width: 0;
  flex: 1;
  cursor: pointer;
  accent-color: #11796f;
}
.progress code {
  color: #52697c;
  font-size: 13px;
}
.controls .el-button {
  margin: 0;
}
.controls small {
  margin-left: auto;
}
p {
  font-size: 13px;
  margin: 12px 0 0;
}
@container (max-width:580px) {
  .command {
    grid-template-columns: 68px minmax(0, 1fr) 16px;
    font-size: 13px;
  }
  .context,
  .detail {
    padding: 8px 10px;
    gap: 2px 9px;
  }
  .controls .el-button {
    padding: 7px 10px;
  }
  .controls small {
    margin-left: 0;
  }
}
</style>
