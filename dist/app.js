import * as THREE from 'three';
import {TransformControls} from './vendor/TransformControls.js';
import {GLTFLoader} from './vendor/GLTFLoader.js';
globalThis.THREE=THREE;
const root=document.getElementById('aeromag-white-studio'),q=s=>root.querySelector(s),qa=s=>[...root.querySelectorAll(s)],clamp=(n,a,b)=>Math.max(a,Math.min(b,n)),clone=v=>JSON.parse(JSON.stringify(v));
async function api(path,value){const response=await fetch('/api/'+path,value===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});const result=await response.json();if(!response.ok)throw new Error(result.error||response.statusText);return result;}
const [boot,data]=await Promise.all([api('bootstrap'),fetch('display-data.json').then(r=>r.json())]);
// Only the imagery and old replay come from the static display file.
const initialTerrain=boot.default_terrain||boot.assets.find(a=>a.id==='asset_000000000001')?.preview;
if(initialTerrain){
 Object.assign(data,{x:initialTerrain.x,y:initialTerrain.y,z:initialTerrain.z,base:initialTerrain.base,contactView:initialTerrain});
 data.geologyVisual.base=initialTerrain.base;
 data.terrainInfo.relief=initialTerrain.relief;
}
const originalData=clone(data);
let draft={earth_field:clone(boot.config.earth_field),ore_bodies:clone(boot.config.ore_bodies).map(o=>{delete o.depth_below_ground_m;o.remanent_magnetization_enu_am||=[0,0,0];return o;}),geology:clone(boot.geology.layers),drone:clone(boot.config.drone),planner:'sgp_aipp',fc_sampling:'array',flight_backend:'webots',terrain_asset:null,vehicle_asset:null,vehicle:{dimensions_m:[.36,.30,.12],rotor_span_m:.6,color:'#c3c6c7'}};
const baselineDraft=clone(draft);
try{const saved=JSON.parse(localStorage.getItem('aeromag-editor-v6'));if(saved?.draft&&saved?.version===6){draft=saved.draft;q('#project-name').value=saved.name||'未命名场景';}}catch{}
const state={page:'scene',index:0,sensor:0,height:90,source:'reference',yaw:-1,tilt:.52,distance:null,pan:[0,0,0],camera:'iso',layers:{ores:true,geology:true,imagery:true,vegetation:false,rocks:false,contours:false,plane:false,trail:false,probes:true,bounds:true},playing:false,droneScale:16,droneColor:draft.vehicle?.color||'#c3c6c7',detail:'detailed',live:null};
try{const view=JSON.parse(localStorage.getItem('aeromag-view-v6'));if(typeof view?.showOres==='boolean')state.layers.ores=view.showOres;}catch{}
const canvas=q('.aw-terrain'),stage=q('.aw-stage');
let tool='terrain',selected=0,oreMeshes=[],oreGroup,transform,selectionBox,transforming=false,dirty=true,runId=null,pollTimer=null,locked=false,pendingTerrain=null,preview3d=null;
const undoStack=[],redoStack=[];let vehicleScale=new THREE.Vector3(1,1,1);
let fieldPreview=null;
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function toast(message){q('#toast').textContent=message;q('#toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>q('#toast').hidden=true,4200);}
function persist(){dirty=true;q('#dirty-state').textContent='未保存';localStorage.setItem('aeromag-editor-v6',JSON.stringify({version:6,name:q('#project-name').value,draft}));}
function checkpoint(){undoStack.push(JSON.stringify(draft));if(undoStack.length>60)undoStack.shift();redoStack.length=0;}
function getPath(path){return path.split('.').reduce((o,k)=>o?.[k],draft);}
function setPath(path,value){const keys=path.split('.');let target=draft;for(let i=0;i<keys.length-1;i++){if(target[keys[i]]==null)target[keys[i]]=/^\d+$/.test(keys[i+1])?[]:{};target=target[keys[i]];}target[keys.at(-1)]=value;}
function numeric(label,path,options=''){return `<label>${label}<input type="number" step="any" data-path="${path}" value="${getPath(path)??0}" ${options}></label>`;}
function vectorFields(label,path){const axes=path.endsWith('dimensions_m')?['长 L','宽 W','高 H']:path.endsWith('euler_deg')?['Rx','Ry','Rz']:['E / X','N / Y','U / Z'];return `<label class="wide">${label}<span class="vector">${axes.map((a,i)=>`<span><small>${a}</small><input type="number" step="any" aria-label="${label} ${a}" data-path="${path}.${i}" value="${getPath(path)?.[i]??0}"></span>`).join('')}</span></label>`;}
function applyVehicleScale(group,multiplier=1){group.scale.copy(vehicleScale).multiplyScalar(multiplier);if(group.userData.sensors)group.userData.sensors.scale.set(1/vehicleScale.x,1/vehicleScale.y,1/vehicleScale.z);}

// Rendering owns no simulation clock, planner, measurements, or physics state.
let renderer,scene,camera,drone,previewRenderer,previewScene,previewCamera,previewDrone;
let terrainMesh,cutawayTop,geologyVolume,vegetation,rocks,plane,contourLines,bounds,bodyMaterial,propellers=[],previewProps=[];
let terrainPhoto, photoStatus='loading',contactMesh;
function collisionInfo(){
 const v=data.contactView;
 return v?.collision_grid ? {available:true,label:v.collision_shape.join(' × ')+' 点 · 上移 '+v.collision_offset.toFixed(3)+' 米'} :
  {available:false,label:'旧记录缺少网格信息'};
}
function terrainColors(g){
 const pos=g.getAttribute('position'),colors=[];
 g.computeBoundingBox();
 const min=g.userData.minZ??g.boundingBox.min.z,range=Math.max((g.userData.maxZ??g.boundingBox.max.z)-min,0.001);
 const low=new THREE.Color(0x173c36),mid=new THREE.Color(0x648458),rock=new THREE.Color(0xac895b),peak=new THREE.Color(0xe6e4db),c=new THREE.Color();
 for(let i=0;i<pos.count;i++){
  const t=clamp((pos.getZ(i)-min)/range,0,1);
  if(t<.45)c.lerpColors(low,mid,t/.45);
  else if(t<.78)c.lerpColors(mid,rock,(t-.45)/.33);
  else c.lerpColors(rock,peak,(t-.78)/.22);
  colors.push(c.r,c.g,c.b);
 }
 g.setAttribute('color',new THREE.Float32BufferAttribute(colors,3));
}
const clipToExperiment=()=>[new THREE.Plane(new THREE.Vector3(1,0,0),-data.x[0]),new THREE.Plane(new THREE.Vector3(-1,0,0),data.x.at(-1)),new THREE.Plane(new THREE.Vector3(0,1,0),-data.y[0]),new THREE.Plane(new THREE.Vector3(0,-1,0),data.y.at(-1))];
const sampledPosition=()=>state.live?.position||draft.drone.initial_position_enu_m;
function headingAt(index){
 const a=data.probes[0][Math.max(0,index-2)],b=data.probes[0][Math.min(data.probes[0].length-1,index+2)];
 return Math.hypot(b[1]-a[1],b[2]-a[2])>.02?Math.atan2(b[2]-a[2],b[1]-a[1]):0;
}
function heightAt(x,y,central=false){
 const a=central?data.x:data.environment.axis,z=central?data.z:data.environment.z;
 const b=central?data.y:a;
 const find=(axis,v)=>{let lo=0,hi=axis.length-1;while(hi-lo>1){const m=(lo+hi)>>1;if(axis[m]<=v)lo=m;else hi=m;}return[lo,clamp((v-axis[lo])/(axis[hi]-axis[lo]),0,1)];};
 const [i,u]=find(a,x),[j,v]=find(b,y);
 return (z[j][i]*(1-u)+z[j][i+1]*u)*(1-v)+(z[j+1][i]*(1-u)+z[j+1][i+1]*u)*v;
}
const groundAt=(x,y)=>heightAt(x,y,!data.environment||(x>=data.x[0]&&x<=data.x.at(-1)&&y>=data.y[0]&&y<=data.y.at(-1)));
function makeDrone(){
 const group=new THREE.Group(),detail=new THREE.Group(),sensorGroup=new THREE.Group(),rotors=[];
 const dark=new THREE.MeshStandardMaterial({color:0x22292c,roughness:.48,metalness:.45});
 const metal=new THREE.MeshStandardMaterial({color:0x6e777b,roughness:.28,metalness:.72});
 const lens=new THREE.MeshStandardMaterial({color:0x132e3e,roughness:.12,metalness:.9});
 const add=(geometry,material,p=[0,0,0],parent=group)=>{const m=new THREE.Mesh(geometry,material);m.position.set(...p);m.castShadow=true;m.receiveShadow=true;parent.add(m);return m;};
 const box=(size,material,p,parent)=>add(new THREE.BoxGeometry(...size),material,p,parent);
 const rod=(a,b,r,material,parent=group)=>{const av=new THREE.Vector3(...a),bv=new THREE.Vector3(...b),m=add(new THREE.CylinderGeometry(r,r,av.distanceTo(bv),8),material,[0,0,0],parent);m.position.copy(av).add(bv).multiplyScalar(.5);m.quaternion.setFromUnitVectors(new THREE.Vector3(0,1,0),bv.sub(av).normalize());return m;};
 // Original beveled fuselage. +X is the nose, +Z is up; dimensions are visual only.
 const shape=new THREE.Shape();[[-.17,-.065],[.13,-.055],[.175,-.034],[.185,.034],[.13,.055],[-.17,.065],[-.19,.04],[-.19,-.04]].forEach(([x,y],i)=>i?shape.lineTo(x,y):shape.moveTo(x,y));shape.closePath();
 const fuselage=new THREE.ExtrudeGeometry(shape,{depth:.045,bevelEnabled:true,bevelThickness:.012,bevelSize:.012,bevelSegments:3,steps:1});
 add(fuselage,bodyMaterial,[0,0,-.01]);
 box([.18,.075,.018],dark,[-.035,0,.052],detail);
 box([.12,.012,.004],metal,[-.04,0,.064],detail);
 for(const side of [-1,1]){
  box([.06,.008,.026],dark,[-.07,side*.066,.006],detail);
  for(let k=0;k<5;k++)box([.003,.003,.021],metal,[-.088+k*.009,side*.071,.008],detail);
 }
 for(const [x,y]of [[.17,.145],[.17,-.145],[-.17,.145],[-.17,-.145]]){
  rod([x>0?.1:-.13,y*.23,.008],[x,y,.012],.014,bodyMaterial);
  rod([x>0?.1:-.13,y*.23,-.002],[x,y,.002],.007,dark,detail);
  const motor=add(new THREE.CylinderGeometry(.022,.022,.032,16),dark,[x,y,.024]);motor.rotation.x=Math.PI/2;
  const ring=add(new THREE.CylinderGeometry(.023,.023,.006,16),metal,[x,y,.043],detail);ring.rotation.x=Math.PI/2;
  const r=new THREE.Group();r.position.set(x,y,.055);group.add(r);rotors.push(r);
  for(const sign of [-1,1]){
   const blade=box([.115,.018,.003],dark,[sign*.05,sign*.004,0],r);blade.rotation.z=.12;
   box([.018,.019,.0034],bodyMaterial,[sign*.099,sign*.009,.001],r).rotation.z=.12;
  }
  add(new THREE.SphereGeometry(.009,10,6),metal,[x,y,.061],detail);
  const foot=[x*.83,y*.94,-.075];rod([x,y,.0],foot,.008,dark,detail);rod([foot[0]-.018,foot[1],foot[2]],[foot[0]+.018,foot[1],foot[2]],.006,dark,detail);
  const led=new THREE.MeshStandardMaterial({color:x>0?0xdb5d38:0x6b9b71,emissive:x>0?0x8c2510:0x254932,emissiveIntensity:.7});
  box([.015,.018,.007],led,[x,y,-.005],detail);
 }
 group.add(detail);
 rod([.12,0,-.015],[.145,0,-.052],.009,metal,detail);
 box([.045,.06,.04],dark,[.162,0,-.052],detail);
 const glass=add(new THREE.CylinderGeometry(.019,.019,.008,20),lens,[.19,0,-.05],detail);glass.rotation.z=Math.PI/2;
 const rim=add(new THREE.TorusGeometry(.02,.003,6,20),metal,[.196,0,-.05],detail);rim.rotation.y=Math.PI/2;
 for(const y of [-.035,.035]){const eye=add(new THREE.SphereGeometry(.009,10,6),lens,[.18,y,.014],detail);eye.scale.x=.35;}
 // Probe offsets are the historical body-frame offsets. Lines show a mounting relationship, not a validated physical boom.
 const probeMaterial=new THREE.MeshStandardMaterial({color:0xdc8849,roughness:.55,metalness:.15});
 data.droneDefaults.probe_offsets_body_m.forEach((p,i)=>{
  const q=p; // Body-frame offsets retained; connecting rods are illustrative only.
  if(i)rod([0,0,-.022],q,.0035,metal,sensorGroup);
  const s=add(new THREE.SphereGeometry(.009,10,7),probeMaterial,q,sensorGroup);s.userData.probe=i;
 });group.add(sensorGroup);
 group.userData={detail,sensors:sensorGroup,rotors};return group;
}
function surfaceGeometry(xAxis,yAxis,elevation,shadeLimits=null){
 const p=[],uv=[],indices=[],nx=xAxis.length,ny=yAxis.length;
 for(let j=0;j<ny;j++)for(let i=0;i<nx;i++){
  const x=xAxis[i],y=yAxis[j];p.push(x,y,elevation(x,y,i,j));uv.push((x+650)/1300,(y+650)/1300);
 }
 for(let j=0;j<ny-1;j++)for(let i=0;i<nx-1;i++){const a=j*nx+i;indices.push(a,a+1,a+nx+1,a,a+nx+1,a+nx);}
 const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(p,3));geometry.setAttribute('uv',new THREE.Float32BufferAttribute(uv,2));geometry.setIndex(indices);geometry.computeVertexNormals();if(shadeLimits)Object.assign(geometry.userData,shadeLimits);terrainColors(geometry);
 return geometry;
}
// Slice the same triangles used for the top of the actual survey area.
function contoursFor(g){
 const points=[],p=g.attributes.position,index=g.index.array;
 const dz=Math.max(1,Math.ceil((g.boundingBox.max.z-g.boundingBox.min.z)/16));
 for(let i=0;i<index.length;i+=3){
  const ids=[index[i],index[i+1],index[i+2]];
  const z=ids.map(k=>p.getZ(k)),high=Math.max(...z);
  for(let h=Math.ceil(Math.min(...z)/dz)*dz;h<high;h+=dz){
   for(let k=0;k<3;k++){
    const l=(k+1)%3;
    if((z[k]>h)===(z[l]>h))continue;
    const t=(h-z[k])/(z[l]-z[k]),a=ids[k],b=ids[l];
    points.push([p.getX(a)*(1-t)+p.getX(b)*t,p.getY(a)*(1-t)+p.getY(b)*t,h]);
   }
  }
 }
 data.contourStep=dz;
 return points;
}
function makeTerrain(){
 if(contactMesh){scene.remove(contactMesh);contactMesh.geometry.dispose();contactMesh.material.dispose();contactMesh=null;}
 const cg=data.contactView?.collision_grid;
 if(cg){
  const g=surfaceGeometry(cg.x,cg.y,(_x,_y,i,j)=>cg.z[j][i]);
  contactMesh=new THREE.Mesh(g,new THREE.MeshBasicMaterial({color:0x08747c,wireframe:true,transparent:true,opacity:0.62,depthWrite:false}));
  contactMesh.visible=false;scene.add(contactMesh);
 }
 const centralGeometry=surfaceGeometry(data.x,data.y,(_x,_y,i,j)=>data.z[j][i]);
 data.contours=contoursFor(centralGeometry);
 const surround=axis=>[...data.environment.axis.filter(v=>v<axis[0]||v>axis.at(-1)),...axis].sort((a,b)=>a-b);
 const geometry=data.environment?surfaceGeometry(surround(data.x),surround(data.y),groundAt,{minZ:centralGeometry.boundingBox.min.z,maxZ:centralGeometry.boundingBox.max.z}):centralGeometry;
 const material=new THREE.MeshStandardMaterial({color:0xc7c6b7,roughness:1,side:THREE.DoubleSide});
 terrainMesh=new THREE.Mesh(geometry,material);terrainMesh.receiveShadow=true;scene.add(terrainMesh);
 cutawayTop=new THREE.Mesh(centralGeometry,material);cutawayTop.receiveShadow=true;scene.add(cutawayTop);makeGeologyVolume(centralGeometry);
}
function loadTerrainPhoto(){
 const image=new Image();
 image.onload=()=>{
  terrainPhoto=new THREE.Texture(image);terrainPhoto.colorSpace=THREE.SRGBColorSpace;
  terrainPhoto.anisotropy=Math.min(8,renderer.capabilities.getMaxAnisotropy());terrainPhoto.needsUpdate=true;
  photoStatus='ready';renderTerrain();
  if(preview3d&&q('#terrain-dialog').open)updateTerrainPreview();
 };
 image.onerror=()=>{photoStatus='unavailable';renderTerrain();};
 image.src=originalData.imagery;
}
function setSurfacePhoto(material, photo){
 const texture=photo&&terrainPhoto?terrainPhoto:null;
 if(material.map===texture&&material.vertexColors===!texture)return;
 material.map=texture;material.vertexColors=!texture;material.color.set(0xffffff);material.needsUpdate=true;
}
function makeGeologyVolume(topGeometry){
 geologyVolume=new THREE.Group();scene.add(geologyVolume);
 const nx=data.x.length,ny=data.y.length,base=data.geologyVisual.base;
 const edges=[data.x.map((x,i)=>[x,data.y[0],data.z[0][i]]),data.y.map((y,j)=>[data.x[nx-1],y,data.z[j][nx-1]]),data.x.map((x,i)=>[x,data.y[ny-1],data.z[ny-1][i]]).reverse(),data.y.map((y,j)=>[data.x[0],y,data.z[j][0]]).reverse()];
 const textureCanvas=document.createElement('canvas');textureCanvas.width=256;textureCanvas.height=128;const ctx=textureCanvas.getContext('2d'),image=ctx.createImageData(256,128);
 for(let y=0;y<128;y++)for(let x=0;x<256;x++){const k=(y*256+x)*4,v=225+Math.sin(y*.7+Math.sin(x*.03))*7+Math.sin(x*3.13+y*4.91)*9;image.data.set([v,v,v,255],k);}ctx.putImageData(image,0,0);const texture=new THREE.CanvasTexture(textureCanvas);texture.colorSpace=THREE.SRGBColorSpace;texture.wrapS=texture.wrapT=THREE.RepeatWrapping;
 data.geologyVisual.layers.forEach((layer,k)=>{
  const points=[],uv=[];
  for(const edge of edges)for(let i=0;i<edge.length-1;i++){
   const a=edge[i],b=edge[i+1],at=a[2]-layer.top,bt=b[2]-layer.top,ab=k===2?base:a[2]-layer.bottom,bb=k===2?base:b[2]-layer.bottom;
   const quad=[[a[0],a[1],at],[b[0],b[1],bt],[b[0],b[1],bb],[a[0],a[1],ab]];
   for(const j of [0,1,2,0,2,3]){const p=quad[j];points.push(...p);uv.push((i+(j===1||j===2?1:0))/12,(j<2?0:1));}
  }
  const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(points,3));geometry.setAttribute('uv',new THREE.Float32BufferAttribute(uv,2));geometry.computeVertexNormals();
  const mesh=new THREE.Mesh(geometry,new THREE.MeshStandardMaterial({color:layer.color,map:texture,roughness:1,side:THREE.DoubleSide}));mesh.userData.layer=layer.name;mesh.receiveShadow=true;geologyVolume.add(mesh);
 });
 const bottomPoints=[],bottomIndices=[];
 for(const y of data.y)for(const x of data.x)bottomPoints.push(x,y,base);
 for(let j=0;j<ny-1;j++)for(let i=0;i<nx-1;i++){const a=j*nx+i;bottomIndices.push(a,a+nx+1,a+1,a,a+nx,a+nx+1);}
 const geometry=new THREE.BufferGeometry();geometry.setAttribute('position',new THREE.Float32BufferAttribute(bottomPoints,3));geometry.setIndex(bottomIndices);geometry.computeVertexNormals();
 const bottom=new THREE.Mesh(geometry,new THREE.MeshStandardMaterial({color:data.geologyVisual.layers[2].color,roughness:1,side:THREE.DoubleSide}));bottom.userData.closedBase=true;geologyVolume.add(bottom);
 // Verify welded triangle edges of the rendered top, sidewalls and subdivided bottom.
 const edgeCounts=new Map();
 for(const g of [topGeometry,...geologyVolume.children.map(m=>m.geometry)]){const p=g.attributes.position,a=g.index?.array,n=a?.length||p.count;const key=i=>[p.getX(i),p.getY(i),p.getZ(i)].map(v=>v.toFixed(4)).join(',');for(let i=0;i<n;i+=3){const tri=[0,1,2].map(k=>key(a?a[i+k]:i+k));for(let k=0;k<3;k++){const pair=[tri[k],tri[(k+1)%3]].sort().join('|');edgeCounts.set(pair,(edgeCounts.get(pair)||0)+1);}}}
 root.dataset.volumeBoundaryEdges=[...edgeCounts.values()].filter(n=>n===1).length;root.dataset.volumeNonmanifoldEdges=[...edgeCounts.values()].filter(n=>n!==2).length;root.dataset.geologyLayers=data.geologyVisual.layers.length;root.dataset.closedBase='true';
}
function fitScene(cameraMode='iso'){
 state.camera=cameraMode;state.pan=[0,0,0];
 const minZ=Math.min(...data.z.flat(),state.layers.geology?data.geologyVisual.base:Infinity),maxZ=Math.max(...data.z.flat(),sampledPosition()[2]);
 const radius=state.layers.geology||!data.environment?Math.hypot((data.x.at(-1)-data.x[0])/2,(data.y.at(-1)-data.y[0])/2,(maxZ-minZ)/2):Math.hypot(650,650,170);
 state.distance=fitDistance(radius)*(state.layers.geology&&stage.clientWidth>stage.clientHeight*1.3 ? .87 : 1);
 if(cameraMode==='iso'){state.yaw=-1;state.tilt=.52;}
}
function fitDistance(radius){
 const aspect=(stage.clientWidth||600)/(stage.clientHeight||520),vfov=43*Math.PI/180,hfov=2*Math.atan(Math.tan(vfov/2)*aspect);
 return radius/Math.sin(Math.min(vfov,hfov)/2)*1.12;
}
function fitSurface(){
 // Fit every DEM vertex for the actual aspect ratio and oblique view.
 const g=cutawayTop.geometry,pos=g.attributes.position;
 const center=g.boundingBox.getCenter(new THREE.Vector3());
 const delta=center.clone().sub(sceneAnchor());
 state.pan=delta.toArray();
 const dir=new THREE.Vector3(Math.cos(state.yaw)*Math.cos(state.tilt),Math.sin(state.yaw)*Math.cos(state.tilt),Math.sin(state.tilt));
 const right=new THREE.Vector3(0,0,1).cross(dir).normalize(),up=dir.clone().cross(right);
 const half=Math.tan(43*Math.PI/360),aspect=(stage.clientWidth||600)/(stage.clientHeight||520);
 const v=new THREE.Vector3();
 let distance=2;
 for(let i=0;i<pos.count;i++){
  v.fromBufferAttribute(pos,i).sub(center);
  distance=Math.max(distance,v.dot(dir)+Math.max(Math.abs(v.dot(right))/aspect,Math.abs(v.dot(up)))*1.12/half);
 }
 state.distance=distance;
}
function sceneAnchor(){
 const low=Math.min(...data.z.flat(),data.geologyVisual.base),high=Math.max(...data.z.flat(),...data.probes[0].map(r=>r[3]));
 return new THREE.Vector3((data.x[0]+data.x.at(-1))/2,(data.y[0]+data.y.at(-1))/2,state.layers.geology?(low+high)/2:data.environment?25:(Math.min(...data.z.flat())+Math.max(...data.z.flat()))/2);
}
const flightRoute=()=>state.live?.recordedRoute||state.live?.trajectory||[];
function fitFlightTrail(){
 const route=flightRoute();
 if(!route.length)return;
 const bounds=new THREE.Box3(),point=new THREE.Vector3();
 for(const p of route)bounds.expandByPoint(point.fromArray(p));
 const center=bounds.getCenter(point),size=bounds.getSize(new THREE.Vector3());
 state.pan=center.sub(sceneAnchor()).toArray();
 state.camera='top';
 state.distance=fitDistance(Math.max(6,Math.hypot(size.x,size.y)/2))+size.z/2;
 q('#show-trail').checked=state.layers.trail=true;
 renderTerrain();
}
function drawFlightTrail(w,h,project){
 const overlay=q('.aw-flight-trail'),route=flightRoute();
 const replay=state.live?.recordedRoute;
 overlay.hidden=!state.layers.trail||!route.length;
 q('[data-action=fit-trail]').disabled=!route.length;
 q('#trail-description').textContent=!route.length?'等待飞行记录':replay?
  '浅蓝：完整回放路线 · 深蓝：已回放':state.live?.fc_ipp?'蓝：实飞 · 绿：锁定航段 · 橙：已核验候选 · 灰：计划后缀':state.live?.trajectoryTail?'蓝线：最近的实际航迹':'蓝线：实际航迹';
 if(overlay.hidden)return;
 const ratio=Math.min(devicePixelRatio||1,2),width=Math.round(w*ratio),height=Math.round(h*ratio);
 if(overlay.width!==width||overlay.height!==height){overlay.width=width;overlay.height=height;}
 const ctx=overlay.getContext('2d');
 ctx.setTransform(width/w,0,0,height/h,0,0);
 ctx.clearRect(0,0,w,h);
 ctx.lineJoin='round';ctx.lineCap='round';
 const stroke=(points,color)=>{
  ctx.beginPath();
  let connected=false;
  for(const p of points){
   const screen=project(p);
   if(!screen){connected=false;continue;}
   if(connected)ctx.lineTo(...screen);else ctx.moveTo(...screen);
   connected=true;
  }
  ctx.lineWidth=7;ctx.strokeStyle='rgba(255,255,255,.92)';ctx.stroke();
  ctx.lineWidth=3.5;ctx.strokeStyle=color;ctx.stroke();
 };
 if(replay)stroke(replay,'#82b7ed');
 const fc=state.live.fc_ipp;
 if(fc){stroke(fc.future,'#708087');stroke(fc.candidate,'#df7b36');stroke(fc.active_leg,'#238269');}
 stroke(state.live.trajectory,'#0066e0');
 const marker=state.live.position&&project(state.live.position);
 if(marker){
  ctx.beginPath();ctx.arc(marker[0],marker[1],4.5,0,Math.PI*2);
  ctx.fillStyle='#0066e0';ctx.fill();ctx.strokeStyle='white';ctx.lineWidth=2;ctx.stroke();
 }
}
function zoomScene(factor){state.distance=clamp((state.distance||650)*factor,2,20000);renderTerrain();}
function makeDressing(){
 let seed=20261106;const rand=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296;};
 const matrix=new THREE.Matrix4(),q=new THREE.Quaternion(),s=new THREE.Vector3(),p=new THREE.Vector3(),c=new THREE.Color();
 vegetation=new THREE.Group();rocks=new THREE.Group();scene.add(vegetation,rocks);
 if(!data.environment){root.dataset.treeCount='0';root.dataset.rockCount='0';return;}
 // Needle clusters and branch silhouettes, independently instanced. Placement is illustrative.
 const treeCount=350,trunks=new THREE.InstancedMesh(new THREE.CylinderGeometry(.16,.29,1,7),new THREE.MeshStandardMaterial({color:0x62513f,roughness:1}),treeCount);
 const clusters=36;
 const foliage=new THREE.InstancedMesh(new THREE.IcosahedronGeometry(1,1),new THREE.MeshStandardMaterial({color:0x52654a,roughness:1}),treeCount*clusters);
 trunks.castShadow=true;foliage.castShadow=true;trunks.receiveShadow=true;foliage.receiveShadow=true;
 const vertical=new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1,0,0),Math.PI/2);
 for(let i=0;i<treeCount;i++){
  let x=70+rand()*450,y=(rand()-.5)*900;
  // Sparse near the experiment; leave the sampling positions visually legible.
  if(Math.abs(x)<105&&Math.abs(y)<105){x+=x<0?-160:160;}
  const z=groundAt(x,y),h=5+rand()*8,r=1.5+rand()*2.5;
  matrix.compose(p.set(x,y,z+h*.38),vertical,s.set(1,h*.76,1));trunks.setMatrixAt(i,matrix);
  for(let k=0;k<clusters;k++){
   const az=k*2.4+rand(),u=rand(),spread=r*Math.sqrt(1-(u*2-1)**2)*(0.65+rand()*.35);
   p.set(x+Math.cos(az)*spread,y+Math.sin(az)*spread,z+h*(.35+.55*u));q.setFromAxisAngle(new THREE.Vector3(0,0,1),az);
   s.set(r*.4,r*.36,h*.11);matrix.compose(p,q,s);foliage.setMatrixAt(i*clusters+k,matrix);
   c.setHSL(.23+rand()*.045,.13+rand()*.12,.20+rand()*.09);foliage.setColorAt(i*clusters+k,c);
  }
 }
 vegetation.add(trunks,foliage);
 const bushCount=480,bushes=new THREE.InstancedMesh(new THREE.IcosahedronGeometry(1,1),new THREE.MeshStandardMaterial({color:0x7c7d58,roughness:1,flatShading:true}),bushCount);
 for(let i=0;i<bushCount;i++){const x=25+rand()*500,y=(rand()-.5)*850,r=.4+rand()*1.1;matrix.compose(p.set(x,y,groundAt(x,y)+r*.25),q.setFromAxisAngle(new THREE.Vector3(0,0,1),rand()*6.28),s.set(r,r*.8,r*.6));bushes.setMatrixAt(i,matrix);c.setHSL(.19+rand()*.08,.12+rand()*.15,.26+rand()*.12);bushes.setColorAt(i,c);}bushes.castShadow=true;vegetation.add(bushes);
 // A deterministic rough limestone material, not a modification to DEM height or collision geometry.
 const textureCanvas=document.createElement('canvas');textureCanvas.width=textureCanvas.height=256;const ctx=textureCanvas.getContext('2d'),img=ctx.createImageData(256,256);
 for(let y=0;y<256;y++)for(let x=0;x<256;x++){const noise=rand()*22,fracture=Math.sin(x*.13+Math.sin(y*.09)*2)*Math.sin(y*.08+x*.02),v=135+noise+fracture*24,k=(y*256+x)*4;img.data.set([v+12,v+9,v,255],k);}ctx.putImageData(img,0,0);
 const texture=new THREE.CanvasTexture(textureCanvas);texture.colorSpace=THREE.SRGBColorSpace;texture.wrapS=texture.wrapT=THREE.RepeatWrapping;
 const rockGeometry=new THREE.IcosahedronGeometry(1,2),positions=rockGeometry.attributes.position;
 for(let i=0;i<positions.count;i++){const f=.87+rand()*.24;positions.setXYZ(i,positions.getX(i)*f,positions.getY(i)*f,positions.getZ(i)*f);}rockGeometry.computeVertexNormals();
 const rockCount=170,stones=new THREE.InstancedMesh(rockGeometry,new THREE.MeshStandardMaterial({map:texture,bumpMap:texture,bumpScale:.15,roughness:1,flatShading:true}),rockCount);
 for(let i=0;i<rockCount;i++){const x=35+rand()*500,y=(rand()-.5)*690,r=.6+rand()*3.7;
  matrix.compose(p.set(x,y,groundAt(x,y)+r*.2),q.setFromEuler(new THREE.Euler(rand(),rand(),rand()*6)),s.set(r*1.4,r,r*.8));stones.setMatrixAt(i,matrix);c.setScalar(.78+rand()*.25);stones.setColorAt(i,c);}
 stones.castShadow=true;stones.receiveShadow=true;rocks.add(stones);
 root.dataset.treeCount=treeCount;root.dataset.rockCount=rockCount;
}
function createRenderer(){
 try{
 if(!globalThis.THREE)throw new Error('Three.js unavailable');
 THREE.Object3D.DEFAULT_UP.set(0,0,1);
 renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:false,preserveDrawingBuffer:true});renderer.localClippingEnabled=true;renderer.setPixelRatio(Math.min(devicePixelRatio||1,2));renderer.shadowMap.enabled=true;renderer.shadowMap.type=THREE.PCFSoftShadowMap;renderer.outputColorSpace=THREE.SRGBColorSpace;renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1.12;
 scene=new THREE.Scene();scene.background=new THREE.Color(0xdce5e8);scene.fog=new THREE.Fog(0xdce5e8,470,1350);camera=new THREE.PerspectiveCamera(43,1,.25,4000);
 scene.add(new THREE.HemisphereLight(0xf0f7ff,0x70674e,2.0));
 const sun=new THREE.DirectionalLight(0xfff1d9,3.0);sun.position.set(-170,-240,450);sun.castShadow=true;sun.shadow.mapSize.set(2048,2048);Object.assign(sun.shadow.camera,{left:-350,right:350,top:350,bottom:-350,near:1,far:1100});sun.shadow.bias=-.0003;sun.shadow.normalBias=.12;scene.add(sun);
 bodyMaterial=new THREE.MeshStandardMaterial({color:state.droneColor,roughness:.4,metalness:.28});
 makeTerrain();makeDressing();loadTerrainPhoto();drone=makeDrone();propellers=drone.userData.rotors;scene.add(drone);
 const cg=new THREE.BufferGeometry();cg.setAttribute('position',new THREE.Float32BufferAttribute(data.contours.flatMap(p=>[p[0],p[1],p[2]+.25]),3));contourLines=new THREE.LineSegments(cg,new THREE.LineBasicMaterial({color:0xf2ead8,transparent:true,opacity:.45}));scene.add(contourLines);
 const boundary=[];for(let side=0;side<4;side++)for(let i=0;i<64;i++){const a=-126+i*4,b=Math.min(126,a+4),p=side===0?[a,-126]:side===1?[126,a]:side===2?[a,126]:[-126,a],q=side===0?[b,-126]:side===1?[126,b]:side===2?[b,126]:[-126,b];boundary.push(p[0],p[1],groundAt(...p)+.6,q[0],q[1],groundAt(...q)+.6);}
 bounds=new THREE.LineSegments(new THREE.BufferGeometry().setAttribute('position',new THREE.Float32BufferAttribute(boundary,3)),new THREE.LineBasicMaterial({color:0xe3e5d6,transparent:true,opacity:.6}));scene.add(bounds);
 plane=new THREE.Mesh(new THREE.PlaneGeometry(250,250),new THREE.MeshBasicMaterial({color:0x88bad6,transparent:true,opacity:.12,side:THREE.DoubleSide,depthWrite:false}));plane.position.set(-1,-1,state.height);scene.add(plane);
 const edges=new THREE.LineSegments(new THREE.EdgesGeometry(plane.geometry),new THREE.LineBasicMaterial({color:0x8dbad1,transparent:true,opacity:.6}));plane.add(edges);
 const pc=root.querySelector('.aw-drone-preview');previewRenderer=new THREE.WebGLRenderer({canvas:pc,antialias:true,alpha:true,preserveDrawingBuffer:true});previewRenderer.setPixelRatio(Math.min(devicePixelRatio||1,2));previewRenderer.outputColorSpace=THREE.SRGBColorSpace;previewRenderer.toneMapping=THREE.ACESFilmicToneMapping;
 previewScene=new THREE.Scene();previewScene.add(new THREE.HemisphereLight(0xffffff,0x9d9b94,2.3));const light=new THREE.DirectionalLight(0xffffff,3);light.position.set(1,-2,4);previewScene.add(light);previewCamera=new THREE.PerspectiveCamera(33,1,.01,10);previewCamera.position.set(1.2,-1.4,.95);previewCamera.lookAt(.09,.09,.13);previewDrone=makeDrone();previewProps=previewDrone.userData.rotors;previewScene.add(previewDrone);
 root.dataset.render='webgl';root.dataset.poseSource='sampled-path-heading';
 }catch(error){
  root.dataset.render='fallback';root.dataset.renderError=String(error.message);canvas.hidden=true;root.querySelector('.aw-fallback').removeAttribute('hidden');root.querySelector('.aw-drone-preview').hidden=true;
 }
}

