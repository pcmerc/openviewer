import { Activity, LayoutList, LogOut, Search as SearchIcon, Settings as SettingsIcon, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, onMfaRequired, onUnauthorized, setCsrfToken, type Me } from "./api";
import Notifications from "./components/Notifications";
import { initials, ToastProvider } from "./components/ui";
import Admin from "./pages/Admin";
import Report from "./pages/Report";
import Login from "./pages/Login";
import Mfa from "./pages/Mfa";
import Review from "./pages/Review";
import Search, { forgetSearch } from "./pages/Search";
import Settings from "./pages/Settings";
import Studies from "./pages/Studies";
import { usePrefs } from "./prefs";
import { navigate, useRoute } from "./router";

// Custom-JWT sign-in returns the browser to /login/complete#token=…&state=….
// Read the fragment and strip it from the address bar and history before
// anything renders, so the token does not linger anywhere.
const pendingJwt = (() => {
  if (location.pathname !== "/login/complete") return null;
  const f = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", "/login/complete");
  return { token: f.get("token") ?? "", state: f.get("state") ?? "" };
})();

async function completeJwtSignIn(p: { token: string; state: string }) {
  let to = "/?login_error=1";
  if (p.token && p.state) {
    try {
      to = (await api.jwtExchange(p.token, p.state)).return_to;
    } catch (e) {
      if (e instanceof ApiError && e.message === "no_role") to = "/?login_error=no_role";
    }
  }
  // return_to is validated server-side as a same-origin path.
  window.location.replace(to.startsWith("/") && !to.startsWith("//") ? to : "/");
}

function useTheme() {
  const [prefs] = usePrefs();
  useEffect(() => {
    const apply = () => {
      const sys = window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
      document.documentElement.dataset.theme = prefs.theme === "system" ? sys : prefs.theme;
    };
    apply();
    const mq = window.matchMedia("(prefers-color-scheme: light)");
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, [prefs.theme]);
}

export default function App() {
  useTheme();
  const [me, setMe] = useState<Me | null | undefined>(undefined);
  const [expired, setExpired] = useState(false);
  const [signOutFailed, setSignOutFailed] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const m = await api.me();
      setCsrfToken(m.csrf_token);
      setSignOutFailed(false);
      setMe(m);
    } catch {
      setMe(null);
    }
  }, []);

  useEffect(() => {
    if (pendingJwt) completeJwtSignIn(pendingJwt);
    else refresh();
  }, [refresh]);

  useEffect(
    () =>
      onUnauthorized(() => {
        forgetSearch();
        setMe((cur) => {
          if (cur) setExpired(true);
          return null;
        });
      }),
    [],
  );

  // A request refused for want of the second factor: show the code step.
  useEffect(() => onMfaRequired(() => refresh()), [refresh]);

  const logout = useCallback(async () => {
    forgetSearch();
    setExpired(false);
    setMe(null); // nothing about patients stays on the screen, whatever the server answers
    // Only follow same-origin or the configured Cognito logout endpoint returned by our server.
    const signOut = async () => window.location.assign((await api.logout()).logout_url);
    try {
      await signOut();
    } catch {
      try {
        // Signed in again in another tab: this one's CSRF token is out of date.
        setCsrfToken((await api.me()).csrf_token);
        await signOut();
      } catch (e) {
        if (!(e instanceof ApiError && e.status === 401)) setSignOutFailed(true); // 401: already signed out
      }
    }
  }, []);

  if (me === undefined) return <div className="app" />;
  return (
    <ToastProvider>
      <div className="app">
        {me === null ? (
          <Login onLoggedIn={refresh} expired={expired} signOutFailed={signOutFailed} />
        ) : me.mfa.required ? (
          <Mfa me={me} onDone={refresh} onLogout={logout} />
        ) : (
          <Shell me={me} onLogout={logout} onAccountChange={refresh} />
        )}
      </div>
    </ToastProvider>
  );
}

