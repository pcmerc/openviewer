import { useState } from "react";
import { api, type Me } from "../api";
import { RecoveryCodes } from "./Mfa";
import { Ctl, Switch } from "../components/ui";
import { DEFAULT_PREFS, HFFS, LFFS, resetPrefs, SENSITIVITIES, TIMEBASES, usePrefs } from "../prefs";

const MONTAGES = [
  ["double_banana", "Bipolar longitudinal (double banana)"],
  ["transverse", "Bipolar transverse"],
  ["average", "Average reference"],
  ["referential", "Referential (as recorded)"],
  ["reduced", "Reduced (left/right)"],
] as const;

export default function Settings({ me }: { me: Me }) {
  const [prefs, set] = usePrefs();
  const [tab, setTab] = useState<"display" | "eeg" | "account">("display");

  return (
    <div className="page">
      <div className="page-inner">
        <h1>Settings</h1>
        <div className="tabs" role="tablist">
          {(["display", "eeg", "account"] as const).map((t) => (
            <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
              {t === "display" ? "Display" : t === "eeg" ? "EEG defaults" : "Account"}
            </button>
          ))}
        </div>

        {tab === "display" && (
          <div className="card settings-group">
            <Setting title="Theme" desc="Dark mode reduces glare in reading rooms and ICUs.">
              <div className="seg">
                {(["dark", "light", "system"] as const).map((t) => (
                  <button key={t} className={prefs.theme === t ? "on" : ""} onClick={() => set({ theme: t })}>
                    {t[0].toUpperCase() + t.slice(1)}
                  </button>
                ))}
              </div>
            </Setting>
            <Setting title="Show patient names" desc="When off, names are reduced to initials on lists and the review screen.">
              <Switch label="Show patient names" checked={prefs.showPatientNames} onChange={(v) => set({ showPatientNames: v })} />
            </Setting>
            <Setting title="Time format" desc="Clock time of day, or time elapsed since the start of recording.">
              <div className="seg">
                <button className={prefs.timeFormat === "clock" ? "on" : ""} onClick={() => set({ timeFormat: "clock" })}>Clock</button>
                <button className={prefs.timeFormat === "elapsed" ? "on" : ""} onClick={() => set({ timeFormat: "elapsed" })}>Elapsed</button>
              </div>
            </Setting>
            <Setting title="Comment order" desc="Sort comments by time.">
              <div className="seg">
                <button className={prefs.commentSort === "asc" ? "on" : ""} onClick={() => set({ commentSort: "asc" })}>Oldest first</button>
                <button className={prefs.commentSort === "desc" ? "on" : ""} onClick={() => set({ commentSort: "desc" })}>Newest first</button>
              </div>
            </Setting>
            <Setting title="Grid lines" desc="One-second divisions on the EEG.">
              <Switch label="Grid lines" checked={prefs.showGrid} onChange={(v) => set({ showGrid: v })} />
            </Setting>
            <Setting title="Channel colours" desc="One colour for every trace, or left hemisphere blue, right red, midline neutral and non-EEG channels green.">
              <div className="seg">
                <button className={prefs.traceColors === "single" ? "on" : ""} onClick={() => set({ traceColors: "single" })}>One colour</button>
                <button className={prefs.traceColors === "hemisphere" ? "on" : ""} onClick={() => set({ traceColors: "hemisphere" })}>By hemisphere</button>
              </div>
            </Setting>
            <Setting title="Calibration mark" desc="Scale bar showing 10 mm of amplitude and 1 second.">
              <Switch label="Calibration mark" checked={prefs.showCalibration} onChange={(v) => set({ showCalibration: v })} />
            </Setting>
            <Setting title="Trends panel" desc="FFT spectrograms, aEEG, alpha/delta ratio and suppression above the EEG.">
              <Switch label="Trends panel" checked={prefs.showTrends} onChange={(v) => set({ showTrends: v })} />
            </Setting>
          </div>
        )}

        {tab === "eeg" && (
          <div className="card settings-group">
            <Setting title="Montage" desc="Preferred montage. Studies with too few electrodes for it open in the best available montage.">
              <Ctl label="Montage" value={prefs.montage} options={MONTAGES.map((m) => m[0]) as string[]} onChange={(v) => set({ montage: v })} format={(v) => MONTAGES.find((m) => m[0] === v)?.[1] ?? v} />
            </Setting>
            <Setting title="Timebase" desc="Seconds of EEG per page.">
              <Ctl label="Time" value={prefs.timebase} options={TIMEBASES} onChange={(v) => set({ timebase: v })} format={(v) => `${v} s`} />
            </Setting>
            <Setting title="Sensitivity" desc="Microvolts per millimetre.">
              <Ctl label="Sens" value={prefs.sensitivity} options={SENSITIVITIES} onChange={(v) => set({ sensitivity: v })} format={(v) => `${v} µV/mm`} />
            </Setting>
            <Setting title="Low-frequency filter" desc="High-pass cut-off.">
              <Ctl label="LFF" value={prefs.lff} options={LFFS} onChange={(v) => set({ lff: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} />
            </Setting>
            <Setting title="High-frequency filter" desc="Low-pass cut-off.">
              <Ctl label="HFF" value={prefs.hff} options={HFFS} onChange={(v) => set({ hff: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} />
            </Setting>
            <Setting title="Notch filter" desc="Mains interference (60 Hz in North America, 50 Hz elsewhere).">
              <Ctl label="Notch" value={prefs.notch} options={[null, 50, 60]} onChange={(v) => set({ notch: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} />
            </Setting>
            <Setting title="Reset" desc="Restore all display and EEG preferences to their defaults.">
              <button className="btn" onClick={() => confirm("Reset all preferences?") && resetPrefs()} disabled={JSON.stringify(prefs) === JSON.stringify(DEFAULT_PREFS)}>
                Reset to defaults
              </button>
            </Setting>
          </div>
        )}

        {tab === "account" && (
          <div className="card settings-group">
            <Setting title="Signed in as" desc={me.email || me.sub}>
              <b>{me.name}</b>
            </Setting>
            <Setting title="Roles" desc="Assigned through your organization's identity provider.">
              <div className="chips">{me.roles.map((r) => <span key={r} className="badge">{r}</span>)}</div>
            </Setting>
            <Setting title="Automatic sign-out" desc="You are signed out after this period of inactivity.">
              <span className="tnum">{me.idle_timeout_minutes} minutes</span>
            </Setting>
            <TwoFactor me={me} />
          </div>
        )}
        <p className="faint" style={{ fontSize: 12 }}>Preferences are stored in this browser only and contain no patient information.</p>
      </div>
    </div>
  );
}

const MFA_LABEL = {
  idp: "Confirmed by your organization's sign-in",
  totp: "Authenticator app",
  recovery: "Recovery code (this session)",
  none: "Not confirmed",
} as const;

function TwoFactor({ me }: { me: Me }) {
  const [left, setLeft] = useState(me.mfa.recovery_left);
  const [asking, setAsking] = useState(false);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [err, setErr] = useState("");
  const renew = async () => {
    setErr("");
    try {
      const r = await api.mfaRecoveryCodes(code);
      setCodes(r.recovery_codes);
      setLeft(r.recovery_codes.length);
      setAsking(false);
      setCode("");
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  return (
    <>
      <Setting title="Two-factor authentication" desc="Required at every sign-in.">
        <span>{me.mfa.method ? MFA_LABEL[me.mfa.method] : "—"}</span>
      </Setting>
      {me.mfa.enrolled && (
        <Setting title="Recovery codes" desc="Each lets you sign in once without your phone. Getting new ones cancels the old ones.">
          <div className="mfa-renew">
            <span className="tnum">{left} left</span>
            {!asking && !codes && <button className="btn sm" onClick={() => setAsking(true)}>Get new codes</button>}
          </div>
        </Setting>
      )}
      {asking && (
        <div className="setting mfa-renew-form">
          <span>Enter a code from your authenticator app to confirm.</span>
          <form onSubmit={(e) => { e.preventDefault(); renew(); }} className="mfa-code">
            <input className="input mono" aria-label="6-digit code" inputMode="numeric" autoComplete="one-time-code" maxLength={6}
              value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} autoFocus />
            <button className="btn primary sm" disabled={code.length !== 6}>Confirm</button>
            <button type="button" className="btn ghost sm" onClick={() => { setAsking(false); setErr(""); }}>Cancel</button>
          </form>
          {err && <div className="error-banner">{err}</div>}
        </div>
      )}
      {codes && (
        <div className="setting mfa-renew-form">
          <span>Your new recovery codes. They are shown only now.</span>
          <RecoveryCodes codes={codes} />
        </div>
      )}
    </>
  );
}

function Setting({ title, desc, children }: { title: string; desc: string; children: React.ReactNode }) {
  return (
    <div className="setting">
      <div className="l">
        <b>{title}</b>
        <span>{desc}</span>
      </div>
      {children}
    </div>
  );
}
