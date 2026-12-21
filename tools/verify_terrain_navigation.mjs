// Node 24: node --test tools/verify_terrain_navigation.mjs
// No browser, GPU, server, user assets or writes are needed.
import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {runInNewContext} from 'node:vm'
import * as T from '../dist/vendor/three.module.js'
import {sheetHeight, liftEye, wheelScale, surveyPin, grabTranslation} from '../dist/mission/terrainNavigation.js'

const v = (...xyz) => new T.Vector3(...xyz)
const file = name => new URL('../dist/mission/'+name,import.meta.url)
const close = (a,b,tolerance=1e-7) => assert.ok(Number.isFinite(a) && Math.abs(a-b)<=tolerance,
  `expected ${b} ± ${tolerance}, got ${a}`)
const vectorClose = (a,b,tol=1e-5) => {
  assert.ok(a && b, 'missing intersection')
  close(a.x,b.x,tol)
  close(a.y,b.y,tol)
  close(a.z,b.z,tol)
}
const plane = (width,height,n,m,surface) => {
  const geo = new T.PlaneGeometry(width,height,n,m)
  const p = geo.attributes.position
  for (let i=0;i<p.count;i++) p.setZ(i,surface(p.getX(i),p.getY(i),i))
  const mesh = new T.Mesh(geo,new T.MeshBasicMaterial({side:T.DoubleSide}))
  mesh.updateMatrixWorld()
  return mesh
}
const ground = (x,y) => .25*x-.375*y-7
const grid = {x:[-60,0,60],y:[-40,0,40],min:-37,max:23,span:120,dx:120,dy:80}
const sheet = plane(120,80,12,8,ground)
const ray = (origin,dir) => new T.Ray(origin,dir.normalize())
const read = (name) => readFileSync(file(name),'utf8')

test('sheetHeight uses the actual two triangles and their common diagonal, not bilinear interpolation',()=>{
  const mesh=plane(4,2,1,1,(_x,_y,i)=>[-12,-4,-8,12][i])
  close(sheetHeight(mesh,-1,.5),-9)
  close(sheetHeight(mesh,1,-.5),3)
  close(sheetHeight(mesh,0,0),-6)
  for(const [x,y,z] of [[-2,1,-12],[2,1,-4],[-2,-1,-8],[2,-1,12]]) close(sheetHeight(mesh,x,y),z)
})

test('sheetHeight respects translated geometry, mesh offsets, both outer edges and non-square cells',()=>{
  const mesh=plane(30,16,5,4,(x,y)=>x*.5-y-15)
  mesh.geometry.translate(-20,10,-7)
  mesh.position.set(4,-13,3)
  mesh.updateMatrixWorld()
  for(const x of [-31,-28.5,-16,-5.2,-1]) for(const y of [-11,-7.1,-3,5]){
    close(sheetHeight(mesh,x,y),(x+16)*.5-(y+3)-19)
  }
  for(const [x,y] of [[-31.001,0],[-.999,0],[-2,-11.01],[-2,5.01],[NaN,0]]) {
    assert.equal(sheetHeight(mesh,x,y),-Infinity)
  }
  for(const mesh of [null,new T.Mesh(new T.BoxGeometry())]) assert.equal(sheetHeight(mesh,1,1),-Infinity)
})

test('sheetHeight matches Three.js raycasts in two real north-first Swiss relief patches',()=>{
  for(const name of ['forest','hill']){
    const root='scenery/'+name+'-context'
    const {side,step_m:step,half_m:half}=JSON.parse(read(root+'.json'))
    const bytes=readFileSync(file(root+'.bin'))
    assert.equal(bytes.length,side*side*2)
    const at=(col,row)=>bytes.readInt16LE(2*(row*side+col))*.1
    const x0=side-11,y0=side-9
    const mesh=plane(10*step,8*step,10,8,(_x,_y,i)=>at(x0+i%11,y0+Math.floor(i/11)))
    mesh.position.set(-half+(x0+5)*step,half-(y0+4)*step,0)
    mesh.updateMatrixWorld()
    close(sheetHeight(mesh,half,-half),at(side-1,side-1),.0001)
    for(let i=0;i<24;i++){
      const x=half-((i*11)%47+.25)*step/5
      const y=-half+((i*19)%37+.75)*step/5
      const hit=new T.Raycaster(v(x,y,5000),v(0,0,-1)).intersectObject(mesh,false)[0]
      assert.ok(hit)
      close(sheetHeight(mesh,x,y),hit.point.z,.00001)
    }
  }
})

