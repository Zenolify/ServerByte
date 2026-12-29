(() => {
  const root=document.querySelector('#insights3')
  root.removeAttribute('data-admin')
  root.innerHTML=`<article id="guide3" hidden><div class="line"><h2>Set up your server</h2><button type="button">Dismiss guide</button></div>
    <p>Start with local, read-only checks. You can add private access later.</p>
    <div class="tools"><a href="#settings">1. Name this server</a><button>2. Add a service</button><button>3. Review sign-in</button><button>4. Connect a domain</button></div></article>
    <article><details><summary>Health reports &amp; activity</summary>
    <div class="tools"><select aria-label="Report period"><option value="1">Last 24 hours</option><option value="7">Last 7 days</option></select><button>Refresh report</button><button disabled>Save report</button></div>
    <div role="status"></div><div id="summary3"></div></details></article>`
  const guide=root.querySelector('#guide3'), panel=root.querySelector('details')
  const range=panel.querySelector('select'), [reload,save]=panel.querySelectorAll('button')
  const message=panel.querySelector('[role=status]'), out=panel.querySelector('#summary3')
  let role, controller
  const [dismiss,services,users,access]=guide.querySelectorAll('button')
  dismiss.onclick=()=>{
    guide.hidden=true
    try {localStorage.setItem('sb.guide.done','1')}catch{}
  }
  services.onclick=()=>{
    const target=document.querySelector('#admin-tools details')
    target.open=true
    target.scrollIntoView({block:'start'})
  }
  users.onclick=()=>{window.serverByteAccounts.open();document.querySelector('#accounts3').scrollIntoView()}
  access.onclick=()=>{window.remoteAccess.open();document.querySelector('#remote-access').scrollIntoView()}
  const node=(tag,text,parent=out)=>{
    const el=document.createElement(tag)
    el.textContent=text
    parent.append(el)
    return el
  }
  const rate=v=>v==null?'—':v.toFixed(1)+'%'
  const traffic=v=>v==null?'—':(v/1e9).toFixed(2)+' GB'
  const duration=s=>Math.floor(s/3600)+'h '+Math.floor(s%3600/60)+'m'
  const date=t=>new Date(t*1000).toLocaleString()
  function render(data){
    const [samples,cpu,ram,disk]=data.averages
    node('h3',data.days===1?'Daily health report':'Weekly health report')
    node('p',data.incidents+' new service incidents · '+samples+' samples · '+duration(data.monitored)+' observed')
    node('p','Averages · CPU '+rate(cpu)+' · Memory '+rate(ram)+' · Disk '+rate(disk))
    node('p','Download '+traffic(data.received)+' · Upload '+traffic(data.sent)+' over '+duration(data.covered))
    node('p',data.freeDays==null?'Capacity forecast needs at least a day of declining free space on the data volume.':
      'Data volume may fill in '+data.freeDays+' days at the recent rate.')
    for(const [name,s] of Object.entries(data.availability))
      node('div',name+' · '+rate(s.percent)+' successful across '+s.count+' checks').className='row'
    if(role==='admin'){
      node('h3','Domains and certificates')
      node('p',data.privateHost?'Dashboard · '+data.privateHost:'Dashboard · Local only')
      if(!data.domains.length)node('p','Add launch URLs or Caddy checks in your service configuration.')
      if(data.domains.length)node('p','Status reflects the service check. Only Caddy checks verify certificates. Last sample · '+(data.lastCheck?date(data.lastCheck):'pending'))
      for(const d of data.domains){
        const status=d.ok==null?'No result':d.ok?'Healthy':'Check failed'
        const line=node('div',d.name+' · '+d.address+' · '+status)
        line.className='row'
        if(d.tlsHost)node('span',d.tlsHost+' · '+(d.days==null?'TLS unverified':d.days+' days left'),line).className='tag '+(d.days==null||d.days<=14?'bad':'good')
      }
    }
    node('h3','Activity · latest 40 events')
    if(!data.events.length)node('p','No events during this period.')
    const list=node('ol','')
    for(const [stamp,name,title] of data.events){
      const item=node('li','',list)
      node('time',date(stamp),item)
      node('strong',name+' · '+title,item)
    }
  }
  async function load(){
    controller?.abort()
    out.replaceChildren()
    save.disabled=true
    message.textContent=''
    if(!role||!panel.open)return
    const request=controller=new AbortController()
    message.textContent='Preparing report…'
    try{
      const response=await fetch('/api/insights3?days='+range.value,{cache:'no-store',signal:request.signal})
      if(!response.ok)throw Error()
      const data=await response.json()
      if(request.signal.aborted)return
      render(data)
      message.textContent='Generated '+new Date().toLocaleString()
      save.disabled=false
    }catch{
      if(!request.signal.aborted)message.textContent='Report unavailable. Check the connection and sign-in.'
    }
  }
  save.onclick=()=>{
    const a=document.createElement('a')
    a.download='ServerByte-'+range.value+'d.txt'
    a.href=URL.createObjectURL(new Blob([message.textContent+'\n'+out.innerText],{type:'text/plain'}))
    a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  }
  panel.ontoggle=load
  reload.onclick=range.onchange=load
  window.reportAccess=next=>{
    if(role===next)return
    role=next
    panel.open=false
    root.hidden=!role
    guide.hidden=true
    try{if(role==='admin')guide.hidden=localStorage.getItem('sb.guide.done')==='1'}catch{}
    load()
  }
  window.addEventListener('serverbyte:disconnected',()=>window.reportAccess(null))
})()
