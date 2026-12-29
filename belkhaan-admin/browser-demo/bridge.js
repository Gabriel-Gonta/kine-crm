/* Démo autonome dans le navigateur : le vrai serveur du CRM (Python) tourne ici grâce à Pyodide.
   Chaque appel à /admin/api/… ou /webhooks/… est servi localement, sans réseau. Données factices uniquement. */
(function () {
  "use strict";
  var here = location.href.replace(/[#?].*$/, "").replace(/[^/]*$/, "");
  var base = document.createElement("base");
  base.href = here;
  document.head.prepend(base);
  // L'appli route sur le chemin : on démarre à la racine.
  try { history.replaceState(null, "", "/"); } catch (e) { /* ignoré */ }

  // ---------------------------------------------------------------- écran de chargement
  var veil = document.createElement("div");
  veil.id = "bk-veil";
  veil.innerHTML = '<div style="max-width:420px;text-align:center;display:flex;flex-direction:column;gap:14px;align-items:center">' +
    '<strong style="font:800 34px Parkinsans,system-ui,sans-serif;letter-spacing:-.02em">Cabinet Belkhaan</strong>' +
    '<span id="bk-step" style="color:#D9CFC1">Démarrage du serveur de démo…</span>' +
    '<span style="width:260px;height:6px;border-radius:6px;background:#3A342E;overflow:hidden"><span id="bk-bar" style="display:block;height:100%;width:5%;background:#D99A2B;transition:width .3s"></span></span>' +
    '<span style="font-size:13px;color:#9C9184">Démo autonome : le serveur tourne dans votre navigateur, avec des données factices. Rien n\'est envoyé.</span></div>';
  veil.setAttribute("style", "position:fixed;inset:0;z-index:9999;background:#1E1B18;color:#F5EFE6;display:grid;place-items:center;font:15px/1.5 system-ui,sans-serif;padding:20px");
  function step(text, pct) {
    var s = document.getElementById("bk-step"), b = document.getElementById("bk-bar");
    if (s) s.textContent = text;
    if (b) b.style.width = pct + "%";
  }
  document.addEventListener("DOMContentLoaded", function () { document.body.appendChild(veil); });

  // ---------------------------------------------------------------- dialogues bloqués par le cadre : remplacés
  window.confirm = function () { return true; };
  window.alert = function (msg) {
    var d = document.createElement("div");
    d.textContent = String(msg);
    d.setAttribute("style", "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:9998;background:#1E1B18;color:#F5EFE6;padding:12px 18px;border-radius:999px;font:600 14px system-ui;max-width:90vw;box-shadow:0 10px 30px rgba(0,0,0,.25)");
    document.body.appendChild(d);
    setTimeout(function () { d.remove(); }, 5000);
  };

  // ---------------------------------------------------------------- serveur Python
  var cookies = {};
  var ready = (async function () {
    try {
      step("Chargement de Python…", 10);
      await new Promise(function (ok, ko) {
        var s = document.createElement("script");
        s.src = here + "pyodide/pyodide.js";
        s.onload = ok; s.onerror = function () { ko(new Error("pyodide.js")); };
        document.head.appendChild(s);
      });
      var py = await window.loadPyodide({ indexURL: here + "pyodide/" });
      step("Chargement des bibliothèques…", 35);
      await py.loadPackage(["pydantic", "cryptography", "sqlite3", "ssl"]);
      var site = py.runPython("import site; site.getsitepackages()[0]");
      var wheels = await (await fetch(here + "wheels/list.json")).json();
      step("Installation du serveur du cabinet…", 55);
      for (var i = 0; i < wheels.length; i++) {
        var buf = await (await fetch(here + "wheels/" + wheels[i])).arrayBuffer();
        py.unpackArchive(new Uint8Array(buf), "zip", { extractDir: site });
      }
      var fsbuf = await (await fetch(here + "fs.zip")).arrayBuffer();
      py.unpackArchive(new Uint8Array(fsbuf), "zip", { extractDir: "/" });
      step("Démarrage du CRM et des données de démo…", 75);
      await py.runPythonAsync("exec(open('/srv/boot.py').read(), globals())");
      var demo = JSON.parse(py.runPython("import json; json.dumps(DEMO)"));
      window.__BK_DEMO__ = {
        accounts: demo.accounts, password: demo.password, patients: demo.patients, otp: demo.patient_otp,
        gateKey: demo.gate_key, displayToken: demo.display_token, cancelAppointment: demo.cancel_request_appointment,
        soon: function (minutes) { return JSON.parse(py.globals.get("demo_soon")(minutes || 20)); },
        tick: function () { try { py.globals.get("tick")(); } catch (e) { console.warn(e); } },
      };
      setInterval(window.__BK_DEMO__.tick, 60000);
      step("Prêt", 100);
      setTimeout(function () { veil.remove(); }, 250);
      return py;
    } catch (e) {
      step("La démo n'a pas pu démarrer : " + (e && e.message ? e.message : e) + ". Rechargez la page.", 100);
      throw e;
    }
  })();

  async function serve(method, url, headers, body) {
    var py = await ready;
    var hdrs = [];
    headers.forEach(function (v, k) { hdrs.push([k, v]); });
    var jar = Object.keys(cookies).map(function (k) { return k + "=" + cookies[k]; }).join("; ");
    if (jar) hdrs.push(["cookie", jar]);
    var res = await py.globals.get("handle")(method, url.pathname, url.search.replace(/^\?/, ""), py.toPy(hdrs), py.toPy(body));
    var out = res.toJs();
    res.destroy();
    var status = out[0], list = JSON.parse(out[1]), bytes = out[2];
    var h = new Headers();
    list.forEach(function (kv) {
      if (kv[0].toLowerCase() === "set-cookie") {
        var first = kv[1].split(";")[0], eq = first.indexOf("=");
        var name = first.slice(0, eq).trim(), val = first.slice(eq + 1);
        if (/max-age=0/i.test(kv[1]) || val === '""' || val === "") delete cookies[name]; else cookies[name] = val;
      } else h.append(kv[0], kv[1]);
    });
    return new Response(status === 204 ? null : bytes, { status: status, headers: h });
  }

  function isLocal(u) { return /^\/(admin\/api|webhooks)\//.test(u.pathname); }

  // L'hébergeur des artefacts ne sert pas les .zip / .whl : ils sont livrés en base64 dans un .json
  // à côté, et redonnés ici tels quels à Pyodide et au chargeur.
  function isPacked(u) { return u.href.indexOf(here) === 0 && /\.(zip|whl)$/.test(u.pathname); }
  function unb64(s) {
    if (Uint8Array.fromBase64) return Uint8Array.fromBase64(s);
    var bin = atob(s), out = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }
  async function packed(u) {
    var r = await realFetch(u.href + ".json");
    if (!r.ok) return new Response(null, { status: r.status });
    return new Response(unb64(await r.json()), { status: 200, headers: { "content-type": "application/octet-stream" } });
  }

  var realFetch = window.fetch.bind(window);
  window.fetch = async function (input, init) {
    var req = input instanceof Request ? input : null;
    var url = new URL(req ? req.url : String(input), location.href);
    if (isPacked(url)) return packed(url);
    if (url.origin !== location.origin || !isLocal(url)) return realFetch(input, init);
    init = init || {};
    var method = (init.method || (req && req.method) || "GET").toUpperCase();
    var headers = new Headers(init.headers || (req && req.headers) || {});
    var body = new Uint8Array();
    var src = init.body !== undefined ? init.body : null;
    if (src instanceof FormData) {
      var r = new Request("https://demo.local/", { method: "POST", body: src });
      headers.set("content-type", r.headers.get("content-type"));
      body = new Uint8Array(await r.arrayBuffer());
    } else if (typeof src === "string") body = new TextEncoder().encode(src);
    else if (src instanceof ArrayBuffer || ArrayBuffer.isView(src)) body = new Uint8Array(src.buffer || src);
    return serve(method, url, headers, body);
  };

  // Liens et fenêtres vers l'API (factures à imprimer, documents) : ouverts dans un panneau de la page.
  function showResponse(url) {
    fetch(url).then(function (r) { return r.blob(); }).then(function (b) {
      var panel = document.createElement("div");
      panel.setAttribute("style", "position:fixed;inset:20px;z-index:9997;background:#FFFDF9;border-radius:20px;box-shadow:0 30px 80px rgba(0,0,0,.35);display:flex;flex-direction:column;overflow:hidden");
      var bar = document.createElement("div");
      bar.setAttribute("style", "display:flex;justify-content:flex-end;padding:10px;border-bottom:1px solid #E4DACB");
      var close = document.createElement("button");
      close.textContent = "Fermer";
      close.setAttribute("style", "height:36px;padding:0 16px;border-radius:999px;border:1px solid #E4DACB;background:#fff;font:600 14px system-ui;cursor:pointer");
      close.onclick = function () { panel.remove(); };
      bar.appendChild(close);
      var frame = document.createElement("iframe");
      frame.setAttribute("style", "flex:1;border:0;width:100%");
      frame.src = URL.createObjectURL(b);
      panel.appendChild(bar); panel.appendChild(frame);
      document.body.appendChild(panel);
    });
  }
  var realOpen = window.open;
  window.open = function (u) {
    try { var url = new URL(String(u), location.origin); if (isLocal(url)) { showResponse(url.href); return null; } } catch (e) { /* ignoré */ }
    return realOpen.apply(window, arguments);
  };
  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[href]") : null;
    if (!a) return;
    var url = new URL(a.getAttribute("href"), location.origin);
    if (isLocal(url)) { e.preventDefault(); showResponse(url.href); }
  }, true);
})();
