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
