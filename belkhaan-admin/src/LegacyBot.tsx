import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  adminApi,
  getToken,
  setToken,
  type AgendaSlot,
  type ConversationMessage,
  type EscalationItem,
  type FieldSchema,
  type ReplyVariant,
  type UseCaseItem,
} from "./api";
import "./LegacyBot.css";
import { ask } from "./ui/controls";

type Tab = "messages" | "cabinet" | "escalations" | "rdv";

function Login({ onOk }: { onOk: () => void }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError("");
    try {
      const res = await adminApi.login(password);
      setToken(res.token);
      onOk();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur de connexion");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="login">
      <form className="login__card" onSubmit={submit}>
        <p className="login__eyebrow">BELKHAAN KINE</p>
        <h1>Espace admin</h1>
        <p className="login__hint">Paramétrez les réponses WhatsApp et les infos du cabinet.</p>
        <label>
          Mot de passe
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoFocus
            required
          />
        </label>
        {error ? <p className="error">{error}</p> : null}
        <button type="submit" disabled={loading}>
          {loading ? "Connexion…" : "Se connecter"}
        </button>
      </form>
    </div>
  );
}

function previewPlaceholders(text: string, item: UseCaseItem): string {
  let out = text;
  const values = item.example_placeholder_values ?? {};
  for (const [key, val] of Object.entries(values)) {
    out = out.split(key).join(val);
  }
  return out
    .split("[appointment_date]")
    .join(values["[appointment_date]"] ?? "17/08/2026")
    .split("[appointment_time]")
    .join(values["[appointment_time]"] ?? "10:30")
    .split("[DATE]")
    .join(values["[DATE]"] ?? "17/08/2026")
    .split("[HEURE]")
    .join(values["[HEURE]"] ?? "10:30")
    .split("[LIEN]")
    .join(values["[LIEN]"] ?? "https://www.doctolib.fr/…");
}

