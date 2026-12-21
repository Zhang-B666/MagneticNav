if(new URLSearchParams(location.search).has('run'))location.replace('editor.html'+location.search)
import * as T from 'three'
const $=id=>document.getElementById(id), all=s=>[...document.querySelectorAll(s)], put=(id,t)=>$(id).textContent=t,clamp=(x,a,b)=>Math.min(b,Math.max(a,x)),fmt=(x,k=1)=>Number(x).toFixed(k), html=x=>String(x).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';')
const icons={arrow:'M5 19L19 5M6 5H19V18',save:'M5 3H17L21 7V21H3V3H5M7 3V10H16V3M7 21V15H17V21',up:'M12 16V3M6 9L12 3L18 9M3 15V21H21V15',home:'M3 11L12 3L21 11V21H15V14H9V21H3Z',over:'M4 9V4H9M15 4H20V9M20 15V20H15M9 20H4V15M8 8H16V16H8Z',plus:'M12 4V20M4 12H20',minus:'M4 12H20',orbit:'M19 6A9 9 0 1 0 21 14M20 2V8H14M9 12L15 12',expand:'M9 3H3V9M15 3H21V9M21 15V21H15M9 21H3V15',down:'M5 9L12 16L19 9',right:'M3 12H21M14 5L21 12L14 19',play:'M6 4L20 12L6 20Z',pause:'M8 5V19M16 5V19',download:'M12 3V16M6 10L12 16L18 10M3 16V21H21V16',close:'M5 5L19 19M19 5L5 19',eye:'M2 12Q12 -3 22 12Q12 27 2 12ZM15 12A3 3 0 1 0 9 12A3 3 0 1 0 15 12',off:'M2 12Q6 6 9 6M14 6Q19 7 22 12L19 16M5 16Q10 21 15 18M3 3L21 21'}
function icon(k){return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linejoin="round" stroke-linecap="round"><path d="'+icons[k]+'"/></svg>'}
all('[data-i]').forEach(n=>n.innerHTML=icon(n.dataset.i))
function toast(s){$('toast').hidden=false;put('toast',s);clearTimeout(toast.t);toast.t=setTimeout(()=>$('toast').hidden=true,4000)}
async function api(k,b){let r=await fetch('/api/'+k,b?{method:'POST',body:JSON.stringify(b),headers:{'Content-Type':'application/json'}}:{}),res=await r.json();if(!r.ok)throw Error(res.error);return res}
const survey=(k,b={})=>api('survey/'+k,b)
window.onunhandledrejection=e=>{toast(e.reason.message)}
let [boot,staticData]=await Promise.all([api('bootstrap'),fetch('display-data.json').then(r=>r.json())])
const base={earth_field:boot.config.earth_field,ore_bodies:boot.config.ore_bodies.map(o=>({...o,remanent_magnetization_enu_am:[0,0,0]})),geology:boot.geology.layers,drone:boot.config.drone,planner:'sgp_aipp',fc_sampling:'array',flight_backend:'webots',terrain_asset:null,vehicle:{dimensions_m:[.36,.3,.12],rotor_span_m:.6,color:'#c3c6c7'}}
let draft=structuredClone(base),saved
try{saved=JSON.parse(localStorage.getItem('aeromag-editor-v6'));if(saved?.version===6&&(!saved.draft.terrain_asset||boot.assets.some(a=>a.id===saved.draft.terrain_asset)))draft=saved.draft}catch{}
const search=new URLSearchParams(location.search),pizID='asset_fa7000000008'
if((search.get('site')==='piz'&&draft.terrain_asset!==pizID)||search.get('view')==='outcrop'||(!saved&&!search.has('site'))){
 draft=(await (await fetch('outcrop/flight.json')).json()).request.draft
}
let datum,v,x,y,z,topZ,n,m,W,H,R,cx,cy,min,max,floor,geo,land,slab,mesh,mode='site',style='relief',measure='cut',tab='profile',AB,point,loadingAB=false,profile,probeIndex=null,dirty=true,flags={contours:true,obstacle:true,cut:true,ore:false},tracks=[],result=null,ts=0,playing=false,spin=false,active=0,plan=null,station,field=null
const colors=['#08796a','#c46131'],ink='#193b3e',palette=['#164f52','#2f766a','#67a583','#a2c697','#d4d7a3','#e2c08c','#ce936b','#f0d9ac','#fff6dd']
const canvas=$('gl'),renderer=new T.WebGLRenderer({canvas,antialias:true,alpha:true,preserveDrawingBuffer:true})
renderer.setPixelRatio(Math.min(devicePixelRatio,2))
const scene=new T.Scene(),camera=new T.OrthographicCamera(-1,1,1,-1,.01,20000),V=(...a)=>new T.Vector3(...a)
camera.up.set(0,0,1)
const ground=new T.Group(),overlay=new T.Group(),routeGroup=new T.Group(),pinGroup=new T.Group()
scene.add(ground,overlay,routeGroup,pinGroup,new T.HemisphereLight(0xffffff,0xbccdcc,1.8))
let sun=new T.DirectionalLight(0xfff8ee,2);sun.position.set(-200,-150,370);scene.add(sun)
let yaw=-.56,tilt=.58,zoom=.89,dx=0,dy=0,screenW,screenH,worldWidth
function clear(g){g.traverse(o=>{if(o.geometry&&o.geometry!==geo)o.geometry.dispose();if(o.material){if(o.material.map&&!o.material.map.userData.keep)o.material.map.dispose();o.material.dispose()}});g.clear()}
function add(g,o){g.add(o);return o}
function shape(g,geometry,mat){return add(g,new T.Mesh(geometry,mat))}
function basic(color,more={}){return new T.MeshBasicMaterial({color,side:T.DoubleSide,...more})}
function line(g,pts,color,width=.002,opacity=1){
 if(pts.length<2)return
 const curve=new T.CatmullRomCurve3(pts.map(p=>V(...p)),false,'centripetal')
 return shape(g,new T.TubeGeometry(curve,Math.min(1200,Math.max(10,pts.length)),width*R,6,false),basic(color,{transparent:opacity<1,opacity}))
}
function ball(g,p,r,c){let o=shape(g,new T.SphereGeometry(r*R,18,14),basic(c));o.position.set(...p);return o}
function mix(a,b,t){return a+(b-a)*t}
function val(M,e,b){
 let u=clamp((e-x[0])/W*(n-1),0,n-1),w=clamp((b-y[0])/H*(m-1),0,m-1),i=Math.min(n-2,Math.floor(u)),j=Math.min(m-2,Math.floor(w))
 u-=i;w-=j
 return mix(mix(M[j][i],M[j][i+1],u),mix(M[j+1][i],M[j+1][i+1],u),w)
}
function rgb(hex){return [1,3,5].map(i=>parseInt(hex.slice(i,i+2),16))}
const ramps={relief:palette,slope:['#e8f1e5','#94bc90','#e3ce7d','#e17b49','#933b38'],field:['#194985','#438bc6','#b6dade','#f5f2d8','#edbd7d','#dc6542','#902e32'],wire:['#144448','#337879','#a9d3be']}
function grad(k){let col=ramps[k].map(rgb);return Array.from({length:256},(_,i)=>{let f=i/255*(col.length-1),j=Math.min(Math.floor(f),col.length-2);return col[j].map((a,b)=>mix(a,col[j+1][b],f-j))})}
let textures={},surfaceGrad,light,ortho,autoField=false
function texture(c){let t=new T.CanvasTexture(c);t.colorSpace=T.SRGBColorSpace;t.anisotropy=4;t.userData.keep=true;return t}
function shade(k){
 const c=document.createElement('canvas'),d=c.width=c.height=clamp(n*8,768,1536),ct=c.getContext('2d'),pic=ct.createImageData(d,d),buf=pic.data,cols=grad(k)
 const isField=k==='field',isSlope=k==='slope',range=Math.max(.001,max-min),step=contourInterval()
 let id=0
 for(let j=0;j<d;j++)for(let i=0;i<d;i++){
  let e=x[0]+i*W/(d-1),b=y.at(-1)-j*H/(d-1),h=val(z,e,b),s=val(surfaceGrad,e,b),a=val(light,e,b),f=(h-min)/range
  if(isField)f=.5+.5*fieldAt(e,b)/field.lim
  if(isSlope)f=s/55
  let color=cols[clamp(Math.round(f*255),0,255)]
  if(isField&&field.bounded&&(e<field.x[0]||b<field.y[0]||e>field.x.at(-1)||b>field.y.at(-1)))color=[125,135,140]
  let diff=Math.abs(h-Math.round(h/step)*step)
  let weight=flags.contours&&k!=='wire'?Math.min(1,diff/(.00092*R*(s/40+.32))):1
  const grain=((Math.sin(i*5.2+j*21.37)*8368.31)%1)*3
  let intensity=(isField?.89+.11*a:a)*(.79+weight*.21)
  for(let ch=0;ch<3;ch++)buf[id++]=color[ch]*intensity+grain
  buf[id++]=255
 }
 ct.putImageData(pic,0,0);return c
}
function contourInterval(){return [1,2,5,10,20,50,100,200].find(d=>d>=(max-min)/26)||500}
function heights(){
 let calc=fn=>z.map((row,j)=>row.map((a,i)=>{
 const l=Math.max(0,i-1),r=Math.min(n-1,i+1),t=Math.max(0,j-1),b=Math.min(m-1,j+1)
 const u=(row[r]-row[l])/(x[r]-x[l]),w=(z[b][i]-z[t][i])/(y[b]-y[t])
 return fn(u,w,i,j,a)}))
 surfaceGrad=calc((u,w)=>Math.atan(Math.hypot(u,w))*180/Math.PI)
 light=calc((u,w,i,j,a)=>{
 let shade=0
 for(let h of [2,5,12,24])shade+=Math.max(0,(z[Math.min(m-1,j+h)][Math.max(0,i-h)]-a)/(h*R/n)-.38)
 return clamp(.63+.5*(.73+.64*u-.46*w)/Math.sqrt(1+u*u+w*w)-.08*shade,.51,1.16)})
}
function geometry(M){
 let pos=[],uv=[],idx=[]
 for(let j=0;j<m;j++)for(let i=0;i<n;i++){
 pos.push(x[i],y[j],M[j][i]);uv.push(i/(n-1),j/(m-1))
 let u=j*n+i;if(i&&j)idx.push(u-n-1,u-n,u,u-n-1,u,u-1)
 }
 let g=new T.BufferGeometry();g.setAttribute('position',new T.Float32BufferAttribute(pos,3));g.setAttribute('uv',new T.Float32BufferAttribute(uv,2));g.setIndex(idx);g.computeVertexNormals();return g
}
function sides(){
 const edge=[]
 for(let i=0;i<n;i++)edge.push([x[i],y[0],z[0][i]])
 for(let j=1;j<m;j++)edge.push([x.at(-1),y[j],z[j].at(-1)])
 for(let i=n-2;i>=0;i--)edge.push([x[i],y.at(-1),z.at(-1)[i]])
 for(let j=m-2;j>=0;j--)edge.push([x[0],y[j],z[j][0]])
 let positions=[],indices=[],col=[]
 const bands=[[0,'#6a8e79'],[.028,'#8fa190'],[.032,'#547572'],[.21,'#76918c'],[.215,'#acbaa2'],[.23,'#486c6a'],[.57,'#567876'],[.59,'#294f53'],[.64,'#3d6367'],[1,'#183a43']]
 edge.forEach(([a,b,h],i)=>bands.forEach(([f,c],k)=>{
  let o=i*bands.length+k,p=o-bands.length
  positions.push(a,b,mix(h,floor,f));col.push(...new T.Color(c).toArray())
  if(i&&k)indices.push(p-1,p,o,o,o-1,p-1)
 }))
 let g=new T.BufferGeometry();g.setAttribute('position',new T.Float32BufferAttribute(positions,3));g.setAttribute('color',new T.Float32BufferAttribute(col,3));g.setIndex(indices);g.computeVertexNormals()
 slab=shape(ground,g,new T.MeshLambertMaterial({side:T.DoubleSide,vertexColors:true}))
 const c=document.createElement('canvas');c.width=c.height=256;const ctx=c.getContext('2d')
 ctx.filter='blur(12px)';ctx.fillStyle='#16464066';ctx.fillRect(29,29,198,198)
 const sh=shape(ground,new T.PlaneGeometry(W*1.28,H*1.28),basic(0xffffff,{map:new T.CanvasTexture(c),transparent:true,depthWrite:false}));sh.position.set(cx,cy,floor-R*.015)
}
function build(){
 let a=boot.assets.find(o=>o.id===draft.terrain_asset)
 if(draft.terrain_asset&&!a)throw Error('缺少原始地形资源')
 flags.obstacle=draft.terrain_asset!==pizID;datum=a?.manifest;v=a?.preview||boot.default_terrain;x=v.x;y=v.y;z=v.z;topZ=v.surface||z;n=x.length;m=y.length;W=x.at(-1)-x[0];H=y.at(-1)-y[0];cx=x[0]+W/2;cy=y[0]+H/2;R=Math.max(W,H)
 min=Math.min(...z.map(r=>Math.min(...r)));max=Math.max(...z.map(r=>Math.max(...r)));floor=min-.066*R
 put('title',a?a.name.replace(/\.[^.]+$/,''):'Wasatch 山地')
 put('provider',a?(a.manifest?.crs||'LOCAL ENU')+'　 /　 '+n+' × '+m:'USGS 3DEP　 /　 UTAH')
 put('extent',fmt(W,0)+' × '+fmt(H,0)+' m　 ·　 '+fmt(W/(n-1),2)+' m 网格')
 ortho=a?v.ortho:staticData.imagery;document.querySelector('[data-style=ortho]').disabled=!ortho
 geo?.dispose();clear(ground);clear(routeGroup);clear(overlay);Object.values(textures).forEach(t=>t.dispose());textures={};field=null
 heights();geo=geometry(z);land=shape(ground,geo,basic('#519478'));sides()
 if(v.surface){
  let obs=geometry(topZ),indices=obs.getIndex().array,list=[]
  for(let i=0;i<indices.length;i+=3){let p=indices.slice(i,i+3);if(p.some(k=>topZ[Math.floor(k/n)][k%n]-z[Math.floor(k/n)][k%n]>.15))list.push(...p)}
  obs.setIndex(list);mesh=shape(ground,obs,new T.MeshLambertMaterial({color:0xd88048,side:T.DoubleSide,polygonOffset:true,polygonOffsetFactor:-1,polygonOffsetUnits:-2}))
 }else mesh=null
 AB=[[x[0]+W*.07,cy-H*.23],[x.at(-1)-W*.08,cy+H*.2]];point=[cx,cy]
 measure='cut';style=draft.terrain_asset===pizID?'ortho':'relief';flags.cut=true;mode='site';resetCamera();applyStyle();refresh()
}
function resetCamera(){yaw=-.56;tilt=.58;zoom=Math.min(.89,1.08/(1+(max-min)/R));dx=dy=0;dirty=true}
let wire
function applyStyle(){
 all('[data-style]').forEach(b=>b.classList.toggle('active',b.dataset.style===style))
 if(wire){ground.remove(wire);wire.geometry.dispose();wire.material.dispose();wire=null}
 if(mesh)mesh.visible=flags.obstacle&&style!=='wire'
 if(style==='wire'){
 let M=topZ.map(r=>r.map(h=>h+v.collision_offset))
 wire=shape(ground,geometry(M),basic(0xc8ffef,{wireframe:true,transparent:true,opacity:.47}))
 }
 const key=style+'-'+flags.contours
 if(!textures[key]){
 if(style==='ortho'){
 let t=new T.TextureLoader().load(ortho,()=>{dirty=true});t.colorSpace=T.SRGBColorSpace;t.userData.keep=true
 if(!draft.terrain_asset){t.repeat.set(W/1300,H/1300);t.offset.set((x[0]+650)/1300,(y[0]+650)/1300)}
 textures[key]=t
 }else textures[key]=texture(shade(style))
 }
 land.material.map=textures[key];land.material.color.set(0xffffff);land.material.needsUpdate=true
 $('legend').hidden=style==='ortho'
 $('ramp').style.background='linear-gradient(90deg,'+(ramps[style]||palette).join(',')+')'
 const range=style==='field'?[-field.lim,field.lim]:style==='slope'?[0,55]:[min,max]
 $('ticks').innerHTML=[range[0],(range[0]+range[1])/2,range[1]].map(a=>'<span>'+fmt(a)+'</span>').join('')
 put('unit',style==='field'?'磁异常 · nT':style==='slope'?'坡度 · °':'相对高程 · m')
 put('label',style==='wire'?'碰撞面节点　+'+fmt(v.collision_offset,2)+' m':style==='field'?field.caption:style==='ortho'?(draft.terrain_asset===pizID?'航测网格正投影 · FATDOM-DB':draft.terrain_asset?'测区正射影像':'NAIP 正射影像'):'')
 dirty=true
}

const stat=(k,a,w=false)=>'<div class="spread stat"><span>'+k+'</span><strong class="'+(w?'warn':'')+'">'+a+'</strong></div>'
function layerThumb(type){
 const c=document.createElement('canvas');c.width=110;c.height=80;let g=c.getContext('2d')
 if(type==='contours')g.drawImage((textures['relief-true']??=texture(shade('relief'))).image,0,0,110,80)
 else if(type==='ore'){
 g.fillStyle='#334d4d';g.fillRect(0,0,110,80)
 for(let i=0;i<4;i++){g.fillStyle=['#88ac89','#debb8a','#ac7e60','#475f62'][i];g.beginPath();g.moveTo(0,8+i*16);g.bezierCurveTo(38,36+i*13,77,-16+i*16,110,14+i*16);g.lineTo(110,80);g.lineTo(0,80);g.fill()}
 g.fillStyle='#de592d';g.beginPath();g.ellipse(66,41,23,10,-.45,0,7);g.fill()
 }else{
 g.fillStyle=type==='cut'?'#e2efed':'#e4ebe2';g.fillRect(0,0,110,80)
 if(type==='cut'){g.beginPath();g.moveTo(0,80);for(let i=0;i<110;i++)g.lineTo(i,74-62*(val(z,x[0]+i/110*W,cy)-min)/(max-min||1));g.lineTo(110,80);g.fillStyle='#7dad9d';g.fill();g.lineWidth=4;g.strokeStyle='#146c66';g.stroke()}
 else{g.strokeStyle='#547665';g.lineWidth=2;for(let i=-100;i<200;i+=16){g.beginPath();g.moveTo(i,0);g.lineTo(i+50,80);g.moveTo(i,0);g.lineTo(i-60,80);g.stroke()}}
 }
 return c.toDataURL()
}
function layers(){
 let rows=[['contours','地形等高线',contourInterval()+' m 等高距'],['obstacle',draft.terrain_asset===pizID?'避障上表面':'表面障碍',v.surface?'已配准 · 参与净空计算':'未载入表面高程'],['cut','测量标记',measure==='route'?'航线投影':'剖面与取样点'],['ore','地下磁源',draft.ore_bodies.length+' 个矿体 · 三层围岩']]
 $('layers').innerHTML=rows.map(([id,a,b])=>'<button class="layer '+(flags[id]?'':'off')+'" data-layer="'+id+'" '+(id==='obstacle'&&!v.surface?'disabled':'')+'><img alt="" src="'+layerThumb(id)+'"><span><b>'+a+'</b><small>'+b+'</small></span><i>'+icon(flags[id]&&!(id==='obstacle'&&!v.surface)?'eye':'off')+'</i></button>').join('')
 all('[data-layer]').forEach(b=>b.onclick=()=>{let k=b.dataset.layer;flags[k]=!flags[k];applyStyle();refresh()})
 $('props').innerHTML=stat('相对高差',fmt(max-min,2)+' m')+stat('地磁总场',fmt(draft.earth_field.intensity_nt,0)+' nT')+stat('倾角 / 偏角',fmt(draft.earth_field.inclination_deg)+'° / '+fmt(draft.earth_field.declination_deg)+'°')
}
function section(){
 let [a,b]=AB,dist=Math.hypot(a[0]-b[0],a[1]-b[1])
 const path=measure==='route'&&plan?.paths[active]
 profile=path||Array.from({length:301},(_,i)=>{
 let e=mix(a[0],b[0],i/300),q=mix(a[1],b[1],i/300),g=val(z,e,q)
 return [e,q,null,g,val(topZ,e,q)+v.collision_offset,dist*i/300]})
 let dz=profile.at(-1)[3]-profile[0][3],minGap=path?Math.min(...path.map(p=>p[2]-p[4])):0
 let info=measure==='point'?'<div class="big"><b>'+fmt(val(z,...point),2)+'</b> m</div>'+stat('东向 / 北向',point.map(a=>fmt(a)).join(' / ')+' m')+stat('坡度',fmt(val(surfaceGrad,...point))+'°')+stat('碰撞面',fmt(val(topZ,...point)+v.collision_offset,2)+' m'):
 '<div class="big"><b>'+fmt(profile.at(-1)[5],2)+'</b> m</div>'+(path?stat('最小净空',fmt(minGap,2)+' m',minGap<2)+stat('选中无人机','UAV 0'+(active+1)):stat('端点高差',fmt(dz,2)+' m')+stat('平均坡角',fmt(Math.atan2(dz,dist)*180/Math.PI)+'°'))
 if(datum&&measure==='point'){
 let [east,north,h]=datum.origin
 info+=stat('原始平面坐标',fmt(east+point[0])+' / '+fmt(north+point[1]))+stat('原始高程',fmt(h+val(z,...point),2)+' m')
 }
 $('reading').innerHTML=info+(measure!=='route'?'<p class="muted">'+(measure==='cut'?(loadingAB?'点选终点 B':'点选地面重设 A、B 两点'):'点选地面读取坐标与高程')+'</p>':'')
}
let pins=[],birds=[],traces=[],link=[],marker
function tag(p,t,c){let el=document.createElement('div');el.className='pin';el.textContent=t;el.style.background=c;$('pins').append(el);pins.push({p,el});return el}
function refresh(){
 layers();section()
 for(let id of ['point','cut','route'])$(id).classList.toggle('active',id===measure)
 clear(overlay);clear(routeGroup);clear(pinGroup);$('pins').replaceChildren();pins=[];birds=[];traces=[];link=[]
 land.material.transparent=flags.ore;slab.material.transparent=flags.ore;land.material.opacity=flags.ore?.36:1;slab.material.opacity=flags.ore?.32:1
 land.material.depthWrite=slab.material.depthWrite=!flags.ore
 if(flags.ore)for(let item of draft.ore_bodies){
  let o=shape(overlay,item.shape==='prism'?new T.BoxGeometry(1,1,1):new T.SphereGeometry(.5,40,32),new T.MeshStandardMaterial({color:0xe86427,roughness:.47}))
  o.position.set(...item.center_enu_m);o.scale.set(...item.dimensions_m);o.rotation.set(...item.euler_deg.map(a=>a*Math.PI/180));tag(o.position,item.id||'磁源','#ab4b25')
 }
 if(flags.cut&&measure!=='route'){
  if(measure==='cut'){
   const pts=profile.map(p=>[p[0],p[1],p[3]+R*.005])
   line(overlay,pts,'#163b40',.005);line(overlay,pts.map(p=>[p[0],p[1],p[2]+R*.003]),'#ffeb97',.003)
  }
  let ends=measure==='point'?[point]:AB
  ends.forEach((p,i)=>{let pos=[...p,val(z,...p)+R*.012];ball(overlay,pos,.013,ink);ball(overlay,[...p,pos[2]+.006*R],.010,'#ffedab');tag(V(...pos),measure==='point'?'P':i?'B':'A',ink)})
 }
 if(plan&&(measure==='route'||mode==='fleet'))drawPlan()
 marker=ball(pinGroup,[cx,cy,0],.011,'#ff7b38');marker.visible=false
 drawChart();dirty=true
}
function drone(){
 const g=add(routeGroup,new T.Group())
 const part=(geo,col,a,b,c)=>{let o=shape(g,geo,basic(col));o.position.set(a,b,c);return o}
 for(let i of [-1,1])for(let j of [-1,1]){
 let a=part(new T.BoxGeometry(1.6,.19,.14),ink,.46*i,.46*j,0);a.rotation.z=i*j*.785
 part(new T.TorusGeometry(.52,.072,5,22),ink,i,j,.08)
 part(new T.CircleGeometry(.46,22),'#eafafb',i,j,.07)
 part(new T.CylinderGeometry(.1,.1,.2,8),ink,i,j,.09)
 }
 part(new T.BoxGeometry(1.35,.92,.64),'#f6f5e8',0,0,.11)
 part(new T.BoxGeometry(.25,.65,.36),ink,.65,0,.02)
 g.scale.setScalar(R*.014);return g
}
function drawPlan(){
 plan.paths.forEach((path,i)=>{
  const p=path.map(t=>t.slice(0,3))
  line(routeGroup,p,colors[i],.0036,result ? .35 : .88)
  let pts=path.map(t=>[t[0],t[1],t[3]+.6]);line(routeGroup,pts,colors[i],.0017,.65)
  let o=drone();o.position.set(...p[0]);birds.push(o);tag(o.position,'UAV 0'+(i+1),colors[i])
  if(result){
    let l=new T.Line(new T.BufferGeometry().setFromPoints(result.tracks[i].map(p=>V(...p.slice(1)))),new T.LineBasicMaterial({color:colors[i]}))
    add(routeGroup,l);traces.push(l)
    let l2=new T.Line(new T.BufferGeometry().setFromPoints([V(),V()]),new T.LineDashedMaterial({color:colors[i],dashSize:R*.018,gapSize:R*.01}))
    add(routeGroup,l2);link.push(l2)
  }
 })
 if(result){station=ball(routeGroup,result.station,.012,ink);tag(station.position,'地面站',ink);updateTime(ts)}
}
function resize(){
 screenW=canvas.clientWidth;screenH=canvas.clientHeight
 renderer.setSize(screenW,screenH,false)
 dirty=true;drawChart()
}
function render(){
 let aspect=screenW/screenH
 worldWidth=Math.max(R*1.55,R*1.12*aspect)/zoom
 let w=worldWidth/2,h=w/aspect
 camera.left=-w;camera.right=w;camera.top=h;camera.bottom=-h;camera.updateProjectionMatrix()
 let at=V(cx+dx,cy+dy,(max+min)/2-R*.027)
 camera.position.copy(at).add(V(Math.sin(yaw)*Math.cos(tilt),-Math.cos(yaw)*Math.cos(tilt),Math.sin(tilt)).multiplyScalar(2*R))
 camera.lookAt(at);renderer.render(scene,camera)
 for(let {p,el} of pins){
 let q=p.clone().project(camera);el.style.left=((q.x+1)*50)+'%';el.style.top=((1-q.y)*50)+'%'}
 $('dial').setAttribute('transform','rotate('+(-yaw*180/Math.PI)+' 32 32)')
 let length=[.1,.2,.5,1,2,5,10,20,25,50,100,200,500,1000,2000,5000].filter(n=>n*screenW/worldWidth<112).at(-1)||.1
 $('scale').style.width=length*screenW/worldWidth+'px';put('scale',length+' m')
 dirty=false
}
let prev=0
function frame(now){
 let dt=clamp((now-prev)*.001,0,.12);prev=now
 if(playing&&result){updateTime(Math.min(result.duration,ts+dt*+$('rate').value));if(ts>=result.duration)pause()}
 if(spin){yaw+=.16*dt;dirty=true}
 if(dirty)render()
 requestAnimationFrame(frame)
}
function pick(e){
 const rect=canvas.getBoundingClientRect(),ray=new T.Raycaster()
 ray.setFromCamera({x:(e.clientX-rect.left)*2/screenW-1,y:1-(e.clientY-rect.top)*2/screenH},camera)
 const p=ray.intersectObject(land,false)[0]?.point
 if(p){put('coord','E '+fmt(p.x)+'　N '+fmt(p.y)+'　U '+fmt(p.z)+' m');return [p.x,p.y]}
}
let drag=null
canvas.onpointerdown=e=>{drag={x:e.clientX,y:e.clientY,a:yaw,b:tilt,dx,dy,pan:e.button===2||e.shiftKey};canvas.setPointerCapture(e.pointerId)}
canvas.onpointermove=e=>{if(!drag)return pick(e)
 const u=e.clientX-drag.x,b=e.clientY-drag.y
 if(drag.pan){let q=worldWidth/screenW;dx=drag.dx-q*(u*Math.cos(yaw)+b*Math.sin(yaw));dy=drag.dy-q*(u*Math.sin(yaw)-b*Math.cos(yaw))}
 else{yaw=drag.a-u*.006;tilt=clamp(drag.b+b*.005,.12,1.5706)}
 dirty=true}
canvas.onpointerup=e=>{if(drag&&Math.hypot(e.clientX-drag.x,e.clientY-drag.y)<5&&mode==='site'){
 let p=pick(e);if(p){
 if(measure==='cut'){if(loadingAB&&Math.hypot(AB[0][0]-p[0],AB[0][1]-p[1])<.01){drag=null;return}AB[loadingAB?1:0]=p;loadingAB=!loadingAB}
 else{point=p;measure='point'}flags.cut=true;refresh()}}
 drag=null}
canvas.onpointercancel=()=>drag=null;canvas.oncontextmenu=e=>e.preventDefault()
function magnify(k){zoom=clamp(zoom*k,.55,6);dirty=true}
canvas.onwheel=e=>{e.preventDefault();magnify(Math.exp(-e.deltaY*.001))}
$('home').onclick=resetCamera;$('over').onclick=()=>{tilt=1.5706;yaw=0;dirty=true};$('north').onclick=()=>{yaw=0;dirty=true}
$('plus').onclick=()=>magnify(1.22);$('minus').onclick=()=>magnify(.82)
$('orbit').onclick=()=>{$('orbit').classList.toggle('active',spin=!spin)}
$('expand').onclick=()=>document.body.classList.toggle('focus')
$('fold').onclick=()=>document.body.classList.toggle('collapsed')
document.addEventListener('keydown',e=>{if(e.key==='Escape')document.body.classList.remove('focus')})

function drawChart(){
 if(!profile)return
 let c=$('graph'),w=c.clientWidth,h=c.clientHeight
 if(!w||h<18)return
 c.width=w*2;c.height=h*2
 let g=c.getContext('2d');g.scale(2,2);g.font='11px Consolas';g.textBaseline='middle'
 let px=54,pw=w-px-22,py=13,ph=h-37,series=[],labels=[],cap,lo=0,hi=1,unit='m',data=[]
 if(tab==='profile'){
 cap=profile.at(-1)[5]||1
 data=profile.map(p=>[p[5],p[3],p[4],p[2]])
 series=[[1,'#438879','裸地']]
 if(v.surface||profile[0][2]!=null&&$('valley').checked&&!draft.terrain_asset)series.push([2,'#c47b3b','障碍上表面'])
 if(profile[0][2]!=null)series.push([3,'#305ca5','计划航线'])
 lo=Math.min(...data.map(p=>p[1]));hi=Math.max(...data.map(p=>Math.max(p[2],p[3]??-Infinity)))
 let delta=(hi-lo||1)*.11;lo-=delta;hi+=delta
 }else if(result){
 cap=result.duration;unit='s';data=result.packets
 series=result.tracks.map((_,i)=>[i,colors[i],'UAV 0'+(i+1)])
 if(tab==='probe'&&result.options.array){
   data=data.filter(p=>p.uav===active).flatMap(p=>p.probes.map((q,i)=>({uav:i,nt:q.nt,t:p.t})))
   series=['#15796f','#e87543','#85a132','#3286d4'].map((c,i)=>[i,c,'P'+i])
 }
 if(tab==='probe'){let nums=data.map(p=>p.nt);lo=Math.min(...nums)-.1;hi=Math.max(...nums)+.1}
 }
 $('keys').innerHTML=series.map(a=>'<span><em style="background:'+a[1]+'"></em>'+a[2]+'</span>').join('')+(tab==='events'?'<span>× 未送达</span>':'')
 let X=t=>px+pw*t/cap,Y=t=>py+ph*(1-(t-lo)/(hi-lo||1))
 let line=(x,y,x1,y1,col='#dce8e6')=>{g.beginPath();g.strokeStyle=col;g.lineWidth=1;g.moveTo(x,y);g.lineTo(x1,y1);g.stroke()}
 for(let i=0;i<=3;i++){
 let y=py+ph*i/3;line(px,y,px+pw,y)
 if(tab!=='events'){g.fillStyle='#627878';g.textAlign='right';g.fillText(fmt(mix(hi,lo,i/3),1),px-9,y)}}
 g.textAlign='center';let ticks=w<570?4:8
 for(let i=0;i<=ticks;i++){let x=px+pw*i/ticks;line(x,py,x,py+ph,'#e8f0ee');g.fillStyle='#6a7f80';g.fillText(fmt(cap*i/ticks,0)+(i===ticks?' '+unit:''),x,py+ph+15)}
 if(tab!=='events'){g.fillStyle='#50716e';g.fillText(tab==='probe'?'nT':'m',10,py+13)}
 for(let [k,col] of series){
 if(tab==='events'){
 let y=py+ph*(k+.5)/series.length;g.fillStyle=col;g.fillText('0'+(k+1),21,y)
 for(let p of data)if(p.uav===k){
 let t=X(p.t);g.globalAlpha=p.t>ts?.18:1
 if(p.arrival===null){g.fillStyle='#cb6038';g.fillText('×',t,y)}
 else{g.fillStyle=col;g.fillRect(t,y-ph*.12,Math.max(1,X(p.arrival)-t),ph*.24)}
 }g.globalAlpha=1;continue
 }
 g.beginPath()
 for(let p of data){if(tab==='profile')g.lineTo(X(p[0]),Y(p[k]));else if(p.uav===k)g.lineTo(X(p.t),Y(p.nt))}
 g.lineWidth=1.9;g.strokeStyle=col;g.stroke()
 if(tab==='profile'&&k===1){
 g.lineTo(X(cap),py+ph);g.lineTo(px,py+ph);g.closePath()
 let tint=g.createLinearGradient(0,py,0,py+ph);tint.addColorStop(0,'#5aab9380');tint.addColorStop(1,'#74bea511');g.fillStyle=tint;g.fill()}
 }
 if(tab!=='profile')line(X(ts),py,X(ts),py+ph,ink)
 if(tab==='profile'&&probeIndex!=null){
 let p=profile[probeIndex];if(!p)return
 let xx=X(p[5]);line(xx,py,xx,py+ph,ink);g.fillStyle=ink
 let pos=clamp(xx,px+67,w-85)
 let txt=fmt(p[5])+' m  /  '+fmt(p[3])+' m'
 if(p[2]!=null)txt='净空 '+fmt(p[2]-p[4],2)+' m'
 g.fillRect(pos-64,0,128,23);g.fillStyle='white';g.fillText(txt,pos,12)
 }
}
function chooseTab(k){if(k!=='profile'&&!result)return;tab=k;for(let t of ['profile','events','probe'])$(t).classList.toggle('active',t===k);drawChart()}
for(let k of ['profile','events','probe'])$(k).onclick=()=>chooseTab(k)
$('graph').onpointermove=e=>{
 let f=clamp((e.offsetX-54)/($('graph').clientWidth-76),0,1)
 if(tab!=='profile'){if(e.buttons){pause();updateTime(f*result.duration)}return}
 let dist=f*profile.at(-1)[5];probeIndex=profile.findIndex(p=>p[5]>=dist)
 let p=profile[probeIndex];if(p){marker.position.set(p[0],p[1],p[3]+R*.009);marker.visible=true;dirty=true;drawChart()}}
$('graph').onpointerdown=e=>{if(tab!=='profile'){pause();updateTime(clamp((e.offsetX-54)/($('graph').clientWidth-76),0,1)*result.duration)}}
$('graph').onpointerleave=()=>{probeIndex=null;marker.visible=false;dirty=true;drawChart()}
function fieldAt(e,b){
 let i=clamp((e-field.x[0])/(field.x.at(-1)-field.x[0])*(field.x.length-1),0,field.x.length-1.0001),j=clamp((b-field.y[0])/(field.y.at(-1)-field.y[0])*(field.y.length-1),0,field.y.length-1.0001)
 let u=Math.floor(i),w=Math.floor(j),a=field.values
 return mix(mix(a[w][u],a[w][u+1],i-u),mix(a[w+1][u],a[w+1][u+1],i-u),j-w)
}
const oreHistories=new Map()
async function displayField(){
 if(['exp_31b58159320a','exp_af79112026b1'].includes(result?.id)){
  const run=result,at=ts
  const uri=run.id==='exp_af79112026b1'?'outcrop/solo-maps.json':'outcrop/ore-maps.json'
  if(!oreHistories.has(uri))oreHistories.set(uri,await (await fetch(uri)).json())
  const oreHistory=oreHistories.get(uri)
  if(result!==run||at!==ts)return false
  const {x,y,times,counts,maps}=oreHistory
  // Select the latest completed update without using any later observations.
  const i=times.findLastIndex(t=>t<=at)
  if(i<0||!counts[i]){toast('首批磁图将在飞行 '+times[1]+' 秒后可用');return false}
  field={x,y,values:maps[i],bounded:true,caption:'稀疏高斯过程 · '+fmt(times[i],3)+' s · '+counts[i]+' 条 · 灰区在测绘范围外'}
 }else if(result){
 let samples=result.packets.filter(p=>p.used!=null&&p.used<=ts).flatMap(p=>p.probes||[p])
 if(!samples.length)throw Error('当前时刻地面站尚未收到观测')
 let xx=Array.from({length:45},(_,i)=>x[0]+W*i/44),yy=xx.map((_,i)=>y[0]+H*i/44)
 field={x:xx,y:yy,caption:'地面站 · '+fmt(ts)+' s　'+samples.length+' 条 · 航迹投影插值',values:yy.map(b=>xx.map(e=>{
 let sum=0,den=0;for(let p of samples){let w=1/(.5+(p.pos[0]-e)**2+(p.pos[1]-b)**2);sum+=p.nt*w;den+=w}
 return sum/den}))}
 }else{
 if(!field||field.taken){toast('正在计算 SimPEG 磁场切片');field=await api('field-preview',{draft,height:Math.max(15,Math.ceil(max+24))});$('toast').hidden=true;field.caption='SimPEG · '+fmt(field.height,0)+' m 等高切片投影'}
 }
 field.time=ts;field.taken=!!result;field.lim=Math.max(.01,...field.values.flat().map(v=>Math.abs(v)))
 for(let key of Object.keys(textures))if(key.startsWith('field-')){textures[key].dispose();delete textures[key]}
}
all('[data-style]').forEach(b=>b.onclick=async()=>{
 let to=b.dataset.style
 if(to==='field'){pause();b.disabled=true;try{if(await displayField()===false)return}finally{b.disabled=false}}
 style=to;applyStyle()
})
function persist(){localStorage.setItem('aeromag-editor-v6',JSON.stringify({version:6,draft,name:$('title').textContent}))}
function setMode(k){
 pause();mode=k
 all('[data-mode]').forEach(b=>{b.classList.toggle('active',b.dataset.mode===k);$(b.dataset.mode).hidden=b.dataset.mode!==k})
 $('taskbar').hidden=k==='records'
 $('advance').innerHTML=(k==='site'?'规划协同航线':result?'地面站磁图':'运行测绘')+icon('right')
 if(k==='records')records()
 if(k==='site')$('advance').disabled=false
 if(!$('phaseHint')){
   const hint=document.createElement('p')
   hint.id='phaseHint';hint.className='muted'
   hint.textContent='分阶段测绘 · 先生成航迹，再采样并重放地面站链路。消息不会更改航迹。'
   $('advance').before(hint)
 }
 $('phaseHint').hidden=k!=='fleet' 
}
async function changeMode(k){
 setMode(k)
 if(k==='fleet'){
 $('advance').disabled=false
 measure='route';flags.ore=false
 if(!result)await replan()
 else refresh()
 }else if(k==='site'){
 if(style==='field'&&result)style='relief'
 if(result&&beforeReview){draft=beforeReview;clearResult();build()}else{clearResult();measure='cut';applyStyle();refresh()}
 }}
all('[data-mode]').forEach(b=>b.onclick=()=>changeMode(b.dataset.mode))
function options(){let a={};all('#fleetForm input,#fleetForm select').forEach(el=>a[el.id]=el.type==='checkbox'?el.checked:el.type==='number'?+el.value:el.value);if(draft.terrain_asset)a.valley=false;return a}
let seq=0
async function replan(){
 $('objectsRow').hidden=!!draft.terrain_asset
 let token=++seq;active=0;plan=null;put('mission','正在生成航线');$('advance').disabled=true
 $('limits').hidden=$('radio').value!=='limited'
 $('retryRow').hidden=!$('outage').checked
 try{
 let p=await survey('plan',{draft,options:options()});if(token!==seq)return
 plan=p;measure='route';plotStats();refresh();$('advance').disabled=mode==='fleet'&&(p.min_clearance<2||R>650);if(R>650)$('mission').insertAdjacentHTML('afterbegin','<p class="warn">运行磁测前，请将地形裁至 650 米以内。</p>')
 }catch(e){if(token===seq){put('mission',e.message);refresh()}}
}
function plotStats(){
 $('mission').innerHTML='<div class="spread"><h2>'+(result?'飞行记录':'航线预检')+'</h2><span class="muted">'+(result?result.options.backend==='webots'?'Webots':'运动学':'计划')+'</span></div>'+
 plan.paths.map((p,i)=>'<button class="item '+(active===i?'current':'')+'" data-u="'+i+'"><div class="person" style="border-color:'+colors[i]+'"><b>UAV 0'+(i+1)+'</b><small id="fly'+i+'">计划航程 '+fmt(p.at(-1)[5])+' m</small></div></button>').join('')+
 stat('最小净空',fmt(plan.min_clearance,2)+' m',plan.min_clearance<2)+
 (result?(result.min_separation!=null?stat('最小机间距',fmt(result.min_separation,2)+' m'):'')+stat('链路',({ideal:'理想投递',limited:'受限链路',off:'关闭共享',ns3:'ns-3 Wi-Fi'})[result.options.radio])+stat('已投递 / 已采集','<span id="rx"></span>')+stat('当前时刻','<span id="stamp"></span>')+
 '<div class="sub"><h2>消息记录</h2></div><div id="messages"></div><button id="logIndex" class="wide">逐包查验</button><p class="muted">'+(result.completed_route===false?'已达到仿真时限 · ':'')+(result.options.array?'四探头同步采样 · 摘要显示 P0':'机载单点采样')+(result.id==='exp_af79112026b1'?' · KD 矿块叠加围岩场<br>单机固定测线，按到达时间汇总</p>':' · SimPEG 合成场<br>固定分区飞行，按到达时间汇总</p>'):'')
 if(result)$('logIndex').onclick=checkMessage
 if(result?.options.array&&(result.options.valley||result.terrain===pizID))$('mission').insertAdjacentHTML('afterbegin','<a href="/terrain.html'+(result.id==='exp_af79112026b1'?'?scene=solo':result.id==='exp_31b58159320a'?'?scene=ore':result.id==='exp_6ca1478fba7e'?'':result.id==='exp_a5e1e9325d5b'?'?scene=valley':'?exp='+encodeURIComponent(result.id))+'" class="item"><b>进入三维阵列回放 ↗</b></a>')
 all('[data-u]').forEach(b=>b.onclick=()=>{active=+b.dataset.u;plotStats();refresh();drawChart()})
}
function checkMessage(){
 pause()
 let items=result.packets.filter(p=>p.t<=ts&&p.uav===active)
 if(!items.length)return toast('尚未采样')
 dialog('UAV 0'+(active+1)+' · 消息记录','<div class="pair"><label>序号<input id="logSeq" type="number" min="0" max="'+(items.length-1)+'" value="'+(items.length-1)+'"></label><label>时间索引<input type="range" id="msgTime" min="0" max="'+(items.length-1)+'" value="'+(items.length-1)+'"></label></div><div id="check"></div><button class="prime wide" id="seekPacket">回到采样位置</button>')
 function show(i){
  i=clamp(Math.floor(i),0,items.length-1)
  const p=items[i];$('msgTime').value=$('logSeq').value=i
  const stamp=n=>n==null?'—':fmt(n,6)+' s'
  $('check').innerHTML=stat('采样',stamp(p.t))+stat('发送',result.options.radio==='off'?'未启用':stamp(p.send))+stat('到达',stamp(p.arrival))+stat('地面站可用',stamp(p.used))+stat('地形遮挡',p.blocked?'有':'无')+stat('缓存补传',p.buffered||(result.options.retry&&result.options.outage&&p.t>=10&&p.t<25&&p.send>=25)?'是':'否')+(p.probes||[p]).map((q,i)=>stat('P'+i+' 磁异常',fmt(q.nt,4)+' nT')).join('')+stat('东 / 北 / 高',p.pos.map(x=>fmt(x,2)).join(' / ')+' m')+'<p>任务回放 · 时间均为仿真秒，地面站每半秒汇总已投递的观测。</p>'
  $('seekPacket').onclick=()=>{$('dialog').close();updateTime(p.t)}
 }
 $('msgTime').oninput=e=>show(+e.target.value);$('logSeq').onchange=e=>show(+e.target.value);show(items.length-1)
}
function pause(){playing=false;$('play').innerHTML=icon('play')}
function clearResult(){
 pause();result=null;plan=null;active=0;ts=0
 $('events').disabled=$('probe').disabled=true;$('player').hidden=true;$('fleetForm').hidden=false
 chooseTab('profile')
}
function updateTime(t){
 ts=Math.min(result.duration,Math.max(0,t));$('seek').value=ts
 if(style==='field'&&field?.taken&&Math.abs((field.time??-1)-ts)>.01){style='relief';applyStyle()}
 put('clock',fmt(ts)+' / '+fmt(result.duration)+' s');put('stamp',fmt(ts,2)+' s')
 let sent=result.packets.filter(p=>p.t<=ts),received=sent.filter(p=>p.arrival!=null&&p.arrival<=ts).sort((a,b)=>b.arrival-a.arrival)
 if($('logIndex'))$('logIndex').disabled=!sent.length
 put('rx',received.length+' / '+sent.length)
 $('messages').innerHTML=received.slice(0,3).map(p=>'<div class="stat spread"><span>0'+(p.uav+1)+' · #'+p.seq+'</span><strong>'+fmt(p.arrival,2)+' s　'+fmt(p.nt,2)+' nT</strong></div>').join('')||'<p class="muted">暂无投递记录</p>'
 result.tracks.forEach((tr,i)=>{
 let k=Math.min(tr.length-2,Math.max(0,Math.floor(ts*2)));while(k>0&&tr[k][0]>ts)k--
 let a=tr[k],b=tr[k+1],f=clamp((ts-a[0])/(b[0]-a[0]),0,1)
 let pos=birds[i].position;pos.set(...[1,2,3].map(j=>mix(a[j],b[j],f)))
 birds[i].rotation.z=Math.atan2(b[2]-a[2],b[1]-a[1]);traces[i].geometry.setDrawRange(0,k+1)
 let p=sent.findLast(q=>q.uav===i),l=link[i];l.visible=!!received.find(q=>q.uav===i&&ts-q.arrival<.55)
 l.geometry.attributes.position.setXYZ(0,...pos.toArray());l.geometry.attributes.position.setXYZ(1,...station.position.toArray());l.geometry.attributes.position.needsUpdate=true;l.frustumCulled=false;l.computeLineDistances()
 put('fly'+i,'高度 '+fmt(pos.z)+' m　'+(p?fmt(p.nt,2)+' nT':'—'))
 })
 dirty=true;if(tab!=='profile')drawChart()
}
async function sample(n){openResult(await (await fetch(n+'.json')).json());$('play').click()}
$('example').onclick=()=>sample(draft.terrain_asset===pizID?'outcrop/flight':'array-flight')
let beforeReview
function openResult(item){
 if (!result)beforeReview=draft

 clearResult();draft=item.request.draft
 build();result=plan=item.result;setMode('fleet');measure='route';flags.ore=false
 $('player').hidden=false;$('seek').max=result.duration
 $('events').disabled=$('probe').disabled=false;$('fleetForm').hidden=true
 all('#fleetForm input,#fleetForm select').forEach(el=>{if(el.type==='checkbox')el.checked=!!result.options[el.id];else el.value=result.options[el.id]})
 $('advance').disabled=false;plotStats();refresh();chooseTab('events');updateTime(0)
}
$('play').onclick=()=>{if(playing)return pause();if(ts>=result.duration)ts=0;playing=true;$('play').innerHTML=icon('pause')}
$('seek').oninput=()=>{pause();updateTime(+$('seek').value)}
function download(name,obj){const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(obj)],{type:'application/json'}));a.download=name+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000)}
$('export').onclick=()=>download(result.id,{result,draft})
$('fleetForm').onchange=replan
$('new').onclick=()=>{clearResult();style='relief';applyStyle();changeMode('fleet')}
$('advance').onclick=async()=>{
 if(mode==='site')return changeMode('fleet')
 if(result)return document.querySelector('[data-style=field]').click()
 $('advance').disabled=true
 const controls=all('#fleetForm input,#fleetForm select,#new')
 controls.forEach(el=>el.disabled=true)
 try{
 let job=await survey('execute',{draft,options:options()})
 sessionStorage.setItem('survey-watch',job.id);await watch(job.id)
 }finally{controls.forEach(el=>el.disabled=false);$('advance').disabled=false}
}
async function watch(id){
 let t
 do{
 t=await survey('result',{id})
 if(t.state==='running'){if(mode==='fleet')put('advance',t.label);await new Promise(r=>setTimeout(r,1600))}
 }while(t.state==='running')
 sessionStorage.removeItem('survey-watch')
 if(t.state==='failed'){if(mode==='fleet')put('advance','重新运行');throw Error(t.label)}
 if(mode==='fleet'){openResult(t);$('play').click()}else toast('测绘结果已保存到实验记录')
}
async function records(){
 let [jobs,logs]=await Promise.all([survey('list'),api('runs')])
 $('results').innerHTML='<button class="item" id="soloLog"><b>航磁探测 · 单机四探头</b><small>固定测线 · KD 矿体 · 分时磁图</small></button><button class="item" id="oreLog"><b>岩脊之下 · 山地磁源定位</b><small>双机历史记录 · 稀疏高斯过程建图</small></button><button class="item" id="pizLog"><b>高山露头 · 双机实测地形</b><small>Webots · 四探头 · 模拟磁源</small></button><button class="item" id="arrayLog"><b>山谷双机 · 四探头</b><small>Webots　·　建筑与树冠避障</small></button><button class="item" id="twin"><b>双机分区 · Webots</b><small>实算样例　·　受限链路</small></button><button class="item" id="radioReplay"><b>双机分区 · ns-3</b><small>实算样例　·　运动学与 Wi-Fi 重放</small></button><div class="sub"><h2>测区任务</h2></div>'+ (jobs.map(j=>'<button class="item" data-job="'+j.id+'"><b>'+html(j.label)+'</b><small>'+j.id+(j.received!=null?' · '+j.received+' 条投递':'')+'</small></button>').join('')||'<p class="muted">暂无测区任务</p>')+'<div class="sub"><h2>单机实验</h2></div>'+logs.map(r=>'<a class="item" href="review.html?run='+r.id+'"><b>'+r.id+'</b><small>'+new Date(r.updated*1000).toLocaleDateString()+' · '+html(r.state)+'　'+fmt(r.time_s||0)+' s</small></a>').join('')
 $('soloLog').onclick=()=>sample('outcrop/solo-flight');$('oreLog').onclick=()=>sample('outcrop/ore-flight');$('pizLog').onclick=()=>sample('outcrop/flight');$('arrayLog').onclick=()=>sample('array-flight');$('twin').onclick=()=>sample('twin');$('radioReplay').onclick=()=>sample('radio');all('[data-job]').forEach(b=>b.onclick=async()=>{let t=await survey('result',{id:b.dataset.job});if(t.state==='complete')openResult(t);else toast(t.label)})
}
$('refresh').onclick=records
$('resetAB').onclick=()=>{AB=[[x[0]+W*.07,cy-H*.23],[x.at(-1)-W*.08,cy+H*.2]];loadingAB=false;$('cut').click()}
for(let k of ['point','cut','route'])$(k).onclick=async()=>{measure=k;flags.cut=true;loadingAB=false;if(k==='route')await replan();else{seq++;plan=null;refresh()}}


