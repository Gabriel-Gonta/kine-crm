import { createContext, lazy, Suspense, useContext, useEffect, useState, type FormEvent, type ReactNode } from "react";
import QRCode from "qrcode";
import { api, onUnauthorized, setCsrf } from "./lib/api";
import { fmt, navigate, ROLE_LABEL, useInterval, useLocation } from "./lib/util";
import { Avatar, Button, Card, ErrorBox, Field, Icon, Link, Loading, Modal, ToastProvider } from "./ui/kit";
import { AskHost } from "./ui/controls";

export type User = {
  id: string; email: string; first_name: string; last_name: string; role: "titulaire" | "kine" | "remplacant" | "secretariat";
  color: string; rpps: string; must_change_password: number; totp_enabled: number;
};
type Me = { user: User; csrf: string; cabinet: { name: string } };

const MeCtx = createContext<Me | null>(null);
export const useMe = () => useContext(MeCtx)!;
export const isClinical = (u: User) => u.role !== "secretariat";

const Journee = lazy(() => import("./pages/Journee"));
const Agenda = lazy(() => import("./pages/Agenda"));
const Patients = lazy(() => import("./pages/Patients"));
const PatientFile = lazy(() => import("./pages/PatientFile"));
const Seance = lazy(() => import("./pages/Seance"));
const Messagerie = lazy(() => import("./pages/Messagerie"));
const Porte = lazy(() => import("./pages/Porte"));
const Exercices = lazy(() => import("./pages/Exercices"));
const Accueil = lazy(() => import("./pages/Accueil"));
const Documents = lazy(() => import("./pages/Documents"));
const Facturation = lazy(() => import("./pages/Facturation"));
const Compta = lazy(() => import("./pages/Compta"));
const Pilotage = lazy(() => import("./pages/Pilotage"));
const Equipe = lazy(() => import("./pages/Equipe"));
const Reglages = lazy(() => import("./pages/Reglages"));
const Audit = lazy(() => import("./pages/Audit"));
const Compte = lazy(() => import("./pages/Compte"));
const PortalApp = lazy(() => import("./portal/PortalApp"));
const Salle = lazy(() => import("./portal/Salle"));
// Démo autonome (serveur dans le navigateur) : présente seulement dans cette version de l'appli.
const DemoPanel = import.meta.env.VITE_BROWSER_DEMO === "1" ? lazy(() => import("./demo/DemoPanel")) : null;
const demoPanel = DemoPanel ? <Suspense fallback={null}><DemoPanel /></Suspense> : null;

export default function App() {
  const { path } = useLocation();
  if (path === "/patient" || path.startsWith("/patient/")) return <Suspense fallback={<Loading />}><ToastProvider><PortalApp /><AskHost />{demoPanel}</ToastProvider></Suspense>;
  if (path.startsWith("/salle/")) return <Suspense fallback={<Loading />}><Salle token={path.split("/")[2] ?? ""} />{demoPanel}</Suspense>;
  return (
    <ToastProvider>
      <StaffApp />
      <AskHost />
      {demoPanel}
    </ToastProvider>
  );
}

function StaffApp() {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  async function refresh() {
    try {
      const m = await api.get<Me>("/auth/me");
      setCsrf(m.csrf);
      setMe(m);
    } catch {
      setMe(null);
    } finally {
      setChecked(true);
    }
  }
  useEffect(() => {
    void refresh();
    const onAuth = () => void refresh();
    window.addEventListener("bk-auth", onAuth);
    const off = onUnauthorized(() => setMe(null));
    return () => { window.removeEventListener("bk-auth", onAuth); off(); };
  }, []);
  if (!checked) return <div className="login-wrap"><Loading /></div>;
  if (!me) return <Login onDone={refresh} />;
  return (
    <MeCtx.Provider value={me}>
      <Shell onLogout={() => setMe(null)} />
    </MeCtx.Provider>
  );
}

