(() => {
  'use strict'
  const section = document.getElementById('admin-tools')
  if (!section) return

  function element(tag, text, attributes = {}) {
    const node = document.createElement(tag)
    if (text) node.textContent = text
    for (const [key, value] of Object.entries(attributes)) node[key] = value
    return node
  }

  const details = element('details')
  const title = element('summary', 'Server settings and backups')
  const status = element('p')
  status.setAttribute('role', 'status')
  const content = element('div', '', {className: 'admin-tools-content'})
  const reload = button('Reload saved settings', load)
  details.append(title, status, content, reload)
  section.append(details)

  let enabled = false
  let busy = false
  let state = null
  let request = null

  window.serverByteAdminTools = {
    setEnabled(value) {
      if (enabled === value) return
      enabled = value
      section.hidden = !enabled
      if (!enabled) {
        request?.abort()
        details.open = false
        state = null
        content.replaceChildren()
        status.textContent = ''
      }
    },
  }

  details.addEventListener('toggle', () => {
    if (enabled && details.open && !state) load()
  })

  function button(label, action) {
    const node = element('button', label, {type: 'button'})
    node.addEventListener('click', action)
    return node
  }

  async function fetchState(change) {
    if (!enabled || busy) return
    busy = true
    request = new AbortController()
    section.setAttribute('aria-busy', 'true')
    status.textContent = change ? 'Saving…' : 'Loading…'
    try {
      const options = change ? {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({...change, revision: state.revision, confirm: true}),
      } : {}
      const response = await fetch('/api/admin-tools', {...options, signal: request.signal, cache: 'no-store'})
      const next = await response.json().catch(() => null)
      if (!response.ok || !next?.revision) {
        throw new Error(next?.error || next?.message || 'Could not open local administration settings.')
      }
      if (!enabled) return
      state = next
      status.textContent = change ? 'Saved.' : ''
      render()
    } catch (error) {
      if (error.name !== 'AbortError' && enabled) status.textContent = error.message
    } finally {
      busy = false
      request = null
      section.removeAttribute('aria-busy')
    }
  }

  function load() {
    fetchState()
  }

  function change(payload, confirmation) {
    if (!busy && state && window.confirm(confirmation)) fetchState(payload)
  }

  function field(form, name, label, attributes) {
    const input = element(attributes.options ? 'select' : 'input', '', {name})
    for (const option of attributes.options || []) input.add(new Option(option[1], option[0]))
    for (const [key, value] of Object.entries(attributes)) {
      if (key !== 'options') input[key] = value
    }
    const wrapper = element('label', label)
    wrapper.append(input)
    form.append(wrapper)
    return input
  }

  function submit(form, label, callback) {
    form.append(element('button', label, {type: 'submit'}))
    form.addEventListener('submit', event => {
      event.preventDefault()
      callback(new FormData(form))
    })
  }

  function editor(group, name, row) {
    const peer = group === 'peer'
    const add = name === null
    const canReplace = peer || add || row.canReplace
    const canLink = !peer && (add || row.canLink)
    const canMaintain = !peer && (add || row.canMaintain)
    const form = element('form', '', {className: 'admin-tools-form'})
    const panel = element('details')
    const label = add ? 'Add ' + group : name + (peer ? ' · port ' + row : ' · ' + row.kind)
    panel.append(element('summary', label), form)
    field(form, 'name', 'Name', {value: name || '', required: true, maxLength: 40, readOnly: !canReplace})
    if (!peer && add) {
      field(form, 'kind', 'Check type', {options: [['tcp', 'TCP'], ['http', 'HTTP'], ['minecraft', 'Minecraft TCP']]})
    }
    const port = peer ? row : row?.port
    if (canReplace || port != null) {
      field(form, 'port', peer ? 'Forwarded loopback port' : 'Local port', {
        type: 'number', min: peer && (!port || port >= 1024) ? 1024 : 1, max: 65535,
        value: port ?? '', required: true, readOnly: !canReplace,
      })
    }
    if (canLink) {
      field(form, 'launchUrl', 'Launch URL', {
        type: 'url', placeholder: 'https://service.example', maxLength: 256, value: row?.launchUrl || '',
      })
    }
    if (canMaintain) {
      field(form, 'maintenance', 'Maintenance (server time)', {
        placeholder: 'HH:MM-HH:MM', maxLength: 11, value: row?.maintenance || '',
      })
      const weekdays = element('fieldset', '', {className: 'weekdays'})
      weekdays.append(element('legend', 'Start days · leave empty for every day'))
      ;['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].forEach((day,i)=>{
        const label=element('label',day)
        label.prepend(element('input','',{type:'checkbox',name:'weekday',value:String(i),
          checked:row?.maintenanceDays?.includes(i) || false}))
        weekdays.append(label)
      })
      form.append(weekdays)
    } else if (!peer && row?.maintenance) {
      form.append(element('p', 'Daily maintenance ' + row.maintenance + ' is managed in the local settings file.'))
    }
    if (canReplace || canLink || canMaintain) {
      submit(form, 'Save ' + group, data => {
        const changeBody = {action: 'save-' + group, previous: name, name: data.get('name')}
        if (data.has('port')) changeBody.port = Number(data.get('port'))
        if (data.has('kind')) changeBody.kind = data.get('kind')
        if (canLink) changeBody.launchUrl = data.get('launchUrl')
        if (canMaintain) changeBody.maintenance = data.get('maintenance')
        if (canMaintain) changeBody.maintenanceDays = data.getAll('weekday').map(Number)
        change(changeBody, 'Save this ' + group + ' setting? Reopen ServerByte to apply it.')
      })
    }
    if (!add && canReplace) {
      form.append(button('Remove ' + group, () =>
        change({action: 'remove-' + group, name}, 'Remove ' + name + ' from saved settings?')))
    }
    return panel
  }

  function render() {
    const services = element('div')
    services.append(element('h3', 'Service checks'))
    for (const [name, row] of Object.entries(state.services)) services.append(editor('service', name, row))
    services.append(editor('service', null, null))

    const peers = element('div')
    peers.append(element('h3', 'Peer servers'),
      element('p', 'Use a trusted ServerByte summary on an existing loopback port forward.'),
      ...Object.entries(state.peers).map(([name, port]) => editor('peer', name, port)),
      editor('peer', null, null))

    const host = element('div')
    host.append(element('h3', 'Drive health'),
      button(state.driveHealth ? 'Disable drive health checks' : 'Enable drive health checks', () =>
        change({action: 'set-drive-health', enabled: !state.driveHealth},
          'Change drive health monitoring? Reopen ServerByte to apply it.')))

    const backups = element('div')
    backups.append(element('h3', 'Backups'),
      element('p', 'Backups are stored privately on this server. Settings backups cover the controls in this panel.'),
      button('Back up saved settings', () => change({action: 'backup-settings'}, 'Create a settings backup on this server?')),
      button('Snapshot monitor history', () => change({action: 'backup-monitor'}, 'Create a monitor snapshot on this server?')))
    const list = element('ul')
    for (const backup of state.backups) {
      const settings = backup.kind === 'settings'
      const pending = state.pendingRestore === backup.id
      const stamp = new Date(backup.updated / 1e6)
      const label = (settings ? 'Settings' : 'Monitor history') + ' · ' + stamp.toLocaleString()
      const row = element('li')
      row.append(element('span', label),
        button(pending ? 'Cancel restore' : 'Restore', () => {
          if (pending) {
            change({action: 'cancel-restore'}, 'Cancel the scheduled monitor restore?')
          } else {
            change({action: 'restore-' + backup.kind, id: backup.id},
              settings ? 'Merge editable settings from this backup? Current services absent from the backup stay configured. A safety backup will be saved first.'
                : 'Restore monitor history and display settings the next time ServerByte starts? A safety snapshot will be saved first.')
          }
        }))
      if (!pending) {
        row.append(button('Delete backup', () => change(
          {action: 'delete-backup', kind: backup.kind, id: backup.id}, 'Permanently delete this backup?')))
      }
      list.append(row)
    }
    if (list.childElementCount) backups.append(list)
    if (state.pendingRestore) backups.append(element('p', 'Reopen ServerByte to apply the queued monitor restore.'))
    if (state.restoreStatus === 'applied') backups.append(element('p', 'The last monitor restore was applied.'))
    if (state.restoreStatus === 'failed') backups.append(element('p', 'The last monitor restore failed. The original data is still in use.'))

    const notice = state.configPending ? 'Reopen ServerByte to apply saved settings.'
      : 'Settings changes take effect after you reopen ServerByte.'
    content.replaceChildren(element('p', notice), services, peers, host, backups)
  }
})()
