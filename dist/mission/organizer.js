import {english,generatedName} from './i18n/catalog.js'
import {api,owner,active,status,esc,compare} from './archive.js'
const flightLabel=k=>({webots:'Webots',kinematic:'运动学'})[k]||k
const endLabel=r=>r.state==='stopped'&&r.last<0?'已取消排队':
 r.state==='queued'&&r.queue_position?'排队第 '+r.queue_position+' 位':
 ['paused','PAUSED'].includes(r.state)?'已暂停 · 已让出名额':
 r.state==='TIME_LIMIT'&&r.verification_steps?'到达 '+r.verification_steps+' 步验证上限':status[r.state]||r.state
const $=id=>document.getElementById(id)

// Older surveys archived ground-station packets, not inter-aircraft transfers.
// Read their own request and result without opening an editor or touching a draft.
export async function openSurveyRecord(dialog,id,toast){
 if(typeof id!=='string'||!/^exp_[a-f0-9]{12}$/.test(id)){
  const message='测区记录编号无效，请从实验记录中重新选择。'
  if(toast)toast(message)
  else dialog('历史测区记录','<p>'+message+'</p>')
  return
 }
 const list=$('records')?.closest('.organize')
 const source=document.activeElement
 if(list){
  list.hidden=true
  list.insertAdjacentHTML('afterend','<section id="surveyRecord"><button id="backToRecords">‹ 返回实验记录</button><h3>历史测区 · 只读摘要</h3><div data-survey-summary></div></section>')
  $('backToRecords').onclick=()=>{
   $('surveyRecord').remove()
   list.hidden=false
   source?.focus()
  }
  $('backToRecords').focus()
 }else dialog('历史测区 · 只读摘要','<section id="surveyRecord"><div data-survey-summary></div></section>',true)
 const panel=$('surveyRecord').querySelector('[data-survey-summary]')
 panel.textContent='正在读取测区记录…'
 try{
  const response=await fetch('/api/survey/result',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({id}),signal:AbortSignal.timeout(25000)})
  const text=await response.text()
  if(!panel.isConnected)return
  if(!response.ok)throw Error(response.status===404?'测区记录不存在或文件已移走。':'暂时无法读取测区记录。')
  const {state,label,result:r}=JSON.parse(text)
  if(r?.id&&r.id!==id)throw Error('归档编号与请求不符，已停止显示。')
  const row=(name,value)=>'<div class="data"><span>'+name+'</span><b>'+esc(value??'未记录')+'</b></div>'
  const num=(n,unit)=>Number.isFinite(n)?Number(n.toFixed(4))+' '+unit:'未记录'
  let html=row('记录编号',id)+row('归档状态',r?.completed_route===false?'达到时限，未飞完全程':status[state]||'状态未记录')
  if(r){
   const opt=r.options||{},packets=r.packets
   const radio={ideal:'理想投递',limited:'受限链路',off:'未启用',ns3:'ns-3 无线网络重放'}[opt.radio]
   html+=row('测区编号',r.terrain)+row('飞行后端',flightLabel(opt.backend))+
    row('无人机数量',num(r.tracks?.length??opt.count,'架'))+row('归档时长（含接收汇总）',num(r.duration,'仿真秒'))+
    row('地面站链路',radio)+row('地面站收到 / 机载采集', (r.received??'未记录')+' / '+(packets?.length??'未记录')+' 包')
   if(Number.isFinite(r.observations))html+=row('收到的探头读数 / 全部读数',(r.received_observations??'未记录')+' / '+r.observations+' 条')
   html+='<p>每包记录一架飞机一次采样，'+(opt.array?'同一时刻的多个探头读数合为一包。':'每包对应一条读数。')+'这里统计地面站收包，不能据此推断各机之间分享了多少观测。</p>'
   const p=packets?.[0]
   if(p&&Number.isInteger(p.uav)&&Number.isFinite(p.t)){
    html+='<p>归档首包来自 '+(p.uav+1)+' 号机，在 '+num(p.t,'仿真秒')+' 采样。'+
     (Number.isFinite(p.nt)?'首个探头的模拟磁异常为 '+num(p.nt,'纳特斯拉')+'。':'')+
     (Number.isFinite(p.arrival)?'地面站在 '+num(p.arrival,'仿真秒')+' 收到。':'归档中没有该包的到达时间。')+'</p>'
   }
   html+='<button class="route" id="surveyDownload">下载完整记录（JSON）<small>包含归档配置、各机航迹和采样包明细</small></button>'
  }else html+='<p>'+esc(label||'尚无可用的测区结果。')+'</p>'
  panel.innerHTML=html
  if(r)$('surveyDownload').onclick=()=>{
   const link=document.createElement('a')
   link.download=id+'.json'
   link.href=URL.createObjectURL(new Blob([text],{type:'application/json'}))
   link.click()
   setTimeout(()=>URL.revokeObjectURL(link.href),2000)
  }
 }catch(error){
  if(panel.isConnected)panel.textContent=error.name==='Error'?error.message:'测区记录读取失败，请稍后重试。'
 }
}

