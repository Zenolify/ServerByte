const companionThemes={
  winter:'snow village',spring:'blossom garden',summer:'beach',autumn:'woodland',
  city:'server room',orbit:'lunar outpost',cavern:'crystal cavern'
}
const uptimeMedals=[
  [3600,'1 hour host uptime'],[86400,'1 day host uptime'],
  [604800,'1 week host uptime'],[2592000,'30 days host uptime']
]

function createCompanionReaction() {
  let recovering=false, celebrationUntil=0
  return function reaction(state, now=Date.now()){
    const v=state.vitals, o=state.settings, services=Object.values(state.services)
    if(v.hostFresh===false || !Number.isFinite(v.cpuPercent)){
      celebrationUntil=0
      return ['warn','Waiting for host readings']
    }
    if(state.hotDrive && state.lastCheck && Math.abs(now/1000-state.lastCheck)<90){
      recovering=true
      celebrationUntil=0
      return ['hot','High drive temperature · 60°C or above']
    }
    if(state.recovery.resting){
      recovering=true
      celebrationUntil=0
      return ['hot','Cooling down · Diary paused for CPU load']
    }
    if(services.some(item=>item.busy || (item.incident?.acted && item.incident.since && now/1000<item.incident.until-240))){
      recovering=true
      celebrationUntil=0
      return ['fix','Checking service recovery']
    }
    const atLimit=(value, limit)=>Number.isFinite(value) && value>=limit
    if(atLimit(v.cpuPercent,o.cpu))return ['cpu','Working hard · High CPU load']
    if(atLimit(v.memoryPercent,o.ram))return ['ram','Memory is filling up']
    if(atLimit(v.diskPercent,o.disk))return ['disk','Running out of space']
    if(state.alerts.length || services.some(item=>item.ok===false || item.incident?.since)){
      return ['warn','Needs attention']
    }
    if(state.lastCheck && now/1000-state.lastCheck>90){
      return ['warn','Waiting for fresh service checks']
    }
    if(recovering){
      recovering=false
      celebrationUntil=now+12000
    }
    if(now<celebrationUntil)return ['recovered','Recovered · All clear']
    if(services.some(item=>item.activity.streams))return ['tv','Movie time']
    if(services.some(item=>item.activity.newAssets || item.activity.activeJobs))return ['camera','Sorting photos']
    const hour=new Date(now).getHours()
    if((hour<6 || hour>=23) && v.cpuPercent<10)return ['sleep','Resting while the server is quiet']
    return ['coffee','Coffee break']
  }
}

const companionMotion={
  read(){
    try{return localStorage.getItem('serverbyte.companion.motion')==='low'?'low':'auto'}
    catch{return 'auto'}
  },
  write(value){
    try{localStorage.setItem('serverbyte.companion.motion',value)}
    catch{/* Browser storage is optional. */}
  }
}

