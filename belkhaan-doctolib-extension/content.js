(() => {
  if (window.__belkhaanDock) return;
  window.__belkhaanDock = true;

  const MONTHS = {
    janvier: "01",
    fevrier: "02",
    février: "02",
    mars: "03",
    avril: "04",
    mai: "05",
    juin: "06",
    juillet: "07",
    aout: "08",
    août: "08",
    septembre: "09",
    octobre: "10",
    novembre: "11",
    decembre: "12",
    décembre: "12",
  };

  function normalizePhone(raw) {
    if (!raw) return "";
    let p = String(raw).replace(/[^\d+]/g, "");
    if (p.startsWith("00")) p = "+" + p.slice(2);
    if (p.startsWith("0") && p.length === 10) p = "+33" + p.slice(1);
    if (p.startsWith("33") && p.length === 11) p = "+" + p;
    if (!p.startsWith("+") && p.length >= 10) p = "+" + p;
    return p;
  }

  function textOf(el) {
    return (el?.innerText || el?.textContent || "").replace(/\s+/g, " ").trim();
  }

  function scanPage() {
    const pageText = textOf(document.body);
    const out = {
      patient_name: "",
      patient_phone: "",
      patient_email: "",
      appointment_date: "",
      appointment_time: "",
      appointment_id: "",
    };

    const tel = document.querySelector('a[href^="tel:"]');
    if (tel) out.patient_phone = normalizePhone(tel.getAttribute("href").replace(/^tel:/i, ""));
    if (!out.patient_phone) {
      const m = pageText.match(/(?:\+33|0)[1-9](?:[\s.-]?\d{2}){4}/);
      if (m) out.patient_phone = normalizePhone(m[0]);
    }

    const mail = document.querySelector('a[href^="mailto:"]');
    if (mail) out.patient_email = mail.getAttribute("href").replace(/^mailto:/i, "").split("?")[0];

    const dateRe =
      /(\d{1,2})\s+(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre)\s+(\d{4})/i;
    const dm = pageText.match(dateRe);
    if (dm) {
      const day = dm[1].padStart(2, "0");
      const mon = MONTHS[dm[2].toLowerCase()] || "01";
      out.appointment_date = `${dm[3]}-${mon}-${day}`;
    } else {
      const iso = pageText.match(/\b(20\d{2})-(\d{2})-(\d{2})\b/);
      if (iso) out.appointment_date = `${iso[1]}-${iso[2]}-${iso[3]}`;
    }

    const tm = pageText.match(/\b(\d{1,2})\s*[h:]\s*(\d{2})\b/);
    if (tm) out.appointment_time = `${tm[1].padStart(2, "0")}:${tm[2]}`;

    const urlId = location.pathname.match(/appointments\/([^/?#]+)/i);
    if (urlId) out.appointment_id = urlId[1].slice(0, 80);

    const nameEl =
      document.querySelector('[data-test*="patient-name" i], [class*="patient-name" i], h1, h2');
    const maybeName = textOf(nameEl);
    if (maybeName && maybeName.length < 80 && !/rendez-vous|agenda|doctolib/i.test(maybeName)) {
      out.patient_name = maybeName;
    }

    return out;
  }

  function fillForm(data) {
    for (const [k, v] of Object.entries(data)) {
      const input = document.getElementById(`belkhaan-${k}`);
      if (input && v) input.value = v;
    }
  }

  function readForm() {
    return {
      patient_phone: document.getElementById("belkhaan-patient_phone").value.trim(),
      patient_name: document.getElementById("belkhaan-patient_name").value.trim(),
      patient_email: document.getElementById("belkhaan-patient_email").value.trim(),
      appointment_date: document.getElementById("belkhaan-appointment_date").value.trim(),
      appointment_time: document.getElementById("belkhaan-appointment_time").value.trim(),
      appointment_id: document.getElementById("belkhaan-appointment_id").value.trim(),
      send_whatsapp: true,
    };
  }

  function setStatus(text, cls) {
    const el = document.getElementById("belkhaan-status");
    el.className = cls || "";
    el.textContent = text;
  }

  const dock = document.createElement("div");
  dock.id = "belkhaan-dock";
  dock.innerHTML = `
    <div id="belkhaan-panel">
      <h3>Belkhaan WhatsApp</h3>
      <p>Ouvre la fiche RDV, vérifie les champs, envoie.</p>
      <label>Téléphone *</label>
      <input id="belkhaan-patient_phone" placeholder="+336…" />
      <label>Nom</label>
      <input id="belkhaan-patient_name" placeholder="Prénom Nom" />
      <label>Email</label>
      <input id="belkhaan-patient_email" placeholder="patient@mail.fr" />
      <label>Date (AAAA-MM-JJ)</label>
      <input id="belkhaan-appointment_date" placeholder="2026-08-20" />
      <label>Heure (HH:MM)</label>
      <input id="belkhaan-appointment_time" placeholder="09:00" />
      <label>Id RDV (optionnel)</label>
      <input id="belkhaan-appointment_id" placeholder="laissé vide = auto" />
      <div id="belkhaan-actions">
        <button type="button" id="belkhaan-scan">Lire la page</button>
        <button type="button" id="belkhaan-send">Envoyer au bot</button>
      </div>
      <div id="belkhaan-status"></div>
    </div>
    <button type="button" id="belkhaan-toggle">RDV → WhatsApp</button>
  `;
  document.documentElement.appendChild(dock);

  document.getElementById("belkhaan-toggle").addEventListener("click", () => {
    const panel = document.getElementById("belkhaan-panel");
    const open = panel.classList.toggle("is-open");
    if (open) fillForm(scanPage());
  });

  document.getElementById("belkhaan-scan").addEventListener("click", () => {
    fillForm(scanPage());
    setStatus("Champs mis à jour depuis la page.", "ok");
  });

  document.getElementById("belkhaan-send").addEventListener("click", () => {
    const payload = readForm();
    if (!payload.patient_phone) {
      setStatus("Téléphone obligatoire.", "err");
      return;
    }
    setStatus("Envoi…");
    chrome.runtime.sendMessage({ type: "send-rdv", payload }, (res) => {
      if (chrome.runtime.lastError) {
        setStatus(chrome.runtime.lastError.message, "err");
        return;
      }
      if (!res?.ok) {
        setStatus(res?.error || "Échec", "err");
        return;
      }
      const r = res.data || {};
      if (r.reason === "duplicate_appointment_id") {
        setStatus("Déjà envoyé (doublon). Pas de 2e WhatsApp.", "ok");
        return;
      }
      if (r.reason === "ok") {
        setStatus("OK — confirmation WhatsApp envoyée.", "ok");
        return;
      }
      setStatus(`Réponse : ${r.reason || "ok"}`, "ok");
    });
  });
})();
