import qrcode from "qrcode-generator";
import { Check, Copy, Download, KeyRound, LogOut, ShieldCheck, Smartphone } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Me } from "../api";

/** The second step of signing in: set up an authenticator app, or enter its code. */
export default function Mfa({ me, onDone, onLogout }: { me: Me; onDone: () => void; onLogout: () => void }) {
  const [codes, setCodes] = useState<string[] | null>(null); // shown once, right after set-up
  return (
    <div className="login-wrap">
      <div className="login-card card mfa-card">
        <div className="brand-mark" style={{ width: 44, height: 44, borderRadius: 12 }}>
          <ShieldCheck size={24} strokeWidth={2.2} />
        </div>
        {codes ? (
          <SavedCodes codes={codes} onDone={onDone} />
        ) : me.mfa.enrolled ? (
          <Verify onDone={onDone} />
        ) : (
          <Enrol name={me.name} onEnabled={setCodes} />
        )}
        <div className="mfa-foot">
          <span className="faint">Signed in as {me.name}</span>
          <button className="btn ghost sm" onClick={onLogout}>
            <LogOut size={14} /> Sign out
          </button>
        </div>
      </div>
    </div>
  );
}

function CodeInput({ onSubmit, busy, recovery }: { onSubmit: (code: string) => void; busy: boolean; recovery?: boolean }) {
  const [v, setV] = useState("");
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => ref.current?.focus(), [recovery]);
  const ready = recovery ? v.replace(/[^a-z0-9]/gi, "").length === 10 : /^\d{6}$/.test(v);
  return (
    <form
      className="mfa-code"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready && !busy) onSubmit(v);
      }}
    >
      <input
        ref={ref}
        className="input mono"
        aria-label={recovery ? "Recovery code" : "6-digit code"}
        placeholder={recovery ? "xxxxx-xxxxx" : "123456"}
        inputMode={recovery ? "text" : "numeric"}
        autoComplete="one-time-code"
        maxLength={recovery ? 13 : 6}
        value={v}
        onChange={(e) => {
          const next = recovery ? e.target.value : e.target.value.replace(/\D/g, "");
          setV(next);
          // An authenticator code submits itself once complete.
          if (!recovery && next.length === 6 && !busy) onSubmit(next);
        }}
      />
      <button className="btn primary" disabled={!ready || busy}>{busy ? "Checking…" : "Continue"}</button>
    </form>
  );
}

function Verify({ onDone }: { onDone: () => void }) {
  const [recovery, setRecovery] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [key, setKey] = useState(0);
  const submit = async (code: string) => {
    setBusy(true);
    setErr("");
    try {
      await api.mfaVerify(code);
      onDone();
    } catch (e) {
      setErr((e as Error).message);
      setKey((k) => k + 1); // clear the field for the next try
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <h1>Two-factor authentication</h1>
      <p>
        {recovery
          ? "Enter one of the recovery codes you saved when you set up your authenticator. Each code works once."
          : "Enter the 6-digit code from your authenticator app."}
      </p>
      <div className="stack">
        <CodeInput key={`${recovery}-${key}`} onSubmit={submit} busy={busy} recovery={recovery} />
        {err && <div className="error-banner" role="alert">{err}</div>}
        <button className="btn ghost sm mfa-switch" onClick={() => { setRecovery((r) => !r); setErr(""); }}>
          {recovery ? <><Smartphone size={14} /> Use my authenticator app</> : <><KeyRound size={14} /> Use a recovery code instead</>}
        </button>
        <div className="faint mfa-help">Lost your phone and your recovery codes? Ask an administrator to reset your authenticator.</div>
      </div>
    </>
  );
}

/** Set up an authenticator app: scan, confirm a code. At sign-in, or from Settings (``inline``). */
export function Enrol({ name, onEnabled, inline }: { name: string; onEnabled: (codes: string[]) => void; inline?: boolean }) {
  const [setup, setSetup] = useState<{ secret: string; uri: string; issuer: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [key, setKey] = useState(0);
  const started = useRef(false);
  useEffect(() => {
    if (started.current) return; // each call makes a new secret: ask once
    started.current = true;
    api.mfaSetup().then(setSetup, (e: Error) => setErr(e.message));
  }, []);
  const qr = useMemo(() => {
    if (!setup) return "";
    const q = qrcode(0, "M");
    q.addData(setup.uri);
    q.make();
    return q.createDataURL(4, 4); // 4-module quiet zone, as scanners expect
  }, [setup]);
  const submit = async (code: string) => {
    setBusy(true);
    setErr("");
    try {
      onEnabled((await api.mfaEnable(code)).recovery_codes);
    } catch (e) {
      setErr((e as Error).message);
      setKey((k) => k + 1);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      {!inline && <h1>Set up two-factor authentication</h1>}
      <p>
        {inline
          ? "Once it's on, OpenViewer asks for a code from your phone each time you sign in."
          : "Your organization requires a second step when you sign in to OpenViewer."}{" "}
        Use an authenticator app on your phone, such as Microsoft Authenticator, Google Authenticator or 1Password.
      </p>
      <div className="stack">
        <ol className="mfa-steps">
          <li>
            <div>In the app, add an account and scan this code.</div>
            <div className="mfa-qr">{qr ? <img src={qr} alt={`QR code for ${setup?.issuer} (${name})`} width={180} height={180} /> : <div className="mfa-qr-empty" />}</div>
            {setup && (
              <details className="mfa-manual">
                <summary>Can't scan? Enter this key instead</summary>
                <div className="mono mfa-secret">{setup.secret.match(/.{1,4}/g)?.join(" ")}</div>
                <div className="faint">Time-based, 6 digits, every 30 seconds.</div>
              </details>
            )}
          </li>
          <li>
            <div>Enter the 6-digit code the app shows.</div>
            <CodeInput key={key} onSubmit={submit} busy={busy || !setup} />
          </li>
        </ol>
        {err && <div className="error-banner" role="alert">{err}</div>}
      </div>
    </>
  );
}

export function SavedCodes({ codes, onDone, inline }: { codes: string[]; onDone: () => void; inline?: boolean }) {
  const [ok, setOk] = useState(false);
  return (
    <>
      {inline ? <b>Save your recovery codes</b> : <h1>Save your recovery codes</h1>}
      <p>If you lose your phone, each of these codes lets you sign in once. They are shown only now.</p>
      <div className="stack">
        <RecoveryCodes codes={codes} />
        <label className="mfa-confirm">
          <input type="checkbox" checked={ok} onChange={(e) => setOk(e.target.checked)} /> I've stored these codes somewhere safe
        </label>
        <button className={inline ? "btn primary" : "btn primary mfa-continue"} disabled={!ok} onClick={onDone}>
          {inline ? "Done" : "Continue to OpenViewer"}
        </button>
      </div>
    </>
  );
}

/** A list of recovery codes with copy and download. */
export function RecoveryCodes({ codes }: { codes: string[] }) {
  const [copied, setCopied] = useState(false);
  const text = `OpenViewer recovery codes (each works once)\n\n${codes.join("\n")}\n`;
  const download = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = "openviewer-recovery-codes.txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      window.prompt("Copy your recovery codes:", codes.join(" "));
    }
  };
  return (
    <div className="recovery">
      <ul className="recovery-codes mono">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
      <div className="recovery-actions">
        <button className="btn sm" onClick={copy}>{copied ? <><Check size={14} /> Copied</> : <><Copy size={14} /> Copy</>}</button>
        <button className="btn sm" onClick={download}><Download size={14} /> Download</button>
      </div>
    </div>
  );
}
