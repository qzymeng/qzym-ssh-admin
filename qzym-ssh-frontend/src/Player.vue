<script setup lang="ts">
import {
  computed,
  ref,
  nextTick,
  onMounted,
  onBeforeUnmount,
  shallowRef,
  triggerRef,
} from "vue";
import {
  decodeFrame,
  transcript,
  foldLine,
  summaryLines,
  FOLD_TAIL,
  type Line,
  type Group,
} from "../../qzym-ssh-backend/src/transcript";
import { ElMessage } from "element-plus";
import { Download, ArrowDown } from "@element-plus/icons-vue";
import { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { api, duration } from "./api";
const props = defineProps<{ row: any; canExport: boolean }>(),
  box = ref(),
  playing = ref(true),
  pos = ref(0),
  limit = ref(1),
  rate = ref(1),
  error = ref("");
const mode = ref<"smart" | "raw" | "play">("smart"),
  full = computed(() => mode.value !== "play"),
  groups = shallowRef<Group[]>([]),
  downloading = ref(false),
  scroller = ref<HTMLElement>(),
  follow = ref(!!props.row.active),
  lines = shallowRef<Line[]>([]);
const writeLine = transcript(props.row.start, lines.value);
const foldedCount = computed(() =>
  groups.value.reduce(
    (sum, group) => sum + group.lines.length - (group.targets?.size ?? 1),
    0,
  ),
);
const expanded = ref(new Set<number>());
function showRefreshes(event: Event, first: number) {
  if ((event.target as HTMLDetailsElement).open) {
    expanded.value.add(first);
    follow.value = false;
  } else expanded.value.delete(first);
}
function newest() {
  nextTick(() => {
    if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight;
  });
}
function toggle(next: "smart" | "raw" | "play") {
  if (mode.value === next) return;
  mode.value = next;
  if (!full.value) {
    playing.value = true;
    seek(props.row.active ? limit.value : 0);
  } else if (follow.value) newest();
}
async function download(format: string) {
  if (downloading.value) return;
  downloading.value = true;
  try {
    const response = await fetch("/api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        rec: props.row.rec,
        format,
        zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      }),
    });
    if (response.status === 401) window.dispatchEvent(new Event("expired"));
    const filename = response.headers
      .get("Content-Disposition")
      ?.match(/filename="([\w.-]+)"/)?.[1];
    if (!response.ok || !filename) {
      const msg = await response.json().catch(() => null);
      throw Error(msg?.error || "导出失败，请检查登录状态和权限");
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (e: any) {
    ElMessage.error(
      e instanceof TypeError ? "导出中断，请重新下载" : e.message,
    );
  } finally {
    downloading.value = false;
  }
}
let rows: any[] = [],
  index = 0,
  timer: number,
  poll: number,
  closed = false,
  prev = performance.now(),
  cursor = 0,
  carry = "";
