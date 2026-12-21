import {icon,ridge} from './deskIcons.js'
import {esc} from './archive.js'
import {resourceTitle} from './resources.js'

const $=id=>document.getElementById(id)
const button=(id,i,t)=>`<button id="${id}" title="${t}" aria-label="${t}">${icon(i)}<span>${t}</span></button>`
const cameras=[['top','over','航测'],['scene','cube','三维'],['follow','cam','跟飞'],['surface','field','磁场曲面'],['ore','ore','地下透视']]
export function mountDesk({b,label,site,team,count}){
 document.body.classList.add('customBench')
 document.querySelector('body>header').innerHTML=`
  <a class="signature" href="/?bench=1" aria-label="航磁探测">${ridge}<span>航磁探测</span></a>
  <button id="experiments" title="切换仿真实验" aria-label="仿真实验">仿真实验${icon('caret')}</button>
  <button id="singleMode" title="查看任务设置"><span id="title">${esc(b.experiment_name)}</span>${icon('edit')}</button>
  <span id="state">草稿预览</span>
  <nav aria-label="工作台">${button('quickMode','demo','示例演示')}${button('logs','history','实验记录')}${button('more','library','资源库')}${button('fresh','plus','新建实验')}</nav><am-language></am-language>`
 $('stage').classList.add('benchScene')
 $('stage').innerHTML=`<canvas id="benchCanvas" aria-label="自定义实验三维地形"></canvas><canvas id="hud" aria-hidden="true"></canvas>
  <div id="surfaceLegend" class="float" hidden></div>
  <div class="location"><button id="siteName" title="${esc(resourceTitle(site))}">${icon('pin')}<span>${esc(resourceTitle(site))}</span>${icon('caret')}</button>
   ${team?'<select id="trackPlane" aria-label="选择监测和跟飞的无人机">'+Array.from({length:count},(_,i)=>'<option value="'+i+'">'+(i+1)+' 号机</option>').join('')+'</select>':''}</div>
  <nav id="cameraDock" aria-label="地图视角">
   ${cameras.map(([v,i,t])=>`<button data-eye="${v}" aria-label="${t}" title="${t}">${icon(i)}<span>${t}</span></button>`).join('')}
   <button id="paths" type="button" aria-label="飞行轨迹" title="飞行轨迹" aria-pressed="false">${icon('trail')}<span>飞行轨迹</span></button>
  </nav>
  <div id="mapTools">
    ${button('reset','north','复位视角')}
    <div>${button('plus','plus','放大')}${button('minus','minus','缩小')}</div>
    <div>${button('layers','layers','图层')}${button('clean','clean','沉浸视图')}</div>
  </div>
  <div id="options" hidden><strong>地图图层</strong>
   <label><input type="checkbox" id="plan" autocomplete="off" disabled>规划航线<span class="flightSwatch dashed" aria-hidden="true"></span></label>
   <label><input type="checkbox" id="contour">等高线</label>
   <label data-real-toggle hidden><input type="checkbox" data-photo-switch checked>实景影像与植被</label>
   <button type="button" data-nearby>低空近看</button>
   <small data-real-status></small><small id="planNote"></small>
  </div>
  <button id="exit" hidden aria-label="退出沉浸视图">${icon('close')}</button>
  <div id="statusLine"><span data-map-credit></span><span id="note"></span></div>
  <div id="load"><strong>${ridge}航磁探测</strong><span id="status">正在载入实验资源</span></div>`
 $('drawer').innerHTML=`<div id="tabs"><button data-page="monitor">飞行监测</button><button data-page="measured">磁测成图</button><button data-page="ore">磁场预览</button><button data-page="task">任务设置</button></div>
 <section class="benchPanel" id="benchPanel" aria-label="实验面板"></section>`
 $('controls').innerHTML=`
 <div class="runClock">${icon('clock')}<output id="time">00:00:00</output></div>
 <div class="runType">${esc(label)}</div><div id="benchMessage" role="status"></div>
 <div class="runActions"><button class="primary" id="start" disabled>正演中…</button>
 <button id="stop" hidden>结束</button><a id="report" hidden target="_blank" rel="noopener">复盘 ↗</a>
 ${button('configOut','down','导出配置')}</div>`
 $('close').innerHTML=icon('close')
}
export function runClock(seconds){
 const time=$('time')
 seconds=Number(seconds)||0
 const rounded=Math.floor(seconds)
 time.textContent=[Math.floor(rounded/3600),Math.floor(rounded/60)%60,rounded%60].map(n=>String(n).padStart(2,'0')).join(':')
 time.title='仿真时间 '+Number(seconds.toFixed(2))+' 秒'
 time.setAttribute('aria-label',time.title)
}

