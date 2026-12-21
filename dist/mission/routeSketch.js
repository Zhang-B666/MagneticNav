import {fleetColors as palette} from './resources.js'
import {esc,api} from './archive.js'
const fmt=n=>Number.isFinite(n)?Number(n.toFixed(2)):'—'
const fmtTick=n=>Math.abs(n)<1e-9?'0':Number(n.toFixed(1)).toString()
const coords=p=>p.map(fmt).join(', ')
const status={COMPLETED:'已完成',STOPPED:'已停止',TIME_LIMIT:'到达时限',FAILED:'执行失败',PAUSED:'已暂停',RUNNING:'飞行中'}
const routePalette=['#38bdf8','#a78bfa','#34d399','#fbbf24','#fb7185','#2dd4bf','#f472b6','#60a5fa']

function niceStep(span,target=5){
 const raw=Math.max(span,1e-3)/target
 const pow=10**Math.floor(Math.log10(raw))
 const norm=raw/pow
 const step=norm<=1.2?1:norm<=2.5?2:norm<=5?5:10
 return step*pow
}

function niceTicks(lo,hi,step){
 const first=Math.ceil(lo/step)*step,ticks=[]
 for(let v=first;v<=hi+step*1e-6;v+=step){
  if(ticks.length>14)break
  ticks.push(v)
 }
 return ticks
}