const exits = ref<{ pos: number; rc: number }[]>([]);
function append(frame: any) {
  function emit(output: string, pos: number) {
    rows.push({ pos, output });
    writeLine(output, pos);
    carry += output;
    for (const match of carry.matchAll(/\x1b\]133;D;(\d+)\x07/g))
      exits.value.push({ pos, rc: Number(match[1]) });
    carry = carry.slice(carry.lastIndexOf("\x07") + 1).slice(-20);
  }
  decodeFrame(frame, emit, (pos, cols, lines) =>
    rows.push({ pos, cols, lines }),
  );
  cursor = frame.id;
}
const term = new Terminal({
  disableStdin: true,
  cols: 100,
  rows: 26,
  fontSize: 13,
  scrollback: 2500,
  theme: { background: "#112333" },
});
function seek(value: number | number[]) {
  if (typeof value !== "number") return;
  term.reset();
  term.resize(100, 26);
  index = 0;
  pos.value = value;
  render();
}
function render() {
  while (index < rows.length && rows[index].pos <= pos.value) {
    const r = rows[index++];
    if (r.cols && r.lines)
      term.resize(Math.min(320, r.cols), Math.min(120, r.lines));
    else if (r.output) term.write(r.output);
  }
}
function tick() {
  const now = performance.now();
  if (playing.value && !full.value) {
    pos.value = Math.min(limit.value, pos.value + (now - prev) * rate.value);
    render();
  }
  prev = now;
}
async function load() {
  try {
    const batch = await api(
      "frames?rec=" + encodeURIComponent(props.row.rec) + "&after=" + cursor,
    );
    if (closed) return;
    batch.forEach(append);
    if (batch.length) {
      // A frame may finish the previous line and make it join the preceding group.
      const tail = groups.value.splice(-(FOLD_TAIL + 1));
      for (let i = tail[0]?.first ?? 0; i < lines.value.length; i++)
        foldLine(groups.value, lines.value[i], i);
      triggerRef(groups);
      triggerRef(lines);
      if (follow.value && full.value) newest();
    }
    limit.value = Math.max(1, rows.at(-1)?.pos || 0);
    if (batch.length === 100 || props.row.active)
      poll = window.setTimeout(load, batch.length === 100 ? 10 : 1000);
  } catch (e: any) {
    error.value = e.message;
  }
}
onMounted(() => {
  term.open(box.value);
  load();
  timer = window.setInterval(tick, 60);
});
onBeforeUnmount(() => {
  closed = true;
  clearTimeout(poll);
  clearInterval(timer);
  term.dispose();
});
</script>
<template>
  <div class="line modes">
    <div class="tabs">
      <button
        v-for="(label, key) in {
          smart: '智能过程',
          raw: '原始过程',
          play: '终端回放',
        }"
        :key="key"
        :aria-pressed="mode === key"
        @click="toggle(key)"
      >
        {{ label }}
      </button>
    </div>
    <el-dropdown
      v-if="canExport"
      trigger="click"
      @command="download"
      :disabled="downloading"
    >
      <el-button :icon="Download" :loading="downloading"
        >{{ downloading ? "导出中" : "导出" }}<el-icon><ArrowDown /></el-icon
      ></el-button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item command="smart">智能过程 TXT</el-dropdown-item>
          <el-dropdown-item command="raw">原始过程 TXT</el-dropdown-item>
          <el-dropdown-item command="html" divided
            >完整过程 HTML</el-dropdown-item
          >
        </el-dropdown-menu>
      </template>
    </el-dropdown>
  </div>
  <div v-if="full" class="line info">
    <small
      >{{ lines.length }} 行<span v-if="mode === 'smart' && foldedCount">
        · 折叠 {{ foldedCount }} 行</span
      ></small
    >
    <span class="push"></span>
    <template v-if="row.active"
      >跟随最新 <el-switch v-model="follow" @change="follow && newest()"
    /></template>
    <el-button link type="primary" @click="newest">到底部</el-button>
  </div>
  <div
    v-show="full"
    class="transcript"
    ref="scroller"
    @wheel="$event.deltaY < 0 && (follow = false)"
    @touchmove="follow = false"
  >
    <div v-if="!lines.length" class="empty">
      {{ row.active ? "等待终端输出…" : "暂无文本输出" }}
    </div>
    <template v-if="mode === 'smart'">
      <template v-for="group in groups" :key="group.first">
        <div v-if="group.lines.length === 1" class="output">
          <time>{{ group.latest.time }}</time><span>{{
            group.latest.text
          }}</span>
        </div>
        <details
          v-else
          :open="expanded.has(group.first)"
          @toggle="showRefreshes($event, group.first)"
        >
          <summary>
            <div
              v-for="(item, j) in summaryLines(group)"
              :key="j"
              class="output"
            >
              <time>{{ item.time }}</time>
              <div class="compact">
                <span>{{ item.text }}</span>
                <progress
                  v-if="group.progress?.percent !== undefined"
                  max="100"
                  :value="group.progress.percent"
                ></progress>
                <b v-if="j === 0">{{ group.lines.length }} 行</b>
              </div>
            </div>
          </summary>
          <template v-if="expanded.has(group.first)">
            <div v-for="(line, i) in group.lines" :key="i" class="output">
              <time>{{ line.time }}</time><span>{{ line.text }}</span>
            </div>
          </template>
        </details>
      </template>
    </template>
    <template v-else-if="mode === 'raw'">
      <div v-for="(line, i) in lines" :key="i" class="output">
        <time>{{ line.time }}</time><span>{{ line.text }}</span>
      </div>
    </template>
  </div>
  <div v-show="!full">
    <div ref="box" class="terminal"></div>
    <el-slider
      v-model="pos"
      :max="limit"
      :show-tooltip="false"
      @change="seek"
    />
    <div class="line">
      <el-button @click="playing = !playing">{{
        playing ? "暂停" : "继续"
      }}</el-button><el-button @click="seek(0)">重播</el-button>
      <el-button
        v-if="row.active"
        @click="
          seek(limit);
          playing = true;
        "
        >跟到最新</el-button
      >
      <code>{{ duration(pos / 1000) }} / {{ duration(limit / 1000) }}</code>
      <el-select v-model="rate" style="width: 100px"
        ><el-option
          v-for="v in [0.5, 1, 2, 4, 8]"
          :key="v"
          :label="v + '×'"
          :value="v"
      /></el-select>
    </div>
  </div>
  <p>
    {{
      error ||
      (full
        ? (mode === "smart"
            ? "点击合并行展开原始刷新记录。"
            : "每行标注首次输出的本地时间。") +
          (row.active
            ? "在线导出截至请求时已采集的内容。"
            : "全屏程序可切换至终端回放。")
        : "只读回放 · 按终端输出片段计时")
    }}
  </p>
  <div v-if="exits.length" class="exit-marks">
    Bash 返回状态
    <el-button
      v-for="(mark, i) in exits"
      :key="i"
      link
      :type="mark.rc ? 'danger' : 'primary'"
      @click="
        mode = 'play';
        seek(mark.pos);
      "
      >{{ duration(mark.pos / 1000) }} · {{ mark.rc }}</el-button
    >
  </div>
