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