async function compareResearch(rows,dialog){
 const pair=await Promise.all(rows.map(async r=>{
   const [details,state]=await Promise.all(['details','run'].map(async op=>{
     const res=await fetch('/api/'+op+'/'+r.id)
     if(!res.ok)throw Error('无法读取科研记录 '+r.id)
     return res.json()
   }))
   return {details,state,r}
 }))
 if(!$('compare')||!$('dialog').open)return
 const conditions=({details:d})=>({规划器:d.planner,算法版本:d.config?._web_external_planner?.sha256,算法参数:d.config?._web_external_planner?.options,通信:d.config?._communication,机数:d.draft?.aircraft_count||1,测线数:d.planner==='fixed_lawnmower'?d.config?._web_survey_lines:null,场景版本:d.config?._collision?.revision,磁场编号:d.config?._forward?.key,磁体耦合:d.config?._field_coupling,控制器:d.config?._web_control,动力模型:d.config?._quad?.digest,预算:d.config?.drone?.max_steps,机型:d.draft?.vehicle_asset,探头:d.config?.magnetometers,测区:d.draft?.terrain_asset??'内置',地磁:d.draft?.earth_field,磁体:d.draft?.ore_bodies,地层:d.draft?.geology,飞行器:d.draft?.drone,后端:d.backend,执行方式:d.profile})
 const a=conditions(pair[0]),b=conditions(pair[1])
 const changed=Object.keys(a).filter(k=>JSON.stringify(a[k])!==JSON.stringify(b[k]))
 const field=(title,fn)=>`<tr><td>${title}</td>${pair.map(p=>`<td>${esc(fn(p)??'未记录')}</td>`).join('')}</tr>`
 dialog('自定义实验对比',`<p>草稿与已知参数差异　${changed.join('、')||'未发现差异'}。这里只列出已有记录，缺失参数和不同预算会影响结果，不自动判定优劣。</p>
 <table class="researchTable">${field('规划器',p=>p.r.planner_name||p.r.planner)}${field('实验编号',p=>p.r.id)}${field('配置来源',p=>p.r.effective?'生效配置':'无生效快照')}
 ${field('无人机数量',p=>p.details.draft?.aircraft_count||1)}${field('固定测线数',p=>p.details.planner==='fixed_lawnmower'?p.details.config?._web_survey_lines:'不适用')}
 ${field('算法摘要',p=>p.details.config?._web_external_planner?.sha256?.slice(0,12)??(p.details.planner?.startsWith('plugin_')?null:'内置'))}
 ${field('观测共享',p=>{const c=p.state.communication??p.details.config?._communication;return c?.enabled?c.range_m+' 米 · '+c.delay_ms+' 毫秒 · 丢包 '+c.loss_pct+'% · 种子 '+c.seed:c?'关闭':null})}
 ${field('送达 / 尝试投递',p=>{const c=p.state.communication;return c?.enabled?c.delivered+' / '+c.attempted:null})}
 ${field('1 号机可见读数',p=>p.state.leader_observation_map?.accepted)}
 ${field('碰撞场景',p=>p.details.config?._collision?.revision?.slice(0,10))}${field('正演磁场',p=>p.details.config?._forward?.key?.slice(0,10))}
 ${field('结束状态',p=>endLabel(p.r))}${field('仿真秒数',p=>p.state.time_s)}${field('采集条数',p=>p.state.samples)}
 ${field('飞行后端',p=>flightLabel(p.details.backend))}${field('跟踪速度（米/秒）',p=>p.details.speed)}
 ${field('有效入图读数',p=>p.state.observation_map?.accepted)}${field('覆盖格 / 总格',p=>{const m=p.state.observation_map;return m?m.cells.length+' / '+(m.nx*m.ny):null})}
 ${field('规划器采用条数',p=>{const counts=Object.values(p.details.accepted_by_sensor||{});return counts.length?counts.reduce((a,b)=>a+b,0):null})}
 <tr><td>详情</td>${rows.map(r=>`<td><a target="_blank" rel="noopener" href="review.html?run=${r.id}">原始记录 ↗</a></td>`).join('')}</tr></table>
 <p>送达次数按发送方和接收方逐对统计。采集条数按原始探头读数计，同一格可有多条有效读数。只有求解器明确接纳的记录才计入采用条数。</p>`,true)
}

