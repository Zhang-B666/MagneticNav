import * as T from 'three'

// Foliage masks are generated once per view from branching strokes. Measured
// clump positions carry the shape. A different colour is sampled at each XY.
function sprays(round){
 const side=256,atlas=document.createElement('canvas')
 atlas.width=atlas.height=side*2
 const c=atlas.getContext('2d')
 let seed=8459
 const rng=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)/4294967296)
 for(let n=0;n<4;n++){
  c.save();c.translate(side*(.5+n%2),side*(.5+Math.floor(n/2)))
  c.lineCap='round'
  const twig=(x,y,angle,len,level,shade)=>{
   const u=Math.cos(angle),v=Math.sin(angle)
   const tone=Math.min(255,Math.round(19+shade*255))
   c.strokeStyle='rgb('+tone+','+tone+','+tone+')'
   c.lineWidth=[.87,1.6,2.5,5.2][level]
   c.beginPath();c.moveTo(x,y);c.lineTo(x+len*u,y+len*v);c.stroke()
   if(level===0){
    if(round){
     c.fillStyle=c.strokeStyle;c.beginPath()
     c.ellipse(x+len*u,y+len*v,2+rng()*2.3,1.6+rng()*1.9,angle,0,2*Math.PI);c.fill()
    }
    return
   }
   const count=level===1?8:6
   for(let i=0;i<count;i++){
    const k=(i+.3+rng()*.65)/count
    const a=angle+(i%2?1:-1)*(.51+rng()*.78)
    twig(x+u*len*k,y+v*len*k,a,len*(.25+.33*(1-k))*(.72+rng()*.59),level-1,shade*.5+rng()*.52)
   }
  }
  for(let b=0;b<(round?10:9);b++){
   const a=b*2.4+n*1.25
   twig(0,0,a,(b<4?41:58)+rng()*34,3,rng()*.61+.19)
  }
  c.restore()
 }
 const t=new T.CanvasTexture(atlas);t.anisotropy=2
 return t
}
function branches(group,crowns,round){
 const body=new T.CylinderGeometry(.28,1,1,6).rotateX(Math.PI/2)
 const bark=new T.MeshBasicMaterial({color:0x413631})
 const trunks=new T.InstancedMesh(body,bark,crowns.length),obj=new T.Object3D()
 let added=0
 const limbs=[],start=new T.Vector3(),end=new T.Vector3()
 for(const [x,y,z,h,r] of crowns){
  if(h<3.1||r<.45)continue
  const radius=Math.min(.31,h*.009,r*.10)
  obj.position.set(x,y,z+h*.34-.25)
  obj.scale.set(radius,radius,h*.68+.7)
  if(round&&crowns.length<3000){
   for(let j=0;j<15;j++){
    const a=j*2.4+x+y
    const len=r*(.46+.42*Math.sin(2.17+j*5.42)**2)
    const v=.39+.24*(j/15)
    const dx=Math.sin(a),dy=Math.cos(a),q=radius*.49
    start.set(x,y,z+h*(v-.12))
    end.set(x+dx*len,y+dy*len,z+h*(v+.065+.14*Math.sin(a*5)**2))
    for(let k=0;k<4;k++){
     const pair=[k,k+1].map(b=>[start.x+q*Math.cos(b*1.5708),start.y+q*Math.sin(b*1.5708),start.z])
     limbs.push(...pair[0],...pair[1],end.x,end.y,end.z)
    }
   }
  }
  obj.updateMatrix();trunks.setMatrixAt(added++,obj.matrix)
 }
 trunks.count=added;trunks.name='scenic-stems';group.add(trunks)
 if(limbs.length){
  const geo=new T.BufferGeometry()
  geo.setAttribute('position',new T.Float32BufferAttribute(limbs,3))
  bark.side=T.DoubleSide
  trunks.add(new T.Mesh(geo,bark))
 }
 return trunks
}
function clumpMaterial(g,photo,mask,round){
 const mat=new T.ShaderMaterial({
  uniforms:{map:{value:photo},sprays:{value:mask},viewport:{value:1},ortho:{value:false},
   limits:{value:new T.Vector4(g.x[0],g.y[0],g.dx,g.dy)},urban:{value:round}},
  vertexShader:`
    uniform float viewport;
    uniform bool ortho;
    attribute vec2 form;
    varying vec2 location;
    varying float tint;
    varying float variant;
    varying float metres;
    varying float angle;
    void main(){
      vec4 p=modelViewMatrix*vec4(position,1.);
      float pixels=viewport/(ortho?1.:max(.2,-p.z));
      float r=fract(dot(position.xy,vec2(3.423,6.729))+position.z*2.303);
      gl_PointSize=clamp(form.x*pixels,1.45,400.);
      gl_Position=projectionMatrix*p;
      metres=gl_PointSize/pixels;
      tint=form.y;
      location=position.xy;
      variant=floor(r*4.);
      angle=r*24.;
    }`,
  fragmentShader:`
    uniform sampler2D map,sprays;
    uniform vec4 limits;
    uniform bool urban;
    varying vec2 location;
    varying float tint;
    varying float variant;
    varying float metres;
    varying float angle;
    void main(){
      vec2 local=gl_PointCoord-vec2(.5);
      float ca=cos(angle),sa=sin(angle);
      vec2 shape=mat2(ca,sa,-sa,ca)*local;
      vec2 atlas=(vec2(mod(variant,2.),floor(variant*.5))+.5+shape)*.5;
      vec4 needles=texture2D(sprays,atlas,-.85);
      float pat=fract(dot(floor(shape*64.),vec2(.78287,.27477))*39.139);
      float fade=smoothstep(.02,.075,fwidth(local.x));
      float radius=length(local);
      if(radius>.496||needles.a<mix(.34+.20*pat,.15,fade)+.18*radius)discard;
      vec2 xy=location+metres*(vec2(viewMatrix[0][0],viewMatrix[1][0])*local.x-vec2(viewMatrix[0][1],viewMatrix[1][1])*local.y);
      vec2 uv=(xy-limits.xy)/limits.zw;
      if(any(lessThan(uv,vec2(.0)))||any(greaterThan(uv,vec2(1.))))discard;
      vec3 pigment=texture2D(map,uv).rgb;
      vec3 nearby=texture2D(map,(location-limits.xy)/limits.zw,1.45).rgb;
      if(urban)nearby=mix(nearby,vec3(.115,.15,.075),.32);
      vec3 light=mix(pigment,nearby,.24);
      float lumin=dot(light,vec3(.25,.6,.15));
      // Footprints of bright scree and paths are not white branches.
      float neutral=smoothstep(.10,.31,lumin)*smoothstep(.70,1.0,light.r/max(.001,light.g));
      light=mix(light,vec3(.067,.112,.043),neutral*.77);
      light=mix(light,vec3(.028,.066,.043),.095);
      float detail=(.67+.86*needles.r)*mix(.65+.68*pat,1.,fade);
      detail*=.93+.22*fract(angle*2.71);
      float wrap=1.15-.65*radius-.66*local.y-.28*local.x;
      gl_FragColor=vec4(light*vec3(1.08,1.08,.95)*detail*wrap*tint,1.);
      #include <colorspace_fragment>
    }`
 })
 mat.name='photo-foliage'
 return mat
}

