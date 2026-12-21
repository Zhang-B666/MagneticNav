import {outcrop,siteName,siteID,shots,comparePhotos} from './outcrop.js'
import {plantScan} from './scan.js'
import {planView} from './formation.js'
import * as T from 'three'
import {V,C,scenery,group,mesh,solid,flat,clamp,mix,tau} from './scenery.js'
import {aircraft,hues,beam} from './instrument.js'
const $=k=>document.getElementById(k),all=s=>[...document.querySelectorAll(s)],params=new URLSearchParams(location.search)
if(params.has('run'))location.replace('editor.html'+location.search)
const get=async path=>{let x=await fetch(path);if(!x.ok)throw Error(path);return x.json()}
const oldDemo=params.get('scene')==='valley'||['woods','village','plant'].includes(params.get('view'))
let [boot,record]=await Promise.all([get('/api/bootstrap'),get(oldDemo?'array-flight.json':params.get('scene')==='ggipp'?'outcrop/gg-flight.json':params.get('scene')==='solo'?'outcrop/solo-flight.json':params.get('scene')==='ore'?'outcrop/ore-flight.json':'outcrop/flight.json')])
if(params.has('exp')&&/^exp_[0-9a-f]{12}$/.test(params.get('exp'))){
 let r=await fetch('/api/survey/result',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:params.get('exp')})}).then(r=>r.json())
 if((r.result?.options?.valley||r.result?.terrain===siteID)&&r.result?.options?.array)record=r
 else{$("status").textContent="请选择已完成的四探头实景或山谷任务";throw Error("任务不兼容")}
}
let result=record.result,arms=result.audit.lever_arms_m,log=result.tracks.map((_,i)=>result.packets.filter(p=>p.uav===i)),palette=['#79ffdc','#ffae57']
const stage=$('stage'),renderer=new T.WebGLRenderer({canvas:$('world'),antialias:true,alpha:false,preserveDrawingBuffer:true,powerPreference:'high-performance'})
renderer.shadowMap.enabled=true;renderer.shadowMap.type=T.PCFShadowMap;renderer.shadowMap.autoUpdate=false;renderer.shadowMap.needsUpdate=true
const scene=new T.Scene(),cam=new T.PerspectiveCamera(48,1,.035,9500);cam.up.set(0,0,1)
const real=result.terrain===siteID
const site=boot.assets.find(o=>o.id===siteID)
const ggReplay=result.id==='ggipp_replay'
const sceneTitle=ggReplay?'<small>GG-IPP　 /　 航磁探测</small><h1>梯度引导巡矿</h1><div>论文航迹 · 山地回放</div>':real?siteName:'<small>WASATCH　 /　 01</small><h1>山地航磁测区</h1><div>实测高程 · 模拟地物</div>'
$('sceneName').innerHTML=sceneTitle
if(real){
 $('chips').innerHTML=Object.entries({valley:'露头',cliff:'岩壁',detail:'近察',ridge:'山脊',team:result.tracks.length===1?'俯瞰':'双机',chase:'跟飞',payload:'阵列'}).map(([k,n])=>'<button data-view="'+k+'">'+n+'</button>').join('')
 $('sweep').title='显示 10 米等高线';$('effectLabel').textContent='等高距 10 m'
 document.querySelectorAll('nav a[href^="atlas.html"]').forEach(a=>a.href+=(a.href.includes('?')?'&':'?')+'site=piz')
 renderer.shadowMap.enabled=false
}else{$('photos').hidden=$('credit').hidden=true}
const land=real?await outcrop(scene,site.preview,s=>$('status').textContent=s).catch(e=>{$('status').textContent='测区载入失败，请刷新页面或检查本地模型';throw e}):scenery(scene,boot.default_terrain,await get('valley.json'))
const sweepPlant=real?()=>{}:plantScan(land),drawMap=planView($('map'),result,palette,real?96:126)
const vehicles=result.tracks.map((_,i)=>aircraft(scene,i,arms)),trail=group(scene),effects=group(scene)
const markers=[],beams=[],traces=[]
let selected=0,mode='valley',now=Math.min(375,result.duration*.85),running=false,frame=0,auto=false,activePath=false,scan=false,preview=false,offline=false
const name=['机体原点','纵向 +X','横向 +Y','垂向 +Z']
function pin(host,label,c,style=''){let e=document.createElement(host==='axes'?'span':'div');e.style.setProperty('--c',c);e.textContent=label;e.className=style;$(host).append(e);return e}
function project(el,point,camera,host,show=true){
 let q=point.clone().project(camera)
 el.hidden=!show||q.z>1||q.z< -1||Math.abs(q.x)>1||Math.abs(q.y)>1
 if(!el.hidden){el.style.left=(q.x+1)*50+'%';el.style.top=(1-q.y)*50+'%'}
}
const station=V(...result.station)
let antenna=V(station.x,station.y,land.ground(station.x,station.y))
beam(land.world,antenna,station,.118,solid(0x929b9e))
for(let a=0;a<3;a++){
 const dir=V(Math.cos(a*tau/3),Math.sin(a*tau/3),0)
 beam(land.world,antenna.clone().addScaledVector(dir,3),station,.03,0x525957)
}
mesh(land.world,new T.SphereGeometry(.53,12,8),flat(0xffb43b),...station.toArray(),false)
const baseTag=pin('tags','地面站','#eeeeee')
const bySensor=arms.map((_,i)=>pin('tags','P'+i,hues[i],'sensor'))
let packetSlots=[],columns=[]
for(let [i,q] of vehicles.entries()){
 markers.push(pin('tags','UAV 0'+(i+1),palette[i]))
 let points=result.tracks[i].map(a=>V(...a.slice(1)))
 let path=mesh(trail,new T.TubeGeometry(new T.CatmullRomCurve3(points),520,.23,5,false),flat(palette[i],{transparent:true,opacity:.64,depthWrite:false}),0,0,0,false)
 traces.push(path)
 let l=new T.Line(new T.BufferGeometry().setFromPoints([V(),station]),new T.LineDashedMaterial({color:palette[i],dashSize:1.8,gapSize:1.3,transparent:true,opacity:.7}))
 l.frustumCulled=false;trail.add(l);beams.push(l)
 let dot=mesh(trail,new T.SphereGeometry(.61,10,8),flat('#fcfff4'),0,0,0,false);packetSlots.push(dot)
 let col=mesh(effects,new T.CylinderGeometry(.05,6,1,40,1,true).rotateX(Math.PI/2),flat(palette[i],{transparent:true,opacity:.2,depthWrite:false,side:T.DoubleSide}),0,0,0,false)
 columns.push(col)
}
const laser=mesh(effects,new T.PlaneGeometry(280,68),new T.ShaderMaterial({transparent:true,depthWrite:false,side:T.DoubleSide,vertexShader:'varying vec2 v;void main(){v=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',fragmentShader:'varying vec2 v;void main(){float h=1.-v.y;float a=step(.944,fract(v.x*92.))+step(.94,fract(v.y*23.));gl_FragColor=vec4(.15,1.,.85,.32*h+.31*a*h);}'}),0,0,17,false)
laser.rotation.x=Math.PI/2
let scanGrid=mesh(effects,land.groundMesh.geometry,flat(0x5bffde,{wireframe:true,transparent:true,opacity:.21,depthWrite:false}),0,0,.27,false)
const nodes=group(effects),fieldPlane=group(effects)
const vert=[],rgb=[]
const delivered=result.packets.filter(p=>p.used!=null).sort((a,b)=>a.used-b.used)
for(let p of delivered)for(let q of p.probes){
 let [x,y,z]=q.pos;vert.push(x,y,land.ground(x,y)+.6);rgb.push(...C(q.nt>0?0xff8642:0x61e9ff).toArray())
}
let samples=new T.BufferGeometry();samples.setAttribute('position',new T.Float32BufferAttribute(vert,3));samples.setAttribute('color',new T.Float32BufferAttribute(rgb,3))
const cloud=new T.Points(samples,new T.PointsMaterial({vertexColors:true,size:1.5,transparent:true,opacity:.9}));nodes.add(cloud)
let fieldMat=new T.ShaderMaterial({transparent:true,depthWrite:false,side:T.DoubleSide,uniforms:{phase:{value:0}},vertexShader:`varying vec2 v;void main(){v=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position+vec3(0.,0.,1.),1.);}`,fragmentShader:`varying vec2 v;uniform float phase;void main(){float f=length((v-vec2(20.,-10.))*vec2(.84,1.12));float r=fract(f*.05-phase);float k=1.-smoothstep(0.,.12,r);gl_FragColor=vec4(1.,.52,.14,(.05+.91*k)*(1.-smoothstep(0.,98.,f)));}`})
mesh(fieldPlane,land.groundMesh.geometry,fieldMat,0,0,0,false)
const insetScene=new T.Scene(),insetCam=new T.PerspectiveCamera(42,1,.01,20)
const insetR=new T.WebGLRenderer({canvas:$('rig'),antialias:true,alpha:true,preserveDrawingBuffer:true})
insetScene.add(new T.HemisphereLight(0xffffff,0xd1dbf8,2.1));let focusLight=new T.DirectionalLight(0xffffff,2.7);focusLight.position.set(3,-4,6);insetScene.add(focusLight)
let rigs=[0,1].map(i=>aircraft(insetScene,i,arms,true)),axes=arms.map((_,i)=>pin('axes','P'+i,hues[i]))
let rigYaw=.84,rigPitch=.39
insetCam.up.set(0,0,1)
$('readings').innerHTML=name.map((label,i)=>'<div class="bar"><span><i style="background:'+hues[i]+'"></i>P'+i+'　'+label+'</span><strong id="value'+i+'"></strong></div>').join('')
function inset(){
 let tgt=V(.13,.13,.164)
 insetCam.position.copy(tgt).addScaledVector(radial(rigYaw,rigPitch),1.37);insetCam.lookAt(tgt)
 rigs.forEach((r,i)=>{r.g.visible=i===selected;r.tick(0,insetCam)})
 insetR.render(insetScene,insetCam)
 rigs[selected].nodes.forEach((o,i)=>project(axes[i],o.position,insetCam,'axes'))
}
function radial(yaw,pitch){return V(Math.sin(yaw)*Math.cos(pitch),-Math.cos(yaw)*Math.cos(pitch),Math.sin(pitch))}
const presets=real?shots:{
 valley:[[-46,-93,27],[-1,4,10],49],woods:[[-7,-88,4],[-10,-34,5],60],
 village:[[-7,-55,4],[-18,-35,1],57],plant:[[-48,28,19],[-20,62,9],54],team:[[-62,-184,174],[4,3,15],54]
}
let target=V(),yaw=0,pitch=.3,range=70,tracking=false,anim=null,offset=V(),followYaw=0
function pointCamera(p,t,lens=48){
 cam.position.copy(p);cam.lookAt(t);cam.fov=lens;cam.updateProjectionMatrix()
}
function flight(t){
 now=clamp(t,0,result.duration)
 samples.setDrawRange(0,delivered.filter(p=>p.used<=now).length*arms.length)
 for(let [i,u] of vehicles.entries()){
  let list=log[i],j=clamp(Math.floor(now*2),0,list.length-1)
  while(j>0&&list[j].t>now)j--
  while(j+1<list.length&&list[j+1].t<=now)j++
  let a=list[j],b=list[Math.min(j+1,list.length-1)],f=clamp((now-a.t)/(b.t-a.t||1))
  u.g.position.fromArray(a.pos).lerp(V(...b.pos),f)
  u.g.quaternion.fromArray(a.quat).slerp(new T.Quaternion().fromArray(b.quat),f)
  const epoch=ggReplay&&result.observations.findLast(obs=>obs[0]<=now)
  u.packet=epoch?{...a,probes:a.probes.map((p,n)=>({...p,nt:epoch[n+4]}))}:a
  u.sent=list.slice(Math.max(0,j-10),j+1).findLast(p=>p.arrival!=null&&p.arrival<=now)
  let pos=u.g.position,z=land.ground(pos.x,pos.y),l=beams[i]
  traces[i].geometry.setDrawRange(0,Math.floor(520*(ggReplay?result.progress[j]+f*(result.progress[Math.min(j+1,list.length-1)]-result.progress[j]):(j+f)/(list.length-1)))*30)
  l.geometry.attributes.position.setXYZ(0,pos.x,pos.y,pos.z);l.geometry.attributes.position.needsUpdate=true;l.computeLineDistances()
  let ok=!!u.sent&&now-u.sent.arrival<.7
  l.visible=ok;packetSlots[i].visible=ok;packetSlots[i].position.copy(pos).lerp(station,clamp((now-(u.sent?.arrival||0))/.5))
  columns[i].scale.z=pos.z-z;columns[i].position.set(pos.x,pos.y,(pos.z+z)*.5)
 }
}
function view(k,immediate=false){
 if(!presets[k]&&!['chase','payload'].includes(k))return
 tracking=!presets[k];mode=k;offset.set(0,0,0)
 if(tracking){range=k==='payload'?1.76:2.74;pitch=k==='payload'?.31:.13;yaw=k==='payload'?.84:1.17;cam.fov=k==='payload'?40:48}
 else{let [p,t,f]=presets[k];target.fromArray(t);let d=V(...p).sub(target);range=d.length();yaw=Math.atan2(d.x,-d.y);pitch=Math.asin(d.z/range);cam.fov=f}
 all('[data-view]').forEach(b=>b.classList.toggle('on',b.dataset.view===k))
 $('sceneName').hidden=tracking
 $('map').hidden=k!=='team';stage.classList.toggle('formation',k==='team')
 anim=immediate?null:{start:performance.now(),p:cam.position.clone(),q:cam.quaternion.clone()}
}
function camera(){
 if(tracking){
  let u=vehicles[selected],p=u.g.position
  target.copy(p).add(offset)
  if(mode==='payload')target.add(V(.117,.117,.13).applyQuaternion(u.g.quaternion))
 }
 let pos=radial(yaw,pitch).multiplyScalar(range).add(target)
 if(!model&&Math.max(Math.abs(pos.x),Math.abs(pos.y))<(real?96:122))pos.z=Math.max(pos.z,land.terrain(pos.x,pos.y)+.62)
 pointCamera(pos,target,cam.fov)
 if(anim){
  let f=clamp((performance.now()-anim.start)/980);if(f>=1)anim=null
  else{f=f*f*(3-2*f);cam.position.lerp(anim.p,1-f);cam.quaternion.slerp(anim.q,1-f)}
 }
}
let model=null,explore=null
function render(t,halo=true){
 land.tick(t);trail.visible=activePath&&!tracking&&!model;effects.visible=scan&&!model;laser.position.y=(t*35)%260-130;fieldMat.uniforms.phase.value=t*.54
 if(real){effects.visible=false;land.contour(scan)}
 if(!offline){camera();sweepPlant(scan&&mode==='plant'?(t%5)/5:null);effects.visible=!real&&mode!=='plant'&&scan&&!model;fieldPlane.visible=scan;scanGrid.visible=true}
 let close=cam.position.distanceTo(vehicles[selected].g.position)<3.6
 for(let [i,u] of vehicles.entries()){
   u.g.visible=!model;u.tick(t,cam,halo&&close&&i===selected)
   let dist=cam.position.distanceTo(u.g.position)
   u.g.scale.setScalar(1)
   if(!offline&&!tracking&&dist>46)u.g.scale.setScalar(clamp(dist*.033,1,8))
   if(offline&&preview)u.g.scale.setScalar(clamp(dist*.035,1,7))
 }
 renderer.render(scene,cam)
 if(offline)return
 for(let [i,u] of vehicles.entries()){
  project(markers[i],u.g.position,cam,'tags',!tracking&&!model)
  let h=u.g.position.z-land.ground(u.g.position.x,u.g.position.y)
  all('[data-u] span')[i].textContent=h.toFixed(1)+' m'
 }
 let u=vehicles[selected],p=u.packet
 drawMap(vehicles,beams)
 project(baseTag,station,cam,'tags',!tracking&&mode==='team'&&!model)
 u.nodes.forEach((o,i)=>{project(bySensor[i],o.getWorldPosition(V()),cam,'tags',close&&!model);$('value'+i).textContent=p.probes[i].nt.toFixed(3)})
 $('progress').value=now;$('time').textContent=now.toFixed(1)+' / '+result.duration.toFixed(1)+' s'
 $('sampletime').textContent=p.t.toFixed(3)+' s'
 $('gap').innerHTML=vehicles.length===2?'机间距离 <span>'+vehicles[0].g.position.distanceTo(vehicles[1].g.position).toFixed(1)+' m</span>':'单机'
 $('signal').innerHTML=ggReplay?'当前航段 <span>'+result.events.findLast(e=>e[0]<=now)[1]+'</span>':'已到达 / 已采集 <span>'+result.packets.filter(q=>q.arrival!=null&&q.arrival<=now).length+' / '+result.packets.filter(q=>q.t<=now).length+'</span>'
}
function resize(){
 let w=stage.clientWidth,h=stage.clientHeight
 renderer.setPixelRatio(Math.min(window.devicePixelRatio,1.75));renderer.setSize(w,h,false);cam.aspect=w/h;cam.updateProjectionMatrix()
 if($('inset').clientWidth){let a=$('inset').clientWidth,b=$('inset').clientHeight;insetR.setPixelRatio(2);insetR.setSize(a,b,false);insetCam.aspect=a/b;insetCam.updateProjectionMatrix();inset()}
}
function choose(i){selected=i;all('[data-u]').forEach(b=>b.classList.toggle('on',+b.dataset.u===i));$('arrayTitle').textContent='0'+(i+1)+' · 四探头阵列';inset()}
function play(flag){running=flag;$('toggle').textContent=flag?'Ⅱ':'▶';if(flag&&now>=result.duration)now=0}
function scrub(t){play(false);flight(t)}
function zoom(f){anim=null;range=clamp(range*f,.32,1350)}
$('toggle').onclick=()=>play(!running)
$('progress').max=result.duration;$('progress').oninput=e=>scrub(+e.target.value)
$('zoomin').onclick=()=>zoom(.75);$('zoomout').onclick=()=>zoom(1.32)
$('paths').onclick=()=>$('paths').classList.toggle('on',activePath=!activePath)
$('sweep').onclick=()=>{$('sweep').classList.toggle('on',scan=!scan);stage.classList.toggle('scanning',scan)}
$('clean').onclick=()=>document.body.classList.toggle('clean')
$('enlarge').onclick=()=>{restore();view('payload')}
all('[data-view]').forEach(b=>b.onclick=()=>{restore();view(b.dataset.view)})
all('[data-u]').forEach(b=>{b.hidden=+b.dataset.u>=vehicles.length;b.onclick=()=>{restore();choose(+b.dataset.u);view(mode==='payload'?'payload':'chase')}})
for(let id of ['world','rig']){
 const el=$(id);let drag
 el.oncontextmenu=e=>e.preventDefault()
 el.onpointerdown=e=>{drag=[e.clientX,e.clientY,e.button===2||e.shiftKey];el.setPointerCapture(e.pointerId);anim=null}
 el.onpointermove=e=>{
  if(!drag)return
  const x=e.clientX-drag[0],y=e.clientY-drag[1]
  if(id==='rig'){rigYaw+=x*.012;rigPitch=clamp(rigPitch+y*.011,-1.48,1.49);inset()}
  else if(drag[2]){
   let right=V(1,0,0).applyQuaternion(cam.quaternion),up=V(0,1,0).applyQuaternion(cam.quaternion)
   let k=range/el.clientHeight*.92;(tracking?offset:target).addScaledVector(right,-x*k).addScaledVector(up,y*k)
  }else{yaw+=x*.005;pitch=clamp(pitch+y*.004,-1.49,1.566)}
  drag=[e.clientX,e.clientY,drag[2]]
 }
 el.onpointercancel=el.onpointerup=()=>drag=null
}
$('world').onwheel=e=>{e.preventDefault();zoom(Math.exp(e.deltaY*.001))}
$('world').ondblclick=e=>{
 let rect=$('world').getBoundingClientRect(),ray=new T.Raycaster()
 ray.setFromCamera({x:2*(e.clientX-rect.left)/rect.width-1,y:1-2*(e.clientY-rect.top)/rect.height},cam)
 let hit=ray.intersectObject(model||land.pick||land.groundMesh,true)[0]
 if(!hit)return
 tracking=false;anim=null;target.copy(hit.point);range=Math.min(range*.5,45)
}
document.onkeydown=e=>{if(e.key==='Escape')document.body.classList.remove('clean');if(!model&&e.target===document.body&&e.code==='Space'){e.preventDefault();play(!running)}}
function dialog(title,html,film=false){play(false);$('modal').classList.toggle('video',film);$('modal').querySelector('h2').textContent=title;$('content').innerHTML=html;$('modal').showModal()}
$('close').onclick=()=>$('modal').close()
$('modal').onclose=()=>{$('content').replaceChildren();$('modal').classList.remove('photo');resize()}
$('film').onclick=()=>{
 const fleet=real&&params.get('film')==='fleet'
 const marks=fleet?[[0,'编队'],[8,'多磁源'],[16,'分区'],[24,'三机俯拍'],[28,'测绘'],[34,'共享'],[40,'互传'],[42,'中继'],[46,'同步'],[48,'融合'],[56,'全域磁图'],[63,'地下矿体']]:real?[[0,'飞行'],[8,'透视'],[16,'磁测'],[24,'梯度'],[28,'巡矿'],[33,'选段'],[36,'侧探'],[39,'建图'],[42,'复核'],[44,'锁定'],[48,'矿体'],[56,'定位回传']]:[[0,'山谷'],[8,'厂区'],[16,'扫描'],[20,'跟飞'],[28,'探头'],[32,'阵列'],[40,'双机'],[48,'回传']]
 const file=fleet?'media/AeromagneticProduct.mp4':real?'media/AeromagneticSurvey.mp4':'media/Valley.mp4'
 dialog(fleet?'航磁探测 · 多机协同':real?'航磁探测':'磁航 · 山谷航测','<video controls autoplay playsinline '+(fleet?'poster="media/WavefrontPoster.jpg" ':real?'poster="outcrop/summit.jpg" ':'')+(fleet?'':'src="'+file+'"')+'></video><div class="chapters">'+marks.map(([s,n])=>'<button data-sec="'+s+'">'+n+'</button>').join('')+(fleet?'<a href="/?scene=ggipp&film=ggipp">单机探测</a><a href="https://www.scottbuckley.com.au/library/katabasis-ii/" target="_blank" rel="noopener" title="Katabasis II by Scott Buckley · CC BY 4.0 · 剪辑混音">配乐 · Scott Buckley</a>':real?'<a href="/?scene=ggipp&film=fleet">多机协同</a><a href="/?scene=ggipp">GG-IPP 航迹</a><a href="media/Outcrop.mp4">山地原片版</a>':'')+'<a href="'+file+'" download>下载影片</a></div>',true)
 const video=document.querySelector('video')
 let pending=null
 if(fleet){
  const ctrl=new AbortController()
  let local
  const cleanup=()=>{ctrl.abort();if(local)URL.revokeObjectURL(local)}
  $('modal').addEventListener('close',cleanup,{once:true})
  fetch(file,{headers:{Range:'bytes=0-0'},signal:ctrl.signal}).then(async r=>{
   if(r.status===206)return file
   if(!r.ok)throw Error('movie unavailable')
   const blob=await r.blob()
   if(!ctrl.signal.aborted)local=URL.createObjectURL(blob)
   return local
  }).then(src=>{if(src&&video.isConnected)video.src=src}).catch(()=>{if(!ctrl.signal.aborted)video.src=file})
  video.addEventListener('loadedmetadata',()=>{if(pending!=null)video.currentTime=pending})
 }
 all('[data-sec]').forEach(el=>el.onclick=()=>{pending=+el.dataset.sec;if(video.readyState||!fleet)video.currentTime=pending;video.play().catch(()=>{})})
}
if(vehicles.length===1)document.querySelector('[data-view=team]').textContent='航迹'
$('fleet').querySelector('b').textContent=vehicles.length===2?'双机协同':'单机航测'
$('fleet').querySelector('.tiny').textContent=result.options.backend==='webots'?'WEBOTS':'运动学'
if(real){
 $('photos').onclick=comparePhotos(land,renderer,dialog,resize,c=>{
   restore();tracking=false;anim=null;range=270;cam.fov=c.fov
   const dir=c.getWorldDirection(V())
   target.copy(c.position).addScaledVector(dir,range)
   yaw=Math.atan2(-dir.x,dir.y);pitch=Math.asin(-dir.z)
   all('[data-view]').forEach(b=>b.classList.remove('on'));$('sceneName').hidden=false
   if(activePath)$('paths').click()
 })
 $('credit').onclick=()=>dialog('实景数据来源','<p>岩壁与碎石坡来自 2024 年 9 月 10 日瑞士阿尔卑斯山无人机摄影测量。三张原片用于同视角对照，网格使用研究团队的多视角重建成果。</p><p><a target="_blank" rel="noopener" href="https://doi.org/10.5281/zenodo.18313886">FATDOM-DB 2024-0008 ↗</a>　Alili Noah、Betlem、Mohn、Tugend，<a target="_blank" rel="noopener" href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>。坐标平移至局部米制空间并转为 GLB，保留原网格与纹理。</p><p>外围山地来自 © swisstopo 的 <a href="https://www.swisstopo.admin.ch/en/height-model-swissalti3d" target="_blank">swissALTI3D</a> 和 SWISSIMAGE，分辨率低于主岩壁，交界处做了显示避让。航线、地面站和地下磁源均为仿真设定。</p><a href="outcrop/Piz.glb" download>下载岩壁模型</a>　<a href="outcrop/region.json">查看外围图幅</a>　<a href="?scene=valley">旧版合成场景</a>')
}
$('info').onclick=()=>dialog((real?'山地试验 · ':'山谷试验 · ' )+result.id,'<p>任务回放。每架机的 P0 位于机体原点，P1、P2、P3 在三个机体正轴上，距原点各 0.50 米。机体位置与姿态取自飞行记录，读数为最近一次采样的磁异常，单位 nT（纳特斯拉）。每架机的四个读数使用一个通信包。</p><p>高度为机体相对裸地高度。远景适度放大载机，跟飞、阵列视图按米制比例显示。阵列图可拖动，主视口滚轮缩放，右键平移，双击地面定位。</p><p>'+(real?'同一测区的实测高程重采样为 1 米网格，飞行范围 192 × 192 米，避障使用局部最高表面。岩壁近景使用原始摄影测量三角面，网格碰撞无法表达岩檐下方空间。磁异常由模拟矿体和围岩参数计算，不能作为实际矿藏证据。':'测区中心 252 × 252 米采用 Wasatch 实测高程。房屋、林木与工厂为模拟物体，主要建筑及树冠以上表面包络参与净空和碰撞。远山、花草、蒸汽与扫描光效用于展示。厂区视角中可用 ◎ 查看扫描效果。')+'阵列是虚拟采样点，未对支架重量和动力学单独建模。</p><a href="atlas.html?'+(result.id==='exp_af79112026b1'?'view=solo':result.id==='exp_31b58159320a'?'view=ore':result.id==='exp_6ca1478fba7e'?'view=outcrop':result.id==='exp_a5e1e9325d5b'?'view=array':'exp='+encodeURIComponent(result.id))+'">查看本次实验的曲线和消息 →</a>')
if(ggReplay){
 $('fleet').querySelector('.tiny').textContent='GG-IPP'
 $('info').onclick=()=>dialog('航磁探测 · GG-IPP','<p>无人机根据机载探头的读数差异更新磁源位置判断，再选择有助于区分候选位置的航段。接近异常区后，飞行器侧向观测，换位复核后确认目标。</p><p>水平航迹、观测顺序和航段选择来自论文仿真记录。航迹旋转、平移后叠加在山地模型上，高度随展示地形调整。位置和读数只用于回放。</p>')
}
function restore(){
 if(model){scene.remove(model)
   model.traverse(obj=>{obj.geometry?.dispose();if(obj.material)for(const mat of [obj.material].flat()){for(const x of Object.values(mat))if(x?.isTexture)x.dispose();mat.dispose()}})
   stage.classList.remove('model');model=null;land.world.visible=true;scene.fog=explore;renderer.shadowMap.needsUpdate=true;$('array').hidden=$('fleet').hidden=false;$('sceneName').innerHTML=sceneTitle;resize()}
}
$('asset').onclick=()=>{
 dialog('查看三维场景模型','<p>可打开包含建筑立面、树木或厂房的自包含 GLB。模型按自身几何展示，不替换飞行任务中的碰撞数据。</p><label>本地 GLB<input type="file" id="modelFile" accept=".glb"></label><p id="error"></p>')
 $('modelFile').onchange=async e=>{
  try{
   let f=e.target.files[0];if(!f)return
   let {GLTFLoader}=await import('./vendor/GLTFLoader.js')
   let mgr=new T.LoadingManager();mgr.setURLModifier(url=>{if(!/^(blob:|data:)/.test(url))throw Error('请将外部资源打包进 GLB');return url})
   const obj=(await new GLTFLoader(mgr).parseAsync(await f.arrayBuffer(),'')).scene
   obj.rotation.x+=Math.PI/2
   let box=new T.Box3().setFromObject(obj),d=box.getSize(V()).length()
   if(!isFinite(d)||d<=0)throw Error('模型没有可见的几何体')
   restore();stage.classList.add('model');model=group(scene);obj.position.sub(box.getCenter(V()));model.add(obj);model.scale.setScalar(85/d)
   let light=new T.DirectionalLight(0xfff5e2,2.7);light.position.set(-1,-4,6);model.add(new T.HemisphereLight(0xffffff,0xb1bcbd,2),light)
   land.world.visible=false;explore=scene.fog;scene.fog=null;tracking=false;anim=null;cam.fov=48;target.set(0,0,0);range=105;pitch=.48;yaw=.61;all('[data-view]').forEach(b=>b.classList.remove('on'))
   $('array').hidden=$('fleet').hidden=true;renderer.shadowMap.needsUpdate=true;$('sceneName').hidden=false;$('sceneName').innerHTML='<small>GLB　 /　 模型浏览</small><h1></h1><div>仅展示 · 选择预设视角返回测区</div>';$('sceneName').querySelector('h1').textContent=f.name.slice(0,26)
   $('modal').close()
  }catch(err){$('error').textContent=err.message}
 }
}
let last=performance.now(),lastDraw=0
function animate(t){
 if(offline)return
 if($('modal').open||real&&!running&&!anim&&t-lastDraw<50){last=t;requestAnimationFrame(animate);return}
 lastDraw=t
 const dt=Math.min(.12,(t-last)/1000);last=t
 if(running){flight(now+dt*parseFloat($('speed').value));if(now>=result.duration)play(false)}
 render(t*.001);requestAnimationFrame(animate)
}
new ResizeObserver(resize).observe(stage)
$('chips').hidden=false;flight(now);view(ggReplay?'team':'valley',true);resize();choose(0);if(params.get('view'))view(params.get('view'),true);if(params.get('scan')==='1')$('sweep').click();$('status').textContent=''
window.world={look:(p,t,f=48)=>{tracking=false;anim=null;pointCamera(V(...p),V(...t),f);offline=true;render(0)},choose,view,scrub,play,vehicles,land,scene,cam,renderer,record}
requestAnimationFrame(animate)


if(real&&['ore','solo','ggipp','fleet'].includes(params.get('film')))$('film').click()
else if(real&&params.get('compare')==='1')$('photos').click()
// Off-screen renders share the interactive scene and recorded poses.
window.world.capture=({t,sec,eye,aim,fov,roll=0,sweep=false,paths=false,focus=false,halo=true,camUav=0,local=false})=>{
 offline=true;preview=paths;tracking=false;selected=camUav;flight(sec);scan=sweep;activePath=paths
 let u=vehicles[selected]
 const transform=p=>local?V(...p).applyQuaternion(u.g.quaternion).add(u.g.position):V(...p)
 pointCamera(transform(eye),transform(aim),fov);cam.rotateZ(roll)
 cam.updateMatrixWorld()
 fieldPlane.visible=sweep;scanGrid.visible=sweep
 render(t,halo)
 let proj=o=>{let v=o.getWorldPosition(V()).project(cam);return [(v.x+1)*.5,(1-v.y)*.5,v.z]}
 return {data:renderer.domElement.toDataURL('image/jpeg',.97).split(',')[1],points:u.nodes.map(proj),air:vehicles.map(o=>proj(o.g)),nt:u.packet.probes.map(q=>q.nt),sec:u.packet.t}
}
