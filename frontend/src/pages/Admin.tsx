import { ArrowDown, ArrowUp, HardDrive, Plus, RefreshCw, ScrollText, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { api, type AdminStatus, type AdminUser, type AuditEvent, type MfaPolicy, type MfaPolicyInfo, type ProblemList, type ReportSections, type ReportTemplate, type ReportTemplates, type TraineeRules } from "../api";
import { MissingStudies } from "../components/MissingStudies";
import { PhraseEditor } from "../components/Phrases";
import { categoryColor, useToast } from "../components/ui";
import { relTime } from "../time";

export default function Admin() {
  const isAdmin = true;
  const [tab, setTab] = useState<"status" | "users" | "categories" | "templates" | "audit">("status");
  return (
    <div className="page">
      <div className="page-inner" style={{ maxWidth: 1200 }}>
        <h1>{isAdmin ? "Administration" : "System status"}</h1>
        <div className="tabs" role="tablist">
          <button className={tab === "status" ? "on" : ""} onClick={() => setTab("status")}>
            Locations & scanner
          </button>
          {isAdmin && (
            <button className={tab === "users" ? "on" : ""} onClick={() => setTab("users")}>
              Users
            </button>
          )}
          {isAdmin && (
            <button className={tab === "categories" ? "on" : ""} onClick={() => setTab("categories")}>
              Comment categories
            </button>
          )}
          {isAdmin && (
            <button className={tab === "templates" ? "on" : ""} onClick={() => setTab("templates")}>
              Report templates
            </button>
          )}
          {isAdmin && (
            <button className={tab === "audit" ? "on" : ""} onClick={() => setTab("audit")}>
              Audit log
            </button>
          )}
        </div>
        {tab === "status" ? <Status isAdmin={isAdmin} /> : tab === "users" ? <Users /> : tab === "categories" ? <Categories /> : tab === "templates" ? <Templates /> : <Audit />}
      </div>
    </div>
  );
}

function Status({ isAdmin }: { isAdmin: boolean }) {
  const [s, setS] = useState<AdminStatus | null>(null);
  const [problems, setProblems] = useState<ProblemList | null>(null);
  const toast = useToast();
  const load = useCallback((background = false) => {
    api.adminStatus(background).then(setS).catch(() => {});
    api.adminProblems(false, background).then(setProblems).catch(() => {});
  }, []);
  useEffect(() => {
    load();
    // In the background: this page left open must not keep the session alive.
    const iv = setInterval(() => load(true), 10000);
    return () => clearInterval(iv);
  }, [load]);
  if (!s) return null;
  return (
    <>
      <div className="card" style={{ padding: 16, display: "flex", alignItems: "center", gap: 14 }}>
        <RefreshCw size={18} className="faint" />
        <div style={{ flex: 1 }}>
          <b>Study scanner</b>
          <div className="faint" style={{ fontSize: 13 }}>
            {s.scanner.enabled ? (s.scanner.last_run ? `Last scan ${relTime(s.scanner.last_run)}` : "Waiting for first scan (or another instance is scanning)") : "Disabled on this instance"}
          </div>
          <div className="faint mono" style={{ fontSize: 11, marginTop: 2 }}>
            OpenViewer {s.version}
            {s.revision ? ` · ${s.revision}` : ""}
          </div>
        </div>
        {isAdmin && (
          <button className="btn" onClick={() => api.rescan().then(() => toast("Rescan requested"))}>
            Rescan now
          </button>
        )}
      </div>
      <div className="card">
        <table className="tbl">
          <thead>
            <tr>
              <th>Location</th>
              <th>Mount path</th>
              <th>Access groups</th>
              <th>Comment write-back</th>
              <th>Studies</th>
            </tr>
          </thead>
          <tbody>
            {s.locations.map((l) => (
              <tr key={l.id}>
                <td>
                  <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                    <HardDrive size={15} className="faint" /> <b>{l.name}</b>
                  </div>
                  <div className="faint mono" style={{ fontSize: 11 }}>{l.id}</div>
                </td>
                <td className="mono" style={{ fontSize: 12 }}>{l.path}</td>
                <td>
                  <div className="chips">{l.groups.map((g) => <span key={g} className="badge">{g}</span>)}</div>
                </td>
                <td>
                  {l.allow_comment_writeback ? <span className="badge live" style={{ animation: "none" }}>Enabled</span> : <span className="badge">Off</span>}
                  {l.writeback_pending > 0 && (
                    <div style={{ marginTop: 4 }}>
                      <span
                        className="badge warn"
                        title="Comments saved in OpenViewer but not yet written to the study's .lay file. Check that the app can write to this location; it retries every few minutes."
                      >
                        {l.writeback_pending} {l.writeback_pending === 1 ? "study" : "studies"} not written
                      </span>
                    </div>
                  )}
                </td>
                <td className="tnum">
                  {Object.entries(l.studies).map(([k, v]) => (
                    <div key={k}>
                      <span className={k === "error" ? "badge err" : k === "missing" ? "badge warn" : "badge"}>{k}</span> {v}
                    </div>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {problems && (problems.total > 0 || problems.removed_total > 0) && (
        <MissingStudies
          problems={problems}
          // Every study of a location gone at once usually means the share is not connected.
          offline={s.locations.filter((l) => l.studies.missing && !l.studies.ok && !l.studies.error).map((l) => l.name)}
          onChange={load}
        />
      )}
    </>
  );
}

function Categories() {
  const [saved, setSaved] = useState<string[] | null>(null);
  const [items, setItems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const toast = useToast();
  useEffect(() => {
    api.categories().then((r) => {
      setSaved(r.items);
      setItems(r.items);
    }).catch((e) => setErr((e as Error).message));
  }, []);
  if (!saved) return err ? <div className="error-banner">{err}</div> : null;
  const clean = items.map((c) => c.trim());
  const lower = clean.map((c) => c.toLowerCase());
  const problem = !clean.length
    ? "Keep at least one category."
    : clean.some((c) => !c)
      ? "Categories cannot be empty."
      : lower.some((c, i) => lower.indexOf(c) !== i)
        ? "Each category may appear only once."
        : "";
  const dirty = JSON.stringify(clean) !== JSON.stringify(saved);
  const move = (i: number, d: number) =>
    setItems((xs) => {
      const j = i + d;
      if (j < 0 || j >= xs.length) return xs;
      const next = [...xs];
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api.saveCategories(clean);
      setSaved(r.items);
      setItems(r.items);
      toast("Comment categories saved");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="card" style={{ padding: 16, display: "flex", flexDirection: "column", gap: 12, maxWidth: 560 }}>
      <div>
        <b>Standard comment categories</b>
        <div className="faint" style={{ fontSize: 13 }}>
          Offered to everyone when commenting, in this order. Removing or renaming one doesn't change existing comments.
        </div>
      </div>
      {items.map((c, i) => (
        <div key={i} style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <span style={{ width: 10, height: 10, borderRadius: 3, background: categoryColor(c.trim()), flex: "none" }} />
          <input className="input" aria-label={`Category ${i + 1}`} maxLength={40} value={c} onChange={(e) => setItems((xs) => xs.map((x, k) => (k === i ? e.target.value : x)))} />
          <button className="btn ghost icon sm" aria-label={`Move ${c} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={14} /></button>
          <button className="btn ghost icon sm" aria-label={`Move ${c} down`} disabled={i === items.length - 1} onClick={() => move(i, 1)}><ArrowDown size={14} /></button>
          <button className="btn ghost icon sm" aria-label={`Remove ${c}`} onClick={() => setItems((xs) => xs.filter((_, k) => k !== i))}><Trash2 size={14} /></button>
        </div>
      ))}
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <button className="btn sm ghost" disabled={items.length >= 30} onClick={() => setItems((xs) => [...xs, ""])}>
          <Plus size={14} /> Add category
        </button>
        <span style={{ flex: 1 }} />
        {dirty && <button className="btn sm" disabled={busy} onClick={() => setItems(saved)}>Discard</button>}
        <button className="btn sm primary" disabled={busy || !dirty || !!problem} onClick={save}>Save</button>
      </div>
      {(problem || err) && <div className="error-banner">{problem || err}</div>}
    </div>
  );
}

const AUDIT_ACTIONS = [
  "auth.login", "auth.logout",
  "auth.mfa_setup", "auth.mfa_enroll", "auth.mfa_verify", "auth.mfa_failed", "auth.mfa_recovery_codes",
  "study.list", "study.open", "study.view_data", "study.view_trends", "study.analysis", "study.access_denied",
  "study.review", "study.assign", "study.report", "study.export", "study.snapshot", "study.detect", "study.detection_review", "study.priors",
  "study.document_upload", "study.document_download", "study.document_delete",
  "annotation.view", "annotation.create", "annotation.update", "annotation.delete", "annotation.sync",
  "report.view", "report.create", "report.update", "report.submit", "report.recall", "report.return", "report.sign", "report.addendum",
  "report.discard", "report.pdf", "video.view", "video.convert", "video.align", "search.run", "notification.list",
  "montage.create", "montage.update", "montage.delete",
  "admin.audit_view", "admin.problems_view", "admin.study_remove", "admin.study_restore", "admin.relink_view", "admin.study_relink", "admin.rescan", "admin.categories_update", "admin.report_templates_update",
  "admin.users_view", "admin.mfa_reset", "admin.mfa_policy", "admin.trainee_rules", "auth.mfa_disable",
];

const POLICIES: { id: MfaPolicy; label: string; desc: string }[] = [
  { id: "off", label: "Off", desc: "Nobody is asked for a second factor, and people can't set one up." },
  { id: "optional", label: "Optional", desc: "People choose in Settings. Those who turn it on are asked at every sign-in." },
  { id: "admins", label: "Required for admins", desc: "Optional for everyone else. Administrators must use it." },
  { id: "required", label: "Required for everyone", desc: "Everyone is asked at every sign-in." },
];

function MfaPolicyPicker({ onChanged }: { onChanged: () => void }) {
  const [info, setInfo] = useState<MfaPolicyInfo | null>(null);
  const [choice, setChoice] = useState<MfaPolicy | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  useEffect(() => {
    api.adminMfaPolicy().then((r) => { setInfo(r); setChoice(r.policy); }, (e: Error) => toast(e.message, "warn"));
  }, [toast]);
  if (!info || !choice) return null;
  const save = async () => {
    const stricter = choice === "required" || choice === "admins";
    const msg = choice === "off"
      ? "Turn two-factor authentication off for everyone? People who set up an authenticator keep it, but aren't asked for a code until it's turned back on."
      : stricter
        ? `Change the policy to "${POLICIES.find((x) => x.id === choice)?.label}"? People it applies to who haven't set up an authenticator, you included, are asked to set one up on their next action.`
        : "Change the two-factor policy?";
    if (!confirm(msg)) return;
    setBusy(true);
    try {
      const r = await api.adminSetMfaPolicy(choice);
      setInfo(r);
      toast("Two-factor policy saved");
      onChanged();
    } catch (e) {
      toast((e as Error).message, "warn");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mfa-policy">
      <b>Two-factor authentication</b>
      <div className="faint" style={{ fontSize: 13 }}>
        Applies to every sign-in method. People whose organization sign-in already confirms a second factor are never asked again.
      </div>
      <div className="mfa-policy-opts" role="radiogroup" aria-label="Two-factor policy">
        {POLICIES.map((o) => (
          <label key={o.id} className={`mfa-policy-opt${choice === o.id ? " on" : ""}`}>
            <input type="radio" name="mfa-policy" checked={choice === o.id} onChange={() => setChoice(o.id)} />
            <span>
              <b>{o.label}</b>
              <small>{o.desc}</small>
            </span>
          </label>
        ))}
      </div>
      <div className="mfa-policy-foot">
        <button className="btn primary sm" disabled={busy || choice === info.policy} onClick={save}>Save</button>
        <span className="faint">
          {info.updated_at
            ? `Set by ${info.updated_by ?? "an administrator"} ${relTime(info.updated_at)}.`
            : `Using the server default (${POLICIES.find((x) => x.id === info.default)?.label ?? info.default}).`}{" "}
          {info.without_authenticator} {info.without_authenticator === 1 ? "person has" : "people have"} no OpenViewer authenticator.
        </span>
      </div>
    </div>
  );
}

function TraineeRulesPicker() {
  const [info, setInfo] = useState<TraineeRules | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  useEffect(() => {
    api.adminTraineeRules().then(setInfo, (e: Error) => toast(e.message, "warn"));
  }, [toast]);
  if (!info) return null;
  const save = async (on: boolean) => {
    setBusy(true);
    try {
      setInfo(await api.adminSetTraineeRules(on));
      toast(on ? "Trainees now need an attending" : "Trainees no longer need an attending");
    } catch (e) {
      toast((e as Error).message, "warn");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mfa-policy">
      <b>Trainees</b>
      <label className={`mfa-policy-opt${info.require_attending ? " on" : ""}`}>
        <input type="checkbox" checked={info.require_attending} disabled={busy} onChange={(e) => save(e.target.checked)} />
        <span>
          <b>Require an attending</b>
          <small>
            Only attendings add addenda to signed reports, mark studies reviewed and reopen them. Trainees can still start a
            review. Either way, a trainee's report needs a co-signature.
          </small>
        </span>
      </label>
      {info.updated_at && <div className="faint" style={{ fontSize: 12.5 }}>Set by {info.updated_by ?? "an administrator"} {relTime(info.updated_at)}.</div>}
    </div>
  );
}

function Users() {
  const [items, setItems] = useState<AdminUser[] | null>(null);
  const [err, setErr] = useState("");
  const toast = useToast();
  const load = useCallback(() => api.adminUsers().then((r) => setItems(r.items), (e: Error) => setErr(e.message)), []);
  useEffect(() => {
    load();
  }, [load]);
  const reset = async (u: AdminUser) => {
    if (!confirm(`Reset the authenticator of ${u.name}? They are signed out everywhere and set up a new authenticator at their next sign-in. Only do this after confirming who is asking.`)) return;
    try {
      await api.adminMfaReset(u.id);
      toast(`Authenticator reset for ${u.name}`);
      load();
    } catch (e) {
      toast((e as Error).message, "warn");
    }
  };
  if (!items) return err ? <div className="error-banner">{err}</div> : null;
  return (
    <div className="card">
      <MfaPolicyPicker onChanged={load} />
      <TraineeRulesPicker />
      <div style={{ padding: "14px 16px 0" }}>
        <b>People who have signed in</b>
        <div className="faint" style={{ fontSize: 13 }}>
          Resetting someone's authenticator signs them out; they set up a new one if the policy requires it.
        </div>
      </div>
      <table className="tbl">
        <thead>
          <tr>
            <th>Name</th>
            <th>Last sign-in</th>
            <th>OpenViewer authenticator</th>
            <th>Recovery codes</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {items.map((u) => (
            <tr key={u.id}>
              <td>{u.name}{u.me && <span className="faint"> (you)</span>}<div className="faint mono" style={{ fontSize: 11 }}>{u.id}</div></td>
              <td>{u.last_sign_in ? relTime(u.last_sign_in) : "—"}</td>
              <td>
                {u.authenticator === "enabled" ? <span className="badge ok">Set up</span> : u.authenticator === "pending" ? <span className="badge warn">Set-up not finished</span> : <span className="faint">None</span>}
                {u.locked && <span className="badge err" style={{ marginLeft: 6 }}>Locked</span>}
              </td>
              <td className="tnum">{u.authenticator === "enabled" ? u.recovery_left : "—"}</td>
              <td style={{ textAlign: "right" }}>
                {u.authenticator && (
                  <button className="btn sm" disabled={u.me} title={u.me ? "Ask another administrator to reset your own authenticator" : "Remove this authenticator and sign the person out"} onClick={() => reset(u)}>
                    Reset
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const EMPTY_SECTIONS: ReportSections = { history: "", technique: "", findings: "", impression: "", correlation: "" };

function Templates() {
  const [data, setData] = useState<ReportTemplates | null>(null);
  const [items, setItems] = useState<ReportTemplate[]>([]);
  const [open, setOpen] = useState(0);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const toast = useToast();
  useEffect(() => {
    api.reportTemplates().then((r) => {
      setData(r);
      setItems(r.items);
    }).catch((e) => setErr((e as Error).message));
  }, []);
  if (!data) return err ? <div className="error-banner">{err}</div> : null;
  const names = items.map((t) => t.name.trim().toLowerCase());
  const problem = items.some((t) => !t.name.trim())
    ? "Every template needs a name."
    : names.some((n, i) => names.indexOf(n) !== i)
      ? "Each template name may appear only once."
      : "";
  const strip = (xs: ReportTemplate[]) => JSON.stringify(xs.map((t) => [t.name.trim(), t.sections]));
  const dirty = strip(items) !== strip(data.items);
  const edit = (i: number, patch: Partial<ReportTemplate>) => setItems((xs) => xs.map((t, k) => (k === i ? { ...t, ...patch } : t)));
  const move = (i: number, d: number) =>
    setItems((xs) => {
      const j = i + d;
      if (j < 0 || j >= xs.length) return xs;
      const next = [...xs];
      [next[i], next[j]] = [next[j], next[i]];
      setOpen(j);
      return next;
    });
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api.saveReportTemplates(items.map((t) => ({ ...t, name: t.name.trim() })));
      setData(r);
      setItems(r.items);
      toast("Report templates saved");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const t = items[open];
  return (
    <>
    <div className="card tpl-editor">
      <div>
        <b>Interpretation report templates</b>
        <div className="faint" style={{ fontSize: 13 }}>
          Starting text a reader picks when starting a report. Changing a template doesn't change reports already started.
          Don't put patient information in templates.
        </div>
      </div>
      <div className="tpl-grid">
        <div className="tpl-list">
          {items.map((x, i) => (
            <div key={i} className={`tpl-item ${i === open ? "on" : ""}`}>
              <button className="tpl-name" onClick={() => setOpen(i)}>{x.name.trim() || <i className="faint">Untitled</i>}</button>
              <button className="btn ghost icon sm" aria-label={`Move ${x.name} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={14} /></button>
              <button className="btn ghost icon sm" aria-label={`Move ${x.name} down`} disabled={i === items.length - 1} onClick={() => move(i, 1)}><ArrowDown size={14} /></button>
              <button className="btn ghost icon sm" aria-label={`Remove ${x.name}`} onClick={() => { setItems((xs) => xs.filter((_, k) => k !== i)); setOpen(0); }}><Trash2 size={14} /></button>
            </div>
          ))}
          <button className="btn sm ghost" disabled={items.length >= 30} onClick={() => { setItems((xs) => [...xs, { name: "", sections: { ...EMPTY_SECTIONS } }]); setOpen(items.length); }}>
            <Plus size={14} /> Add template
          </button>
        </div>
        {t ? (
          <div className="tpl-form">
            <label className="tpl-field">
              <span>Name</span>
              <input className="input" maxLength={80} value={t.name} onChange={(e) => edit(open, { name: e.target.value })} />
            </label>
            {data.sections.map(({ key, label }) => (
              <label key={key} className="tpl-field">
                <span>{label}</span>
                <textarea
                  className="input rp-input"
                  rows={key === "findings" ? 6 : 2}
                  maxLength={8000}
                  value={t.sections[key]}
                  onChange={(e) => edit(open, { sections: { ...t.sections, [key]: e.target.value } })}
                />
              </label>
            ))}
          </div>
        ) : (
          <div className="empty">No templates. Readers start from a blank report.</div>
        )}
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <span style={{ flex: 1 }} />
        {dirty && <button className="btn sm" disabled={busy} onClick={() => { setItems(data.items); setOpen(0); }}>Discard</button>}
        <button className="btn sm primary" disabled={busy || !dirty || !!problem} onClick={save}>Save</button>
      </div>
      {(problem || err) && <div className="error-banner">{problem || err}</div>}
    </div>
    <div className="card tpl-editor">
      <div>
        <b>Shared report phrases</b>
        <div className="faint" style={{ fontSize: 13 }}>
          Text every reader can insert into a report: from a section's phrase menu, or by typing a full stop and the code, then Space.
          Readers also keep phrases of their own, which win over a shared phrase with the same code.
        </div>
      </div>
      <PhraseEditor scope="shared" sections={data.sections} />
    </div>
    </>
  );
}

function Audit() {
  const [items, setItems] = useState<AuditEvent[]>([]);
  const [action, setAction] = useState("");
  const [actor, setActor] = useState("");
  const load = useCallback(
    (before?: number) =>
      api.audit({ action, actor, before_id: before }).then((r) => setItems((cur) => (before ? [...cur, ...r.items] : r.items))),
    [action, actor],
  );
  useEffect(() => {
    load();
  }, [load]);
  return (
    <>
      <div style={{ display: "flex", gap: 10 }}>
        <select className="select" value={action} onChange={(e) => setAction(e.target.value)} aria-label="Filter by action">
          <option value="">All actions</option>
          {AUDIT_ACTIONS.map((a) => (
            <option key={a}>{a}</option>
          ))}
        </select>
        <input className="input" placeholder="User (sub or name)" value={actor} onChange={(e) => setActor(e.target.value)} />
      </div>
      <div className="card">
        <table className="tbl">
          <thead>
            <tr>
              <th>When</th>
              <th>User</th>
              <th>Action</th>
              <th>Outcome</th>
              <th>Study</th>
              <th>IP</th>
            </tr>
          </thead>
          <tbody>
            {items.map((e) => (
              <tr key={e.id}>
                <td className="tnum" style={{ whiteSpace: "nowrap" }}>{new Date(e.at).toLocaleString()}</td>
                <td>{e.actor_name || e.actor}</td>
                <td className="mono" style={{ fontSize: 12 }}>{e.action}</td>
                <td>
                  <span className={e.outcome === "success" ? "badge" : "badge err"}>{e.outcome}</span>
                </td>
                <td className="mono faint" style={{ fontSize: 11 }}>{e.study_id?.slice(0, 8) ?? ""}</td>
                <td className="mono faint" style={{ fontSize: 12 }}>{e.ip}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {items.length === 0 && (
          <div className="empty">
            <ScrollText size={28} />
            No events
          </div>
        )}
      </div>
      {items.length >= 100 && (
        <button className="btn" onClick={() => load(items[items.length - 1].id)}>
          Load older
        </button>
      )}
    </>
  );
}
