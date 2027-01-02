(() => {
  'use strict'
  const root = document.getElementById('management')
  if (!root) return
  const menu = root.querySelector('nav')
  const status = root.querySelector('[role=status]')
  const labels = {services:'Windows services', docker:'Docker', maintenance:'Maintenance',
    domains:'Domains and DNS', security:'Access and devices'}
  const weekdays = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun']
  let scope, current, controller, timer, busy = false

  function node(tag, text) {
    const el = document.createElement(tag)
    el.textContent = text
    return el
  }
  function button(text, fn) {
    const b = node('button', text)
    b.type = 'button'
    b.onclick = fn
    return b
  }
  function duration(seconds) {
    const m = Math.max(0, Math.ceil(seconds/60))
    return m >= 60 ? Math.floor(m/60)+'h '+m%60+'m' : m+'m'
  }
  function maintenance(data) {
    const panel = document.getElementById('manage-maintenance')
    panel.hidden = false
    panel.replaceChildren(node('h3','Notification schedule'),
      node('p','Quiet hours pause outgoing alerts. Events still appear in history. Times use the server clock.'))
    const state = node('strong','')
    const quiet = node('input','')
    quiet.placeholder = '22:00-07:00'
    quiet.maxLength = 11
    quiet.value = data.window
    const label = node('label','Daily quiet hours · leave blank to clear ')
    label.append(quiet)
    const pause = node('select','')
    pause.setAttribute('aria-label','Pause duration')
    for (const m of [15,60,240,1440,0]) pause.add(new Option(m ? duration(m) : 'End pause',m))
    panel.append(state,label,button('Save quiet hours',()=>window.manageAction('maintenance',
      {action:'quiet',window:quiet.value.trim()})),pause,
      button('Apply pause',()=>window.manageAction('maintenance',{action:'pause',minutes:Number(pause.value)})),
      node('h3','Service maintenance'),node('p','Set start days and hours in Server settings and backups. For daily configuration backups, open ServerByte Setup.'))
    const entries = data.windows.map(row=>{
      const line = node('p','')
      panel.append(line)
      return {row,line}
    })
    if (!entries.length) panel.append(node('p','No maintenance windows configured.'))
    const start = Date.now()
    function update() {
      clearTimeout(timer)
      if (document.hidden || !root.open || current !== 'maintenance') return
      const elapsed = (Date.now()-start)/1000
      const remaining = data.remaining-elapsed
      state.textContent = remaining>0 ? 'Paused for '+duration(remaining)
        : data.remaining ? 'Pause ended · refresh to check quiet hours'
        : data.quiet ? 'Quiet hours active at refresh' : 'Alerts enabled at refresh'
      for (const {row,line} of entries) {
        const days = row.days?.map(i=>weekdays[i]).join(', ') || 'Daily'
        line.textContent = [row.name, days, row.window, row.seconds>elapsed ?
          row.next+' in '+duration(row.seconds-elapsed) : 'Refresh for next window'].join(' · ')
      }
      if (entries.length || remaining>0) timer = setTimeout(update,15000)
    }
    update()
    controller.signal.addEventListener('abort',()=>clearTimeout(timer),{once:true})
    document.addEventListener('visibilitychange',update,{signal:controller.signal})
    if (data.history.length) panel.append(node('h3','Recent changes and results'))
    for (const [at,name,title] of data.history)
      panel.append(node('p',[new Date(at*1000).toLocaleString(),name,title].join(' · ')))
  }
  function domains(data) {
    const panel = document.getElementById('manage-domains')
    panel.hidden = false
    const dns = data.dns
    panel.replaceChildren(node('h3','DNS resolution'), node('p', !dns.enabled ? 'Optional DNS check disabled.'
      : dns.ok == null ? 'Awaiting a reading.' : dns.ok ? 'Resolved in '+dns.latencyMs+' ms' : 'Resolution failed.'),
      node('h3','Registration reminders'))
    if (!data.registrations.length) panel.append(node('p','Add renewal dates under domainExpiry in the local configuration.'))
    for (const r of data.registrations)
      panel.append(node('p',r.domain+' · '+r.expiry+' · '+(r.days<0?'Past expiry':r.days+' days left')))
    if (data.proxies.length) panel.append(node('h3','Caddy routes and certificates'))
    for (const p of data.proxies) {
      panel.append(node('p',[p.name,p.domain,p.certificateDays==null ? 'Certificate age unknown'
        : p.certificateDays+' days until expiry',...p.warnings].join(' · ')))
    }
    if (data.tips.length) panel.append(node('h3','Troubleshooting'))
    for (const tip of data.tips) panel.append(node('p',tip.join(' · ')))
  }
  function clear() {
    controller?.abort()
    current = null
    window.renderAccess4(null)
    window.renderServices4(null)
    window.renderDocker4(null)
    for (const key of ['maintenance','domains']) {
      const el = document.getElementById('manage-'+key)
      el.hidden = true
      el.replaceChildren()
    }
    status.textContent = ''
  }
  async function load(key) {
    clear()
    for (const tab of menu.querySelectorAll('[data-category]'))
      tab.setAttribute('aria-pressed',String(tab.dataset.category===key))
    const request = controller = new AbortController()
    current = key
    status.textContent = 'Loading…'
    try {
      const data = await api('manage/'+key,null,request.signal)
      if (request.signal.aborted) return
      status.textContent = ''
      if (key==='overview') {
        menu.replaceChildren()
        for (const category of data.categories) {
          const tab = button(labels[category],()=>load(category))
          tab.dataset.category = category
          menu.append(tab)
        }
        if (data.categories.length) {
          menu.append(button('Refresh',()=>load(current || 'overview')))
          return load(data.categories[0])
        }
        status.textContent = 'Use a local administrator login with management permissions. Windows and Docker controls require browser login.'
      } else {
        const render = {maintenance,domains,services:window.renderServices4,
          docker:window.renderDocker4,security:window.renderAccess4}
        render[key](data)
      }
    } catch (e) {
      if (!request.signal.aborted) status.textContent = e.message
    }
  }
  window.manageAction = async (key,body) => {
    if (busy || current!==key || !root.open || root.hidden) return
    const local = key==='maintenance' || key==='security'
    if (local && body.action!=='suspend' && !confirm('Confirm '+body.action+' changes to '+labels[key]+'?')) return
    const request = controller
    busy = true
    status.textContent = 'Submitting…'
    try {
      const result = await api('manage/'+key,local ? {...body,confirm:true} : body)
      if (!request.signal.aborted) {
        if (local || key==='services') await load(key)
        else status.textContent = ''
      }
      return result
    } catch (e) {
      if (!request.signal.aborted) status.textContent = e.message
      if (!local) throw e
    } finally { busy = false }
  }
  function reset() {
    root.open = false
    menu.replaceChildren()
    clear()
  }
  root.addEventListener('toggle',()=>root.open && !root.hidden ? load('overview') : reset())
  window.addEventListener('pagehide',reset)
  window.management4 = {setEnabled(enabled,identity) {
    if (!enabled || scope!==identity) reset()
    root.hidden = !enabled
    scope = identity
  }}
})()
