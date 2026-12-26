export async function downloadFile(path: string, body: object) {
  const response = await fetch("/api/" + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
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
}

export async function api(path: string, body?: object) {
  const response = await fetch(
    "/api/" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  if (response.status === 401) window.dispatchEvent(new Event("expired"));
  const result = await response
    .json()
    .catch(() => ({ error: "服务不可用，请检查反向代理" }));
  if (!response.ok || result.error) throw Error(result.error || "请求失败");
  return result;
}
export function date(t: number) {
  return new Date(t * 1000).toLocaleString("zh-CN", { hour12: false });
}
export function duration(seconds: number) {
  const n = Math.floor(Math.max(0, seconds));
  return [Math.floor(n / 3600), Math.floor((n % 3600) / 60), n % 60]
    .map((i) => String(i).padStart(2, "0"))
    .join(":");
}
