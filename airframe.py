"""Rigid X-quad model in body axes forward, left, up."""
import json
import hashlib
import math
import re
import numpy as np

MOTORS = ('front left', 'front right', 'rear left', 'rear right')
SIGNS = np.array([1., -1., -1., 1.])
GRAVITY = 9.81


def resolve(info, catalog):
    parts = info['assembly']
    options = info['dynamics']
    frame = catalog['frames'][parts['frame']]
    if frame['type'] != 'quad':
        raise ValueError('拼装动力学只支持 X 型四旋翼，不支持固定翼')
    if any(parts[key] is None for key in ('body_kg', 'payload_kg', 'extra_kg')) or not parts['body_kg']:
        raise ValueError('请补齐含电池机重、载荷和其他挂件质量（无挂件填 0）')
    mass = parts['body_kg'] + parts['payload_kg'] + parts['extra_kg']
    if frame.get('limit') and mass > frame['limit']:
        raise ValueError('总质量超过所选机架的参考上限，请核对质量')
    diameter = parts['size']
    span = info['rotor_span_m']
    if diameter >= span / math.sqrt(2):
        raise ValueError('相邻旋翼盘重叠，请减小桨径或增大对角轴距')
    offset = np.array(options['payload_center_m'])
    base = np.array(info['dimensions_m'])
    center = offset * parts['payload_kg'] / mass
    inertia = (parts['body_kg'] + parts['extra_kg']) * np.diag(base @ base - base ** 2) / 12
    for weight, relative in ((parts['payload_kg'], offset-center), (mass-parts['payload_kg'], -center)):
        inertia += weight * (np.eye(3) * (relative @ relative) - np.outer(relative, relative))
    if np.min(np.linalg.eigvalsh(inertia)) <= 0:
        raise ValueError('部件惯量无效')
    arm = span / math.sqrt(8)
    hubs = np.array([[arm, arm, 0], [arm, -arm, 0], [-arm, arm, 0], [-arm, -arm, 0]])
    lever = hubs - center
    allocation = np.vstack((np.ones(4), lever[:, 1], -lever[:, 0], -SIGNS * options['torque_arm_m']))
    inverse = np.linalg.inv(allocation)
    thrusts = inverse[:, 0] * mass * GRAVITY
    maximum = options['max_thrust_n']
    if min(thrusts) <= 0 or max(thrusts) >= maximum:
        raise ValueError('无法配平：请核对载荷重心和单桨最大推力（最大需求 %.2f 牛）' % max(thrusts))
    speed = options['max_rpm'] * math.pi / 30
    coefficient = maximum / speed**2
    report = dict(model='rigid_quad_v1', mass_kg=mass, gravity=GRAVITY, center_m=center.tolist(),
                  inertia_kg_m2=inertia.tolist(), hubs_m=hubs.tolist(), inverse=inverse.tolist(),
                  max_speed=speed, thrust_coefficient=coefficient, dimensions_m=base.tolist(),
                  diameter_m=diameter, hover_rpm=(np.sqrt(thrusts/coefficient)*30/math.pi).tolist(),
                  hover_thrust_n=thrusts.tolist(), reserve_fraction=float(1-max(thrusts)/maximum),
                  probe_m=parts['offset'], options=options, source='user_assumptions',
                  limitations=['均匀箱体，附件居中，载荷为集中质量', '刚性挂载，无绳摆与电池放电模型', '未做实机标定'])
    report['digest'] = hashlib.sha256(json.dumps(report,sort_keys=True).encode()).hexdigest()
    return report


