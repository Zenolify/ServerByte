let activeDiagnosticsPanel, eventRequest, configurationRequest, historyTimer
let eventOffset=0
const eventPageSize=30

function showDiagnostics(tab){
  const panels=[...document.querySelectorAll('[data-diagnostics-panel]')]
  const previous=activeDiagnosticsPanel
  activeDiagnosticsPanel=panels.some(panel=>panel.dataset.diagnosticsPanel===tab)?tab:'system'
  for(const panel of panels)panel.hidden=panel.dataset.diagnosticsPanel!==activeDiagnosticsPanel
  for(const link of document.querySelectorAll('[data-diagnostics-tab]')){
    const current=link.dataset.diagnosticsTab===(activeDiagnosticsPanel==='configuration'?'system':activeDiagnosticsPanel)
    link.classList.toggle('active',current)
    if(current)link.setAttribute('aria-current','page')
    else link.removeAttribute('aria-current')
  }
  if(previous!==activeDiagnosticsPanel){
    eventRequest?.abort()
    configurationRequest?.abort()
    clearTimeout(historyTimer)
    loadDiagnosticsPanel()
  }
}

function leaveDiagnostics(){
  activeDiagnosticsPanel=undefined
  eventRequest?.abort()
  configurationRequest?.abort()
  clearTimeout(historyTimer)
}

function loadDiagnosticsPanel(){
  if(document.body.dataset.access!=='admin')return
  if(activeDiagnosticsPanel==='logs')loadEvents(0)
  if(activeDiagnosticsPanel==='configuration')validateConfiguration()
}

function renderDiagnostics(s, data){
  const checks=Object.entries(s.services)
  const v=s.vitals
  const hint=s.lastCheck?'Checked '+time(s.lastCheck*1000):'Waiting for first check'
  update('diagnostics-host',row('System',s.system)+
    row('Host readings',v.hostFresh?'Current':'Unavailable or stale')+
    row('Uptime',v.uptimeSeconds==null?'Unavailable':age(v.uptimeSeconds))+
    row('History storage',s.persisted?'Available':'Write failed')+
    row('Last service check',checks.length?hint:'No checks configured'))
  $('diagnostics-hardware').hidden=!s.localHardware
  update('diagnostics-sensors',s.localHardware?hardwareRows(s.localHardware):'')
  $('daily').textContent=s.daily?s.daily.join(' · '):'Collecting first samples…'
  $('checked').textContent=checks.length?hint:''
  update('diagnostics-checks',checks.map(([name,item])=>row(name,serviceDetails(item)+' · '+item.policy,serviceStatus(item))).join('')||'<p>No checks configured.</p>')
  const open=checks.filter(([,item])=>item.incident.since)
  const resolved=checks.filter(([,item])=>item.incident.lastOutageSeconds!=null)
  update('open-incidents',open.map(([name,item])=>{
    const incident=item.incident
    const since=new Date(incident.since*1000).toLocaleString()
    return row(name,'Opened '+since+' · '+serviceDetails(item),tag(item.policy))
  }).join('')||'<p>No open incidents.</p>')
  $('resolved-panel').hidden=!resolved.length
  update('resolved-incidents',resolved.map(([name,item])=>row(name,'Last observed outage '+age(item.incident.lastOutageSeconds))).join(''))
  const recovery=checks.filter(([,item])=>item.incident.since || item.policy!=='observe')
  update('actions',recovery.map(([name,item])=>{
    const incident=item.incident
    const cooldown=Math.max(0,Math.ceil((incident.until||0)-Date.now()/1000))
    const info=[item.policy,details(item)]
    if(incident.since)info.push(incident.fails+' failures',incident.attempts+'/2 attempts')
    if(cooldown)info.push('Wait '+age(cooldown))
    const action=item.eligible?'<button data-recover="'+esc(name)+'">Review recovery</button>':
      tag(item.busy?'Working':incident.since?'Incident':item.ok?'Online':'Checking')
    return row(name,info.join(' · '),action)
  }).join('')||'<p>No services currently require a recovery review.</p>')
  $('local-ai').hidden=!s.model
  $('demo').disabled=s.demo.active
  $('worker-state').textContent=s.recovery.message
  $('worker').textContent='Demo '+s.demo.status+' · '+s.demo.queued+' queued.'
  $('queue').hidden=!s.demo.completed.length
  update('queue',s.demo.completed.map(item=>row(item.job,item.result)).join(''))
  $('reportLink').hidden=!data.reportAvailable
  const trigger=data.trigger
  $('trigger').hidden=!trigger?.status || trigger.status==='disabled'
  $('trigger').textContent=$('trigger').hidden?'':['Trigger.dev',trigger.status,trigger.summary||trigger.message].filter(Boolean).join(' · ')
  $('filter').querySelector('[value=security]').hidden=!s.browserLogin
  if(activeDiagnosticsPanel==='configuration' && !configurationRequest)validateConfiguration()
  if(activeDiagnosticsPanel==='logs' && !eventRequest)loadEvents(0)
}

