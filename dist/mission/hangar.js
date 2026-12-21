import {scopeNotice,scope} from './flightScope.js'
import {esc} from './archive.js'
import {request} from './resources.js'
const $=id=>document.getElementById(id)
const presets={lab:'通用四旋翼',m350:'大疆 M350 RTK',m400:'大疆 M400',s500:'Holybro S500',wing:'固定翼'}
const num=(id,label,val,ph='')=>`<label>${label}<input type="number" step="any" id="${id}" value="${esc(val??'')}"${ph?' placeholder="'+esc(ph)+'"':''} /></label>`
const str=(id,label,val)=>`<label>${label}<input type="text" maxlength="80" id="${id}" value="${esc(val)}"></label>`
const select=(id,label,items,val)=>`<label>${label}<select id="${id}">${Object.entries(items).map(([k,a])=>`<option value="${k}" ${k===val?'selected':''}>${esc(a.name||a)}</option>`).join('')}</select></label>`
const link=x=>x.url?`<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)} ↗</a>`:''
const round=v=>Math.round(v*1000)/1000
export function hangar({root,asset,catalog:c,assets,drone,viewer,change,commit,pick,exportFile,error,active}){
 let timer,revision=0,exploded=false
 const models=assets.filter(x=>!x.deleted_at&&x.kind==='vehicle'&&x.url?.endsWith('.glb'))
 const modelList={'':'参数化拼装外观',...Object.fromEntries(models.map(x=>[x.id,x.name]))}
 const glb=asset.url?.endsWith('.glb')
 const initial=asset.info||{},original=initial.assembly
 let data
 const notice=info=>{$('kitScope').innerHTML=scopeNotice(null,info,c,'hangar')}
 notice(initial)
 function preset(id){
  const f=c.frames[id],mag=id==='lab'?'array':'gem'
  return {frame:id,prop:f.prop,instrument:mag,frame_name:f.name,prop_name:c.props[f.prop].name,battery:f.battery,instrument_name:c.instruments[mag].name,
   offset:id==='lab'?[0,0,0]:[0,0,-.42],spacing:.5,mount:id==='lab'?'custom':'belly',hz:10,sigma:.1,size:c.props[f.prop].size,body_kg:f.kg,payload_kg:c.instruments[mag].kg,extra_kg:0}
 }
 const header=`<div class="hangarHead"><h3>整机与部件</h3><label class="filePick">导入配置 / 模型<input type="file" id="vehicleFile" accept=".json,.glb"></label></div>
 <div class="kitPicker">${select('presetAir','载入整机预设',presets,'lab')}<button id="loadKit">载入</button></div>`
 function form(info,spec){
  const a=spec,f=c.frames[a.frame],d=info.drone||drone,isPlane=f.type==='plane'
  const props=Object.fromEntries(Object.entries(c.props).filter(([k,v])=>v.type===f.type))
  root.innerHTML=header+`<div class="kitFields">
  <div class="kitActions"><button id="saveDrone" class="primary">保存机型</button><button id="droneDemo">导出配置</button></div>
  ${str('vehicleName','配置名称',info.name||'自定义航磁机')}
  <div class="kitGroup"><h3>Webots 飞行模型</h3>
  ${select('modelKind','应用方式',isPlane?{base:'仅外观 · 基准机'}:{base:'基准机 · Mavic 2 Pro',quad:'拼装机 · X 型四旋翼'},info.dynamics?'quad':'base')}
  <div id="physicsFields" ${info.dynamics?'':'hidden'}>
   <small class="scopeCaption">动力组按单桨填写，初值是假设示例，不是厂商数据。更换桨后请重新核对。桨径决定碰撞范围。</small>
   <div class="kitPair">
   ${num('thrustN','单桨最大推力（牛）',info.dynamics?.max_thrust_n??40)}
   ${num('rpm','最大转速（转/分）',info.dynamics?.max_rpm??6500)}
   ${num('spinup','升至满转速（秒）',info.dynamics?.spinup_s??.15)}
   ${num('torqueArm','扭矩 / 推力（米）',info.dynamics?.torque_arm_m??.025)}
   ${num('drag','等效阻力面积（㎡）',info.dynamics?.drag_area??.05)}
   ${[0,1,2].map(i=>num('cg'+i,'载荷重心 · '+['前','左','上'][i]+'（米）',(info.dynamics?.payload_center_m??a.offset)[i])).join('')}
   <button id="syncMount">采用探头位置</button>
   ${[0,1,2].map(i=>num('wind'+i,'风速 · '+['向东','向北','向上'][i]+'（米/秒）',info.dynamics?.wind_mps[i]??0)).join('')}
   </div>
   <label><input type="checkbox" id="acceptPhysics" ${info.dynamics?'checked':''}> 我确认使用未标定的估算模型</label>
   <button id="verifyKit">检查配平与悬停需求</button><p id="physicsReport" role="status"></p>
   <label><input id="physicsOverlay" type="checkbox"> 显示碰撞包络与整机重心（金色）</label>
  </div></div>
  <div class="kitGroup"><h3>机体与动力部件</h3><small class="scopeCaption">机重已含电池，其他挂件计入机体中心。未计算续航。</small>
  ${select('bodyPart','机架 / 载具',c.frames,a.frame)}
  ${models.length?select('linkedModel','整机外观 · 可选已导入的 GLB',modelList,info.model_asset||''):''}
  <div class="kitPair">${select('wingPart',isPlane?'机翼':'螺旋桨',props,a.prop)}${num('propSize',isPlane?'翼展（米）':'桨径（米）',a.size)}</div>
  ${str('battery','电池组',a.battery)}
  <div class="kitPair">${num('bodyKg','含电池机重（千克）',a.body_kg,'未填写')}${num('extraKg','其他挂件（千克）',a.extra_kg,'0')}</div>
  <details><summary>尺寸、颜色与自定义品牌</summary>
  ${str('bodyLabel','机体品牌 / 型号',a.frame_name)}${str('propLabel','桨翼品牌 / 型号',a.prop_name)}
  <div class="kitPair">${info.dimensions_m.map((v,i)=>num('dim'+i,['长','宽','高'][i]+'（米）',v)).join('')}
  ${num('span',isPlane?'参考跨度（米）':'对角轴距（米）',info.rotor_span_m)}</div>
  <label>机身颜色<input type="color" id="paint" value="${esc(info.color)}"></label></details></div>
  <div class="kitGroup"><h3>磁测载荷</h3><small class="scopeCaption applied">探头位置、采样率和噪声参与磁测计算</small>${select('magPart','磁力计',c.instruments,a.instrument)}
  <div class="kitPair">${select('mountPart','安装形式',{belly:'机腹',boom:'前伸杆',sling:'吊挂示意',custom:'自定义位置'},a.mount)}${num('payloadKg','探头与电子盒（千克）',a.payload_kg)}
  ${num('sampleHz','仿真采样率（Hz）',a.hz)}${num('sigma','白噪声标准差（nT）',a.sigma)}</div>
  <p id="magNote"></p>
  <details id="mountDetail"><summary>安装位置和探头品牌</summary>
  ${str('magLabel','磁力计品牌 / 型号',a.instrument_name)}
  <div class="kitPair">${a.offset.map((v,i)=>num('ofs'+i,'机体 '+['X','Y','Z'][i]+'（米）',v)).join('') }${num('spacingM','阵列间距（米）',a.spacing)}</div></details></div>
  <div class="kitGroup"><h3>飞行设置</h3><div class="kitPair">
  ${num('velocity','速度（米/秒）',round(d.tracking_speed_mps))}${num('agl','净空（米）',round(d.terrain_tracking_clearance_m))}
  ${d.initial_position_enu_m.map((v,i)=>num('pos'+i,['起点东向','起点北向','起点高程'][i]+'（米）',round(v))).join('')}</div></div>
  </div>`
  if(glb&&!spec.customized){
   root.querySelector('.kitFields').remove()
   root.insertAdjacentHTML('beforeend','<p>已选择独立 GLB 外观，沿用任务飞行参数和默认探头阵列。选择机型预设可开始新的部件拼装。</p>')
   bindPicker();return
  }
  bindPicker()
  $('modelKind').onchange=()=>{
   $('physicsFields').hidden=$('modelKind').value!=='quad'
   update()
  }
  $('syncMount').onclick=()=>{
   for(const index of [0,1,2])$('cg'+index).value=$('ofs'+index).value
   update()
  }
  $('verifyKit').onclick=async()=>{
   clearTimeout(timer)
   const report=$('physicsReport'),version=revision
   try{
    report.textContent='正在检查…'
    const obj=pack()
    const result=await request('vehicles/resolve',obj)
    if(version!==revision||!active())return
    data={...obj,resolved:result}
    summary(data)
    $('libName').textContent=obj.name+' · 静态检查'
    if($('physicsOverlay').checked){
     exploded=false
     $('explodeKit').textContent='分解查看'
     await viewer().vehicle({info:data,physicsOverlay:true},true)
    }else await viewer().vehicle({info:data,explode:exploded},true)
    if(version===revision)report.textContent='静态可配平 · '+round(result.mass_kg)+' 千克 · 重心 '+result.center_m.map(round).join(' / ')+' 米 · 悬停转速 '+result.hover_rpm.map(Math.round).join(' / ')+' 转/分 · 最小推力余量 '+round(result.reserve_fraction*100)+'%。未验证实飞。'
   }catch(err){if(version===revision)report.textContent=err.message}
  }
  $('presetAir').value=a.frame
  if($('linkedModel'))$('linkedModel').onchange=update
  $('bodyPart').onchange=()=>{
   const id=$('bodyPart').value,f=c.frames[id],a=preset(id)
   let cur;try{cur=pack()}catch(e){$('bodyPart').value=spec.frame;error(e.message);return}
   Object.assign(a,Object.fromEntries(['instrument','instrument_name','mount','hz','sigma','payload_kg','spacing','offset'].map(k=>[k,cur.assembly[k]])))
   if(cur.name===c.frames[spec.frame].name||cur.name===asset.name&&!original)cur.name=f.name
   form({...cur,model_asset:null,dimensions_m:f.dims,rotor_span_m:f.span,color:f.color},{...a,customized:true});update()
  }
  $('wingPart').onchange=()=>{
   const p=c.props[$('wingPart').value];$('propLabel').value=p.name;$('propSize').value=p.size
   update()
  }
  $('magPart').onchange=()=>{
   const id=$('magPart').value,m=c.instruments[id]
   $('magLabel').value=m.name;$('payloadKg').value=m.kg??'';$('sampleHz').value=m.rate
   $('mountPart').value=id==='magarrow'?'sling':id==='array'?'custom':'belly'
   mount()
  }
  function mount(){
   const m=$('mountPart').value
   const pos=({belly:[0,0,-.42],sling:[0,0,-1.5],boom:[.8,0,-.06],custom:[0,0,0]})[m]
   pos.forEach((v,i)=>$('ofs'+i).value=v)
   $('mountDetail').open=m==='custom';update()
  }
  $('mountPart').onchange=mount
  root.querySelector('.kitFields').oninput=e=>{
    if(e.target.id==='physicsOverlay'){
     if(e.target.checked)$('verifyKit').click()
     else if(data?.assembly)viewer().vehicle({info:data,explode:exploded},true).catch(error)
     return
    }
    if(e.target.tagName==='SELECT')return
    if(e.target.id.startsWith('ofs'))$('mountPart').value='custom'
    update()
  }
  $('saveDrone').onclick=async e=>{
   const button=e.currentTarget
   try{
    const obj=pack()
    if(!obj.name)throw Error('请填写配置名称')
    button.disabled=true;await commit(obj)
   }catch(e){error(e.message)}finally{button.disabled=false}
  }
  $('droneDemo').onclick=()=>{try{exportFile(pack(),'航磁机型.json')}catch(e){error(e.message)}}
  if(original||spec.customized)summary(pack())
  else $('magNote').textContent='原机型使用四探头阵列。修改后保存为独立的拼装机型。'
 }
 function bindPicker(){
  $('vehicleFile').onchange=pick
  $('loadKit').onclick=()=>{
   const id=$('presetAir').value,f=c.frames[id]
   let flight=drone
   if($('velocity')){
    try{flight=readFlight()}catch(e){error(e.message);return}
   }
   exploded=false;$('explodeKit').textContent='分解查看'
   form({model_asset:glb?asset.id:null,name:f.name,dimensions_m:f.dims,color:f.color,rotor_span_m:f.span,drone:flight},{...preset(id),customized:true});update()
  }
 }
 const n=k=>{const v=$(k).valueAsNumber;if(!Number.isFinite(v))throw Error('请填写有效数值');return v}
 function readFlight(){
  return {tracking_speed_mps:n('velocity'),terrain_tracking_clearance_m:n('agl'),initial_position_enu_m:[0,1,2].map(i=>n('pos'+i))}
 }
 function pack(){
  const optional=k=>$(k).value===''?null:n(k)
  const val=id=>$(id).value.trim()
  const linked=models.find(x=>x.id===$('linkedModel')?.value)
  const dynamics=val('modelKind')==='quad'?{mode:'rigid_quad_v1',accept_estimates:$('acceptPhysics').checked,
   max_thrust_n:n('thrustN'),max_rpm:n('rpm'),spinup_s:n('spinup'),torque_arm_m:n('torqueArm'),drag_area:n('drag'),
   payload_center_m:[0,1,2].map(i=>n('cg'+i)),wind_mps:[0,1,2].map(i=>n('wind'+i))}:undefined
  return {schema:dynamics?'aeromag.vehicle/3':'aeromag.vehicle/2',dynamics,model_asset:linked?.id,model_url:linked?.url,name:val('vehicleName'),dimensions_m:[0,1,2].map(i=>n('dim'+i)),rotor_span_m:n('span'),color:val('paint'),
   assembly:{frame:val('bodyPart'),prop:val('wingPart'),instrument:val('magPart'),mount:val('mountPart'),frame_name:val('bodyLabel'),prop_name:val('propLabel'),instrument_name:val('magLabel'),battery:val('battery'),offset:[0,1,2].map(i=>n('ofs'+i)),size:n('propSize'),spacing:n('spacingM'),hz:n('sampleHz'),sigma:n('sigma'),body_kg:optional('bodyKg'),payload_kg:optional('payloadKg'),extra_kg:optional('extraKg')},
   drone:readFlight()}
 }
 function summary(obj){
  const a=obj.assembly,f=c.frames[a.frame],p=c.props[a.prop],m=c.instruments[a.instrument]
  const weights=[a.body_kg,a.payload_kg,a.extra_kg],kg=weights.every(Number.isFinite)?round(weights.reduce((a,b)=>a+b,0)):null
  notice(obj)
  const warnings=scope(null,obj,c).warnings
  if(obj.model_asset)warnings.push('GLB 覆盖整机外观 · 配置引用本地模型')
  if(f.type==='quad'&&a.size>obj.rotor_span_m*.65)warnings.push('桨盘可能重叠')
  if(a.prop!==f.prop||a.battery!==f.battery)warnings.push('混搭部件，须复核含电池机重')
  $('magNote').textContent=(m.note||'')+'仿真采用刚性偏移，采样率上限 20 Hz。噪声为实验设定。'
  $('spacingM').disabled=a.instrument!=='array'
  $('libStats').innerHTML=`<div class="assetStats"><div><small>已填质量合计</small><b>${kg==null?'待补充':kg+' 千克'}</b></div><div><small>探头 / 仿真频率</small><b>${a.instrument==='array'?4:1} × ${a.hz} Hz</b></div><div><small>${f.type==='plane'?'翼展':'对角轴距'}</small><b>${f.type==='plane'?a.size:obj.rotor_span_m} 米</b></div></div>
   <div class="kitNote">${warnings.length?'<strong>'+warnings.join(' · ')+'</strong>　':''}${[f,p,m].some(x=>x.url)?'公开规格仅供参考　'+[f,p,m].map(link).filter(Boolean).join('　'):'自定义参数 · 未验证实物兼容性'}</div>`
 }
 function update(){
  if($('physicsOverlay'))$('physicsOverlay').checked=false
  if($('physicsReport'))$('physicsReport').textContent=''
  if($('modelKind'))notice({assembly:{frame:$('bodyPart').value},dynamics:$('modelKind').value==='quad'?{}:null})
  change();clearTimeout(timer)
  const id=++revision
  timer=setTimeout(async()=>{
   if(!active()||id!==revision)return
   try{
    data=pack()
    if([...data.dimensions_m,data.rotor_span_m,data.assembly.size].some(v=>v<=0||v>30))throw Error('尺寸超出预览范围')
    $('libName').textContent=data.name+' · 编辑中'
    summary(data);await viewer().vehicle({info:data,explode:exploded},true)
   }catch(e){error(e.message)}
  },100)
 }
 form({dimensions_m:[.36,.3,.12],rotor_span_m:.6,color:'#72cbce',...initial,drone},original||preset('lab'))
 data=initial
 $('explodeKit').hidden=glb||!original
 $('explodeKit').onclick=()=>{
  if(!data.assembly)return
  if($('physicsOverlay'))$('physicsOverlay').checked=false
  exploded=!exploded;$('explodeKit').textContent=exploded?'合拢':'分解查看'
  viewer().vehicle({info:data,explode:exploded},true).catch(e=>error(e.message))
 }
 return {refresh(){if(original)summary(initial)},destroy(){revision++;clearTimeout(timer)}}
}
