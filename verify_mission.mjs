import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'
import {sample,estimator,atTime,schedule,findPeaks,sampleTime} from './dist/mission/model.js'
const site=JSON.parse(readFileSync(new URL('./dist/mission/site.json',import.meta.url)))
const e=schedule(site,true),end=atTime(132,e)
for(let t=0;t<=152;t+=.25){
 const state=atTime(t,e)
 for(const [i,keys] of state.stores.entries()){
   assert.equal(keys.length,new Set(keys).size)
   assert(keys.every(k=>k%121<=sampleTime(t)))
   assert.equal(keys.filter(k=>Math.floor(k/121)===i).length,sampleTime(t)+1)
 }
}
assert(end.synced)
assert.deepEqual(atTime(152,[]).stores.map(a=>a.length),[121,121,121])
assert.deepEqual(end.packets.map(x=>[x.lr.length,x.rl.length]),[[9,9],[20,11],[16,5],[10,5],[5,10],[11,6],[102,108],[201,99],[0,99]])
for(let j=0;j<3;j++){
 const a=site.tracks[j]
 assert(a.slice(1).every((p,k)=>p[1]>a[k][1]))
 if(j)assert(Math.min(...a.map(p=>p[0]))>Math.max(...site.tracks[j-1].map(p=>p[0])))
}
const fit=estimator(site)
function peaks(gains,height){
 const Y=sample(site,{height,gains}).flat().map(vals=>vals.reduce((a,b)=>a+b,0)/4)
 return findPeaks(fit(end.stores[0],Y).values.map(v=>v/1.5372345447540283))
}
assert.deepEqual(peaks([1,1,1,1],15),[3740,5225,4196,2468])
assert.deepEqual(peaks([0,0,0,0],15),[])
assert.equal(peaks([0,1,1,1],15).length,3)
assert.notDeepEqual(peaks([1,1,1,1],24),[3740,5225,4196,2468])
console.log('OK: disjoint corridors, causal exchange, final convergence, height, source ablation and film peak indices')

import {defaults,configureSite,checkOre,score,linkState,limit,serialize,unpack,transform} from './dist/mission/scenario.js'
site.shape=JSON.parse(readFileSync(new URL('./dist/mission/ore_mesh.json',import.meta.url)))
const config=defaults(site)
assert(config.ores.every(o=>!checkOre(site,o)))
assert.equal(limit(config),132)
const moved=structuredClone(config)
Object.assign(moved.ores[0],{x:-36,y:25,depth:25,sx:.8,sy:.9,sz:.7,yaw:32,shape:3,gain:1.3})
assert.equal(checkOre(site,moved.ores[0]),'')
const changed=configureSite(site,moved)
assert.notDeepEqual(changed.bodies[0],site.bodies[0])
assert.deepEqual(changed.centres[0],transform(site,moved.ores[0]).center)
assert(checkOre(site,{...config.ores[0],depth:1}))
assert.equal(score(site,config,[]).mean,null)
assert.equal(score(site,config,[3740]).count,1)
assert.equal(score(site,config,[3740,5225,4196,2468]).mean.toFixed(2),'5.42')
moved.mode='solo'
assert.deepEqual(linkState(site,moved,120).stores.map(a=>a.length),[0,121,0])
assert.equal(limit(moved),120)
const frame={values:new Float32Array([0,-.5,1.2,Math.PI]),t:1}
assert.deepEqual(unpack(serialize(frame)),frame)
console.log('OK: scenario transforms, cover checks, peak pairing, solo records, exact float32 replay')
