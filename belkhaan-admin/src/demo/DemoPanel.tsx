import { useEffect, useState } from "react";
import { api, setCsrf } from "../lib/api";
import { navigate } from "../lib/util";
import { Button, Icon, Modal, Tabs } from "../ui/kit";
import { Select } from "../ui/controls";

/** Panneau de la démo autonome (uniquement quand le serveur tourne dans le navigateur). */
type Demo = {
  accounts: { role: string; email: string; name: string; totp_secret: string }[];
  password: string; patients: { name: string; phone: string }[]; otp: string; gateKey: string; displayToken: string; cancelAppointment: string;
  soon: (m?: number) => { patient: string; time: string; code: string };
  tick: () => void;
};
declare global { interface Window { __BK_DEMO__?: Demo } }

const ROLE: Record<string, string> = { titulaire: "Titulaire", kine: "Kiné", remplacant: "Remplaçante", secretariat: "Secrétariat" };

function b32(s: string) {
  const a = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const c of s.replace(/=+$/, "").toUpperCase()) bits += a.indexOf(c).toString(2).padStart(5, "0");
  const out: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) out.push(parseInt(bits.slice(i, i + 8), 2));
  return new Uint8Array(out);
}
async function totp(secret: string) {
  const buf = new ArrayBuffer(8);
  new DataView(buf).setUint32(4, Math.floor(Date.now() / 30000));
  const key = await crypto.subtle.importKey("raw", b32(secret), { name: "HMAC", hash: "SHA-1" }, false, ["sign"]);
  const h = new Uint8Array(await crypto.subtle.sign("HMAC", key, buf));
  const o = h[19] & 15;
  return String((((h[o] & 127) << 24) | (h[o + 1] << 16) | (h[o + 2] << 8) | h[o + 3]) % 1e6).padStart(6, "0");
}

export default function DemoPanel() {
  const [demo, setDemo] = useState<Demo | null>(window.__BK_DEMO__ ?? null);
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"comptes" | "whatsapp" | "porte" | "patients">("comptes");
  const [codes, setCodes] = useState<string[]>([]);
  const [msg, setMsg] = useState("");
  useEffect(() => {
    if (demo) return;
    const t = setInterval(() => { if (window.__BK_DEMO__) { setDemo(window.__BK_DEMO__); setOpen(true); clearInterval(t); } }, 300);
    return () => clearInterval(t);
  }, [demo]);
  useEffect(() => {
    if (!demo) return;
    const run = async () => setCodes(await Promise.all(demo.accounts.map((a) => (a.totp_secret ? totp(a.totp_secret) : Promise.resolve("")))));
    void run();
    const t = setInterval(run, 1000);
    return () => clearInterval(t);
  }, [demo]);
  if (!demo) return null;

  async function loginAs(i: number) {
    const a = demo!.accounts[i];
    setMsg("");
    try {
      try { await api.post("/auth/logout"); } catch { /* pas connecté */ }
      const r = await api.post<{ csrf: string }>("/auth/login", { email: a.email, password: demo!.password });
      setCsrf(r.csrf);
      await api.post("/auth/mfa", { code: await totp(a.totp_secret) });
      window.dispatchEvent(new Event("bk-auth"));
      navigate(a.role === "secretariat" ? "/accueil" : "/journee");
      setOpen(false);
    } catch (e) {
      setMsg((e as Error).message);
    }
  }

  return (
    <>
      <button className="btn btn-dark no-print" onClick={() => setOpen(true)} style={{ position: "fixed", right: 16, bottom: 16, zIndex: 50, boxShadow: "0 10px 30px rgba(30,27,24,.3)" }}>
        <Icon name="reglages" color="#F5EFE6" accent="#D99A2B" /> Démo : comptes et simulateurs
      </button>
      {open && (
        <Modal title="Démo du CRM (données factices)" onClose={() => setOpen(false)} wide>
          <p className="small muted">Le vrai serveur du cabinet tourne dans votre navigateur avec des données inventées. Rien n'est envoyé (WhatsApp simulé). Recharger la page remet la démo à zéro.</p>
          <Tabs value={tab} onChange={setTab} items={[{ id: "comptes", label: "Se connecter" }, { id: "whatsapp", label: "Message WhatsApp" }, { id: "porte", label: "Porte" }, { id: "patients", label: "Espace patient" }]} />
          {tab === "comptes" && (
            <>
              <p className="small">Un clic pour entrer avec un rôle (mot de passe <span className="mono">{demo.password}</span> et double authentification faits automatiquement).</p>
              <div className="list">
                {demo.accounts.map((a, i) => (
                  <div key={a.email} className="list-item" style={{ cursor: "default" }}>
                    <span className="grow col"><strong>{a.name}</strong><span className="small muted">{ROLE[a.role]} · {a.email} · code 2FA <span className="mono">{codes[i]}</span></span></span>
                    <Button small variant="primary" onClick={() => loginAs(i)}>Entrer</Button>
                  </div>
                ))}
              </div>
              {msg && <div className="error-box">{msg}</div>}
              <div className="row gap-s wrap">
                <Button small onClick={() => { navigate(`/agenda?rdv=${demo.cancelAppointment}`); setOpen(false); }}>Voir un rdv avec demande d'annulation</Button>
                <Button small onClick={() => { navigate(`/salle/${demo.displayToken}`); setOpen(false); }}>Écran de la salle d'attente</Button>
              </div>
            </>
          )}
          {tab === "whatsapp" && <WhatsApp demo={demo} />}
          {tab === "porte" && <Door demo={demo} />}
          {tab === "patients" && (
            <>
              <p className="small">Pas besoin de vous déconnecter du cabinet. Ouvrez l'espace patient, tapez un téléphone ci-dessous puis le code <strong className="mono">{demo.otp}</strong>.</p>
              <Button small variant="primary" onClick={() => { navigate("/patient"); setOpen(false); }}>Ouvrir l'espace patient</Button>
              <div className="list">{demo.patients.map((p) => <div key={p.phone} className="list-item" style={{ cursor: "default" }}><span className="grow">{p.name}</span><span className="mono">{p.phone.replace(/(\d{2})(?=\d)/g, "$1 ")}</span></div>)}</div>
            </>
          )}
        </Modal>
      )}
    </>
  );
}

