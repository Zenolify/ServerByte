// Extend the selected chart interval without polling or storing readings in the browser.
(() => {
  const panel=document.createElement('article')
  panel.id='usage-report'
  panel.hidden=true
  panel.innerHTML='<div class="line"><h2>Bandwidth and electricity</h2><button type="button">Save CSV</button></div><div id="usage-summary"></div><p class="sub"></p>'
  document.getElementById('trend-panel').after(panel)
  const output=panel.querySelector('#usage-summary')
  const details=panel.querySelector('p')
  let report=[]
  panel.querySelector('button').onclick=()=>{
    if(!report.length || panel.hidden)return
    const file=new Blob([report.map(row=>row.join(',')).join('\r\n')+'\r\n'],{type:'text/csv'})
    const url=URL.createObjectURL(file)
    const a=document.createElement('a')
    a.download='serverbyte-usage.csv'
    a.href=url
    a.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  const mbps=value=>Number.isFinite(value)?(value*8/1e6).toFixed(2)+' Mbps':'—'
  const amount=value=>Number.isFinite(value)?value.toFixed(3):''
  window.showUsageReport=(history,settings,range)=>{
    panel.hidden=true
    report=[]
    if(!history?.insights || !settings || document.body.dataset.access!=='admin')return
    const info=history.insights
    const period=typeof range==='number'?range+'d':range
    const average=(value)=>info.covered?value/info.covered:null
    const energy=info.monitored>0 && settings.watts>0?settings.watts*info.monitored/3600000:null
    const cost=energy!==null && settings.tariff>0?energy*settings.tariff/100:null
    const html=[
      row('Download',mbps(average(info.received))+' average · '+mbps(info.peakDown)+' sample peak',bytes(info.received)),
      row('Upload',mbps(average(info.sent))+' average · '+mbps(info.peakUp)+' sample peak',bytes(info.sent)),
      row('Estimated energy',energy===null?'Set average watts in Settings and wait for readings.':
        amount(energy)+' kWh at '+settings.watts+' W',cost===null?'':('£'+cost.toFixed(2)))
    ]
    report=[['range','network_seconds','received_bytes','sent_bytes','peak_down_Bps','peak_up_Bps','host_seconds','watts','pence_per_kWh','estimated_kWh','estimated_GBP'],
      [period,info.covered,info.received,info.sent,info.peakDown,info.peakUp,info.monitored,settings.watts,settings.tariff,amount(energy),amount(cost)]]
    for(const [disk,high,mean,alerts,readable,total] of history.driveHistory||[]){
      const temperature=high==null?'Temperature unavailable':mean.toFixed(1)+' °C average · '+high+' °C peak'
      const status=readable?alerts+' warning samples in '+readable:'Prediction unavailable'
      html.push(row('Drive '+disk+' · SMART',temperature+' · '+status,alerts?tag('Check backups','bad'):''))
    }
    output.innerHTML=html.join('')
    details.textContent='Range '+period+' · Network observed for '+age(info.covered)+' across all interfaces. Host observed for '+age(info.monitored)+'. Energy uses the current wattage and tariff, excluding gaps and standing charges.'
    panel.hidden=false
  }
})()
