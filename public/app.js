const $=id=>document.getElementById(id)
const esc=value=>String(value??'').replace(/[&<>"']/g,ch=>'&#'+ch.charCodeAt(0)+';')
const pct=n=>n==null?'—':Number(n).toFixed(1).replace(/\.0$/,'')+'%'
const bytes=n=>n==null?'—':n>=1e9?(n/1e9).toFixed(1)+' GB':n>=1e6?(n/1e6).toFixed(1)+' MB':Math.round(n/1000)+' KB'
const rate=n=>n<1000?n+' B/s':bytes(n)+'/s'
const age=n=>n>=86400?Math.floor(n/86400)+'d '+Math.floor(n/3600%24)+'h':n>=3600?Math.floor(n/3600)+'h '+Math.floor(n/60%60)+'m':Math.floor(n/60)+'m '+Math.floor(n%60)+'s'
const time=t=>new Date(t).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})
const row=(title,info,end='')=>'<div class="row"><div><b>'+esc(title)+'</b><div class="sub">'+esc(info)+'</div></div>'+end+'</div>'
const tag=(s,cls='')=>'<span class="tag '+cls+'">'+esc(s)+'</span>'
let state, days=1, page, diagnostic, toastTimer, refreshTimer, chartTimer, failures=0
let requestId=0, currentRequest, activeChart
const fragments=new Map()
function update(id,html){
  if(fragments.get(id)===html)return
  fragments.set(id,html)
  $(id).innerHTML=html
}
async function api(path,body,signal){
  const res=await fetch('/api/'+path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store',signal})
  if(res.status===401 && !res.headers.has('WWW-Authenticate')){
    location.replace('/login.html'+location.hash)
    throw Error('Sign in again')
  }
  if(!res.headers.get('Content-Type')?.includes('application/json'))throw Error('Request failed ('+res.status+')')
  const data=await res.json()
  if(!res.ok)throw Error(data.error||'Request failed')
  return data
}
function toast(msg){
  $('toast').textContent=msg
  $('toast').hidden=false
  clearTimeout(toastTimer)
  toastTimer=setTimeout(()=>$('toast').hidden=true,5000)
}
function mode(s){
  const items=Object.values(s.services),v=s.vitals,o=s.settings
  if(v.hostFresh===false)return ['warn','Waiting for host readings']
  if(items.some(i=>i.busy||i.incident.acted&&i.incident.since&&i.incident.until>Date.now()/1000+240))return ['fix','Checking recovery']
  if(v.cpuPercent>=o.cpu)return ['cpu','Working hard']
  if(v.memoryPercent>=o.ram)return ['ram','Memory is filling up']
  if(v.diskPercent>=o.disk)return ['disk','Running out of space']
  if(s.alerts.length||items.some(i=>i.ok===false))return ['warn','Needs attention']
  if(items.some(i=>i.activity.streams))return ['tv','Movie time']
  if(items.some(i=>i.activity.newAssets||i.activity.activeJobs))return ['camera','Sorting photos']
  if(s.recovery.resting||((new Date().getHours()<6||new Date().getHours()>=23)&&v.cpuPercent<10))return ['sleep','Resting']
  return ['coffee','Coffee break']
}
function details(item){
  const info=[item.detail]
  if(['Java status','Bedrock UDP status'].includes(item.detail)){
    const {playersOnline,playersMax,version}=item.activity
    info.push(version?'Version '+version:'Version unavailable')
    info.push(playersOnline==null?'Player count unavailable':playersOnline+'/'+playersMax+' players')
  }
  if(item.ms!=null)info.push(item.ms+' ms')
  const labels={streams:'streams',transcoding:'transcoding',assets:'photos & videos',newAssets:'new',activeJobs:'active jobs',failedJobs:'failed jobs',certificateDays:'days of TLS left',syncFailures:'sync errors',photos:'photos',videos:'videos'}
  for(const [k,v] of Object.entries(item.activity)){
    if(k==='spotifyConfigured')info.push(v?'Spotify configured':'Spotify setup needed')
    if(k==='bitrateBps')info.push((v/1e6).toFixed(1)+' Mb/s transcode bitrate')
    if(k==='tunnelReady')info.push(v?'Tunnel ready':'Tunnel unavailable')
    if(k==='storageBytes')info.push(bytes(v)+' used')
    if(k==='lastSync')info.push('Last sync '+new Date(v*1000).toLocaleString())
    if(k==='lastBackup')info.push('Last successful snapshot '+new Date(v*1000).toLocaleString())
    if(k==='backupAgeSeconds')info.push(age(v)+' ago · Restore unverified')
    if(k==='syncPercent')info.push('Peer '+(v>99.9&&v<100?'<100%':pct(v)))
    if(k==='ageSeconds')info.push('Heartbeat age '+age(v))
    if(k==='jobsUnavailable')info.push('Job stats unavailable')
    if(labels[k])info.push(v+' '+labels[k])
  }
  return info.join(' · ')
}
function serviceStatus(item){
  if(item.maintenance && item.ok==null)return tag('Maintenance')
  if(item.ok==null)return tag('Waiting')
  if(/^(Kopia|Syncthing) /.test(item.detail))return item.ok?tag('OK','good'):tag('Check','bad')
  return item.ok?tag('Online','good'):tag('Failed','bad')
}
function serviceDetails(item){
  const {outageSeconds,lastOutageSeconds}=item.incident
  const info=[details(item)]
  if(item.ok===false && outageSeconds!=null)info.push('Observed outage '+age(outageSeconds))
  if(item.maintenance && item.ok==null && outageSeconds>0)info.push('Observed outage before pause '+age(outageSeconds))
  if(lastOutageSeconds!=null)info.push('Last observed outage '+age(lastOutageSeconds))
  if(item.maintenanceWindow)info.push('Daily maintenance '+item.maintenanceWindow+' server time')
  return info.join(' · ')
}
function driveRow(letter,drive){
  if(drive.total==null || drive.free==null)return row(letter,'Fixed volume unavailable')
  const info=[bytes(drive.free)+' free of '+bytes(drive.total)]
  if(drive.disk!=null)info.push('Physical disk '+drive.disk)
  if(drive.readBps!=null && drive.writeBps!=null){
    info.push('Read '+rate(drive.readBps),'Write '+rate(drive.writeBps))
  }else info.push('Physical disk I/O unavailable')
  if('temperatureC' in drive)info.push(drive.temperatureC==null?'Temperature unavailable':drive.temperatureC+' °C')
  if('failurePredicted' in drive){
    const prediction=drive.failurePredicted
    info.push(prediction==null?'Failure prediction unavailable':prediction?'Failure predicted':'No failure predicted')
  }
  const used=drive.total>0?tag(pct(100*(drive.total-drive.free)/drive.total)+' used',drive.failurePredicted?'bad':''):''
  return row(letter,info.join(' · '),used)
}
const widgets = [
  ['overview', 'Host overview'],
  ['resources', 'Resources'],
  ['services', 'Services'],
]
const widgetDefaults = () => widgets.map(([id]) => ({id, visible: true, wide: true}))
function loadWidgets(){
  const defaults = widgetDefaults()
  try {
    const saved = JSON.parse(localStorage.getItem('serverbyte.dashboard.layout'))
    if(!Array.isArray(saved))return defaults
    const seen = new Set()
    const result = []
    for(const item of saved){
      if(!defaults.some(({id}) => id === item?.id) || seen.has(item.id))continue
      seen.add(item.id)
      result.push({id: item.id, visible: item.visible !== false, wide: item.wide !== false})
    }
    return result.concat(defaults.filter(({id}) => !seen.has(id)))
  } catch {
    return defaults
  }
}
let widgetLayout = loadWidgets()
function renderLayout(){
  widgetLayout.forEach(({id, visible, wide}) => {
    const widget = $('dashboard-widgets').querySelector('[data-widget="'+id+'"]')
    widget.hidden = !visible
    widget.dataset.wide = String(wide)
    $('dashboard-widgets').append(widget)
  })
  const controls = widgetLayout.map(({id, visible, wide}, index) => {
    const title = widgets.find(([key]) => key === id)[1]
    const button = (action, label, disabled = false) => '<button type="button" data-action="'+action+'" aria-label="'+label+' '+title+'"'+(disabled?' disabled':'')+'>'+label+'</button>'
    return '<div class="row" data-control="'+id+'"><div><b>'+title+'</b><div class="sub">'+(wide?'Full width':'Half width')+'</div></div><div class="tools">'+
      button('visible', visible?'Hide':'Show')+button('wide', wide?'Narrow':'Widen')+
      button('up', 'Move up', index===0)+button('down', 'Move down', index===widgetLayout.length-1)+'</div></div>'
  })
  update('widget-controls', controls.join(''))
  $('dashboard-widgets').classList.toggle('all-hidden', widgetLayout.every(widget => !widget.visible))
}
function saveLayout(){
  try {localStorage.setItem('serverbyte.dashboard.layout', JSON.stringify(widgetLayout))}
  catch {toast('This browser could not save the layout.')}
  renderLayout()
}
$('layout').onclick = () => $('layout-panel').showModal()
$('widget-controls').onclick = event => {
  const action = event.target.dataset.action
  if(!action)return
  const id = event.target.closest('[data-control]').dataset.control
  const index = widgetLayout.findIndex(widget => widget.id === id)
  const widget = widgetLayout[index]
  if(action==='visible')widget.visible = !widget.visible
  if(action==='wide')widget.wide = !widget.wide
  if(action==='up' || action==='down'){
    widgetLayout.splice(index, 1)
    widgetLayout.splice(index+(action==='up'?-1:1), 0, widget)
  }
  saveLayout()
  const group = $('widget-controls').querySelector('[data-control="'+id+'"]')
  const same = group.querySelector('[data-action="'+action+'"]:not(:disabled)')
  const focusTarget = same || group.querySelector('button')
  focusTarget.focus()
}
$('reset-layout').onclick = () => {
  widgetLayout = widgetDefaults()
  saveLayout()
}
$('notifications').onclick = () => $('notification-panel').showModal()
function renderNotifications(warnings){
  $('notification-count').hidden = warnings.length === 0
  $('notification-count').textContent = warnings.length
  $('notifications').setAttribute('aria-label', 'Notifications, '+warnings.length+' active')
  update('notification-list', warnings.length?
    '<ul>'+warnings.map(message => '<li>'+esc(message)+'</li>').join('')+'</ul>':
    '<p>No active notifications.</p>')
}
const serviceNames = {
  immich: 'Photo library', jellyfin: 'Media server', minecraft: 'Game server',
  nextcloud: 'Cloud storage', caddy: 'Reverse proxy', cloudflared: 'Cloudflare Tunnel',
  kopia: 'Backup', syncthing: 'File sync', http: 'HTTP check', tcp: 'TCP check',
  heartbeat: 'Heartbeat', tinsel: 'Music service',
}
function launchLink(url, readOnly){
  if(readOnly || typeof url!=='string')return ''
  try {
    const target = new URL(url)
    if(state?.browserLogin && target.hostname===location.hostname && target.origin!==location.origin)return ''
    if(!['http:', 'https:'].includes(target.protocol) || target.username || target.password || target.search || target.hash)return ''
    return '<a class="button" href="'+esc(target.href)+'" target="_blank" rel="noopener noreferrer">Open service ↗</a>'
  } catch {
    return ''
  }
}
function serviceCard(name, item, readOnly){
  const activity = item.activity
  const count = (value, units) => value == null ? '' : value+' '+units
  const stats = {
    immich: [count(activity.photos, 'photos'), count(activity.videos, 'videos'),
             activity.photos==null && activity.videos==null ? count(activity.assets, 'photos & videos') : '',
             count(activity.activeJobs, 'active jobs')],
    jellyfin: [count(activity.streams, 'streams'), count(activity.transcoding, 'transcoding'),
               activity.bitrateBps==null?'':(activity.bitrateBps/1e6).toFixed(1)+' Mb/s transcode bitrate'],
    minecraft: [activity.playersOnline==null?'':activity.playersOnline+'/'+activity.playersMax+' players',
                activity.version?'Version '+activity.version:''],
    cloudflared: [activity.tunnelReady==null?'':activity.tunnelReady?'Tunnel ready':'Tunnel unavailable'],
    syncthing: [activity.syncPercent==null?'':'Peer '+(activity.syncPercent>99.9 && activity.syncPercent<100?'<100%':pct(activity.syncPercent))],
    kopia: [activity.backupAgeSeconds==null?'':'Backup '+age(activity.backupAgeSeconds)+' ago'],
  }
  const chips = [...(Object.hasOwn(stats, item.kind)?stats[item.kind]:[]), item.ms==null?'':item.ms+' ms'].filter(Boolean)
  const label = Object.hasOwn(serviceNames, item.kind)?serviceNames[item.kind]:'Service check'
  return '<div class="service-card"><div class="line"><h3>'+esc(name)+'</h3>'+serviceStatus(item)+'</div><small>'+label+'</small>'+
    (chips.length?'<div class="service-activity">'+chips.map(chip => tag(chip)).join('')+'</div>':'')+
    '<p>'+esc(serviceDetails(item))+'</p>'+launchLink(item.launchUrl, readOnly)+'</div>'
}
function dashboard(s, services, stale){
  const v = s.vitals, o = s.settings
  $('server-name').textContent = o.serverName || 'Home server'
  const description = s.readOnly ? '' : [o.location, o.hardware].filter(Boolean).join(' · ')
  $('server-description').textContent = description
  $('server-description').hidden = !description
  $('server-sff').toggleAttribute('hidden', o.chassis!=='sff')
  $('server-tower').toggleAttribute('hidden', o.chassis==='sff')
  $('dashboard-system').textContent = s.system
  $('dashboard-uptime').textContent = v.uptimeSeconds==null?'Unavailable':age(v.uptimeSeconds)
  const observed = services.filter(([,item]) => !item.maintenance && typeof item.ok === 'boolean')
  const failed = observed.filter(([,item]) => item.ok === false).length
  $('dashboard-checks').textContent = services.length ?
    stale?'Stale':observed.length ? (observed.length-failed)+' of '+observed.length+' passing' : 'Waiting' :
    'None configured'
  const resources = [
    ['Processor', v.cpuPercent, o.cpu, 'CPU usage'],
    ['Memory', v.memoryPercent, o.ram, v.memoryTotal==null?'Total unavailable':bytes(v.memoryTotal)+' total'],
    ['Storage', v.diskPercent, o.disk, v.diskFree==null?'Free space unavailable':bytes(v.diskFree)+' free'],
  ]
  const fresh = v.hostFresh!==false && resources.every(([,value,limit]) => Number.isFinite(value) && Number.isFinite(limit))
  const overLimit = resources.filter(([,value,limit]) => value!=null && value>=limit).length
  const score = fresh && !stale && (!services.length || s.lastCheck)?
    100-10*overLimit-(observed.length ? Math.round(30*failed/observed.length) : 0) : null
  $('health-score').textContent = score==null?'—':score+'/100'
  $('score-ring').style.setProperty('--score', (score??0)+'%')
  $('score-ring').classList.toggle('has-risk', score!=null && score<100)
  $('health-message').textContent = score==null?'Waiting for fresh readings.':
    overLimit+' resource limit'+(overLimit===1?'':'s')+' reached · '+failed+' failed out of '+observed.length+' completed checks'
  update('dashboard-resources', resources.map(([name,value,limit,sub]) => {
    const measured = Number.isFinite(value) && v.hostFresh!==false
    return '<div><small>'+name+'</small><div class="metric">'+pct(measured?value:null)+'</div>'+
      '<div class="track" aria-hidden="true"><i style="width:'+(measured?Math.max(0,Math.min(value,100)):0)+'%"></i></div>'+
      '<div class="sub">'+esc(sub)+(measured && value>=limit?' · At alert limit':'')+'</div></div>'
  }).join(''))
  update('dashboard-services', services.map(([name,item]) => serviceCard(name,item,s.readOnly)).join('')||'<p>No checks configured.</p>')
}
function render(){
  const s=state,v=s.vitals,o=s.settings,p=s.progress,services=Object.entries(s.services)
  const stale=s.lastCheck&&Date.now()/1000-s.lastCheck>90
  const pending=new Set(s.unconfirmedAlerts)
  const warnings=[...s.alerts.map(a=>pending.has(a)?a+' (awaiting reading)':a),...services.filter(([,i])=>i.incident.since).map(([n])=>n+' incident')]
  if(v.hostFresh===false)warnings.unshift('Host readings unavailable or stale')
  if(!s.persisted)warnings.push('History write failed')
  if(stale)warnings.push('Service checks are stale')
  const serviceWarnings = services.filter(([,item]) => item.ok === false && !item.maintenance && !item.incident.since)
    .map(([name]) => name+' check failed')
  renderNotifications([...new Set([...warnings, ...serviceWarnings])])
  $('warning').hidden=!warnings.length
  $('warning').textContent=warnings.join(' · ')
  $('live').textContent=warnings.length?'Needs attention':'● Connected'
  $('live').className='tag '+(warnings.length?'bad':'good')
  document.body.dataset.theme=o.theme
  $('system').textContent=' · '+s.system
  if(page==='dashboard')dashboard(s, services, stale)
  if(page==='pet'){
    const [action,mood]=mode(s)
    if(document.activeElement!==$('theme'))$('theme').value=o.theme
    $('eyebrow').textContent=s.system.toUpperCase()+'  /  '+(v.uptimeSeconds==null?'UPTIME UNKNOWN':'UP '+age(v.uptimeSeconds).toUpperCase())
    $('greeting').textContent=o.name+'’s '+({winter:'snow village',spring:'blossom garden',summer:'beach',autumn:'woodland',city:'server room'})[o.theme]
    $('mood').textContent=mood
    $('level').textContent='Lv '+(1+Math.floor(p.xp/60))+' · '+p.xp+' XP'
    scene.set(o,action)
    $('scene').setAttribute('aria-label',o.theme+' · '+o.name+' · '+mood)
    const metrics=[['Processor',v.cpuPercent,'CPU'],['Memory',v.memoryPercent,bytes(v.memoryTotal)+' total'],['Storage',v.diskPercent,bytes(v.diskFree)+' free']]
    $('cards').innerHTML=metrics.map(([n,value,sub])=>'<article><small>'+n.toUpperCase()+'</small><div class="metric">'+pct(value)+'</div><div class="track"><i style="width:'+(value||0)+'%"></i></div><div class="sub">'+sub+'</div></article>').join('')+
      '<article><small>NETWORK</small><div class="metric">↓ '+bytes(s.network[0])+'/s</div><div class="sub">↑ '+bytes(s.network[1])+'/s · All interfaces</div></article>'
    update('services',services.map(([n,i])=>row(n,details(i),serviceStatus(i))).join('')||'<p>No checks configured.</p>')
    if(!s.readOnly){
      update('notes',s.notes.map(i=>'<div class="row"><span>'+esc(i.text)+'</span><time>'+time(i.time)+'</time></div>').join(''))
      $('pokes').textContent=s.pokes+(s.pokes===1?' pet':' pets')
    }
    $('streak').textContent=age(p.streak)+' healthy'
    update('medals',[['First hello',s.pokes],['One hour healthy',p.streak>=3600],['First rescue',p.rescues],['100 XP',p.xp>=100]].map(([title,won])=>tag((won?'✓ ':'')+title,won?'won':'')).join(''))
  }
  if(page==='monitor'){
    renderSystem(s.localHardware)
    $('windows-storage').hidden=s.system!=='Windows'
    if(s.system==='Windows'){
      update('drives',Object.entries(s.drives||{}).map(([letter,drive])=>driveRow(letter,drive)).join('')||'<p>Drive readings unavailable.</p>')
    }
    update('checks',services.map(([n,i])=>row(n,serviceDetails(i),serviceStatus(i))).join('')||'<p>No checks configured.</p>')
    if(!s.readOnly){
      $('docker').textContent=s.docker
      update('containers',Object.entries(s.containers).map(([n,i])=>row(n,[i.status,i.cpu&&'CPU '+i.cpu,i.memory&&'RAM '+i.memory,i.network&&'Net '+i.network].filter(Boolean).join(' · '),tag(i.state,i.state==='running'?'good':''))).join('')||'<p>No container readings.</p>')
      update('peers',Object.entries(s.peers).map(([n,i])=>row(n,i?'CPU '+pct(i.cpu)+' · RAM '+pct(i.ram)+' · Disk '+pct(i.disk)+' · '+i.services+' online':'Unavailable')).join('')||'<p>Add local forwarded ports in home.json to monitor other servers.</p>')
      const kwh=o.watts*168/1000
      $('cost').textContent=o.watts&&o.tariff?kwh.toFixed(2)+' kWh · £'+(kwh*o.tariff/100).toFixed(2)+' per week at '+o.watts+' W and '+o.tariff+'p/kWh.':'Enter average power and your tariff for a weekly estimate.'
    }
  }
  if(page==='developer'){
    $('security-panel').hidden=!s.securityEvents
    update('security-list',(s.securityEvents||[]).map(e=>row(e.event.replaceAll('-',' '),e.scope+' · '+(e.role||'—'),esc(new Date(e.at*1000).toLocaleString()))).join('')||'<p>No browser events yet.</p>')
    $('checked').textContent=s.lastCheck?'Checked '+time(s.lastCheck*1000):'Starting'
    let actions=services.map(([n,i])=>{
      const r=i.incident
      const cooldown=Math.max(0,Math.ceil((r.until||0)-Date.now()/1000))
      return row(n+' · '+i.policy,details(i)+(r.since?' · '+r.fails+' failures · '+r.attempts+'/2 attempts':'')+(cooldown?' · wait '+age(cooldown):''),i.eligible?'<button data-recover="'+esc(n)+'">Review recovery</button>':tag(i.busy?'Working':r.since?'Incident':i.ok?'Online':'Checking'))
    }).join('')
    if($('actions').innerHTML!==actions)$('actions').innerHTML=actions
    $('daily').textContent=s.daily?s.daily.join(' · '):'Collecting first samples…'
    $('ask').elements.question.hidden=!s.model
    $('ask').querySelector('button').textContent=s.model?'Ask local AI':'Generate current report'
    $('demo').disabled=s.demo.active
    $('worker').textContent=s.recovery.message+' Demo '+s.demo.status+' · '+s.demo.queued+' queued.'
    update('queue',s.demo.completed.map(i=>row(i.job,i.result)).join(''))
    $('reportLink').hidden=!diagnostic?.reportAvailable
    $('trigger').textContent=diagnostic?.trigger?.status&&diagnostic.trigger.status!=='disabled'?'Trigger.dev · '+diagnostic.trigger.status+' '+(diagnostic.trigger.summary||''):''
    renderEvents()
  }
}
function renderEvents(){
  const filter=$('filter').value
  const all=filter==='pet'?[]:(state?.events||[]).map(([t,...a])=>[t*1000,...a])
  if(filter!=='home')for(const e of diagnostic?.events||[])all.push([Date.parse(e.time),e.source,e.title,e.detail])
  update('events',all.sort((a,b)=>b[0]-a[0]).map(([t,n,title,d])=>row(n+' · '+title,d,'<time>'+new Date(t).toLocaleString()+'</time>')).join('')||'<p>No matching events yet.</p>')
}
function renderSystem(info){
  $('system-details').hidden=!info
  if(!info){update('sensors','');return}
  let text=row('Logical processors',info.cores??'Unavailable','')
  if(info.tempEnabled)text+=row('CPU temperature','Hottest supported sensor',info.temperature==null?'Unavailable':esc(info.temperature)+' °C')
  if(info.processEnabled){
    if(!info.top)text+='<p>Process samples unavailable. Check the optional psutil dependency.</p>'
    else for(const metric of ['cpu','memory']){
      text+='<h3>'+(metric==='cpu'?'Highest CPU use':'Largest working sets')+'</h3>'
      text+=info.top[metric].map(p=>row(p.name,'',metric==='cpu'?pct(p.cpu):bytes(p.memory))).join('')
    }
  }
  update('sensors',text)
}
function renderTrends(data){
  if(!data){update('trend','<p>Usage unavailable</p>');return}
  const comparison=a=>a?.[0]?a.slice(1).map(pct).join(' · ')+' ('+a[0]+' samples)':'Unavailable'
  const transfer=data.covered?'↓ '+bytes(data.received)+' ↑ '+bytes(data.sent):'Unavailable'
  update('trend',row('Estimated network traffic',age(data.covered)+' observed · excludes gaps',transfer)+
    row('Current averages','CPU · Memory · Storage',comparison(data.current))+
    row('Previous equal period','CPU · Memory · Storage',comparison(data.previous))+
    row('Estimated time to full','Data volume · up to 7 days of hourly observations',data.daysLeft==null?'No sustained growth or insufficient history':data.daysLeft+' days'))
}
async function charts(){
  clearTimeout(chartTimer)
  activeChart?.abort()
  if(document.hidden || page!=='monitor')return
  const controller=activeChart=new AbortController()
  const selected=days, live=selected==='live'
  $('live-range').hidden=!live
  $('history-availability').hidden=live
  $('trend-panel').hidden=live
  if(!live)update('trend','<p>Loading usage…</p>')
  let h
  try {h=await api('history?days='+selected,null,controller.signal)}
  catch(e){
    if(!controller.signal.aborted){
      $('charts').textContent='Charts unavailable. Retrying…'
      if(!live){update('trend','<p>Usage unavailable</p>');toast(e.message)}
    }
    return
  }
  finally{
    if(activeChart===controller && !document.hidden && page==='monitor')chartTimer=setTimeout(charts,live?2000:60000)
  }
  if(activeChart!==controller || page!=='monitor' || document.hidden || selected!==days)return
  const short={'5m':300,'15m':900,'1h':3600}[selected]
  const end=live?0:Date.now()/1000, start=live?-60:end-(short||selected*86400)
  const range=live?'the last minute':short?selected:selected+(selected===1?' day':' days')
  const date=t=>live?Math.round(-t)+'s ago':short||days===1?time(t*1000):new Date(t*1000).toLocaleDateString()
  $('charts').innerHTML=['CPU','Memory','Storage','Network'].map((name,index)=>{
    const sets=index===3?[4,5]:[index+1]
    const max=index===3?Math.max(1000,...h.points.flatMap(p=>[p[4],p[5]])):100
    const format=v=>index===3?bytes(v)+'/s':pct(v)
    const lines=sets.map((j,k)=>{
      const color=k?'#e17c34':'var(--blue)'
      let prev=null,d='',dots=''
      for(const p of h.points){
        if(p[j]==null){prev=null;continue}
        const x=4+392*(p[0]-start)/(end-start),y=114-108*p[j]/max
        d+=(prev===null || p[0]-prev>(live?4.5:short?45:selected*490)?'M':'L')+x+' '+y+' '
        prev=p[0]
        dots+='<circle cx="'+x+'" cy="'+y+'" r="2" fill="'+color+'"><title>'+date(p[0])+' · '+format(p[j])+'</title></circle>'
      }
      return '<path d="'+d+'" fill="none" stroke-width="2" stroke="'+color+'"/>'+dots
    }).join('')
    const latest=h.points.at(-1)
    const values=sets.map(j=>format(live && latest?.[0]<-5?null:latest?.[j])).join(' ↑ ')
    return '<article><div class="line"><h2>'+name+'</h2><span>'+(index===3?'↓ ':'')+values+'</span></div><svg viewBox="0 0 400 120" role="img" aria-label="'+name+' over '+range+'"><path d="M0 6H400 M0 60H400 M0 114H400" stroke="#dbe3ec"/>'+lines+'</svg><div class="axis"><span>'+date(start)+'</span><span>Scale 0 – '+format(max)+'</span><span>Now</span></div></article>'
  }).join('')
  if(live)return
  renderTrends(h.insights)
  update('availability',Object.entries(h.availability).map(([name,r])=>row(name,r.count+' checks · '+(r.latency==null?'No response':r.latency+' ms average'),tag(r.percent+'%',r.percent===100?'good':''))).join('')||'<p>Waiting for checks…</p>')
}
async function refresh(){
  clearTimeout(refreshTimer)
  currentRequest?.abort()
  const id=++requestId
  if(document.hidden)return
  const view=page, controller=currentRequest=new AbortController()
  const timeout=setTimeout(()=>controller.abort(),12000)
  try{
    const next=await api('state?view='+(view==='dashboard'?'pet':view),null,controller.signal)
    if(id!==requestId)return
    document.body.dataset.access=next.readOnly?'viewer':'admin'
    $('logout').hidden=!next.browserLogin
    $('viewer').hidden=!next.readOnly
    if(next.readOnly && $('preferences').open)$('preferences').close()
    if(next.readOnly && view==='developer'){
      navigate()
      return
    }
    const diagnostics=view==='developer'?await api('diagnostics',null,controller.signal):null
    if(id!==requestId)return
    state=next
    diagnostic=diagnostics
    render()
    if(location.hash==='#settings'){
      window.history.replaceState(null,'','#dashboard')
      if(next.readOnly)toast('Settings require local administrator access.')
      else prefs()
    }
    failures=0
  }catch(error){
    if(id!==requestId)return
    failures=Math.min(4,failures+1)
    $('live').textContent='Offline'
    $('live').className='tag bad'
    $('warning').hidden=false
    $('warning').textContent='Readings may be stale. '+error.message
    $('health-score').textContent='—'
    $('score-ring').style.setProperty('--score', '0%')
    $('health-message').textContent='Waiting for fresh readings.'
    renderNotifications(['Connection to ServerByte lost.'])
  }finally{
    clearTimeout(timeout)
    if(id===requestId && !document.hidden){
      let normal=5000
      if(view==='monitor')normal=state?.docker==='Checking'?2000:15000
      if(view==='developer' && state?.demo?.active)normal=1000
      refreshTimer=setTimeout(refresh,failures?Math.min(60000,5000*2**failures):normal)
    }
  }
}
function syncView(){
  scene.visible(page==='pet' && !document.hidden)
  clearTimeout(chartTimer)
  activeChart?.abort()
  if(page==='monitor' && !document.hidden)charts()
  refresh()
}
function navigate(){
  page=['pet','monitor','developer'].includes(location.hash.slice(1))?location.hash.slice(1):'dashboard'
  if(page==='developer' && document.body.dataset.access==='viewer'){
    window.history.replaceState(null,'','#dashboard')
    page='dashboard'
  }
  document.querySelectorAll('main section').forEach(s=>s.hidden=s.id!==page)
  document.querySelectorAll('nav a').forEach(a=>{
    const active=a.hash==='#'+page
    a.classList.toggle('active',active)
    if(active)a.setAttribute('aria-current','page')
    else a.removeAttribute('aria-current')
  })
  syncView()
  window.scrollTo(0,0)
}
async function submit(path,body={}){
  if(document.body.dataset.access!=='admin')return
  try{
    const result=await api(path,body)
    if(result.message&&path!=='ask')toast(result.message)
    await refresh()
    return result
  }catch(error){toast(error.message)}
}
$('period').onclick=e=>{
  if(!e.target.dataset.days)return
  days=Number(e.target.dataset.days)||e.target.dataset.days
  $('charts').textContent='Loading charts…'
  document.querySelectorAll('[data-days]').forEach(b=>b.classList.toggle('primary',b.dataset.days===String(days)))
  charts().catch(err=>toast(err.message))
}
$('theme').onchange=e=>submit('settings',{theme:e.target.value})
$('poke').onclick=()=>{scene.pat();submit('poke')}
$('demo').onclick=()=>submit('demo')
$('light').onclick=e=>e.target.textContent=scene.daylight()
$('weather').onclick=e=>{
  const on=scene.weather()
  e.currentTarget.textContent=on?'Motion on':'Motion off'
  e.currentTarget.setAttribute('aria-pressed',String(on))
}
$('full').onclick=async()=>{
  try{if(document.fullscreenElement)await document.exitFullscreen();else await $('world').requestFullscreen()}
  catch{toast('Full screen is unavailable in this browser.')}
}
document.onfullscreenchange=()=>$('full').textContent=document.fullscreenElement?'Exit':'Full screen'
$('filter').onchange=renderEvents
$('actions').onclick=event=>{
  const name=event.target.dataset.recover
  if(name&&confirm('Start the stopped container or restart the running container for '+name+'? Active sessions may be interrupted.'))submit('recover',{name,confirm:true})
}
$('ask').onsubmit=async e=>{
  e.preventDefault()
  $('answer').textContent='Preparing report…'
  const result=await submit('ask',{question:$('ask').elements.question.value||'Summarise server health.'})
  $('answer').textContent=result?.message||'Report unavailable.'
}
function prefs(){
  if(!state || document.body.dataset.access!=='admin')return
  const fields=$('prefs').elements
  fields.hat.innerHTML=Object.entries(state.hats).map(([n,x])=>'<option value="'+n+'" '+(x>state.progress.xp?'disabled':'')+'>'+n+' · '+x+' XP</option>').join('')
  for(const [k,v] of Object.entries(state.settings))if(fields.namedItem(k))fields.namedItem(k).value=v
  $('preferences').showModal()
}
$('edit').onclick=prefs
document.querySelectorAll('.limits').forEach(b=>b.onclick=prefs)
$('cancel').onclick=()=>$('preferences').close()
$('prefs').onsubmit=async e=>{
  e.preventDefault()
  const data=Object.fromEntries(new FormData(e.target))
  for(const k of ['cpu','ram','disk','watts','tariff'])data[k]=Number(data[k])
  for(const k of ['serverName','location','hardware','chassis'])if(!(k in state.settings))delete data[k]
  if(await submit('settings',data))$('preferences').close()
  else alert('Could not save changes. Check the fields and try again.')
}
$('logout').onclick=async()=>{
  try{
    const result=await fetch('/api/logout',{method:'POST'})
    if(result.status===204){location.replace('/login.html');return}
  }catch{}
  toast('Sign out failed. Please try again.')
}
window.onhashchange=navigate
document.addEventListener('visibilitychange',syncView)
renderLayout()
navigate()
