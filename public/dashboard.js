const dashboardIcons = {
  homeAssistant: ['Home Assistant', 'M2 11 12 2l10 9v11H2V11Zm10 10v-7m0 3-5-4m5 3 5-4M6 11h2v2H6zm5 0h2v2h-2zm5-1h2v2h-2z'],
  server: ['Server', 'M4 4h16v6H4zM4 14h16v6H4zM7 7h1m-1 10h1m4-10h5m-5 10h5'],
  globe: ['Web', 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM2 12h20M12 2a16 16 0 0 1 0 20 16 16 0 0 1 0-20Z'],
  photo: ['Photos', 'M3 4h18v16H3zM3 16l5-5 4 4 3-3 6 6M16 8h.01'],
  film: ['Media', 'M3 5h18v14H3zM10 9l5 3-5 3z'],
  game: ['Games', 'M7 7h10a4 4 0 0 1 4 3l1 6a2 2 0 0 1-3 2l-3-3H8l-3 3a2 2 0 0 1-3-2l1-6a4 4 0 0 1 4-3ZM7 10v4m-2-2h4m7-1h.01m2 2h.01'],
  cloud: ['Cloud', 'M7 18a5 5 0 0 1-1-10 6 6 0 0 1 11-1 5.5 5.5 0 0 1 0 11Z'],
  archive: ['Backup', 'M4 8h16v12H4zM3 4h18v4H3zM10 12h4'],
  sync: ['Sync', 'M4 9a8 8 0 0 1 14-3l2 3m0-5v5h-5M20 15A8 8 0 0 1 6 18l-2-3m0 5v-5h5'],
  pulse: ['Heartbeat', 'M2 12h5l3-6 4 12 3-6h5'],
  music: ['Music', 'M9 18V5l12-2v13M9 18a3 2 0 1 1-6 0 3 2 0 1 1 6 0ZM21 16a3 2 0 1 1-6 0 3 2 0 1 1 6 0Z'],
}
const defaultDashboardIcons = {
  'home-assistant': 'homeAssistant', homeassistant: 'homeAssistant',
  immich: 'photo', jellyfin: 'film', minecraft: 'game', nextcloud: 'cloud', caddy: 'globe',
  cloudflared: 'cloud', kopia: 'archive', syncthing: 'sync', http: 'globe',
  heartbeat: 'pulse', tinsel: 'music', 'tinsel-fm': 'music',
}

function initDashboardPersonalization({$, esc, update, toast}){
  const layoutKey = 'serverbyte.dashboard.layout'
  const layoutsKey = 'serverbyte.dashboard.layouts'
  const defaultLayout = 'default'
  const appearanceKey = 'serverbyte.dashboard.appearance'
  const widgets = {
    overview: {title: 'Host overview'},
    resources: {title: 'Resources'},
    services: {title: 'Services'},
    peers: {title: 'Multi-server overview', admin: true, optional: true},
    note: {title: 'Personal note', optional: true},
  }
  function defaults(preset = 'normal'){
    const ids = Object.keys(widgets)
    if(preset==='compact')ids.unshift(...ids.splice(ids.indexOf('services'),1))
    return ids.map(id => ({
      id, visible: !widgets[id].optional, wide: preset==='normal' && id!=='note',
    }))
  }
  function read(key){
    try{return JSON.parse(localStorage.getItem(key))}
    catch{return null}
  }
  function write(key, value){
    try{localStorage.setItem(key, JSON.stringify(value))}
    catch{toast('This browser could not save your dashboard changes.')}
  }
  function normalizeWidgets(saved, preset){
    const initial = defaults(preset)
    if(!Array.isArray(saved))return initial
    const available = new Map(initial.map(widget => [widget.id,widget]))
    const layout = new Map()
    for(const item of saved){
      const widget = available.get(item?.id)
      if(!widget || layout.has(widget.id))continue
      layout.set(widget.id, {
        id: widget.id,
        visible: typeof item.visible==='boolean' ? item.visible : widget.visible,
        wide: typeof item.wide==='boolean' ? item.wide : widget.wide,
      })
    }
    for(const item of initial)if(!layout.has(item.id))layout.set(item.id, item)
    return [...layout.values()]
  }
  const layoutId = name => name.toLowerCase()
  const layoutName = name => typeof name==='string' ? name.trim().slice(0,40).trim() : ''
  const layoutPreset = preset => preset==='compact' ? 'compact' : 'normal'
  const savedLayouts = read(layoutsKey)
  const layouts = new Map()
  for(const entry of Array.isArray(savedLayouts?.layouts) ? savedLayouts.layouts : []){
    const name = layoutName(entry?.name)
    const id = layoutId(name)
    if(!id || id===defaultLayout || layouts.has(id))continue
    const preset = layoutPreset(entry.preset)
    layouts.set(id, {name, preset, widgets: normalizeWidgets(entry.widgets,preset)})
  }
  function availableLayout(value){
    const id = layoutId(layoutName(value))
    return layouts.has(id) ? id : defaultLayout
  }
  const narrowScreen = window.matchMedia('(max-width: 700px)')
  const screenSize = () => narrowScreen.matches ? 'narrow' : 'wide'
  let sharedLayout = availableLayout(savedLayouts?.active)
  let separateLayouts = savedLayouts?.byScreen?.enabled===true
  const screenLayouts = {
    narrow: savedLayouts?.byScreen?.narrow == null ? null : availableLayout(savedLayouts.byScreen.narrow),
    wide: savedLayouts?.byScreen?.wide == null ? null : availableLayout(savedLayouts.byScreen.wide),
  }
  const preferredLayout = () => separateLayouts ? (screenLayouts[screenSize()] ?? sharedLayout) : sharedLayout
  let activeLayout = preferredLayout()
  let defaultWidgets = normalizeWidgets(read(layoutKey),'normal')
  let layout = layouts.get(activeLayout)?.widgets || defaultWidgets
  const themes = ['scene', 'glacier', 'forest', 'violet', 'midnight']
  const savedAppearance = read(appearanceKey)
  const appearance = {
    theme: themes.includes(savedAppearance?.theme) ? savedAppearance.theme : 'scene',
    note: typeof savedAppearance?.note==='string' ? savedAppearance.note.slice(0,500) : '',
    icons: new Map(Object.entries(savedAppearance?.icons || {}).filter(([,icon]) => Object.hasOwn(dashboardIcons, icon))),
  }
  let admin = false, source, dropTarget
  const controls = $('widget-controls')
  const layoutPicker = $('layout-select')
  const separateLayoutsInput = $('layout-by-screen')
  const layoutNameInput = $('layout-name')
  const widgetGrid = $('dashboard-widgets')
  const articles = new Map([...$('dashboard-widgets').querySelectorAll('[data-widget]')].map(node => [node.dataset.widget,node]))

  function renderAppearance(){
    document.body.dataset.dashboardTheme = appearance.theme
    $('dashboard-theme').value = appearance.theme
    $('dashboard-note').textContent = appearance.note || 'Add text for this note in Edit layout.'
    $('edit-dashboard-note').value = appearance.note
  }
  function saveAppearance(){
    write(appearanceKey, {...appearance, icons: Object.fromEntries(appearance.icons)})
  }
  function renderLayout(){
    widgetGrid.dataset.preset = layouts.get(activeLayout)?.preset || 'normal'
    const active = layout.filter(({id}) => admin || !widgets[id].admin)
    for(const {id,visible,wide} of layout){
      const article = articles.get(id)
      article.hidden = !visible || (!admin && widgets[id].admin)
      article.dataset.wide = String(wide)
      widgetGrid.append(article)
    }
    widgetGrid.classList.toggle('all-hidden', active.every(widget => !widget.visible))
    update('widget-controls',active.map(({id, visible, wide}, index) => {
      const {title, optional} = widgets[id]
      const button = (action, label, disabled = false) => '<button type="button" data-action="'+action+'" aria-label="'+label+' '+title+'"'+(disabled?' disabled':'')+'>'+label+'</button>'
      return '<div class="widget-control" data-control="'+id+'"><div class="widget-control-heading">'+
        '<span draggable="true" class="widget-grip" title="Drag to reorder" aria-hidden="true">⠿</span><div><b>'+title+'</b>'+
        '<div class="sub">'+(visible?(wide?'Full width':'Half width'):'Hidden')+'</div></div></div><div class="tools">'+
        button('visible', visible?(optional?'Remove':'Hide'):(optional?'Add':'Show'))+
        button('wide', wide?'Narrow':'Widen', !visible)+
        button('up','Move up',index===0)+button('down','Move down',index===active.length-1)+'</div></div>'
    }).join(''))
  }
  function saveProfiles(){
    write(layoutsKey, {
      active: sharedLayout,
      layouts: [...layouts.values()],
      byScreen: {enabled: separateLayouts, ...screenLayouts},
    })
  }
  function selectLayout(id){
    activeLayout = id
    layout = layouts.get(id)?.widgets || defaultWidgets
    layoutPicker.replaceChildren(new Option('Default',defaultLayout))
    for(const [key,profile] of layouts)layoutPicker.add(new Option(profile.name,key))
    layoutPicker.value = id
    $('layout-select-label').textContent = separateLayouts
      ? (narrowScreen.matches ? 'Layout for narrow screens' : 'Layout for wider screens')
      : 'Layout'
    $('delete-layout').disabled = id===defaultLayout
    clearDrag()
    renderLayout()
  }
  function chooseLayout(id){
    if(separateLayouts)screenLayouts[screenSize()] = id
    else sharedLayout = id
    selectLayout(id)
    saveProfiles()
  }
  function saveLayout(){
    if(activeLayout===defaultLayout){
      defaultWidgets = layout
      write(layoutKey,defaultWidgets)
    }else{
      layouts.get(activeLayout).widgets = layout
      saveProfiles()
    }
    renderLayout()
  }
  function reorder(item, target, after){
    if(!item || !target || item===target)return
    const index = layout.findIndex(widget => widget.id===item)
    const [widget] = layout.splice(index,1)
    const to = layout.findIndex(other => other.id===target)
    layout.splice(to+Number(after),0,widget)
  }
  controls.onclick = event => {
    const button = event.target.closest('button[data-action]')
    if(!button)return
    const {action} = button.dataset
    const group = button.closest('[data-control]')
    const {control: id} = group.dataset
    const widget = layout.find(widget => widget.id===id)
    if(action==='visible')widget.visible = !widget.visible
    if(action==='wide')widget.wide = !widget.wide
    if(action==='up')reorder(id,group.previousElementSibling?.dataset.control,false)
    if(action==='down')reorder(id,group.nextElementSibling?.dataset.control,true)
    saveLayout()
    const updated = controls.querySelector('[data-control="'+id+'"]')
    const same = updated.querySelector('[data-action="'+action+'"]:not(:disabled)')
    const focusTarget = same || updated.querySelector('button')
    focusTarget.focus()
  }
  function clearDrag(){
    dropTarget?.classList.remove('drop-before','drop-after')
    controls.querySelector('.drag-source')?.classList.remove('drag-source')
    dropTarget = source = null
  }
  controls.ondragstart = event => {
    const grip = event.target.closest('.widget-grip')
    if(!grip)return
    const group = grip.closest('[data-control]')
    source = group.dataset.control
    group.classList.add('drag-source')
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain',source)
  }
  function dropsAfter(event, group){
    const rect = group.getBoundingClientRect()
    return event.clientY>rect.top+rect.height/2
  }
  controls.ondragover = event => {
    const group = event.target.closest('[data-control]')
    if(!source || !group)return
    event.preventDefault()
    event.dataTransfer.dropEffect = 'move'
    dropTarget?.classList.remove('drop-before','drop-after')
    dropTarget = group
    if(group.dataset.control!==source)group.classList.add(dropsAfter(event,group)?'drop-after':'drop-before')
  }
  controls.ondrop = event => {
    const group = event.target.closest('[data-control]')
    if(!source || !group)return
    event.preventDefault()
    reorder(source,group.dataset.control,dropsAfter(event,group))
    clearDrag()
    saveLayout()
  }
  controls.ondragend = clearDrag
  $('layout').onclick = () => $('layout-panel').showModal()
  layoutPicker.onchange = () => chooseLayout(layoutPicker.value)
  separateLayoutsInput.checked = separateLayouts
  separateLayoutsInput.onchange = () => {
    separateLayouts = separateLayoutsInput.checked
    if(separateLayouts){
      screenLayouts.narrow ??= sharedLayout
      screenLayouts.wide ??= sharedLayout
    }
    selectLayout(preferredLayout())
    saveProfiles()
  }
  narrowScreen.addEventListener('change', () => {
    if(separateLayouts)selectLayout(preferredLayout())
  })
  layoutNameInput.oninput = () => layoutNameInput.setCustomValidity('')
  $('create-layout-form').onsubmit = event => {
    event.preventDefault()
    const name = layoutName(layoutNameInput.value)
    const id = layoutId(name)
    if(!id || id===defaultLayout || layouts.has(id)){
      layoutNameInput.setCustomValidity(!id ? 'Enter a layout name.' : 'That layout name is already in use.')
      layoutNameInput.reportValidity()
      return
    }
    const preset = layoutPreset($('layout-preset').value)
    layouts.set(id, {name, preset, widgets: defaults(preset)})
    event.currentTarget.reset()
    chooseLayout(id)
  }
  $('delete-layout').onclick = () => {
    const id = activeLayout
    if(!layouts.delete(id))return
    if(sharedLayout===id)sharedLayout = defaultLayout
    if(screenLayouts.narrow===id)screenLayouts.narrow = defaultLayout
    if(screenLayouts.wide===id)screenLayouts.wide = defaultLayout
    selectLayout(preferredLayout())
    saveProfiles()
    layoutPicker.focus()
  }
  $('reset-layout').onclick = () => {
    layout = defaults(layouts.get(activeLayout)?.preset)
    saveLayout()
  }
  $('dashboard-theme').onchange = event => {
    appearance.theme = event.target.value
    renderAppearance()
    saveAppearance()
  }
  $('edit-dashboard-note').oninput = event => {
    appearance.note = event.target.value
    $('dashboard-note').textContent = appearance.note || 'Add text for this note in Edit layout.'
    saveAppearance()
  }
  const servicePicker = $('dashboard-icon-service')
  const iconPicker = $('dashboard-icon')
  iconPicker.innerHTML += Object.entries(dashboardIcons).map(([id,[name]]) => '<option value="'+id+'">'+name+'</option>').join('')
  function syncIconPicker(){
    iconPicker.disabled = !servicePicker.options.length
    iconPicker.value = appearance.icons.get(servicePicker.value) || 'auto'
  }
  servicePicker.onchange = syncIconPicker
  function syncServices(services){
    const selected = servicePicker.value
    update('dashboard-icon-service',services.map(([name]) => '<option value="'+esc(name)+'">'+esc(name)+'</option>').join(''))
    if(services.some(([name]) => name===selected))servicePicker.value = selected
    servicePicker.disabled = !services.length
    $('dashboard-icon-settings').hidden = !services.length
    syncIconPicker()
  }
  function icon(name, kind){
    const product = /home[ -]?assistant/i.test(name) ? 'homeAssistant' :
      (Object.hasOwn(defaultDashboardIcons,name.toLowerCase()) ? defaultDashboardIcons[name.toLowerCase()] : null)
    const id = appearance.icons.get(name) || product ||
      (Object.hasOwn(defaultDashboardIcons,kind)?defaultDashboardIcons[kind]:'server')
    return '<span class="service-icon" data-icon="'+id+'" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="'+dashboardIcons[id][1]+'"/></svg></span>'
  }

  renderAppearance()
  selectLayout(activeLayout)
  return {
    setAccess(isAdmin){
      if(admin===isAdmin)return
      admin = isAdmin
      if(!admin)update('dashboard-peers','')
      renderLayout()
    },
    syncServices,
    icon,
    onIconChange(refresh){
      iconPicker.onchange = () => {
        const name = servicePicker.value
        if(iconPicker.value==='auto')appearance.icons.delete(name)
        else if(Object.hasOwn(dashboardIcons,iconPicker.value))appearance.icons.set(name,iconPicker.value)
        saveAppearance()
        refresh()
      }
    },
  }
}
