"""Webots collision surfaces generated from the same frozen flight snapshot."""
import json
import math
from pathlib import Path
import re
import numpy as np


def _slabs(ring):
    """Triangulate a simple polygon by even/odd horizontal strips, including concavities."""
    ordinates=sorted(set(q[1] for q in ring))
    for y0,y1 in zip(ordinates,ordinates[1:]):
        mid=(y0+y1)*.5
        sides=[]
        a,b=ring[-1]
        for c,d in ring:
            if min(b,d)<mid<max(b,d):
                k=(c-a)/(d-b)
                sides.append((a+k*(mid-b),a+k*(y0-b),a+k*(y1-b)))
            a,b=c,d
        sides.sort()
        for left,right in zip(sides[::2],sides[1::2]):
            if right[0]-left[0]<.000001:continue
            p=(left[1],y0);q=(right[1],y0)
            r=(right[2],y1);s=(left[2],y1)
            if q[0]-p[0]>.000001:yield p,q,r
            if r[0]-s[0]>.000001:yield p,r,s


def _object_mesh(features):
    """One static triangular collider avoids thousands of independent Solid nodes."""
    vertices=[]
    faces=[]
    def point(x,y,z):
        index=len(vertices)
        vertices.append(f'{x:.6f} {y:.6f} {z:.6f}')
        return index
    def triangle(a,b,c):
        faces.append(f'{a} {b} {c} -1')
    def connect(lower,upper):
        for i in range(len(lower)):
            triangle(lower[i-1],lower[i],upper[i])
            triangle(lower[i-1],upper[i],upper[i-1])
    for ring,low,high,_ in features['buildings']+features['bridgeDecks']:
        outline=[]
        for x,y in ring:
            if not outline or (x,y)!=outline[-1]:outline.append((x,y))
        if outline[0]==outline[-1]:outline.pop()
        if len(outline)<3:continue
        signed=sum(outline[i-1][0]*y-x*outline[i-1][1] for i,(x,y) in enumerate(outline))
        if signed<0:outline.reverse()
        connect([point(x,y,low) for x,y in outline],[point(x,y,high) for x,y in outline])
        for a,b,c in _slabs(outline):
            triangle(*(point(x,y,high) for x,y in (a,b,c)))
            triangle(*(point(x,y,low) for x,y in (c,b,a)))
    unit=[(math.cos(angle),math.sin(angle)) for angle in (i*math.pi/3 for i in range(6))]
    for x,y,z,h,r in features['trees']:
        def circle(radius,alt):
            return [point(x+radius*dx,y+radius*dy,alt) for dx,dy in unit]
        width=max(.08,r*.05)
        foot=circle(width,z)
        neck=circle(width,z+.17*h)
        crown=circle(r,z+.31*h)
        connect(foot,neck)
        connect(neck,crown)
        peak=point(x,y,z+h)
        for i in range(len(crown)):triangle(crown[i-1],crown[i],peak)
    if not faces:return '',0
    geometry='''\nDEF GUIDE_OBJECTS Solid {
  name "Survey structures and vegetation"
  locked TRUE
  boundingObject IndexedFaceSet {
    coord Coordinate { point [
    '''+'\n'.join(vertices)+'''
    ] }
    coordIndex [
    '''+'\n'.join(faces)+'''
    ]
  }
}
'''
    return geometry,len(faces)


def attach(template,cfg,folder):
    """Keep flight-planning envelopes out of the native physical geometry."""
    meta=cfg['_collision']
    with np.load(meta['path'],allow_pickle=False) as source:
        contact=source['contact']
        objects=json.loads(source['solids'].item())
    for name,offset in [('GUIDE_DEM',0.),('GUIDE_COLLISION_DEM',.05)]:
        heights='\n'.join(' '.join('%.6f'%v for v in row) for row in contact+offset)
        pattern=rf'(DEF {name} ElevationGrid\s*\{{\s*height\s*\[)[^\]]*(\])'
        template,n=re.subn(pattern,lambda m:m[1]+'\n'+heights+'\n'+m[2],template)
        if n!=1:raise ValueError('无法识别 Webots 地形节点 '+name)
    mesh,triangles=_object_mesh(objects)
    report=dict(revision=meta['revision'],counts=meta['counts'],object_triangles=triangles,
                terrain_shape=list(contact.shape),terrain_margin_m=.05)
    (Path(folder)/'webots_collision.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    return template+mesh


def verify_loaded(engine,folder):
    """Query the active supervisor so silently skipped geometry stops the run."""
    report=json.loads((Path(folder)/'webots_collision.json').read_bytes())
    robot=engine.drone.robot
    expected=report['object_triangles']
    node=robot.getFromDef('GUIDE_OBJECTS')
    count=0
    if node is not None:
        shape=node.getField('boundingObject').getSFNode()
        count=shape.getField('coordIndex').getCount()//4
    heights=robot.getFromDef('GUIDE_COLLISION_DEM')
    if (count!=expected or heights is None or
            heights.getField('height').getCount()!=int(np.prod(report['terrain_shape']))):
        raise RuntimeError('Webots 载入的地物碰撞三角形或地形网格与场景不符')
    engine.collision['native_triangles']=count
