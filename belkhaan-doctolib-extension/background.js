chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "send-rdv") {
    sendRdv(msg.payload)
      .then(sendResponse)
      .catch((err) => sendResponse({ ok: false, error: String(err) }));
    return true;
  }
  if (msg?.type === "get-settings") {
    chrome.storage.sync.get(["apiUrl", "secret"], (s) => {
      sendResponse({
        apiUrl: s.apiUrl || "https://api.belkhaan-kine.fr",
        secret: s.secret || "",
      });
    });
    return true;
  }
});

async function sendRdv(payload) {
  const s = await chrome.storage.sync.get(["apiUrl", "secret"]);
  const apiUrl = (s.apiUrl || "https://api.belkhaan-kine.fr").replace(/\/$/, "");
  const secret = s.secret || "";
  if (!secret) {
    return { ok: false, error: "Secret manquant — ouvre les options de l’extension." };
  }
  const res = await fetch(`${apiUrl}/internal/doctolib-rdv`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Webhook-Secret": secret,
    },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    return { ok: false, error: data.detail || `HTTP ${res.status}` };
  }
  return { ok: true, data };
}
