// One private child per experiment. Only the service requests the next second.
import {readFileSync} from 'node:fs'
import {createInterface} from 'node:readline'
import {sample,estimator,sourceField,findPeaks} from './dist/mission/model.js'
import {UNIT,configureSite,checkOre,linkState,reconstruct,recordFrame,score,serialize,selected,limit} from './dist/mission/scenario.js'

const read = file=>JSON.parse(readFileSync(new URL('./dist/mission/'+file+'.json',import.meta.url),'utf8'))
const raw=read('site')
raw.shape=read('ore_mesh')
let next, previous
function init(c,check){
 for (const [i,o] of c.ores.entries()){
   const reason=checkOre(raw,o)
   if(reason)throw Error('M'+(i+1)+' · '+reason)
 }
 if(check)return {end:limit(c),runtime:process.version}
 const site=configureSite(raw,c), gains=c.ores.map(o=>o.gain), fit=estimator(site)
 const field=sourceField(site,gains)
 const values=Float32Array.from(site.grid,([x,y,z])=>field([x,y,z-4+c.height])/UNIT)
 const use=selected(c), noise=site.noise.map((a,i)=>use.includes(i)?a:[])
 const probes=sample({...site,noise},{height:c.height,gains})
 const signals=probes.flatMap(rows=>Array.from({length:121},(_,n)=>rows[n]?.reduce((s,x)=>s+x,0)/4||0))
 next=t=>{
   if(t!==(previous?.t??-1)+1||t>limit(c))throw Error('仿真时钟不连续')
   const link=linkState(site,c,t), result=reconstruct(fit,signals,link.stores,-1)
   previous=recordFrame(site,c,probes,t,link,result,previous)
   const maps={}
   if(use.length>1)for(const i of use){
     const local=reconstruct(fit,signals,link.stores,i)
     maps[i]=serialize({...local,score:score(site,c,local.peaks)})
   }
   return {...serialize(previous),maps,inputs:link.stores}
 }
 return {reference:serialize({values,peaks:findPeaks(values)}),runtime:process.version}
}
for await(const line of createInterface({input:process.stdin})){
 try{
   const m=JSON.parse(line)
   console.log(JSON.stringify(m.config?init(m.config,m.check):next(m.t)))
 }catch(e){console.log(JSON.stringify({error:e.message}));break}
}
