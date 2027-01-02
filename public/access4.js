"use strict";

(() => {
  const categories = {
    services: "Windows services",
    docker: "Docker containers",
    maintenance: "Maintenance",
    domains: "Domains",
  };
  const auditLabels = {
    "management-suspended": "Suspended named-admin management",
    "management-resumed": "Resumed named-admin management",
    "permissions-updated": "Updated management permissions",
    "session-revoked": "Revoked browser session",
    "push-subscription-revoked": "Revoked push subscription",
  };

  function element(tag, text = "") {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function button(label, body, description) {
    const control = element("button", label);
    control.type = "button";
    if (description) control.setAttribute("aria-label", description);
    control.onclick = () => window.manageAction("security", body);
    return control;
  }

  function group(panel, title, entries, empty) {
    panel.append(element("h3", title));
    if (!entries.length) {
      panel.append(element("p", empty));
      return;
    }
    const list = element("ul");
    for (const entry of entries) {
      const row = element("li");
      row.append(...entry);
      list.append(row);
    }
    panel.append(list);
  }

  function date(unix) {
    return new Date(unix * 1000).toLocaleString();
  }

  function permissionForm(account, available) {
    const form = element("form");
    const fields = element("fieldset");
    fields.append(element("legend", account.account));
    for (const category of available) {
      const label = element("label");
      const input = element("input");
      input.type = "checkbox";
      input.name = "category";
      input.value = category;
      input.checked = account.categories.includes(category);
      label.append(input, document.createTextNode(" " + categories[category] + " "));
      fields.append(label);
    }
    const save = element("button", "Save permissions");
    save.type = "submit";
    form.onsubmit = event => {
      event.preventDefault();
      window.manageAction("security", {
        action: "set-permissions",
        account: account.account,
        categories: new FormData(form).getAll("category"),
      });
    };
    fields.append(save);
    form.append(fields);
    return form;
  }

  window.renderAccess4 = data => {
    const panel = document.getElementById("manage-access");
    if (!panel) return;
    panel.replaceChildren();
    if (!data) {
      panel.hidden = true;
      return;
    }

    panel.hidden = false;
    panel.append(
      element("h2", "Access and devices"),
      element("p", data.suspended
        ? "Management actions are restricted to the local bootstrap administrator."
        : "Suspending named-admin management signs out named administrators and restricts management actions to the local bootstrap administrator."),
      button(data.suspended ? "Resume named-admin management" : "Suspend named-admin management",
        { action: data.suspended ? "resume" : "suspend" }),
    );

    const sessions = data.sessions.map(session => {
      const label = session.browser + " · " + session.account + " · " + session.scope + " · " + date(session.started);
      const row = [element("span", label + (session.current ? " · This session" : " "))];
      if (!session.current) {
        row.push(button("Revoke", { action: "revoke-session", id: session.id }, "Revoke session for " + label));
      }
      return row;
    });
    group(panel, "Browser sessions", sessions, data.sessionsEnabled ? "No active sessions." : "Browser sign-in is disabled.");

    const subscriptions = data.subscriptions.map(subscription => {
      const label = subscription.subscribed ? "Subscribed " + date(subscription.subscribed) : "Existing subscription";
      const reference = subscription.id.slice(-6);
      return [element("span", label + " · " + reference + " "),
        button("Revoke", { action: "revoke-subscription", id: subscription.id },
          "Revoke push subscription " + reference)];
    });
    group(panel, "Push subscriptions", subscriptions, "No push subscriptions.");
    panel.append(element("h3", "Named administrator permissions"));
    if (!data.accounts.length) panel.append(element("p", "No named administrators."));
    for (const account of data.accounts) panel.append(permissionForm(account, data.categories));

    const events = data.events.map(event => [
      element("span", date(event.at) + " · " + auditLabels[event.event] + (event.account ? " · " + event.account : "")),
    ]);
    group(panel, "Access history", events, "No management access events.");
  };
})();
