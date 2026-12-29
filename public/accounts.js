"use strict";

(() => {
  let allowed = false, configured = false, loading = false;
  let panel;
  let form;
  let list;
  let status;
  let totpRow;

  async function request(body) {
    const response = await fetch("/api/accounts", body ? {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    } : {});
    if (response.status === 401 || response.status === 403) {
      throw new Error("Sign in as a local administrator to manage accounts.");
    }
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Could not manage accounts.");
    return result;
  }

  function resetForm() {
    form.reset();
    form.elements.username.readOnly = false;
    form.elements.password.required = true;
    form.elements.totpSecret.required = !totpRow.hidden;
  }

  async function submit(body, success) {
    const controls = [...form.querySelectorAll("button"), ...list.querySelectorAll("button")];
    controls.forEach(button => { button.disabled = true; });
    try {
      render(await request(body));
      status.textContent = success;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      controls.forEach(button => { button.disabled = false; });
    }
  }

  function render(result) {
    totpRow.hidden = !result.totp;
    resetForm();
    list.replaceChildren();
    if (!result.accounts.length) {
      list.textContent = "No named accounts yet.";
      return;
    }
    for (const account of result.accounts) {
      const row = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = account.username + " · " + account.role;
      const edit = document.createElement("button");
      edit.type = "button";
      edit.textContent = "Edit";
      edit.setAttribute("aria-label", "Edit " + account.username);
      edit.onclick = () => {
        resetForm();
        form.elements.username.value = account.username;
        form.elements.username.readOnly = true;
        form.elements.role.value = account.role;
        form.elements.password.required = false;
        form.elements.totpSecret.required = false;
        form.elements.role.focus();
      };
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "Delete";
      remove.setAttribute("aria-label", "Delete " + account.username);
      remove.onclick = () => {
        if (window.confirm("Delete the account " + account.username + "?")) {
          submit({ action: "delete", username: account.username }, "Account deleted.");
        }
      };
      row.append(name, edit, remove);
      list.append(row);
    }
  }

  function mount() {
    panel = document.getElementById("accounts3");
    if (!panel || form) return;
    panel.classList.add("accounts-panel");
    panel.innerHTML = `
      <h2>Browser accounts</h2>
      <p>Manage named sign-ins. The bootstrap admin is configured in the server environment.</p>
      <ul class="accounts-list" aria-label="Named accounts"></ul>
      <form class="accounts-form" autocomplete="off">
        <label>Username <input name="username" required pattern="[a-z][a-z0-9_.\\-]{0,31}" maxlength="32" autocapitalize="none"></label>
        <label>Role <select name="role"><option value="viewer">Viewer</option><option value="operator">Operator</option><option value="admin">Admin</option></select></label>
        <label>Password <input name="password" type="password" autocomplete="new-password" minlength="32" maxlength="128"></label>
        <label data-totp hidden>Authenticator secret <input name="totpSecret" type="password" autocomplete="off" maxlength="103"></label>
        <p>Use a random 32–128 character URL-safe password. When editing, leave credential fields blank to keep them.</p>
        <div><button type="submit">Save account</button> <button type="reset">New account</button></div>
      </form>
      <p class="accounts-status" role="status"></p>`;
    form = panel.querySelector("form");
    list = panel.querySelector(".accounts-list");
    status = panel.querySelector(".accounts-status");
    totpRow = panel.querySelector("[data-totp]");
    form.addEventListener("submit", event => {
      event.preventDefault();
      const body = { action: "save", ...Object.fromEntries(new FormData(form)) };
      form.elements.password.value = "";
      form.elements.totpSecret.value = "";
      submit(body, "Account saved.");
    });
    form.addEventListener("reset", () => {
      form.elements.username.readOnly = false;
      form.elements.password.required = true;
      form.elements.totpSecret.required = !totpRow.hidden;
    });
  }

  window.serverByteAccounts = {
    setEnabled(enabled, active) {
      configured = active;
      allowed = Boolean(enabled);
      const section = document.getElementById("accounts3");
      if (section && !allowed) {
        section.hidden = true;
        if (form) resetForm();
        if (list) list.replaceChildren();
        if (status) status.textContent = "";
      }
    },
    async open() {
      if (!allowed || loading) return;
      if (!configured) {
        const hint=document.getElementById('accounts3');
        hint.hidden=false;
        hint.textContent='To add accounts, enable privateAccess, browserLogin and browserAccounts in your local settings. Set SERVERBYTE_ADMIN_PASSWORD in the server environment, then restart and sign in locally as admin.';
        hint.scrollIntoView({block:'center'});
        return;
      }
      mount();
      if (!panel) return;
      loading = true;
      form.hidden = true;
      list.hidden = true;
      panel.hidden = false;
      panel.scrollIntoView({ block: "start" });
      status.textContent = "Loading accounts…";
      try {
        const result = await request();
        if (allowed) {
          render(result);
          list.hidden = false;
          form.hidden = false;
          status.textContent = "";
        }
      } catch (error) {
        status.textContent = error.message;
      } finally {
        loading = false;
      }
    },
  };
})();
