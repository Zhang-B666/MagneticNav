import {library} from './library.js'
import {exportView,product,scopeName} from './archive.js'
const $=k=>document.getElementById(k)
const explanation='<p>在当前选中的估计图上提取异常峰，再与开启的模拟矿体中心做平面一一匹配。先匹配尽可能多的峰，再使总水平距离最小。误差是每对峰位和中心之间的水平距离，单位为米。</p>'+
 '<p>平均值只计算已匹配矿体。没有匹配时留空，未匹配矿体和多余峰另计。每秒独立匹配，编号可能变化。此指标用于仿真对照，无法证明真实矿藏的位置或深度。机载评分只使用该机持有的观测，观察者拼图分区取值。参考场不评分。未设置合格距离，配对数量不等于定位达标数量。</p>'
export function tools(s,dialog,toast){
 $('definition').onclick=()=>dialog('定位误差如何计算',explanation)
 $('about').onclick=$('credit').onclick=()=>{
   dialog('测区来源 · 瑞士阿尔卑斯山',
   '<p>Piz d’Err 与 Piz Calderas 一带的数字露头。选取这片岩壁是因为同一档案同时提供原始航片、摄影测量三维网格和高程模型，能在同一坐标下观察地貌、生成沿地航迹和放置模拟矿体。</p>'+
   '<img src="outcrop/DJI_20240910172922_0131_D.JPG" alt="测区原始无人机航片"><p>原始航片 0131 · 2024 年 9 月 10 日。研究团队完成重建，平台重打包网格和纹理并平移至局部坐标。外围采用 © swisstopo 的地形和影像。地下矿体、磁场和航迹是模拟数据，磁感线与岩层纹理仅供示意。</p>'+
   '<p>Leïla Alili Noah、Peter Betlem、Geoffroy Mohn、Julie Tugend · <a href="https://doi.org/10.5281/zenodo.18313886" target="_blank" rel="noopener">FATDOM-DB_2024-0008 ↗</a> · <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank">CC BY 4.0</a></p>',true)
 }
 $('more').onclick=()=>s.openLibrary()
 s.openLibrary=i=>{s.persist?.();library(dialog,i,{locked:s.kind==='live'})}
 $('expand').onclick=$('fieldbox').onclick=()=>{
   $('large').hidden=!$('large').hidden;s.dirty=true
   document.body.classList.remove('showPanel')
   $('toggleSide').innerHTML='监测'
 }
 $('small').onclick=()=>$('large').hidden=true
 $('results').onclick=()=>{
   const f=s.frames[Math.floor(s.t)]
   const m=product(s,f)
   if(!m?.score)return
   dialog(scopeName(s,f)+' · '+f.t+' 秒 · 峰位对照',
     '<p>估计图匹配 '+m.score.count+' / '+m.score.sources+' 个矿体，额外异常峰 '+m.score.extra+' 个。下方坐标依次为东向、北向，单位为米。</p>'+
     '<div class="data"><b>矿体</b><b>设定中心</b><b>估计峰位</b><b>水平误差</b></div>'+
     s.config.ores.map((o,i)=>{
       if(!o.gain)return ''
       const pair=m.score.pairs.find(p=>i===p.i)
       return '<div class="data"><span>M'+(i+1)+'</span><span>'+o.x+'，'+o.y+'</span><span>'+(pair?s.site.grid[pair.k].slice(0,2).join('，'):'未匹配')+'</span><span>'+(pair?pair.error.toFixed(2)+' m':'—')+'</span></div>'
     }).join('')+explanation,true)
 }
 $('download').onclick=()=>exportView(s,toast)
 $('inputs').onclick=()=>{
   const t=Math.floor(s.t),f=s.frames[t]
   if(!f)return
   const stores=f.inputs||s.exchange.stores
   const packets=s.frames.slice(0,t+1).flatMap(x=>x.exchange||[])
   const list=f.planes.filter(p=>s.scope<0||s.scope===p.i).map(({i})=>{
     const keys=stores[i], own=keys.filter(k=>Math.floor(k/121)===i).length
     return '<h3>0'+(i+1)+' 号机 · 自采 '+own+' 组，外来 '+(keys.length-own)+' 组</h3>'+
       f.planes.map(({i:j})=>{
         const seq=keys.filter(k=>Math.floor(k/121)===j).map(k=>k%121)
         return seq.length?'<details><summary>来自 0'+(j+1)+' 号机 · '+seq.length+' 组</summary><p>采样秒数　'+seq.join('、')+'</p></details>':''
       }).join('')
   }).join('')
   dialog('观测来源 · '+t+' 秒','<p>一组为一架飞机同一秒的四个探头读数。中继按原始记录去重，任务拼图逐格选用各机估计。</p>'+list+
     '<h3>机群已完成的交换</h3>'+(packets.map(p=>'<div class="data"><span>'+p.end.toFixed(2)+' 秒</span><span>0'+(p.left+1)+' → 0'+(p.right+1)+'　'+p.lr.length+' 组</span><span>反向 '+p.rl.length+' 组</span></div>').join('')||'<p>此刻尚无已完成的交换。</p>'))
 }
}
