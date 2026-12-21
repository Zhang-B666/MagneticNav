import {atTime,schedule,sampleTime,findPeaks} from './model.js'
export const UNIT=1.5372345447540283
export const names=['斜脉状','长透镜状','分枝状','团块状']
export const lanes=['西线','中线','东线']
export const selected=c=>c.mode==='solo'?[c.lane]:[0,1,2]
export const limit=c=>c.mode==='team'&&c.radio?132:120
export const ranges={x:[-78,78],y:[-78,78],depth:[1,65],sx:[.25,2],sy:[.25,2],sz:[.25,2],yaw:[-180,180],gain:[0,3]}
export function ground(site,x,y){
 const p=Math.max(0,Math.min(192,x+96)),q=Math.max(0,Math.min(192,y+96))
 const i=Math.min(191,Math.floor(p)),j=Math.min(191,Math.floor(q)),u=p-i,v=q-j
 const z=site.z
 return (1-v)*((1-u)*z[j][i]+u*z[j][i+1])+v*((1-u)*z[j+1][i]+u*z[j+1][i+1])
}
export function defaults(site){
 return {version:1,site:'FATDOM-DB_2024-0008',mode:'team',lane:1,radio:true,height:15,
  ores:site.centres.map(([x,y,z],shape)=>({shape,x,y,depth:+(ground(site,x,y)-z).toFixed(3),sx:1,sy:1,sz:1,yaw:0,gain:1}))}
}
export function transform(site,o){
 const r=o.yaw*Math.PI/180,c=Math.cos(r),s=Math.sin(r),center=[o.x,o.y,ground(site,o.x,o.y)-o.depth]
 const apply=(x,y,z)=>[o.x+x*o.sx*c-y*o.sy*s,o.y+x*o.sx*s+y*o.sy*c,center[2]+z*o.sz]
 return {center,apply}
}
export function checkOre(site,o){
 if(!o.gain)return ''
 const {apply}=transform(site,o),pos=site.shape[o.shape].pos
 let min=Infinity
 for(let i=0;i<pos.length;i+=3){
   const [x,y,z]=apply(pos[i],pos[i+1],pos[i+2])
   if(Math.abs(x)>83||y< -39||y>77)return '轮廓超出剖面，请移向测区中心或缩小尺寸'
   if(z< -73)return '低于剖面底部，请减小埋深'
   min=Math.min(min,ground(site,x,y)-z)
 }
 if(min<0)return '部分顶点露出地表，中心埋深至少 '+(Math.ceil((o.depth-min)*10)/10)+' m'
 return ''
}
export function configureSite(site,config){
 const bodies=[],centres=[],moment=[]
 for(const o of config.ores){
   const {apply,center}=transform(site,o),[a,b,c]=site.centres[o.shape]
   centres.push(center)
   bodies.push(site.bodies[o.shape].map(([x,y,z,w])=>[...apply(x-a,y-b,z-c),w]))
   moment.push(site.moment[o.shape])
 }
 return {...site,bodies,centres,moment}
}
export function linkState(site,c,t){
 const state=atTime(t,schedule(site,c.mode==='team'&&c.radio))
 if(c.mode==='solo')state.stores=state.stores.map((a,i)=>i===c.lane?a:[])
 return state
}
// Offline comparison only. Optimise cardinality first, then total horizontal
// distance, without allowing a single peak to count against multiple sources.
export function score(site,c,peaks){
 const sources=c.ores.map((o,i)=>o.gain?i:-1).filter(i=>i>=0)
 const dp=new Map([[0,{pairs:[],cost:0}]])
 for(const k of peaks){
   const [x,y]=site.grid[k]
   for(const [mask,entry] of [...dp])for(const i of sources){
     if(mask&(1<<i))continue
     const next=mask|(1<<i),o=c.ores[i],error=Math.hypot(x-o.x,y-o.y)
     const cost=entry.cost+error
     if(cost<(dp.get(next)?.cost??Infinity))dp.set(next,{pairs:[...entry.pairs,{i,k,error}],cost})
   }
 }
 const best=[...dp.values()].sort((a,b)=>b.pairs.length-a.pairs.length||a.cost-b.cost)[0]
 const n=best.pairs.length
 return {mean:n?best.cost/n:null,pairs:best.pairs,count:n,sources:sources.length,extra:peaks.length-n}
}
export function reconstruct(fit,signals,stores,scope){
 const inputs=scope>=0?[stores[scope]]:stores.filter(a=>a.length)
 const maps=inputs[0].length===363?[fit(inputs[0],signals)]:inputs.map(ids=>fit(ids,signals))
 const values=maps[0].values
 for(let j=0;j<values.length;j++){
   let pick=0
   for(let i=1;i<maps.length;i++)if(maps[i].near[j]>maps[pick].near[j])pick=i
   values[j]=maps[pick].values[j]/UNIT
 }
 return {values,peaks:findPeaks(values)}
}
export function recordFrame(site,c,probes,t,link,result,previous){
 const n=sampleTime(t)
 const planes=selected(c).map((i,j)=>{
   const path=site.tracks[i]
   const pose=path[n*10].slice()
   pose[2]+=c.height-15
   let distance=previous?.planes[j].distance||0
   const steps=[]
   if(t>0&&t<=120)for(let k=n*10-9;k<=n*10;k++){
     const a=path[k-1],b=path[k]
     distance+=Math.hypot(b[0]-a[0],b[1]-a[1],b[2]-a[2])
     steps.push(b)
   }
   return {i,pose,distance,steps,probes:probes[i][n],records:link.stores[i].length}
 })
 return {t,planes,peaks:result.peaks,score:score(site,c,result.peaks),values:result.values,
         exchange:link.packets.filter(p=>Math.ceil(p.end)===t)}
}
export function serialize({values,...r}){
 return {...r,field:btoa(String.fromCharCode(...new Uint8Array(values.buffer)))}
}
export function unpack({field,...r}){
 return {...r,values:new Float32Array(Uint8Array.from(atob(field),v=>v.charCodeAt(0)).buffer)}
}