function mountFloatingCompanion(view) {
  const doc=view.document
  doc.title='ServerByte companion'
  doc.body.classList.add('floating-companion')
  const panel=doc.createElement('main')
  const name=doc.createElement('h1')
  name.textContent='ServerByte'
  const status=doc.createElement('p')
  status.setAttribute('role','status')
  status.textContent='Waiting for readings…'
  const canvas=doc.createElement('canvas')
  canvas.width=400
  canvas.height=148
  canvas.setAttribute('aria-hidden','true')
  const metrics=doc.createElement('p')
  metrics.className='floating-vitals'
  const dashboard=doc.createElement('a')
  dashboard.href=new URL('/#pet',location.origin).href
  dashboard.target='_blank'
  dashboard.rel='noopener'
  dashboard.textContent='Open dashboard'
  panel.append(name,canvas,status,metrics,dashboard)
  doc.body.append(panel)

  const scene=createCompanionScene(canvas), reaction=createCompanionReaction()
  let timer, request, disposed=false
  scene.motion(companionMotion.read())
  function applyMotion(event){
    if(event.key==='serverbyte.companion.motion')scene.motion(companionMotion.read())
  }
  function show(settings,action,message,vitals){
    if(settings)name.textContent=settings.name
    scene.set(settings||{theme:'winter',hat:'none'},action)
    if(status.textContent!==message)status.textContent=message
    const pct=value=>Number.isFinite(value)?Math.round(value)+'%':'—'
    metrics.textContent=vitals?.hostFresh!==false && vitals?
      'CPU '+pct(vitals.cpuPercent)+' · RAM '+pct(vitals.memoryPercent)+' · Storage '+pct(vitals.diskPercent):''
  }
  async function refresh(){
    if(disposed || doc.hidden || request)return
    const controller=request=new AbortController()
    const timeout=setTimeout(()=>controller.abort(),10000)
    let delay=10000
    try{
      const result=await fetch('/api/state?view=pet',{cache:'no-store',signal:controller.signal})
      if(controller!==request || disposed || doc.hidden)return
      if(result.status===401 || result.status===403){
        show(null,'warn','Sign in from the dashboard.')
        delay=30000
        return
      }
      if(!result.ok)throw Error('Request failed')
      const state=await result.json()
      if(controller!==request || disposed || doc.hidden)return
      const [action,message]=reaction(state)
      show(state.settings,action,message,state.vitals)
    }catch{
      if(controller===request && !disposed && !doc.hidden){
        show(null,'warn','ServerByte is unreachable.')
        delay=30000
      }
    }finally{
      clearTimeout(timeout)
      if(controller===request){
        request=null
        if(!disposed && !doc.hidden)timer=setTimeout(refresh,delay)
      }
    }
  }
  function visibility(){
    clearTimeout(timer)
    scene.visible(!doc.hidden)
    if(doc.hidden){
      request?.abort()
      request=null
    }else{
      refresh()
    }
  }
  function dispose(){
    disposed=true
    clearTimeout(timer)
    request?.abort()
    request=null
    scene.destroy()
    doc.removeEventListener('visibilitychange',visibility)
    view.removeEventListener('storage',applyMotion)
    view.removeEventListener('offline',disconnect)
  }
  function disconnect(){
    request?.abort()
    show(null,'warn','ServerByte is unreachable.')
  }
  view.addEventListener('offline',disconnect)
  doc.addEventListener('visibilitychange',visibility)
  view.addEventListener('storage',applyMotion)
  view.addEventListener('pagehide',dispose,{once:true})
  visibility()
  return {motion:value=>scene.motion(value)}
}

function installCompanionControls(scene, notify){
  const motion=document.querySelector('#companion-motion')
  const floating=document.querySelector('#float-companion')
  let pip, compact, opening=false, preferPopup=false
  window.addEventListener('serverbyte:disconnected',()=>pip?.close())
  motion.value=companionMotion.read()
  scene.motion(motion.value)
  motion.addEventListener('change',()=>{
    companionMotion.write(motion.value)
    scene.motion(motion.value)
    compact?.motion(motion.value)
  })
  floating.addEventListener('click',async()=>{
    if(opening)return
    if(pip && !pip.closed){
      pip.focus()
      return
    }
    if(window.documentPictureInPicture && !preferPopup){
      opening=true
      try{
        pip=await window.documentPictureInPicture.requestWindow({width:400,height:275})
        const style=pip.document.createElement('link')
        style.rel='stylesheet'
        style.href=new URL('/companion.css',location.origin).href
        pip.document.head.append(style)
        compact=mountFloatingCompanion(pip)
        pip.addEventListener('pagehide',()=>{pip=null;compact=null},{once:true})
        return
      }catch{
        pip?.close()
        pip=null
        compact=null
        preferPopup=true
      }finally{
        opening=false
      }
    }
    const popup=window.open('/companion.html','serverbyte-companion','popup,width=400,height=275')
    if(popup){
      popup.opener=null
      popup.focus()
    }else{
      notify('Allow popups for ServerByte, then choose Float companion again.')
    }
  })
}

if(location.pathname==='/companion.html')mountFloatingCompanion(window)
