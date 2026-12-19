import { AtSign, Bell, CheckCheck, FileCheck2, FilePen, Siren, Undo2, UserRound } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type AppNotification } from "../api";
import { usePrefs } from "../prefs";
import { navigate } from "../router";
import { relTime } from "../time";
import { maskName, useToast } from "./ui";

const POLL_MS = 30_000;

const ICON = { assigned: UserRound, mention: AtSign, signed: FileCheck2, cosign: FilePen, returned: Undo2, stat: Siren } as const;
const VERB = {
  assigned: "assigned you",
  mention: "mentioned you in a comment on",
  signed: "signed the report for",
  cosign: "sent you a report to co-sign for",
  returned: "returned your report for",
  stat: "marked STAT",
} as const;

/** Bell with an unread count, and the list of notices for the signed-in person. */
export default function Notifications() {
  const [prefs] = usePrefs();
  const toast = useToast();
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AppNotification[] | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const seen = useRef<number | null>(null);

  // Poll the count quietly (background requests don't keep the session alive).
  useEffect(() => {
    let alive = true;
    const poll = () => {
      if (document.hidden) return;
      api.unreadNotifications().then((r) => alive && setUnread(r.unread)).catch(() => {});
    };
    poll();
    const iv = setInterval(poll, POLL_MS);
    document.addEventListener("visibilitychange", poll);
    return () => {
      alive = false;
      clearInterval(iv);
      document.removeEventListener("visibilitychange", poll);
    };
  }, []);

  // A gentle toast when new notices arrive while the app is open (no patient details).
  useEffect(() => {
    if (seen.current !== null && unread > seen.current && !open) {
      const n = unread - seen.current;
      toast(`${n} new notification${n === 1 ? "" : "s"}`);
    }
    seen.current = unread;
  }, [unread, open, toast]);

  // Show the count in the tab title so it's visible from other tabs.
  useEffect(() => {
    const base = document.title.replace(/^\(\d+\+?\) /, "");
    document.title = unread ? `(${unread > 99 ? "99+" : unread}) ${base}` : base;
  }, [unread]);

  const load = useCallback(() => {
    api.notifications().then((r) => {
      setItems(r.items);
      setUnread(r.unread);
    }).catch((e) => {
      setItems([]);
      toast((e as Error).message, "warn");
    });
  }, [toast]);

  useEffect(() => {
    if (!open) return;
    load();
    const onDown = (e: PointerEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("pointerdown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("pointerdown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open, load]);

  const markRead = async (ids: string[] | null) => {
    try {
      const r = await api.markNotificationsRead(ids);
      setUnread(r.unread);
      setItems((cur) => cur && cur.map((i) => (ids === null || ids.includes(i.id) ? { ...i, read: true } : i)));
    } catch (e) {
      toast((e as Error).message, "warn");
    }
  };

  const go = (n: AppNotification) => {
    if (!n.read) markRead([n.id]);
    setOpen(false);
    const t = n.kind === "mention" && n.onset !== null ? `?t=${Math.max(0, Math.round((n.onset - 2) * 1000) / 1000)}` : "";
    // Report notices open the study with the report beside the EEG.
    const panel = n.kind === "cosign" || n.kind === "returned" ? "?panel=report" : "";
    navigate(`/review/${n.study.id}${t || panel}`);
  };

  return (
    <div className="notif" ref={ref}>
      <button
        className={`btn ghost icon ${open ? "on" : ""}`}
        title={unread ? `${unread} unread notification${unread === 1 ? "" : "s"}` : "Notifications"}
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <Bell size={17} />
        {unread > 0 && <span className="notif-badge">{unread > 99 ? "99+" : unread}</span>}
      </button>
      {open && (
        <div className="popover notif-panel" role="dialog" aria-label="Notifications">
          <div className="popover-head">
            <b>Notifications</b>
            <button className="btn sm ghost" disabled={!unread} onClick={() => markRead(null)}>
              <CheckCheck size={14} /> Mark all read
            </button>
          </div>
          <div className="notif-list">
            {items === null && <div className="faint notif-empty">Loading…</div>}
            {items?.length === 0 && (
              <div className="faint notif-empty">
                Nothing yet. You'll be told here when a study is assigned to you, someone @mentions you in a comment, a report is sent to you to co-sign or returned to you, or a report you worked on is signed.
              </div>
            )}
            {items?.map((n) => {
              const Icon = ICON[n.kind];
              return (
                <button key={n.id} className={`notif-item ${n.read ? "" : "unread"}`} onClick={() => go(n)}>
                  <span className={`notif-icon ${n.kind}`}><Icon size={14} /></span>
                  <span className="notif-body">
                    <span>
                      <b>{n.actor || "Someone"}</b> {VERB[n.kind]} <b>{maskName(n.study.patient_name, prefs.showPatientNames) || "a study"}</b>
                    </span>
                    <span className="faint notif-meta">
                      {n.study.test_date && `${n.study.test_date} · `}{n.study.location} · {relTime(n.at)}
                    </span>
                  </span>
                  {!n.read && <span className="notif-dot" aria-label="Unread" />}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
