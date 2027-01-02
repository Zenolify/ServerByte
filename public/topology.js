'use strict';
(() => {
  const root = document.getElementById('topology')
  root.innerHTML = `<article><details id="map-panel">
    <summary>Network map</summary>
    <p class="sub">Choose a service to trace its configured connections. Each line represents a check or a declared dependency.</p>
    <div class="map-traffic" aria-label="Server bandwidth"></div>
    <div class="map-grid">
      <div class="map-list" role="group" aria-label="Services"></div>
      <div class="map-path" aria-live="polite"></div>
    </div>
    <div class="map-peer"></div>
  </details></article>`
  const panel = root.querySelector('details')
  const list = root.querySelector('.map-list')
  const path = root.querySelector('.map-path')
  const peers = root.querySelector('.map-peer')
  const traffic = root.querySelector('.map-traffic')
  let state, selected, visible = false
  function add(parent, tag, value, cls='') {
    const el = document.createElement(tag)
    el.className = cls
    el.textContent = value
    parent.append(el)
    return el
  }
  function status(name) {
    const item = state.services[name]
    if (!item || !state.lastCheck || Date.now()/1000 - state.lastCheck > 90) return 'Unknown'
    if (item.maintenance) return 'Maintenance'
    if (item.ok === false) return 'Down'
    if (item.ok !== true) return 'Unknown'
    return state.intelligence?.services?.services?.[name]?.latency?.state === 'degraded' ? 'Slow' : 'Up'
  }
  function button(parent, name) {
    const btn = add(parent, 'button', name)
    btn.type = 'button'
    btn.dataset.service = name
    const value = status(name)
    add(btn, 'span', value, 'map-state').dataset.state = value
    return btn
  }
  function drawPath() {
    path.replaceChildren()
    const info = state.intelligence?.services?.services || {}
    add(path, 'small', 'CHECKED BY')
    add(path, 'strong', state.settings.serverName || 'Home server', 'map-node')
    if (!selected) {
      add(path, 'p', 'No services configured.')
      return
    }
    const service = state.services[selected]
    const domain = state.proxyDomains?.[selected]
    const up = info[selected]?.dependencies || []
    const down = Object.keys(info).filter(key=>info[key].dependencies?.includes(selected))
    add(path, 'small', 'SERVICE')
    const node = add(path, 'div', '', 'map-node')
    add(node, 'strong', selected)
    add(node, 'span', status(selected), 'map-state').dataset.state = status(selected)
    if (domain) {
      add(node, 'p', 'Caddy · '+domain)
      if (!up.length) add(node, 'p', 'Upstream mapping unavailable.', 'sub')
    } else if (service.launchUrl) {
      try { add(node, 'p', 'Launch host · '+new URL(service.launchUrl).hostname) } catch {}
    }
    if (info[selected]?.dockerDependent) add(node, 'p', 'Docker dependency · '+state.docker)
    if (Number.isFinite(service.ms) && status(selected)!=='Unknown') add(node, 'p', service.ms+' ms response')
    for (const [label, names] of [['DEPENDS ON',up],['USED BY',down]]) {
      if (!names.length) continue
      add(path, 'small', label)
      for (const name of names) button(path, name)
    }
    if (!up.length && !down.length) add(path,'p','No service links declared.','sub')
  }
  root.addEventListener('click', event=>{
    const btn = event.target.closest('button[data-service]')
    if (!btn || !state) return
    selected = btn.dataset.service
    for (const el of list.children) {
      el.setAttribute('aria-pressed', el.dataset.service === selected)
      if (el.dataset.service === selected && path.contains(btn)) el.focus()
    }
    drawPath()
  })
  function render() {
    if (!state || !visible || !panel.open || document.hidden) return
    const names = Object.keys(state.services)
    if (!names.includes(selected)) selected = names[0]
    const focus = document.activeElement
    const focusedList = list.contains(focus)
    const focusedPath = path.contains(focus)
    list.replaceChildren()
    for (const name of names) button(list, name).setAttribute('aria-pressed', name === selected)
    list.hidden = !names.length
    drawPath()
    if (focusedList || focusedPath) {
      const controls = (focusedList ? list : path).querySelectorAll('button')
      const same = Array.from(controls).find(el=>el.dataset.service===focus.dataset.service)
      same?.focus({preventScroll:true})
    }
    const latest = state.intelligence?.network?.traffic.latest
    const rates = [latest?.receiveBps,latest?.sendBps]
    traffic.replaceChildren()
    const maximum = Math.max(1,...rates.filter(Number.isFinite))
    rates.forEach((rate,i)=>{
      const box = add(traffic,'div','')
      add(box,'small',i?'SEND':'RECEIVE')
      add(box,'strong',Number.isFinite(rate)?(rate/125000).toFixed(2)+' Mbps':'Unavailable')
      const bar = add(box,'div','','map-track')
      add(bar,'div','').style.width = (Number.isFinite(rate)?100*rate/maximum:0)+'%'
    })
    add(traffic,'small','Relative to the busier direction · aggregate host traffic')
    peers.replaceChildren()
    for (const [label, peer] of Object.entries(state.peers||{}))
      add(peers,'span',label+' · '+(peer?'Last check reported':'No reading'))
  }
  new IntersectionObserver(([entry])=>{visible=entry.isIntersecting; render()}).observe(root)
  panel.addEventListener('toggle', render)
  document.addEventListener('visibilitychange', render)
  window.renderTopology = value=>{
    state = value
    root.hidden = !state
    if (!state) {
      selected = null
      for (const node of [path,list,traffic,peers]) node.replaceChildren()
    } else render()
  }
})()