async function validateConfiguration(){
  configurationRequest?.abort()
  const controller=configurationRequest=new AbortController()
  const status=$('configuration-result')
  const button=$('validate-configuration')
  button.disabled=true
  status.textContent='Checking saved configuration…'
  try{
    const result=await api('config-validation',null,controller.signal)
    if(controller.signal.aborted)return
    status.textContent=result.status==='valid'?
      (result.source==='defaults'?'Built-in configuration is valid. ':'Saved configuration is valid. ')+
      result.services+' service checks · '+result.peers+' peers.':result.message
  }catch(error){
    if(!controller.signal.aborted)status.textContent='Validation unavailable. '+error.message
  }finally{
    if(configurationRequest===controller)button.disabled=false
  }
}

async function loadEvents(offset){
  clearTimeout(historyTimer)
  eventRequest?.abort()
  const controller=eventRequest=new AbortController()
  const query=new URLSearchParams({source:$('filter').value,query:$('event-search').value,offset})
  const newer=$('newer-events'), older=$('older-events'), summary=$('event-page')
  newer.disabled=older.disabled=true
  summary.textContent='Loading events…'
  try{
    const result=await api('event-history?'+query,null,controller.signal)
    if(controller.signal.aborted)return
    eventOffset=offset
    $('event-retention').textContent='Host and service history covers up to '+result.retentionDays+
      (result.retentionDays===1?' day. ':' days. ')+'Worker and sign-in events are kept since ServerByte started.'
    update('events',result.events.map(event=>row(event.name+' · '+event.title,event.detail,
      '<time datetime="'+new Date(event.time).toISOString()+'">'+esc(new Date(event.time).toLocaleString())+'</time>')).join('')||
      '<p>No matching events.</p>')
    newer.disabled=eventOffset===0
    older.disabled=!result.hasMore
    summary.textContent=result.events.length?'Events '+(eventOffset+1)+'–'+(eventOffset+result.events.length):''
  }catch(error){
    if(!controller.signal.aborted){
      update('events','')
      summary.textContent='Event history unavailable. '+error.message
    }
  }
}

function initDiagnostics(){
  $('validate-configuration').onclick=validateConfiguration
  $('filter').onchange=()=>loadEvents(0)
  $('event-filters').onsubmit=event=>{
    event.preventDefault()
    loadEvents(0)
  }
  $('event-search').oninput=()=>{
    clearTimeout(historyTimer)
    eventRequest?.abort()
    historyTimer=setTimeout(()=>loadEvents(0),250)
  }
  $('newer-events').onclick=()=>loadEvents(Math.max(0,eventOffset-eventPageSize))
  $('older-events').onclick=()=>loadEvents(eventOffset+eventPageSize)
  $('demo').onclick=()=>submit('demo')
  $('actions').onclick=event=>{
    const name=event.target.dataset.recover
    if(name&&confirm('Start the stopped container or restart the running container for '+name+'? Active sessions may be interrupted.'))submit('recover',{name,confirm:true})
  }
  $('current-report').onclick=()=>generateReport('current-report-result','')
  $('ask').onsubmit=event=>{
    event.preventDefault()
    generateReport('answer',event.target.elements.question.value)
  }
}

async function generateReport(id,question){
  const result=$(id)
  result.hidden=false
  result.textContent='Preparing report…'
  const response=await submit('ask',{question})
  result.textContent=response?.message||'Report unavailable.'
}
