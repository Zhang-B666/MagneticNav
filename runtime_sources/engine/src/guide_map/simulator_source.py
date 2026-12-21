"""Simulator-only correction for a sphere crossing terrain-following layers.

The planner must never import this module or load this archive. A uniform
sphere is analytic; only the displaced-host contrast is integrated locally.
No whole-volume grid is built and no source position is exposed to inference.
"""
import numpy as np
from .source_seeking.terrain_response import unit_field


def correction_groups(config, terrain, cell_m, reference_chi):
    from .geology import load_geology_definition
    body=config['ore_bodies'][0]
    radius=float(body['dimensions_m'][0])/2
    count=int(np.ceil(2*radius/cell_m));width=2*radius/count
    axis=-radius+(np.arange(count)+.5)*width
    x,y,z=np.meshgrid(axis,axis,axis,indexing='ij')
    local=np.c_[x.ravel(),y.ravel(),z.ravel()]
    centers=local[np.linalg.norm(local,axis=1)<=radius]+body['center_enu_m']
    from scipy.interpolate import RegularGridInterpolator
    ground=RegularGridInterpolator((terrain.y_m,terrain.x_m),terrain.elevation_m,bounds_error=True)
    depth=ground(centers[:,[1,0]])-centers[:,2]
    host=np.zeros(len(centers))
    for layer in load_geology_definition(config).layers:
        if np.any(layer.remanent_magnetization_enu_am):raise ValueError('Remanent host unsupported')
        host[(depth>=layer.top_depth_m)&(depth<layer.bottom_depth_m)]=layer.susceptibility_si
    groups=[]
    for chi in np.unique(host):
        coefficient=reference_chi-float(chi)
        if coefficient==0:continue
        p=centers[host==chi];a=p-width/2;b=p+width/2
        groups.append((np.c_[a[:,0],b[:,0],a[:,1],b[:,1],a[:,2],b[:,2]],coefficient))
    return groups


def correction_field(points, groups, earth):
    return sum((unit_field(np.atleast_2d(points),boxes,earth)*chi for boxes,chi in groups),
               np.zeros((len(np.atleast_2d(points)),3)))
