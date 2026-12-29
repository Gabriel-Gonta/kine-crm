import { useEffect, useRef, useState } from "react";
import { publicApi } from "../lib/api";
import { fmt, useInterval } from "../lib/util";

type State = { cabinet: string; wifi: string; called: { first_name: string; initial: string; kine: string; room: string | null; started_at: string }[]; delays: { kine: string; minutes: number }[]; now: string };

/** Écran de la salle d'attente : appel des patients (prénom + initiale), retards, Wi-Fi. Aucune donnée de santé. */
export default function Salle({ token }: { token: string }) {
  const [s, setS] = useState<State | null>(null);
  const [error, setError] = useState(false);
  const [now, setNow] = useState(new Date());
  const last = useRef("");
  const load = () => publicApi.get<State>(`/display/${encodeURIComponent(token)}`).then((r) => { setS(r); setError(false); }).catch(() => setError(true));
  useEffect(() => { document.title = "Salle d'attente"; void load(); }, []);
  useInterval(load, 5000);
  useInterval(() => setNow(new Date()), 15000);
  useEffect(() => {
    const top = s?.called[0];
    const key = top ? `${top.first_name}${top.started_at}` : "";
    if (top && key !== last.current && last.current !== "") {
      try { const ctx = new AudioContext(); const o = ctx.createOscillator(); const g = ctx.createGain(); o.frequency.value = 660; g.gain.value = 0.08; o.connect(g).connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.35); } catch { /* son facultatif */ }
    }
    last.current = key || last.current || "init";
  }, [s?.called[0]?.started_at]);
  if (error && !s) return <div className="salle"><h1>Écran non disponible</h1><p>Le lien de cet écran a peut-être changé.</p></div>;
  if (!s) return <div className="salle" />;
  const top = s.called[0];
  return (
    <div className="salle">
      <div className="row between"><h1 style={{ fontSize: "clamp(28px,3.4vw,56px)" }}>{s.cabinet}</h1><span className="mono" style={{ fontSize: "clamp(28px,3.4vw,56px)" }}>{fmt.hm(now.toISOString())}</span></div>
      <div className="grow col" style={{ justifyContent: "center", gap: "3vh" }}>
        {top ? (
          <>
            <span style={{ fontSize: "clamp(22px,2.6vw,44px)", color: "#B5AA9B" }}>Est attendu(e)</span>
            <span className="salle-call">{top.first_name} {top.initial}.</span>
            <span style={{ fontSize: "clamp(24px,3vw,52px)" }}>par {top.kine}{top.room ? ` · ${top.room}` : ""}</span>
          </>
        ) : <span style={{ fontSize: "clamp(28px,3.6vw,64px)", color: "#B5AA9B" }}>Bienvenue. Installez-vous, votre kiné vient vous chercher.</span>}
      </div>
      <div className="row between wrap gap-m" style={{ fontSize: "clamp(18px,1.8vw,30px)", color: "#D9CFC1" }}>
        <span>{s.delays.filter((d) => d.minutes >= 10).map((d) => `${d.kine} : environ ${d.minutes} min de retard`).join(" · ") || "Les séances sont à l'heure"}</span>
        {s.wifi ? <span>Wi-Fi : {s.wifi}</span> : null}
      </div>
    </div>
  );
}