// ---------------------------------------------------------------------------- connexion
type LoginRes = { csrf: string; mfa_required: boolean; mfa_setup_required: boolean; must_change_password: boolean };

function Login({ onDone }: { onDone: () => void }) {
  const [step, setStep] = useState<"login" | "mfa" | "setup" | "password">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [mustChange, setMustChange] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [setup, setSetup] = useState<{ secret: string; uri: string; qr: string } | null>(null);
  const [newPwd, setNewPwd] = useState("");
  const [newPwd2, setNewPwd2] = useState("");

  async function go(fn: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const submitLogin = (e: FormEvent) => {
    e.preventDefault();
    void go(async () => {
      const r = await api.post<LoginRes>("/auth/login", { email, password });
      setCsrf(r.csrf);
      setMustChange(r.must_change_password);
      if (r.mfa_required) setStep("mfa");
      else if (r.mfa_setup_required) {
        const s = await api.get<{ secret: string; uri: string }>("/auth/totp/setup");
        setSetup({ ...s, qr: await QRCode.toDataURL(s.uri, { margin: 1, width: 220, color: { dark: "#1E1B18", light: "#FFFFFF" } }) });
        setStep("setup");
      } else if (r.must_change_password) setStep("password");
      else onDone();
    });
  };
  const submitCode = (e: FormEvent) => {
    e.preventDefault();
    void go(async () => {
      await api.post(step === "setup" ? "/auth/totp/enable" : "/auth/mfa", { code: code.replace(/\s/g, "") });
      if (mustChange) setStep("password");
      else onDone();
    });
  };
  const submitPassword = (e: FormEvent) => {
    e.preventDefault();
    if (newPwd !== newPwd2) return setError("Les deux mots de passe ne sont pas identiques.");
    void go(async () => {
      await api.post("/auth/password", { current: password, new: newPwd });
      onDone();
    });
  };

  return (
    <div className="login-wrap">
      <Card className="login-card">
        <div className="col gap-xs">
          <h1 style={{ fontSize: 30 }}>Cabinet Belkhaan</h1>
          <span className="muted">
            {step === "login" && "Connectez-vous à votre espace."}
            {step === "mfa" && "Tapez le code à 6 chiffres de votre application d'authentification."}
            {step === "setup" && "Première connexion : activez la double authentification (obligatoire, données de santé)."}
            {step === "password" && "Choisissez votre mot de passe personnel."}
          </span>
        </div>
        <ErrorBox error={error} />
        {step === "login" && (
          <form className="col gap-m" onSubmit={submitLogin}>
            <Field label="E-mail"><input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
            <Field label="Mot de passe"><input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
            <Button variant="primary" busy={busy} type="submit">Se connecter</Button>
          </form>
        )}
        {(step === "mfa" || step === "setup") && (
          <form className="col gap-m" onSubmit={submitCode}>
            {step === "setup" && setup && (
              <>
                <ol className="col gap-xs small" style={{ margin: 0, paddingLeft: 18 }}>
                  <li>Installez une application comme Google Authenticator, Microsoft Authenticator ou 1Password.</li>
                  <li>Scannez ce code avec l'application.</li>
                  <li>Tapez le code à 6 chiffres affiché.</li>
                </ol>
                <img className="qr" src={setup.qr} alt="Code QR à scanner avec l'application d'authentification" width={220} height={220} />
                <details className="small"><summary>Impossible de scanner ?</summary><span className="mono">{setup.secret.replace(/(.{4})/g, "$1 ")}</span></details>
              </>
            )}
            <Field label="Code à 6 chiffres"><input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9 ]{6,7}" required autoFocus value={code} onChange={(e) => setCode(e.target.value)} className="mono" /></Field>
            <Button variant="primary" busy={busy} type="submit">Valider</Button>
          </form>
        )}
        {step === "password" && (
          <form className="col gap-m" onSubmit={submitPassword}>
            <Field label="Nouveau mot de passe" hint="12 caractères minimum, avec au moins 3 types : minuscules, majuscules, chiffres, symboles.">
              <input type="password" autoComplete="new-password" minLength={12} required value={newPwd} onChange={(e) => setNewPwd(e.target.value)} />
            </Field>
            <Field label="Confirmez"><input type="password" autoComplete="new-password" required value={newPwd2} onChange={(e) => setNewPwd2(e.target.value)} /></Field>
            <Button variant="primary" busy={busy} type="submit">Enregistrer</Button>
          </form>
        )}
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------------------- coque
type NavItem = { to: string; label: string; icon: string; badge?: number; roles?: User["role"][] };

function Shell({ onLogout }: { onLogout: () => void }) {
  const me = useMe();
  const { path } = useLocation();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [counts, setCounts] = useState({ unread: 0, messages: 0, rejects: 0 });

  async function loadCounts() {
    try {
      const [n, c] = await Promise.all([
        api.get<{ unread: number }>("/notifications"),
        api.get<{ items: { unread: number }[] }>("/conversations", { filter: "non_lues" }),
      ]);
      setCounts((x) => ({ ...x, unread: n.unread, messages: c.items.length }));
    } catch { /* silencieux */ }
  }
  useEffect(() => void loadCounts(), [path]);
  useInterval(loadCounts, 30000);
  useEffect(() => setOpen(false), [path]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearch(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const role = me.user.role;
  const groups: { title: string; items: NavItem[] }[] = [
    { title: "Mes soins", items: [
      { to: "/journee", label: "Ma journée", icon: "journee", roles: ["titulaire", "kine", "remplacant"] },
      { to: "/accueil", label: "Accueil du jour", icon: "salle", roles: ["secretariat", "titulaire"] },
      { to: "/agenda", label: "Agenda", icon: "agenda" },
      { to: "/patients", label: "Patients", icon: "patients" },
      { to: "/seance", label: "Séance en cours", icon: "seance", roles: ["titulaire", "kine", "remplacant"] },
    ] },
    { title: "Cabinet", items: [
      { to: "/messagerie", label: "Messagerie", icon: "messages", badge: counts.messages },
      { to: "/porte", label: "Porte et accès", icon: "porte" },
      { to: "/exercices", label: "Exercices", icon: "mouvement", roles: ["titulaire", "kine", "remplacant"] },
      { to: "/documents", label: "Documents", icon: "document" },
    ] },
    { title: "Gestion", items: [
      { to: "/facturation", label: "Facturation", icon: "facture" },
      { to: "/compta", label: "Comptabilité", icon: "compta", roles: ["titulaire", "kine", "remplacant"] },
      { to: "/pilotage", label: "Pilotage", icon: "stats", roles: ["titulaire", "kine", "remplacant"] },
    ] },
    { title: "Administration", items: [
      { to: "/equipe", label: "Équipe", icon: "equipe" },
      { to: "/reglages", label: "Réglages", icon: "reglages", roles: ["titulaire"] },
      { to: "/audit", label: "Journal d'audit", icon: "document", roles: ["titulaire"] },
    ] },
  ];
  const home = role === "secretariat" ? "/accueil" : "/journee";
  const route = path === "/" ? home : path;

  async function logout() {
    try { await api.post("/auth/logout"); } catch { /* déjà déconnecté */ }
    setCsrf("");
    onLogout();
    navigate("/", true);
  }

  return (
    <div className="shell">
      <nav className={`side ${open ? "open" : ""}`} aria-label="Menu principal">
        <Link to={home} className="brand"><b>{me.cabinet.name}</b><span>Kinésithérapie</span></Link>
        <button className="search-btn" onClick={() => setSearch(true)}>
          <Icon name="recherche" size={18} color="#B5AA9B" />
          <span className="grow">Rechercher</span>
          <kbd>⌘K</kbd>
        </button>
        {groups.map((g) => {
          const items = g.items.filter((i) => !i.roles || i.roles.includes(role));
          if (!items.length) return null;
          return (
            <div className="nav-group" key={g.title}>
              <span className="nav-title">{g.title}</span>
              {items.map((it) => {
                const on = route === it.to || route.startsWith(it.to + "/");
                return (
                  <Link key={it.to} to={it.to} className="nav-item" aria-current={on ? "page" : undefined}>
                    <Icon name={it.icon} size={20} color={on ? "#1E1B18" : "#D9CFC1"} accent={on ? "#C4532F" : "#8A7F72"} />
                    <span>{it.label}</span>
                    {it.badge ? <span className="nav-badge">{it.badge}</span> : null}
                  </Link>
                );
              })}
            </div>
          );
        })}
        <Link to="/compte" className="me-card">
          <Avatar person={me.user} color={me.user.color} />
          <span className="col grow">
            <strong>{fmt.name(me.user)}</strong>
            <span className="role">{ROLE_LABEL[role]}</span>
          </span>
        </Link>
        <button type="button" className="logout-btn" onClick={logout}>Se déconnecter</button>
      </nav>
      <main className="main" id="contenu">
        <div className="topbar-mobile">
          <button className="icon-btn" onClick={() => setOpen(true)} aria-label="Ouvrir le menu">☰</button>
          <strong style={{ fontFamily: "var(--f-titre)" }}>{me.cabinet.name}</strong>
          <span className="row gap-s">
            <button className="icon-btn" onClick={() => setSearch(true)} aria-label="Rechercher"><Icon name="recherche" /></button>
            <button className="icon-btn" onClick={() => setNotifOpen(true)} aria-label="Notifications"><Icon name="cloche" />{counts.unread ? <span className="dot-count">{counts.unread}</span> : null}</button>
          </span>
        </div>
        <div className="row no-print" style={{ position: "fixed", top: 18, right: 22, zIndex: 20 }}>
          <button className="icon-btn" onClick={() => setNotifOpen(true)} aria-label={`Notifications (${counts.unread} non lues)`} style={{ display: "var(--hide-mobile, grid)" }}>
            <Icon name="cloche" />{counts.unread ? <span className="dot-count">{counts.unread}</span> : null}
          </button>
        </div>
        <Suspense fallback={<Loading />}>
          <Router route={route} />
        </Suspense>
      </main>
      {search && <SearchModal onClose={() => setSearch(false)} />}
      {notifOpen && <Notifications onClose={() => { setNotifOpen(false); void loadCounts(); }} />}
    </div>
  );
}

function Router({ route }: { route: string }) {
  const me = useMe();
  const parts = route.split("/").filter(Boolean);
  const guard = (roles: User["role"][], el: ReactNode) => (roles.includes(me.user.role) ? el : <Forbidden />);
  const clin: User["role"][] = ["titulaire", "kine", "remplacant"];
  switch (parts[0]) {
    case "journee": return guard(clin, <Journee />);
    case "agenda": return <Agenda />;
    case "patients": return parts[1] ? <PatientFile id={parts[1]} /> : <Patients />;
    case "seance": return guard(clin, <Seance appointmentId={parts[1]} />);
    case "messagerie": return <Messagerie />;
    case "porte": return <Porte />;
    case "exercices": return guard(clin, <Exercices />);
    case "accueil": return guard(["titulaire", "secretariat"], <Accueil />);
    case "documents": return <Documents />;
    case "facturation": return <Facturation />;
    case "compta": return guard(clin, <Compta />);
    case "pilotage": return guard(clin, <Pilotage />);
    case "equipe": return <Equipe />;
    case "reglages": return guard(["titulaire"], <Reglages />);
    case "audit": return guard(["titulaire"], <Audit />);
    case "compte": return <Compte />;
    default: return <Card><h2>Page introuvable</h2><Link to="/">Retour à l'accueil</Link></Card>;
  }
}

function Forbidden() {
  return <Card><h2>Accès réservé</h2><p className="muted">Cette page n'est pas ouverte à votre rôle.</p></Card>;
}

// ---------------------------------------------------------------------------- recherche universelle
type SearchRes = {
  patients: { id: string; first_name: string; last_name: string; phone: string; birth_date: string }[];
  invoices: { id: string; number: string; total_cents: number }[];
  prescribers: { id: string; name: string; specialty: string }[];
  exercises: { id: string; title: string; region: string }[];
  pages: { label: string; path: string }[];
};

function SearchModal({ onClose }: { onClose: () => void }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<SearchRes | null>(null);
  useEffect(() => {
    if (q.trim().length < 2) return setRes(null);
    const t = setTimeout(() => api.get<SearchRes>("/search", { q }).then(setRes).catch(() => setRes(null)), 180);
    return () => clearTimeout(t);
  }, [q]);
  const go = (to: string) => { navigate(to); onClose(); };
  return (
    <Modal title="Rechercher" onClose={onClose}>
      <input className="input" autoFocus placeholder="Nom, téléphone, n° de facture, page…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Rechercher" />
      {res && (
        <div className="search-results">
          {res.patients.map((p) => (
            <button key={p.id} className="list-item" onClick={() => go(`/patients/${p.id}`)}>
              <Icon name="patients" /><span className="grow"><strong>{fmt.name(p)}</strong> <span className="muted small">{fmt.phone(p.phone)} {p.birth_date ? "· " + fmt.age(p.birth_date) : ""}</span></span>
            </button>
          ))}
          {res.invoices.map((i) => (
            <button key={i.id} className="list-item" onClick={() => go(`/facturation?facture=${i.id}`)}>
              <Icon name="facture" /><span className="grow mono">{i.number}</span><span className="mono">{fmt.euros(i.total_cents)}</span>
            </button>
          ))}
          {res.prescribers.map((p) => (
            <div key={p.id} className="list-item"><Icon name="document" /><span className="grow">{p.name} <span className="muted small">{p.specialty}</span></span></div>
          ))}
          {res.exercises.map((x) => (
            <button key={x.id} className="list-item" onClick={() => go(`/exercices?e=${x.id}`)}><Icon name="mouvement" /><span className="grow">{x.title}</span><span className="muted small">{x.region}</span></button>
          ))}
          {res.pages.map((p) => (
            <button key={p.path} className="list-item" onClick={() => go(p.path)}><Icon name="fleche" /><span className="grow">{p.label}</span></button>
          ))}
          {!res.patients.length && !res.invoices.length && !res.pages.length && !res.prescribers.length && !res.exercises.length && <p className="muted">Aucun résultat.</p>}
        </div>
      )}
    </Modal>
  );
}

function Notifications({ onClose }: { onClose: () => void }) {
  const [items, setItems] = useState<{ id: string; kind: string; text: string; link: string; read: number; created_at: string }[] | null>(null);
  useEffect(() => {
    api.get<{ items: typeof items }>("/notifications").then((r) => setItems(r.items)).catch(() => setItems([]));
  }, []);
  async function readAll() {
    await api.post("/notifications/read");
    onClose();
  }
  const icon: Record<string, string> = { arrivee: "porte", escalade: "escalade", message: "messages", douleur: "alerte", ordonnance: "document", reservation: "agenda", annulation: "agenda", porte: "alerte", tache: "valider", document: "document", stock: "alerte", materiel: "reglages", avis: "stats" };
  return (
    <Modal title="Notifications" onClose={onClose} footer={<Button onClick={readAll}>Tout marquer comme lu</Button>}>
      {!items ? <Loading /> : !items.length ? <p className="muted">Rien de nouveau.</p> : (
        <div className="list">
          {items.map((n) => (
            <button key={n.id} className="list-item" onClick={() => { if (n.link) navigate(n.link); onClose(); }} style={{ fontWeight: n.read ? 400 : 600 }}>
              <Icon name={icon[n.kind] ?? "cloche"} accent={n.read ? null : "#C4532F"} />
              <span className="grow">{n.text}</span>
              <span className="muted small">{fmt.ago(n.created_at)}</span>
            </button>
          ))}
        </div>
      )}
    </Modal>
  );
}
