const apiUrl = document.getElementById("apiUrl");
const secret = document.getElementById("secret");
const ok = document.getElementById("ok");

chrome.storage.sync.get(["apiUrl", "secret"], (s) => {
  apiUrl.value = s.apiUrl || "https://api.belkhaan-kine.fr";
  secret.value = s.secret || "";
});

document.getElementById("save").addEventListener("click", () => {
  chrome.storage.sync.set(
    {
      apiUrl: apiUrl.value.trim().replace(/\/$/, ""),
      secret: secret.value.trim(),
    },
    () => {
      ok.textContent = "Enregistré.";
    },
  );
});