def options(data, finite, vector):
    if not isinstance(data,dict) or data.get('mode') != 'rigid_quad_v1' or data.get('accept_estimates') is not True:
        raise ValueError('请确认采用未标定的四旋翼模型')
    return dict(mode='rigid_quad_v1', accept_estimates=True,
                payload_center_m=vector(data['payload_center_m'],'载荷重心',-5,5),
                max_thrust_n=finite(data['max_thrust_n'],'单桨最大推力',.01,1000),
                max_rpm=finite(data['max_rpm'],'转速上限',100,60000),
                torque_arm_m=finite(data['torque_arm_m'],'扭矩推力比',.0001,.5),
                spinup_s=finite(data.get('spinup_s',.15),'电机升速时间',.02,2),
                wind_mps=vector(data.get('wind_mps',[0,0,0]),'风速',-30,30),
                drag_area=finite(data.get('drag_area',.05),'等效阻力面积',0,5))


def numbers(values):
    return ' '.join(format(float(value),'.12g') for value in values)


def world(text, model, control=None):
    prefix, marker, original = text.partition('\nMavic2Pro {')
    if not marker or 'controller "magnetic_uav"' not in original:
        raise ValueError('无法识别世界模板，未启动基准机')
    if control=='velocity_v2':
        # The assembled aircraft receives a wind-relative aerodynamic force.
        # Webots also applies WorldInfo's linear damping unless cleared here.
        prefix,n=re.subn(r'(defaultDamping\s+Damping\s*\{\s*linear\s+)[\d.]+',
                         lambda m:m[1]+'0',prefix)
        if n!=1:raise ValueError('无法核对 Webots 世界的线性阻尼')
    position = original.split('translation ',1)[1].splitlines()[0]
    settings = model['options']
    children = ['GPS {} Gyro {} InertialUnit {} Compass {}']
    bounds = []
    def box(location, size, color):
        geometry = f'Box {{ size {numbers(size)} }}'
        pose = 'Pose { translation '+numbers(location)+' children [ '
        children.append(pose+'Shape { appearance PBRAppearance { baseColor '+color+' } geometry '+geometry+' } ] }')
        bounds.append(pose+geometry+' ] }')
    box([0,0,0], model['dimensions_m'], '0.18 0.29 0.33')
    box(model['probe_m'], [.05,.05,.05], '0.91 0.65 0.17')
    if settings['payload_center_m'] != model['probe_m']:
        box(settings['payload_center_m'], [.06,.06,.06], '0.1 0.55 0.4')
    coefficient = model['thrust_coefficient']
    slew = model['max_speed']/settings['spinup_s']
    for name, hub, sign in zip(MOTORS,model['hubs_m'],SIGNS):
        children.append(f'''Propeller {{
          shaftAxis 0 0 1
          centerOfThrust {numbers(hub)}
          thrustConstants {sign*coefficient} 0
          torqueConstants {coefficient*settings['torque_arm_m']} 0
          device RotationalMotor {{ name "{name} propeller" maxVelocity {model['max_speed']} acceleration {slew} maxTorque {slew} }}
        }}''')
        radius = model['diameter_m']/2
        geometry = f'Cylinder {{ radius {radius} height 0.012 }}'
        pose = 'Pose { translation '+numbers(hub)+' children [ '
        children.append(pose+'Shape { appearance PBRAppearance { baseColor 0.2 0.8 0.7 transparency 0.7 } geometry '+geometry+' } ] }')
        bounds.append(pose+geometry+' ] }')
    tensor = np.array(model['inertia_kg_m2'])
    product = tensor[[0,0,1],[1,2,2]]
    return prefix+f'''
DEF ASSEMBLED_QUAD Robot {{
  translation {position}
  name "Workbench X quad"
  controller "web_workbench"
  supervisor TRUE
  synchronization TRUE
  children [ {' '.join(children)} ]
  boundingObject Group {{ children [ {' '.join(bounds)} ] }}
  physics Physics {{
    density -1
    mass {model['mass_kg']}
    centerOfMass [ {numbers(model['center_m'])} ]
    inertiaMatrix [ {numbers(tensor.diagonal())}, {numbers(product)} ]
    damping Damping {{ linear 0 angular 0 }}
  }}
}}
'''
