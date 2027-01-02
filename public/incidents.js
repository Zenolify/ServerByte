(() => {
  const sourceNames = {home: 'Host and services', worker: 'Background worker', security: 'Browser access'}
  const severityNames = {critical: 'Critical', warning: 'Warning', recovery: 'Recovery', info: 'Info'}
  const pageSize = 15
  let panel

  function el(tag, text, attrs = {}) {
    const node = document.createElement(tag)
    if (text !== undefined) node.textContent = text
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value)
    return node
  }

  function field(parent, label, control) {
    const wrapper = el('label', label)
    wrapper.append(control)
    parent.append(wrapper)
    return control
  }

  function select(id, label, options) {
    const control = el('select', undefined, {id})
    control.append(el('option', label, {value: ''}))
    for (const [value, title] of Object.entries(options)) control.append(el('option', title, {value}))
    return control
  }

  function duration(seconds) {
    if (seconds == null) return '—'
    const days = Math.floor(seconds / 86400)
    const hours = Math.floor(seconds / 3600) % 24
    const minutes = Math.floor(seconds / 60) % 60
    if (days) return days + 'd ' + hours + 'h'
    if (hours) return hours + 'h ' + minutes + 'm'
    if (minutes) return minutes + 'm ' + Math.floor(seconds % 60) + 's'
    return Number(seconds.toFixed(1)) + 's'
  }

  function create(root) {
    const article = el('article', undefined, {'aria-labelledby': 'incident-title'})
    article.append(el('h2', 'Incident timeline', {id: 'incident-title'}))
    const stats = el('dl', undefined, {class: 'incident-stats'})
    const statsValues = ['Open', 'Resolved', 'Median time to resolve'].map(label => {
      const group = el('div')
      const value = el('dd', '—')
      group.append(el('dt', label), value)
      stats.append(group)
      return value
    })
    const limits = el('p')
    const filters = el('div', undefined, {class: 'incident-filters'})
    const search = field(filters, 'Search', el('input', undefined, {
      id: 'incident-search', type: 'search', maxlength: '120', autocomplete: 'off'
    }))
    const severity = field(filters, 'Severity', select('incident-severity', 'All severities', severityNames))
    const source = field(filters, 'Source', select('incident-source', 'All sources', sourceNames))
    const count = el('p', '', {role: 'status'})
    const list = el('ol', undefined, {id: 'incident-list'})
    const more = el('button', 'Show more events', {type: 'button'})
    const feedback = el('p', '', {role: 'status', id: 'incident-feedback'})
    article.append(stats, limits, filters, count, feedback, list, more)
    root.replaceChildren(article)
    const view = {
      statsValues, limits, search, severity, source, count, list, more, feedback,
      visible: pageSize, annotations: new Map(), drafts: new Map(), rows: new Map(),
      pending: new Set(), events: []
    }
    filters.addEventListener('input', () => {
      view.visible = pageSize
      updateList(view)
    })
    more.addEventListener('click', () => {
      const firstNew = view.visible
      view.visible += pageSize
      updateList(view)
      view.list.children[firstNew]?.querySelector('h3')?.focus()
    })
    return view
  }

  function makeRow(view, event) {
    const item = el('li', undefined, {'data-incident-id': event.id})
    const pill = el('span', severityNames[event.severity], {class: 'incident-severity', 'data-severity': event.severity})
    const stamp = new Date(event.time)
    const time = el('time', stamp.toLocaleString(), {datetime: stamp.toISOString()})
    const context = el('span', sourceNames[event.source])
    const meta = el('div', undefined, {class: 'incident-meta'})
    meta.append(pill, time, context)
    const name = event.name + ' · ' + event.title
    item.append(meta, el('h3', name, {tabindex: '-1'}))
    if (event.detail) item.append(el('p', event.detail))
    const lifecycle = el('p', undefined, {class: 'incident-lifecycle'})
    const acknowledge = el('button', 'Acknowledge', {
      type: 'button', 'data-incident-action': 'acknowledge', 'aria-label': 'Acknowledge ' + name
    })
    const acknowledged = el('span', 'Acknowledged', {class: 'incident-acknowledged'})
    const controls = el('div', undefined, {class: 'incident-controls'})
    controls.append(acknowledge, acknowledged)
    const editor = el('details', undefined, {class: 'incident-editor'})
    const summary = el('summary', 'Note')
    const note = el('textarea', undefined, {class: 'incident-note', rows: '3', maxlength: '500'})
    const save = el('button', 'Save note', {type: 'button', 'data-incident-action': 'save-note'})
    editor.append(summary)
    const savedNote = el('p', undefined, {class: 'incident-saved-note'})
    editor.append(savedNote)
    field(editor, 'Note for ' + name, note)
    editor.append(save)
    item.append(lifecycle, controls, editor)
    const row = {item, lifecycle, acknowledge, acknowledged, note, save, summary, savedNote, event}
    note.addEventListener('input', () => {
      const revision = view.drafts.get(event.id)?.revision ?? row.event.revision
      view.drafts.set(event.id, {text: note.value, revision})
    })
    acknowledge.addEventListener('click', () => mutate(view, row, 'acknowledge'))
    save.addEventListener('click', () => mutate(view, row, 'save-note'))
    return row
  }

  function setText(node, content) {
    if (node.textContent !== content) node.textContent = content
  }

  function updateRow(view, row, event) {
    row.event = event
    const incident = event.incident
    const related = event.relatedServices || []
    let status = ''
    if (incident) {
      const label = incident.kind.charAt(0).toUpperCase() + incident.kind.slice(1)
      const openedAt = new Date(incident.startedAt).toLocaleString()
      const outcome = {open: 'Open', resolved: 'Resolved in ' + duration(incident.seconds), unknown: 'Outcome unavailable'}
      status = label + ' opened ' + openedAt + ' · ' + outcome[incident.status]
    }
    if (related.length) status += ' · Nearby outage on a linked service: ' + related.join(', ')
    row.lifecycle.hidden = !status
    setText(row.lifecycle, status)
    const pending = view.pending.has(event.id)
    // Keep an acknowledged button in place so keyboard focus stays on the action.
    row.acknowledge.setAttribute('aria-disabled', String(pending || Boolean(event.acknowledgedAt)))
    row.acknowledge.setAttribute('aria-label', (event.acknowledgedAt ? 'Acknowledged ' : 'Acknowledge ') + event.name + ' · ' + event.title)
    setText(row.acknowledge, event.acknowledgedAt ? 'Acknowledged' : 'Acknowledge')
    row.acknowledged.hidden = !event.acknowledgedAt
    if (event.acknowledgedAt) setText(row.acknowledged, new Date(event.acknowledgedAt).toLocaleString())
    setText(row.summary, event.note ? 'View or edit note' : 'Add note')
    row.savedNote.hidden = !event.note
    setText(row.savedNote, event.note)
    const value = view.drafts.get(event.id)?.text ?? event.note
    if (row.note.value !== value) row.note.value = value
    row.note.readOnly = pending
    row.save.setAttribute('aria-disabled', String(pending))
  }

  function updateList(view) {
    const query = view.search.value.trim().toLocaleLowerCase()
    const matched = view.events.map(event => {
      const local = view.annotations.get(event.id)
      return local && local.revision > event.revision ? {...event, ...local} : event
    }).filter(event =>
      (!view.severity.value || view.severity.value === event.severity) &&
      (!view.source.value || view.source.value === event.source) &&
      (!query || [event.name, event.title, event.detail, event.note, ...(event.relatedServices || [])]
        .join(' ').toLocaleLowerCase().includes(query))
    )
    const shown = matched.slice(0, view.visible)
    const ids = new Set(shown.map(event => event.id))
    for (const [id, row] of view.rows) {
      if (ids.has(id)) continue
      row.item.remove()
      view.rows.delete(id)
    }
    let next = view.list.firstElementChild
    for (const event of shown) {
      let row = view.rows.get(event.id)
      if (!row) {
        row = makeRow(view, event)
        view.rows.set(event.id, row)
      }
      updateRow(view, row, event)
      if (row.item === next) next = next.nextElementSibling
      else view.list.insertBefore(row.item, next)
    }
    view.more.hidden = matched.length <= view.visible
    const message = matched.length ? 'Showing ' + shown.length + ' of ' + matched.length + ' events'
      : view.events.length ? 'No events match these filters.' : 'No recent events.'
    setText(view.count, message)
  }

  async function mutate(view, row, action) {
    const {id, acknowledgedAt, revision} = row.event
    if (view.pending.has(id) || action === 'acknowledge' && acknowledgedAt) return
    const draft = view.drafts.get(id)
    const body = {id, action, revision}
    if (action === 'save-note') {
      body.note = row.note.value
      body.revision = draft?.revision ?? revision
    }
    view.pending.add(id)
    updateRow(view, row, row.event)
    setText(view.feedback, 'Saving…')
    try {
      const result = await api('incidents', body)
      if (panel !== view) return
      view.annotations.set(id, result)
      if (action === 'save-note') view.drafts.delete(id)
      if (action === 'acknowledge' && draft && draft.revision === revision) draft.revision = result.revision
      setText(view.feedback, action === 'acknowledge' ? 'Event acknowledged.' : 'Note saved.')
    } catch (error) {
      if (panel !== view) return
      // Keep the draft on conflict. A second explicit save can use the refreshed revision.
      if (action === 'save-note' && draft && row.event.revision !== body.revision) draft.revision = row.event.revision
      setText(view.feedback, error.message)
    } finally {
      view.pending.delete(id)
      if (panel === view) updateList(view)
    }
  }

  // The timeline can be large. Read it on demand and reuse the Monitor
  // refresh cycle only while this section is on screen.
  const host = document.getElementById('incident-timeline')
  let visible=false, enabled=false, request, refreshed=-Infinity, scope
  async function load(){
    if(!enabled || !visible || document.hidden || request || performance.now()-refreshed < 30000)return
    const controller = request = new AbortController()
    try {
      const timeline=await api('incidents',null,controller.signal)
      if(controller===request)display({incidentTimeline:timeline})
    } catch {
      if(controller===request)display({incidentTimeline:{unavailable:true}})
    } finally {
      if(controller===request){refreshed=performance.now(); request=null}
    }
  }
  new IntersectionObserver(([entry])=>{visible=entry.isIntersecting;load()}).observe(host)
  window.renderIncidents = state => {
    if(!state || scope!==state.layoutScope){
      request?.abort()
      request=null
      refreshed=-Infinity
      display(null)
    }
    scope=state?.layoutScope
    enabled=!!state
    if(enabled){
      host.hidden=false
      panel ??= create(host)
      load()
    }
  }
  function display(state) {
    const root = document.getElementById('incident-timeline')
    if (!root) return
    const timeline = state?.incidentTimeline
    if (!timeline) {
      if (panel) root.replaceChildren()
      panel = undefined
      root.hidden = true
      return
    }
    root.hidden = false
    panel ??= create(root)
    const view = panel
    if (timeline.unavailable) {
      setText(view.limits, 'Incident history is unavailable.')
      return
    }
    setText(view.limits, 'Up to ' + timeline.limit + ' recent events from ' + timeline.retentionDays + ' days. Resolution statistics use events in this timeline.')
    const data = [String(timeline.stats.open), String(timeline.stats.resolved), duration(timeline.stats.medianResolutionSeconds)]
    view.statsValues.forEach((node, index) => setText(node, data[index]))
    const latest = new Map(timeline.events.map(event => [event.id, event.revision]))
    for (const id of view.drafts.keys()) if (!latest.has(id) && !view.pending.has(id)) view.drafts.delete(id)
    for (const [id, annotation] of view.annotations) {
      if (!latest.has(id) || latest.get(id) >= annotation.revision) view.annotations.delete(id)
    }
    view.events = timeline.events
    updateList(view)
  }
})()
