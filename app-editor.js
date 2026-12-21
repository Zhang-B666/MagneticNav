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
