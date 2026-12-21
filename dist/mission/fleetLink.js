// A copy to a particular peer is one delivery attempt. These counts must
// never be used as counts of unique measurements for the survey.
const fields=[
 ['range_m','通信距离（米）',500,1,1000000],
 ['delay_ms','单程延迟（毫秒）',100,0,60000],
 ['loss_pct','范围内丢包率（%）',5,0,100],
 ['seed','随机种子',42,0,2147483647]
]

export function fleetSettings(root,draft,persist,toast){
 const config={enabled:!!draft.communication?.enabled}
 root.innerHTML='<label class="radioOption"><input type="checkbox" id="commEnabled">模拟机间观测共享</label>'+
  '<div class="libForm" id="commFields">'+fields.map(([key,label,,min,max])=>
   '<label>'+label+'<input type="number" min="'+min+'" max="'+max+'" step="'+(key==='seed'?1:'any')+'" required data-comm="'+key+'"></label>').join('')+'</div><p></p>'
 const box=root.querySelector('#commEnabled'),inputs=root.querySelector('#commFields')
 const display=()=>{
  inputs.hidden=!config.enabled
  root.querySelector('p').textContent=config.enabled?
   '每条有效读数各发给其余飞机一次。按发送时两机间距判断，超距不送。延迟按仿真时间计算，无中继。'+
   (draft.planner==='fixed_lawnmower'?'固定测线不随收包改变。':'在线分段规划可读取已送达的同伴观测。'):
   '各机独立采样。全机汇总图包含各机本地读数，不代表任何一架飞机在飞行中掌握的测区。'
 }
 const save=()=>{draft.communication={...config};persist()}
 box.checked=config.enabled
 box.onchange=()=>{config.enabled=box.checked;display();save()}
 for(const [key,label,initial,min,max] of fields){
  const input=root.querySelector('[data-comm="'+key+'"]')
  config[key]=draft.communication?.[key]??initial
  input.value=config[key]
  input.onchange=()=>{
   if(!input.validity.valid||!Number.isFinite(input.valueAsNumber)){
    input.value=config[key]
    toast(label+'需在 '+min+'–'+max+' 之间'+(key==='seed'?'且为整数':'')+'，已保留原值')
    return
   }
   config[key]=input.valueAsNumber
   save()
  }
 }
 display()
}

export function fleetCondition(draft){
 const c=draft.communication
 const flight=draft.planner==='fixed_lawnmower'?'按分区首条测线起飞，定高飞行，通信不改变航线':
  '各机从南北分区的西侧中点起飞，规划器分别运行，航点须留在各自分区'
 return flight+(c?.enabled?'。机间直传距离 '+c.range_m+' 米，单程延迟 '+c.delay_ms+
  ' 毫秒，范围内丢包率 '+c.loss_pct+'%，随机种子 '+c.seed:'。未启用机间通信')
}

export function fleetMonitor(root,draft,result,tracked,finishedRun){
 if(!draft.communication?.enabled)return
 if(!root.firstChild){
  root.innerHTML='<h3>机间观测共享</h3><div class="data"><span>已送达 / 尝试投递</span><b></b></div>'+
   '<div class="deliveryBar" aria-hidden="true"><i></i><i></i><i></i><i></i></div>'+
   '<div class="linkLegend"><span></span><span></span><span></span><span></span></div>'+
   '<p>一条读数发往两架飞机，计两次投递。</p><div class="data"><span></span><b></b></div>'+
   '<a download hidden>下载机间投递日志 ↓</a>'
 }
 const c=result?.communication
 const values=[c?.delivered,c?.out_of_range,c?.lost,c?.pending]
 const total=c?.attempted
 root.querySelector('b').textContent=c?.enabled?c.delivered+' / '+total:'待采样'
 const detail=root.querySelectorAll('.data')[1]
 detail.firstChild.textContent=(tracked+1)+' 号机 · 同伴送达'+(draft.planner==='fixed_lawnmower'?'':' / 已传给规划器')
 const received=c?.received_by_uav?.[tracked]??(tracked===0?c?.leader_received:null)
 detail.lastChild.textContent=(received??'—')+(draft.planner==='fixed_lawnmower'?'':' / '+(c?.passed_to_planner?.[tracked]??'—'))
 const link=root.querySelector('a')
 link.hidden=!finishedRun||!c?.enabled
 if(!link.hidden)link.href='/api/v3/runs/'+encodeURIComponent(finishedRun)+'/communication.csv'
 root.querySelectorAll('i').forEach((el,i)=>el.style.width=(total?values[i]/total*100:0)+'%')
 root.querySelectorAll('.linkLegend span').forEach((el,i)=>{
  el.textContent=['送达','超距','丢包','在途'][i]+' '+(values[i]??'—')
 })
}

// Same survey margins as SimulationEngine._fit_domain_to_terrain. Preview
// starting locations only. A live v2 route cannot be predicted in advance.
export function bandStarts(grid,count,altitude){
 const margin=span=>Math.min(Math.max(.025*Math.max(span,2),1),.2*Math.max(span,2))
 const west=grid.x[0]+margin(grid.dx)
 const south=grid.y[0]+margin(grid.dy)
 const step=(grid.dy-2*margin(grid.dy))/count
 return Array.from({length:count},(_,i)=>[[west,south+(i+.5)*step,altitude]])
}

export function measuredSource(root,draft,refresh){
 const section=document.createElement('div')
 root.prepend(section)
 const note=document.createElement('p')
 const count=document.createElement('span')
 count.dataset.accepted=''
 const select=leader=>{
  for(const button of section.querySelectorAll('button'))button.setAttribute('aria-pressed',String((button.dataset.source==='leader')===leader))
  note.textContent=leader?'1 号机自采和已从同伴收到的读数，经筛选后入图。':'汇总各机本地读数，覆盖所有飞机，不受机间丢包影响。'
  note.prepend(count)
  refresh(leader)
 }
 if(draft.communication?.enabled){
  section.innerHTML='<div class="fieldSwitch" role="group" aria-label="观测来源"><button data-source="fleet">全机本地汇总</button><button data-source="leader">1 号机可见</button></div>'
  for(const button of section.querySelectorAll('button'))button.onclick=()=>select(button.dataset.source==='leader')
 }
 section.append(note)
 select(false)
}