function dialog(t,s){put('dialogTitle',t);$('content').innerHTML=s;$('dialog').showModal()}
$('close').onclick=()=>$('dialog').close()
$('dialog').addEventListener('close',()=>{const vid=$('movie');if(vid){vid.pause();vid.remove()};$('dialog').classList.remove('theater')})
$('film').onclick=()=>{
 pause();$('dialog').classList.add('theater')
 dialog('航磁探测','<video id="movie" playsinline autoplay controls poster="outcrop/summit.jpg" src="media/AeromagneticSurvey.mp4"></video><div class="chapters">'+
 [[0,'飞行'],[8,'透视'],[16,'磁测'],[24,'梯度'],[28,'巡矿'],[33,'选段'],[36,'侧探'],[39,'建图'],[42,'复核'],[44,'锁定'],[48,'矿体'],[56,'定位回传']].map(([t,n])=>'<button data-minute="'+t+'">'+n+'</button>').join('')+'<a href="/?scene=ggipp&film=fleet">多机协同</a><a href="/?scene=ggipp">GG-IPP 航迹</a><a download href="media/AeromagneticSurvey.mp4">下载影片 '+icon('download')+'</a></div>')
 all('[data-minute]').forEach(b=>b.onclick=()=>{$('movie').currentTime=+b.dataset.minute;$('movie').play()})
}
function useTerrain(a){
 draft=structuredClone(draft)
 draft.terrain_asset=a?.id||null
 const old=[cx,cy];clearResult();build()
 draft.drone.initial_position_enu_m=[cx,cy,val(z,cx,cy)+30]
 draft.ore_bodies.forEach(o=>{
 let [e,b,u]=o.center_enu_m
 e=clamp(e-old[0]+cx,x[0],x.at(-1));b=clamp(b-old[1]+cy,y[0],y.at(-1))
 o.center_enu_m=[e,b,val(z,e,b)-25]
 })
 persist();setMode('site');refresh();$('dialog').close()
}
$('sceneSelect').onclick=()=>{
 let a=boot.assets.filter(o=>o.kind==='terrain'&&!o.builtin&&!o.deleted_at)
 dialog('测区与场景','<button class="item" id="builtin"><b>Wasatch 山地</b><small>USGS 3DEP · 252 × 252 m</small></button>'+a.map((o,i)=>'<button class="item" data-n="'+i+'"><b>'+html(o.name)+'</b><small>'+html(o.manifest?.crs||'ENU')+' · '+o.preview.x.length+' × '+o.preview.y.length+'</small></button>').join('')+boot.scenes.map(o=>'<button class="item" data-id="'+o.id+'"><b>'+html(o.name)+'</b><small>场景存档</small></button>').join('')+'<p>更换地形会将起点移至中心上方 30 m，矿体中心重置到当地地面以下 25 m。载入已保存的场景保留原始布置。</p>')
 $('builtin').insertAdjacentHTML('afterend','<button id="alps" class="item"><b>瑞士山地</b><small>swisstopo · swissALTI3D　/　GeoTIFF</small></button><button id="blocks" class="item"><b>Wasatch · 障碍试验</b><small>地面高程与四处人工障碍　/　NPZ</small></button>')
 const loadSample=n=>{$('dialog').close();$('import').onclick(n)}
 $('alps').onclick=()=>loadSample('Swiss Alps.tif');$('blocks').onclick=()=>loadSample('Wasatch · 障碍试验.npz')
 $('builtin').onclick=()=>useTerrain(null);all('[data-n]').forEach(b=>b.onclick=()=>useTerrain(a[+b.dataset.n]))
 all('[data-id]').forEach(b=>b.onclick=async()=>{let r=await api('scene/'+b.dataset.id);draft=r.draft;clearResult();build();setMode('site');persist();$('dialog').close()})
}
$('save').onclick=()=>{dialog('保存场景','<label>场景名称<input id="saveName" maxlength="80"></label><button class="prime wide" id="saveNow">保存到资源库</button>');$('saveName').value=$('title').textContent
 $('saveNow').onclick=async()=>{try{let r=await api('save',{name:$('saveName').value,draft});boot.scenes.push(r);persist();$('dialog').close();toast('场景已保存')}catch(e){put('dialogTitle',e.message)}}}
