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
