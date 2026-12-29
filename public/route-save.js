(() => {
  function control(target,saveId){
    const action=document.createElement('button'), status=document.createElement('p')
    action.type='button'
    action.textContent=saveId?'Save local hostname settings':'Undo last hostname change'
    status.setAttribute('role','status')
    action.onclick=async()=>{
      if(!confirm('Keep a local session available and disable the old external route first. '+action.textContent+'? This changes only ServerByte settings and takes effect after restart.'))return
      action.disabled=true
      try{
        const response=await fetch('/api/remote-access',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({action:saveId?'save-route':'undo-route',saveId,confirm:true})})
        const data=await response.json()
        status.textContent=data.saved?'Saved. Restart ServerByte locally and verify sign-in before connecting a route.':data.error
      }catch{status.textContent='Check the saved configuration before retrying.'}
      finally{action.disabled=false}
    }
    target.append(action,status)
  }
  window.addEventListener('sb:remote-plan',({detail:{plan,output}})=>{
    if(plan.saveId)control(output,plan.saveId)
    else if(plan.saveHint){
      const p=document.createElement('p')
      p.textContent=plan.saveHint
      output.append(p)
    }
    if(!plan.saveHint || plan.saveHint.startsWith('Restart'))control(output)
  })
})()
