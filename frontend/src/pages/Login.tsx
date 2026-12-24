import { Activity, KeyRound, ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../api";

export default function Login({ onLoggedIn, expired, signOutFailed }: { onLoggedIn: () => void; expired: boolean; signOutFailed: boolean }) {
  const [mode, setMode] = useState<"sso" | "dev" | "unconfigured" | null>(null);
  const [providers, setProviders] = useState<{ id: string; label: string; login_path: string }[]>([]);
  const [user, setUser] = useState("clinician");
  const [groups, setGroups] = useState("openviewer-user, eeg-icu");
  const [adminGroup, setAdminGroup] = useState("");
  const [traineeGroup, setTraineeGroup] = useState("");
  const [err, setErr] = useState("");
  const params = new URLSearchParams(location.search);
  const loginError = params.get("login_error");

  useEffect(() => {
    api
      .authConfig()
      .then((c) => {
        setProviders(c.providers);
        setMode(c.mode);
        if (c.dev_groups?.length) setGroups(c.dev_groups.join(", "));
        setAdminGroup(c.dev_admin_group ?? "");
        setTraineeGroup(c.dev_trainee_group ?? "");
      })
      .catch(() => setMode("unconfigured"));
  }, []);

  const sso = (loginPath: string) => {
    let back = location.pathname + location.search.replace(/[?&]login_error=[^&]*/, "");
    if (!back.startsWith("/") || back.startsWith("/login/")) back = "/";
    window.location.assign(`${loginPath}?return_to=${encodeURIComponent(back)}`);
  };

  const devLogin = async () => {
    setErr("");
    try {
      await api.devLogin(
        user.trim(),
        groups.split(",").map((g) => g.trim()).filter(Boolean),
      );
      onLoggedIn();
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  return (
    <div className="login-wrap">
      <div className="login-card card">
        <div className="brand-mark" style={{ width: 44, height: 44, borderRadius: 12 }}>
          <Activity size={24} strokeWidth={2.4} />
        </div>
        <h1>Sign in to OpenViewer</h1>
        <p>Review EEG studies, trends and clinical annotations from anywhere on your network.</p>

        <div className="stack">
          {expired && <div className="warn-banner">Your session ended. Please sign in again.</div>}
          {signOutFailed && (
            <div className="error-banner" role="alert">
              The server could not be reached, so you may still be signed in. Close the browser, or reload this page and sign out again.
            </div>
          )}
          {loginError === "no_role" && (
            <div className="error-banner">Your account isn't assigned to an OpenViewer role. Contact your administrator.</div>
          )}
          {loginError && loginError !== "no_role" && <div className="error-banner">Sign-in failed. Please try again.</div>}

          {mode === "sso" &&
            providers.map((p, i) => (
              <button
                key={p.id}
                className={i === 0 ? "btn primary" : "btn"}
                style={{ height: 42 }}
                onClick={() => sso(p.login_path)}
              >
                <KeyRound size={17} /> {p.label}
              </button>
            ))}

          {mode === "dev" && (
            <>
              <div className="warn-banner">Development sign-in. Disabled automatically in production.</div>
              <div className="field">
                <label htmlFor="u">Username</label>
                <input id="u" className="input" value={user} onChange={(e) => setUser(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="g">Groups (comma separated)</label>
                <input id="g" className="input" value={groups} onChange={(e) => setGroups(e.target.value)} />
                <div className="faint" style={{ fontSize: 12 }}>
                  Prefilled with the user role and every location's group.
                  {adminGroup && <> Add <span className="mono">{adminGroup}</span> for the Admin page.</>}
                  {traineeGroup && <> Add <span className="mono">{traineeGroup}</span> to sign in as a trainee, whose reports need a co-signature.</>}
                </div>
              </div>
              {err && <div className="error-banner">{err}</div>}
              <button className="btn primary" style={{ height: 42 }} onClick={devLogin}>
                Sign in
              </button>
            </>
          )}

          {mode === "unconfigured" && <div className="error-banner">Single sign-on is not configured on this server.</div>}
        </div>

        <div className="fine">
          <ShieldCheck size={13} style={{ verticalAlign: -2, marginRight: 5 }} />
          Access is restricted to authorized clinical staff. Activity is logged for compliance.
        </div>
      </div>
    </div>
  );
}
