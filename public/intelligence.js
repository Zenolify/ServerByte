'use strict';
(() => {
  const el=id=>document.getElementById(id)
  const panel=el('intelligence'), signals=el('signals'), content=el('report-content')
  const controls=el('report-export')
  const fmt=(n,unit='')=>Number.isFinite(n)?n.toLocaleString()+unit:'—'
  const rate=n=>Number.isFinite(n)?fmt(Math.round(n/1250)/100,' Mbps'):'—'
  const when=t=>new Date(t*1000).toLocaleString()
  const words=s=>s.replaceAll('_',' ')
  function line(parent,text,tag='p'){
    const row=document.createElement(tag)
    row.textContent=text
    parent.append(row)
    return row
  }
  function section(name,label){
    const d=document.createElement('details')
    d.open=!!signals.querySelector('[data-group="'+name+'"]')?.open
    d.dataset.group=name
    line(d,label,'summary')
    return d
  }
  function resourceRows(resources){
    const d=section('resources','Resources · last hour')
    for(const [label,item] of [['CPU',resources.cpu],['RAM',resources.memory]]){
      const baseline=item.baseline?'typical '+fmt(item.baseline.medianPct,'%'):'learning baseline'
      const forecast=item.forecast
      line(d,[label+' '+fmt(item.currentPct,'%'),baseline,item.anomaly?.direction,
        forecast && 'Trend to '+forecast.targetPct+'% in about '+Math.ceil(forecast.secondsToTarget/60)+' min'
      ].filter(Boolean).join(' · '))
    }
    const temp=resources.thermal
    if(temp.enabled)line(d,'CPU '+fmt(temp.temperatureC,' °C')+' · Throttling evidence '+(temp.throttleEvidence||'unavailable'))
    if(resources.sampling.adaptiveEnabled)line(d,'Optional sensors every '+resources.sampling.optionalIntervalSeconds+' s')
    for(const p of resources.processes.entries){
      line(d,p.name+' (#'+p.pid+') · '+when(p.observedAt)+(p.potentialLeak?' · Sustained memory growth':''))
      line(d,'Recent RSS (MiB) · '+p.history.slice(-8).map(h=>fmt(Math.round(h.rssBytes/1048576))).join(' → '))
    }
    return d
  }
  function serviceRows(data){
    const d=section('services','Service reliability · '+fmt(data.windowSeconds/60,' min'))
    for(const g of data.groups)line(d,words(g.kind)+' · '+g.services.join(', '),'strong')
    for(const [name,s] of Object.entries(data.services)){
      const r=s.reliability, cause=s.likelyCause
      line(d,[name,words(s.readiness.state),fmt(r.availabilityPercent,'%')+' across '+r.checks+' checks',
        r.outages+' outages',s.latency.state==='degraded' && 'slow responses',
        s.latency.currentMs!=null && fmt(s.latency.currentMs,' ms'),
        s.readiness.secondsToReady!=null && 'ready after '+s.readiness.secondsToReady+' s',
        s.dependencies.length && 'depends on '+s.dependencies.join(', '),
        cause && 'possible '+words(cause.kind)+' '+cause.services.join(', '),
        r.flapping && 'repeated recoveries',r.repeatedFailure && 'repeated failures'
      ].filter(Boolean).join(' · '))
    }
    return d
  }
  function networkRows(net){
    const d=section('network','Network · recent observations')
    const traffic=net.traffic.latest
    line(d,'Receive '+rate(traffic?.receiveBps)+' · Send '+rate(traffic?.sendBps)+' · '+net.traffic.anomalies.length+' unusual readings in 24 hours')
    for(const [name,p] of [['TCP',net.connectivity],['DNS',net.dns],['ICMP echo',net.echo]]){
      if(!p.enabled)continue
      const state=p.latest?.ok==null?'unknown':p.latest.ok?'reachable':'failed'
      line(d,name+' · '+state+' · '+fmt(p.failedProbePercent,'%')+
        (name==='ICMP echo'?' echo loss across ':' failed across ')+p.probeAttempts+' attempts')
      line(d,'Recent checks · '+p.history.slice(-10).map(row=>row.ok===false?'failed':fmt(row.latencyMs,' ms')).join(' / '))
      for(const o of p.observedOutages.slice(-4)){
        line(d,when(o.firstFailureAt)+' · failures span '+(o.lastFailureAt-o.firstFailureAt)+' s · '+
          (o.nextSuccessAt?'next success '+when(o.nextSuccessAt):'recovery unconfirmed'))
      }
    }
    const m=net.measurements
    if(m.status!=='disabled')line(d,'Local measurements · '+m.status)
    if(m.speed)line(d,'Download '+rate(m.speed.downloadBps)+' · Upload '+rate(m.speed.uploadBps))
    for(const [name,a] of Object.entries(m.apps||{}))line(d,name+' · ↓ '+rate(a.receiveBps)+' · ↑ '+rate(a.sendBps))
    const test=net.speedTest
    if(test && test.status!=='disabled')line(d,'Scheduled download · '+test.status+' · '+rate(test.downloadBps))
    return d
  }
  let request,report
  function reset(){
    request?.abort()
    request=report=null
    controls.hidden=true
    content.textContent='Choose a period to compare it with the previous one.'
  }
  window.renderIntelligence=data=>{
    panel.hidden=!data
    if(!data){reset();signals.replaceChildren();return}
    if(data.unavailable){signals.textContent='Analysis unavailable.';return}
    const fragment=document.createDocumentFragment()
    if(!data.alerts.length)line(fragment,'No active advisories. Signals depend on available observations.')
    for(const a of data.alerts){
      line(fragment,a.severity.toUpperCase()+' · '+a.title,'strong')
      line(fragment,a.action)
    }
    fragment.append(resourceRows(data.resources),networkRows(data.network))
    if(Object.keys(data.services.services).length)fragment.append(serviceRows(data.services))
    signals.replaceChildren(fragment)
  }
  window.addEventListener('serverbyte:disconnected',()=>window.renderIntelligence(null))
  window.addEventListener('pagehide',()=>window.renderIntelligence(null))

  function showReport(r){
    const c=r.current
    content.replaceChildren()
    line(content,when(c.start)+' – '+when(c.end))
    line(content,'Health '+fmt(c.score,'/100')+' · Service availability '+fmt(c.availabilityPercent,'%'),'strong')
    line(content,'Scored samples · '+c.scoredSamples+' current / '+r.previous.scoredSamples+' previous')
    line(content,'Unknown service time · '+fmt(c.unknownSeconds,' s')+' current / '+fmt(r.previous.unknownSeconds,' s')+' previous. Compare only periods with similar coverage.')
    line(content,'Change from prior period · Health '+fmt(r.change.score)+' · Availability '+fmt(r.change.availabilityPoints,' percentage points'))
    line(content,'Health by '+(r.days===1?'hour':'day')+' · '+r.history.map(b=>fmt(b.score)).join(' / '))
    for(const [name,s] of Object.entries(c.services)){
      line(content,name+' · '+fmt(s.availabilityPercent,'%')+' · '+fmt(s.downtimeSeconds,' s down')+' · '+fmt(s.unknownSeconds,' s unknown'))
    }
    for(const rec of r.recommendations)line(content,[rec.service,rec.message].filter(Boolean).join(' · '))
    controls.hidden=false
  }
  for(const button of panel.querySelectorAll('[data-period]')){
    button.onclick=async()=>{
      reset()
      const controller=request=new AbortController()
      content.textContent='Preparing report…'
      try{
        const data=await api('health-report?days='+button.dataset.period,null,controller.signal)
        if(request!==controller)return
        showReport(data)
        report=data
      }catch{
        if(request===controller)content.textContent='Report unavailable. Check your connection and try again.'
      }
    }
  }
  el('report-print').onclick=()=>{if(report)window.print()}
  el('report-csv').onclick=()=>{
    if(!report)return
    const rows=[['Period','Start (Unix)','End (Unix)','Health','Service','Availability (%)','Up (s)','Down (s)','Unknown (s)']]
    for(const period of ['current','previous']){
      const p=report[period]
      for(const [name,s] of [['All services',p],...Object.entries(p.services)])
        rows.push([period,p.start,p.end,p.score,name,s.availabilityPercent,s.uptimeSeconds,s.downtimeSeconds,s.unknownSeconds])
    }
    for(const h of report.history)rows.push(['history',h.start,h.end,h.score,'','','','',''])
    const quote=v=>'"'+String(v??'').replace(/^([\s]*[=+@-])/,match=>"'"+match).replaceAll('"','""')+'"'
    const csv=rows.map(row=>row.map(quote).join(',')).join('\r\n')
    const a=document.createElement('a')
    a.href=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}))
    a.download='serverbyte-'+report.days+'d.csv'
    a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  }
})()
