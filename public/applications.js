(() => {
  const root = document.getElementById('applications')
  if (!root) return

  const names = {jellyfin: 'Jellyfin', immich: 'Immich', minecraft: 'Minecraft', docker: 'Docker'}
  const statusLabels = {
    ready: 'Online', unreachable: 'Failed', maintenance: 'Maintenance',
    warming_up: 'Warming up', unknown: 'Waiting for a fresh check',
  }
  const number = new Intl.NumberFormat()
  const clock = new Intl.DateTimeFormat(undefined, {hour: 'numeric', minute: '2-digit'})
  const eventTime = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'})
  const chartWindow = 3600
  const traceLimit = 360
  const refreshMs = 60_000
  let latest, selectedKind, serviceName, containerName
  let activeKey, request, lastRequest, history, historyError
  let traces = new Map()
  let graphSignature, graphVisible

  const chartDefinitions = {
    jellyfin: ['Active streams', 'streams', value => number.format(value)],
    immich: ['Library storage', 'storageBytes', value => bytes(value)],
    minecraft: ['Players online', 'playersOnline', value => number.format(value)],
  }

  root.innerHTML = '<article><h2>Applications</h2><nav class="application-nav" aria-label="Application pages">' +
    '<button type="button" data-application="" aria-pressed="true" aria-controls="application-page">Overview</button>' +
    Object.entries(names).map(([kind, name]) =>
      '<button type="button" data-application="' + kind + '" aria-pressed="false" aria-controls="application-page">' +
      name + '</button>').join('') +
    '</nav><section id="application-page" hidden aria-labelledby="application-title">' +
    '<div class="application-heading"><h3 id="application-title"></h3><div class="application-selectors"></div></div>' +
    '<div class="application-snapshot"></div><div class="application-graphs" aria-label="Application performance"></div>' +
    '<div class="application-history"></div></section></article>'
  const page = root.querySelector('#application-page')
  const heading = root.querySelector('#application-title')
  const selectors = root.querySelector('.application-selectors')
  const snapshot = root.querySelector('.application-snapshot')
  const graphs = root.querySelector('.application-graphs')
  const historyNode = root.querySelector('.application-history')
  const buttons = root.querySelectorAll('[data-application]')
  const htmlByNode = new WeakMap()
  const observer = new IntersectionObserver(entries => {
    graphVisible = entries[0].isIntersecting
    drawGraphs()
  })
  observer.observe(graphs)

  function write(node, html) {
    if (htmlByNode.get(node) !== html) {
      node.innerHTML = html
      htmlByNode.set(node, html)
    }
  }

  function metric(label, value) {
    return '<div><dt>' + esc(label) + '</dt><dd>' + esc(value ?? 'Unavailable') + '</dd></div>'
  }

  function facts(items) {
    return '<dl class="application-facts">' + items.map(([label, value]) => metric(label, value)).join('') + '</dl>'
  }

  function choose(label, field, values, selected) {
    const id = 'application-choice-' + field
    write(selectors, '<label for="' + id + '">' + label + '</label><select id="' + id +
      '" data-application-choice="' + field + '">' +
      values.map(value => '<option value="' + esc(value) + '">' + esc(value) + '</option>').join('') +
      '</select>')
    selectors.querySelector('select').value = selected
  }

  function findService() {
    return Object.entries(latest.services || {}).filter(([, item]) => item.kind === selectedKind)
      .map(([name]) => name).sort((a, b) => a.localeCompare(b))
  }

  function shortcut(item, label) {
    return launchLink(item?.launchUrl, latest.readOnly, label)
  }

  function serviceSummary(item) {
    const intelligence = latest.intelligence?.services?.services?.[serviceName]
    const current = intelligence?.readiness?.state ?? intelligence?.status ??
      (item.maintenance ? 'maintenance' : item.ok === true ? 'ready' : item.ok === false ? 'unreachable' : 'unknown')
    const activity = current === 'ready' ? (item.activity || {}) : {}
    const measure = (key, format = value => number.format(value)) =>
      Number.isFinite(activity[key]) ? format(activity[key]) : null
    const availability = intelligence?.reliability?.availabilityPercent
    const available = Number.isFinite(availability) ? pct(availability) : null
    const latency = intelligence ? intelligence.latency?.currentMs : current === 'ready' ? item.ms : null
    const backupName = item.immichBackupCheck
    const backup = latest.services[backupName]
    const observed = backup?.kind === 'kopia' && !backup.maintenance && latest.lastCheck &&
      Math.abs(Date.now()/1000 - latest.lastCheck) <= 90 && typeof backup.ok === 'boolean'
    const backupData = observed ? backup.activity : null
    const details = {
      jellyfin: [
        ['Active streams', measure('streams')], ['Transcoding streams', measure('transcoding')],
        ['Transcode bitrate', measure('bitrateBps', value => (value / 1e6).toFixed(1) + ' Mb/s')],
      ],
      immich: [
        ['Photos', measure('photos')], ['Videos', measure('videos')], ['Total assets', measure('assets')],
        ['New assets since previous reading', measure('newAssets')], ['Library storage', measure('storageBytes', bytes)],
        ['Backup check', observed ? backupName + ' · ' + backup.detail : null],
        ['Last successful snapshot', Number.isFinite(backupData?.lastBackup)
          ? eventTime.format(backupData.lastBackup * 1000) : null],
        ['Snapshot age', Number.isFinite(backupData?.backupAgeSeconds)
          ? age(backupData.backupAgeSeconds) : null],
        ['Active jobs', measure('activeJobs')], ['Failed jobs', measure('failedJobs')],
      ],
      minecraft: [
        ['Players online', measure('playersOnline')], ['Player capacity', measure('playersMax')],
        ['Version', activity.version || null],
      ],
    }
    const notes = {
      jellyfin: 'Playback metrics require an optional Jellyfin API key. Bitrate is available when active transcodes report it.',
      immich: 'Library metrics require an optional Immich API key. Job counts require a working jobs endpoint. Backup readings require a linked Kopia check.',
      minecraft: 'Player counts and version depend on the Java or Bedrock status response. A TCP check verifies reachability.',
    }
    const open = shortcut(item, 'Open ' + serviceName)
    return '<div class="application-heading"><p>' +
      tag(statusLabels[current] || statusLabels.unknown, current === 'ready' ? 'good' : current === 'unreachable' ? 'bad' : '') +
      ' <span>' + esc(current === 'unknown' ? '' : item.detail) + '</span></p>' + open + '</div>' +
      facts([['Check response', Number.isFinite(latency) ? latency + ' ms' : null],
        ['Observed availability · last hour', available], ...details[selectedKind]]) +
      '<p class="sub">' + notes[selectedKind] + '</p>'
  }

  function dockerSummary(rows) {
    const shortcuts = (history?.services || []).map(name => shortcut(latest.services?.[name], 'Open ' + name)).filter(Boolean)
    const content = latest.docker !== 'Connected' ? '<p>Container inventory is ' + esc((latest.docker || 'unavailable').toLowerCase()) + '.</p>' :
      !rows.length ? '<p>No containers reported.</p>' :
      '<div class="application-table"><table><caption>Container inventory</caption><thead><tr>' +
      ['Container', 'State', 'CPU', 'Memory', 'Network I/O'].map(label => '<th scope="col">' + label + '</th>').join('') +
      '</tr></thead><tbody>' + rows.map(([name, item]) => '<tr><th scope="row">' + esc(name) + '</th>' +
        [item.status || item.state, item.cpu, item.memory, item.network].map(value => '<td>' +
          esc(value ?? 'Unavailable') + '</td>').join('') + '</tr>').join('') + '</tbody></table></div>'
    return '<p>' + tag(latest.docker || 'Unavailable', latest.docker === 'Connected' ? 'good' : '') + '</p>' + content +
      '<p class="sub">Docker reports CPU, memory and cumulative network I/O for containers with usage readings.</p>' +
      (shortcuts.length ? '<div class="application-shortcuts">' + shortcuts.join('') + '</div>' : '')
  }

  function addPoint(label, at, value) {
    if (!Number.isInteger(at) || at <= 0) return
    if (!traces.has(label)) traces.set(label, [])
    const points = traces.get(label)
    const previous = points.at(-1)
    if (previous?.[0] === at) return
    if (previous?.[0] > at) points.length = 0
    points.push([at, Number.isFinite(value) && value >= 0 ? value : null])
    while (points.length > traceLimit || at - points[0][0] > chartWindow) points.shift()
  }

  function recordActivity(rows) {
    if (selectedKind === 'docker') {
      if (latest.docker !== 'Connected') return
      addPoint('running', latest.dockerInventoryAt, rows.filter(([, item]) => item.state === 'running').length)
      const cpu = rows.find(([name]) => name === containerName)?.[1].cpu
      const measured = typeof cpu === 'string' && /^\d+(?:\.\d+)?%$/.test(cpu)
      addPoint('cpu', latest.dockerInventoryAt, measured ? parseFloat(cpu) : null)
    } else {
      const service = latest.services[serviceName]
      const key = chartDefinitions[selectedKind][1]
      addPoint('activity', latest.lastCheck,
        service.ok === true && !service.maintenance ? service.activity?.[key] : null)
    }
  }

  function chart(title, points, start, end, maxGap, format, empty) {
    const samples = points.filter(([t]) => t >= start && t <= end)
    const measured = samples.filter(([, value]) => Number.isFinite(value))
    if (!measured.length) return '<section><h4>' + esc(title) + '</h4><p class="sub">' + esc(empty) + '</p></section>'
    const ceiling = Math.max(1, ...measured.map(([, value]) => value))
    let previous, path = '', dots = ''
    for (const [t, value] of samples) {
      if (!Number.isFinite(value)) {
        previous = undefined
        continue
      }
      const x = (4 + 352 * (t - start) / Math.max(1, end - start)).toFixed(1)
      const y = (78 - 72 * value / ceiling).toFixed(1)
      path += (previous !== undefined && t - previous <= maxGap ? 'L' : 'M') + x + ' ' + y + ' '
      dots += '<circle cx="' + x + '" cy="' + y + '" r="2"><title>' +
        esc(clock.format(t * 1000) + ' · ' + format(value)) + '</title></circle>'
      previous = t
    }
    const last = samples.at(-1)
    const latestValue = last[0] === measured.at(-1)[0] && end - last[0] <= maxGap ?
      '<span>' + esc(format(last[1])) + '</span>' : ''
    return '<section><div class="line"><h4>' + esc(title) + '</h4>' + latestValue +
      '</div><svg viewBox="0 0 360 84" role="img" aria-label="' + esc(title + ' over the last hour') +
      '"><path class="application-chart-grid" d="M4 6H356 M4 42H356 M4 78H356"/>' +
      '<path class="application-chart-line" d="' + path + '"/>' + dots + '</svg>' +
      '<div class="axis"><span>' + clock.format(start * 1000) + '</span><span>0 – ' +
      esc(format(ceiling)) + '</span><span>' + clock.format(end * 1000) + '</span></div></section>'
  }

  function drawGraphs() {
    if (!activeKey || !latest || page.hidden || !graphVisible || document.hidden) {
      if (graphSignature) write(graphs, '')
      graphSignature = null
      return
    }
    const docker = selectedKind === 'docker'
    const maxGap = history?.maxGap ?? 30
    const end = Math.max(latest.lastCheck || 0, history?.end || 0, latest.dockerInventoryAt || 0)
    const start = end - chartWindow
    const signature = JSON.stringify([activeKey, end, history?.points, historyError, [...traces]])
    if (signature === graphSignature) return
    graphSignature = signature
    if (docker) {
      write(graphs, chart('Running containers', traces.get('running') || [], start, end, 130,
        value => number.format(value), 'Waiting for an inventory observation on this page.') +
        (containerName == null ? '' : chart(containerName + ' CPU', traces.get('cpu') || [], start, end, 130,
          value => pct(value), 'CPU readings are unavailable for this container.')))
    } else {
      const [title, , format] = chartDefinitions[selectedKind]
      write(graphs, chart('Check response time', history?.points || [], start, end, maxGap,
        value => number.format(value) + ' ms', historyError ? 'Check history unavailable.' : history ?
          'No timed successful checks in the last hour.' : 'Loading check history…') +
        chart(title, traces.get('activity') || [], start, end, maxGap, format,
          'Waiting for an activity reading on this page.'))
    }
  }

  function renderHistory() {
    const headingHtml = '<h4>Incident history</h4>'
    if (historyError) {
      write(historyNode, headingHtml + '<p>Incident history unavailable.</p><button type="button" data-application-retry>Retry</button>')
      return
    }
    if (!history) {
      write(historyNode, headingHtml + '<p>Loading incident history…</p>')
      return
    }
    const scope = selectedKind === 'docker' ? ' for configured Docker-dependent checks' : ''
    const window = 'Last ' + history.retentionDays + (history.retentionDays === 1 ? ' day' : ' days')
    const text = history.events.length ? '<p class="sub">' + window + ' · Up to ' + history.eventLimit + ' events' + scope + '</p>' :
      '<p>No incident events recorded' + scope + ' in the last ' + history.retentionDays +
      (history.retentionDays === 1 ? ' day.' : ' days.') + '</p>'
    const list = history.events.length ? '<ol>' + history.events.map(event => '<li><span>' +
      (selectedKind === 'docker' ? esc(event.service) + ' · ' : '') + esc(event.title) +
      '</span><time datetime="' + new Date(event.at * 1000).toISOString() + '">' +
      esc(eventTime.format(event.at * 1000)) + '</time></li>').join('') + '</ol>' : ''
    write(historyNode, headingHtml + text + list)
  }

  function switchSelection(key) {
    request?.abort()
    request = null
    activeKey = key
    history = historyError = null
    lastRequest = 0
    traces = new Map()
    graphSignature = null
    write(graphs, '')
  }

  async function loadHistory() {
    if (!activeKey || request || document.hidden || Date.now() - lastRequest < refreshMs) return
    lastRequest = Date.now()
    const controller = request = new AbortController()
    const query = new URLSearchParams({kind: selectedKind})
    if (selectedKind !== 'docker') query.set('service', serviceName)
    const timeout = setTimeout(() => controller.abort(), 12_000)
    try {
      const response = await api('application-history?' + query, null, controller.signal)
      if (request !== controller) return
      history = response
      historyError = false
    } catch {
      if (request !== controller) return
      historyError = true
    } finally {
      clearTimeout(timeout)
      if (request === controller) {
        request = null
        render()
      }
    }
  }

  function render() {
    if (!latest) return
    page.hidden = !selectedKind
    for (const button of buttons) button.setAttribute('aria-pressed', String((selectedKind || '') === button.dataset.application))
    if (!selectedKind) {
      if (activeKey) switchSelection(null)
      return
    }
    heading.textContent = names[selectedKind]
    if (selectedKind === 'docker') {
      const rows = Object.entries(latest.containers || {}).sort(([a], [b]) => a.localeCompare(b))
      if (latest.docker === 'Connected' && !rows.some(([name]) => name === containerName)) {
        containerName = rows[0]?.[0]
        traces.delete('cpu')
      }
      if (activeKey !== 'docker') switchSelection('docker')
      if (rows.length) choose('Container chart', 'container', rows.map(([name]) => name), containerName)
      else write(selectors, '')
      write(snapshot, dockerSummary(rows))
      recordActivity(rows)
    } else {
      const services = findService()
      if (!services.includes(serviceName)) serviceName = services[0]
      if (services.length > 1) choose('Service', 'service', services, serviceName)
      else write(selectors, '')
      if (!serviceName) {
        if (activeKey) switchSelection(null)
        write(snapshot, '<p>No ' + names[selectedKind] + ' check configured.</p>')
        write(historyNode, '')
        return
      }
      const key = selectedKind + ':' + serviceName
      if (activeKey !== key) switchSelection(key)
      write(snapshot, serviceSummary(latest.services[serviceName]))
      recordActivity()
    }
    renderHistory()
    drawGraphs()
    loadHistory()
  }

  root.addEventListener('click', event => {
    if (!latest) return
    const button = event.target.closest('button')
    if (button?.hasAttribute('data-application')) {
      const kind = button.dataset.application || null
      if (selectedKind === kind) return
      selectedKind = kind
      serviceName = containerName = undefined
      render()
    } else if (button?.hasAttribute('data-application-retry')) {
      lastRequest = 0
      loadHistory()
    }
  })

  selectors.addEventListener('change', event => {
    if (event.target.dataset.applicationChoice === 'service') serviceName = event.target.value
    if (event.target.dataset.applicationChoice === 'container') {
      containerName = event.target.value
      traces.delete('cpu')
      graphSignature = null
    }
    render()
  })

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) drawGraphs()
    else if (latest) render()
  })

  window.renderApplications = state => {
    latest = state?.readOnly ? null : state
    root.hidden = !latest
    if (latest) render()
    else {
      switchSelection(null)
      write(selectors, '')
      write(snapshot, '')
      write(historyNode, '')
    }
  }
})()