// The server prefixes custom runs with the planner name. Preserve user titles.
function historyName(r){
 const name=r.name||r.id
 const i=r.source==='single'?name.indexOf(' · '):-1
 const title=i<0?name:name.slice(i+3)
 const prefix=i<0?'':esc(name.slice(0,i))+' · '
 return prefix+'<span'+(generatedName(title)?'':' translate="no"')+'>'+esc(title)+'</span>'
}
export async function organizer(dialog,open,notify,s){
 dialog('实验记录',`<div class="organize"><aside><button id="newFolder">＋ 新建文件夹</button><div id="folderList"></div></aside>
 <section><div id="folderHead" class="libLine"></div><div id="folderForm"></div>
 <div id="filters" class="libLine"><input id="search" type="search" placeholder="名称、算法、编号或日期" aria-label="搜索实验"><select id="category"><option value="">全部类型</option><option value="team">三机测线</option><option value="solo">单机测线</option><option value="customOne">自定义单机</option><option value="customFleet">自定义多机</option><option value="survey">测区任务</option></select></div>
 <div class="libLine manage"><label><input type="checkbox" id="checkAll"> 全选</label><select id="targetFolder" aria-label="目标文件夹"></select><button id="addFolder">加入</button><button id="removeFolder">移出</button><button id="compare" disabled>对比所选</button><button id="trashSelected" disabled>删除所选</button></div>
 <p id="sources">正在核对记录…</p><div id="records"></div></section></div>`,true)
 const root=$('records'),checked=new Set()
 let folder='',trash=[],items=[],folders=[],errors=[],visible=[]
 function say(msg){if(root.isConnected)$('sources').textContent=msg}
 async function fetchList(){
   const data=await api('catalog')
   if(!root.isConnected)return
   ;({items,trash,folders,errors}=data)
   if(!folders.some(f=>f.id===folder)&&!['none','trash'].includes(folder))folder=''
   checked.clear()
   render()
 }
 async function mutate(action,args){
   try{
     const reply=await api('folders',{action,folder,...args})
     if(!root.isConnected)return
     if(action==='create'||action==='add')folder=reply.folder
     if(action==='delete')folder=''
     $('folderForm').replaceChildren()
     await fetchList()
   }catch(e){say(e.message)}
 }
 function form(action){
   const deleting=action==='delete'
   const name=folders.find(f=>f.id===folder)?.name||''
   $('folderForm').innerHTML=`<form class="libLine">${deleting?`<span>删除“${esc(name)}”？保留所有实验。</span>`:`<input id="folderName" placeholder="文件夹名称" maxlength="60" required value="${action==='rename'?esc(name):''}">`}
    <button class="primary" type="submit" id="saveFolder">${deleting?'确认删除':action==='rename'?'保存':'创建'}</button><button type="button" id="cancelFolder">取消</button></form>`
   $('folderName')?.focus()
   $('cancelFolder').onclick=()=>$('folderForm').replaceChildren()
   $('folderForm').querySelector('form').onsubmit=e=>{e.preventDefault();mutate(action,{name:$('folderName')?.value})}
 }
 async function recycle(ids){
   const restore=folder==='trash'
   if(!restore&&!confirm(document.documentElement.lang==='en'?'Move the selected experiments ('+ids.length+') to Trash? The original data will be kept and you can restore the runs to their folders.':'将选中的 '+ids.length+' 个实验移到“已删除”？可恢复到原来的文件夹，原始数据会保留。'))return
   try{
    await api('recycle',{scope:'record',ids,action:restore?'restore':'delete'})
    await fetchList()
   }catch(err){say(err.message)}
 }
 const rowsInView=()=>folder==='trash'?trash:items
 const finished=r=>['completed','complete','failed','partial','time_limit','interrupted','stopped','cancelled','canceled','finished'].includes(r.state.toLowerCase())
 function belongs(r,id){if(id==='trash')return true;return !id|| (id==='none'?!r.folders.length:r.folders.includes(id))}
 function render(){
   const selected=folders.find(f=>f.id===folder)
   const tabs=[{id:'',name:'全部实验'},{id:'none',name:'未归类'},...folders,{id:'trash',name:'已删除'}]
   $('folderList').innerHTML=tabs.map(f=>`<button data-folder="${f.id}" aria-pressed="${f.id===folder}"><span ${folders.includes(f)?'translate="no"':''}>${esc(f.name)}</span><small>${f.id==='trash'?trash.length:items.filter(r=>belongs(r,f.id)).length}</small></button>`).join('')
   for(const b of $('folderList').querySelectorAll('button'))b.onclick=()=>{
     folder=b.dataset.folder;checked.clear();$('folderForm').replaceChildren();$('search').value='';$('category').value='';render()
   }
   $('folderHead').innerHTML=`<h3 ${selected?'translate="no"':''}>${esc(tabs.find(f=>f.id===folder).name)}</h3>${selected?'<button id="renameFolder">重命名</button><button id="deleteFolder">删除文件夹</button>':''}`
   if(selected){
     $('renameFolder').onclick=()=>form('rename')
     $('deleteFolder').onclick=()=>form('delete')
   }
   $('removeFolder').hidden=!selected
   $('targetFolder').innerHTML=folders.filter(f=>f.id!==folder).map(f=>`<option translate="no" value="${f.id}">${esc(f.name)}</option>`).join('')||'<option value="">暂无其他文件夹</option>'
   $('targetFolder').disabled=!$('targetFolder').value
   for(const id of ['targetFolder','compare','addFolder'])$(id).hidden=folder==='trash'
   $('trashSelected').textContent=folder==='trash'?'恢复所选':'删除所选'
   renderRows()
 }
 function selectedRows(){return rowsInView().filter(r=>checked.has(r.id))}
 function update(){
   const rows=selectedRows(),n=rows.length
   const compatible=rows.every(r=>r.source==='quick'&&r.last>=0&&!active(r))||rows.every(r=>r.source==='single')
   $('compare').disabled=n!==2||!compatible
   $('compare').textContent='对比所选'+(n?' ('+n+')':'')
   $('addFolder').disabled=!n||!$('targetFolder').value
   $('removeFolder').disabled=!n
   $('trashSelected').disabled=!n||folder!=='trash'&&!rows.every(finished)
   $('checkAll').checked=visible.length>0&&visible.every(r=>checked.has(r.id))
   $('checkAll').indeterminate=n>0&&!$('checkAll').checked
   say(folder==='trash'?'恢复后保留原有文件夹归属。已删除的实验仍占用磁盘空间。':errors.length?errors.join(' / '):n===2&&!compatible?'请选择两条已归档的新测线，或两条自定义实验记录。':'共 '+visible.length+' 条 · 同一实验可以加入多个文件夹。')
 }
 function renderRows(){
   const q=$('search').value.trim().toLowerCase(),kind=$('category').value
   visible=rowsInView().filter(r=>{
     const date=r.created?new Date(r.created*1000).toLocaleString('sv-SE'):''
     r.date=date
     const category=r.source==='single'?(r.aircraft_count>1?'customFleet':'customOne'):r.mode
     return belongs(r,folder)&&(!kind||kind===category||kind===r.source)&&(!q||[r.name,english(r.name),r.id,r.planner,r.vehicle,date].join(' ').toLowerCase().includes(q))
   })
   root.innerHTML=visible.map(r=>{
     const label=r.source==='single'?[r.aircraft_count>1?'自定义多机':'自定义单机',flightLabel(r.backend)].filter(Boolean).join(' · '):r.source==='survey'?'测区航测':r.mode==='team'?(r.config.radio?'三机 · 开通信':'三机 · 关通信'):'单机测线'
     const detail=r.summary?' · '+r.last+' 秒 · 任务图 '+r.summary.count+'/'+r.summary.sources:''
     const watching=r.source==='single'&&!finished(r)
     const url=r.source==='single'?(watching?'/?bench=1&watch=':'review.html?run=')+encodeURIComponent(r.id):'/?log='+encodeURIComponent(r.id)
     const disabled=r.last<0&&!active(r)
     const action=watching||active(r)?'查看进度':r.source==='single'?'复盘':'回放'
     const button=r.source==='survey'?`<button data-survey="${esc(r.id)}">查看摘要</button>`:
      disabled?'':r.mode==='legacy'||s.kind==='live'?`<a target="_blank" rel="noopener" href="${esc(url)}">${action} ↗</a>`:`<button data-log="${esc(r.id)}">${action}</button>`
     const can=r.source==='quick'&&!active(r)&&r.last>=0
     const tags=folders.filter(f=>r.folders.includes(f.id)).map(f=>f.name).join('、')
     return `<div class="row log"><input type="checkbox" aria-label="选择 ${esc(r.name)}" value="${esc(r.id)}" ${checked.has(r.id)?'checked':''}><div>${historyName(r)}<small>${esc([r.date,label,endLabel(r)].join(' · ')+detail+(r.error?' · '+r.error:''))}</small>${tags?`<small>归档于 ${esc(tags)}</small>`:''}</div>${can?`<a class="package" href="/api/v2/export/${esc(r.id)}" download>下载包</a>`:''}${button}<button class="recordRemove" data-record="${esc(r.id)}" ${finished(r)?'':'disabled title="实验尚未结束"'}>${folder==='trash'?'恢复':'删除'}</button></div>`
   }).join('')||'<p>这里还没有实验。可在“全部实验”中勾选记录后加入文件夹。</p>'
   for(const box of root.querySelectorAll('input'))box.onchange=()=>{
      if(box.checked)checked.add(box.value);else checked.delete(box.value)
      update()
   }
   for(const b of root.querySelectorAll('[data-record]'))b.onclick=()=>recycle([b.dataset.record])
   for(const b of root.querySelectorAll('[data-survey]'))b.onclick=()=>openSurveyRecord(dialog,b.dataset.survey,notify)
   for(const b of root.querySelectorAll('[data-log]'))b.onclick=async()=>{
     b.disabled=true
     try{const log=await api('read',{id:b.dataset.log,owner});if(root.isConnected)await open(log)}catch(e){b.disabled=false;say(e.message)}
   }
   update()
 }
 $('trashSelected').onclick=()=>recycle([...checked])
 $('newFolder').onclick=()=>form('create')
 $('addFolder').onclick=()=>mutate('add',{ids:[...checked],folder:$('targetFolder').value})
 $('removeFolder').onclick=()=>mutate('remove',{ids:[...checked]})
 $('checkAll').onchange=e=>{checked.clear();if(e.target.checked)for(const r of visible)checked.add(r.id);renderRows()}
 $('compare').onclick=async()=>{
   $('compare').disabled=true
   try{
     const pair=selectedRows()
     if(pair[0].source==='single')await compareResearch(pair,dialog)
     else await compare([...checked],dialog,s)
   }catch(e){if(root.isConnected){update();say(e.message)}}
 }
 $('search').oninput=$('category').onchange=()=>{checked.clear();renderRows()}
 try{await fetchList()}catch(e){say('读取失败 · '+e.message)}
}
