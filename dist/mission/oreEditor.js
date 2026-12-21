import {esc} from './archive.js'
import {bodyPositionIssue} from './resources.js'
import {shapes,initialOutline,sketchOutline} from './oreShape.js'

function newBody(g,others){
 const [x,y]=g.mid
 // Try the centre and then vacant sites nearby before using the centre again.
 let east=x,north=y
 for(let i=0;i<100;i++){
  const a=i*2.4,r=.043*Math.sqrt(i)
  const e=x+g.dx*r*Math.cos(a),n=y+g.dy*r*Math.sin(a)
  if(!Number.isFinite(g.bed(e,n)))continue
  if(others.every(o=>Math.hypot(e-o.center_enu_m[0],n-o.center_enu_m[1])>22+Math.hypot(...o.dimensions_m)/2)){
   east=e;north=n;break
  }
 }
 return {shape:'ellipsoid',center_enu_m:[east,north,g.bed(east,north)-25],dimensions_m:[36,24,18],susceptibility_si:.12,euler_deg:[0,0,0],remanent_magnetization_enu_am:[0,0,0]}
}

export function magneticEditor(root,b,g,viewer,locked,notify){
 const earth=b.earth_field,arr=b.ore_bodies
 const get=id=>root.querySelector('#'+id)
 // Round only the displayed text. Editing one axis must never change another.
 function writeCoordinate(i,n){
  const field=get('pos'+i)
  field.value=Number(n.toFixed(3))
  field.dataset.exact=String(n)
  field.title=String(n)
 }
 function num(id){
  const el=get(id)
  return el.dataset.exact===undefined?el.valueAsNumber:Number(el.dataset.exact)
 }
 const vector=prefix=>[0,1,2].map(i=>num(prefix+i))
 const input=(key,label,v,rule='')=>`<label>${label}<input type="number" step="any" required id="${key}" value="${esc(v)}" ${rule}></label>`
 const triple=(label,prefix,labels,values=[0,0,0],rule='')=>'<small>'+label+'</small><div class="rockVector">'+labels.map((k,i)=>input(prefix+i,k,values[i],rule)).join('')+'</div>'
 root.innerHTML=`<details class="magEdit"><summary>区域地磁场 · 强度与方向</summary><fieldset class="kitFields" ${locked?'disabled':''}>
 <div class="kitPair">${input('fieldNT','总场（纳特斯拉）',earth.intensity_nt,'min="1" max="1000000"')}${input('inclination','倾角（度）',earth.inclination_deg,'min="-90" max="90"')}${input('declination','偏角（度）',earth.declination_deg,'min="-180" max="180"')}</div>
 ${triple('背景场梯度（纳特斯拉 / 千米）','grad',['东','北','上'],earth.gradient_enu_nt_per_km)}</fieldset></details>
 <details class="magEdit" id="bodyPanel"><summary></summary><fieldset id="bodyInputs" class="kitFields" ${locked?'disabled':''}></fieldset></details>`
 const panel=get('bodyPanel'),form=get('bodyInputs'),tip=document.getElementById('inspectTip')
 let index=0,moving=!locked,cut=false
 const outlines=new WeakMap()
 function report(pos){
  const el=get('mineCheck')
  if(!el)return
  const reason=bodyPositionIssue(g,pos),depth=pos.every(Number.isFinite)?g.bed(...pos)-pos[2]:NaN
  el.classList.toggle('bad',!!reason)
  el.textContent=reason?'位置无效 · '+reason:'中心埋深 '+depth.toFixed(2)+' 米'
  if(document.activeElement!==get('depthNumber'))get('depthNumber').value=Number.isFinite(depth)?Number(depth.toFixed(4)):''
 }
 function hint(){
  if(tip)tip.textContent=!cut?tip.dataset.navigation:locked?'地下磁体预览':moving?'拖磁体平移 · 拖彩色轴单向移动 · Shift 拖磁体升降':'点选磁体编辑性质 · 拖动空白处调整视角'
 }
 function action(move,focus=false){
  if(moving!==move&&form.querySelector('input:invalid')){form.reportValidity();return}
  moving=move
  if(!cut)viewer.mode('ore')
  viewer.moveOres(moving)
  for(const [id,on] of [['moveMine',moving],['editMine',!moving]]){
   get(id).setAttribute('aria-pressed',String(on))
   if(get(id+'Fields'))get(id+'Fields').hidden=!on
  }
  if(arr[index]){
   viewer.highlight(index)
   if(focus)viewer.focusOre(index)
  }
  hint()
 }
 panel.ontoggle=()=>{
  if(!panel.isConnected)return
  if(panel.open){
   if(!cut)viewer.mode('ore')
   viewer.moveOres(moving)
  }else if(cut)viewer.mode('scene')
 }
 viewer.editOres(locked?null:{
  view(on){cut=on;hint()},
  select(i){
   if(!form.checkValidity()){form.reportValidity();return false}
   if(i!==index){index=i;render()}
   if(!panel.open)panel.open=true
  },
  move(pos,end,modified){
   pos.forEach((n,i)=>writeCoordinate(i,n))
   report(pos)
   if(!end){
    const reason=bodyPositionIssue(g,pos)
    if(tip)tip.textContent=reason||('东 '+pos[0].toFixed(1)+'　北 '+pos[1].toFixed(1)+'　高程 '+pos[2].toFixed(1)+' 米')
    return
   }
   hint()
   if(modified){delete b.ore_asset;changed()}
  }
 })
 function changed(){
  if(arr[index])report(vector('pos'))
  const bad=root.querySelector('input:invalid')
  if(bad)return notify('请检查'+bad.parentElement.textContent+'的数值范围')
  Object.assign(earth,{intensity_nt:num('fieldNT'),inclination_deg:num('inclination'),declination_deg:num('declination'),gradient_enu_nt_per_km:vector('grad')})
  const o=arr[index]
  if(o){
   Object.assign(o,{center_enu_m:vector('pos'),dimensions_m:vector('size'),euler_deg:vector('angle'),susceptibility_si:num('bodyChi'),remanent_magnetization_enu_am:vector('remanence')})
   delete o.depth_below_ground_m
  }
  viewer.minerals(arr)
  if(!locked)viewer.highlight(index)
  notify('')
 }
 root.oninput=e=>{
  if(locked||['mineNumber','shapeChoice'].includes(e.target.id))return
  if(e.target.dataset.exact!==undefined){delete e.target.dataset.exact;e.target.title=''}
  if(e.target.id==='depthNumber'){
   const z=g.bed(num('pos0'),num('pos1'))-num('depthNumber')
   if(!Number.isFinite(z))return notify('请填入测区内坐标与有效埋深')
   writeCoordinate(2,z)
  }
  if(form.contains(e.target))delete b.ore_asset
  changed()
 }
 function outline(o){
  const el=get('oreOutline')
  el.hidden=o.shape!=='polygon'
  if(el.hidden){el.replaceChildren();return}
  sketchOutline(el,o.outline_xy,locked,points=>{
   o.outline_xy=points
   delete b.ore_asset
   changed()
  })
 }
 function render(){
  const o=arr[index]
  panel.querySelector('summary').textContent='磁体编辑 · '+arr.length+' 个'
  const disable=o?'':'disabled'
  form.innerHTML=`<div class="oreTools">
   <button id="addMine" type="button" ${arr.length>=50?'disabled':''}>新增磁体</button>
   <button id="delMine" type="button" ${disable}>删除磁体</button>
   <button id="moveMine" type="button" aria-pressed="${moving&&!!o}" ${disable}>移动磁体</button>
   <button id="editMine" type="button" aria-pressed="${!moving&&!!o}" ${disable}>编辑磁体性质</button></div>`
  if(o){
   form.insertAdjacentHTML('beforeend',`<label>当前磁体<select id="mineNumber">${arr.map((_,i)=>'<option value="'+i+'">磁体 '+(i+1)+'</option>').join('')}</select></label>
    <output id="mineCheck" role="status"></output>
    <div id="moveMineFields" ${moving?'':'hidden'}>
    ${triple('中心坐标（米）','pos',['东','北','高程'],o.center_enu_m)}
    ${input('depthNumber','中心埋深（米）',0)}
    </div>
    <div id="editMineFields" ${!moving?'':'hidden'}>
    <div class="kitPair"><label>形状<select id="shapeChoice">${Object.entries(shapes).map(([key,label])=>'<option value="'+key+'">'+label+'</option>').join('')}</select></label>
    ${input('bodyChi','磁化率（SI）',o.susceptibility_si,'min="0" max="10"')}</div>
    <div id="oreOutline" hidden></div>
    ${triple('尺寸（米）','size',['长','宽','高'],o.dimensions_m,'min=".1" max="2000"')}
    ${triple('旋转角（度）','angle',['X','Y','Z'],o.euler_deg,'min="-360" max="360"')}
    ${triple('剩磁（安培 / 米）','remanence',['东','北','上'],o.remanent_magnetization_enu_am)}
    </div>`)
   get('depthNumber').required=false
   get('depthNumber').onblur=()=>{const missing=!get('depthNumber').value;report(vector('pos'));if(missing)changed()}
   o.center_enu_m.forEach((n,i)=>writeCoordinate(i,n))
   report(o.center_enu_m)
   get('mineNumber').value=index
   get('mineNumber').onchange=e=>{
    if(!form.checkValidity()){e.target.value=index;form.reportValidity();return}
    index=+e.target.value;render();action(moving,true)
   }
   get('shapeChoice').value=o.shape
   get('shapeChoice').onchange=e=>{
    if(o.outline_xy)outlines.set(o,o.outline_xy)
    o.shape=e.target.value
    if(o.shape==='polygon')o.outline_xy=outlines.get(o)||initialOutline()
    else delete o.outline_xy
    delete b.ore_asset
    outline(o);changed()
   }
   outline(o)
  }
  function refresh(focus){
   delete b.ore_asset
   render();changed();action(moving,focus)
  }
  get('moveMine').onclick=()=>action(true)
  get('editMine').onclick=()=>action(false,true)
  get('delMine').onclick=()=>{arr.splice(index,1);index=Math.max(0,index-1);refresh(false)}
  get('addMine').onclick=()=>{
   if(!form.reportValidity())return
   index=arr.length;arr.push(newBody(g,arr))
   moving=false;refresh(true)
  }
 }
 render()
}
