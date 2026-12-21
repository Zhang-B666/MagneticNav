// Run with node tools/verify_languages.mjs. This does not launch simulations.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {english,generatedName} from '../dist/mission/i18n/catalog.js'

const terms=new Set()
for(const group of ['assets','simulation','experiments','review','common']){
 const catalog=await import('../dist/mission/i18n/'+group+'.js')
 for(const key of Object.keys(catalog.default)){
  const example=key.replace(/\{(\d+)\}/g,(_,index)=>String(17+Number(index)))
  const out=english(example)
  assert.doesNotMatch(out,/\p{Script=Han}|\{\d+\}|undefined/u,key+' → '+out)
  terms.add(key.trim().replace(/\s+/g,' '))
 }
}
const samples=[
 ['仿真实验','Experiments'],['任务设置','Setup'],['飞行监测','Flight'],['平移','Pan'],['旋转','Orbit'],
 ['分类点云 · 46.6061°N 9.6143°E','Classified cloud · 46.6061°N 9.6143°E'],
 ['  1 号机 · 起飞前预览  ','  UAV 1 · Preflight  '],
 ['600 × 600 米　0.360 km²','600 × 600 m · 0.360 km²'],
 ['DJI 25 英寸桨 ↗','DJI 25-inch prop ↗'],
 ['载入实测岩壁　100%','Loading surveyed rock face · 100%'],
 ['仿真时间 19.125 秒','Simulation time 19.125 s'],
 ['Webots　·　测区 600 × 600 m','Webots · Area 600 × 600 m'],
 ['正演计算中 · 已用 41 秒','Computing field · 41 s elapsed'],
 ['东 99.1 / 北 -16.4 米 · 0.123 纳特斯拉','E 99.1 / N -16.4 m · 0.123 nT'],
 ['SimPEG 水平切片 · 局部高程 2 米','SimPEG horizontal slice · Local elevation 2 m'],
 ['2026-12-18 / DJI / FC-IPP','2026-12-18 / DJI / FC-IPP'],
 ['林区复测-自定标题','林区复测-自定标题']
]
for(const [source,expected] of samples)assert.equal(english(source),expected,source)
for(const sentence of [
 '未保存可配对的同高度方形网格，无法生成差值图。服务中断，已保留最后一次保存的数据。请复制实验重新运行。',
 '1 号机 此刻南北相距 2.41 米。','SimPEG · 正在准备三维磁场…','割草航线 · 自定义航磁实验',
 '航测 · 机体放大显示','正演计算中 · 正在检查测区与磁场范围…','已暂停 · 已让出名额'
])assert.doesNotMatch(english(sentence),/\p{Script=Han}/u,sentence)
assert(generatedName('三机航测 12:06:14'))
assert(!generatedName('林区复测 12:06:14'))
for(const file of ['index.html','review.html','validation/r20.html','validation/r21.html']){
 const html=readFileSync(new URL('../dist/'+file,import.meta.url),'utf8')
 assert.match(html,/<am-language><\/am-language>/)
 assert.match(html,/mission\/i18n\/ui\.js/)
 const body=html.replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/g,'')
 for(const [,text,attr] of body.matchAll(/>([^<>]*\p{Script=Han}[^<>]*)<|(?:title|aria-label|alt|placeholder)="([^"]*\p{Script=Han}[^"]*)"/gu)){
  const label=text||attr
  assert.doesNotMatch(english(label),/\p{Script=Han}/u,file+' · '+label)
 }
}
console.log('OK · '+terms.size+' catalog keys, dynamic labels and four page entry points')
