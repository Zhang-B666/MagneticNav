import {esc} from './archive.js'
import * as T from 'three'
import {sectionRim} from './sectionRim.js'
// Depth is referenced to the local surface. The deepest layer extends to a horizontal floor.
export function layerMesh(g,layers,{rim,min}=sectionRim(g)){
 const group=new T.Group(),last=layers.at(-1).bottom_depth_m
 group.name='geologicalSection'
 const floor=min-last
 group.userData.floor=floor
 const material=color=>new T.MeshStandardMaterial({color,side:T.DoubleSide,roughness:1})
 for(const [k,layer] of layers.entries()){
  const pos=new Float32Array((rim.length-1)*18)
  const bottom=k===layers.length-1
  let offset=0
  function put([x,y,land,ground],lower){
   pos[offset++]=x;pos[offset++]=y
   const z=lower?(bottom?floor:ground-layer.bottom_depth_m):k?ground-layer.top_depth_m:land
   pos[offset++]=Math.max(floor,Math.min(land,z))
  }
  for(let i=1;i<rim.length;i++){
   const a=rim[i-1],b=rim[i]
   put(a,false);put(a,true);put(b,false)
   put(b,false);put(a,true);put(b,true)
  }
  const geom=new T.BufferGeometry()
  geom.setAttribute('position',new T.BufferAttribute(pos,3));geom.computeVertexNormals()
  const side=new T.Mesh(geom,material(layer.color))
  side.name=layer.name
  group.add(side)
 }
 const base=new T.Mesh(new T.PlaneGeometry(g.dx,g.dy),material(layers.at(-1).color))
 base.name='basement'
 base.position.set(g.mid[0],g.mid[1],floor)
 group.add(base)
 return group
}
export function editLayers(root,b,onChange,defaults,locked=false){
 let rows=structuredClone(b.geology),index=0
 const get=id=>root.querySelector('#'+id)
 function commit(){
  for(let i=0;i<rows.length;i++){
   const row=rows[i]
   row.top_depth_m=i?rows[i-1].bottom_depth_m:0
   row.id='layer_'+String(i+1).padStart(2,'0')
   if(!row.name.trim()||row.bottom_depth_m-row.top_depth_m<.099999||row.bottom_depth_m>2000||row.susceptibility_si<0||row.susceptibility_si>10||
       ![row.bottom_depth_m,row.susceptibility_si,...row.remanent_magnetization_enu_am].every(Number.isFinite)){
    get('strataMsg').textContent='请核对第 '+(i+1)+' 层名称与数值。相邻底深至少相差 0.1 米。'
    onChange(false);return false
   }
  }
  if(rows.at(-1).bottom_depth_m<1){get('strataMsg').textContent='基底最小深度为 1 米';onChange(false);return false}
  b.geology=structuredClone(rows);get('strataMsg').textContent='已更新草稿 · 最下层延伸至水平基底'
  onChange(true);return true
 }
 function render(){
  const row=rows[index]
  root.innerHTML=`<div class="strataHead"><strong>围岩与岩层</strong><small>${rows.length} 层</small></div>
   <div class="layerList">${rows.map((v,i)=>`<button data-stratum="${i}" aria-pressed="${index===i}"><i style="background:${esc(v.color)}"></i><span>${esc(v.name)}</span><small>${v.top_depth_m} – ${v.bottom_depth_m} 米</small></button>`).join('')}</div>
   <fieldset class="kitFields" ${locked?'disabled':''}>
   <div class="kitPair"><label>岩层名称<input id="rockName" maxlength="65" value="${esc(row.name)}"></label>
   <label>显示颜色<input type="color" id="rockColor" value="${esc(row.color)}"></label>
   <label>底深（米）<input id="rockDepth" type="number" step="any" value="${row.bottom_depth_m}"></label>
   <label>磁化率（SI）<input id="rockChi" type="number" step="any" value="${row.susceptibility_si}"></label></div>
   <small>剩磁强度分量（安培/米）</small><div class="rockVector">${['东','北','上'].map((v,i)=>`<label>${v}<input id="rem${i}" type="number" step="any" value="${row.remanent_magnetization_enu_am[i]}"></label>`).join('')}</div>
   <div class="libLine"><button id="splitLayer" ${rows.length>=12?'disabled':''}>拆分本层</button><button id="removeLayer" ${rows.length===1?'disabled':''}>移除此层</button><button id="resetLayers">恢复默认</button></div></fieldset>
   <div id="strataMsg" role="status"></div><p>深度从当地地表向下量。调整底深时，下一层的顶深会同步变化。岩层参数为仿真设定。</p>`
  for(const btn of root.querySelectorAll('[data-stratum]'))btn.onclick=()=>{if(locked||commit()){index=+btn.dataset.stratum;render()}}
  root.querySelector('fieldset').oninput=()=>{
   row.name=get('rockName').value;row.color=get('rockColor').value
   row.bottom_depth_m=get('rockDepth').valueAsNumber;row.susceptibility_si=get('rockChi').valueAsNumber
   row.remanent_magnetization_enu_am=[0,1,2].map(i=>get('rem'+i).valueAsNumber)
   if(commit()){
    root.querySelectorAll('[data-stratum]').forEach((btn,i)=>{
     btn.querySelector('i').style.background=rows[i].color;btn.querySelector('span').textContent=rows[i].name
     btn.querySelector('small').textContent=rows[i].top_depth_m+' – '+rows[i].bottom_depth_m+' 米'
    })
   }
  }
  get('splitLayer').onclick=()=>{
   if(!commit())return
   if(row.bottom_depth_m-row.top_depth_m<.2){get('strataMsg').textContent='当前层过薄，无法拆分';return}
   const next=structuredClone(row);next.name='新增岩层 '+(index+2);next.color='#827795'
   row.bottom_depth_m=(row.top_depth_m+row.bottom_depth_m)/2
   rows.splice(++index,0,next);commit();render()
  }
  get('removeLayer').onclick=()=>{
   if(!commit())return
   if(index===rows.length-1)rows[index-1].bottom_depth_m=row.bottom_depth_m
   rows.splice(index,1);index=Math.max(0,index-1);commit();render()
  }
  get('resetLayers').onclick=()=>{rows=structuredClone(defaults);index=0;commit();render()}
 }
 render()
}