test('wheelScale normalizes pixels, lines and pages and keeps high-resolution trackpad movement',()=>{
  const scale=(deltaY,deltaMode=0,ctrlKey=false)=>wheelScale({deltaY,deltaMode,ctrlKey},800)
  close(scale(0),1)
  close(scale(32),scale(2,1))
  close(scale(-80),scale(-.1,2))
  close(scale(.125),Math.exp(-.125*.00165))
  close(scale(10,0,true),Math.exp(-.09))
  for(const d of [.01,15,180,1e9]){
    assert.ok(scale(d)<1 && scale(-d)>1)
    close(scale(d)*scale(-d),1)
  }
  close(scale(-1e9),Math.exp(.7))
  close(scale(1e9,2,true),Math.exp(-.7))
})

test('surveyPin clips outside origins and includes negative elevations and boundary corners',()=>{
  for(const [x,y] of [[-60,-40],[60,-40],[-60,40],[60,40],[-45.5,19.75]]){
    const r=ray(v(x,y,5000),v(0,0,-1))
    const copy=r.clone()
    vectorClose(surveyPin(r,grid,ground),v(x,y,ground(x,y)),.00002)
    assert.ok(r.equals(copy),'input ray changed')
  }
  const incoming=ray(v(-120,0,13),v(120,0,-20))
  vectorClose(surveyPin(incoming,grid,ground),v(0,0,-7),.00002)
})

test('surveyPin ignores sky, out-of-bounds parallel rays, and absent terrain',()=>{
  for(const r of [ray(v(-61,0,80),v(0,0,-1)),ray(v(0,0,100),v(0,0,1)),
                  ray(v(65,5,20),v(1,0,-1)),ray(v(0,41,0),v(1,0,0))]){
    assert.equal(surveyPin(r,grid,ground),undefined)
  }
  assert.equal(surveyPin(ray(v(1,1,20),v(0,0,-1)),grid,()=>-Infinity),undefined)
})

test('surveyPin does not create a fictitious anchor on the underground side of a survey',()=>{
  const below=ray(v(-50,0,-1),v(1,0,0))
  assert.equal(surveyPin(below,{x:[-10,10],y:[-10,10],min:0,max:0,span:20},()=>0),undefined)
})

test('surveyPin returns the near side of the first ridge, within a bounded sample count',()=>{
  const r=ray(v(-90,0,5),v(1,0,0))
  let calls=0
  const pin=surveyPin(r,grid,x=>{calls++;return Math.max(0,12-Math.abs(x+22),18-Math.abs(x-20))})
  vectorClose(pin,v(-29,0,5),.00002)
  assert.ok(calls<=120,`${calls} samples for one ray`)
})

test('liftEye clears tilted terrain near the camera, preserves xy and never lowers a high camera',()=>{
  const eye=v(-30,0,-100),aim=v(0,0,-7)
  const floor=liftEye(eye,aim,ground,1,false)
  assert.ok(floor>=ground(-29,-1)+1)
  assert.ok(eye.z>=aim.z+.25)
  close(eye.x,-30)
  close(eye.y,0)
  eye.z=125
  liftEye(eye,aim,ground,1,false)
  vectorClose(eye,v(-30,0,125))
  vectorClose(aim,v(0,0,-7))
})

test('liftEye clears an intervening regional ridge while tolerating missing terrain outside',()=>{
  const eye=v(-120,0,-30),aim=v(0,0,-10)
  const ridge=x=>x<-105?-Infinity:Math.max(-30,40-3*Math.abs(x+60))
  const floor=liftEye(eye,aim,ridge,1.2,true)
  close(floor,91.2)
  for(let i=1;i<48;i++){
    const sample=eye.clone().lerp(aim,i/48)
    assert.ok(sample.z>ridge(sample.x))
  }
  const flight=v(-20,10,-40)
  assert.equal(liftEye(flight,aim,()=>NaN,1,true),-Infinity)
  close(flight.z,-40)
  liftEye(flight,aim,()=>-Infinity,1,false)
  close(flight.z,-9.75)
})

