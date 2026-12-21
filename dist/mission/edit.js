import {ranges,names,lanes,defaults,checkOre} from './scenario.js'
import {fieldPlot} from './plots.js'
import {esc} from './archive.js'
const $=id=>document.getElementById(id)
export function setupEditor(s,actions){
 const {configure,notify,showTab,copy}=actions
 const hint=()=>s.kind==='draft'?'':s.kind==='live'?'<p>飞行中可以查看参数。归档后可复制本次配置进行编辑。</p>':'<p>当前记录的条件已锁定。</p><button id="duplicate" class="primary">复制为新实验</button>'
 function readonly(panel){
   if(s.kind==='draft')return
   for(const el of panel.querySelectorAll('input,select,.modify'))el.disabled=true
   if(s.kind==='replay')panel.querySelector('#duplicate').onclick=copy
 }
 function settings(){
   const c=s.config,p=$('settings')
   p.innerHTML='<h2>任务设置</h2>'+hint()+
     '<label for="name">实验名称</label><input id="name" type="text" maxlength="70" value="'+esc(s.name)+'">'+
     '<label>飞行模式<select id="flightMode"><option value="team">三机分区</option><option value="solo">单机测量</option></select></label>'+
     (c.mode==='solo'?'<label>单机航线<select id="lane">'+lanes.map((v,i)=>'<option value="'+i+'">'+v+'</option>').join('')+'</select></label>':
     '<label>机间摘要交换与中继<input id="radio" type="checkbox"></label>')+
     '<label>名义离地高度 (m)<input type="number" id="height" min="12" max="24" step="1" value="'+c.height+'"></label>'+
     '<p>沿地预设测线 · 采样 120 秒。每秒一组四探头观测。'+(c.mode==='team'&&c.radio?'飞行后继续中继 12 秒。':'')+'</p>'+
     '<h3>测区与方法</h3><p>阿尔卑斯山实景露头，计算范围 156 × 156 米。按机载观测重建垂向磁异常。预设航迹不随通信改变。噪声取自同一份固定记录，便于复制后比较。</p>'+
     '<div class="actions"><button id="vehicleImport">无人机设置</button><button id="algorithmImport">导入巡航算法</button></div>'+
     '<button class="route" id="source">查看场景来源与原片 ↗</button>'
   $('vehicleImport').onclick=()=>s.openLibrary(1)
   $('algorithmImport').onclick=()=>s.openLibrary(2)
   $('source').onclick=()=>$('about').click()
   $('name').oninput=e=>{s.name=e.target.value;s.dirty=true}
   $('flightMode').value=c.mode
   $('flightMode').onchange=e=>actions.mode(e.target.value)
   if($('lane')){$('lane').value=c.lane;$('lane').onchange=e=>{c.lane=+e.target.value;configure()}}
   if($('radio')){$('radio').checked=c.radio;$('radio').onchange=e=>{c.radio=e.target.checked;configure();settings()}}
   $('height').onchange=e=>{
     if(!e.target.checkValidity()||!e.target.value){e.target.value=c.height;notify('高度需为 12 至 24 米的整数');return}
     c.height=+e.target.value;configure()
   }
   readonly(p)
 }
 function geology(){
   const p=$('geology'),o=s.config.ores[s.slot],locked=s.kind!=='draft'
   const titles={x:'东向 X (m)',y:'北向 Y (m)',depth:'中心埋深 (m)',sx:'局部长轴缩放',sy:'局部横轴缩放',sz:'厚度缩放',yaw:'绕竖轴旋转 (°)',gain:'总磁矩倍率'}
   p.innerHTML='<h2>矿体编辑</h2>'+hint()+
     '<div id="slots" class="segment">'+s.config.ores.map((v,i)=>'<button data-ore="'+i+'" class="'+(s.slot===i?'on ':'')+(v.gain?'':'off')+'">M'+(i+1)+(v.gain?'':' · 关')+'</button>').join('')+'</div>'+
     '<canvas id="pick" aria-label="点击或拖动设置矿体中心"></canvas><small>'+(locked?'查看四个矿体的位置与参数':'点选或拖动中心 · 设为零磁矩可关闭')+'</small>'+
     '<label>不规则外形<select id="shape">'+names.map((v,i)=>'<option value="'+i+'">'+v+'</option>').join('')+'</select></label>'+
     Object.keys(titles).map(k=>'<label>'+titles[k]+'<input data-key="'+k+'" type="number" min="'+ranges[k][0]+'" max="'+ranges[k][1]+'" step="any" value="'+o[k]+'"></label>').join('')+
     '<div id="warning" role="alert"></div><p>位置按测区原点计算，深度从中心正上方的地表向下量。倍率为 1 时保持该形态的基准总磁矩。</p>'+
     '<div class="actions"><button class="modify" id="restore">重置本体</button><button id="done" class="primary">返回监测</button></div>'
   for(const b of p.querySelectorAll('[data-ore]'))b.onclick=()=>{s.slot=+b.dataset.ore;geology();s.dirty=true}
   const inputs=[...p.querySelectorAll('[data-key]')]
   const shape=$('shape')
   shape.value=o.shape
   const apply=()=>{
     if(locked)return
     if(inputs.some(e=>!e.value||!e.checkValidity())){
       $('warning').textContent='请输入范围内的数值，修改尚未生效'
       return
     }
     const next={shape:+shape.value}
     for(const box of inputs)next[box.dataset.key]=+box.value
     const issue=checkOre(s.site,next)
     $('warning').textContent=issue?issue+'。尚未应用。':''
     if(issue)return
     Object.assign(o,next)
     configure();fieldPlot($('pick'),s,true)
   }
   for(const b of [...inputs,shape])b.onchange=apply
   $('restore').onclick=()=>{s.config.ores[s.slot]=defaults(s.site).ores[s.slot];configure();geology()}
   $('done').onclick=()=>showTab('monitor')
   const pick=$('pick')
   function point(e){
     const r=pick.getBoundingClientRect(),z=156/Math.min(r.width,r.height)
     const x=Math.round((e.clientX-r.left-r.width/2)*z),y=Math.round((r.height/2-e.clientY+r.top)*z)
     if(Math.abs(x)>78||Math.abs(y)>78)return
     inputs[0].value=x;inputs[1].value=y
   }
   if(!locked){
     pick.onpointerdown=e=>{pick.setPointerCapture(e.pointerId);point(e)}
     pick.onpointermove=e=>{if(pick.hasPointerCapture(e.pointerId))point(e)}
     pick.onpointerup=e=>{point(e);apply()}
   }
   fieldPlot(pick,s,true)
   readonly(p)
 }
 return {geology,settings}
}
