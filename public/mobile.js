(() => {
  const curtain = document.createElement('dialog')
  curtain.id = 'privacy'
  curtain.setAttribute('aria-labelledby','privacy-title')
  curtain.innerHTML = '<h2 id="privacy-title">Disconnected</h2><p>Readings are hidden. Check your private connection or sign in again.</p><button>Reconnect</button>'
  document.body.append(curtain)
  curtain.oncancel = event => event.preventDefault()
  curtain.querySelector('button').onclick = () => location.reload()
  function hideReadings() {
    document.body.classList.add('disconnected')
    if (!curtain.open) curtain.showModal()
  }
  window.addEventListener('offline', () => window.dispatchEvent(new Event('serverbyte:disconnected')))
  window.addEventListener('serverbyte:disconnected', hideReadings)
  window.addEventListener('serverbyte:connected', () => {
    curtain.close()
    document.body.classList.remove('disconnected')
  })
  window.addEventListener('pagehide', hideReadings)
  window.addEventListener('pageshow', e => { if (e.persisted) location.reload() })
  if (!navigator.onLine) hideReadings()
  if (!('serviceWorker' in navigator) || !window.isSecureContext) return

  const options = document.createElement('details')
  options.className = 'wrap'
  options.id = 'device-options'
  options.innerHTML = '<summary>On this device</summary><p></p><button hidden>Install ServerByte</button><button hidden>Enable notifications</button><p role="status"></p>'
  document.body.append(options)
  const [install, push] = options.querySelectorAll('button')
  const [tip, status] = options.querySelectorAll('p')
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone
  tip.textContent = standalone ? 'Installed on this device.' : 'Use Install app in your browser menu, or Share → Add to Home Screen on iPhone.'
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault()
    install.hidden = false
    install.onclick = async () => {
      install.hidden = true
      await event.prompt()
    }
  })
  window.addEventListener('appinstalled', () => {
    tip.textContent = 'Installed on this device.'
    install.hidden = true
  })

  async function start() {
    await navigator.serviceWorker.register('/sw.js', {updateViaCache:'none'})
    if (!('PushManager' in window) || !('Notification' in window)) return
    const registration = await navigator.serviceWorker.ready
    const response = await fetch('/api/push',{cache:'no-store'})
    if (!response.ok) return
    const {key} = await response.json()
    const manager = registration.pushManager
    let subscription = await manager.getSubscription()
    if (!key && !subscription) return
    function label() {
      push.hidden = !key && !subscription
      push.textContent = subscription ? 'Disable notifications' : 'Enable notifications'
    }
    label()
    push.hidden = false
    push.onclick = async () => {
      push.disabled = true
      const enable = !subscription
      let current
      try {
        current = subscription || await manager.subscribe({userVisibleOnly:true,applicationServerKey:key})
        if (key) {
          const result = await fetch('/api/push',{method:'POST',headers:{'Content-Type':'application/json'},
            body:JSON.stringify({endpoint:current.endpoint,subscribe:enable})})
          if (!result.ok || !(await result.json()).ok) throw Error()
        }
        if (!enable) await current.unsubscribe()
        subscription = enable ? current : null
        status.textContent = enable ? 'Health notifications enabled.' : 'Notifications disabled.'
      } catch {
        if (enable && current) await current.unsubscribe().catch(() => {})
        status.textContent = 'Unable to change notifications. Check permissions and the server connection.'
      } finally {
        label()
        push.disabled = false
      }
    }
  }
  start().catch(() => { status.textContent = 'Device features unavailable. Reconnect and refresh.' })
})()