// Magnification and its absolute limits are local to the renderers. Evaluate
// their real, unmodified closures in a small test scope, without a WebGL DOM.
// Do not copy the zoom math into a stand-in for the production code.
function closure(source,name,scope){
  const match=source.match(new RegExp('^([ \\t]*)function '+name+'\\([^]*?^\\1\\}', 'm'))
  assert.ok(match,`Cannot find renderer function ${name}`)
  return runInNewContext('('+match[0]+')',scope)
}
const inspector=read('inspect3d.js')
const demo=read('view.js')
const clamp=T.MathUtils.clamp
const pointer=new T.Vector2(.17,-.12)
function frame(ortho,opts={}){
  const cam=ortho?new T.OrthographicCamera(-60,60,40,-40,.01,10000):new T.PerspectiveCamera(40,1.5,.01,10000)
  const target=v(0,0,-7),offset=v(37,-79,94)
  const ctx={cam,clamp,surveyPin,drag:false,follow:false,cut:false,graph:false,bench:true,g:grid,alt:5,
    target,pan:v(),lastAim:target.clone(),pivot:false,unit:grid.span,zoom:1,lastRadius:offset.length(),
    terrainZ:(x,y)=>sheetHeight(sheet,x,y),guardZ:ground,fit:{radius:offset.length()},...opts}
  ctx.draw=()=>{
    ctx.lastAim.copy(ctx.target).add(ctx.pan)
    cam.position.copy(ctx.lastAim).addScaledVector(offset,ortho?1:1/ctx.zoom)
    cam.up.set(0,0,1)
    cam.lookAt(ctx.lastAim)
    cam.zoom=ortho?ctx.zoom:1
    cam.updateProjectionMatrix()
    cam.updateMatrixWorld()
  }
  ctx.rayAt=event=>{
    const caster=new T.Raycaster()
    caster.setFromCamera(event??new T.Vector2(),cam)
    return caster
  }
  ctx.limitPan=closure(inspector,'limitPan',ctx)
  ctx.magnify=closure(inspector,'magnify',ctx)
  ctx.draw()
  return ctx
}

for(const ortho of [true,false]){
  const label=ortho?'orthographic':'perspective'
  test(label+' pin agrees with Three.js and stays under the cursor during zoom',()=>{
    const ctx=frame(ortho)
    const caster=ctx.rayAt(pointer)
    const hit=caster.intersectObject(sheet,false)[0]
    assert.ok(hit)
    const pin=surveyPin(caster.ray,grid,ctx.terrainZ)
    vectorClose(pin,hit.point,.00003)
    for(const k of [2,1.5,.75]){
      ctx.magnify(k,pointer)
      const projected=hit.point.clone().project(ctx.cam)
      close(projected.x,pointer.x,.000002)
      close(projected.y,pointer.y,.000002)
    }
  })
  test(label+' main viewer clamps accumulated zoom, ignores invalid ratios and bounds edge pans',()=>{
    const ctx=frame(ortho)
    for(const factor of [0,-1,Infinity,NaN])ctx.magnify(factor)
    close(ctx.zoom,1)
    for(let i=0;i<40;i++)ctx.magnify(wheelScale({deltaY:-120},600))
    close(ctx.zoom,ortho?80:ctx.fit.radius/1.5)
    ctx.pan.set(-1000,1000,-999)
    ctx.limitPan()
    close(ctx.pan.x,-60)
    close(ctx.pan.y,40)
    assert.ok(ctx.pan.z+ctx.target.z>=ground(-60,40))
    ctx.magnify(1e-8)
    close(ctx.zoom,.12)
  })
  test(label+' demonstration viewer uses its own cumulative zoom bounds',()=>{
    const gl={getBoundingClientRect:()=>({left:20,top:60,width:800,height:600})}
    const state={ortho:{},currentMode:ortho?'over':'map',chaseDistance:2.12,chaseMinimum:.66,controls:{x:0,y:0,zoom:1},cl:clamp,gl}
    state.cam=ortho?state.ortho:{}
    const zoom=closure(demo,'zoom',state)
    zoom(2,{clientX:620,clientY:210})
    close(state.controls.x,ortho?-.25:0)
    close(state.controls.y,ortho?.25:0)
    zoom(1e5)
    close(state.controls.zoom,ortho?100:10)
    zoom(1e-6)
    close(state.controls.zoom,.15)
  })
}

