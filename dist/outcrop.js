import {regionSurface} from './mission/regionSurface.js'
import * as T from 'three'
import {GLTFLoader} from './vendor/GLTFLoader.js'
import {V,group,mix,clamp} from './scenery.js'

export const siteID='asset_fa7000000008'
export const siteName='<small>SWISS ALPS　 /　 2024.09.10</small><h1>阿尔卑斯山 · 岩石露头</h1><div>无人机摄影测量　·　模拟磁源</div>'
export const shots={
 valley:[[-165,-214,18],[-14,-14,-27],44],
 cliff:[[-40,-114,-5],[0,-10,-21],45],
 detail:[[-12,-83,-15],[8,-10,-14],39],
 ridge:[[279,-372,155],[-47,0,-5],48],
 team:[[-13,-194,293],[0,4,26],49]
}

export async function outcrop(scene,v,progress){
 const world=group(scene),overlay={value:0}
 const [data,dem,map,photos]=await Promise.all([
  new GLTFLoader().loadAsync('outcrop/Piz.glb',e=>{if(e.total)progress('载入实测岩壁　'+Math.round(100*e.loaded/e.total)+'%')}),
  fetch('outcrop/region.bin').then(r=>r.arrayBuffer()),
  new T.TextureLoader().loadAsync('outcrop/context.jpg'),
  fetch('outcrop/photos.json').then(r=>r.json())
 ])
 // Sample the 81 x 81 magnetic grid at each measured rock fragment.
 const pixels=new Uint8Array(81*81*4),heat=new T.DataTexture(pixels,81,81)
 heat.magFilter=heat.minFilter=T.LinearFilter
 heat.needsUpdate=true
 const strength={value:0}
 let lastField
 function drape(values,alpha=1){
  strength.value=values?alpha:0
  if(!values||values===lastField)return
  lastField=values
  for(let k=0;k<6561;k++){
   const v=Math.min(1,Math.abs(values[k]))
   pixels.set([Math.round(255*Math.max(0,values[k]>0?v:0)),Math.round(255*(values[k]<0?v:0)),0,255],4*k)
  }
  heat.needsUpdate=true
 }
 const rock=data.scene
 rock.rotation.x=Math.PI/2
 world.add(rock)
 rock.traverse(o=>{
  if(!o.isMesh)return
  const m=o.material
  m.map.anisotropy=16
  m.onBeforeCompile=s=>{
   s.uniforms.contours=overlay;s.uniforms.signalMap={value:heat};s.uniforms.heatOpacity=strength
   s.vertexShader='varying vec3 survey;varying float level;\n'+s.vertexShader.replace('#include <begin_vertex>','#include <begin_vertex>\nsurvey=(modelMatrix*vec4(position,1.)).xyz;level=survey.z;')
   s.fragmentShader='varying vec3 survey;varying float level;uniform sampler2D signalMap;uniform float contours,heatOpacity;\n'+s.fragmentShader.replace('#include <opaque_fragment>',`
    float z=level/10.;
    float w=clamp(fwidth(z),.002,.18);
    float k=1.-smoothstep(0.,w*1.24,abs(fract(z+.5)-.5));
    outgoingLight=mix(outgoingLight,vec3(.19,1.,.77),contours*k*.76);
    if(heatOpacity>0. && max(abs(survey.x),abs(survey.y))<=78.){
     vec2 rg=texture2D(signalMap,((survey.xy+78.)/1.95+.5)/81.).rg;
     float v=rg.r-rg.g;
     vec3 dye=mix(vec3(.008,.069,.118),vec3(.02,.52,.54),smoothstep(.008,.28,v));
     dye=mix(dye,vec3(.38,.81,.72),smoothstep(.28,.44,v));
     dye=mix(dye,vec3(.975,.34,.11),smoothstep(.43,.64,v));
     dye=mix(dye,vec3(1.,.8,.21),smoothstep(.64,.82,v));
     dye=mix(dye,vec3(1.,1.,.85),smoothstep(.82,1.,v));
     if(v<0.)dye=mix(vec3(.008,.069,.118),vec3(.14,.35,.76),smoothstep(0.,.36,-v));
     outgoingLight=mix(outgoingLight,pow(dye,vec3(2.2)),heatOpacity*smoothstep(.005,.155,abs(v)));
    }
    #include <opaque_fragment>`)
  }
 })
 const context=regionSurface(dem,map)
 world.add(context);scene.background=new T.Color(0xd3e4f1);scene.fog=new T.FogExp2(0xccdfef,.00056)
 const sky=new T.Mesh(new T.SphereGeometry(6100,40,20),new T.ShaderMaterial({
 side:T.BackSide,depthWrite:false,vertexShader:'varying float h;void main(){h=position.z/6100.;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',
 fragmentShader:'varying float h;void main(){gl_FragColor=vec4(mix(vec3(.80,.88,.94),vec3(.13,.38,.68),smoothstep(-.1,.54,h)),1.);}'
 }))
 sky.renderOrder=-4;world.add(sky)
 let key=new T.DirectionalLight(0xfff1df,2.2);key.position.set(-33,-50,80);world.add(key,new T.HemisphereLight(0xeeffff,0xbab2bf,1.8))
 function ground(x,y){
  let a=clamp(x+96,0,192),b=clamp(y+96,0,192),i=Math.min(191,Math.floor(a)),j=Math.min(191,Math.floor(b)),z=v.z
  return mix(mix(z[j][i],z[j][i+1],a-i),mix(z[j+1][i],z[j+1][i+1],a-i),b-j)
 }
 let patch=new T.PlaneGeometry(192,192,192,192),xyz=patch.attributes.position
 for(let k=0;k<xyz.count;k++)xyz.setZ(k,ground(xyz.getX(k),xyz.getY(k)))
 return {world,ground,drape,terrain:ground,groundMesh:{geometry:patch},pick:rock,photos,rock,context,tick(){},contour(on){overlay.value=on?1:0}}
}

