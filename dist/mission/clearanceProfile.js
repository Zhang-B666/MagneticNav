// The profile uses the flight envelope and geological grid. Photographic
// vegetation must never enter either distance or alter the flight data.
const number=n=>Number(n.toFixed(2))
const metric=(name,n,unit)=>`<div><span>${name}</span><strong class="${n<0?'below':''}">${Number.isFinite(n)?number(n):'—'}<small>${unit}</small></strong></div>`
export function clearanceProfile(g,[east,north,z],preview,speed){
 const ceiling=g.ground(east,north),bed=g.bed(east,north)
 if(![ceiling,bed,z].every(Number.isFinite))return {values:'',plot:'<p>机位超出测区，暂无剖面。</p>'}
 const samples=[...g.x,east].sort((a,b)=>a-b).map(x=>[x,g.bed(x,north),g.ground(x,north)])
 if(samples.some(row=>!row.every(Number.isFinite)))return {values:'',plot:'<p>剖面缺少高程数据。</p>'}
 const low=Math.floor(Math.min(z,...samples.map(row=>row[1])))
 const high=Math.max(low+1,Math.ceil(Math.max(z,...samples.map(row=>row[2]))))
 const X=x=>number(42+281*(x-g.x[0])/g.dx)
 const Y=h=>number(91-76*(h-low)/(high-low))
 const trace=column=>samples.map(row=>X(row[0])+','+Y(row[column])).join(' ')
 const x=X(east),y=Y(z),h=Y(ceiling)
 const values=`<div class="flightValues" title="距离从机心垂直量至当前位置的障碍上界或地质面，指令速度为任务设定值">
 ${metric('距障碍上界',z-ceiling,'m')}${metric('距地质面',z-bed,'m')}${metric('指令速度',speed,'m/s')}</div>`
 const plot=`<div class="sliceLegend"><span>东西剖面</span><span>障碍上界</span><span>地质面</span></div>
 <svg class="sectionPlot" data-north="${north}" data-east="${east}" data-low="${low}" data-high="${high}" viewBox="0 0 336 112" role="img" aria-label="${preview?'预览':'当前'}机位的东西剖面，北向 ${number(north)} 米，机心高程 ${number(z)} 米，障碍上界 ${number(ceiling)} 米。纵横比例不同。">
 <title>机心高程 ${number(z)} 米，障碍上界 ${number(ceiling)} 米，地质面 ${number(bed)} 米。纵横比例不同。</title>
 <defs><linearGradient id="envelopeWash" x2="0" y2="1"><stop stop-color="#adc9ff" stop-opacity=".76"/><stop offset="1" stop-color="#dce8ff" stop-opacity=".35"/></linearGradient></defs>
 <g fill="#657287" font-size="10" text-anchor="end">
 ${[high,(high+low)/2,low].map(v=>`<text x="34" y="${Y(v)+3}">${v}</text><path d="M42 ${Y(v)}H323" stroke="#d8e0ea" stroke-dasharray="3 3"/>`).join('')}
 <text x="42" y="108" text-anchor="start">西</text><text x="323" y="108">东</text>
 <text x="182" y="108" text-anchor="middle">跨度 ${number(g.dx)} m</text><text x="34" y="108">m</text></g>
 <polygon points="42,91 ${trace(2)} 323,91" fill="url(#envelopeWash)"/>
 <polygon points="42,91 ${trace(1)} 323,91" fill="#e9edf3"/>
 <polyline points="${trace(1)}" stroke="#8693a5" stroke-width="1.15" fill="none"/>
 <polyline points="${trace(2)}" stroke="#3365d8" stroke-width="1.6" fill="none" stroke-linejoin="round"/>
 <path d="M${x} ${y}V${h}" fill="none" stroke="#ce6411" stroke-width="1.7" stroke-dasharray="3 2"/>
 <circle cx="${x}" cy="${h}" r="2.8" fill="#2856cf" stroke="white"/>
 <g transform="translate(${x} ${y})" stroke="#142744" stroke-width="1.7" stroke-linecap="round" fill="none">
 <path d="M-8 -2l6 2h4l6-2 M-8 -2v-3m16 3v-3M-11 -5h6m10 0h6M-2 2l-2 3m6-3 2 3"/>
 <rect x="-3.5" y="-2.8" width="7" height="4.6" rx="1.6" fill="#142744"/></g>
 <g class="sampleLine" visibility="hidden"><path d="M0 8V91" stroke="#455a72" stroke-dasharray="3 2"/>
 <circle r="3.3" fill="#8693a5" stroke="white"/><circle r="3.3" fill="#2856cf" stroke="white"/></g></svg>
 <span class="profileValue" hidden></span>`
 return {values,plot}
}



