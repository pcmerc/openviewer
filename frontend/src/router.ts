// Minimal history-based router (keeps the dependency surface small).
import { useEffect, useState } from "react";

export type Route =
  | { name: "studies" }
  | { name: "review"; id: string; t?: number; panel?: "report"; pin?: number }
  | { name: "report"; id: string }
  | { name: "search" }
  | { name: "settings" }
  | { name: "admin" };

export function parse(path: string, search = ""): Route {
  const m = /^\/review\/([0-9a-f-]{36})\/?$/.exec(path);
  if (m) {
    const q = new URLSearchParams(search);
    const t = Number(q.get("t"));
    const pin = q.has("pin") ? Number(q.get("pin")) : NaN; // split view: the page pinned beside the current one
    return {
      name: "review", id: m[1], t: Number.isFinite(t) && t > 0 ? t : undefined, panel: q.get("panel") === "report" ? "report" : undefined,
      pin: Number.isFinite(pin) && pin >= 0 ? pin : undefined,
    };
  }
  const r = /^\/report\/([0-9a-f-]{36})\/?$/.exec(path);
  if (r) return { name: "report", id: r[1] };
  if (path === "/search") return { name: "search" };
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
