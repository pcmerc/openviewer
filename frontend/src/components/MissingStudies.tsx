import { AlertTriangle, Archive, Link2, RotateCcw, Search, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type ProblemList, type ProblemStudy, type RelinkCandidate, type SavedWork, type StudyFacts } from "../api";
import { relTime } from "../time";
import { useToast } from "./ui";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "2 comments, signed report", or "" when the entry holds nothing. */
function describeWork(w: SavedWork | null): string {
  if (!w) return "";
  return [
    w.report && `${w.report} report`,
    w.addenda && plural(w.addenda, "addendum", "addenda"),
    w.daily_notes && plural(w.daily_notes, "daily note"),
    w.comments && plural(w.comments, "comment"),
    w.documents && plural(w.documents, "document"),
    w.reviewed_events && plural(w.reviewed_events, "reviewed event"),
    w.aligned_videos && plural(w.aligned_videos, "aligned video"),
    w.triage && "review status or assignment",
  ].filter(Boolean).join(", ");
}

const NOT_YOURS = "You are not in this location's access groups.";

/** Studies that can't be read or found, with ways to remove a missing one or connect it to its moved files. */
export function MissingStudies({ problems, offline, onChange }: { problems: ProblemList; offline: string[]; onChange: () => void }) {
  const { items, total, removed_total } = problems;
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [removing, setRemoving] = useState<ProblemStudy[] | null>(null);
  const [relinking, setRelinking] = useState<ProblemStudy | null>(null);
  const [showRemoved, setShowRemoved] = useState(false);
  const selectable = items.filter((i) => i.status === "missing" && i.id);
  const chosen = selectable.filter((i) => picked.has(i.id!));
  const toggle = (id: string) =>
    setPicked((s) => {
      const next = new Set(s);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const done = () => {
    setRemoving(null);
    setRelinking(null);
    setPicked(new Set());
    onChange();
  };

  return (
    <div className="card">
      <div style={{ padding: "14px 16px 8px", display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <AlertTriangle size={16} className="faint" />
        <b>Studies needing attention</b>
        <span className="faint" style={{ fontSize: 13 }}>
          {total > items.length ? `showing ${items.length} of ${total}` : total}
        </span>
        <div className="spacer" />
        {chosen.length > 0 && (
          <button className="btn sm danger" onClick={() => setRemoving(chosen)}>
            <Trash2 size={14} /> Remove {chosen.length} selected
          </button>
        )}
        {removed_total > 0 && (
          <button className={`btn sm ghost${showRemoved ? " on" : ""}`} aria-expanded={showRemoved} onClick={() => setShowRemoved((v) => !v)}>
            <Archive size={14} /> Removed ({removed_total})
          </button>
        )}
      </div>
      {total === 0 ? (
        <div className="faint" style={{ padding: "4px 16px 16px", fontSize: 13 }}>Nothing needs attention.</div>
      ) : (
        <table className="tbl">
          <thead>
            <tr>
              <th style={{ width: 28 }}>
                {selectable.length > 0 && (
                  <input
                    type="checkbox"
                    aria-label="Select all missing studies shown"
                    checked={chosen.length === selectable.length}
                    onChange={() => setPicked(chosen.length === selectable.length ? new Set() : new Set(selectable.map((i) => i.id!)))}
                  />
                )}
              </th>
              <th>Problem</th>
              <th>File</th>
              <th>Location</th>
              <th>When</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {items.map((p, i) => (
              <tr key={p.id ?? `${p.location_id}-${i}`}>
                <td>
                  {p.status === "missing" && p.id && (
                    <input type="checkbox" aria-label={`Select ${p.path}`} checked={picked.has(p.id)} onChange={() => toggle(p.id!)} />
                  )}
                </td>
                <td>
                  {p.status === "error" ? (
                    <><span className="badge err">Unreadable</span> {p.reason}</>
                  ) : (
                    <><span className="badge warn">Missing</span> No longer found at this path</>
                  )}
                  {describeWork(p.work) && <div className="faint" style={{ fontSize: 12, marginTop: 4 }}>Holds {describeWork(p.work)}</div>}
                </td>
                <Path path={p.path} />
                <td>{p.location_name}</td>
                <td className="faint" title={p.updated_at ?? ""}>
                  {p.updated_at ? `${p.status === "error" ? "checked" : "since"} ${relTime(p.updated_at)}` : "—"}
                </td>
                <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                  {p.status === "missing" && (p.id ? (
                    <>
                      <button className="btn sm" title="Its files were moved, renamed or corrected: connect it to the study they are now" onClick={() => setRelinking(p)}>
                        <Link2 size={14} /> Relink
                      </button>{" "}
                      <button className="btn sm danger" onClick={() => setRemoving([p])}><Trash2 size={14} /> Remove</button>
                    </>
                  ) : (
                    <span className="faint" style={{ fontSize: 12, whiteSpace: "normal" }}>Needs an administrator in this location's groups</span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {showRemoved && removed_total > 0 && <Removed count={removed_total} onChange={onChange} />}
      {removing && <RemoveDialog items={removing} offline={offline} onClose={() => setRemoving(null)} onDone={done} />}
      {relinking && <RelinkDialog item={relinking} onClose={() => setRelinking(null)} onDone={done} />}
    </div>
  );
}

function Path({ path }: { path: string | null }) {
  return (
    <td className="mono" style={{ fontSize: 12, wordBreak: "break-all" }}>
      {path ?? <span className="faint" title={NOT_YOURS}>hidden</span>}
    </td>
  );
}

/** Missing studies taken off the list whose saved work was kept. */
function Removed({ count, onChange }: { count: number; onChange: () => void }) {
  const [list, setList] = useState<ProblemList | null>(null);
  const [err, setErr] = useState("");
  const toast = useToast();
  const load = useCallback(() => {
    api.adminProblems(true).then(setList).catch((e) => setErr((e as Error).message));
  }, []);
  useEffect(load, [load, count]);
  const restore = (id: string) =>
    api.restoreMissing(id).then(() => {
      toast("Back on the list");
      load();
      onChange();
    }).catch((e) => toast((e as Error).message, "warn"));
  return (
    <div style={{ borderTop: "1px solid var(--border)" }}>
      <div style={{ padding: "14px 16px 4px" }}>
        <b>Removed, saved work kept</b>
        <span className="faint" style={{ fontSize: 13, marginLeft: 8 }}>
          {list && list.total > list.items.length ? `showing ${list.items.length} of ${list.total}. ` : ""}
          These come back by themselves if their files are found again.
        </span>
      </div>
      {err && <div className="error-banner" style={{ margin: 12 }}>{err}</div>}
      <table className="tbl">
        <thead>
          <tr><th>File</th><th>Holds</th><th>Location</th><th>Removed</th><th /></tr>
        </thead>
        <tbody>
          {list?.items.map((p, i) => (
            <tr key={p.id ?? `${p.location_id}-${i}`}>
              <Path path={p.path} />
              <td>{describeWork(p.work) || "—"}</td>
              <td>{p.location_name}</td>
              <td className="faint" title={p.removed_at ?? ""}>
                {p.removed_at ? relTime(p.removed_at) : "—"}{p.removed_by ? ` by ${p.removed_by}` : ""}
              </td>
              <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                {p.id && (
                  <>
                    {p.work?.report && (
                      <a className="btn sm" href={`/api/studies/${encodeURIComponent(p.id)}/interpretation/pdf`} download>Report PDF</a>
                    )}{" "}
                    <button className="btn sm" onClick={() => restore(p.id!)}><RotateCcw size={14} /> Restore</button>
                  </>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RemoveDialog({ items, offline, onClose, onDone }: { items: ProblemStudy[]; offline: string[]; onClose: () => void; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const toast = useToast();
  const kept = items.filter((i) => describeWork(i.work)).length;
  const empty = items.length - kept;
  const down = offline.filter((name) => items.some((i) => i.location_name === name));
  const remove = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api.removeMissing(items.map((i) => i.id!));
      const n = r.deleted + r.archived;
      toast(`${plural(n, "missing study", "missing studies")} removed${r.skipped ? `; ${r.skipped} skipped because it changed` : ""}`, r.skipped ? "warn" : "info");
      onDone();
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal card" role="dialog" aria-modal="true" aria-labelledby="rm-title">
        <h3 id="rm-title">Remove {items.length === 1 ? "this missing study" : `${items.length} missing studies`}?</h3>
        {items.length === 1 && <div className="mono" style={{ fontSize: 12, wordBreak: "break-all" }}>{items[0].path}</div>}
        {down.length > 0 && (
          <div className="warn-banner">
            Every study in {down.join(", ")} is missing. The folder may only be disconnected: check the mount before removing anything.
          </div>
        )}
        {empty > 0 && (
          <div>{kept ? `${plural(empty, "entry", "entries")} with no saved work will be deleted.` : "No work is saved for " + (empty === 1 ? "it, so the entry" : "them, so the entries") + " will be deleted."}</div>
        )}
        {kept > 0 && (
          <div>
            {items.length === 1 ? <>It holds {describeWork(items[0].work)}. </> : `${plural(kept, "entry holds", "entries hold")} saved work. `}
            That is kept under <b>Removed</b>, where you can restore it.
          </div>
        )}
        <div className="faint" style={{ fontSize: 12.5 }}>
          Study files are not touched. If the files turn up again, the study is listed again.
        </div>
        {err && <div className="error-banner">{err}</div>}
        <div className="modal-foot">
          <div className="spacer" />
          <button className="btn" autoFocus disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn danger" disabled={busy} onClick={remove}>{busy ? "Removing…" : "Remove"}</button>
        </div>
      </div>
    </div>
  );
}

function Facts({ s, differs = [] }: { s: StudyFacts; differs?: string[] }) {
  const part = (label: string, value: string) => (
    <span style={differs.includes(label) ? { color: "var(--warn)" } : undefined}>{value || `no ${label}`}</span>
  );
  return (
    <div style={{ minWidth: 0 }}>
      <div><b>{s.patient_name || "No name"}</b> · {part("MRN", s.patient_id)}</div>
      <div className="faint" style={{ fontSize: 12.5 }}>
        {part("recording date", s.test_date)} · {part("start time", s.test_time)} · {Math.round(s.duration_seconds / 60)} min
      </div>
      <div className="faint mono" style={{ fontSize: 11.5, wordBreak: "break-all" }}>{s.path}</div>
    </div>
  );
}

function RelinkDialog({ item, onClose, onDone }: { item: ProblemStudy; onClose: () => void; onDone: () => void }) {
  const [q, setQ] = useState("");
  const [data, setData] = useState<{ study: StudyFacts; items: RelinkCandidate[]; total: number } | null>(null);
  const [target, setTarget] = useState<RelinkCandidate | null>(null);
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const toast = useToast();
  useEffect(() => {
    let stale = false;
    const t = setTimeout(() => {
      api.relinkCandidates(item.id!, q)
        .then((r) => {
          if (stale) return;
          setErr("");
          setData(r);
          setTarget((cur) => r.items.find((c) => c.id === cur?.id) ?? null);
        })
        .catch((e) => !stale && setErr((e as Error).message));
    }, q ? 250 : 0);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [item.id, q]);
  const relink = async () => {
    if (!target) return;
    setBusy(true);
    setErr("");
    try {
      await api.relinkMissing(item.id!, target.id, checked);
      toast("Study relinked");
      onDone();
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal card relink-dialog" role="dialog" aria-modal="true" aria-labelledby="rl-title">
        <div className="modal-head">
          <h3 id="rl-title">Relink missing study</h3>
          <button className="btn ghost icon sm" aria-label="Close" disabled={busy} onClick={onClose}><X size={16} /></button>
        </div>
        <div className="relink-from">
          {data ? <Facts s={data.study} /> : <span className="mono" style={{ fontSize: 12 }}>{item.path}</span>}
          {describeWork(item.work) && <div style={{ fontSize: 12.5, marginTop: 6 }}>Holds {describeWork(item.work)}</div>}
        </div>
        <div>Which study in {item.location_name} is this now? Its saved work moves there and the two entries become one.</div>
        <label className="search">
          <Search size={15} />
          <input className="input" autoFocus value={q} maxLength={100} placeholder="Search by name, MRN, date or file" aria-label="Search studies" onChange={(e) => setQ(e.target.value)} />
        </label>
        <div className="relink-list" role="radiogroup" aria-label="Studies in this location">
          {data?.items.map((c) => (
            <label key={c.id} className={`relink-item${target?.id === c.id ? " on" : ""}${c.conflict ? " off" : ""}`}>
              <input
                type="radio" name="relink" checked={target?.id === c.id} disabled={!!c.conflict || busy}
                onChange={() => {
                  setTarget(c);
                  setChecked(false);
                }}
              />
              <Facts s={c} differs={c.differs} />
              <span className={`badge${c.conflict || c.differs.length ? " warn" : ""}`}>
                {c.conflict ? "Can't join" : c.differs.length ? `Different ${c.differs.join(", ")}` : "Match"}
              </span>
              {c.conflict && <div className="faint relink-why">{c.conflict} Neither can be moved without losing one.</div>}
            </label>
          ))}
          {data && !data.items.length && <div className="empty">No readable study found{q ? " for this search" : " in this location"}.</div>}
        </div>
        {data && data.total > data.items.length && (
          <div className="faint" style={{ fontSize: 12 }}>Showing the {data.items.length} closest of {data.total}. Search to narrow it down.</div>
        )}
        {target && target.differs.length > 0 && (
          <label className="check warn-banner">
            <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
            The {target.differs.join(", ")} {target.differs.length === 1 ? "does" : "do"} not match. I have checked that this is the same recording of the same patient.
          </label>
        )}
        {err && <div className="error-banner">{err}</div>}
        <div className="modal-foot">
          <span className="faint" style={{ fontSize: 12 }}>This can't be undone.</span>
          <div className="spacer" />
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!target || busy || (target.differs.length > 0 && !checked)} onClick={relink}>
            {busy ? "Relinking…" : "Relink"}
          </button>
        </div>
      </div>
    </div>
  );
}