</template>
<style scoped>
.modes {
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}
.tabs {
  display: flex;
  border-radius: 8px;
  padding: 3px;
  background: #eff4f7;
}
.tabs button {
  background: transparent;
  border: none;
  padding: 7px 12px;
  color: #516a7b;
  font: inherit;
  cursor: pointer;
  border-radius: 6px;
}
.tabs button[aria-pressed="true"] {
  color: #106e64;
  font-weight: 600;
  background: white;
  box-shadow: 0 1px 4px #12364920;
}
.info {
  margin-bottom: 8px;
  gap: 6px;
  font-size: 13px;
}
.compact {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
  color: #a7eedc;
  background: #163442;
  padding: 3px 12px;
}
.compact span {
  padding: 0;
  flex: 1 1 220px;
}
.compact b {
  font: 12px/20px sans-serif;
  color: #b2d5e2;
  background: #22495b;
  border-radius: 5px;
  padding: 0 8px;
  margin-left: auto;
}
.compact b::before {
  content: "▸ ";
}
details[open] .compact b::before {
  content: "▾ ";
}
summary {
  cursor: pointer;
  list-style: none;
}
summary::-webkit-details-marker {
  display: none;
}
summary:hover .compact {
  background: #1b4350;
}
progress {
  height: 8px;
  width: 90px;
  accent-color: #64d9c0;
}
@media (max-width: 540px) {
  .tabs button {
    font-size: 12px;
    padding: 6px 5px;
  }
  .modes .el-button {
    padding: 7px;
    font-size: 12px;
  }
  .transcript .output {
    grid-template-columns: 68px minmax(0, 1fr);
  }
}
.exit-marks {
  max-height: 120px;
  overflow: auto;
}
.transcript {
  background: #112333;
  color: #e2eef4;
  overflow: auto;
  height: 55vh;
  font:
    14px/1.7 Consolas,
    monospace;
  padding: 14px 0;
  border-radius: 8px;
}
.output {
  display: grid;
  grid-template-columns: 86px minmax(0, 1fr);
  content-visibility: auto;
  contain-intrinsic-size: auto 24px;
}
.output:hover {
  background: #19384a;
}
.output time {
  color: #86cabb;
  text-align: center;
  border-right: 1px solid #345064;
  font-size: 12px;
  line-height: 24px;
  user-select: none;
}
.output span,
.empty {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  min-width: 0;
  padding: 0 12px;
}
</style>
