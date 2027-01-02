'use strict';
(() => {
  const get = id=>document.getElementById(id)
  const tv = get('tv'), toggle = get('tv-cycle')
  const motion = matchMedia('(prefers-reduced-motion: reduce)')
  const sections = {apps:'applications',map:'topology',incidents:'incident-timeline'}
  let current, slide=0, rotate=false, timer, usingFullscreen=false, jumped
  const serviceRows = ()=>Object.entries(current?.services||{})
  const pages = ()=>1+Math.ceil(serviceRows().length/6)
  function card(label,value,kind) {
    const box = document.createElement('div')
    const title = document.createElement('span')
    title.textContent = label
    const result = document.createElement('strong')
    result.textContent = value
    box.dataset.condition = kind
    box.append(title,result)
    get('tv-cards').append(box)
  }
  function show() {
    if (!current || !tv.open || document.hidden) return
    slide %= pages()
    get('tv-cards').replaceChildren()
    get('tv-title').textContent = slide ? 'Service health' : current.settings.serverName || 'Home server'
    get('tv-position').textContent = (slide+1)+' / '+pages()
    const stale = !current.lastCheck || Date.now()/1000-current.lastCheck > 90
    if (!slide) {
      for (const [label,key,limit] of [['CPU','cpuPercent','cpu'],['Memory','memoryPercent','ram'],['Disk','diskPercent','disk']]) {
        const value = current.vitals[key]
        const known = current.vitals.hostFresh && Number.isFinite(value)
        card(label,known?Math.round(value)+'%':'—',known && value>=current.settings[limit]?'alert':'metric')
      }
    } else {
      for (const [name,item] of serviceRows().slice((slide-1)*6,slide*6)) {
        const label = stale?'Unknown':item.maintenance?'Paused':item.ok===true?'Up':item.ok===false?'Down':'Unknown'
        card(name,label,label==='Down'?'alert':label==='Up'?'healthy':'unknown')
      }
    }
    for (const button of [toggle,get('tv-prev'),get('tv-next')]) button.disabled = pages()===1
  }
  function step(delta) {
    slide=(slide+pages()+delta)%pages()
    show()
    schedule()
  }
  function schedule() {
    clearTimeout(timer)
    toggle.setAttribute('aria-pressed', String(rotate))
    toggle.textContent = rotate?'Pause rotation':'Auto-rotate'
    if (tv.open && rotate && !document.hidden && pages()>1) timer=setTimeout(()=>step(1),15000)
  }
  function closeTV() {
    rotate=false
    clearTimeout(timer)
    if(tv.open) tv.close()
    if(usingFullscreen && document.fullscreenElement===document.documentElement)
      document.exitFullscreen().catch(()=>{})
    usingFullscreen=false
    get('tv-cards').replaceChildren()
    get('tv-title').textContent=''
  }
  get('tv-open').onclick = ()=>{
    if (!current || tv.open || document.body.classList.contains('disconnected')) return
    slide=0
    rotate=!motion.matches && pages()>1
    tv.showModal()
    show()
    schedule()
    if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
      usingFullscreen=true
      document.documentElement.requestFullscreen().then(()=>{
        if(!tv.open && document.fullscreenElement===document.documentElement)document.exitFullscreen().catch(()=>{})
      }).catch(()=>{usingFullscreen=false})
    }
  }
  toggle.onclick=()=>{rotate=!rotate; schedule()}
  get('tv-prev').onclick=()=>step(-1)
  get('tv-next').onclick=()=>step(1)
  get('tv-exit').onclick=closeTV
  tv.oncancel=event=>{event.preventDefault();closeTV()}
  tv.onkeydown=event=>{
    if (event.key==='ArrowRight' || event.key==='ArrowLeft') {
      event.preventDefault()
      step(event.key==='ArrowRight'?1:-1)
    }
  }
  document.addEventListener('fullscreenchange',()=>{
    if (usingFullscreen && !document.fullscreenElement) closeTV()
  })
  motion.addEventListener('change',()=>{if(motion.matches){rotate=false;schedule()}})
  document.addEventListener('visibilitychange',()=>{show();schedule()})
  window.jumpToMonitorSection=()=>{
    const [route,key] = location.hash.slice(1).split('/')
    if (route!=='monitor' || !Object.hasOwn(sections,key)) {jumped=null; return}
    const target=get(sections[key])
    if(target.hidden || jumped===key)return
    jumped=key
    if(key==='map')get('map-panel').open=true
    target.focus({preventScroll:true})
    target.scrollIntoView({block:'start'})
  }
  window.clearMonitorExtensions=()=>{
    jumped=null
    get('monitor-jumps').hidden=true
    renderApplications(null)
    renderTopology(null)
    renderIncidents(null)
  }
  window.updateDisplay=(data,view)=>{
    if(view!=='dashboard' || current && current.readOnly!==data.readOnly)closeTV()
    current=view==='dashboard'?data:null
    if (tv.open) show()
    if(view!=='monitor' || data.readOnly) {clearMonitorExtensions();return}
    get('monitor-jumps').hidden=false
    renderApplications(data)
    renderTopology(data)
    renderIncidents(data)
    jumpToMonitorSection()
  }
  function reset() {
    current=null
    closeTV()
    clearMonitorExtensions()
  }
  window.addEventListener('serverbyte:disconnected',reset)
  window.addEventListener('pagehide',reset)

  // A single horizontal swipe on clear space changes views. Leave controls,
  // text selection, edge navigation, scrolling and multi-touch to the browser.
  const main=document.querySelector('main')
  let start
  main.addEventListener('touchstart', e=>{
    start=null
    if (e.touches.length!==1 || innerWidth>1024 ||
        e.target.closest('button,input,select,textarea,summary,details,a,canvas,svg,dialog,[draggable=true],[contenteditable]'))return
    const t=e.touches[0]
    if(t.clientX<32||t.clientX>innerWidth-32)return
    for(let n=e.target;n && n!==main;n=n.parentElement) if(n.scrollWidth>n.clientWidth+2)return
    start=[t.clientX,t.clientY,performance.now()]
  },{passive:true})
  main.addEventListener('touchcancel',()=>{start=null})
  main.addEventListener('touchend',e=>{
    const origin=start
    start=null
    if (!origin || e.touches.length || !e.changedTouches.length || window.getSelection()?.toString() ||
        performance.now()-origin[2]>650 || document.querySelector('dialog[open]'))return
    const dx=e.changedTouches[0].clientX-origin[0],dy=e.changedTouches[0].clientY-origin[1]
    if(Math.abs(dx)<80 || Math.abs(dy)>35)return
    const tabs=Array.from(document.querySelectorAll('header nav a')).filter(a=>a.getClientRects().length)
    const index=tabs.findIndex(a=>a.hasAttribute('aria-current'))
    if(index<0)return
    const target=tabs[index+(dx<0?1:-1)]
    if(target)location.hash=target.hash
  },{passive:true})
})()