function updateDrone(group){
 group.userData.detail.visible=state.detail==='detailed';group.userData.sensors.visible=state.layers.probes;
 group.userData.rotors.forEach((r,i)=>r.rotation.z=(i%2?1:-1)*data.probes[0][state.index][0]*17);
}
function renderTerrain(){
 if(bodyMaterial)bodyMaterial.color.set(state.droneColor);
 root.querySelector('[data-val=drone-scale]').textContent=state.droneScale+'×';
 if(state.page!=='scene'){renderDronePreview();return;}
 const w=stage.clientWidth,h=stage.clientHeight;if(!w||!h)return;
 const position=sampledPosition();
 const showPhoto=Boolean(data.imagery&&state.layers.imagery);
 const photoLabel=showPhoto?{ready:'NAIP 正射影像',loading:'正射影像加载中',unavailable:'影像加载失败 · DEM 着色'}[photoStatus]:'DEM 着色';
 root.dataset.imagery=showPhoto?photoStatus:'off';
 if(renderer&&root.dataset.render==='webgl'){
  if(canvas.width!==Math.round(w*renderer.getPixelRatio())||canvas.height!==Math.round(h*renderer.getPixelRatio()))renderer.setSize(w,h,false);
  camera.aspect=w/h;camera.updateProjectionMatrix();
  if(!state.distance)fitScene(state.camera);
  const target=(state.camera==='follow'?new THREE.Vector3(...position):sceneAnchor()).add(new THREE.Vector3(...state.pan));
  const distance=state.distance;
  camera.near=Math.max(.01,distance/50000);camera.far=Math.max(4000,distance+10000);camera.updateProjectionMatrix();
  camera.up.set(0,state.camera==='top'?1:0,state.camera==='top'?0:1);
  if(state.camera==='top')camera.position.set(target.x,target.y,target.z+distance);
  else camera.position.set(target.x+Math.cos(state.yaw)*distance*Math.cos(state.tilt),target.y+Math.sin(state.yaw)*distance*Math.cos(state.tilt),target.z+Math.sin(state.tilt)*distance);
  camera.lookAt(target);
  drone.position.set(...position);if(state.live?.orientation_xyzw)drone.quaternion.fromArray(state.live.orientation_xyzw);else drone.rotation.z=0;applyVehicleScale(drone,state.droneScale);bodyMaterial.color.set(state.droneColor);updateDrone(drone);
  setSurfacePhoto(terrainMesh.material,showPhoto);
  terrainMesh.material.wireframe=!!state.layers.wire;
  if(contactMesh)contactMesh.visible=!!state.layers.contact;
  terrainMesh.visible=!state.layers.geology;cutawayTop.visible=state.layers.geology;geologyVolume.visible=state.layers.geology;
  scene.background.set(state.layers.geology?0xf2f4f5:0xdce5e8);scene.fog=state.layers.geology?null:new THREE.Fog(0xdce5e8,distance+250,distance+1400);
  const clipping=state.layers.geology?clipToExperiment():[];for(const group of [vegetation,rocks])group.traverse(o=>{if(o.material){const was=!!o.material.clippingPlanes?.length;if(was!==!!clipping.length){o.material.clippingPlanes=clipping;o.material.clipShadows=true;o.material.needsUpdate=true;}}});
  vegetation.visible=state.layers.vegetation;rocks.visible=state.layers.rocks;contourLines.visible=state.layers.contours;bounds.visible=state.layers.bounds;plane.visible=state.layers.plane;plane.position.z=state.height;
  renderer.render(scene,camera);
  const projection=new THREE.Matrix4().multiplyMatrices(camera.projectionMatrix,camera.matrixWorldInverse),clip=new THREE.Vector4();
  const project=p=>{
   clip.set(p[0],p[1],p[2],1).applyMatrix4(projection);
   return clip.w>0&&Math.abs(clip.z)<=clip.w?[(clip.x/clip.w*.5+.5)*w,(-clip.y/clip.w*.5+.5)*h]:null;
  };
  drawFlightTrail(w,h,project);
  const screen=project(position),marker=root.querySelector('.aw-flight-marker');
  marker.hidden=!screen||screen[0]<0||screen[0]>w||screen[1]<0||screen[1]>h;
  if(screen){marker.style.left=screen[0]+'px';marker.style.top=screen[1]+'px';}
  renderDronePreview();
 }else{
  const svg=root.querySelector('.aw-fallback');svg.setAttribute('viewBox',`0 0 ${w} ${h}`);
  const top=state.camera==='top'&&state.distance,center=top?sceneAnchor().add(new THREE.Vector3(...state.pan)):new THREE.Vector3();
  const scale=top?h/(2*state.distance*Math.tan(43*Math.PI/360)):Math.min(w,h)/330;
  const project=p=>[w/2+(p[0]-center.x)*scale,h/2-(p[1]-center.y)*scale];
  const [left,topEdge]=project([-650,650]);
  svg.innerHTML=showPhoto?`<image href="${data.imagery}" x="${left}" y="${topEdge}" width="${1300*scale}" height="${1300*scale}"/>`:'';
  drawFlightTrail(w,h,project);
  root.querySelector('.aw-flight-marker').hidden=true;
 }
 root.querySelector('.aw-plane-label').hidden=!state.layers.plane;root.querySelector('[data-val=plane-height]').textContent=state.height+' m';
 root.querySelector('[data-val=drone-scale]').textContent=state.droneScale+'×';
 root.querySelector('[data-val=camera-distance]').textContent=(state.distance>=1000?(state.distance/1000).toFixed(2)+' km':Math.round(state.distance||0)+' m');
 root.querySelector('.aw-geology-legend').hidden=!state.layers.geology;
 root.querySelector('.aw-scene-status').firstChild.nodeValue=data.imagery?'Wasatch · USGS 3DEP':'导入 DEM';
 root.querySelector('.aw-scene-status span').textContent=root.dataset.render==='webgl'?
  `${photoLabel} · ${state.layers.geology?'地质剖视':'连续地表'} · 高程 1:1`:'三维未加载 · 二维后备视图';
 const notes=[];
 if(state.layers.contours)notes.push('等高距 '+data.contourStep+' 米');
 if(state.layers.geology)notes.push('三层围岩为合成模型');
 if(state.layers.contact&&contactMesh)notes.push('青色网格为地面碰撞节点 · '+collisionInfo().label);
 if(!showPhoto&&!state.layers.contact)notes.push('颜色表示相对高程 · 无影像纹理');
 if(data.environment&&(state.layers.vegetation||state.layers.rocks))notes.push('树石为示意布景');
 root.querySelector('.aw-ground-note').textContent=notes.join(' · ');
 root.dataset.cameraDistance=state.distance;root.dataset.cameraTilt=state.tilt;root.dataset.geologyVisible=state.layers.geology;
}
function renderDronePreview(){
 if(!previewRenderer||root.dataset.render!=='webgl')return;
 const c=root.querySelector('.aw-drone-preview'),w=c.clientWidth,h=c.clientHeight;if(!w||!h)return;
 previewRenderer.setSize(w,h,false);previewCamera.aspect=w/h;previewCamera.updateProjectionMatrix();applyVehicleScale(previewDrone);updateDrone(previewDrone);previewRenderer.render(previewScene,previewCamera);
}

