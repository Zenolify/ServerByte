function initPortal() {
  const key = 'serverbyte.portal.v3'
  const themeOptions = ['glass', 'minimal', 'oled']
  const accentPattern = /^#[\da-f]{6}$/i
  function webUrl(value) {
    try {
      const url = new URL(value)
      if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash) return null
      return url.href
    } catch { return null }
  }

  let saved
  try { saved = JSON.parse(localStorage.getItem(key)) } catch {}
  const settings = {
    theme: themeOptions.includes(saved?.theme) ? saved.theme : 'glass',
    accent: accentPattern.test(saved?.accent) ? saved.accent : '#85aaff',
    collapsed: saved?.collapsed === true,
    mascot: saved?.mascot === true,
    bookmarks: Array.isArray(saved?.bookmarks) ? saved.bookmarks.filter(item =>
      typeof item?.name === 'string' && item.name.length <= 48 && webUrl(item.url)).slice(0, 30) : [],
  }
  let currentServices = [], currentViewer = true
  const command = $('command-panel'), launcher = $('launcher-panel')
  const settingsPanel = $('portal-settings-panel'), bookmarks = $('bookmarks-panel')
  const routes = [
    ['Dashboard', '#dashboard'], ['Monitor', '#monitor'], ['Companion', '#pet'],
    ['Applications', '#monitor/apps', true], ['Network map', '#monitor/map', true],
    ['Incident timeline', '#monitor/incidents', true],
    ['Diagnostics', '#diagnostics', true],
  ]
  function save() {
    try { localStorage.setItem(key, JSON.stringify(settings)); return true }
    catch { toast('This browser could not save your preferences.'); return false }
  }
  function apply() {
    document.body.dataset.portalTheme = settings.theme
    document.body.classList.toggle('portal-collapsed', settings.collapsed)
    document.body.style.setProperty('--portal-accent', settings.accent)
    $('portal-theme').value = settings.theme
    $('portal-accent').value = settings.accent
    $('portal-mascot').checked = settings.mascot
    $('portal-mascot-art').hidden = !settings.mascot
    $('sidebar-toggle').setAttribute('aria-expanded', String(!settings.collapsed))
    $('sidebar-toggle').setAttribute('aria-label', settings.collapsed ? 'Expand sidebar' : 'Collapse sidebar')
  }

  function bookmarkLink(item) {
    return launchLink(webUrl(item.url), currentViewer, item.name)
  }
  function renderBookmarks() {
    $('personal-shortcuts').hidden = currentViewer || !settings.bookmarks.length
    update('bookmark-links', currentViewer ? '' : settings.bookmarks.map(bookmarkLink).join(''))
    update('bookmark-editor', currentViewer ? '' : settings.bookmarks.map((item, index) => '<div class="portal-result">' +
      bookmarkLink(item) + '<button type="button" data-remove-bookmark="' + index + '">Remove</button></div>').join('') ||
      '<p>No bookmarks yet.</p>')
  }
  $('add-bookmark').addEventListener('submit', event => {
    event.preventDefault()
    const form = event.currentTarget
    const name = form.elements.name.value.trim(), url = webUrl(form.elements.url.value)
    const error = !name || !url ? 'Enter a name and a plain HTTP or HTTPS URL without credentials, query or fragment.' :
      settings.bookmarks.length >= 30 ? 'Remove a bookmark before adding another.' : ''
    $('bookmark-error').hidden = !error
    $('bookmark-error').textContent = error
    if (error) return
    if (!launchLink(url,currentViewer)) return toast('This link is unavailable for this session.')
    settings.bookmarks.push({name, url})
    if (!save()) { settings.bookmarks.pop(); return }
    form.reset()
    renderBookmarks()
  })
  $('bookmark-editor').addEventListener('click', event => {
    const button = event.target.closest('[data-remove-bookmark]')
    if (!button) return
    const index = Number(button.dataset.removeBookmark)
    const [removed] = settings.bookmarks.splice(index, 1)
    if (!save()) { settings.bookmarks.splice(index, 0, removed); return }
    renderBookmarks()
    $('add-bookmark').elements.name.focus()
  })

  function serviceResults(query, commandMode) {
    const matches = currentServices.filter(([name, item]) =>
      (name + ' ' + item.kind).toLowerCase().includes(query))
    return matches.map(([name, item]) => {
      const icon = dashboardStyle.icon(name, item.kind)
      const link = launchLink(item.launchUrl, currentViewer, commandMode ? name : 'Open service', commandMode ? icon : '')
      if (commandMode) return link
      return '<div class="portal-result"><div class="portal-service-name">' + icon + '<b>' + esc(name) +
        '</b>' + serviceStatus(item) + '</div>' + (link ? '<div class="service-links">' +
        link + pinButton(name) + '</div>' : '') + '</div>'
    }).join('')
  }
  function renderSearch() {
    if (command.open) {
      const query = $('command-query').value.trim().toLowerCase()
      const pages = routes.filter(([name, , admin]) => (!admin || !currentViewer) && name.toLowerCase().includes(query))
      update('command-results', (pages.map(([name, route]) => '<a class="button" href="' + route +
        '">' + name + '</a>').join('') +
        ('services'.includes(query) ? '<button type="button" data-portal-action="launcher">Services</button>' : '') +
        ('settings'.includes(query) ? '<button type="button" data-portal-action="settings">Settings</button>' : '') +
        serviceResults(query, true) + (currentViewer ? '' : settings.bookmarks.filter(item => item.name.toLowerCase().includes(query))
          .map(bookmarkLink).join(''))) || '<p>No matches.</p>')
    }
    if (launcher.open) {
      const query = $('launcher-query').value.trim().toLowerCase()
      update('launcher-results', serviceResults(query, false) || '<p>No matching services.</p>')
    }
  }

  function showSearch(dialog, input) {
    if (dialog.open) return
    input.value = ''
    dialog.showModal()
    renderSearch()
    input.focus()
  }
  function openCommand() {
    if (document.querySelector('dialog[open]')) return
    showSearch(command, $('command-query'))
  }
  $('command-button').onclick = openCommand
  $('service-launcher').onclick = () => showSearch(launcher, $('launcher-query'))
  $('portal-settings').onclick = () => settingsPanel.showModal()
  $('edit-bookmarks').onclick = () => bookmarks.showModal()
  $('manage-bookmarks').onclick = () => { settingsPanel.close(); bookmarks.showModal() }
  $('manage-layout').onclick = () => { settingsPanel.close(); $('layout').click() }
  $('command-query').addEventListener('input', renderSearch)
  $('launcher-query').addEventListener('input', renderSearch)
  $('command-query').addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      event.preventDefault()
      command.close()
      return
    }
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      $('command-results').querySelector('a,button')?.focus()
    }
    if (event.key === 'Enter') $('command-results').querySelector('a,button')?.click()
  })
  $('command-results').addEventListener('click', event => {
    const action = event.target.closest('a,button')
    if (!action) return
    command.close()
    if (action.dataset.portalAction === 'launcher') $('service-launcher').click()
    if (action.dataset.portalAction === 'settings') $('portal-settings').click()
  })
  document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault()
      if (command.open) command.close()
      else openCommand()
    }
  })
  $('sidebar-toggle').onclick = () => {
    settings.collapsed = !settings.collapsed
    apply()
    save()
  }
  for (const [id, updateSetting] of [
    ['portal-theme', field => { settings.theme = field.value }],
    ['portal-accent', field => { settings.accent = field.value }],
    ['portal-mascot', field => { settings.mascot = field.checked }],
  ]) $(id).addEventListener('change', event => {
    updateSetting(event.currentTarget)
    apply()
    save()
  })

  let pendingAdmin
  settingsPanel.addEventListener('click', event => {
    const button = event.target.closest('[data-open-admin]')
    if (!button || currentViewer) return
    pendingAdmin = button.dataset.openAdmin
    settingsPanel.close()
    if (page !== 'dashboard') location.hash = '#dashboard'
    else {
      history.replaceState(null, '', '#dashboard')
      refresh()
    }
  })
  function setState(next, view) {
    if (currentViewer !== next.readOnly) {
      currentViewer = next.readOnly
      if (currentViewer && bookmarks.open) bookmarks.close()
      renderBookmarks()
    }
    currentServices = Object.entries(next.services)
    renderSearch()
    if (pendingAdmin && view === 'dashboard') {
      const section = pendingAdmin
      pendingAdmin = null
      if (currentViewer) return
      if (section === 'remote') window.remoteAccess?.open()
      if (section === 'accounts') window.serverByteAccounts?.open()
    }
  }
  apply()
  renderBookmarks()
  return {setState, renderSearch}
}
