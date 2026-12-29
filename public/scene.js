// Draw on an integer pixel grid. All artwork is generated locally.
function createCompanionScene(canvas) {
  const document=canvas.ownerDocument, view=document.defaultView, c=canvas.getContext('2d')
  const palettes = {
    winter:['#73b8ee','#ffedd1','#839fc9','#537cac','#386086','#e6f6ff','#a7ccea','#fbfdff'],
    spring:['#89d6e4','#ffdfda','#b397b6','#937998','#704965','#a5d99b','#61a18f','#f48a45'],
    summer:['#6fd8f3','#fff2bf','#62c2cd','#1b9fb9','#127ba1','#ffe0a4','#eba963','#223954'],
    autumn:['#eab486','#ffe6b1','#bd7b6c','#904e4a','#66384b','#eeb266','#bf6447','#ba795a'],
    city:['#6957aa','#ff9895','#715397','#483775','#202c58','#4a5085','#29244e','#b8ecff'],
    orbit:['#111a42','#5367a1','#635695','#494674','#262c59','#97a3c8','#7482aa','#e4edff'],
    cavern:['#152c41','#457d84','#2e666d','#22505d','#193c55','#315867','#427484','#d7f6db']
  }
  let theme='winter', action='coffee', hat='none', light='Auto', weather=false, pokeUntil=0
  let visible=false, timer, backdropKey='', lastHour=-1, motion='auto'
  const backdrop=document.createElement('canvas')
  backdrop.width=canvas.width
  backdrop.height=canvas.height
  const reduce=view.matchMedia('(prefers-reduced-motion: reduce)')
  const animated=()=>motion==='auto' && !reduce.matches
  const rect=(x,y,w,h,col)=>{ c.fillStyle=col; c.fillRect(Math.round(x),Math.round(y),w,h) }
  const seed=i=>Math.abs(Math.sin(i*345.8+17)*2593)%1
  function disk(x,y,r,col) {
    for(let j=-r;j<=r;j++){
      const w=Math.round(Math.sqrt(r*r-j*j))
      rect(x-w,y+j,2*w+1,1,col)
    }
  }
  function draw(ms) {
    const t=animated()?ms/1000:1, hour=new Date().getHours()
    const night=light==='Night'||(light==='Auto'&&(hour<7||hour>=19))
    const [sky,haze,far,mid,deep,ground,shade,fur]=palettes[theme]
    const winter=theme==='winter', city=theme==='city', summer=theme==='summer'
    const orbit=theme==='orbit', cavern=theme==='cavern'
    // Keep one 400 × 148 background. Only the companion and particles animate.
    const key=theme+night
    if(key!==backdropKey){
      backdropKey=key
      const gradient=c.createLinearGradient(0,0,0,98)
      gradient.addColorStop(0,night?'#101736':sky)
      gradient.addColorStop(1,night?(city?'#af498e':'#738bba'):haze)
      rect(0,0,400,148,gradient)
      if(night||orbit) for(let i=0;i<86;i++) rect(seed(i)*400,seed(i+90)*72,1,1,i%4?'#ffffffaa':'white')
      if(orbit){
        disk(89,40,26,'#e9a9ad');disk(84,34,21,'#eec3b2')
        for(let j=0;j<27;j++)rect(49+j*3,49-j*.64,4,2,'#f9e5c6')
      }else if(!cavern){
        disk(89,31,13,night?'#fff2c9':'#fff4ad')
        if(night) disk(94,27,11,'#192447')
      }
      for(let i=0;i<9&&!orbit&&!cavern;i++){
        const x=(i*83)%500-64,y=12+seed(i)*46
        for(let k=0;k<5;k++) rect(x+k*8,y+(k%3)*2,11+2*k,7-k,night?'#aeccff30':'#ffffff69')
      }
      for(let layer=0;layer<2;layer++){
        for(let x=0;x<400;x+=2){
          const y=Math.round(68+layer*16+11*Math.sin(x/22+layer*7)+5*Math.sin(x/9+layer*3)+seed(x)*3)
          rect(x,y,2,110-y,layer?mid:far)
          if(winter&&!layer&&y<68)rect(x,y,2,Math.round((69-y)*.7),'#def2ff')
        }
      }
      if(city){
        for(let i=0;i<24;i++){
          const x=i*18-10,y=22+Math.floor(seed(i)*60)
          rect(x,y,17,110-y,deep); rect(x+4,y-4,9,5,deep)
          rect(x+9,y-11,1,10,deep);rect(x+9,y-11,1,1,'#ff499c')
          for(let j=0;j<10;j++)for(let k=0;k<3;k++)
            if(seed(i*35+j*3+k)>.4)rect(x+2+k*5,y+4+j*7,3,3,(i+j)%2?'#ee72db':'#62e9ff')
        }
      }
      if(summer){
        rect(0,78,400,36,mid)
        for(let j=0;j<95;j++)rect(seed(j)*400,79+seed(j+87)*29,4+j%11,1,'#98f2fc')
        rect(0,106,400,4,'#fff7cd')
      }
      rect(0,110,400,38,ground)
      for(let i=0;i<94;i++)rect(seed(i)*400,111+seed(i+27)*37,2+i%7,1,shade)
      function tree(x,y,h){
        rect(x-2,y-h,5,h,'#583953')
        if(winter){
          for(let i=0;i<3;i++)for(let j=0;j<h*.45;j+=2){
            const w=Math.round(j*.62)
            rect(x-w,y-h+i*h*.23+j,2*w+1,3,j<h*.32?'#cdeafa':deep)
          }
        }else if(summer){
          for(let q=-1;q<=1;q+=2)for(let j=0;j<20;j++)
            rect(x+q*j,y-h+Math.pow(j-9,2)*.08,3,5,'#288778')
        }else{
          for(let j=0;j<7;j++){
            const a=j*.9,dx=x+Math.cos(a)*h*.22,dy=y-h*.75+Math.sin(a)*h*.18
            disk(dx,dy,Math.round(h*.18),theme==='spring'?(j<3?'#de7fa2':'#ffc6db'):(j<3?'#b23d33':'#f48138'))
          }
        }
      }
      if(orbit){
        for(const x of [22,121,276,342]){
          const size=Math.floor(10+seed(x)*15)
          for(let y=0;y<5;y++)rect(x-y*2,122+y,x%7+size+y*4,1,shade)
        }
        for(const x of [146,256]){
          rect(x,73,2,37,deep);rect(x-4,73,10,4,'#dde3fb')
          rect(x-1,73,4,3,'#a0f3fd')
        }
      }else if(cavern){
        for(const x of [16,62,108,148,253,297,344,386]){
          const h=Math.round(20+seed(x)*45)
          for(let j=0;j<h;j++){
            rect(x+j/5,110-j,15-j/5,2,j%7===0?'#a1efd2':'#60b1ad')
            if(j<h*.7)rect(x-j/4,j,14-j/4,2,deep)
          }
          rect(x+6,111-h,8,2,'#d5ffdf')
        }
      }else if(!city){
        for(const x of [8,38,65,103,142,265,291,335,369,393]){
          if(!summer||x<80||x>320)tree(x,111,Math.round(30+seed(x)*53))
        }
        if(!summer){
          for(const x of [74,275,315]){
            rect(x,87,38,25,'#774859');rect(x+4,90,30,22,'#a96655')
            rect(x+25,67,5,17,'#663946')
            for(let j=0;j<3;j++)disk(x+27+j*2,61-j*6,2+j,'#f4fcff80')
            for(let j=0;j<18;j++){
              rect(x+19-j*1.45,71+j,Math.round(3+j*2.9),2,deep)
              rect(x+18-j*1.4,70+j,5,2,winter?'white':shade)
              rect(x+18+j*1.4,70+j,5,2,winter?'white':shade)
            }
            for(let j=0;j<3;j++)rect(x+6+j*10,95,6,j===1?17:8,j===1?deep:'#ffc764')
          }
        }
      }else{
        for(const x of [5,37,101,263,318,369]){
          rect(x,57,24,59,'#191937');rect(x,57,24,2,'#e964fd')
          for(let y=62;y<115;y+=6){rect(x+2,y,20,4,'#38325a');rect(x+4,y+1,3,1,'#61ffff')}
        }
        for(let j=0;j<14;j++)rect(j*31,113,1,35,'#9a66ce')
      }
      if(night){
        rect(0,0,400,148,'#0c174555')
        if(!city&&!summer&&!orbit&&!cavern)for(const x of [74,275,315])for(const k of [6,26])rect(x+k,95,6,8,'#ffcf7a')
      }
      for(let j=0;j<10;j++)rect(171+j%2*3,110+j,58-j%2*6,1,'#16264643')
      backdrop.getContext('2d').drawImage(canvas,0,0)
    }else c.drawImage(backdrop,0,0)
    if(weather && animated())for(let i=0;i<75;i++){
      const x=(seed(i)*410+Math.sin(t+i)*5)%400,y=(seed(137+i)*150+t*(city?47:7+i%8))%149
      if(summer){if(y>77&&y<107)rect(x,y,2,1,'white')}
      else rect(x,y,city?1:2,city?5:2,winter||orbit?'#ffffffcc':cavern?'#a1efd2':city?'#90dffc91':theme==='spring'?'#ffc0dd':'#ec753d')
    }
    const pat=ms<pokeUntil, sleep=action==='sleep', hot=action==='hot', fixing=action==='fix'
    const relieved=action==='recovered', worried=['warn','ram','disk','cpu'].includes(action)
    const bob=Math.round(Math.sin(t*(sleep?1.5:2))*(animated()?1.2:0))
    const jitter=hot&&animated()?Math.round(Math.sin(t*17)):0
    const ink='#202443', glow='#5ff3f2', scarf='#fa4d50'
    c.save()
    c.translate(200+jitter,111-(pat?Math.round(Math.abs(Math.sin(t*10))*6):0))
    c.scale(2,2)
    const box=(x,y,w,h,color)=>rect(x,y,w,h,color)
    const oval=(x,y,r,color)=>{disk(x,y,r+1,ink);disk(x,y,r,color)}
    for(const x of [-7,2])box(x,-1,6,2,summer?'#ed9439':ink)
    oval(0,-7,7,fur)
    if(summer||theme==='spring')disk(0,-6,5,'#fff4de')
    if(winter)for(const y of [-7,-4])box(-1,y,2,2,ink)
    c.translate(0,bob)
    if(theme==='autumn'||theme==='spring')for(const x of [-9,4]){
      box(x,-27,6,9,ink);box(x+1,-26,4,7,fur);box(x+2,-25,2,4,'#fead90')
    }
    if(city){
      box(-1,-27,2,6,ink);disk(0,-28,2,scarf)
      box(-11,-23,22,14,ink);box(-10,-22,20,12,fur);box(-8,-21,16,9,ink)
    }else{
      oval(0,-17,9,fur)
      if(summer||theme==='spring')for(const x of [-4,4])disk(x,-15,4,'#fffae9')
    }
    if(winter){
      box(-9,-25,18,3,ink);box(-6,-31,12,7,ink);box(-6,-27,12,2,scarf)
    }
    if(hat==='beanie'){
      box(-9,-26,18,4,'#793ec7');box(-6,-31,12,6,'#985fe4');disk(0,-32,2,'#e3c9ff')
    }
    if(hat==='headphones'){
      box(-8,-26,16,3,ink)
      for(const x of [-12,9]){box(x,-23,3,10,ink);box(x,-21,3,6,'#fca65b')}
    }
    const blink=pat||sleep||hot||relieved||t%4.5>4.28
    for(const x of [-5,3]){
      box(x,-17,2,blink?1:3,city?glow:ink)
      if(hot||worried)box(x,-19+(x<0?0:1),2,1,city?glow:ink)
      if(!blink)box(x,-17,1,1,'white')
      box(x<0?-7:5,-14,2,1,'#f28887')
    }
    box(-1,-15,winter?4:2,2,winter||summer?'#f69322':city?glow:ink)
    if(hot||worried)box(0,-12,3,1,ink)
    if(relieved){box(-3,-12,7,1,ink);box(-2,-11,5,1,ink)}
    if(hat==='visor'){box(-8,-19,17,5,'#235388');box(-7,-19,15,3,'#75eaeeaa');box(-6,-18,4,1,'#ddffff')}
    if(hat==='scarf'||winter){
      const color=hat==='scarf'?'#04ae9d':scarf
      box(-7,-11,14,3,color);box(3,-9,3,6,color)
    }
    if(hat==='crown'){
      box(-6,-28,13,4,'#ffbf26')
      for(const x of [-6,-1,4])box(x,-31,3,4,'#ffe45b')
    }
    if(hat==='halo'){box(-7,-34,14,1,'#ffdf86');box(-6,-35,12,1,'#fff7bf')}
    for(const side of [-1,1])box(side<0?-10:6,-8,5,2,ink)
    if(pat){
      box(-3,-35,7,3,scarf);box(-2,-32,5,2,scarf);box(-1,-30,3,1,scarf)
      for(const x of [-3,1])box(x,-36,3,1,scarf)
    }else if(hot){
      for(let i=0;i<3;i++){
        const x=11+i*4,y=-25+Math.round((t*12+i*5)%10)
        box(x,y,1,2,'#a5f0ff');box(x-1,y+2,3,3,'#50c5f0')
      }
      for(const x of [-7,6])box(x,-14,3,2,'#fa6b67')
    }else if(relieved){
      for(let i=0;i<3;i++){
        const x=-19+i*19,y=-24-Math.round((t*5+i*3)%8)
        box(x-2,y,5,1,'#ffeb80');box(x,y-2,1,5,'#ffeb80')
      }
    }else if(action==='coffee'){
      box(8,-11,6,6,'#fff3db');box(9,-11,4,1,'#6b3f45');box(14,-10,2,4,'#fff3db')
      for(let i=0;i<3;i++)box(9+i,-14-(t*3+i*3)%8,1,2,'#ffffffcd')
    }else if(action==='cpu'){
      for(let i=0;i<3;i++)box(10+i*2,-25+(t*12+i*5)%14,2,3,'#41cdff')
    }else if(action==='disk'||action==='ram'){
      const n=action==='disk'?6:3
      for(let i=0;i<n;i++){
        const x=i<3?10:-21,y=-9-i%3*9
        box(x,y,11,9,ink);box(x+1,y+1,9,7,'#c47d49');box(x+4,y+1,2,3,'#ffcf85')
      }
    }else if(action==='tv'){
      box(9,-14,16,11,ink);box(10,-13,14,9,glow);box(15,-4,4,3,ink);box(12,-2,10,1,ink)
      box(11+(t*4)%9,-11,4,5,'#6770eb')
    }else if(action==='camera'){
      box(7,-14,12,9,ink);disk(13,-10,3,glow);disk(13,-10,2,deep);box(8,-16,4,2,'#acccda')
      if(t%2<.16)box(16,-17,4,4,'white')
    }else if(fixing){
      const lift=Math.round(Math.sin(t*5)*2)
      box(10,-17+lift,3,13,'#929eac');box(8,-19+lift,7,4,'#d3dde9');box(10,-19+lift,3,2,deep)
      for(let i=0;i<3;i++)box(9+i*4,-27+(Math.floor(t*6+i)%3),2,1,'#ffdf77')
    }else if(sleep){
      for(let i=0;i<3;i++){
        const x=11+i*4,y=-19-i*5-Math.round((t*3+i)%4)
        box(x,y,4,1,'white');box(x+1,y+1,2,1,'white');box(x,y+2,4,1,'white')
      }
    }else{
      box(12,-23,3,9,'#ffca35');box(12,-12,3,3,'#ffca35')
    }
    c.restore()
  }
  function repaint(){
    clearTimeout(timer)
    if(!visible || document.hidden)return
    const now=view.performance.now()
    lastHour=new Date().getHours()
    draw(now)
    if(animated() && (weather || now<pokeUntil || ['sleep','hot','fix','recovered'].includes(action))){
      timer=setTimeout(repaint,160)
    }else if(now<pokeUntil)timer=setTimeout(repaint,Math.ceil(pokeUntil-now))
  }
  reduce.addEventListener('change',repaint)
  return {
    visible(on){visible=on;repaint()},
    destroy(){visible=false;clearTimeout(timer);reduce.removeEventListener('change',repaint)},
    motion(value){motion=value;repaint()},
    set(s,mode){
      if(theme===s.theme && hat===s.hat && action===mode && lastHour===new Date().getHours())return
      theme=Object.hasOwn(palettes,s.theme)?s.theme:'winter';hat=s.hat;action=mode;repaint()
    },
    pat(){pokeUntil=view.performance.now()+1300;repaint()},
    daylight(){light=({Auto:'Day',Day:'Night',Night:'Auto'})[light];repaint();return light+' light'},
    weather(){weather=!weather;repaint();return weather}
  }
}