test('a 600 metre survey changes the orthographic and perspective maximum independently',()=>{
  const large={unit:600,fit:{radius:1050},g:{...grid,x:[-300,300],y:[-300,300],dx:600,dy:600,span:600}}
  const flat=frame(true,large),tilted=frame(false,large)
  for(const ctx of [flat,tilted])ctx.magnify(1e5)
  close(flat.zoom,300)
  close(tilted.zoom,700)
})

test('the edge of the terrain remains targetable when the incoming ray is exactly level',()=>{
  const incoming=ray(v(90,0,-8),v(-1,0,0))
  vectorClose(surveyPin(incoming,grid,()=>-8),v(60,0,-8))
})

test('follow mode and cross-section enforce independent bounds',()=>{
  const follow=frame(false,{follow:true})
  follow.magnify(1e5,pointer)
  close(follow.zoom,3.9)
  follow.magnify(1e-8,pointer)
  close(follow.zoom,.06)
  const cut=frame(false,{cut:true})
  cut.magnify(1e8,pointer)
  close(cut.zoom,120)
})

test('A ridge just before the pivot is checked without amplifying a buried aim',()=>{
 const eye=v(48,0,1),aim=v(0,0,0)
 liftEye(eye,aim,x=>Math.max(0,2-2*Math.abs(x-3)),1,false)
 assert.ok(eye.z*3/48>2)
 const high=v(48,0,30)
 liftEye(high,v(0,0,-15),()=>10,1,false)
 close(high.z,30)
})


// A grabbed point may be off-centre, on a slope and much closer to the eye
// than the orbit centre. Validate through projection, without duplicating the
// implementation's pixel-to-world conversion.
for(const ortho of [true,false]){
 test((ortho?'orthographic':'perspective')+' dragging holds the original surface sample in screen space',()=>{
  for(const [width,height] of [[637,760],[1090,720],[390,690]]){
   const aspect=width/height
   const cam=ortho?new T.OrthographicCamera(-60*aspect,60*aspect,54,-66,.1,5000):new T.PerspectiveCamera(42,aspect,.1,5000)
   const origin=v(62,-77,45),focus=v(-4,9,-17)
   cam.position.copy(origin)
   cam.up.set(0,0,1);cam.lookAt(focus);cam.zoom=1.83;cam.updateProjectionMatrix();cam.updateMatrixWorld()
   for(const [mx,my] of [[.12,.28],[-.43,.52],[.8,-.45]]){
    const ray=new T.Raycaster()
    ray.setFromCamera(new T.Vector2(mx,my),cam)
    const pin=ray.ray.at(ortho?140:52+mx*19,v())
    const translate=grabTranslation(cam,{width,height},pin)
    for(const [x,y] of [[83,40],[-100,-80],[0,0],[41,-62],[0,0]]){
     const move=translate(x,y)
     if(ortho)close(move.z,0)
     cam.position.copy(origin).add(move)
     cam.updateMatrixWorld()
     const ndc=pin.clone().project(cam)
     close((ndc.x-mx)*width/2,x)
     close((my-ndc.y)*height/2,y)
    }
   }
   assert.equal(grabTranslation(cam,{width,height:0},focus),undefined)
  }
 })
}


test('a canopy above the picked terrain must not push the orbit centre on inverse zoom',()=>{
 for(const ortho of [true,false]){
  const ctx=frame(ortho,{guardZ:(x,y)=>ground(x,y)+22})
  const initial=ctx.cam.position.clone()
  ctx.magnify(1.25)
  ctx.magnify(.8)
  vectorClose(ctx.cam.position,initial,.0001)
  vectorClose(ctx.lastAim,ctx.target,.0001)
 }
})