function Shell({ me, onLogout, onAccountChange }: { me: Me; onLogout: () => void; onAccountChange: () => void }) {
  const route = useRoute();
  // Admin pages are shown to admins only; the server enforces the same rule.
  const isAdmin = me.roles.includes("admin");
  const primaryRole = isAdmin ? "Admin" : me.roles.includes("user") ? "Clinician" : "Developer";

  return (
    <>
      <header className="topbar">
        <div className="brand" onClick={() => navigate("/")}>
          <div className="brand-mark">
            <Activity size={17} strokeWidth={2.4} />
          </div>
          OpenViewer
        </div>
        <nav className="nav">
          <button className={route.name === "studies" || route.name === "review" || route.name === "report" ? "active" : ""} onClick={() => navigate("/")}>
            <LayoutList size={16} /> Studies
          </button>
          <button className={route.name === "search" ? "active" : ""} onClick={() => navigate("/search")}>
            <SearchIcon size={16} /> Search
          </button>
          {isAdmin && (
            <button className={route.name === "admin" ? "active" : ""} onClick={() => navigate("/admin")}>
              <ShieldCheck size={16} /> Admin
            </button>
          )}
          <button className={route.name === "settings" ? "active" : ""} onClick={() => navigate("/settings")}>
            <SettingsIcon size={16} /> Settings
          </button>
        </nav>
        <div className="spacer" />
        <Notifications />
        <div className="user-chip">
          <div>
            <div className="name">{me.name}</div>
            <div className="role">{primaryRole}</div>
          </div>
          <div className="avatar">{initials(me.name)}</div>
        </div>
        <button className="btn ghost icon" title="Sign out" aria-label="Sign out" onClick={onLogout}>
          <LogOut size={17} />
        </button>
      </header>
      <main className="main">
        {route.name === "studies" && <Studies />}
        {route.name === "review" && <Review key={route.id} id={route.id} initialTime={route.t} initialPanel={route.panel} initialPin={route.pin} />}
        {route.name === "report" && <Report key={route.id} id={route.id} />}
        {route.name === "search" && <Search me={me} />}
        {route.name === "settings" && <Settings me={me} onAccountChange={onAccountChange} />}
        {route.name === "admin" && (isAdmin ? <Admin /> : <Studies />)}
      </main>
      <IdleGuard minutes={me.idle_timeout_minutes} onTimeout={onLogout} />
    </>
  );
}

/** Client-side automatic logoff with a one-minute warning (the server enforces the same limit). */
function IdleGuard({ minutes, onTimeout }: { minutes: number; onTimeout: () => void }) {
  const last = useRef(Date.now());
  const [remaining, setRemaining] = useState<number | null>(null);
  useEffect(() => {
    const bump = () => {
      last.current = Date.now();
    };
    const evs = ["pointerdown", "keydown", "wheel", "pointermove"];
    evs.forEach((e) => window.addEventListener(e, bump, { passive: true }));
    const iv = setInterval(() => {
      const left = minutes * 60 - (Date.now() - last.current) / 1000;
      if (left <= 0) onTimeout();
      else setRemaining(left <= 60 ? Math.ceil(left) : null);
    }, 1000);
    return () => {
      evs.forEach((e) => window.removeEventListener(e, bump));
      clearInterval(iv);
    };
  }, [minutes, onTimeout]);
  if (remaining === null) return null;
  return (
    <div className="overlay">
      <div className="modal card" role="alertdialog" aria-labelledby="idle-title">
        <h3 id="idle-title">Still there?</h3>
        <p className="muted" style={{ margin: 0 }}>
          For patient privacy you'll be signed out in <b className="tnum">{remaining}s</b> due to inactivity.
        </p>
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
          <button className="btn ghost" onClick={onTimeout}>
            Sign out
          </button>
          <button
            className="btn primary"
            onClick={() => {
              api.me().catch(() => {});
            }}
          >
            Stay signed in
          </button>
        </div>
      </div>
    </div>
  );
}