function WhatsApp({ demo }: { demo: Demo }) {
  const presets: Record<string, string> = {
    Annuler: "Bonjour, je voudrais annuler mon rendez-vous de cet après-midi.",
    Douleur: "J'ai une douleur au genou, il est gonflé et chaud depuis ce matin, est-ce grave ?",
    "Mon rdv ?": "Bonjour, c'est quand mon rdv ?",
    Retard: "Je vais avoir 10 minutes de retard, désolé.",
  };
  const [phone, setPhone] = useState(demo.patients[0]?.phone ?? "");
  const [text, setText] = useState(presets.Annuler);
  const [res, setRes] = useState("");
  async function send() {
    const digits = "33" + phone.slice(1);
    const payload = { object: "whatsapp_business_account", entry: [{ id: "DEMO", changes: [{ field: "messages", value: { messaging_product: "whatsapp", metadata: {},
      contacts: [{ profile: { name: "Démo" }, wa_id: digits }], messages: [{ from: digits, id: "wamid.demo-" + Date.now(), timestamp: String(Math.floor(Date.now() / 1000)), type: "text", text: { body: text } }] } }] }] };
    const r = await fetch("/webhooks/360dialog", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const j = await r.json();
    const lbl: Record<string, string> = { replied: "Le bot a répondu", ai_paused: "Bot en pause : message laissé à l'équipe" };
    setRes(`${lbl[j.status] ?? j.status}${j.intent ? ` (intention : ${j.intent})` : ""}. Voir Messagerie et les notifications.`);
  }
  return (
    <div className="col gap-s">
      <p className="small">Envoie un message comme le ferait un patient sur WhatsApp : il passe par le vrai traitement du serveur (bot, escalades, demandes d'annulation).</p>
      <Select className="input" value={phone} onChange={(e) => setPhone(e.target.value)} aria-label="Patient">{demo.patients.map((p) => <option key={p.phone} value={p.phone}>{p.name}</option>)}</Select>
      <div className="row gap-xs wrap">{Object.keys(presets).map((k) => <button key={k} className="btn btn-sm" onClick={() => setText(presets[k])}>{k}</button>)}</div>
      <textarea className="input" value={text} onChange={(e) => setText(e.target.value)} aria-label="Message" />
      <div className="row gap-s"><Button variant="dark" onClick={send}>Envoyer</Button><span className="small">{res}</span></div>
    </div>
  );
}

function Door({ demo }: { demo: Demo }) {
  const [typed, setTyped] = useState("");
  const [res, setRes] = useState<{ ok: boolean; text: string } | null>(null);
  const [soon, setSoon] = useState<{ patient: string; time: string; code: string } | null>(null);
  async function press(k: string) {
    if (k === "*") return setTyped("");
    if (k !== "#") return setTyped((t) => (t + k).slice(0, 10));
    const r = await fetch("/admin/api/v2/gate/verify", { method: "POST", headers: { "Content-Type": "application/json", "X-Gate-Key": demo.gateKey }, body: JSON.stringify({ code: typed }) });
    const j = await r.json();
    setTyped("");
    setRes(j.open ? { ok: true, text: `Porte ouverte ${j.duration_s} s : le kiné est prévenu de l'arrivée.` } : { ok: false, text: j.reason === "locked" ? "Clavier bloqué 2 min (trop d'erreurs)." : "Code refusé." });
  }
  return (
    <div className="col gap-m">
      <div className="row gap-s wrap">
        <Button variant="primary" onClick={() => setSoon(demo.soon(20))}>Créer un rdv dans 20 min et envoyer son code</Button>
        {soon && <span>Rdv de {soon.patient} à {soon.time} · code envoyé : <strong className="mono" style={{ fontSize: 20 }}>{soon.code}</strong></span>}
      </div>
      <div className="row gap-l wrap" style={{ alignItems: "flex-start" }}>
        <div className="col gap-s">
          <div className="mono" style={{ background: "var(--encre)", color: "var(--lin)", borderRadius: 14, padding: "10px 16px", minHeight: 52, width: 208, fontSize: 26, letterSpacing: ".2em" }}>{"•".repeat(typed.length)}</div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(3, 64px)", gap: 8 }}>
            {["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"].map((k) => (
              <button key={k} className="btn" style={{ height: 52, fontSize: 20, fontFamily: "var(--f-mono)" }} onClick={() => press(k)} aria-label={k === "*" ? "Effacer" : k === "#" ? "Valider" : k}>{k}</button>
            ))}
          </div>
        </div>
        {res && <div className={res.ok ? "card" : "error-box"} style={res.ok ? { background: "var(--sauge-soft)", color: "var(--sauge)", border: 0, fontWeight: 700 } : undefined}>{res.text}</div>}
      </div>
      <p className="small muted">Même appel que le futur boîtier à côté du digicode Sewosy. Ensuite : Porte et accès (journal), Ma journée (patient « Arrivé »), notifications.</p>
    </div>
  );
}
