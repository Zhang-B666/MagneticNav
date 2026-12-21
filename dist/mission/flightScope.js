import {Euler,Quaternion,MathUtils} from 'three'
import {esc} from './archive.js'

// A part reference or a mesh never certifies a complete aircraft.
export function scope(backend,info,catalog){
 const a=info?.assembly,frame=catalog?.frames?.[a?.frame]
 const webots=backend==='webots'
 const model=webots?'Webots · Mavic 2 Pro 刚体':'运动学 · 航点跟踪'
 const attitude=webots?'缺少独立动力参数，沿用基准四旋翼刚体与控制器。':'按航点与指令速度运动，偏航随航向变化，横滚与俯仰为零。'
 const plane=frame?.type==='plane'||a?.frame==='wing'
 const warnings=[]
 if(plane)warnings.push('固定翼仅作外观展示，未计算升力、失速或转弯半径。')
 if(a?.mount==='sling')warnings.push('吊挂探头按固定偏移计算，未模拟摆动。')
 if(a){
  const masses=[a.body_kg,a.payload_kg,a.extra_kg]
  if(!masses.every(Number.isFinite))warnings.push('质量数据不完整。')
  else if(Number.isFinite(frame?.limit)){
   const kg=masses.reduce((sum,v)=>sum+v,0)
   if(kg>frame.limit)warnings.push(`已填质量 ${Number(kg.toFixed(3))} kg，超过参考机型上限 ${frame.limit} kg。`)
  }
 }
 return {model,attitude,warnings,plane}
}
const mark='<svg width="15" height="15" viewBox="0 0 24 24" aria-hidden="true" stroke="currentColor" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9.5"/><path d="M12 8v4.5m0 3.2v.1"/></svg>'
export function scopeNotice(backend,info,catalog,where){
 const a=info?.assembly
 const measure=where==='confirm'?'<div class="scopeMeasure">'+(a?esc(`每架无人机使用 ${a.instrument==='array'?4:1} 个探头，采样率 ${a.hz} Hz，白噪声 σ=${a.sigma} nT。`):'每架无人机沿用平台默认探头配置。')+'</div>':''
 if(info?.dynamics&&(backend==='webots'||where==='hangar')){
  const report=info.resolved
  const summary='Webots 拼装四旋翼'+(report?' · '+Number(report.mass_kg.toFixed(2))+' kg · 推力余量 '+(report.reserve_fraction*100).toFixed(0)+'%':'')+' · 未做实机标定'
  const body=(report?'总质量 '+Number(report.mass_kg.toFixed(3))+' kg · 受限旋翼推力余量 '+(report.reserve_fraction*100).toFixed(1)+'% · ':'')+'按估算惯量、动力组与风阻计算。刚性挂载，未模拟绳摆和续航。'
  if(where==='confirm'){
   return `<aside class="physicsNotice" data-where="${where}">${mark}<div><strong>Webots 拼装四旋翼 · 未做实机标定</strong><div>${body}</div>${measure}</div></aside>`
  }
  return `<details class="physicsBadge" data-where="${where}"><summary>${mark}<span>${esc(summary)}</span></summary><p>${esc(body)}</p></details>`
 }
 const {model,attitude,warnings,plane}=scope(backend,info,catalog)
 const title=plane?'固定翼外观 · 未模拟固定翼气动':'仿真模型 · 未做实机标定'
 const note=where==='hangar'?
  '机重、桨翼与电池仅用于展示与静态核查，更换外观不改变飞行动力学。':
  model+'。'+attitude
 if(where==='confirm'){
  const extra=`<div>未采用所选机型的实测质量、惯量、推力、续航或飞控误差模型，请勿直接用于实机适航判断。</div>${measure}`
  const flags=warnings.map(s=>`<div class="scopeFlag">${esc(s)}</div>`).join('')
  return `<aside class="physicsNotice" data-where="${where}">${mark}<div><strong>${title}</strong><div>${note}</div>${extra}${flags}</div></aside>`
 }
 const compact=where==='monitor'&&backend==='webots'?'动力学基准 · Mavic 2 Pro 刚体':where==='hangar'?'外观与静态参数模式 · 未接入独立动力学':model+' · 仿真模式'
 return `<details class="physicsBadge" data-where="${where}"><summary>${mark}<span>${esc(compact)}</span></summary><p>${esc(note)}</p></details>`
}
export function attitudeText(q){
 if(!Array.isArray(q)||q.length!==4||!q.every(Number.isFinite))return '等待姿态'
 const quat=new Quaternion().fromArray(q)
 if(quat.lengthSq()<1e-12)return '不可用'
 const a=new Euler().setFromQuaternion(quat.normalize(),'ZYX')
 return [a.x,a.y,a.z].map(v=>Number(MathUtils.radToDeg(v).toFixed(1))+'°').join(' / ')
}