function chart(el,r){
 const paths=r.routes||[r.points],fleet=paths.length>1
 const pts=paths.flat(),idx=fleet?paths.flatMap((a,i)=>a.map((_,j)=>`${i+1}号机 #${j+1}`)):r.indices
 const origin=fleet?null:r.inputs?.start
 const all=origin?[origin,...pts]:pts
 const xs=all.map(p=>p[0]),ys=all.map(p=>p[1])
 const [x0,x1]=[Math.min(...xs),Math.max(...xs)],[y0,y1]=[Math.min(...ys),Math.max(...ys)]
 const padX=Math.max((x1-x0)*0.1,4),padY=Math.max((y1-y0)*0.12,4)
 const W=700,H=348,L=68,R=26,T=26,B=44
 const pw=W-L-R,ph=H-T-B
 const unit=Math.max((x1-x0+padX*2)/pw,(y1-y0+padY*2)/ph,.001)
 const cx=(x0+x1)/2,cy=(y0+y1)/2
 const x=e=>L+pw/2+(e-cx)/unit,y=n=>T+ph/2-(n-cy)/unit
 const vx0=cx-(pw/2)*unit,vx1=cx+(pw/2)*unit,vy0=cy-(ph/2)*unit,vy1=cy+(ph/2)*unit
 const step=niceStep(Math.max(vx1-vx0,vy1-vy0),5)
 const xTicks=niceTicks(vx0,vx1,step),yTicks=niceTicks(vy0,vy1,step)
 const fp=p=>`${x(p[0]).toFixed(2)},${y(p[1]).toFixed(2)}`
 const first=pts[0]
 const hasLead=Boolean(origin&&Math.hypot(origin[0]-first[0],origin[1]-first[1])>0.5)
 const dot=(p,color,rad,stroke='#0c1118')=>`<circle cx="${x(p[0]).toFixed(2)}" cy="${y(p[1]).toFixed(2)}" r="${rad}" fill="${color}" stroke="${stroke}" stroke-width="1.8"/>`

 // Directional chevrons along paths for instant trajectory readability
 const arrows=paths.map((path,k)=>{
  const col=routePalette[k%routePalette.length]||palette[k]||'#38bdf8'
  const marks=[],stepN=Math.max(1,Math.floor(path.length/10))
  for(let i=0;i<path.length-1;i+=stepN){
   const [xA,yA]=[x(path[i][0]),y(path[i][1])],[xB,yB]=[x(path[i+1][0]),y(path[i+1][1])]
   const d=Math.hypot(xB-xA,yB-yA)
   if(d<22)continue
   const mx=(xA+xB)/2,my=(yA+yB)/2,ang=Math.atan2(yB-yA,xB-xA)*180/Math.PI
   marks.push(`<path d="M-3.5,-2.6 L2.5,0 L-3.5,2.6" fill="none" stroke="${col}" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" transform="translate(${mx.toFixed(1)},${my.toFixed(1)}) rotate(${ang.toFixed(1)})"/>`)
  }
  return marks.join('')
 }).join('')

 const scaleMeters=niceStep(pw*unit*0.18,1)
 const scalePx=Math.min(110,Math.max(36,scaleMeters/unit))
 const gridX=xTicks.map(v=>{
  const px=x(v).toFixed(2)
  return `<line x1="${px}" y1="${T}" x2="${px}" y2="${H-B}" stroke="rgba(148,163,184,0.1)" stroke-dasharray="3 3"/><text x="${px}" y="${H-B+18}" text-anchor="middle">${fmtTick(v)}</text>`
 }).join('')
 const gridY=yTicks.map(v=>{
  const py=y(v).toFixed(2)
  return `<line x1="${L}" y1="${py}" x2="${W-R}" y2="${py}" stroke="rgba(148,163,184,0.1)" stroke-dasharray="3 3"/><text x="${L-10}" y="${(Number(py)+3.5).toFixed(2)}" text-anchor="end">${fmtTick(v)}</text>`
 }).join('')

 el.innerHTML=`<div class="diagramFrame"><svg class="planDiagram" viewBox="0 0 ${W} ${H}" role="img" aria-label="东向和北向平面坐标图，单位米">
  <defs><clipPath id="plotClip"><rect x="${L}" y="${T}" width="${pw}" height="${ph}" rx="3"/></clipPath></defs>
  <rect x="${L}" y="${T}" width="${pw}" height="${ph}" fill="#0a0f16" stroke="rgba(148,163,184,0.22)" stroke-width="1" rx="3"/>
  <g font-size="11" font-family="Consolas,monospace" fill="#7c8b9e">${gridX}${gridY}
   <text x="${L-8}" y="${T-10}" text-anchor="end" fill="#94a3b8" font-family="system-ui">北 N (m)</text>
   <text x="${W-R}" y="${H-6}" text-anchor="end" fill="#94a3b8" font-family="system-ui">东 E (m)</text>
  </g>
  <g clip-path="url(#plotClip)">
   ${hasLead?`<path d="M${fp(origin)} L${fp(first)}" stroke="#f59e0b" stroke-width="1.5" stroke-dasharray="4 4"/>${dot(origin,'#f59e0b',4.5)}`:''}
   ${paths.map((path,k)=>{
    const col=routePalette[k%routePalette.length]||palette[k]||'#38bdf8'
    return `<g>
     <polyline fill="none" stroke="${col}" stroke-opacity="0.16" stroke-width="6" stroke-linejoin="round" stroke-linecap="round" points="${path.map(fp).join(' ')}"/>
     <polyline fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" points="${path.map(fp).join(' ')}"/>
     ${pts.length<70?path.map(p=>dot(p,col,3)).join(''):''}
     ${dot(path[0],col,5.5,'#f8fafc')}${dot(path.at(-1),'#f8fafc',4.8,col)}</g>`
   }).join('')}
   ${arrows}
   <circle id="pointFocus" r="8.5" fill="none" stroke="#f59e0b" stroke-width="1.8"/>
  </g>
  <g transform="translate(${L+14},${T+18})" font-family="Consolas,monospace" font-size="10" fill="#94a3b8">
   <path d="M0,10 L4,0 L8,10 L4,7.5 Z" fill="#94a3b8"/><text x="13" y="9">N</text>
  </g>
  <g transform="translate(${W-R-scalePx-12},${H-B-14})" font-family="Consolas,monospace" font-size="10" fill="#94a3b8">
   <rect x="-6" y="-12" width="${scalePx+12}" height="20" rx="4" fill="rgba(10,15,22,0.78)"/>
   <path d="M0,3 V6 H${scalePx.toFixed(1)} V3" fill="none" stroke="#94a3b8" stroke-width="1.2"/>
   <text x="${(scalePx/2).toFixed(1)}" y="-1" text-anchor="middle">${fmtTick(scaleMeters)} m</text>
  </g>
 </svg></div>
 <div class="plotKey">
  ${hasLead?'<span><i style="background:#f59e0b"></i>起飞点连线</span>':''}
  ${fleet?paths.map((path,i)=>`<span><i style="background:${routePalette[i%routePalette.length]}"></i>${i+1} 号机 (${Math.floor(path.length/2)} 线)</span>`).join(''):'<span><i style="background:#38bdf8"></i>首点</span>'}
  <span><i style="background:#f8fafc"></i>末点</span>
  <small>${!fleet&&pts.length<r.count?`抽样显示 ${pts.length.toLocaleString()} / ${r.count.toLocaleString()} 点`:`共 ${pts.length} 个坐标点`}</small>
 </div>
 <div class="pointRead"><output></output><input aria-label="查看点坐标" type="range" min="0" max="${pts.length-1}" value="0" ${pts.length===1?'hidden':''}></div>`
 const slider=el.querySelector('input'),focus=el.querySelector('#pointFocus'),svg=el.querySelector('svg')
 function select(i){
  const p=pts[i]
  focus.setAttribute('cx',x(p[0]).toFixed(2));focus.setAttribute('cy',y(p[1]).toFixed(2))
  el.querySelector('output').innerHTML=`<span class="ptTag">${fleet?esc(idx[i]):'#'+esc(idx[i])}</span><span>E <b>${fmt(p[0])}</b></span><span>N <b>${fmt(p[1])}</b></span><span>Z <b>${fmt(p[2])} m</b></span>`
  slider.value=i
 }
 slider.oninput=()=>select(+slider.value)
 svg.onpointerdown=e=>{
  const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(svg.getScreenCTM().inverse())
  let best=Infinity,j=0
  pts.forEach(([a,b],i)=>{const d=(x(a)-p.x)**2+(y(b)-p.y)**2;if(d<best){best=d;j=i}})
  select(j)
 }
 select(0)
}

