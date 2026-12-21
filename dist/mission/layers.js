// Interactive section, terrain and anomaly shaders adapted from the film.
import * as T from 'three'
export function createLayers(scene,renderer,land,m,rigs){
const V=(...a)=>new T.Vector3(...a),mapPts=m.grid
const opacity={value:0},dim={value:0}
const add=(g,p=scene)=>{p.add(g);return g},G=(p=scene)=>add(new T.Group(),p)
const paint=(color,opts={})=>new T.MeshBasicMaterial({color,...opts})
const mesh=(geo,mat,p)=>add(new T.Mesh(geo,mat),p)
land.rock.traverse(o=>{
 if(!o.isMesh)return
 const prev=o.material.onBeforeCompile
 o.material.onBeforeCompile=s=>{
   prev(s)
   s.uniforms.dim=dim
   s.fragmentShader='uniform float dim;'+s.fragmentShader.replace('#include <opaque_fragment>',
     'outgoingLight=mix(outgoingLight,outgoingLight*vec3(.35,.26,.22)+vec3(.001,.008,.019),dim);\n#include <opaque_fragment>')
 }
})
const section=G(),field=G(),ground=G(),beauty=G(section)
const slab=G(),xlo=-83,xhi=83,ylo=-39,yhi=77,baseZ=-73
const bakeCam=new T.OrthographicCamera(xlo,xhi,yhi,ylo,.1,1000)
bakeCam.position.set(0,0,400);bakeCam.lookAt(0,0,0)
const photo=new T.WebGLRenderTarget(2048,1432,{samples:2})
photo.texture.colorSpace=T.SRGBColorSpace
rigs.forEach(r=>r.visible=false);renderer.setRenderTarget(photo);renderer.render(scene,bakeCam);renderer.setRenderTarget(null)
const veil={value:0},topGeo=new T.PlaneGeometry(xhi-xlo,yhi-ylo,xhi-xlo,yhi-ylo)
topGeo.translate(0,(ylo+yhi)*.5,0)
const vtop=topGeo.attributes.position
for(let v=0;v<vtop.count;v++)vtop.setZ(v,land.ground(vtop.getX(v),vtop.getY(v)))
topGeo.computeVertexNormals()
const topFace=mesh(topGeo,new T.ShaderMaterial({
 transparent:true,depthWrite:false,side:T.FrontSide,uniforms:{sheet:{value:photo.texture},veil},
 vertexShader:`varying vec2 imageUV;varying vec3 wp;void main(){imageUV=uv;wp=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
 fragmentShader:`uniform sampler2D sheet;uniform float veil;varying vec2 imageUV;varying vec3 wp;
 void main(){
 vec3 tex=texture2D(sheet,imageUV).rgb;
 float h=wp.z/6.;
 float iso=1.-smoothstep(.002,.015+fwidth(h)*1.2,abs(fract(h+.5)-.5));
 vec2 b=min(imageUV,1.-imageUV)*vec2(166.,116.);
 float rim=1.-smoothstep(.08,.42,min(b.x,b.y));
 float a=1.-veil*(.83-.31*iso);
 vec3 tint=mix(tex,tex*vec3(.18,.46,.65)+vec3(.012,.065,.12)+iso*vec3(.10,.33,.42),veil);
 gl_FragColor=vec4(tint+rim*vec3(.41,.7,.78),min(1.,a+.88*rim));
 #include <colorspace_fragment>
 }`}),slab)
topFace.renderOrder=10
const shellMat=new T.ShaderMaterial({side:T.DoubleSide,transparent:true,depthWrite:false,uniforms:{veil},
vertexShader:`attribute float roof;varying float delta;varying vec3 p;void main(){delta=roof-position.z;p=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}`,
fragmentShader:`varying vec3 p;varying float delta;uniform float veil;
float hash(vec2 v){return fract(sin(dot(v,vec2(39.1,317.54)))*43758.54);}
float fb(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(hash(i),hash(i+vec2(1.,0.)),f.x),mix(hash(i+vec2(0.,1.)),hash(i+1.),f.x),f.y);}
void main(){
 float u=p.x+p.y*.82;
 float h=p.z+4.*sin(.06*u)+sin(.11*u+p.z*.2)+.09*p.x+1.65*fb(vec2(u,p.z)*.16);
 float strata=.56*fb(vec2(.11*u,.35*h))+.25*fb(vec2(.32*u,h*1.7))+.19*hash(floor(vec2(u,p.z)*7.));
 float vein=1.-smoothstep(0.,.07,abs(fract(h*.073)-.5));
 vec3 c=mix(vec3(.007,.012,.023),vec3(.125,.088,.058),strata);
 c+=.6*vec3(.14,.078,.023)*vein; c*=.46+smoothstep(-73.,27.,p.z)*.7;
 float rim=max(1.-smoothstep(.1,.45,delta),1.-smoothstep(.08,.32,p.z+73.));
 c+=vec3(.26,.41,.43)*rim;
 gl_FragColor=vec4(c,min(1.,1.-veil*.69+rim*.48));
 #include <colorspace_fragment>
}`})
for(const [ax,ay,bx,by] of [[xlo,ylo,xhi,ylo],[xhi,ylo,xhi,yhi],[xhi,yhi,xlo,yhi],[xlo,yhi,xlo,ylo]]){
 const count=Math.round(Math.hypot(bx-ax,by-ay)),wallGeo=new T.PlaneGeometry(1,1,count,1),pos=wallGeo.attributes.position,H=[]
 for(let j=0;j<=count;j++){
  const x=ax+(bx-ax)*j/count,y=ay+(by-ay)*j/count,h=land.ground(x,y)
  pos.setXYZ(j,x,y,h);pos.setXYZ(j+count+1,x,y,baseZ);H.push(h)
 }
 wallGeo.setAttribute('roof',new T.Float32BufferAttribute(H.concat(H),1))
 const side=mesh(wallGeo,shellMat,slab);side.renderOrder=8
}
const base=mesh(new T.PlaneGeometry(166,116),paint(0x0a151f,{side:T.DoubleSide,transparent:true,opacity:.86,depthWrite:false}),slab)
base.position.set(0,19,baseZ);base.renderOrder=3
const body=G(beauty)
const geoOre=new T.BufferGeometry()
geoOre.setAttribute('position',new T.Float32BufferAttribute(m.shape[0].pos,3))
geoOre.setIndex(m.shape[0].idx);geoOre.computeVertexNormals()
const rockmesh=mesh(geoOre,new T.ShaderMaterial({side:T.DoubleSide,uniforms:{fade:{value:1}},vertexShader:`
 varying vec3 n,q,eye;void main(){n=normalize(normalMatrix*normal);q=position;vec4 p=modelViewMatrix*vec4(position,1.);eye=-p.xyz;gl_Position=projectionMatrix*p;}`,
fragmentShader:`
 varying vec3 n,q,eye;
 uniform float fade;float rnd(vec3 p){return fract(sin(dot(p,vec3(72.341,33.13,18.02)))*43758.54);}
 float noise3(vec3 q){
  vec3 i=floor(q),f=fract(q);f=f*f*(3.-2.*f);
  vec2 e=vec2(0.,1.);
  return mix(mix(mix(rnd(i),rnd(i+e.yxx),f.x),mix(rnd(i+e.xyx),rnd(i+e.yyx),f.x),f.y),
   mix(mix(rnd(i+e.xxy),rnd(i+e.yxy),f.x),mix(rnd(i+e.xyy),rnd(i+e.yyy),f.x),f.y),f.z);
 }
 void main(){
 vec3 V=normalize(eye);
 vec3 F=normalize(cross(dFdx(eye),dFdy(eye)));
 vec3 N=normalize(mix(normalize(n),F,.58));
 vec3 L=normalize(vec3(-.3,.8,.52));
 vec3 b=q+vec3(6.3*fade);
 float grain=rnd(floor(b*16.));
 float f=noise3(b*.27)+.45*noise3(b*.86)+.18*noise3(b*2.2)+.07*grain;
 float mineral=smoothstep(.63,1.08,f);
 float seam=1.-smoothstep(.008,.052,abs(f-.77));
 float chip=step(.79,rnd(floor(vec3(b.x*3.,b.y*4.,b.z*6.))));
 vec3 metal=mix(vec3(.71,.265,.073),vec3(1.,.73,.275),.24*fade+.2*grain);
 vec3 base=mix(vec3(.076,.081,.104),metal,min(1.,.08+mineral*.89+chip*.24));
 float key=max(0.,dot(N,L)),back=max(0.,dot(N,normalize(vec3(.61,.13,-.8))));
 float spec=pow(max(0.,dot(N,normalize(L+V))),16.);
 float edge=pow(1.-abs(dot(N,V)),2.);
 vec3 c=base*(.62+.83*key+.27*grain)+vec3(.75,.89,1.)*spec*.74;
 c+=vec3(1.,.65,.23)*(edge*.49+seam*.51+mineral*.08)+vec3(.31,.60,.72)*back*.52;
 c+=vec3(.25,.14,.045)*chip*grain;
 gl_FragColor=vec4(c,1.);
 }`}),body)
rockmesh.renderOrder=3
rockmesh.material.transparent=true;rockmesh.material.depthWrite=true
for(let [j,p] of m.centres.entries()){
 const a=j===0?rockmesh:rockmesh.clone()
 if(j){
  body.add(a)
  a.geometry=new T.BufferGeometry()
  a.geometry.setAttribute('position',new T.Float32BufferAttribute(m.shape[j].pos,3));a.geometry.setIndex(m.shape[j].idx);a.geometry.computeVertexNormals()
 }
 a.material=rockmesh.material.clone();a.material.uniforms.fade.value=[.78,2.5,.14,1.55][j];a.position.set(...p);a.renderOrder=4
}

const tickTime={value:0},progress={value:0}
for(let j=0;j<m.flux.length;j++){
 if(j%7!==0)continue
 let pts=m.flux[j].map(v=>V(...v).sub(V(10,37,-5)))
 let curve=new T.CatmullRomCurve3(pts)
 let tube=new T.TubeGeometry(curve,130,.066,5,false)
 for(const haze of [0,1]){
 let sh=new T.ShaderMaterial({blending:T.AdditiveBlending,transparent:true,depthWrite:false,
 uniforms:{t:tickTime,f:progress,seed:{value:j*.61803},blur:{value:haze}},
 vertexShader:`varying vec2 pt;uniform float blur;void main(){pt=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position+.27*normal*blur,1.);}`,
 fragmentShader:`varying vec2 pt;uniform float t,f,seed,blur;
 void main(){
 float along=pt.x;
 float dash=fract(2.*along-.52*t+seed);
 float trail=pow(dash,11.);
 float hot=pow(dash,62.);
 float reach=clamp(f*1.45-fract(seed)*.42,0.,1.04);
 float plume=exp(-1200.*pow(abs(reach-along),2.))*(1.-smoothstep(.96,1.,reach));
 float a=1.31*(1.-smoothstep(reach-.02,reach+.005,along))*smoothstep(.0,.04,along)*(1.-smoothstep(.93,1.,along));
 vec3 tint=mix(vec3(.99,.53,.20),vec3(1.,.91,.56),smoothstep(.14,.62,along));
 vec3 rgb=tint*(.26+.23*fract(seed)+trail*.82)+vec3(.61,.93,.99)*(plume+hot);
 gl_FragColor=vec4(rgb,a*(1.-.84*blur));
 }`})
 for(let [z,p] of m.centres.entries()){
 let o=mesh(tube,sh,field);o.scale.set(.6,.61,.68);o.position.set(...p);o.rotation.z=.7*z;o.userData.source=z;o.renderOrder=12
}
 }
}

const surface=new T.PlaneGeometry(1,1,80,80)
const pos=surface.attributes.position
let mag=new T.BufferAttribute(new Float32Array(6561),1)
surface.setAttribute('val',mag)
const surfmat=new T.ShaderMaterial({side:T.DoubleSide,transparent:true,depthWrite:true,uniforms:{alpha:opacity,morph:{value:0}},vertexShader:'attribute float val;varying float amp;varying vec2 st;void main(){st=uv;amp=val;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',fragmentShader:`
 varying float amp; varying vec2 st; uniform float alpha,morph;
 float grid(float x){float m=abs(fract(x+.5)-.5);return 1.-smoothstep(0.,fwidth(x)*1.12+.0007,m);}
 void main(){
 float v=clamp(amp,0.,1.);
 vec3 c=mix(vec3(.008,.069,.118),vec3(.02,.52,.54),smoothstep(.008,.28,v));
 c=mix(c,vec3(.38,.81,.72),smoothstep(.28,.44,v));
 c=mix(c,vec3(.975,.34,.11),smoothstep(.43,.64,v));
 c=mix(c,vec3(1.,.8,.21),smoothstep(.64,.82,v));
 c=mix(c,vec3(1.,1.,.85),smoothstep(.82,1.,v));
 float edge=min(min(st.x,1.-st.x),min(st.y,1.-st.y));
 float l=grid((amp+.02)*13.)*smoothstep(.04,.24,v);
 float g=max(grid(st.x*32.),grid(st.y*32.));
 float rim=1.-smoothstep(.0002,.003,edge);
 if(amp<0.)c=mix(vec3(.008,.069,.118),vec3(.14,.35,.76),smoothstep(.0,.36,-amp));
 c+=l*.32+vec3(.22,.9,1.)*(.135*g+.68*rim)*morph;
 gl_FragColor=vec4(c,alpha*min(1.,mix(smoothstep(.005,.155,abs(amp)),.96+.27*v+.27*rim,morph)));
 }`})
const layer=mesh(surface,surfmat,ground);layer.frustumCulled=false;layer.renderOrder=11
function fill(values,raise){
 for(let i=0;i<6561;i++){
  const [x,y,z]=mapPts[i],a=values[i];pos.setXYZ(i,x,y,z+(67-z+Math.max(-.10,a)*48)*raise);mag.setX(i,a)
 }
 pos.needsUpdate=mag.needsUpdate=true
}
const floorMat=new T.ShaderMaterial({depthTest:false,transparent:true,depthWrite:false,uniforms:{opacity:{value:0}},vertexShader:'varying vec2 xy; void main(){xy=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',fragmentShader:`
varying vec2 xy; uniform float opacity;
void main(){
 float v=exp(-length(xy)*.009);
 vec2 g=abs(fract(xy/14.+.5)-.5)/max(fwidth(xy/14.),vec2(.0003));
 float h=1.-smoothstep(.0,1.,min(g.x,g.y));
 gl_FragColor=vec4(vec3(.008,.027,.055)+vec3(.01,.115,.157)*v+vec3(.025,.083,.097)*h*v,opacity*(1.-smoothstep(360.,930.,length(xy))));
}`})
const voidmat=new T.ShaderMaterial({transparent:true,depthWrite:false,depthTest:false,vertexShader:'varying vec2 st;void main(){st=uv;gl_Position=vec4(position.xy,0.,1.);}',fragmentShader:'varying vec2 st;void main(){float r=1.-smoothstep(.0,.78,length(st-.5));gl_FragColor=vec4(vec3(.008,.027,.055)+vec3(.01,.065,.09)*r,1.);}'})
const voidmesh=mesh(new T.PlaneGeometry(2,2),voidmat);voidmesh.renderOrder=1;voidmesh.frustumCulled=false
const backdrop=mesh(new T.PlaneGeometry(2000,2000),floorMat,scene);backdrop.position.z=60;backdrop.renderOrder=2

return {body,field,slab,section,ground,backdrop,voidmesh,veil,dim,tickTime,progress,opacity,surfmat,fill,pos,floorMat}
}