function inspector(){
 const names={terrain:'地形与显示',field:'地磁场设置',geology:'岩层磁性物性',ores:'矿体几何与磁性',flight:'飞行任务'};q('#inspector-title').textContent=names[tool];qa('[data-tool]').forEach(b=>b.classList.toggle('active',b.dataset.tool===tool));
 let html='';
 if(tool==='terrain'){
  const layers=[['contours','等高线'],['wire','地形三角网'],['contact','Webots 碰撞面节点网格'],['geology','侧壁、三层围岩与封闭底面'],['plane','磁场参考平面'],['probes','探头安装示意']];
  if(data.imagery)layers.unshift(['imagery','NAIP 正射影像'],['vegetation','示意植被'],['rocks','示意岩石']);
  const source=data.imagery
   ?'地表高程来自 USGS 3DEP，贴图来自同范围的 NAIP 航拍正射影像。影像拍摄日期未核实。'
   :'当前仅显示导入的 DEM 高程，表面颜色由渲染器生成。';
  html=`<p class="muted">${esc(q('#terrain-label').textContent)}<br>地表 ${data.x.length} × ${data.y.length} 点 · 东向间距 ${((data.x.at(-1)-data.x[0])/(data.x.length-1)).toFixed(2)} 米<br>碰撞面 ${collisionInfo().label}<br>当前范围 ${data.x[0]}–${data.x.at(-1)} m / ${data.y[0]}–${data.y.at(-1)} m</p><div class="form-actions"><button class="primary" data-action="terrain-preview">插入 / 预览地形</button></div><div class="section-heading">三维显示</div>${layers.map(([k,l])=>`<label class="check-row"><input type="checkbox" data-layer="${k}" ${state.layers[k]?'checked':''}>${l}</label>`).join('')}<p class="inspector-note">${source}</p>`;
 }
 if(tool==='field')html=`<p class="muted">区域主磁场，ENU 坐标。倾角以向下为正。</p><div class="form-grid">${numeric('总场强度 / nT','earth_field.intensity_nt','min="1" max="1000000"')}${numeric('倾角 / °','earth_field.inclination_deg','min="-90" max="90"')}${numeric('偏角 / °','earth_field.declination_deg','min="-180" max="180"')}${vectorFields('区域梯度 / nT·km⁻¹','earth_field.gradient_enu_nt_per_km')}</div><div id="field-direction" class="notice"></div><p class="inspector-note">参数用于新任务的原正演接口；编辑时不显示旧磁场图，避免与当前配置混淆。</p>`;
 if(tool==='geology')html=draft.geology.map((layer,i)=>`<div class="layer-block"><b><span style="color:${esc(layer.color)}">●</span> ${esc(layer.name)}</b><div class="form-grid">${numeric('磁化率 / SI',`geology.${i}.susceptibility_si`,'min="0" max="10"')}${vectorFields('剩磁 / A·m⁻¹',`geology.${i}.remanent_magnetization_enu_am`)}</div><p class="muted">深度 ${layer.top_depth_m}–${layer.bottom_depth_m} m${i===2?' · 水平封闭基底':''}</p></div>`).join('');
 if(tool==='ores'){
  const o=draft.ore_bodies[selected];html=`<div class="form-grid"><label>矿体总数<input id="ore-total" type="number" min="0" max="50" value="${draft.ore_bodies.length}"></label><label>当前选中<select id="ore-select">${draft.ore_bodies.map((o,i)=>`<option value="${i}" ${i===selected?'selected':''}>矿体 ${i+1}</option>`).join('')}</select></label></div>`;
  if(o)html+=`<div class="section-heading">矿体 ${selected+1}</div><div class="form-grid"><label class="wide">形状<select data-path="ore_bodies.${selected}.shape"><option value="ellipsoid" ${o.shape==='ellipsoid'?'selected':''}>椭球体</option><option value="prism" ${o.shape==='prism'?'selected':''}>长方体 / 棱柱</option></select></label>${vectorFields('中心位置 / m',`ore_bodies.${selected}.center_enu_m`)}${vectorFields('几何尺寸 / m',`ore_bodies.${selected}.dimensions_m`)}${vectorFields('旋转角 / °',`ore_bodies.${selected}.euler_deg`)}${numeric('磁化率 / SI',`ore_bodies.${selected}.susceptibility_si`,'min="0" max="10"')}${vectorFields('剩磁矢量 / A·m⁻¹',`ore_bodies.${selected}.remanent_magnetization_enu_am`)}</div><div class="form-actions"><button data-action="duplicate-ore">复制矿体</button><button data-action="delete-ore">删除选中</button></div><p class="inspector-note">W 移动 / E 旋转 / R 缩放；拖动三维手柄编辑。矿体使用透视显示，便于观察地下位置。未知任务运行时隐藏矿体真值。</p>`;
  else html+='<p class="empty">尚无矿体，点击“＋”添加。</p>';
 }
 if(tool==='flight')html=`<div class="form-grid"><label class="wide">规划算法<select id="planner-select">${plannerOptions()}</select></label>${samplingControl()}${numeric('跟踪速度 / m·s⁻¹','drone.tracking_speed_mps','min=".1" max="8"')}${numeric('地形净空 / m','drone.terrain_tracking_clearance_m','min="2" max="200"')}${vectorFields('初始位置 ENU / m','drone.initial_position_enu_m')}</div><div class="form-actions"><button data-action="validate">检查任务配置</button></div><div class="section-heading">计算方式</div><div class="form-grid"><label class="wide">飞行后端<select id="backend-select"><option value="webots">Webots 刚体物理 · Mavic 2 Pro</option><option value="kinematic" ${draft.flight_backend==='kinematic'?'selected':''}>运动学验证 · 明确的新测试条件</option></select></label><label class="wide">Webots 飞行执行<select data-path="flight_profile"><option value="stable_v1">稳定执行 v1</option><option value="legacy" ${draft.flight_profile==='legacy'?'selected':''}>原版 · 实验对照</option></select></label></div><p class="inspector-note">稳定执行 v1 支持终点纠偏与航段停滞检测，配置随本次实验保存。点击“开始未知任务”将构建独立的 SimPEG 磁场，并由所选规划器从初始观测启动。</p>`;
 if(tool==='field')html+=`<div class="section-heading">当前草稿磁场地图</div><div class="form-grid"><label>切片 U / m<input id="field-height" type="number" step="5" min="10" max="130" value="${fieldPreview?.height||90}"></label><button data-action="compute-field">计算正演预览</button></div><canvas class="field-map" aria-label="当前草稿的水平磁异常地图"></canvas><p class="muted" id="field-map-label">${fieldPreview?'当前草稿 · SimPEG 正演参考场 / nT':'修改后需重新计算，不沿用历史磁场图。'}</p>`;
 const truth=tool==='flight'?state.live?.comparison:null;
 let limit, map;
 if(truth){
  map=state.live.map;
  limit=Math.max(truth.limit_nt,Math.ceil(map.values.flat().reduce((m,v)=>Math.max(m,Math.abs(v??0)),0)));
  const counts=map.metadata.by_sensor;
  const provenance=counts?Object.entries(counts).map(([name,count])=>esc(name)+' × '+count).join(' · '):'未记录探头来源';
  html=`<section class="flight-field-comparison" aria-label="同高度磁场对照">
   <p class="comparison-meta">TMI 磁异常 · U = ${truth.height.toFixed(1)} m</p>
   <figure><figcaption>在线 GP · ${map.metadata.observations} 条观测</figcaption><small>${provenance}</small><canvas id="online-field" aria-label="在线 GP 磁异常"></canvas></figure>
   <figure><figcaption>SimPEG 真值 · 同一场景</figcaption><canvas id="truth-field" aria-label="SimPEG 真值磁异常"></canvas></figure>
   <div class="shared-field-scale"><div></div><span>−${limit}</span><span>0</span><span>+${limit} nT</span></div>
  </section>`;
 }else if(tool==='flight'&&state.live?.map){
  html=`<div class="section-heading">本次任务 · ${state.live.map.source==='online_gp'?'在线 GP':'观测插值'}</div><canvas class="field-map" aria-label="本次任务磁场地图"></canvas><p class="muted" id="field-map-label">仅使用任务观测 / nT</p>`;
 }
 if(tool==='flight'&&terminalRunStates.includes(state.live?.state)){
  html='<a class="review-link" href="review.html?run='+runId+'">查看存档配置与结果 →</a>'+
       (state.live.map?html:'')+'<p class="inspector-note">已结束。返回编辑后，下一次实验使用当前草稿。</p><button data-action="back-draft">返回编辑</button>';
 }
 q('#inspector-content').innerHTML=html;updateFieldDirection();drawFieldMap(tool==='field'?fieldPreview:state.live?.map);
 if(truth){
  paintField(q('#online-field'),map,limit);
  paintField(q('#truth-field'),truth,limit);
 }
 if(locked)qa('#inspector-content input,#inspector-content select,#inspector-content button').forEach(e=>e.disabled=true);
}
function samplingControl(){
 if(draft.planner!=='fc_ipp_concurrent')return '';
 const mode=draft.fc_sampling||'legacy';
 return '<label class="wide">磁测抽样 · 每路间隔至少 0.45 秒<select data-path="fc_sampling">'+
  [['array','阵列 · 各探头独立采样'],['center','单探头 · 仅 0 号'],['legacy','旧实验 · 共用时间门槛']].map(([key,label])=>
   `<option value="${key}" ${key===mode?'selected':''}>${label}</option>`).join('')+'</select></label>';
}
function builtins(){return [
 {id:'sgp_aipp',name:'SGP-AIPP + 在线 GP',detail:'独立运行环境 · 在线建图'},
 {id:'fc_ipp_concurrent',name:'并行 FC-IPP + 在线稀疏 GP',detail:'Webots 稳定执行 v1 · 可选阵列或单探头'},
 {id:'fixed_lawnmower',name:'固定割草航线',detail:'预设航线 · 观测插值'}];}
