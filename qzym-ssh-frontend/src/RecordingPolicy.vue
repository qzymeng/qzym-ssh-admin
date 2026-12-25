<script setup lang="ts">
import { computed, ref } from "vue";
const props = defineProps<{
  policy: any;
  users: string[];
  initialSearch?: string;
}>();
const search = ref(props.initialSearch ?? "");
const names = computed(() =>
  Array.from(
    new Set([...(props.users || []), ...Object.keys(props.policy.overrides)]),
  ).filter((u) => u.includes(search.value.trim())),
);
function change(name: string, mode: string) {
  if (mode === "default") delete props.policy.overrides[name];
  else props.policy.overrides[name] = mode === "on";
}
</script>
<template>
  <div class="overrides">
    <div class="line">
      <strong>SSH 账号录制</strong><span class="push"></span
      ><el-input
        style="width: 150px"
        v-model="search"
        clearable
        placeholder="搜索主机账号"
      />
    </div>
    <p>单独设置优先，保存后对新登录的 Bash 终端生效。</p>
    <div class="users">
      <div v-for="name in names" :key="name" class="line item">
        <code>{{ name }}</code><span class="push"></span>
        <small>{{
          (policy.overrides[name] ?? policy.record) ? "录制" : "不录制"
        }}</small>
        <el-select
          style="width: 120px"
          :aria-label="name + ' 录制'"
          :model-value="
            policy.overrides[name] === undefined
              ? 'default'
              : policy.overrides[name]
                ? 'on'
                : 'off'
          "
          @change="(v: string) => change(name, v)"
        >
          <el-option label="跟随默认" value="default" /><el-option
            label="单独开启"
            value="on"
          /><el-option label="单独关闭" value="off" />
        </el-select>
      </div>
      <p v-if="!names.length">没有匹配的账号</p>
    </div>
  </div>
</template>
<style scoped>
.overrides {
  margin: 16px 0 24px;
  border-block: 1px solid #e2ebed;
  padding: 16px 0;
}
.users {
  max-height: 310px;
  overflow: auto;
}
.item {
  padding: 6px 0;
}
</style>