function MessagesPanel() {
  const [useCases, setUseCases] = useState<UseCaseItem[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [label, setLabel] = useState("");
  const [keywordsText, setKeywordsText] = useState("");
  const [replies, setReplies] = useState<ReplyVariant[]>([]);
  const [previewIdx, setPreviewIdx] = useState(0);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [mobileDetail, setMobileDetail] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newLabel, setNewLabel] = useState("");
  const [newKeywords, setNewKeywords] = useState("");
  const [newReply, setNewReply] = useState("");

  const selected = useMemo(
    () => useCases.find((m) => m.id === selectedId) ?? null,
    [useCases, selectedId],
  );

  const byCategory = useMemo(() => {
    const map = new Map<string, UseCaseItem[]>();
    for (const m of useCases) {
      const list = map.get(m.category) ?? [];
      list.push(m);
      map.set(m.category, list);
    }
    return [...map.entries()];
  }, [useCases]);

  function applySelected(uc: UseCaseItem) {
    setSelectedId(uc.id);
    setLabel(uc.label);
    setKeywordsText((uc.keywords || []).join(", "));
    setReplies(
      (uc.replies || []).map((r) => ({
        id: r.id || crypto.randomUUID().slice(0, 12),
        text: r.text || "",
      })),
    );
    setPreviewIdx(0);
    setStatus("");
    setError("");
  }

  async function reload(preferId?: string) {
    const r = await adminApi.useCases();
    setUseCases(r.use_cases);
    const id = preferId || selectedId || r.use_cases[0]?.id;
    const uc = r.use_cases.find((u) => u.id === id) ?? r.use_cases[0];
    if (uc) applySelected(uc);
    return r.use_cases;
  }

  useEffect(() => {
    reload()
      .catch((err) => setError(err instanceof Error ? err.message : "Erreur"))
      .finally(() => setLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function pick(uc: UseCaseItem) {
    applySelected(uc);
    setCreating(false);
    setMobileDetail(true);
  }

  function updateReply(idx: number, text: string) {
    setReplies((prev) => prev.map((r, i) => (i === idx ? { ...r, text } : r)));
  }

  function addReply() {
    setReplies((prev) => [...prev, { id: crypto.randomUUID().slice(0, 12), text: "" }]);
    setPreviewIdx(replies.length);
  }

  function removeReply(idx: number) {
    if (replies.length <= 1) return;
    setReplies((prev) => prev.filter((_, i) => i !== idx));
    setPreviewIdx((p) => Math.max(0, Math.min(p, replies.length - 2)));
  }

  async function save() {
    if (!selected) return;
    setStatus("");
    setError("");
    const keywords = keywordsText
      .split(/[,;\n]/)
      .map((k) => k.trim())
      .filter(Boolean);
    const cleaned = replies.map((r) => ({ ...r, text: r.text.trim() })).filter((r) => r.text);
    if (!cleaned.length) {
      setError("Ajoutez au moins une réponse.");
      return;
    }
    if (selected.trigger === "inbound" && !keywords.length) {
      setError("Ajoutez au moins un mot-clé pour détecter ce cas.");
      return;
    }
    try {
      const res = await adminApi.saveUseCase(selected.id, {
        label: label.trim() || selected.label,
        keywords,
        replies: cleaned,
      });
      setUseCases((prev) => prev.map((u) => (u.id === selected.id ? res.use_case : u)));
      applySelected(res.use_case);
      setStatus(
        cleaned.length > 1
          ? `Enregistré — ${cleaned.length} variantes (choix aléatoire à chaque patient).`
          : "Enregistré — actif immédiatement.",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur sauvegarde");
    }
  }

  async function createCase(e: FormEvent) {
    e.preventDefault();
    setError("");
    setStatus("");
    const keywords = newKeywords
      .split(/[,;\n]/)
      .map((k) => k.trim())
      .filter(Boolean);
    try {
      const res = await adminApi.createUseCase({
        label: newLabel.trim(),
        keywords,
        reply: newReply.trim(),
        example_patient: keywords[0] || "…",
      });
      setCreating(false);
      setNewLabel("");
      setNewKeywords("");
      setNewReply("");
      await reload(res.use_case.id);
      setMobileDetail(true);
      setStatus("Nouveau cas créé — il répondra dès qu’un patient utilise un de vos mots-clés.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur création");
    }
  }

  async function removeCase() {
    if (!selected || selected.builtin) return;
    if (!(await ask(`Supprimer le cas « ${selected.label} » ?`, "Supprimer"))) return;
    setError("");
    try {
      await adminApi.deleteUseCase(selected.id);
      setMobileDetail(false);
      await reload();
      setStatus("Cas supprimé.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur suppression");
    }
  }

  if (loading) return <p className="muted">Chargement…</p>;

  const previewText = replies[previewIdx]?.text || replies[0]?.text || "";

  return (
    <div className={mobileDetail || creating ? "split split--detail" : "split"}>
      <aside className="nav-list">
        <button type="button" className="btn btn--block create-case-btn" onClick={() => {
          setCreating(true);
          setMobileDetail(true);
          setStatus("");
          setError("");
        }}>
          + Nouveau cas
        </button>
        {byCategory.map(([cat, items]) => (
          <div key={cat} className="nav-group">
            <p className="nav-group__title">{cat}</p>
            {items.map((m) => (
              <button
                key={m.id}
                type="button"
                className={m.id === selectedId && !creating ? "nav-item is-active" : "nav-item"}
                onClick={() => pick(m)}
              >
                {m.label}
                {(m.replies?.length || 0) > 1 ? (
                  <span className="nav-item__badge">{m.replies.length} variantes</span>
                ) : null}
                {!m.builtin ? <span className="nav-item__badge nav-item__badge--custom">perso</span> : null}
              </button>
            ))}
          </div>
        ))}
      </aside>

      <section className="editor">
        {creating ? (
          <>
            <button type="button" className="back-btn" onClick={() => setCreating(false)}>
              ← Retour
            </button>
            <header className="editor__head">
              <div>
                <h2>Nouveau cas de réponse</h2>
                <p className="muted">
                  Ex. : le patient parle d’horaires → vous définissez les mots-clés et la (ou les) réponses.
                </p>
              </div>
            </header>
            <form className="create-form" onSubmit={createCase}>
              <label>
                Nom du cas
                <input value={newLabel} onChange={(e) => setNewLabel(e.target.value)} required placeholder="Horaires d’ouverture" />
              </label>
              <label>
                Mots-clés (séparés par des virgules)
                <input
                  value={newKeywords}
                  onChange={(e) => setNewKeywords(e.target.value)}
                  required
                  placeholder="horaire, ouvert, fermeture"
                />
              </label>
              <label>
                Première réponse
                <textarea
                  value={newReply}
                  onChange={(e) => setNewReply(e.target.value)}
                  rows={8}
                  required
                  placeholder="Nous sommes ouverts du lundi au vendredi…"
                />
              </label>
              <button type="submit" className="btn">
                Créer le cas
              </button>
            </form>
            {error ? <p className="error">{error}</p> : null}
          </>
        ) : selected ? (
          <>
            <button type="button" className="back-btn" onClick={() => setMobileDetail(false)}>
              ← Retour à la liste
            </button>
            <header className="editor__head">
              <div>
                <h2>{selected.label}</h2>
                <p className="muted">{selected.description}</p>
                {selected.trigger === "system" ? (
                  <p className="placeholders">Message automatique (pas de mots-clés patient).</p>
                ) : (
                  <p className="placeholders">
                    Déclenché quand le message patient contient un des mots-clés. Si plusieurs réponses :
                    une est choisie au hasard.
                  </p>
                )}
                {(selected.placeholders?.length || 0) > 0 ? (
                  <p className="placeholders">
                    Placeholders à conserver : {selected.placeholders!.join(" · ")}
                  </p>
                ) : null}
              </div>
              <div className="editor__actions">
                {!selected.builtin ? (
                  <button type="button" className="btn btn--ghost" onClick={removeCase}>
                    Supprimer
                  </button>
                ) : null}
                <button type="button" className="btn" onClick={save}>
                  Enregistrer
                </button>
              </div>
            </header>

            <label className="field">
              Nom
              <input value={label} onChange={(e) => setLabel(e.target.value)} />
            </label>

            {selected.trigger !== "system" ? (
              <label className="field">
                Mots-clés (virgules)
                <input
                  value={keywordsText}
                  onChange={(e) => setKeywordsText(e.target.value)}
                  placeholder="parking, garer, voiture"
                />
              </label>
            ) : null}

            <div className="variants">
              <div className="variants__head">
                <p className="preview__title">Réponses ({replies.length})</p>
                <button type="button" className="btn btn--ghost" onClick={addReply}>
                  + Variante
                </button>
              </div>
              {replies.map((r, idx) => (
                <div key={r.id} className="variant">
                  <div className="variant__bar">
                    <span>Variante {idx + 1}</span>
                    <div className="variant__bar-actions">
                      <button type="button" className="linkish" onClick={() => setPreviewIdx(idx)}>
                        Aperçu
                      </button>
                      {replies.length > 1 ? (
                        <button type="button" className="linkish linkish--danger" onClick={() => removeReply(idx)}>
                          Retirer
                        </button>
                      ) : null}
                    </div>
                  </div>
                  <textarea
                    value={r.text}
                    onChange={(e) => updateReply(idx, e.target.value)}
                    rows={8}
                    spellCheck
                  />
                </div>
              ))}
            </div>

            {status ? <p className="ok">{status}</p> : null}
            {error ? <p className="error">{error}</p> : null}

            <div className="preview">
              <p className="preview__title">
                Mise en situation
                {replies.length > 1 ? ` — variante ${previewIdx + 1}/${replies.length}` : ""}
              </p>
              {selected.example_context ? (
                <p className="preview__context">{selected.example_context}</p>
              ) : null}
              <div className="preview__chat">
                <div className="preview__bubble preview__bubble--patient">
                  <span className="preview__who">Patient</span>
                  <p>{selected.example_patient || "…"}</p>
                </div>
                <div className="preview__bubble preview__bubble--bot">
                  <span className="preview__who">Cabinet (auto)</span>
                  <p>{previewPlaceholders(previewText, selected) || "…"}</p>
                </div>
              </div>
              {replies.length > 1 ? (
                <p className="preview__hint">
                  En production, une variante est tirée au sort à chaque réponse.
                </p>
              ) : (
                <p className="preview__hint">Ajoutez des variantes pour varier les réponses entre patients.</p>
              )}
            </div>
          </>
        ) : (
          <p className="muted">Sélectionnez un cas ou créez-en un nouveau.</p>
        )}
      </section>
    </div>
  );
}

const DAY_LABELS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];

function mondayOf(d: Date): Date {
  const x = new Date(d);
  x.setHours(12, 0, 0, 0);
  const day = (x.getDay() + 6) % 7; // Mon=0
  x.setDate(x.getDate() - day);
  return x;
}

function addDays(d: Date, n: number): Date {
  const x = new Date(d);
  x.setDate(x.getDate() + n);
  return x;
}

function isoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function formatDayHeader(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  return `${DAY_LABELS[(dt.getDay() + 6) % 7]} ${String(d).padStart(2, "0")}/${String(m).padStart(2, "0")}`;
}

function RdvPanel() {
  const [weekStart, setWeekStart] = useState(() => mondayOf(new Date()));
  const [slots, setSlots] = useState<AgendaSlot[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [connected, setConnected] = useState<boolean | null>(null);
  const [cacheAt, setCacheAt] = useState("");
  const [liveError, setLiveError] = useState("");

  const dateFrom = isoDate(weekStart);
  const dateTo = isoDate(addDays(weekStart, 6));
  const days = Array.from({ length: 7 }, (_, i) => isoDate(addDays(weekStart, i)));

  async function load() {
    setError("");
    try {
      const r = await adminApi.agenda(dateFrom, dateTo);
      setSlots(r.slots);
      setConnected(Boolean(r.session?.connected));
      setCacheAt(r.cache_updated_at || r.session?.cache_updated_at || "");
      setLiveError(r.live_error || r.session?.cache_error || "");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur chargement agenda");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    setLoading(true);
    void load();
      const t = window.setInterval(() => void load(), 120_000);
    return () => window.clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dateFrom, dateTo]);

  async function refreshLive() {
    setRefreshing(true);
    setError("");
    try {
      await adminApi.refreshAgenda();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Refresh Doctolib échoué");
      await load();
    } finally {
      setRefreshing(false);
    }
  }

  const byDay = useMemo(() => {
    const map: Record<string, AgendaSlot[]> = {};
    for (const d of days) map[d] = [];
    for (const s of slots) {
      if (!map[s.appointment_date]) continue;
      map[s.appointment_date].push(s);
    }
    return map;
  }, [slots, days]);

  const weekLabel = `${formatDayHeader(dateFrom).slice(4)} → ${formatDayHeader(dateTo).slice(4)}`;

  return (
    <div className="agenda-page">
      <div className="agenda-toolbar">
        <div className="agenda-toolbar__nav">
          <button type="button" className="btn btn--ghost" onClick={() => setWeekStart(addDays(weekStart, -7))}>
            ← Semaine
          </button>
          <button type="button" className="btn btn--ghost" onClick={() => setWeekStart(mondayOf(new Date()))}>
            Aujourd’hui
          </button>
          <button type="button" className="btn btn--ghost" onClick={() => setWeekStart(addDays(weekStart, 7))}>
            Semaine →
          </button>
        </div>
        <p className="agenda-toolbar__range">{weekLabel}</p>
        <button type="button" className="btn" disabled={refreshing} onClick={() => void refreshLive()}>
          {refreshing ? "Sync Doctolib…" : "Rafraîchir Doctolib"}
        </button>
      </div>

      <div className={`agenda-status ${connected ? "is-ok" : "is-warn"}`}>
        <span className="agenda-status__dot" />
        {connected === null
          ? "Connexion Doctolib…"
          : connected
            ? "Connecté à Doctolib Pro — agenda synchronisé"
            : "Compte Doctolib sans Agenda (Connect seulement) — mets le compte Pro qui ouvre l’agenda au cabinet dans Paramètres"}
        {cacheAt ? <span className="muted"> · cache {cacheAt.slice(0, 19).replace("T", " ")} UTC</span> : null}
      </div>
      {liveError ? (
        <p className="error">
          Doctolib : {liveError}
          <br />
          <span className="muted">
            Ce n’est pas un bug de sync : le compte enregistré n’a pas le droit Agenda (« Capacité
            manquante »). Dans l’onglet Paramètres, saisis l’e-mail/mot de passe du compte Pro qui
            ouvre vraiment l’emploi du temps (souvent le compte Sarah / admin cabinet), pas un
            compte Connect-only.
          </span>
        </p>
      ) : null}
      {error ? <p className="error">{error}</p> : null}

      <div className="agenda-legend">
        <span className="agenda-pill agenda-pill--wa">WA envoyé</span>
        <span className="agenda-pill agenda-pill--pending">En attente</span>
      </div>

      {loading ? (
        <p className="muted">Chargement de l’emploi du temps…</p>
      ) : (
        <div className="agenda-week">
          {days.map((d) => (
            <div key={d} className="agenda-day">
              <header className="agenda-day__head">{formatDayHeader(d)}</header>
              <div className="agenda-day__list">
                {(() => {
                  const active = (byDay[d] || []).filter((s) => !s.cancelled);
                  if (active.length === 0) return <p className="agenda-empty">—</p>;
                  return active.map((s) => {
                    const title = (s.label || s.patient_phone || "Patient").replace(/\+/g, "").trim();
                    const cls = s.whatsapp_sent ? "agenda-slot is-wa" : "agenda-slot is-pending";
                    return (
                      <article key={`${s.appointment_date}|${s.appointment_time}|${title}`} className={cls}>
                        <div className="agenda-slot__time">{s.appointment_time}</div>
                        <div className="agenda-slot__name">{title}</div>
                        {s.whatsapp_sent ? (
                          <span className="agenda-slot__badge" title="Confirmation WhatsApp envoyée">
                            WA ✓
                          </span>
                        ) : (
                          <span
                            className="agenda-slot__badge agenda-slot__badge--pending"
                            title="Confirmation pas encore envoyée"
                          >
                            En attente
                          </span>
                        )}
                      </article>
                    );
                  });
                })()}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function CabinetPanel() {
  const [schema, setSchema] = useState<FieldSchema[]>([]);
  const [values, setValues] = useState<Record<string, string>>({});
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [proEmail, setProEmail] = useState("");
  const [proPassword, setProPassword] = useState("");
  const [proConfigured, setProConfigured] = useState(false);
  const [proStatus, setProStatus] = useState("");
  const [proError, setProError] = useState("");

  useEffect(() => {
    Promise.all([adminApi.cabinet(), adminApi.doctolibPro()])
      .then(([r, pro]) => {
        setSchema(r.fields_schema);
        setValues(
          Object.fromEntries(
            Object.entries(r.values).map(([k, v]) => [k, String(v ?? "")]),
          ),
        );
        setProEmail(pro.email);
        setProConfigured(pro.configured);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Erreur"))
      .finally(() => setLoading(false));
  }, []);

  async function save(e: FormEvent) {
    e.preventDefault();
    setStatus("");
    setError("");
    try {
      await adminApi.saveCabinet(values);
      setStatus("Paramètres cabinet enregistrés.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur sauvegarde");
    }
  }

  async function saveDoctolib(e: FormEvent) {
    e.preventDefault();
    setProStatus("");
    setProError("");
    try {
      await adminApi.saveDoctolibPro(proEmail.trim(), proPassword);
      setProPassword("");
      setProConfigured(true);
      setProStatus("Identifiants Doctolib enregistrés. Les prochains RDV partiront automatiquement sur WhatsApp.");
    } catch (err) {
      setProError(err instanceof Error ? err.message : "Erreur sauvegarde");
    }
  }

  if (loading) return <p className="muted">Chargement…</p>;

  return (
    <div className="cabinet-page">
      <section className="doctolib-pro">
        <h2>Connexion Doctolib Pro (automatisation WhatsApp)</h2>
        <p className="muted">
          Les e-mails Doctolib n’incluent pas le téléphone du patient. Pour envoyer
          la confirmation WhatsApp <strong>sans rien faire à la main</strong>, le serveur
          doit ouvrir la fiche du rendez-vous dans Doctolib Pro, comme au cabinet.
        </p>
        <p className="muted">
          Saisissez ici l’e-mail et le mot de passe du compte <strong>Doctolib Pro qui ouvre l’agenda</strong>
          au cabinet (souvent le compte Sarah / admin — pas un compte qui n’a que Connect).
          Ils restent sur le serveur, le mot de passe n’est jamais réaffiché.
        </p>
        {proConfigured ? (
          <p className="ok">
            Compte configuré ({proEmail || "…"}). Vérifie que ce compte ouvre bien l’agenda dans un
            navigateur — sinon les sync échoueront avec « Capacité manquante ».
          </p>
        ) : (
          <p className="error">Pas encore configuré — aucun WhatsApp automatique tant que ce formulaire n’est pas rempli.</p>
        )}
        <form className="create-form" onSubmit={saveDoctolib}>
          <label>
            E-mail Doctolib Pro
            <input
              type="email"
              value={proEmail}
              onChange={(e) => setProEmail(e.target.value)}
              placeholder="sarah@… ou contact@belkhaan-kine.fr"
              required
              autoComplete="off"
            />
          </label>
          <label>
            Mot de passe Doctolib Pro
            <input
              type="password"
              value={proPassword}
              onChange={(e) => setProPassword(e.target.value)}
              placeholder={proConfigured ? "Laisser vide pour ne pas changer" : "Mot de passe du compte Pro"}
              required={!proConfigured}
              autoComplete="new-password"
            />
          </label>
          <button type="submit" className="btn">
            Enregistrer Doctolib Pro
          </button>
        </form>
        {proStatus ? <p className="ok">{proStatus}</p> : null}
        {proError ? <p className="error">{proError}</p> : null}
      </section>

      <form className="cabinet" onSubmit={save}>
        <h2>Infos cabinet</h2>
        <div className="cabinet__grid">
          {schema.map((f) => (
            <label key={f.key} className="field">
              {f.label}
              <input
                type={f.type === "email" ? "email" : f.type === "url" ? "url" : "text"}
                value={values[f.key] ?? ""}
                onChange={(e) => setValues((v) => ({ ...v, [f.key]: e.target.value }))}
              />
            </label>
          ))}
        </div>
        <button type="submit" className="btn">
          Enregistrer les paramètres
        </button>
        {status ? <p className="ok">{status}</p> : null}
        {error ? <p className="error">{error}</p> : null}
      </form>
    </div>
  );
}

function EscalationsPanel() {
  const [list, setList] = useState<EscalationItem[]>([]);
  const [selected, setSelected] = useState<string>("");
  const [thread, setThread] = useState<ConversationMessage[]>([]);
  const [meta, setMeta] = useState<{ name: string; date: string; time: string }>({
    name: "",
    date: "",
    time: "",
  });
  const [draft, setDraft] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [mobileDetail, setMobileDetail] = useState(false);

  async function refreshList() {
    const r = await adminApi.escalations();
    setList(r.escalations);
    return r.escalations;
  }

  async function openThread(phone: string, opts: { openMobile?: boolean } = {}) {
    const openMobile = opts.openMobile !== false;
    setSelected(phone);
    setStatus("");
    setError("");
    if (openMobile) setMobileDetail(true);
    const r = await adminApi.escalation(phone);
    setThread(r.messages);
    setMeta({
      name: r.patient_name || "",
      date: r.appointment_date || "",
      time: r.appointment_time || "",
    });
  }

  useEffect(() => {
    refreshList()
      .then((items) => {
        if (items[0] && window.matchMedia("(min-width: 861px)").matches) {
          return openThread(items[0].patient_phone, { openMobile: false });
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Erreur"))
      .finally(() => setLoading(false));
  }, []);

  async function sendReply(e: FormEvent) {
    e.preventDefault();
    if (!selected || !draft.trim()) return;
    setStatus("");
    setError("");
    try {
      await adminApi.replyEscalation(selected, draft.trim());
      setDraft("");
      setStatus("Message envoyé sur WhatsApp.");
      await openThread(selected, { openMobile: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur envoi");
    }
  }

  async function closeCase() {
    if (!selected) return;
    setError("");
    try {
      await adminApi.closeEscalation(selected);
      setStatus("Escalade clôturée.");
      setMobileDetail(false);
      const items = await refreshList();
      if (items[0] && window.matchMedia("(min-width: 861px)").matches) {
        await openThread(items[0].patient_phone, { openMobile: false });
      } else {
        setSelected("");
        setThread([]);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Erreur clôture");
    }
  }

  if (loading) return <p className="muted">Chargement…</p>;

  return (
    <div className={mobileDetail ? "split split--detail" : "split"}>
      <aside className="nav-list">
        <p className="nav-group__title">Escalades ouvertes ({list.length})</p>
        {list.length === 0 ? (
          <p className="muted" style={{ padding: "0.5rem" }}>
            Aucune escalade en cours.
          </p>
        ) : (
          list.map((item) => (
            <button
              key={item.patient_phone}
              type="button"
              className={item.patient_phone === selected ? "nav-item is-active" : "nav-item"}
              onClick={() => openThread(item.patient_phone)}
            >
              <strong>{item.patient_name || item.patient_phone}</strong>
              <br />
              <span className="muted">{item.patient_phone}</span>
            </button>
          ))
        )}
      </aside>

      <section className="editor escalade">
        {selected ? (
          <>
            <button type="button" className="back-btn" onClick={() => setMobileDetail(false)}>
              ← Retour à la liste
            </button>
            <header className="editor__head">
              <div>
                <h2>{meta.name || selected}</h2>
                <p className="muted">
                  {selected}
                  {meta.date ? ` · RDV ${meta.date}${meta.time ? ` à ${meta.time}` : ""}` : ""}
                </p>
              </div>
              <button type="button" className="btn btn--ghost" onClick={closeCase}>
                Clôturer
              </button>
            </header>

            <div className="thread">
              {thread.length === 0 ? (
                <p className="muted">Pas encore d&apos;historique de messages.</p>
              ) : (
                thread.map((m) => (
                  <div key={m.id} className={`bubble bubble--${m.role}`}>
                    <p className="bubble__meta">
                      {m.role === "patient" ? "Patient" : m.role === "admin" ? "Vous" : "Bot"} ·{" "}
                      {new Date(m.timestamp).toLocaleString("fr-FR")}
                    </p>
                    <p className="bubble__text">{m.detail}</p>
                  </div>
                ))
              )}
            </div>

            <form className="reply" onSubmit={sendReply}>
              <textarea
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                rows={4}
                placeholder="Votre réponse au patient (envoyée sur WhatsApp)…"
                required
              />
              <button type="submit" className="btn btn--block">
                Envoyer sur WhatsApp
              </button>
            </form>
            {status ? <p className="ok">{status}</p> : null}
            {error ? <p className="error">{error}</p> : null}
          </>
        ) : (
          <p className="muted desktop-only">
            Sélectionnez une escalade ou attendez qu&apos;un patient demande un humain.
          </p>
        )}
      </section>
    </div>
  );
}

export default function App() {
  const [authed, setAuthed] = useState(false);
  const [checking, setChecking] = useState(true);
  const [tab, setTab] = useState<Tab>(() =>
    new URLSearchParams(window.location.search).get("capture") === "1" ? "rdv" : "escalations",
  );

  useEffect(() => {
    const token = getToken();
    if (!token) {
      setChecking(false);
      return;
    }
    adminApi
      .me()
      .then(() => setAuthed(true))
      .catch(() => setToken(null))
      .finally(() => setChecking(false));
  }, []);

  if (checking) return <div className="page"><p className="muted">Chargement…</p></div>;
  if (!authed) return <Login onOk={() => setAuthed(true)} />;

  return (
    <div className="page">
      <header className="topbar">
        <div>
          <p className="topbar__mark">BELKHAAN KINE</p>
          <h1>Administration WhatsApp</h1>
        </div>
        <button
          type="button"
          className="btn btn--ghost"
          onClick={() => {
            setToken(null);
            setAuthed(false);
          }}
        >
          Déconnexion
        </button>
      </header>

      <nav className="tabs">
        <button
          type="button"
          className={tab === "rdv" ? "tab is-active" : "tab"}
          onClick={() => setTab("rdv")}
        >
          RDV Doctolib
        </button>
        <button
          type="button"
          className={tab === "escalations" ? "tab is-active" : "tab"}
          onClick={() => setTab("escalations")}
        >
          Escalades
        </button>
        <button
          type="button"
          className={tab === "messages" ? "tab is-active" : "tab"}
          onClick={() => setTab("messages")}
        >
          Cas & réponses
        </button>
        <button
          type="button"
          className={tab === "cabinet" ? "tab is-active" : "tab"}
          onClick={() => setTab("cabinet")}
        >
          Paramètres cabinet
        </button>
      </nav>

      <main>
        {tab === "rdv" ? (
          <RdvPanel />
        ) : tab === "escalations" ? (
          <EscalationsPanel />
        ) : tab === "messages" ? (
          <MessagesPanel />
        ) : (
          <CabinetPanel />
        )}
      </main>
    </div>
  );
}