function plannerOptions(){return [...builtins(),...boot.assets.filter(a=>a.kind==='planner')].map(a=>`<option value="${a.id}" ${draft.planner===a.id?'selected':''}>${esc(a.name)}</option>`).join('');}
function updateFieldDirection(){const el=q('#field-direction');if(!el)return;const f=draft.earth_field,i=f.inclination_deg*Math.PI/180,d=f.declination_deg*Math.PI/180,b=[f.intensity_nt*Math.cos(i)*Math.sin(d),f.intensity_nt*Math.cos(i)*Math.cos(d),-f.intensity_nt*Math.sin(i)];el.textContent='ENU 分量 / nT：'+b.map(v=>v.toFixed(1)).join(' / ');}
function objectTree(){q('#ore-count').textContent=draft.ore_bodies.length+' 个矿体';q('#ore-list').innerHTML=draft.ore_bodies.map((o,i)=>`<button class="tree-row ${i===selected?'selected':''}" data-ore="${i}">◇ 矿体 ${i+1}<small>${o.shape==='prism'?'棱柱':'椭球'}</small></button>`).join('');}
function buildOres(){
 if(!scene)return;if(transform)transform.detach();if(oreGroup)scene.remove(oreGroup);if(selectionBox)scene.remove(selectionBox);oreGroup=new THREE.Group();scene.add(oreGroup);oreMeshes=[];
 draft.ore_bodies.forEach((o,i)=>{const geometry=o.shape==='prism'?new THREE.BoxGeometry(1,1,1):new THREE.SphereGeometry(.5,32,20),material=new THREE.MeshStandardMaterial({color:0xc8743f,transparent:true,opacity:.65,depthTest:false,roughness:.65});const mesh=new THREE.Mesh(geometry,material);mesh.position.fromArray(o.center_enu_m);mesh.scale.fromArray(o.dimensions_m);mesh.rotation.set(...o.euler_deg.map(THREE.MathUtils.degToRad),'ZYX');mesh.userData.oreIndex=i;mesh.renderOrder=10;oreGroup.add(mesh);oreMeshes.push(mesh);});
 if(oreMeshes[selected]){selectionBox=new THREE.BoxHelper(oreMeshes[selected],0x8d5732);selectionBox.material.depthTest=false;selectionBox.renderOrder=20;scene.add(selectionBox);}
 syncOreVisibility();objectTree();renderTerrain();
}
function syncOreVisibility(){
 const visible=state.layers.ores&&!locked,editable=visible&&tool==='ores'&&!!oreMeshes[selected];
 if(oreGroup)oreGroup.visible=visible;
 if(selectionBox)selectionBox.visible=editable;
 if(transform){transform.enabled=editable;if(editable){if(transform.object!==oreMeshes[selected])transform.attach(oreMeshes[selected]);}else{transform.detach();transforming=false;}}
 const checkbox=q('#show-ores');checkbox.checked=state.layers.ores;checkbox.disabled=locked;
 qa('[data-transform]').forEach(b=>b.disabled=!editable);
 root.dataset.oresVisible=String(visible);root.dataset.oreHandlesVisible=String(editable);
}
function selectOre(i){if(locked)return;selected=clamp(i,0,Math.max(0,draft.ore_bodies.length-1));tool='ores';buildOres();inspector();}
function defaultOre(){const n=draft.ore_bodies.length;return {id:'ore_'+Date.now(),shape:'ellipsoid',center_enu_m:[Math.min(data.x.at(-1)-20,(n%4)*20-20),Math.max(data.y[0]+20,Math.floor(n/4)*20-20),groundAt(0,0)-35],dimensions_m:[30,20,15],euler_deg:[0,0,0],susceptibility_si:.12,remanent_magnetization_enu_am:[0,0,0],color:'#d8804b'};}
function addOre(){if(locked||draft.ore_bodies.length>=50)return;checkpoint();draft.ore_bodies.push(defaultOre());selected=draft.ore_bodies.length-1;tool='ores';changed();}
function clearResult(){
 if(!terminalRunStates.includes(state.live?.state))return;
 state.live=null;runId=null;
 q('#run-state').textContent='场景编辑';q('#run-title').textContent='等待启动';
 q('#run-message').textContent='上次结果已保存在资源库的实验记录中。';q('#run-time').textContent='0.0 s';
}
function changed(rebuild=true,preserveForm=false){clearResult();fieldPreview=null;persist();if(rebuild)buildOres();if(!preserveForm){inspector();droneFields();}else{updateFieldDirection();const c=q('.field-map');if(c)c.getContext('2d').clearRect(0,0,c.width,c.height);const label=q('#field-map-label');if(label)label.textContent='草稿已修改，请重新计算磁场预览。';}q('#validation').textContent='';}
function drawFieldMap(map){
 const c=q('.field-map');if(!c||!map)return;const values=map.values.flat().filter(v=>v!==null),limit=Math.max(1,...values.map(Math.abs));
 paintField(c,map,limit);
 const label=q('#field-map-label');if(label&&values.length)label.textContent=`${map.source==='online_gp'?'本次任务在线 GP':map.source==='observed_samples'?'观测插值（非 GP）':'当前草稿 SimPEG'} · U ${map.height.toFixed(1)} m · ±${limit.toFixed(2)} nT`;else if(label)label.textContent='原算法尚未发布有效地图，等待观测；不以真值替代预测。';
}
function paintField(canvas,map,limit){
 const w=canvas.clientWidth||240;canvas.width=w*2;canvas.height=w*2;
 const context=canvas.getContext('2d'),nx=map.x.length,ny=map.y.length;
 for(let j=0;j<ny;j++)for(let i=0;i<nx;i++){
  const v=map.values[j][i],t=v===null?0:clamp(v/limit,-1,1),target=t<0?[71,111,144]:[170,100,65],u=Math.abs(t);
  context.fillStyle=v===null?'#e9edeb':`rgb(${target.map(k=>Math.round(247+(k-247)*u)).join(',')})`;
  context.fillRect(i/nx*canvas.width,(ny-j-1)/ny*canvas.height,Math.ceil(canvas.width/nx),Math.ceil(canvas.height/ny));
 }
}
const isWasatchAsset=asset=>asset?.builtin&&asset.id==='asset_000000000001';
function newSceneGeometry(asset){
 if(asset){
  const view=asset.preview,known=isWasatchAsset(asset);
  data.contactView=view;data.x=view.x;data.y=view.y;data.z=view.z;data.base=view.base;data.geologyVisual.base=view.base;data.terrainInfo.relief=view.relief;
  data.imagery=known?originalData.imagery:null;data.environment=known?originalData.environment:null;data.contours=known?originalData.contours:[];
 }
 if(scene){[terrainMesh,cutawayTop,geologyVolume,vegetation,rocks,contourLines,bounds].filter(Boolean).forEach(o=>scene.remove(o));makeTerrain();makeDressing();
  const cg=new THREE.BufferGeometry();cg.setAttribute('position',new THREE.Float32BufferAttribute(data.contours.flatMap(p=>[p[0],p[1],p[2]+.25]),3));contourLines=new THREE.LineSegments(cg,new THREE.LineBasicMaterial({color:0xe7ddc5,transparent:true,opacity:.6}));scene.add(contourLines);
  const edges=[data.x.map((x,i)=>[x,data.y[0],data.z[0][i]+.5]),data.y.map((y,j)=>[data.x.at(-1),y,data.z[j].at(-1)+.5]),data.x.map((x,i)=>[x,data.y.at(-1),data.z.at(-1)[i]+.5]).reverse(),data.y.map((y,j)=>[data.x[0],y,data.z[j][0]+.5]).reverse()];const lines=[];for(const edge of edges)for(let i=0;i<edge.length-1;i++)lines.push(...edge[i],...edge[i+1]);bounds=new THREE.LineSegments(new THREE.BufferGeometry().setAttribute('position',new THREE.Float32BufferAttribute(lines,3)),new THREE.LineBasicMaterial({color:0xe3e5d6}));scene.add(bounds);
  state.layers.geology=true;state.layers.contact=false;fitScene();renderTerrain();}
}
function page(name){if(name!=='scene'&&historyView)pauseHistory();state.page=name;qa('.page').forEach(p=>p.hidden=p.id!==name.replace('scene','scene').replace('plugins','plugins')+'-page');qa('nav [data-page]').forEach(b=>b.classList.toggle('active',b.dataset.page===name));if(name==='drone'){droneFields();renderDronePreview();}if(name==='assets')renderAssets();if(name==='plugins')renderPlugins();if(name==='scene')renderTerrain();}
function download(name,value){const blob=new Blob([typeof value==='string'?value:JSON.stringify(value,null,2)],{type:'application/json'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
async function fileUpload(file,kind){if(!file)return;toast('正在读取并检查 '+file.name);const bytes=new Uint8Array(await file.arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=32768)binary+=String.fromCharCode(...bytes.subarray(i,i+32768));const asset=await api('upload',{name:file.name,kind,data:btoa(binary)});boot.assets.push(asset);return asset;}
function droneFields(){
 q('#vehicle-fields').innerHTML=`<div class="section-heading">外观几何 · ${esc(draft.vehicle?.name||'通用折叠四旋翼')}</div><div class="form-grid">${vectorFields('机身长宽高 / m','vehicle.dimensions_m')}${numeric('旋翼跨度 / m','vehicle.rotor_span_m','min=".1" max="30"')}<label>机体颜色<input type="color" id="vehicle-color" value="${esc(draft.vehicle.color||'#c3c6c7')}"></label><label>场景显示倍率<select id="visual-scale"><option value="1" ${state.droneScale===1?'selected':''}>1× 实际显示尺寸</option><option value="8" ${state.droneScale===8?'selected':''}>8×</option><option value="16" ${state.droneScale===16?'selected':''}>16× 便于观察</option></select></label></div>`;
 q('#drone-fields').innerHTML=`<div class="form-grid">${numeric('跟踪速度 / m·s⁻¹','drone.tracking_speed_mps','min=".1" max="8"')}${numeric('地形净空 / m','drone.terrain_tracking_clearance_m','min="2" max="200"')}${vectorFields('初始位置 ENU / m','drone.initial_position_enu_m')}</div>`;
}
async function useVehicle(asset,loadSettings=false){
 checkpoint();draft.vehicle_asset=asset.id;
 if(loadSettings&&asset.drone)Object.assign(draft.drone,clone(asset.drone));
 if(asset.info){draft.vehicle={...draft.vehicle,...asset.info,is_glb:false};state.droneColor=asset.info.color||'#c3c6c7';regenerateVehicle();}
 else{const gltf=await new GLTFLoader().loadAsync(asset.url),loaded=gltf.scene;loaded.rotation.x=Math.PI/2;loaded.updateMatrixWorld(true);const bounds=new THREE.Box3().setFromObject(loaded),center=bounds.getCenter(new THREE.Vector3());loaded.position.sub(center);const wrapper=new THREE.Group();wrapper.add(loaded);wrapper.userData={detail:loaded,sensors:new THREE.Group(),rotors:[]};scene.remove(drone);previewScene.remove(previewDrone);drone=wrapper;previewDrone=wrapper.clone(true);previewDrone.userData={detail:previewDrone.children[0],sensors:new THREE.Group(),rotors:[]};scene.add(drone);previewScene.add(previewDrone);const size=bounds.getSize(new THREE.Vector3());draft.vehicle={...draft.vehicle,name:asset.name,dimensions_m:size.toArray(),source_dimensions_m:size.toArray(),is_glb:true};vehicleScale.set(1,1,1);}
 const span=Math.max(...draft.vehicle.dimensions_m,draft.vehicle.rotor_span_m||.6,.5);previewCamera.position.set(span*2.0,-span*2.4,span*1.7);previewCamera.lookAt(0,0,.1);persist();droneFields();renderTerrain();renderDronePreview();toast('机体已同步至仿真场景');
}
function regenerateVehicle(){
 if(draft.vehicle.is_glb){vehicleScale.set(...draft.vehicle.dimensions_m).divide(new THREE.Vector3(...draft.vehicle.source_dimensions_m));return;}
 const spec=draft.vehicle,build=()=>{
  const g=new THREE.Group(),detail=new THREE.Group(),sensors=new THREE.Group(),rotors=[],dark=new THREE.MeshStandardMaterial({color:0x262e30,metalness:.3,roughness:.5}),[l,w,h]=spec.dimensions_m,span=spec.rotor_span_m||.6;
  const mesh=(geometry,material,pos,parent=g)=>{const m=new THREE.Mesh(geometry,material);m.position.set(...pos);m.castShadow=true;parent.add(m);return m;};
  mesh(new THREE.BoxGeometry(l,w,h),bodyMaterial,[0,0,0]);mesh(new THREE.BoxGeometry(l*.65,w*.65,h*.12),dark,[-l*.1,0,h*.55],detail);
  for(const sx of [-1,1])for(const sy of [-1,1]){
   const x=sx*span/(2*Math.sqrt(2)),y=sy*span/(2*Math.sqrt(2)),a=new THREE.Vector3(sx*l*.32,sy*w*.4,0),b=new THREE.Vector3(x,y,0),arm=mesh(new THREE.CylinderGeometry(span*.018,span*.018,a.distanceTo(b),10),bodyMaterial,[0,0,0]);arm.position.copy(a).add(b).multiplyScalar(.5);arm.quaternion.setFromUnitVectors(new THREE.Vector3(0,1,0),b.sub(a).normalize());
   const motor=mesh(new THREE.CylinderGeometry(span*.037,span*.037,h*.55,14),dark,[x,y,h*.3]);motor.rotation.x=Math.PI/2;
   const rotor=new THREE.Group();rotor.position.set(x,y,h*.65);g.add(rotor);rotors.push(rotor);mesh(new THREE.BoxGeometry(span*.34,span*.025,h*.035),dark,[0,0,0],rotor);
   mesh(new THREE.BoxGeometry(span*.02,span*.025,h),dark,[x*.85,y*.85,-h*.65],detail);
  }
  mesh(new THREE.BoxGeometry(l*.18,w*.3,h*.55),dark,[l*.42,0,-h*.58],detail);const lens=mesh(new THREE.CylinderGeometry(w*.11,w*.11,l*.04,20),new THREE.MeshStandardMaterial({color:0x17394b,metalness:.8,roughness:.15}),[l*.52,0,-h*.58],detail);lens.rotation.z=Math.PI/2;
  data.droneDefaults.probe_offsets_body_m.forEach(p=>mesh(new THREE.SphereGeometry(.012,10,8),new THREE.MeshStandardMaterial({color:0xd88a48}),p,sensors));g.add(detail,sensors);g.userData={detail,sensors,rotors};return g;
 };
 scene.remove(drone);previewScene.remove(previewDrone);drone=build();previewDrone=build();scene.add(drone);previewScene.add(previewDrone);vehicleScale.set(1,1,1);
}
async function refreshAssets(){const fresh=await api('bootstrap');boot.assets=fresh.assets;boot.scenes=fresh.scenes;renderAssets();renderPlugins();}
function renderAssets(){loadRuns();q('#saved-scenes').innerHTML=boot.scenes.length?boot.scenes.map(s=>`<article class="asset-card"><h3>${esc(s.name)}</h3><small>${s.id}</small><div class="form-actions"><button data-load-scene="${s.id}">载入编辑</button></div></article>`).join(''):'<p class="empty">保存场景后，可在此重新载入。</p>';q('#asset-list').innerHTML=boot.assets.filter(a=>!a.deleted_at&&(a.kind==='vehicle'||a.kind==='terrain')).map(a=>`<article class="asset-card"><h3>${esc(a.name)}</h3><p>${a.kind==='terrain'?'地形 / '+esc(a.provider):'无人机外观'} · ${(a.bytes/1024).toFixed(1)} KB</p><small>SHA256 ${esc(a.sha256?.slice(0,16))}</small><div class="form-actions"><button data-use-asset="${a.id}">${a.kind==='terrain'?'预览并插入':'应用到无人机'}</button><button data-download-asset="${a.id}">导出信息</button></div></article>`).join('')||'<p class="empty">导入地形、机体参数或模型后，即可预览并应用。</p>';}
function renderPlugins(){q('#plugin-list').innerHTML=[...builtins(),...boot.assets.filter(a=>a.kind==='planner').map(a=>({...a,detail:a.protocol==='PythonPlanner/v2'?`${a.mode==='online'?'在线分段':'一次性路径'} · ${a.output_frame} 航点 · ${a.entry_point}`:a.protocol==='Waypoints/v1'?'航点文件 · '+a.point_count+' 点':'PlannerAdapter/v1 · 原版契约'}))].map(a=>`<article class="asset-card"><h3>${esc(a.name)}</h3><p>${esc(a.detail)}</p><small>${a.id===draft.planner?'已绑定当前场景':'可用于新任务'}</small><div class="form-actions"><button data-bind-planner="${a.id}">${a.id===draft.planner?'当前已选择':'绑定到场景'}</button></div></article>`).join('');}
function adapterContract(defaultName=''){
 const value=id=>q('#adapter-'+id).value.trim();
 return {protocol:'PythonPlanner/v2',name:value('name')||defaultName,entry_point:value('entry'),
  class_name:value('class'),mode:value('mode'),output_frame:value('frame'),output_key:value('output'),
  arguments:value('arguments')?JSON.parse(value('arguments')):null};
}
async function registerPlanner(button){
 const code=q('#adapter-code').files[0],file=q('#adapter-manifest').files[0],status=q('#plugin-status');
 status.textContent='';
 if(!code){status.textContent='请选择 Python 实现文件。';return;}
 button.disabled=true;
 try{
  const manifest=file?JSON.parse(await file.text()):adapterContract(code.name.replace(/\.py$/i,''));
  const uploaded=await fileUpload(code,'adapter_code');
  const registered=await api('plugin',{code_asset:uploaded.id,manifest});
  boot.assets.push(registered);renderPlugins();status.textContent='接口声明检查通过，可绑定到场景；启动时验证实现。';
 }catch(error){status.textContent=error.message;}
 finally{button.disabled=false;}
}
async function validateScene(){const r=await api('validate',draft);q('#validation').textContent=`配置检查通过 · ${r.ore_count} 个矿体 · 地形高差 ${r.terrain.relief.toFixed(2)} m`;return r;}
const trackingKey='aeromag-tracked-run';
const terminalRunStates=['COMPLETED','FAILED','TIME_LIMIT','STOPPED','INTERRUPTED'];
let stopRequested=false;
function updateRunControls(result=state.live){
 const stopping=stopRequested||result?.stop_requested||result?.state==='STOPPING';
 const active=locked&&runId&&!historyView;
 for(const button of qa('[data-action=stop],[data-action=stop-trail]')){
  button.disabled=!active||stopping;
  button.textContent=stopping?'正在停止…':'■ 停止任务';
 }
 q('[data-action=stop-trail]').hidden=!active;
 const pause=q('[data-action=pause]');
 pause.textContent=result?.state==='PAUSED'?'继续':'暂停';
 pause.disabled=!active||stopping||!['RUNNING','PAUSED'].includes(result?.state);
}
async function stopRun(){
 if(!locked||!runId||historyView||stopRequested)return;
 stopRequested=true;
 updateRunControls();
 q('#run-state').textContent='正在停止';
 q('#run-message').textContent='停止请求已发出，等待仿真结束并保存记录。';
 try{await api('command',{run_id:runId,command:'stop'});}
 catch(error){stopRequested=false;updateRunControls();throw error;}
}
async function startRun(){if(locked)return;await validateScene();const backend=draft.flight_backend||'webots';const plugin=boot.assets.find(a=>a.id===draft.planner&&a.kind==='planner');
 let trust_source=null;
 if(plugin&&plugin.protocol!=='Waypoints/v1'){
   const origin=plugin.origin
   const label=origin?[origin.repo,origin.revision,origin.path].filter(Boolean).join(' / '):plugin.name
   if(!confirm('确认在本机执行 Python 规划器？\n'+label+'\n'+(plugin.sha256||'旧版插件')+'\n代码能以当前用户权限访问文件和网络。仅运行你已审阅并信任的源码。'))return
   trust_source=plugin.sha256
 }
 const result=await api('start',{draft,backend,trust_source});trackRun(result.run_id);toast('已提交原核心，正在构建新实验');}
function trackRun(id,snapshot){
 clearTimeout(pollTimer);
 runId=id;locked=true;stopRequested=false;state.live=null;localStorage.setItem(trackingKey,id);syncOreVisibility();
 q('#run-state').textContent='任务初始化';q('#run-title').textContent='独立实验 '+runId;
 q('[data-action=start]').disabled=true;updateRunControls();
 qa('.ribbon button').forEach(b=>b.disabled=true);tool='flight';inspector();renderTerrain();
 return pollRun(snapshot);
}
async function restoreRun(){
 const url=new URL(location.href),requested=url.searchParams.get('run'),id=requested||localStorage.getItem(trackingKey)||sessionStorage.getItem(trackingKey);
 if(!id)return;
 try{
  if(!/^run_[a-f0-9]{12}$/.test(id))throw new Error('任务编号无效');
  const snapshot=await api('run/'+id);
  if(terminalRunStates.includes(snapshot.state)){
   forgetTrackedRun(id);
   location.replace('review.html?run='+id);return;
  }
  if(requested){url.searchParams.delete('run');history.replaceState(null,'',url);}
  const details=await api('details/'+id);
  if(!details.draft)throw new Error('运行中的场景没有存档，无法恢复。');
  draft=details.draft;
  draft.flight_backend=details.backend;
  if(draft.terrain_asset&&!boot.assets.some(a=>a.id===draft.terrain_asset))throw new Error('任务引用的地形资源缺失');
  applyDraftTerrain();buildOres();droneFields();
  await trackRun(id,snapshot);
  if(requested&&flightRoute().length)fitFlightTrail();
 }catch(error){
  forgetTrackedRun(id);
  toast(error.message);
 }
}
function forgetTrackedRun(id){
 for(const storage of [localStorage,sessionStorage]){
  if(storage.getItem(trackingKey)===id)storage.removeItem(trackingKey);
 }
}
async function pollRun(snapshot){
 const id=runId;
 try{const result=snapshot||await api('run/'+id);if(runId!==id)return;
 // Older workers briefly report STOPPED before writing the flight records.
 if(result.state==='STOPPED'&&!result.message&&!result.output_dir&&result.trajectory?.length)result.state='STOPPING';
 const route=result.trajectory??state.live?.trajectory??[];
 const last=route.at(-1);
 if(result.state==='STOPPING')result.position??=last;
 result.trajectoryTail=result.trajectory===undefined||result.step===undefined?state.live?.trajectoryTail:
  !result.trajectory_full&&route.length>=5000&&result.step>route.length*8;
 result.trajectory=result.position&&(!last||last.some((v,i)=>v!==result.position[i]))?[...route,result.position]:route;
 state.live=result;
 const terminal=terminalRunStates.includes(result.state);
 if(terminal){
  forgetTrackedRun(id);stopRequested=false;locked=false;
  q('[data-action=start]').disabled=false;qa('.ribbon button').forEach(b=>b.disabled=false);
  buildOres();inspector();loadRuns();
 }
 const stopping=!terminal&&(stopRequested||result.stop_requested||result.state==='STOPPING');
 const labels={QUEUED:'等待启动',BUILDING_WORLD:'生成飞行世界',PREPARING:'构建磁场与规划器',RUNNING:'未知任务飞行中',PAUSED:'任务已暂停',COMPLETED:'任务完成',TIME_LIMIT:'达到实验步数上限',INTERRUPTED:'服务中断',FAILED:'任务失败',STOPPED:'任务已停止'};
 const label=stopping?'正在停止':labels[result.state]||result.state;
 if(q('#run-state').textContent!==label)q('#run-state').textContent=label;
 const message=result.error||result.algorithm||result.message||'';
 const flight=result.flight;
 const progress=flight?.waypoint&&!terminal?` · 执行段 ${flight.segment} / 航点 ${flight.waypoint}/${flight.waypoints} / 误差 ${flight.error_m.toFixed(2)} m`:'';
 q('#run-message').textContent=stopping?'正在结束仿真并保存飞行记录…':message+progress;
 q('#run-time').textContent=(result.time_s||0).toFixed(1)+' s';
 if(result.map)state.height=result.map.height;
 if(tool==='flight'&&result.map)inspector();
 updateRunControls(result);renderTerrain();
 }catch(e){toast(e.message);}
 if(locked&&runId===id)pollTimer=setTimeout(pollRun,1000);
}
function setupTransform(){
 transform=new TransformControls(camera,canvas);transform.setSize(.8);scene.add(transform);
 transform.addEventListener('dragging-changed',e=>{transforming=e.value;if(e.value){checkpoint();tool='ores';inspector();}else{persist();inspector();}});
 transform.addEventListener('objectChange',()=>{const mesh=transform.object;if(!mesh)return;const o=draft.ore_bodies[mesh.userData.oreIndex];o.center_enu_m=mesh.position.toArray();o.dimensions_m=mesh.scale.toArray().map(v=>Math.max(.1,Math.abs(v)));mesh.rotation.reorder('ZYX');o.euler_deg=[mesh.rotation.x,mesh.rotation.y,mesh.rotation.z].map(THREE.MathUtils.radToDeg);selectionBox?.update();renderTerrain();});
}
let previewCameraAngle=-.8;
function openTerrain(asset=null){
 pendingTerrain=asset;
 if(!q('#terrain-dialog').open)q('#terrain-dialog').showModal();
 const photo=asset?isWasatchAsset(asset):Boolean(data.imagery);
 q('#preview-source').textContent=(asset?asset.name+' · 待确认插入':'当前地形')+(photo?' · NAIP 航拍正射影像':' · DEM 着色')+(asset?.preview?' · '+asset.preview.x.length+' × '+asset.preview.y.length+' 点':'');
 drawTerrainPreview(asset?.preview||data,photo);
}
function drawTerrainPreview(view,photo){
 if(preview3d){preview3d.mesh.geometry.dispose();preview3d.mesh.material.dispose();preview3d.renderer.dispose();}
 const c=q('#terrain-preview'),r=new THREE.WebGLRenderer({canvas:c,antialias:true,preserveDrawingBuffer:true}),s=new THREE.Scene(),cam=new THREE.PerspectiveCamera(42,1,.1,20000);r.setPixelRatio(Math.min(devicePixelRatio,2));s.background=new THREE.Color(0xf1f5f2);s.add(new THREE.HemisphereLight(0xffffff,0x666a54,2));const sun=new THREE.DirectionalLight(0xffffff,2);sun.position.set(-100,-100,300);s.add(sun);
 const g=surfaceGeometry(view.x,view.y,(_x,_y,i,j)=>view.z[j][i]);
 const mesh=new THREE.Mesh(g,new THREE.MeshStandardMaterial({color:0xc7c6b7,roughness:1,side:THREE.DoubleSide}));s.add(mesh);g.computeBoundingSphere();const center=g.boundingSphere.center.clone(),radius=g.boundingSphere.radius;
 preview3d={renderer:r,scene:s,camera:cam,mesh,center,radius,distance:radius*3,photo};updateTerrainPreview();
}
function updateTerrainPreview(){if(!preview3d)return;const p=preview3d,c=q('#terrain-preview'),w=c.clientWidth,h=c.clientHeight;p.renderer.setSize(w,h,false);p.camera.aspect=w/h;p.camera.updateProjectionMatrix();p.mesh.scale.z=Number(q('#preview-exaggeration').value);p.mesh.material.wireframe=q('#preview-wireframe').checked;setSurfacePhoto(p.mesh.material,p.photo&&!p.mesh.material.wireframe);const center=p.center.clone();center.z*=p.mesh.scale.z;p.camera.position.set(center.x+Math.cos(previewCameraAngle)*p.distance,center.y+Math.sin(previewCameraAngle)*p.distance,center.z+p.distance*.65);p.camera.lookAt(center);p.renderer.render(p.scene,p.camera);q('#exaggeration-value').textContent=p.mesh.scale.z.toFixed(1)+'×';}
async function applyTerrain(){if(pendingTerrain){checkpoint();draft.terrain_asset=pendingTerrain.id;applyDraftTerrain();changed();}q('#terrain-dialog').close();toast('地形已插入。启动前请检查无人机起点与矿体位置。');}

// Root event delegation keeps every visible tool connected to a concrete operation.
root.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b)return;
 try{
 if(locked&&(b.dataset.useAsset||b.dataset.loadScene||b.dataset.bindPlanner||['add-ore','duplicate-ore','delete-ore','undo','redo','terrain-preview','apply-terrain','history-open'].includes(b.dataset.action)))throw new Error('请先停止任务或退出历史回放，再修改实验场景');
 if(b.dataset.action==='back-draft'){clearResult();inspector();fitScene();renderTerrain();return;}
 if(b.dataset.page)return page(b.dataset.page);
 if(b.dataset.tool){tool=b.dataset.tool;syncOreVisibility();inspector();renderTerrain();return;}
 if(['surface','section'].includes(b.dataset.action)){
  const surface=b.dataset.action==='surface';
  if(surface&&!state.surfaceBackup)state.surfaceBackup={imagery:state.layers.imagery,ores:state.layers.ores,contours:state.layers.contours};
  if(surface){state.layers.imagery=false;state.layers.ores=false;state.layers.contours=true;}
  else if(state.surfaceBackup){Object.assign(state.layers,state.surfaceBackup);state.surfaceBackup=null;}
  state.layers.geology=!surface;state.layers.wire=false;state.layers.contact=false;
  fitScene();
  if(surface){
   state.tilt=.58;state.yaw=-1.87;
   if(cutawayTop)fitSurface();
  }
  syncOreVisibility();inspector();renderTerrain();return;
 }
 if(b.dataset.ore!==undefined)return selectOre(Number(b.dataset.ore));
 if(b.dataset.transform){transform.setMode(b.dataset.transform);qa('[data-transform]').forEach(n=>n.classList.toggle('active',n===b));return;}
 if(b.dataset.camera){if(b.dataset.camera==='follow'){state.camera='follow';state.distance=65;state.pan=[0,0,0];state.tilt=.25;}else fitScene(b.dataset.camera);renderTerrain();return;}
 if(b.dataset.useAsset){const a=boot.assets.find(a=>a.id===b.dataset.useAsset);if(a.kind==='terrain')openTerrain(a);else{await useVehicle(a,true);page('drone');}return;}
 if(b.dataset.downloadAsset)return download('asset-info.json',boot.assets.find(a=>a.id===b.dataset.downloadAsset));
 if(b.dataset.bindPlanner){clearResult();checkpoint();draft.planner=b.dataset.bindPlanner;persist();inspector();renderPlugins();toast('已绑定至新任务');return;}
 if(b.dataset.loadScene){const s=await api('scene/'+b.dataset.loadScene);await api('validate',s.draft);checkpoint();draft=s.draft;q('#project-name').value=s.name;await applyDraftAssets();changed();page('scene');toast('场景已载入');return;}
 const a=b.dataset.action;
 if(a==='history-open')openHistory();if(a==='history-toggle')toggleHistory();if(a==='history-exit')closeHistory();
 if(a==='add-ore')addOre();
 if(a==='duplicate-ore'){checkpoint();const o=clone(draft.ore_bodies[selected]);o.center_enu_m[0]+=12;draft.ore_bodies.push(o);selected=draft.ore_bodies.length-1;changed();}
 if(a==='delete-ore'){checkpoint();draft.ore_bodies.splice(selected,1);selected=Math.max(0,selected-1);changed();}
 if(a==='undo'&&undoStack.length){const terrain=draft.terrain_asset;redoStack.push(JSON.stringify(draft));draft=JSON.parse(undoStack.pop());if(draft.terrain_asset!==terrain)applyDraftTerrain();changed();}
 if(a==='redo'&&redoStack.length){const terrain=draft.terrain_asset;undoStack.push(JSON.stringify(draft));draft=JSON.parse(redoStack.pop());if(draft.terrain_asset!==terrain)applyDraftTerrain();changed();}
 if(a==='hide-hint')q('#build-hint').hidden=true;
 if(a==='fit'){fitScene();renderTerrain();}
 if(a==='fit-trail')fitFlightTrail();
 if(a==='zoom-in')zoomScene(.8);if(a==='zoom-out')zoomScene(1.25);
 if(a==='terrain-preview')openTerrain();if(a==='close-preview')q('#terrain-dialog').close();if(a==='preview-fit'){preview3d.distance=preview3d.radius*3;updateTerrainPreview();}if(a==='apply-terrain')await applyTerrain();
 if(a==='save'){const s=await api('save',{name:q('#project-name').value,draft});boot.scenes.push(s);dirty=false;q('#dirty-state').textContent='已保存';renderAssets();toast('场景已保存至本地资源库');}
 if(a==='export')download('aeromag-scene.json',{version:6,name:q('#project-name').value,draft});
 if(a==='validate')await validateScene();if(a==='start')await startRun();
 if(a==='compute-field'){b.disabled=true;b.textContent='正在正演…';try{fieldPreview=await api('field-preview',{draft,height:Number(q('#field-height').value)});state.height=fieldPreview.height;inspector();renderTerrain();}finally{b.disabled=false;b.textContent='计算正演预览';}}
 if(a==='pause')await api('command',{run_id:runId,command:state.live?.state==='PAUSED'?'resume':'pause'});
 if(a==='stop'||a==='stop-trail')await stopRun();
 if(a==='refresh-assets')await refreshAssets();
 if(a==='vehicle-template')download('aircraft.json',{name:'自定义四旋翼',dimensions_m:[.36,.3,.12],rotor_span_m:.6,color:'#c3c6c7',units:'m',physics_backend:'existing_mavic_unchanged'});
 if(a==='adapter-template')download('planner-manifest.json',adapterContract('我的规划算法'));
 if(a==='adapter-code-template')download('python_planner_example.py',await fetch('python_planner_example.py').then(r=>r.text()));
 if(a==='register-plugin')await registerPlanner(b);
 }catch(error){toast(error.message);q('#validation').textContent=error.message;}
});
root.addEventListener('change',async e=>{
 const el=e.target;
 try{
 if(locked&&(el.dataset.path||el.type==='file'))throw new Error('任务运行中，实验参数已锁定');
 if(el.dataset.path){const value=el.type==='number'?Number(el.value):el.value;if(el.type==='number'&&(!Number.isFinite(value)||!el.checkValidity()))throw new Error('请输入有效参数');checkpoint();setPath(el.dataset.path,value);if(el.dataset.path.startsWith('vehicle.'))regenerateVehicle();changed(true,true);renderDronePreview();return;}
 if(el.dataset.layer){
  if(el.dataset.layer==='contact'&&el.checked&&!collisionInfo().available){el.checked=false;throw Error('旧资源未保存碰撞参数，请重新导入后查看');}
  state.layers[el.dataset.layer]=el.checked;if(el.dataset.layer==='geology')fitScene();if(el.dataset.layer==='ores'){localStorage.setItem('aeromag-view-v6',JSON.stringify({showOres:state.layers.ores}));syncOreVisibility();}renderTerrain();return;}
 if(el.id==='ore-total'){const n=Number(el.value);if(!Number.isInteger(n)||n<0||n>50)throw new Error('矿体数量需为 0–50 的整数');checkpoint();while(draft.ore_bodies.length<n)draft.ore_bodies.push(defaultOre());draft.ore_bodies.length=n;selected=clamp(selected,0,Math.max(0,n-1));changed();}
 if(el.id==='ore-select')selectOre(Number(el.value));
 if(el.id==='planner-select'){checkpoint();draft.planner=el.value;persist();inspector();}
 if(el.id==='backend-select'){checkpoint();draft.flight_backend=el.value;persist();}
 if(el.id==='adapter-manifest')qa('#adapter-settings input,#adapter-settings select').forEach(field=>field.disabled=el.files.length>0);
 if(el.id==='vehicle-color'){state.droneColor=el.value;draft.vehicle.color=el.value;if(draft.vehicle.is_glb)drone.traverse(o=>{for(const m of (Array.isArray(o.material)?o.material:[o.material]))if(m?.color)m.color.set(el.value);});persist();renderTerrain();renderDronePreview();}
 if(el.id==='visual-scale'){state.droneScale=Number(el.value);renderTerrain();renderDronePreview();}
 if(['terrain-file','resource-terrain'].includes(el.id)){const a=await fileUpload(el.files[0],'terrain');if(a)openTerrain(a);renderAssets();}
 if(['vehicle-file','resource-vehicle'].includes(el.id)){const a=await fileUpload(el.files[0],'vehicle');if(a)await useVehicle(a,true);renderAssets();}
 if(el.id==='scene-file'){const imported=JSON.parse(await el.files[0].text());if(imported.version!==6)throw new Error('需要工作台 v6 场景文件');await api('validate',imported.draft);checkpoint();draft=imported.draft;q('#project-name').value=imported.name||'导入场景';await applyDraftAssets();changed();page('scene');toast('场景文件已导入');}
 }catch(error){toast(error.message);q('#validation').textContent=error.message;}
});
function applyDraftTerrain(){
 const asset=boot.assets.find(a=>a.id===draft.terrain_asset);
 q('#terrain-label').textContent=asset?.name||'Wasatch / 真实 DEM';
 if(!asset)Object.assign(data,clone(originalData));
 newSceneGeometry(asset);
}
async function applyDraftAssets(){applyDraftTerrain();if(draft.vehicle_asset){const a=boot.assets.find(a=>a.id===draft.vehicle_asset);if(a)await useVehicle(a);}}
let cameraDrag=null;
const touchPoints=new Map();let touchZoom=null;
canvas.addEventListener('pointerdown',e=>{if(e.pointerType!=='touch')return;touchPoints.set(e.pointerId,[e.clientX,e.clientY]);if(touchPoints.size===2){const[a,b]=[...touchPoints.values()];if(transform.dragging)transform.pointerUp({button:0});transform.enabled=false;cameraDrag=null;touchZoom={distance:state.distance,length:Math.hypot(a[0]-b[0],a[1]-b[1])};canvas.setPointerCapture(e.pointerId);e.stopImmediatePropagation();}},true);
canvas.addEventListener('pointermove',e=>{if(!touchPoints.has(e.pointerId))return;touchPoints.set(e.pointerId,[e.clientX,e.clientY]);if(touchZoom&&touchPoints.size===2){const[a,b]=[...touchPoints.values()];state.distance=clamp(touchZoom.distance*touchZoom.length/Math.max(1,Math.hypot(a[0]-b[0],a[1]-b[1])),2,20000);renderTerrain();e.stopImmediatePropagation();}},true);
function endTouch(e){touchPoints.delete(e.pointerId);if(touchPoints.size<2&&touchZoom){touchZoom=null;cameraDrag=null;syncOreVisibility();}}
canvas.addEventListener('pointerup',endTouch,true);canvas.addEventListener('pointercancel',endTouch,true);
canvas.addEventListener('contextmenu',e=>e.preventDefault());
canvas.addEventListener('pointerdown',e=>{if(transform.axis||transforming)return;const rect=canvas.getBoundingClientRect(),mouse=new THREE.Vector2((e.clientX-rect.left)/rect.width*2-1,-(e.clientY-rect.top)/rect.height*2+1),ray=new THREE.Raycaster();ray.setFromCamera(mouse,camera);const hit=state.layers.ores&&!locked?ray.intersectObjects(oreMeshes)[0]:null;if(hit&&e.button===0&&!locked){selectOre(hit.object.userData.oreIndex);return;}cameraDrag={x:e.clientX,y:e.clientY,yaw:state.yaw,tilt:state.tilt,pan:[...state.pan],right:e.button===2||e.shiftKey};canvas.setPointerCapture(e.pointerId);});
canvas.addEventListener('pointermove',e=>{if(!cameraDrag||transforming||transform.axis)return;const dx=e.clientX-cameraDrag.x,dy=e.clientY-cameraDrag.y;if(cameraDrag.right){const scale=state.distance*2*Math.tan(43*Math.PI/360)/stage.clientHeight,right=new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld,0),up=new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld,1);state.pan=cameraDrag.pan.map((v,i)=>v+(-right.getComponent(i)*dx+up.getComponent(i)*dy)*scale);}else{state.camera='iso';state.yaw=cameraDrag.yaw-dx*.008;state.tilt=clamp(cameraDrag.tilt+dy*.006,-1.45,1.45);}renderTerrain();});
canvas.addEventListener('pointerup',()=>cameraDrag=null);canvas.addEventListener('pointercancel',()=>cameraDrag=null);canvas.addEventListener('wheel',e=>{e.preventDefault();zoomScene(Math.exp(clamp(e.deltaY,-1000,1000)*.0015));},{passive:false});
window.addEventListener('keydown',e=>{if(e.target.matches('input,textarea,select'))return;const modes={w:'translate',e:'rotate',r:'scale'};if(modes[e.key.toLowerCase()]){transform.setMode(modes[e.key.toLowerCase()]);qa('[data-transform]').forEach(b=>b.classList.toggle('active',b.dataset.transform===transform.mode));}if(e.key==='Delete'&&selected>=0&&!locked)q('[data-action=delete-ore]')?.click();if(e.ctrlKey&&e.key==='z'){e.preventDefault();q('[data-action=undo]').click();}});
let pd=null;q('#terrain-preview').addEventListener('pointerdown',e=>{pd={x:e.clientX,angle:previewCameraAngle};e.target.setPointerCapture(e.pointerId);});q('#terrain-preview').addEventListener('pointermove',e=>{if(pd){previewCameraAngle=pd.angle-(e.clientX-pd.x)*.01;updateTerrainPreview();}});q('#terrain-preview').addEventListener('pointerup',()=>pd=null);q('#terrain-preview').addEventListener('wheel',e=>{e.preventDefault();if(preview3d){preview3d.distance=clamp(preview3d.distance*Math.exp(e.deltaY*.001),2,20000);updateTerrainPreview();}},{passive:false});
q('#preview-exaggeration').addEventListener('input',updateTerrainPreview);q('#preview-wireframe').addEventListener('change',updateTerrainPreview);
let modelDrag=null;q('.aw-drone-preview').addEventListener('pointerdown',e=>{modelDrag={x:e.clientX,yaw:previewDrone.rotation.z};e.target.setPointerCapture(e.pointerId);});q('.aw-drone-preview').addEventListener('pointermove',e=>{if(modelDrag){previewDrone.rotation.z=modelDrag.yaw+(e.clientX-modelDrag.x)*.015;renderDronePreview();}});q('.aw-drone-preview').addEventListener('pointerup',()=>modelDrag=null);
q('#project-name').addEventListener('change',persist);
let historyView=null,historyTimer=null,historyIndex=0;
const recordedRoute=originalData.probes[0].map(r=>r.slice(1,4));
function pauseHistory(){clearInterval(historyTimer);historyTimer=null;const b=q('[data-action=history-toggle]');if(b)b.textContent='播放记录';}
function showHistoryFrame(){
 const rows=originalData.probes[0],p=rows[historyIndex],a=rows[Math.max(0,historyIndex-1)],b=rows[Math.min(rows.length-1,historyIndex+1)],heading=Math.atan2(b[2]-a[2],b[1]-a[1]);
 state.live={position:recordedRoute[historyIndex],orientation_xyzw:new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0,0,1),heading).toArray(),trajectory:recordedRoute.slice(0,historyIndex+1),recordedRoute};q('#history-slider').value=historyIndex;q('#run-time').textContent=p[0].toFixed(1)+' s';renderTerrain();
}
function openHistory(){
 if(historyView||locked)return;
 historyView={draft:clone(draft),data:clone(data),state:clone(state),drone,previewDrone,vehicleScale:vehicleScale.clone(),name:q('#project-name').value,terrainLabel:q('#terrain-label').textContent};
 draft=clone(baselineDraft);Object.assign(data,clone(originalData));locked=true;state.live=null;state.droneColor='#c3c6c7';vehicleScale.set(1,1,1);scene.remove(drone);previewScene.remove(previewDrone);drone=makeDrone();previewDrone=makeDrone();scene.add(drone);previewScene.add(previewDrone);q('#project-name').value='历史实验 · 20261030 / 170828';q('#project-name').readOnly=true;q('#terrain-label').textContent='Wasatch / 历史实验 DEM';newSceneGeometry();buildOres();q('#history-controls').hidden=false;qa('.ribbon button,header>button').forEach(b=>b.disabled=true);q('[data-action=start]').disabled=true;q('[data-action=pause]').disabled=true;q('[data-action=stop]').disabled=true;q('#run-state').textContent='历史记录浏览';q('#run-title').textContent='历史轨迹回放';q('#run-message').textContent='仅回放已保存的采样位置；朝向根据位置估计。不启动新实验。';tool='flight';page('scene');inspector();historyIndex=0;showHistoryFrame();
}
function toggleHistory(){if(!historyView)return;if(historyTimer){pauseHistory();return;}const rows=originalData.probes[0];if(historyIndex===rows.length-1)historyIndex=0;let t=rows[historyIndex][0],last=performance.now();q('[data-action=history-toggle]').textContent='暂停回放';historyTimer=setInterval(()=>{const now=performance.now();t+=(now-last)/1000*Number(q('#history-speed').value);last=now;while(historyIndex<rows.length-1&&rows[historyIndex+1][0]<=t)historyIndex++;showHistoryFrame();if(historyIndex===rows.length-1)pauseHistory();},100);}
function closeHistory(){
 if(!historyView)return;pauseHistory();const previous=historyView;historyView=null;draft=previous.draft;Object.assign(data,previous.data);Object.assign(state,clone(previous.state));scene.remove(drone);previewScene.remove(previewDrone);drone=previous.drone;previewDrone=previous.previewDrone;scene.add(drone);previewScene.add(previewDrone);vehicleScale.copy(previous.vehicleScale);q('#project-name').value=previous.name;q('#project-name').readOnly=false;q('#terrain-label').textContent=previous.terrainLabel;locked=false;newSceneGeometry();Object.assign(state,clone(previous.state));buildOres();q('#history-controls').hidden=true;qa('.ribbon button,header>button').forEach(b=>b.disabled=false);q('[data-action=start]').disabled=false;q('#run-state').textContent='场景编辑';q('#run-title').textContent='等待启动';q('#run-message').textContent='已返回编辑，当前场景配置保持不变。';q('#run-time').textContent='0.0 s';inspector();page('scene');
}
createRenderer();setupTransform();buildOres();inspector();droneFields();renderAssets();renderPlugins();
q('.run-console').insertAdjacentHTML('afterend','<div id="history-controls" class="action-row" hidden style="padding:12px"><button data-action="history-toggle">播放记录</button><input id="history-slider" aria-label="历史回放时间" type="range" min="0" max="'+(originalData.probes[0].length-1)+'" value="0" style="flex:1;min-width:40px"><select id="history-speed" aria-label="历史回放速度"><option value="1">1×</option><option value="4">4×</option><option value="10">10×</option></select><button data-action="history-exit">退出回放</button></div>');
q('#assets-page .page-heading').insertAdjacentHTML('afterend','<div class="section-heading">本机实验记录</div><div id="run-list" class="review-list"></div>');
async function loadRuns(){
 const target=q('#run-list');if(!target)return;
 try{
  const rows=await api('runs');
  target.innerHTML=rows.map(r=>{
   const done=terminalRunStates.includes(r.state);
   const label=({COMPLETED:'已完成',INTERRUPTED:'服务中断',FAILED:'失败',STOPPED:'已停止',TIME_LIMIT:'达到步数上限'})[r.state]||'查看进度';
   return `<a href="${done?'review.html':''}?run=${r.id}">${r.id}　${label}　${Number(r.time_s??0).toFixed(1)} 秒</a>`;
  }).join('')||'暂无实验记录';
 }catch(error){target.textContent=error.message}
}
q('#assets-page').insertAdjacentHTML('beforeend','<div class="section-heading">原有历史记录</div><article class="asset-card"><h3>Wasatch · 20261030 / 170828</h3><p>已保存的 198 秒轨迹 · 单独回放，不覆盖当前草稿</p><button data-action="history-open">浏览历史回放</button></article>');
q('#history-slider').addEventListener('input',e=>{pauseHistory();historyIndex=Number(e.target.value);showHistoryFrame();});
if(draft.vehicle?.dimensions_m)vehicleScale.set(...draft.vehicle.dimensions_m).divide(new THREE.Vector3(.36,.3,.12));
if(draft.terrain_asset||draft.vehicle_asset){await applyDraftAssets();inspector();}
renderTerrain();
new ResizeObserver(()=>{renderTerrain();renderDronePreview();if(preview3d&&q('#terrain-dialog').open)updateTerrainPreview();}).observe(stage);
new ResizeObserver(renderDronePreview).observe(q('.aw-drone-preview'));
window.workbench={getDraft:()=>clone(draft),getState:()=>({page:state.page,selected,locked,runId}),validate:validateScene,projectHandle:(axis='X')=>{scene.updateMatrixWorld(true);const handle=transform._gizmo.picker[transform.mode].children.find(h=>h.name===axis&&h.visible),v=new THREE.Box3().setFromObject(handle).getCenter(new THREE.Vector3()).project(camera),r=canvas.getBoundingClientRect();return{x:r.left+(v.x*.5+.5)*r.width,y:r.top+(-v.y*.5+.5)*r.height};}};
await restoreRun();
const entryKey = new URL(location.href).searchParams.get('tool');
const applied=new URL(location.href).searchParams.get('use')
if(applied&&!locked){
 const resource=boot.assets.find(a=>a.id===applied)
 try{
   if(resource?.kind==='vehicle'){
     await useVehicle(resource,true)
     droneFields()
   }else if(resource?.kind==='terrain'){
     openTerrain(resource)
   }else if(resource?.kind==='ores'){
     if(confirm('将当前科研草稿的矿体替换为 '+resource.name+' 的 '+resource.ore_bodies.length+' 个矿体？可撤销。')){
       const candidate={...draft,ore_bodies:clone(resource.ore_bodies)}
       await api('validate',candidate)
       checkpoint();draft=candidate;selected=0;changed()
     }
   }else if(resource?.kind==='planner'||builtins().some(x=>x.id===applied)){
     checkpoint();clearResult();draft.planner=applied;persist();renderPlugins();inspector()
     toast('已绑定规划器，启动前请检查飞行条件')
   }else throw Error('未找到所选资源')
 }catch(e){toast('资源未应用 · '+e.message)}
 const address=new URL(location.href);address.searchParams.delete('use');history.replaceState(null,'',address)
}else if(applied&&locked)toast('当前科研任务已锁定。请在任务结束后重新应用资源。')
if(!locked&&['ores','geology','field','flight','terrain'].includes(entryKey))q('[data-tool="'+entryKey+'"]').click();

if(!locked&&['assets','plugins','drone'].includes(entryKey))page(entryKey);