function file(id,label,ext){return '<label>'+label+'<input id="'+id+'" type="file" accept="'+ext+'"></label>'}
$('import').onclick=async chosen=>{
 const demo=typeof chosen==='string'?chosen:null
 dialog('导入测区','<p>选择本地米制 NPZ、投影 GeoTIFF 或已分类的 LAS / LAZ。地面和表面需共用坐标、像元与垂直基准。</p>'+file('ground','地面或点云','.npz,.tif,.tiff,.las,.laz')+file('surface','表面高程 · 可选','.tif,.tiff')+file('ortho','正射影像 · 可选','.tif,.tiff')+'<label>垂直基准<input id="vertical" value="本地相对高程"></label><details><summary>裁剪范围 · 自左上角起算</summary><div class="pair">'+['左','上','右','下'].map((s,i)=>'<label>'+s+'边界 %<input class="crop" type="number" min="0" max="100" value="'+(i<2?0:100)+'"></label>').join('')+'</div></details><p id="info">原始文件合计不超过 60 MB。附加图层仅支持 GeoTIFF。</p><button id="inspect" class="wide prime">检查并预览</button>')
 if(demo){
  const f=await fetch('media/'+encodeURIComponent(demo));if(!f.ok)throw Error('示例文件不可用')
  const dt=new DataTransfer();dt.items.add(new File([await f.blob()],demo));$('ground').files=dt.files
  if(demo.endsWith('.tif')){
   $('vertical').value='swissALTI3D · 原栅格高程'
   put('info','瑞士联邦测绘局 swissALTI3D · 完整范围用于地形查看，运行测绘可选择中心 50%。')
   $('info').insertAdjacentHTML('beforeend',' <button class="text" id="centerCrop">选中心 50%</button>')
   $('centerCrop').onclick=()=>{all('.crop').forEach((n,i)=>n.value=i<2?25:75);document.querySelector('#content details').open=true}
  }else put('info','Wasatch 实测地形与四处人工障碍，用于净空检查。')
 }
 $('inspect').onclick=async()=>{
 $('inspect').disabled=true
 try{
 let b={vertical:$('vertical').value,crop:all('.crop').map(e=>+e.value)},bytes=0
 for(let k of ['ground','surface','ortho']){
 const file=$(k).files[0];if(!file)continue;bytes+=file.size
 if(bytes>60000000)throw Error('文件总量超过 60 MB')
 b[k]={name:file.name,data:await new Promise((ok,bad)=>{let fr=new FileReader;fr.onload=()=>ok(fr.result.split(',')[1]);fr.onerror=bad;fr.readAsDataURL(file)})}}
 if(!b.ground)throw Error('请选择地面高程或点云')
 put('info','正在读取坐标与地形')
 const asset=await survey('import',b);if(!boot.assets.some(a=>a.id===asset.id))boot.assets.push(asset);let p=asset.preview
 $('content').innerHTML='<canvas id="mini" width="460" height="176" style="width:100%;border-radius:8px"></canvas>'+stat('坐标系',html(asset.manifest.crs))+stat('计算网格',p.x.length+' × '+p.y.length)+stat('相对高差',fmt(p.relief,2)+' m')+stat('障碍面',p.surface?'已配准':'无')+stat('正射影像',p.ortho?'已配准':'无')+'<p>应用后起点将置于测区中心上方 30 m，矿体中心位于当地地面以下 25 m。</p><button id="use" class="prime wide">应用测区</button>'
 let g=$('mini').getContext('2d'),pal=grad('relief'),lo=Math.min(...p.z.flat())
 p.z.forEach((row,j)=>row.forEach((v,i)=>{g.fillStyle='rgb('+pal[Math.round(255*(v-lo)/(p.relief||1))].join(',')+')';g.fillRect(460*i/row.length,176*(p.y.length-1-j)/p.y.length,460/row.length+1,176/p.y.length+1)}))
 $('use').onclick=()=>useTerrain(asset)
 }catch(e){put('info',e.message);$('inspect').disabled=false}
 }
}
all('a[href^="editor"]').forEach(a=>a.onclick=()=>{if(!result)persist()})
build();clearResult();setMode('site');resize();new ResizeObserver(resize).observe($('view'));new ResizeObserver(drawChart).observe($('graph'))
requestAnimationFrame(frame)
if(sessionStorage.getItem('survey-watch')){await changeMode('fleet');watch(sessionStorage.getItem('survey-watch'))}
else{
 const query=new URLSearchParams(location.search),view=query.get('view')
 if(view==='array')await sample('array-flight')
 if(view==='solo')await sample('outcrop/solo-flight')
 if(view==='ore')await sample('outcrop/ore-flight')
 if(view==='outcrop')await sample('outcrop/flight')
 if(view==='records'||view==='fleet')await changeMode(view)
 if(/^exp_[0-9a-f]{12}$/.test(query.get('exp')))openResult(await survey('result',{id:query.get('exp')}))
}
window.atlas={view:(a,b,c)=>{yaw=a;tilt=b;zoom=c;dirty=true;render()},time:t=>{pause();updateTime(t);render()},getResult:()=>result,load:async id=>openResult(await survey('result',{id})),render}

