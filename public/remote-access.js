(() => {
  "use strict";

  function node(tag, label, attributes = {}) {
    const item = document.createElement(tag);
    item.textContent = label;
    for (const [name, value] of Object.entries(attributes)) item.setAttribute(name, value);
    return item;
  }

  const wizard = document.querySelector("#remote-access") || node("details", "", {id: "remote-access"});
  const summary = node("summary", "Remote access");
  const intro = node("p", "Prepare a route for viewer access to this ServerByte installation.");
  const form = node("form", "", {class: "remote-access-form"});
  const output = node("div", "", {class: "remote-access-output", "aria-live": "polite"});
  const feedback = node("p", "", {role: "status"});
  const mode = node("select", "", {name: "mode"});
  const host = node("input", "", {name: "hostname", placeholder: "monitor.example.net", autocapitalize: "none"});
  const tunnel = node("select", "", {name: "tunnelSelection"});
  const tunnelId = node("input", "", {name: "tunnel", placeholder: "Existing tunnel UUID", autocapitalize: "none"});
  const team = node("input", "", {name: "team", placeholder: "Team slug", autocapitalize: "none"});
  const audience = node("input", "", {name: "audience", placeholder: "64-character audience tag", autocapitalize: "none"});
  const detectButton = node("button", "Check local connectors", {type: "button"});
  const verifyButton = node("button", "Verify configured HTTPS", {type: "button"});
  const inspectButton = node("button", "Inspect Cloudflare inventory", {type: "button"});
  const planButton = node("button", "Prepare plan", {type: "submit"});
  const cloud = node("fieldset", "", {class: "remote-access-cloud"});
  const controls = node("div", "", {class: "remote-access-controls"});
  let pending = false;
  let displayVersion = 0;

  function field(label, input) {
    const element = node("label", label);
    element.append(input);
    return element;
  }

  function list(items, ordered = false) {
    const element = node(ordered ? "ol" : "ul", "");
    for (const item of items) element.append(node("li", item));
    return element;
  }

  async function request(body, render, clearPlan = true) {
    if (pending) return;
    pending = true;
    if (clearPlan) output.replaceChildren();
    feedback.textContent = "Checking…";
    form.setAttribute("aria-busy", "true");
    for (const button of form.querySelectorAll("button")) button.disabled = true;
    const fields = JSON.stringify(Object.fromEntries(new FormData(form)));
    const version = displayVersion;
    try {
      const response = await fetch("/api/remote-access", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        cache: "no-store",
        body: JSON.stringify(body),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Remote access request failed.");
      if (version !== displayVersion) return;
      feedback.textContent = "";
      if (fields === JSON.stringify(Object.fromEntries(new FormData(form)))) render(data);
    } catch (error) {
      if (version === displayVersion) feedback.textContent = error.message;
    } finally {
      pending = false;
      form.removeAttribute("aria-busy");
      for (const button of form.querySelectorAll("button")) button.disabled = false;
    }
  }

  function renderPlan(plan) {
    if (plan.status === "blocked") {
      output.append(node("h3", "Resolve these conflicts"), list(plan.conflicts));
      return;
    }
    output.append(node("h3", "Pending plan"), list(plan.steps, true));
    if (plan.configuration) {
      output.append(node("h4", "Proxy configuration"), node("pre", plan.configuration));
    }
    output.append(node("h4", "ServerByte settings"),
      node("pre", JSON.stringify({set: plan.set, remove: plan.remove}, null, 2)),
      node("h4", "Rollback"), list(plan.rollback.steps, true),
      node("pre", JSON.stringify({set: plan.rollback.set, remove: plan.rollback.remove}, null, 2)));
    window.dispatchEvent(new CustomEvent("sb:remote-plan", {detail: {plan, output}}));
  }

  function renderInventory(inventory) {
    tunnel.replaceChildren(node("option", "Enter a tunnel UUID", {value: ""}));
    for (const item of inventory.tunnels || []) {
      tunnel.append(node("option", `${item.name} (${item.id})`, {value: item.id}));
    }
    const records = (inventory.records || []).map(row => `${row.type} ${row.name} → ${row.content}`);
    const applications = (inventory.applications || []).map(row => `${row.name} · ${row.domain}`);
    output.append(node("h3", "Cloudflare inventory"));
    if (records.length || applications.length) output.append(list([...records, ...applications]));
    for (const app of inventory.applications || []) {
      if (app.domain !== host.value || !app.audience) continue;
      const use = node("button", "Use " + app.name + " audience", {type:"button"});
      use.addEventListener("click", () => {
        audience.value = app.audience;
        output.replaceChildren();
      });
      output.append(use);
    }
    feedback.textContent = Object.keys(inventory).length
      ? "Review the existing entries before preparing the plan."
      : "Cloudflare inventory is unavailable. Verify DNS, tunnel and Access records in Cloudflare.";
  }

  function renderVerification(result) {
    const checks = [
      result.tls ? "The server verified TLS for the configured hostname." : "The server could not verify HTTPS.",
      result.reachable ? `HTTPS responded with status ${result.status}.` : "The server did not receive an HTTPS response.",
      result.denied ? "The request without credentials was denied." : "Denial of the request without credentials was not verified.",
    ];
    output.append(node("h3", "Verification"), list(checks),
      node("p", "Repeat the access check on an unauthorized device and verify viewer sign-in on an approved device."));
    if (result.mobileQr) {
      const matrix = result.mobileQr;
      const scale = Math.max(1, Math.floor(240 / matrix.length));
      const size = matrix.length * scale;
      const canvas = node("canvas", "", {
        class: "remote-access-qr", role: "img", "aria-label": "QR code for the verified HTTPS dashboard",
        width: size, height: size,
      });
      const context = canvas.getContext("2d");
      if (!context) return;
      context.fillStyle = "#fff";
      context.fillRect(0, 0, size, size);
      context.fillStyle = "#000";
      matrix.forEach((row, y) => row.forEach((filled, x) => {
        if (filled) context.fillRect(x * scale, y * scale, scale, scale);
      }));
      output.append(node("h4", "Open on your phone"),
        node("p", "Scan with your phone’s camera, then sign in as viewer."), canvas);
    } else if (result.mobileQrUnavailable) {
      output.append(node("p", "The optional QR code package is unavailable in this installation."));
    }
  }

  for (const [value, label] of Object.entries({
    local: "Local only",
    "cloudflare-private": "Existing Cloudflare One private route",
    "cloudflare-published": "Published Cloudflare Tunnel with Access",
    caddy: "Private Caddy proxy",
    tailscale: "Tailscale private network",
  })) mode.append(node("option", label, {value}));

  const hostField = field("HTTPS hostname", host);
  cloud.append(node("legend", "Existing Cloudflare configuration"), inspectButton,
    field("Detected tunnel", tunnel), field("Selected tunnel UUID", tunnelId),
    field("Access team", team), field("Access audience", audience));
  tunnel.append(node("option", "Enter a tunnel UUID", {value: ""}));
  controls.append(planButton, detectButton, verifyButton);
  form.append(field("Access method", mode), hostField, cloud, controls);
  wizard.replaceChildren(summary, intro, form, feedback, output);
  wizard.hidden = true;

  function syncMode() {
    hostField.hidden = mode.value === "local";
    host.required = !hostField.hidden;
    cloud.hidden = mode.value !== "cloudflare-published";
    for (const input of [tunnelId, team, audience]) input.required = !cloud.hidden;
  }

  form.addEventListener("input", () => output.replaceChildren());
  mode.addEventListener("change", syncMode);
  host.addEventListener("input", () => {
    tunnel.replaceChildren(node("option", "Enter a tunnel UUID", {value: ""}));
  });
  tunnel.addEventListener("change", () => {
    if (tunnel.value) tunnelId.value = tunnel.value;
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    request({action: "plan", ...Object.fromEntries(new FormData(form))}, renderPlan);
  });
  detectButton.addEventListener("click", () => request({action: "detect"}, data => {
    if (data.configuredHost && !host.value) host.value = data.configuredHost;
    const available = [];
    if (data.cloudflared) available.push("cloudflared");
    if (data.cloudflaredConfig) available.push("cloudflared configuration");
    if (data.caddy) available.push("Caddy");
    if (data.tailscale) available.push("Tailscale");
    feedback.textContent = available.length ? `Detected ${available.join(", ")}.` : "No connector detected locally.";
  }));
  verifyButton.addEventListener("click", () => request({action: "verify"}, renderVerification));
  inspectButton.addEventListener("click", () => {
    if (host.reportValidity()) request({action: "inspect", hostname: host.value}, renderInventory);
  });

  syncMode();
  function mount() {
    if (!wizard.isConnected) {
      const settings = document.querySelector("#admin-tools");
      if (settings) settings.after(wizard);
      else (document.querySelector("main") || document.body).append(wizard);
    }
  }
  window.remoteAccess = {
    setEnabled(enabled) {
      mount();
      wizard.hidden = !enabled;
      if (!enabled) {
        displayVersion += 1;
        wizard.open = false;
        output.replaceChildren();
        feedback.textContent = "";
      }
    },
    open() {
      mount();
      if (wizard.hidden) return;
      wizard.open = true;
      wizard.scrollIntoView({block: "start"});
      summary.focus({preventScroll: true});
    },
  };
})();
