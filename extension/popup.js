fetch("http://localhost:8600/api/ext/hello", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"})
  .then(r => r.json()).then(h => {
    document.getElementById("eng").innerHTML = `<span class="ok">● Engine connected</span> · auto-apply ${h.auto_apply ? "ON" : "OFF"} · ${h.queued} queued`;
  }).catch(() => { document.getElementById("eng").innerHTML = `<span class="bad">● Engine not running</span>: double-click start.bat`; });
chrome.runtime.sendMessage({cmd: "status"}, s => {
  const t = (s && s.team) || [];
  document.getElementById("now").textContent = t.length ? `${t.length} agent(s) applying: ` + t.map(a => `${a.company} (step ${a.step})`).join(", ") : "Idle";
});
document.getElementById("kick").onclick = () => chrome.runtime.sendMessage({cmd: "kick"}, () => window.close());