function render(el,r,refresh){
 const rec=r.record,ev=r.evidence,inputs=r.inputs,has=r.points.length>0
 const label={history:'历史仿真轨迹',inferred:'源码推导航点',command:'规划器输出',none:'未推导出路线'}[r.kind]
 const select=rec?`<select aria-label="选择历史实验" id="historySelector">${r.records.map(a=>`<option value="${a.id}" ${a.id===rec.id?'selected':''}>${esc(a.name)} · ${status[a.state]||esc(a.state)}</option>`).join('')}</select>`:''

 // Build clean structured KPI cards instead of dense prose wall
 const kpis=[]
 if(r.routes?.length>1){
  const distance=r.routes.reduce((sum,route)=>sum+route.slice(1).reduce((m,p,i)=>m+Math.hypot(p[0]-route[i][0],p[1]-route[i][1]),0),0)
  const n=r.routes.flat().length
  kpis.push(['编队规模',`${r.routes.length} 架`],['总测线数',`${n/2} 条`],['总航点数',`${n}`],['水平总长',`${fmt(distance)} m`])
 }else if(has){
  kpis.push([rec?'轨迹点数':'航点数',r.count.toLocaleString('zh-CN')])
  if(r.count>1)kpis.push(['水平总长',`${fmt(r.horizontal_m)} m`])
  if(inputs?.y_lines?.length>1)kpis.push(['测线间距',`${fmt(Math.abs(inputs.y_lines[1]-inputs.y_lines[0]))} m`])
  else if(r.turns!=null)kpis.push(['大角度转向',`${r.turns} 处`])
  kpis.push(['测区',rec?rec.terrain:(inputs?.terrain||'当前测区')])
 }

 const note=[]
 if(rec)note.push(`历史记录 ${rec.id}（${status[rec.state]||rec.state}），当前草稿修改不影响历史曲线`)
 else if(r.kind==='inferred')note.push(`基于静态源码解析推导${inputs?.mode==='online'?'单步':''}航点，未执行上传代码`)
 else if(inputs?.y_lines?.length>1)note.push(`东西往返 ${inputs.y_lines.length} 条固定测线 · 按当前测区边界生成`)
 if(r.uniform_step)note.push(`等距步进 ΔE=${fmt(r.step[0])}m, ΔN=${fmt(r.step[1])}m`)

 const signature=ev?`<div class="analysisFacts"><b>${esc(ev.signature)}</b><small>${esc(r.code_file)} · L${ev.start}–${ev.end}</small></div>
  ${ev.doc?`<p>源码说明：${esc(ev.doc)}</p>`:''}
  <p>结构统计：${ev.loops} 循环 · ${ev.branches} 分支 · ${ev.returns.length} 返回${ev.keys.length?' · 访问键 '+esc(ev.keys.join('、')):''}</p>
  ${ev.calls.length?`<p>调用函数：${esc(ev.calls.join(' · '))}</p>`:''}
  ${r.evaluated?`<p>推导行号：${r.evaluated.join('、')}</p>`:''}
  ${ev.formulas.length?'<p>坐标表达式</p><pre>'+esc(ev.formulas.map(a=>a.line+'  '+a.expr).join('\n'))+'</pre>':''}
  <small>SHA-256: ${r.sha256.slice(0,16)}</small>
  <pre>${esc(r.snippet.split('\n').map((line,i)=>(i+ev.start)+'  '+line).join('\n'))}</pre>`:''

 el.innerHTML=`<div class="routeHead"><strong id="routeFamily">${label}</strong>${select}${ev?'<button id="exportAnalysis">导出依据</button>':''}</div>
  ${note.length?`<p id="routeIntro">${esc(note.join(' · '))}</p>`:''}
  ${kpis.length?`<div class="routeKpis">${kpis.map(([k,v])=>`<div><small>${esc(k)}</small><b>${esc(v)}</b></div>`).join('')}</div>`:''}
  ${r.reason?`<div class="noSketch">${esc(r.reason)}</div>`:''}
  ${r.outside?`<p class="issue">${r.outside} 个航点超出地形或高度边界，请检查测区与净空设置。</p>`:''}
  ${!has&&ev?.sites?.length?`<section class="codeSites"><div>源码关键步骤 <small>按行号排列</small></div>
    ${ev.sites.map(s=>`<div><small>L${s.line}</small><b>${esc(s.kind)}</b><code>${esc(s.expression)}</code></div>`).join('')}</section>`:''}
  <div id="routeImage"></div>
  ${has?`<div class="analysisSource">数据源：${esc(r.source)}${rec?' · 按时间顺序连接':' · 水平长度不含起飞连线'}</div>`:''}
  ${signature?`<details ${has?'':'open'}><summary>代码结构分析 · ${esc(r.code_file)} (L${ev.start})</summary>${signature}</details>`:''}
  ${inputs?`<details><summary>输入参数与完整坐标表</summary>${r.routes?`<pre>${esc(r.routes.map((a,i)=>(i+1)+' 号机 (E, N, Z m)\n'+a.map(coords).join('\n')).join('\n\n'))}</pre>`:`<p>起点 (E, N, Z): ${coords(inputs.start)} m</p><pre>${esc(JSON.stringify(inputs,null,2))}</pre>${has?`<pre>${esc(r.points.map((p,i)=>r.indices[i]+'  '+coords(p)).join('\n'))}</pre>`:''}`}</details>`:''}`
 el.dataset.kind=r.kind
 if(rec)el.querySelector('select').onchange=e=>refresh(e.target.value)
 if(has)chart(el.querySelector('#routeImage'),r)
 if(ev){
  el.querySelector('#exportAnalysis').onclick=()=>{
   const link=document.createElement('a')
   link.href=URL.createObjectURL(new Blob([JSON.stringify(r,null,2)],{type:'application/json'}))
   link.download='航线分析-'+(rec?.id||r.sha256.slice(0,10))+'.json'
   link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)
  }
 }
}

export function analyzeRoute(el,payload){
 let seq=0,timer
 async function refresh(run){
  const id=++seq
  el.dataset.kind='loading'
  el.textContent='正在分析入口、任务输入与航点轨迹…'
  try{
   const r=await api('library/analysis',{...payload(),run})
   if(id===seq&&el.isConnected)render(el,r,refresh)
  }catch(error){
   if(id===seq&&el.isConnected){el.dataset.kind='error';el.textContent='无法完成分析 · '+error.message}
  }
 }
 refresh()
 return ()=>{seq++;clearTimeout(timer);el.dataset.kind='loading';el.textContent='参数已变更，重新分析轨迹…'
   timer=setTimeout(()=>{if(el.isConnected)refresh()},280)}
}