export function populate(group,g,photo,result,crowns,round){
 const mask=sprays(round),material=clumpMaterial(g,photo,mask,round)
 const near=[],all=[]
 for(const batch of result.batches)for(let i=0;i<2;i++){
  if(!batch[i].length)continue
  const geometry=new T.BufferGeometry(),data=new T.InterleavedBuffer(batch[i],5)
  geometry.setAttribute('position',new T.InterleavedBufferAttribute(data,3,0))
  geometry.setAttribute('form',new T.InterleavedBufferAttribute(data,2,3))
  geometry.computeBoundingSphere();geometry.boundingSphere.radius+=4
  const mesh=new T.Points(geometry,material)
  mesh.name=i?'measured-fine':'canopy'
  group.add(mesh);all.push(mesh)
  if(i)near.push(mesh)
 }
 const trunk=branches(group,crowns,round)
 const cover=new T.DataTexture(result.shade,result.shadeWidth,result.shadeHeight,T.RedFormat)
 cover.generateMipmaps=true;cover.minFilter=T.LinearMipMapLinearFilter;cover.magFilter=T.LinearFilter;cover.needsUpdate=true
 return {cover,draw(cam,pixels){
  const scale=.5*pixels*cam.projectionMatrix.elements[5]
  material.uniforms.viewport.value=scale
  material.uniforms.ortho.value=cam.isOrthographicCamera
  const top=Math.abs(cam.matrixWorld.elements[10])>.9998
  trunk.visible=!top
  for(const m of all)m.visible=!top
  if(top)return
  for(const m of near){
   const ball=m.geometry.boundingSphere
   const px=scale/(cam.isOrthographicCamera?1:Math.max(2,cam.position.distanceTo(ball.center)-ball.radius*.72))
   m.visible=px>6.3
  }
 },dispose(){mask.dispose();cover.dispose();material.dispose()}}
}
