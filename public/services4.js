(() => {
  let current;
  let signature;
  let pending = false;
  let feedback = '';

  function element(tag, value) {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    return node;
  }

  function when(seconds) {
    return new Date(seconds * 1000).toLocaleString();
  }

  function render(force = false) {
    const root = document.getElementById('manage-services');
    if (!root) return;
    const next = JSON.stringify(current);
    if (!force && next === signature) return;
    signature = next;
    root.hidden = !current;
    root.replaceChildren();
    if (!current) {
      feedback = '';
      return;
    }
    if (!current.services.length) {
      root.append(element('p', 'Add a managed Windows service in the local configuration to enable service controls.'));
      return;
    }
    if (!current.available) {
      root.append(element('p', 'Service controls are available on the Windows host.'));
    }

    const notice = element('p', feedback);
    notice.setAttribute('role', 'status');
    root.append(notice);
    for (const service of current.services) {
      const group = element('div');
      const label = service.label === service.name ? service.name : service.label + ' (' + service.name + ')';
      group.append(element('h4', label));
      const summary = [service.status];
      if (service.dependsOn.length) summary.push('Depends on ' + service.dependsOn.join(', '));
      if (service.nextRestart) summary.push('Next scheduled restart ' + when(service.nextRestart));
      if (service.recovery) {
        summary.push('Recovery attempts ' + service.attempts + ' of ' + service.recovery.maxAttempts);
        if (service.cooldownUntil > Date.now() / 1000)
          summary.push('Cooldown until ' + when(service.cooldownUntil));
      }
      group.append(element('p', summary.join(' · ')));
      for (const action of ['start', 'stop', 'restart']) {
        const verb = action[0].toUpperCase() + action.slice(1);
        const button = element('button', verb);
        button.type = 'button';
        button.setAttribute('aria-label', verb + ' ' + label);
        const stable = service.status === 'running' || service.status === 'stopped';
        button.disabled = pending || !current.available || !stable
          || (action === 'stop' && service.status === 'stopped')
          || (action === 'start' && service.status === 'running');
        button.addEventListener('click', async () => {
          const impact = action === 'restart' ? ' Running dependent services may also restart.' : '';
          if (!window.confirm(verb + ' ' + label + '?' + impact)) return;
          pending = true;
          feedback = verb + ' requested for ' + label + '.';
          render(true);
          try {
            const result = await window.manageAction('services', {name: service.name, action, confirm: true});
            feedback = result?.message || 'Check the service status and action history for the result.';
          } catch (error) {
            feedback = error.message || 'Could not complete the Windows service action.';
          } finally {
            pending = false;
            render(true);
          }
        });
        group.append(button);
      }
      root.append(group);
    }
    if (current.history.length) {
      root.append(element('h4', 'Windows service action history'));
      const list = element('ol');
      for (const entry of current.history) {
        list.append(element('li', [
          when(entry.t), entry.name, entry.source + ' ' + entry.action, entry.outcome, entry.detail,
        ].filter(Boolean).join(' · ')));
      }
      root.append(list);
    }
  }

  window.renderServices4 = data => {
    current = data;
    render();
  };
})();
