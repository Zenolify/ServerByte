const $=id=>document.getElementById(id)
const esc=value=>String(value??'').replace(/[&<>"']/g,ch=>'&#'+ch.charCodeAt(0)+';')
const pct=n=>n==null?'—':Number(n).toFixed(1).replace(/\.0$/,'')+'%'
const bytes=n=>n==null?'—':n>=1e9?(n/1e9).toFixed(1)+' GB':n>=1e6?(n/1e6).toFixed(1)+' MB':Math.round(n/1000)+' KB'
const rate=n=>n<1000?n+' B/s':bytes(n)+'/s'
const age=n=>n>=86400?Math.floor(n/86400)+'d '+Math.floor(n/3600%24)+'h':n>=3600?Math.floor(n/3600)+'h '+Math.floor(n/60%60)+'m':Math.floor(n/60)+'m '+Math.floor(n%60)+'s'
const time=t=>new Date(t).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'})
const row=(title,info,end='')=>'<div class="row"><div><b>'+esc(title)+'</b><div class="sub">'+esc(info)+'</div></div>'+end+'</div>'
const tag=(s,cls='')=>'<span class="tag '+cls+'">'+esc(s)+'</span>'
let state, days=1, page, toastTimer, refreshTimer, chartTimer, failures=0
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
const scene=createCompanionScene($('scene'))
const companionReaction=createCompanionReaction()
installCompanionControls(scene,toast)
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
const dashboardStyle = initDashboardPersonalization({$, esc, update, toast})
dashboardStyle.onIconChange(() => {
  if(state)renderShortcuts(Object.entries(state.services),state.readOnly)
  portal.renderSearch()
})
$('notifications').onclick = () => $('notification-panel').showModal()
let currentNotices=[]
$('notice-filter').onchange=()=>renderNotifications(currentNotices)
function renderNotifications(warnings){
  currentNotices=warnings
  const filter=$('notice-filter').value
  const shown=warnings.filter(item=>filter==='all'||(filter==='services')===/incident$|check failed$|certificate expires/i.test(item))
  $('notification-count').hidden = warnings.length === 0
  $('notification-count').textContent = warnings.length
  $('notifications').setAttribute('aria-label', 'Notifications, '+warnings.length+' active')
  update('notification-list', shown.length?
    '<ul>'+shown.map(message => '<li>'+esc(message)+'</li>').join('')+'</ul>':
    (warnings.length?'<p>No matching alerts.</p>':'<p>No active notifications.</p>'))
}
const serviceNames = {
  immich: 'Photo library', jellyfin: 'Media server', minecraft: 'Game server',
  nextcloud: 'Cloud storage', caddy: 'Reverse proxy', cloudflared: 'Cloudflare Tunnel',
  kopia: 'Backup', syncthing: 'File sync', http: 'HTTP check', tcp: 'TCP check',
  heartbeat: 'Heartbeat', tinsel: 'Music service',
}
const pinsKey='serverbyte.dashboard.pins'
function loadPins(){
  try{
    const saved=JSON.parse(localStorage.getItem(pinsKey))
    if(Array.isArray(saved))return new Set(saved.filter(name=>typeof name==='string'))
  }catch{}
  return new Set()
}
let pins=loadPins()
const expandedServices=new Set()
let serviceDetailsAvailable=true
function launchLink(url, readOnly, label='Open service', icon=''){
  if(readOnly || typeof url!=='string')return ''
  try {
    const target = new URL(url)
    if(state?.browserLogin && target.hostname===location.hostname && target.origin!==location.origin)return ''
    if(!['http:', 'https:'].includes(target.protocol) || target.username || target.password || target.search || target.hash)return ''
    return '<a class="button" href="'+esc(target.href)+'" target="_blank" rel="noopener noreferrer">'+icon+esc(label)+' ↗</a>'
  } catch {
    return ''
  }
}
function pinButton(name){
  const pinned=pins.has(name)
  return '<button type="button" data-pin="'+esc(name)+'" aria-label="'+(pinned?'Unpin ':'Pin ')+esc(name)+'">'+
    (pinned?'Unpin':'Pin to home')+'</button>'
}
function renderShortcuts(services, readOnly){
  expandedServices.clear()
  if(!readOnly){
    for(const drilldown of $('dashboard-services').querySelectorAll('.service-drilldown[open]')){
      expandedServices.add(drilldown.dataset.service)
    }
  }
  const byName=new Map(services)
  const links=[]
  if(!readOnly)for(const name of pins){
    const link=launchLink(byName.get(name)?.launchUrl,readOnly,name,dashboardStyle.icon(name,byName.get(name)?.kind))
    if(link)links.push('<div class="pinned-service">'+link+pinButton(name)+'</div>')
  }
  update('quick-links',links.join(''))
  $('quick-access').hidden=!links.length
  update('dashboard-services', services.map(([name,item]) => serviceCard(name,item,readOnly)).join('')||'<p>No checks configured.</p>')
}
document.addEventListener('click',event=>{
  const button=event.target.closest('button[data-pin]')
  if(!button || !state || state.readOnly)return
  const name=button.dataset.pin
  if(!launchLink(state.services[name]?.launchUrl,false))return
  const next=new Set(pins)
  if(next.has(name))next.delete(name)
  else next.add(name)
  try{localStorage.setItem(pinsKey,JSON.stringify([...next]))}
  catch{return toast('Allow browser storage to save shortcuts.')}
  pins=next
  renderShortcuts(Object.entries(state.services),false)
  portal.renderSearch()
  toast(next.has(name)?'Pinned to Shortcuts':'Shortcut removed')
})
const uptimeHour = new Intl.DateTimeFormat(undefined, {
  month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'
})
const uptimeLabels = new Map()
function serviceUptime(history){
  if(!history)return {overview:'', detail:''}
  let hours=uptimeLabels.get(history.start)
  if(!hours){
    hours=Array.from({length:24}, (_,index) => uptimeHour.format((history.start + index * 3600) * 1000))
    uptimeLabels.clear()
    uptimeLabels.set(history.start,hours)
  }
  let passed=0, total=0
  const results=history.buckets.map((bucket,index) => {
    let status='gap', result='No checks'
    if(bucket){
      const [successes,checks]=bucket
      passed+=successes
      total+=checks
      status=successes===checks?'pass':successes===0?'fail':'mixed'
      result=successes+' of '+checks+' checks passed'
    }
    return {status, label:esc(hours[index]+' · '+result)}
  })
  const buckets=results.map(({status,label}) =>
    '<span class="uptime-bucket" data-status="'+status+'" role="img" aria-label="'+label+'" title="'+label+'"></span>').join('')
  const summary=total?passed+' of '+total+' checks passed':'No checks recorded'
  return {
    overview:'<div class="service-uptime"><span>Last 24 hours · '+summary+'</span>'+
      '<div class="uptime-buckets" role="group" aria-label="Hourly check results">'+buckets+'</div></div>',
    detail:'<div class="uptime-legend">Green means all checks passed, red means all failed, and amber means mixed results. Gaps mean no checks were recorded.</div>'+
      '<ol class="uptime-history-list" aria-label="Last 24 hours by hour">'+results.map(({label}) => '<li>'+label+'</li>').join('')+'</ol>',
  }
}
function serviceDrilldown(name,item,historyDetail){
  const a=item.activity
  const metrics={
    immich: [['New assets',a.newAssets],['Active jobs',a.activeJobs],['Failed jobs',a.failedJobs]],
    jellyfin: [['Active streams',a.streams],['Transcoding streams',a.transcoding],
      ['Transcode bitrate',Number.isFinite(a.bitrateBps)?(a.bitrateBps/1e6).toFixed(1)+' Mb/s':null]],
    minecraft: [['Player slots available',Number.isFinite(a.playersMax) && Number.isFinite(a.playersOnline)?
      Math.max(0,a.playersMax-a.playersOnline):null],['Player capacity',a.playersMax]],
    nextcloud: [['Storage used',Number.isFinite(a.storageBytes)?bytes(a.storageBytes):null],
      ['Sync errors',a.syncFailures],['Last sync',Number.isFinite(a.lastSync)?new Date(a.lastSync*1000).toLocaleString():null]],
    caddy: [['TLS certificate days remaining',a.certificateDays]],
    cloudflared: [['Tunnel status',a.tunnelReady==null?null:a.tunnelReady?'Ready':'Unavailable']],
    syncthing: [['Peer completion',Number.isFinite(a.syncPercent)?(a.syncPercent>99.9 && a.syncPercent<100?'<100%':pct(a.syncPercent)):null]],
    kopia: [['Last successful snapshot',Number.isFinite(a.lastBackup)?new Date(a.lastBackup*1000).toLocaleString():null]],
    heartbeat: [['Heartbeat age',Number.isFinite(a.ageSeconds)?age(a.ageSeconds):null]],
    tinsel: [['Spotify configuration',a.spotifyConfigured==null?null:a.spotifyConfigured?'Configured':'Setup needed']],
  }
  const rows=(Object.hasOwn(metrics,item.kind)?metrics[item.kind]:[])
    .filter(([,value])=>value!=null)
    .map(([label,value])=>'<div><dt>'+label+'</dt><dd>'+esc(value)+'</dd></div>').join('')
  if(!rows && !historyDetail)return ''
  return '<details class="service-drilldown" data-service="'+esc(name)+'"'+(expandedServices.has(name)?' open':'')+'>'+
    '<summary>Service details</summary>'+(rows?'<dl>'+rows+'</dl>':'')+historyDetail+'</details>'
}
function serviceCard(name, item, readOnly){
  const link=launchLink(item.launchUrl,readOnly)
  const showDrilldown=!readOnly && serviceDetailsAvailable
  const history=serviceUptime(showDrilldown?item.uptimeHistory:null)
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
  return '<div class="service-card"><div class="line"><h3>'+dashboardStyle.icon(name,item.kind)+esc(name)+'</h3>'+serviceStatus(item)+'</div><small>'+label+'</small>'+
    (chips.length?'<div class="service-activity">'+chips.map(chip => tag(chip)).join('')+'</div>':'')+
    '<p>'+esc(serviceDetails(item))+'</p>'+history.overview+(link?'<div class="service-links">'+link+pinButton(name)+'</div>':'')+
    (showDrilldown?serviceDrilldown(name,item,history.detail):'')+'</div>'
}
// A bounded browser-only trace uses existing dashboard refreshes. Gaps stay visible.
const resourceTrail=[]
window.addEventListener('serverbyte:disconnected',()=>{
  resourceTrail.length=0
  serviceDetailsAvailable=false
  expandedServices.clear()
  for(const detail of $('dashboard-services').querySelectorAll('.service-drilldown, .service-uptime'))detail.remove()
  fragments.delete('dashboard-services')
})
function sparkline(index){
  if(resourceTrail.length<2)return ''
  let path='', pen='M', last=0
  resourceTrail.forEach(([stamp,values],i)=>{
    const y=values[index]
    if(!Number.isFinite(y)){pen='M';return}
    if(stamp-last>60000)pen='M'
    path+=pen+(30-resourceTrail.length+i)*5+' '+(29-0.27*Math.min(100,Math.max(0,y))).toFixed(1)+' '
    pen='L'
    last=stamp
  })
  return '<svg class="resource-trail" aria-hidden="true" viewBox="0 0 150 32" preserveAspectRatio="none"><path fill="none" stroke="currentColor" stroke-width="1.8" d="'+path+'"/></svg>'
}
function dashboard(s, services, stale){
  const summary = $('update-summary')
  const info = s.updates
  summary.hidden = !info
  summary.textContent = info ? [
    'ServerByte ' + info.current, info.channel, info.state.replaceAll('-', ' '),
    info.latest && 'Latest ' + info.latest, 'Manage in Update Centre on the server'
  ].filter(Boolean).join(' · ') : ''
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
  const stamp=Date.now()
  if(!resourceTrail.length || stamp-resourceTrail.at(-1)[0]>=1000){
    resourceTrail.push([stamp,resources.map(([,value])=>v.hostFresh===false?null:value)])
    if(resourceTrail.length>30)resourceTrail.shift()
  }
  update('dashboard-resources', resources.map(([name,value,limit,sub],index) => {
    const measured = Number.isFinite(value) && v.hostFresh!==false
    return '<div><small>'+name+'</small><div class="metric">'+pct(measured?value:null)+'</div>'+
      '<div class="track" aria-hidden="true"><i style="width:'+(measured?Math.max(0,Math.min(value,100)):0)+'%"></i></div>'+sparkline(index)+
      '<div class="sub">'+esc(sub)+(measured && value>=limit?' · At alert limit':'')+'</div></div>'
  }).join(''))
  dashboardStyle.syncServices(services)
  if(!s.readOnly){
    const peers = Object.entries(s.peers || {})
    const metric = (label,value) => '<div><dt>'+label+'</dt><dd>'+pct(Number.isFinite(value)?value:null)+'</dd></div>'
    const hostReadable = v.hostFresh!==false
    const local = {cpu:hostReadable?v.cpuPercent:null, ram:hostReadable?v.memoryPercent:null,
      disk:hostReadable?v.diskPercent:null, services:stale || (services.length && !observed.length)?null:observed.length-failed}
    const peerCard = (name, info, here = false) =>
      '<div class="peer-card"><div class="line"><h3>'+esc(name)+'</h3>'+
      (here?tag('This server'):tag(info?'Reporting':'Unavailable',info?'good':''))+'</div>'+
      (info?'<dl class="peer-metrics">'+
        metric('CPU',info.cpu)+metric('Memory',info.ram)+metric('Disk',info.disk)+
        '<div><dt>Online checks</dt><dd>'+esc(Number.isFinite(info.services)?info.services:'—')+'</dd></div></dl>':'')+'</div>'
    update('dashboard-peers',peerCard(o.serverName || 'Home server',local,true)+
      peers.map(([name,info]) => peerCard(name,info)).join(''))
    $('dashboard-no-peers').hidden = peers.length>0
  }
  renderShortcuts(services,s.readOnly)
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
  for(const [name,item] of services){
    const days=item.activity?.certificateDays
    if(Number.isFinite(days)&&days<=14)serviceWarnings.push(name+' · Certificate expires in '+days+' days')
  }
  renderNotifications([...new Set([...warnings, ...serviceWarnings])])
  $('warning').hidden=!warnings.length
  $('warning').textContent=warnings.join(' · ')
  $('live').textContent=warnings.length?'Needs attention':'● Connected'
  $('live').className='tag '+(warnings.length?'bad':'good')
  document.body.dataset.theme=o.theme
  $('system').textContent=' · '+s.system
  if(page==='dashboard')dashboard(s, services, stale)
  if(page==='pet'){
    const [action,mood]=companionReaction(s)
    if(document.activeElement!==$('theme'))$('theme').value=o.theme
    $('eyebrow').textContent=s.system.toUpperCase()+'  /  '+(v.uptimeSeconds==null?'UPTIME UNKNOWN':'UP '+age(v.uptimeSeconds).toUpperCase())
    $('greeting').textContent=o.name+'’s '+(companionThemes[o.theme]||companionThemes.winter)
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
    update('medals',[['First hello',s.pokes],['One hour healthy',p.streak>=3600],['First rescue',p.rescues],['100 XP',p.xp>=100],...uptimeMedals.map(([seconds,title])=>[title,p.uptimeMilestone>=seconds])].map(([title,won])=>tag((won?'✓ ':'')+title,won?'won':'')).join(''))
  }
  if(page==='monitor'){
    renderSystem(s.localHardware)
    $('windows-storage').hidden=s.system!=='Windows'
    if(s.system==='Windows'){
      update('drives',Object.entries(s.drives||{}).map(([letter,drive])=>driveRow(letter,drive)).join('')||'<p>Drive readings unavailable.</p>')
    }
    update('checks',services.map(([n,i])=>row(n,serviceDetails(i),serviceStatus(i))).join('')||'<p>No checks configured.</p>')
    if(!s.readOnly){
      const containerRows=Object.entries(s.containers)
      const peerRows=Object.entries(s.peers)
      $('container-panel').hidden=!containerRows.length && !services.some(([,item])=>item.policy!=='observe')
      $('peer-panel').hidden=!peerRows.length
      $('docker').textContent=s.docker
      update('containers',containerRows.map(([n,i])=>row(n,[i.status,i.cpu&&'CPU '+i.cpu,i.memory&&'RAM '+i.memory,i.network&&'Net '+i.network].filter(Boolean).join(' · '),tag(i.state,i.state==='running'?'good':''))).join(''))
      update('peers',peerRows.map(([n,i])=>row(n,i?'CPU '+pct(i.cpu)+' · RAM '+pct(i.ram)+' · Disk '+pct(i.disk)+' · '+i.services+' online':'Unavailable')).join(''))
      if(lastReport)window.showUsageReport(lastReport,o,days)
      const kwh=o.watts*168/1000
      $('cost').textContent=o.watts&&o.tariff?kwh.toFixed(2)+' kWh · £'+(kwh*o.tariff/100).toFixed(2)+' per week at '+o.watts+' W and '+o.tariff+'p/kWh.':'Enter average power and your tariff for a weekly estimate.'
    }
  }
}
function renderSystem(info){
  $('system-details').hidden=!info
  update('sensors',info?hardwareRows(info):'')
}
function hardwareRows(info){
  let text=row('Logical processors',info.cores??'Unavailable','')
  if(info.tempEnabled)text+=row('CPU temperature','Hottest supported sensor',info.temperature==null?'Unavailable':esc(info.temperature)+' °C')
  if(info.processEnabled){
    if(!info.top)text+='<p>Process samples unavailable. Check the optional psutil dependency.</p>'
    else for(const metric of ['cpu','memory']){
      text+='<h3>'+(metric==='cpu'?'Highest CPU use':'Largest working sets')+'</h3>'
      text+=info.top[metric].map(p=>row(p.name,'',metric==='cpu'?pct(p.cpu):bytes(p.memory))).join('')
    }
  }
  return text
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
let lastReport=null
async function charts(){
  clearTimeout(chartTimer)
  activeChart?.abort()
  if(document.hidden || page!=='monitor')return
  const controller=activeChart=new AbortController()
  const selected=days, live=selected==='live'
  window.showUsageReport(null)
  lastReport=null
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
        d+=(prev===null || p[0]-prev>(live?4.5:short?(h.maxGap||45):selected*490)?'M':'L')+x+' '+y+' '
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
  lastReport=h
  window.showUsageReport(h,state?.settings,selected)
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
    const next=await api('state?view='+view,null,controller.signal)
    if(id!==requestId)return
    if(next.readOnly && state && !state.readOnly)renderShortcuts(Object.entries(next.services),true)
    document.body.dataset.access=next.readOnly?'viewer':'admin'
    dashboardStyle.setAccess(!next.readOnly, next.layoutScope)
    window.management4?.setEnabled(!next.readOnly && view==="dashboard",next.layoutScope)
    window.serverByteAdminTools?.setEnabled(!next.readOnly)
    window.remoteAccess?.setEnabled(!next.readOnly)
    window.serverByteAccounts?.setEnabled(!next.readOnly, next.browserAccounts===true)
    window.reportAccess?.(!next.readOnly?'admin':next.role==='operator'?'operator':null)
    window.renderIntelligence(next.intelligence)
    $('logout').hidden=!next.browserLogin
    $('viewer').hidden=!next.readOnly
    $('viewer').textContent=next.role==='operator'?'Operator · Read-only':'Read-only'
    if(next.readOnly && $('preferences').open)$('preferences').close()
    if(next.readOnly && view==='diagnostics'){
      navigate()
      return
    }
    const diagnostics=view==='diagnostics'?await api('diagnostics',null,controller.signal):null
    if(id!==requestId)return
    state=next
    serviceDetailsAvailable=true
    render()
    updateDisplay(next, view)
    portal.setState(next, view)
    if(view==='diagnostics')renderDiagnostics(next, diagnostics)
    window.dispatchEvent(new Event('serverbyte:connected'))
    if(location.hash==='#settings'){
      window.history.replaceState(null,'','#dashboard')
      if(next.readOnly)toast('Settings require local administrator access.')
      else prefs()
    }
    failures=0
  }catch(error){
    if(id!==requestId)return
    window.management4?.setEnabled(false)
    failures=Math.min(4,failures+1)
    $('live').textContent='Offline'
    $('live').className='tag bad'
    $('warning').hidden=false
    $('warning').textContent='Readings may be stale. '+error.message
    $('health-score').textContent='—'
    $('score-ring').style.setProperty('--score', '0%')
    $('health-message').textContent='Waiting for fresh readings.'
    renderNotifications(['Connection to ServerByte lost.'])
    window.dispatchEvent(new Event('serverbyte:disconnected'))
  }finally{
    clearTimeout(timeout)
    if(id===requestId && !document.hidden){
      let normal=5000
      if(view==='monitor')normal=state?.docker==='Checking'?2000:15000
      if(view==='diagnostics' && state?.demo?.active)normal=1000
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
  const [route, tab]=location.hash.slice(1).split('/')
  if(route==='developer')window.history.replaceState(null,'','#diagnostics')
  const nextPage=route==='developer'?'diagnostics':['pet','monitor','diagnostics'].includes(route)?route:'dashboard'
  const previousPage=page
  page=nextPage
  if(page==='diagnostics' && document.body.dataset.access==='viewer'){
    window.history.replaceState(null,'','#dashboard')
    page='dashboard'
  }
  document.querySelectorAll('main > section').forEach(s=>s.hidden=s.id!==page)
  document.querySelectorAll('header nav a').forEach(a=>{
    const active=a.hash==='#'+page
    a.classList.toggle('active',active)
    if(active)a.setAttribute('aria-current','page')
    else a.removeAttribute('aria-current')
  })
  if(page==='diagnostics')showDiagnostics(tab)
  else if(previousPage==='diagnostics')leaveDiagnostics()
  window.scrollTo(0,0)
  if(page!=='monitor')clearMonitorExtensions()
  if(page==='monitor' && previousPage===page)jumpToMonitorSection()
  if(page!==previousPage)syncView()
  else if(location.hash==='#settings' || !state)refresh()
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
$('light').onclick=e=>e.target.textContent=scene.daylight()
$('weather').onclick=e=>{
  const on=scene.weather()
  e.currentTarget.textContent=on?'Weather on':'Weather off'
  e.currentTarget.setAttribute('aria-pressed',String(on))
}
$('full').onclick=async()=>{
  try{if(document.fullscreenElement)await document.exitFullscreen();else await $('world').requestFullscreen()}
  catch{toast('Full screen is unavailable in this browser.')}
}
document.onfullscreenchange=()=>$('full').textContent=document.fullscreenElement?'Exit':'Full screen'
function prefs(){
  if(!state || document.body.dataset.access!=='admin')return
  const fields=$('prefs').elements
  fields.hat.innerHTML=Object.entries(state.hats).map(([n,x])=>'<option value="'+n+'" '+(x>state.progress.xp?'disabled':'')+'>'+n+' · '+x+' XP</option>').join('')
  for(const [k,v] of Object.entries(state.settings))if(fields.namedItem(k))fields.namedItem(k).value=v
  $('portal-settings-panel').close()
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
const portal=initPortal()
window.onhashchange=navigate
document.addEventListener('visibilitychange',syncView)
initDiagnostics()
navigate()
