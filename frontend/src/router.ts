// Minimal history-based router (keeps the dependency surface small).
import { useEffect, useState } from "react";

export type Route =
  | { name: "studies" }
  | { name: "review"; id: string; t?: number }
  | { name: "report"; id: string }
  | { name: "settings" }
  | { name: "admin" };

export function parse(path: string, search = ""): Route {
  const m = /^\/review\/([0-9a-f-]{36})\/?$/.exec(path);
  if (m) {
    const t = Number(new URLSearchParams(search).get("t"));
    return { name: "review", id: m[1], t: Number.isFinite(t) && t > 0 ? t : undefined };
  }
  const r = /^\/report\/([0-9a-f-]{36})\/?$/.exec(path);
  if (r) return { name: "report", id: r[1] };
  if (path === "/settings") return { name: "settings" };
  if (path === "/admin") return { name: "admin" };
  return { name: "studies" };
}

export function navigate(path: string) {
  history.pushState(null, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function useRoute(): Route {
  const [r, setR] = useState(() => parse(location.pathname, location.search));
  useEffect(() => {
    const on = () => setR(parse(location.pathname, location.search));
    window.addEventListener("popstate", on);
    return () => window.removeEventListener("popstate", on);
  }, []);
  return r;
}
