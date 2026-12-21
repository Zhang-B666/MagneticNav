import {sample,estimator,sourceField,findPeaks} from './model.js'
import {configureSite,linkState,reconstruct,recordFrame,UNIT,selected,score} from './scenario.js'
let site,fit,probes,signals,reference,config,last,epoch
self.onmessage=({data:m})=>{
 if(m.type==='init'){
   epoch=m.epoch
   config=m.config
   site=configureSite(m.site,config)
   fit=estimator(site)
   const gains=config.ores.map(o=>o.gain)
   const field=sourceField(site,gains)
   reference=Float32Array.from(site.grid,([x,y,z])=>field([x,y,z-4+config.height])/UNIT)
   if(m.history){
     probes=m.history
   }else{
     const use=selected(config)
     const noise=site.noise.map((a,i)=>use.includes(i)?a:[])
     probes=sample({...site,noise},{height:config.height,gains})
   }
   signals=probes.flatMap(rows=>Array.from({length:121},(_,n)=>rows[n]?.reduce((s,x)=>s+x,0)/4||0))
   last=null
   postMessage({type:'ready',epoch,reference:{values:reference,peaks:findPeaks(reference)}})
   if(m.history&&config.mode==='team'){
     for(let t=0;t<=m.last;t++){
       const {stores}=linkState(site,config,t),maps={}
       for(const i of selected(config)){
         const map=reconstruct(fit,signals,stores,i)
         maps[i]={...map,score:score(site,config,map.peaks)}
       }
       postMessage({epoch,type:'rebuilt',t,maps,inputs:stores})
     }
   }
   return
 }
 if(epoch!==m.epoch)return
 if(m.type==='advance'){
   for(let t=last?last.t+1:0;t<=m.to;t++){
     const link=linkState(site,config,t)
     const result=reconstruct(fit,signals,link.stores,-1)
     last=recordFrame(site,config,probes,t,link,result,last)
     const maps={}
     if(config.mode==='team')for(const i of selected(config)){
       const map=reconstruct(fit,signals,link.stores,i)
       maps[i]={...map,score:score(site,config,map.peaks)}
     }
     postMessage({epoch,type:'frame',frame:{...last,maps,inputs:link.stores}},[last.values.buffer])
   }
 }
}