// Keep the keyboard target stable as live telemetry replaces the plot.
// The cursor samples the same interpolated surfaces as the flight readout.
export function bindProfile(host,g){
 let x=null
 function show(){
  const svg=host.querySelector('.sectionPlot')
  if(!svg){
   for(const attr of ['tabindex','role','aria-label','aria-valuemin','aria-valuemax','aria-valuenow','aria-valuetext'])host.removeAttribute(attr)
   return
  }
  const north=Number(svg.dataset.north),lo=Number(svg.dataset.low),hi=Number(svg.dataset.high)
  const current=x??Number(svg.dataset.east)
  const u=g.ground(current,north),b=g.bed(current,north)
  const group=svg.querySelector('.sampleLine'),label=host.querySelector('.profileValue')
  const visible=x!==null&&Number.isFinite(u)&&Number.isFinite(b)
  host.tabIndex=0
  host.setAttribute('role','slider')
  host.setAttribute('aria-label','东西剖面取样，使用左右方向键移动。纵横比例不同。')
  host.setAttribute('aria-valuemin',g.x[0])
  host.setAttribute('aria-valuemax',g.x.at(-1))
  host.setAttribute('aria-valuenow',current)
  host.setAttribute('aria-valuetext',`东向 ${number(current)} 米，障碍上界 ${number(u)} 米，地质面 ${number(b)} 米`)
  group.setAttribute('visibility',visible?'visible':'hidden')
  label.hidden=!visible
  if(!visible)return
  const cx=42+281*(current-g.x[0])/g.dx
  group.setAttribute('transform',`translate(${cx} 0)`)
  const dots=group.querySelectorAll('circle')
  dots[0].setAttribute('cy',91-76*(b-lo)/(hi-lo))
  dots[1].setAttribute('cy',91-76*(u-lo)/(hi-lo))
  label.style[cx>180?'right':'left']='auto'
  label.style[cx>180?'left':'right']='10px'
  label.textContent=`东向 ${number(current)} m\n障碍上界 ${number(u)} m\n地质面 ${number(b)} m`
 }
 const clamp=v=>Math.max(g.x[0],Math.min(g.x.at(-1),v))
 const sample=e=>{
  const svg=host.querySelector('.sectionPlot')
  if(svg&&e.target.closest('.sectionPlot')){
   const matrix=svg.getScreenCTM()
   if(!matrix)return
   const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse())
   x=clamp(g.x[0]+(p.x-42)*g.dx/281)
  }else if(x===null)return
  else x=null
  show()
 }
 host.onpointermove=host.onpointerdown=sample
 host.onpointerleave=host.onblur=()=>{x=null;show()}
 host.onkeydown=e=>{
  const svg=host.querySelector('.sectionPlot')
  if(!svg)return
  const step=g.dx/(g.x.length-1),at=x??Number(svg.dataset.east)
  if(e.key==='ArrowLeft'||e.key==='ArrowDown')x=clamp(at-step)
  else if(e.key==='ArrowRight'||e.key==='ArrowUp')x=clamp(at+step)
  else if(e.key==='Home')x=g.x[0]
  else if(e.key==='End')x=g.x.at(-1)
  else if(e.key==='Escape')x=null
  else return
  e.preventDefault();show()
 }
 host.refreshCursor=show
}