export function comparePhotos(land,renderer,dialog,resize,fly){
 const $=id=>document.getElementById(id)
 const compareScene=new T.Scene(),c=new T.PerspectiveCamera(56,4/3,.1,4500)
 // Share textures and geometry with the active 3D scene.
 const copy=land.rock.clone()
 copy.traverse(o=>{if(o.isMesh)o.material=new T.MeshBasicMaterial({map:o.material.map,side:T.DoubleSide})})
 compareScene.background=new T.Color(0x132733);compareScene.add(copy)
 const cache=new Map()
 function show(i){
  const s=land.photos[i],pose=s.cam
  c.position.fromArray(pose.pos);c.quaternion.fromArray(pose.quat);c.fov=pose.fov;c.updateProjectionMatrix()
  if(!cache.has(i)){
   renderer.setPixelRatio(1);renderer.setSize(1440,1080,false);renderer.render(compareScene,c)
   cache.set(i,renderer.domElement.toDataURL('image/jpeg',.97));resize()
  }
  $('shot').src='outcrop/'+s.file;$('sourceFile').href=$('shot').src;$('projection').src=cache.get(i)
  $('flyTo').onclick=()=>{ $('modal').close();fly(c) }
  document.querySelectorAll('[data-photo]').forEach(b=>b.classList.toggle('active',Number(b.dataset.photo)===i))
  $('pairCount').textContent='相片 '+s.id+'　/　'+pose.pairs.toLocaleString()+' 对匹配特征'
 }
 return ()=>{
  dialog('实拍与三维重建','<div class="comparison"><img id="projection" alt="实景网格渲染"><img id="shot" alt="无人机原始航拍"><label>无人机原片</label><label>模型同视角</label><div class="divider"><b>‹　›</b></div><input aria-label="滑动比较原片与模型" id="wipe" type="range" min="0" max="100" value="50"></div><div class="chapters"><button data-photo="0">东坡</button><button data-photo="1">主岩壁</button><button data-photo="2">西坡</button><button id="flyTo">进入该视角 ↗</button><a id="sourceFile" target="_blank" rel="noopener">查看原片</a></div><div class="photocredit"><span id="pairCount"></span><span>暗色区域为网格边界外　·　<a href="https://doi.org/10.5281/zenodo.18313886" target="_blank" rel="noopener">FATDOM-DB ↗</a></span></div>')
  $('modal').classList.add('photo')
  $('wipe').oninput=e=>e.target.parentNode.style.setProperty('--cut',e.target.value+'%')
  document.querySelectorAll('[data-photo]').forEach(b=>b.onclick=()=>show(+b.dataset.photo))
  show(1)
 }
}
