(() => {
  'use strict'

  const panel = document.getElementById('manage-docker')
  if (!panel) return

  const content = document.createElement('div')
  const summary = document.createElement('p')
  const status = document.createElement('p')
  status.setAttribute('role', 'status')
  const heading = document.createElement('h3')
  heading.textContent = 'Managed Docker'
  panel.append(heading, summary, status, content)
  const cards = new Map()
  let enabled = false
  let pending = false
  let generation = 0

  const allowedStates = {
    start: ['created', 'exited'],
    stop: ['running', 'restarting'],
    restart: ['running'],
    limits: ['created', 'exited', 'running'],
  }
  const actionLabels = {start: 'Start', stop: 'Stop', restart: 'Restart', limits: 'Apply limits'}
  const imageLabels = {
    current: 'Local tag matches',
    changed: 'Local tag points to a different image',
    'not-applicable': 'Pinned image',
    unavailable: 'Local tag unavailable',
  }

  function element(tag, text, attributes = {}) {
    const node = document.createElement(tag)
    if (text) node.textContent = text
    Object.assign(node, attributes)
    return node
  }

  function button(label, action) {
    const node = element('button', label, {type: 'button'})
    node.addEventListener('click', action)
    return node
  }

  async function send(body, showResult = () => {}) {
    if (!enabled || pending) return
    pending = true
    const requestGeneration = generation
    status.textContent = body.action === 'logs' ? 'Reading logs…' : 'Submitting Docker action…'
    try {
      const result = await window.manageAction('docker', body)
      if (!enabled || generation !== requestGeneration) return
      if (result?.error) throw new Error(result.error)
      if (body.action === 'logs' && !Array.isArray(result?.lines)) {
        throw new Error('Container logs are unavailable.')
      }
      status.textContent = result?.message || ''
      showResult(result)
    } catch (error) {
      if (enabled && generation === requestGeneration) status.textContent = error.message
    } finally {
      pending = false
    }
  }

  function makeCard(name) {
    const node = element('article')
    const title = element('h4', name)
    const readings = element('p')
    const controls = element('div')
    node.append(title, readings, controls)
    content.append(node)
    return {node, readings, controls, signature: '', buttons: []}
  }

  function field(form, label, attrs) {
    const input = element('input', '', attrs)
    const wrapper = element('label', label)
    wrapper.append(input)
    form.append(wrapper)
    return input
  }

  function request(name, action, values) {
    if (window.confirm(`${actionLabels[action]} for Docker container ${name}?`)) {
      send({name, action, ...values, confirm: true})
    }
  }

  function addControls(card, row) {
    const signature = JSON.stringify([row.actions, row.logs])
    if (card.signature === signature) return
    card.signature = signature
    card.controls.replaceChildren()
    card.buttons = []
    const buttons = element('div', '', {className: 'tools'})
    card.controls.append(buttons)
    for (const action of row.actions) {
      if (action === 'limits' || !Object.hasOwn(allowedStates, action)) continue
      const control = button(actionLabels[action], () => request(row.name, action))
      card.buttons.push([control, action])
      buttons.append(control)
    }
    if (row.actions.includes('limits')) {
      const form = element('form', '', {className: 'admin-tools-form'})
      const cpus = field(form, 'CPUs', {type: 'number', min: '.10', max: '64', step: '.01', required: true})
      const memory = field(form, 'RAM (MiB)', {type: 'number', min: '16', max: '262144', required: true})
      const update = element('button', actionLabels.limits, {type: 'submit'})
      form.append(update)
      form.addEventListener('submit', event => {
        event.preventDefault()
        request(row.name, 'limits', {cpus: cpus.valueAsNumber, memoryMiB: memory.valueAsNumber})
      })
      card.buttons.push([update, 'limits'])
      card.controls.append(form)
    }
    if (row.logs) {
      const details = element('details')
      const form = element('form', '', {className: 'admin-tools-form'})
      const query = field(form, 'Filter recent logs', {type: 'search', maxLength: 120})
      const output = element('pre')
      output.hidden = true
      output.style.whiteSpace = 'pre-wrap'
      output.style.overflowWrap = 'anywhere'
      output.setAttribute('aria-live', 'polite')
      form.append(element('button', 'Search logs', {type: 'submit'}))
      form.addEventListener('submit', event => {
        event.preventDefault()
        output.hidden = true
        output.textContent = ''
        send({name: row.name, action: 'logs', query: query.value}, result => {
          output.textContent = result.lines.join('\n').trim() || 'No matching log lines.'
          output.hidden = false
        })
      })
      details.addEventListener('toggle', () => {
        if (!details.open) {
          output.hidden = true
          output.textContent = ''
        }
      })
      details.append(element('summary', 'Recent redacted logs'), form, output)
      card.controls.append(details)
    }
  }

  window.renderDocker4 = data => {
    enabled = Boolean(data)
    panel.hidden = !enabled
    if (!enabled) {
      generation += 1
      cards.clear()
      content.replaceChildren()
      summary.textContent = ''
      status.textContent = ''
      return
    }
    summary.textContent = data.warmingUp ? 'Waiting for Docker startup.'
      : !data.containers.length ? 'No containers are allowlisted in home.json.'
      : data.refreshing ? 'Refreshing container observations…' : ''
    const names = new Set(data.containers.map(row => row.name))
    for (const [name, card] of cards) {
      if (names.has(name)) continue
      card.node.remove()
      cards.delete(name)
    }
    for (const row of data.containers) {
      if (!cards.has(row.name)) cards.set(row.name, makeCard(row.name))
      const card = cards.get(row.name)
      const parts = [row.state[0].toUpperCase() + row.state.slice(1)]
      if (row.health) parts.push(row.health === 'none' ? 'No Docker healthcheck' : 'Health ' + row.health)
      if (row.restartCount != null) parts.push(`${row.restartCount} restarts`)
      if (row.restartLoop) parts.push('Possible restart loop')
      if (row.imageUpdate) parts.push(imageLabels[row.imageUpdate])
      if (row.memoryMiB !== undefined) {
        parts.push(row.cpus == null ? 'CPU unlimited' : `${row.cpus} CPUs`)
        parts.push(row.memoryMiB == null ? 'RAM unlimited' : `${row.memoryMiB} MiB RAM`)
      }
      if (row.recoveryConflict) parts.push('Actions controlled by service recovery')
      else if (!row.actions.length) parts.push('Observe only')
      card.readings.textContent = parts.join(' · ')
      addControls(card, row)
      for (const [control, action] of card.buttons) {
        control.disabled = data.warmingUp || !allowedStates[action].includes(row.state)
      }
    }
  }
})()
